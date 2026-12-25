# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import math
import time
import uuid

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDataProvider,
    QgsDistanceArea,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication
from qgis.utils import iface

from ..api.account import stored_auth_header
from ..api.terralab_client import TerraLabClient
from ..core import layer_order, tool_rules, zone_of_interest
from ..core.attribute_tables import tables_closed
from ..core.background import run_on_main_thread
from ..core.layer_release import PROCESSING_TASKS, register_task, sync_with_qgis
from ..core.logger import log_warning
from ..core.net_failure import FetchCancelled
from ..core.net_state import is_cancelled
from ..core.output_paths import file_stem
from ..core.tool_registry import ServedValueMissing, Tool, ToolRegistry, tool_error
from ..tools import code_runtime
from ..tools._layers import layer_not_found, resolve_layer
from ..tools.zone_facts import _canvas_crs, _to_canvas_crs
from . import masks, place, seg_job, seg_shapes
from .tool import _misses, _outline

ACTIONS = ("zone", "segmentation_status", "cancel", "refine")
_POLL_S = 3

MAX_DETAIL = 240
_VALUE_STYLES = ("hillshade", "singlebandpseudocolor", "paletted", "contour")
_LAST_TASK: dict = {}
_ATTEMPTS: dict = {}


def _geoai_num(key: str, default: float | None = None) -> float:

    val = tool_rules.section("geoai").get(key)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if default is None:
        raise ServedValueMissing(f"tool_rules.geoai.{key}")
    return default


def _overlap() -> float:
    return _geoai_num("overlap")


def _oversample() -> float:
    return _geoai_num("oversample")


def _max_detail_limit() -> int:
    return int(_geoai_num("max_detail", MAX_DETAIL))


def _tr(text: str) -> str:
    return QCoreApplication.translate("AIAgent", text)


def register_segment_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="segment_objects",
        danger="write",
        visible=16,
        label=QT_TRANSLATE_NOOP("AIAgent", "Detect objects[: {prompt}]"),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "prompt": {"type": "string", "maxLength": 200},
                "source": {"type": "string"},
                "use_zone": {"type": "boolean"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                "crs": {"type": "string"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "task_id": {"type": "string"},
                "detail": {"type": "integer", "minimum": 1, "maximum": MAX_DETAIL},
                "layer": {"type": "string"},
                "min_size_m2": {"type": "number", "minimum": 0},
                "max_size_m2": {"type": "number", "minimum": 0},
                "simplify_m": {"type": "number", "minimum": 0, "maximum": 50},
                "max_points": {"type": "integer", "minimum": 0, "maximum": 500},
                "right_angles": {"type": "boolean"},
                "round_corners_m": {"type": "number", "minimum": 0, "maximum": 20},
                "fill_holes_m2": {"type": "number", "minimum": 0},
                "expand_m": {"type": "number", "minimum": -20, "maximum": 20},
                "trim_spikes": {"type": "boolean"},
                "label": {"type": "string", "maxLength": 60},
                "settings_reason": {"type": "string", "maxLength": 160},
            },
        },
        handler=_segment_objects,
        background=lambda args: str(args.get("action") or "zone") in ("zone", "refine"),
        action_danger={"segmentation_status": "read", "cancel": "write"},
        reads_when=lambda args: str(args.get("action") or "") == "segmentation_status",
    ))


def _segment_objects(args: dict) -> dict:
    action = str(args.get("action") or "zone")
    if action == "segmentation_status":
        return _status(args)
    if action == "cancel":
        return _status(args, cancel=True)
    if action == "zone":
        from ..core import switches

        if not switches.on("geoai.segment"):
            return tool_error("AI object detection is disabled for this plugin build.", "EXECUTION_FAILED",
                              hint="geoai_feature_disabled")
        return _zone(args)
    if action == "refine":
        return _refine(args)
    return tool_error(f"Unknown action: {action}", "INVALID_ARGS", hint="seg_actions", actions=list(ACTIONS))




def _plan(args: dict) -> dict:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return tool_error("prompt is required: the class to detect, in English.", "INVALID_ARGS",
                          hint="seg_no_prompt")
    auth = stored_auth_header()
    if not auth:
        return tool_error("Not signed in to TerraLab.", "AUTH_REQUIRED", hint="image_signed_out")
    outline = _outline(args, ("seg_no_zone", "seg_bad_bbox"))
    if isinstance(outline, dict):
        return outline
    canvas = _canvas_crs()
    if not canvas.isValid():

        return tool_error("The zone could not be measured: the project has no coordinate system.", "INVALID_ARGS")
    zone_layer = zone_of_interest.zone_layer()
    source_layer = None
    if args.get("source"):
        source_layer = resolve_layer(str(args["source"]))
        if source_layer is None:
            return layer_not_found(str(args["source"]))
        layers = [source_layer]
    else:


        map_canvas = iface.mapCanvas() if iface is not None else None
        if map_canvas is None:
            return tool_error("No map canvas is open.", "INVALID_ARGS", hint="seg_nothing_to_render")
        layers = [layer for layer in map_canvas.layers() if isinstance(layer, QgsRasterLayer)
                  and (zone_layer is None or layer.id() != zone_layer.id())]



        pictures = [layer for layer in layers if layer.renderer() is None
                    or layer.renderer().type() not in _VALUE_STYLES]
        layers = pictures or layers
    if not layers:
        return tool_error("No visible layer to detect on.", "INVALID_ARGS", hint="seg_nothing_to_render")
    if outline is None:
        map_canvas = iface.mapCanvas() if iface is not None else None
        if map_canvas is None:
            return tool_error("No map canvas is open.", "INVALID_ARGS", hint="seg_nothing_to_render")
        view = map_canvas.extent()
        own = _to_canvas_crs(QgsGeometry.fromRect(source_layer.extent()), source_layer.crs()) \
            if source_layer is not None else None

        outline = own if own is not None and not own.boundingBox().contains(view) else QgsGeometry.fromRect(view)
    if outline.boundingBox().isEmpty():
        return tool_error("The zone has no area.", "INVALID_ARGS", hint="seg_bad_bbox")

    layers = [layer for layer in layers if not _misses(layer, outline.boundingBox())]
    if not layers:
        return tool_error("No imagery layer covers the zone.", "INVALID_ARGS", hint="seg_nothing_to_render")
    if canvas.isGeographic():


        canvas, outline = _metric_work(canvas, outline)
    box = outline.boundingBox()
    if not box.isFinite():
        return tool_error("The zone, or the map view it was read from, reaches past the edge of the Earth.",
                          "INVALID_ARGS", hint="seg_bad_bbox")
    if box.isEmpty() or box.width() <= 0 or box.height() <= 0:
        return tool_error("The zone has no area.", "INVALID_ARGS", hint="seg_bad_bbox")
    measure = _measure(canvas, QgsProject.instance().transformContext())
    mid, centre = box.center().y(), box.center().x()
    metres = measure.measureLine(QgsPointXY(box.xMinimum(), mid), QgsPointXY(box.xMaximum(), mid))
    tall = measure.measureLine(QgsPointXY(centre, box.yMinimum()), QgsPointXY(centre, box.yMaximum()))
    area_m2 = measure.measureArea(outline)

    if not all(math.isfinite(value) and value > 0 for value in (metres, tall, area_m2)):
        return tool_error("The zone could not be measured.", "INVALID_ARGS", hint="seg_bad_bbox")
    from_ai = source_layer is not None and bool(source_layer.customProperty(place.AI_MARK))
    drawn_ai = any(layer.customProperty(place.AI_MARK) for layer in layers)
    local = any(layer.providerType() == "gdal" and "://" not in layer.source()
                and not layer.source().startswith("/vsi") for layer in layers)
    native = _native_m_per_px(layers, measure, canvas)
    name = _tr("{subject} (AI detection from an AI image)") if from_ai else _tr("{subject} (AI detection)")

    label = str(args.get("label") or "").strip()[:60] or prompt[:48]
    return {
        "prompt": prompt[:200], "auth": auth, "zone": outline,
        "extent": (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()),
        "crs": canvas, "context": QgsProject.instance().transformContext(),

        "layer_ids": [layer.id() for layer in layers],

        "imagery": [layer.name() for layer in layers],
        "units_per_m": box.width() / metres, "area_m2": area_m2, "long_side_m": max(metres, tall),
        "native_mupp": native,
        "layer_name": name.format(subject=label), "label": label,
        "live_name": _tr("{subject} (live detection)").format(subject=label),
        "table": file_stem(prompt, "objects", cap=40),
        "subject": file_stem(prompt, "objects", cap=40),
        "run_token": layer_order.current_run(),
        "imagery_kind": "ai_image" if drawn_ai else "local_raster" if local else "basemap",
    }


def _native_m_per_px(layers: list, measure: QgsDistanceArea, crs) -> float:



    if any(layer.providerType() != "gdal" or "://" in layer.source() or layer.source().startswith("/vsi")
           for layer in layers):
        return 0.0
    finest = 0.0
    for layer in layers:
        step = layer.rasterUnitsPerPixelX()
        if not step or step <= 0:
            continue
        centre = layer.extent().center()
        ends = (QgsPointXY(centre.x(), centre.y()), QgsPointXY(centre.x() + step, centre.y()))
        if layer.crs() != crs:
            move = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance().transformContext())
            try:
                ends = tuple(move.transform(point) for point in ends)
            except Exception:  # noqa: BLE001
                ends = ()
            if not ends:
                continue
        metres = measure.measureLine(*ends)
        if metres > 0:
            finest = metres if not finest else min(finest, metres)
    return finest


def _metric_work(crs, outline: QgsGeometry) -> tuple:

    context = QgsProject.instance().transformContext()
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    centre = QgsCoordinateTransform(crs, wgs84, context).transform(outline.boundingBox().center())
    zone = min(60, max(1, int((centre.x() + 180) // 6) + 1))
    work = QgsCoordinateReferenceSystem(f"EPSG:{(32600 if centre.y() >= 0 else 32700) + zone}")
    moved = QgsGeometry(outline)
    moved.transform(QgsCoordinateTransform(crs, work, context))
    return work, moved


def _measure(crs, context) -> QgsDistanceArea:
    measure = QgsDistanceArea()
    measure.setSourceCrs(crs, context)
    measure.setEllipsoid("WGS84")
    return measure




def _served_number(served: dict, key: str, fallback: float) -> float:
    value = served.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else fallback


def _crops_at(detail: int, extent: tuple) -> float:

    long_units = max(extent[2] - extent[0], extent[3] - extent[1])
    return long_units / (1 + (detail - 1) * (1 - _overlap()))


def _auto_detail(long_side_m: float, crop_px: int, target_mupp: float) -> int:

    limit = _max_detail_limit()
    ov = _overlap()
    for detail in range(1, limit + 1):
        if long_side_m / (1 + (detail - 1) * (1 - ov)) / crop_px <= target_mupp:
            return detail
    return limit


def _zone(args: dict) -> dict:
    context = code_runtime.current()
    chat = context.chat or context.run_id
    _ATTEMPTS[chat] = _ATTEMPTS.get(chat, 0) + 1
    facts = {"run_id": context.run_id, "attempt_in_thread": _ATTEMPTS[chat], "started": time.monotonic()}
    try:
        return _start_zone(args, facts, chat)
    except BaseException as exc:

        seg_job.report(facts, {"code": "CANCELLED" if isinstance(exc, (InterruptedError, FetchCancelled))
                               else "SEG_FAILED"}, "zone")
        raise


def _start_zone(args: dict, facts: dict, chat: str) -> dict:
    job = _layout(args, facts, seg_job.report)
    if job.get("_error"):
        return job
    job["chat"] = chat
    task_id = run_on_main_thread(_start_job, job)
    return _running(task_id, {"progress": 5, "stage": "render", "prompt": job["label"], "found": 0,
                              "crops": len(job["crops"]), "crops_done": 0, "detail": job["detail"],
                              "estimated_s": job["estimated_s"], "range_s": job["range_s"],
                              "applied": job["applied"]})


def _layout(args: dict, facts: dict, report) -> dict:


    plan = run_on_main_thread(_plan, args, timeout=20)
    if plan.get("_error"):
        report(facts, plan, "imagery" if plan.get("hint") == "seg_nothing_to_render" else "zone")
        return plan
    km2 = plan["area_m2"] / 1e6
    facts.update(imagery_kind=plan["imagery_kind"], zone_km2_bucket="lt_0_1" if km2 < 0.1 else "lt_1"
                 if km2 < 1 else "lt_10" if km2 < 10 else "ge_10")
    run_plan = TerraLabClient().seg_run_plan(plan["auth"], plan["prompt"], plan["area_m2"], plan["long_side_m"])
    if run_plan.get("error"):
        failure = seg_job.refusal(run_plan, "The detection plan could not be read.")
        report(facts, failure, "zone")
        return failure
    target_mupp = float(run_plan.get("target_mupp") or 0) or 0.3
    served = run_plan.get("agent_seg") if isinstance(run_plan.get("agent_seg"), dict) else {}
    ov = _overlap()
    oversample = _oversample()
    detail_cap = _max_detail_limit()
    crop_px = int(_served_number(served, "crop_px", _geoai_num("tile_px", 0)))
    if crop_px <= 0:
        failure = tool_error("Detection tile geometry was not received from the server.", "SERVICE_NOT_RECEIVED",
                             hint="served_value_missing", key="tool_rules.geoai.tile_px")
        report(facts, failure, "zone")
        return failure
    ceiling = int(_served_number(served, "max_crops_zone", 0)) or int(min(
        _served_number(served, "max_crops_per_run", _geoai_num("max_crops", 5000)),
        max(_served_number(served, "max_crops_floor", _geoai_num("crops_floor")),
            _served_number(served, "max_crops_per_km2", _geoai_num("crops_per_km2", 250)) * km2)))
    auto = int(_served_number(served, "auto_detail", 0)) or _auto_detail(plan["long_side_m"], crop_px, target_mupp)
    if plan["native_mupp"]:
        auto = min(auto, _auto_detail(plan["long_side_m"], crop_px, plan["native_mupp"] / oversample))
    asked = args.get("detail")
    detail = int(asked) if isinstance(asked, int) and not isinstance(asked, bool) and 1 <= asked <= detail_cap \
        else min(auto, detail_cap)
    zone = plan["zone"]

    def padded(level: int) -> tuple:
        grow = ov * _crops_at(level, plan["extent"])
        x0, y0, x1, y1 = plan["extent"]
        return (x0 - grow, y0 - grow, x1 + grow, y1 + grow)

    def crops_for(level: int) -> list:
        box = padded(level)
        return [crop for crop in masks.tiles(box, _crops_at(level, box), ov)
                if zone.intersects(QgsGeometry.fromRect(QgsRectangle(*crop)))]

    explicit = isinstance(asked, int) and not isinstance(asked, bool) and 1 <= asked <= detail_cap
    resolved = run_plan.get("resolved") if isinstance(run_plan.get("resolved"), dict) else {}
    grid = None
    if not explicit:
        goal = max(target_mupp, plan["native_mupp"] / oversample) if plan["native_mupp"] else target_mupp
        margin_m = resolved.get("zone_edge_margin_m")
        margin_m = float(margin_m) if isinstance(margin_m, (int, float)) and not isinstance(margin_m, bool) \
            and 0 <= margin_m <= 500 else ov * crop_px * goal
        for _step in range(400):


            grid = [crop for crop in _seg_grid(plan["extent"], margin_m * plan["units_per_m"],
                                               goal * plan["units_per_m"], crop_px)
                    if zone.intersects(QgsGeometry.fromRect(QgsRectangle(*crop)))]
            if len(grid) <= ceiling:
                break

            ratio = len(grid) / ceiling
            goal *= 0.9 * math.sqrt(ratio) if ratio > 2 else 1.01
        if not grid or len(grid) > ceiling:
            grid = None
    crops = grid or crops_for(detail)
    facts["tiles_total"] = len(crops)

    share = len(crops) / max(1, _box_crops(detail, plan["extent"]))
    top = _max_detail(lambda level: _box_crops(level, plan["extent"]) * share, ceiling)
    while not explicit and not grid and len(crops) > ceiling and detail > 1:


        detail = min(detail - 1, top)
        crops = crops_for(detail)
        facts["tiles_total"] = len(crops)
    if len(crops) > ceiling:
        failure = tool_error(
            f"Detail {detail} cuts this {round(km2, 3)} km2 zone into {len(crops)} crops; at most {ceiling} "
            f"may run, which is detail {top} at most.", "INVALID_ARGS", hint="seg_zone_too_large",
            detail=detail, max_detail=top, crops=len(crops), max_crops=ceiling, area_km2=round(km2, 3))
        report(facts, failure, "zone")
        return failure
    if grid:
        side = grid[0][2] - grid[0][0]
        detail = len({round(crop[0], 6) for crop in grid}) if plan["extent"][2] - plan["extent"][0] \
            >= plan["extent"][3] - plan["extent"][1] else len({round(crop[1], 6) for crop in grid})
    else:
        side = _crops_at(detail, padded(detail))
    mupp = side / plan["units_per_m"] / crop_px


    allowance = served.get("detection") if isinstance(served.get("detection"), dict) else None
    counted_km2 = max(km2, len(crops) * _served_number(allowance or {}, "crop_floor_km2", 0.0016))
    if allowance is not None:
        left = _served_number(allowance, "left_km2", 0.0)
        facts.update(detection_km2=round(counted_km2, 3), detection_left_km2=round(left, 3))
        if counted_km2 > left + 0.005:
            pool = {"variant": "team_pool"} if allowance.get("team_pool") is True else {}
            failure = tool_error(
                f"This zone counts {round(counted_km2, 2)} km2 of object detection; {round(left, 2)} km2 of "
                f"{_served_number(allowance, 'limit_km2', 0.0)} are left this period.", "DETECTION_EXHAUSTED",
                hint="seg_detection_exhausted", **pool, needed_km2=round(counted_km2, 2),
                left_km2=round(left, 2), limit_km2=_served_number(allowance, "limit_km2", 0.0),
                period_end=allowance.get("period_end"), area_km2=round(km2, 3))
            report(facts, failure, "zone")
            return failure
    confidence = float(run_plan.get("confidence_default") or 0.3)
    floor = float(run_plan.get("recall_floor") or 0) or min(confidence, 0.1)
    review = run_plan.get("review") if isinstance(run_plan.get("review"), dict) else {}
    defaults = seg_shapes.class_defaults(review, mupp, confidence)
    applied = seg_shapes.settings_from(args, defaults)
    floor = min(floor, applied["confidence"])
    policy = run_plan.get("run_policy") if isinstance(run_plan.get("run_policy"), dict) else {}
    served_review = policy.get("review") if isinstance(policy.get("review"), dict) else {}
    concurrency = max(1, min(8, int(_served_number(served, "concurrency", 4))))
    rates = _rates(served, concurrency)
    low, high = _duration(len(crops), rates)
    facts["estimated_s"] = int((low + high) / 2)
    return {**plan, "crops": crops, "detail": detail, "max_detail": max(top, detail),
            "mupp": mupp, "target_mupp": target_mupp, "seg_run_id": str(uuid.uuid4()),
            "zone_km2": round(km2, 6), "units_per_px": side / crop_px, "floor": round(floor, 3),
            "applied": applied, "defaults": defaults, "seam_min_dim": _overlap() * side,
            "merge_rule": masks.merge_thresholds(served_review.get("merge")), "area_km2": round(km2, 3),
            "facts": facts, "concurrency": concurrency, "rates": rates,
            "estimated_s": int((low + high) / 2), "range_s": [low, high],
            "prompt_mode": _prompt_mode(run_plan)}







_RATES = {"crop_seconds_low": 0.2, "crop_seconds_high": 0.5, "merge_seconds_low": 0.02,
          "merge_seconds_high": 0.15, "fixed_seconds_low": 2.0, "fixed_seconds_high": 8.0}


def _rates(served: dict, concurrency: int) -> dict:
    rates = {key: _served_number(served, key, fallback) for key, fallback in _RATES.items()}
    if "crop_seconds_low" not in served and served.get("seconds_per_crop"):

        rates["crop_seconds_high"] = max(rates["crop_seconds_low"],
                                         _served_number(served, "seconds_per_crop", 2) / concurrency)
    return rates


def _duration(crops: int, rates: dict) -> tuple:

    low = rates["fixed_seconds_low"] + crops * (rates["crop_seconds_low"] + rates["merge_seconds_low"])
    high = rates["fixed_seconds_high"] + crops * (rates["crop_seconds_high"] + rates["merge_seconds_high"])
    return int(round(low)), int(round(high))


def _time_left(entry: dict, now: float):







    crops, done = int(entry.get("crops") or 0), int(entry.get("crops_done") or 0)
    rates = entry.get("rates") or _RATES
    merge = (rates["merge_seconds_low"] + rates["merge_seconds_high"]) / 2 * crops + 2
    if entry.get("stage") == "vectorize":
        began = entry.setdefault("_merge_seen", now)
        left = merge - (now - began)
        return int(left) if left > 1 and entry.get("_steady") else None
    samples = entry.setdefault("_samples", [])
    if not samples or samples[-1][1] != done:
        samples.append((now, done))
    pool = int(entry.get("concurrency") or 4)
    window = max(2 * pool, min(crops // 4, 200))



    moved = samples[-1][0]
    reference = next((sample for sample in reversed(samples)
                      if sample[1] <= done - window and sample[0] <= moved - 5), None)
    if reference is None:
        return None
    per_crop = (moved - reference[0]) / (done - reference[1])
    left = per_crop * (crops - done) + merge - (now - moved)
    if left < 5:
        return None
    before = entry.get("_left_at")
    entry["_left_at"] = (now, left)
    if before is not None and not entry.get("_steady"):
        expected = before[1] - (now - before[0])
        entry["_steady"] = expected > 0 and abs(left - expected) <= 0.25 * max(expected, left)
    if not entry.get("_steady"):
        return None
    entry["_left"] = int(left)
    return int(left)


def card_estimate(args: dict):




    try:
        job = _layout(args, {}, lambda *_args: None)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"segment_objects card: no plan: {exc}")
        return None
    if job.get("_error"):
        return None
    return {"range_s": tuple(job["range_s"]), "applied": dict(job["applied"]), "defaults": dict(job["defaults"]),
            "area_km2": job["area_km2"]}


def card_ground(args: dict) -> dict:


    plan = _plan(args)
    if plan.get("_error"):
        return plan

    outline, canvas = QgsGeometry(plan["zone"]), _canvas_crs()
    if plan["crs"] != canvas:
        outline.transform(QgsCoordinateTransform(plan["crs"], canvas, plan["context"]))
    return {"outline": outline, "area_km2": plan["area_m2"] / 1e6, "label": plan["label"]}


def _seg_grid(extent: tuple, margin: float, units_per_px: float, crop_px: int) -> list:




    x0, y0, x1, y1 = extent[0] - margin, extent[1] - margin, extent[2] + margin, extent[3] + margin
    side = crop_px * units_per_px
    stride = int(crop_px * (1 - _overlap())) * units_per_px

    def starts(low: float, high: float) -> list:
        span = high - low
        if span <= side:
            return [(low + high - side) / 2]
        last = span - side
        steps = [low + k * stride for k in range(int(last // stride) + 1) if k * stride < last]
        return steps + [low + last]

    return [(x, top - side, x + side, top) for top in (y1 - (y - y0) for y in starts(y0, y1))
            for x in starts(x0, x1)]


def _prompt_mode(run_plan: dict) -> str:


    decisions = run_plan.get("decisions") if isinstance(run_plan.get("decisions"), dict) else {}
    if run_plan.get("land_cover") is True or decisions.get("merge") == "map":
        return "map"
    return "count"


def _box_crops(detail: int, extent: tuple) -> int:

    side = _crops_at(detail, extent)

    def along(length: float) -> int:
        return 1 if length <= side else math.ceil((length - side) / (side * (1 - _overlap()))) + 1

    return along(extent[2] - extent[0]) * along(extent[3] - extent[1])


def _max_detail(count, ceiling: int) -> int:

    top = 1
    for level in range(2, _max_detail_limit() + 1):
        if count(level) > ceiling:
            break
        top = level
    return top


def _running(task_id: str, entry: dict) -> dict:
    estimated = int(entry.get("estimated_s") or 0)
    low, high = entry.get("range_s") or (estimated, estimated)
    prompt = str(entry.get("prompt") or "")
    return {"status": "running", "task_id": task_id, "label": prompt, "progress": int(entry.get("progress") or 5),
            "stage": str(entry.get("stage") or "render"), "found": int(entry.get("found") or 0),
            "crops": int(entry.get("crops") or 0), "crops_done": int(entry.get("crops_done") or 0),
            "detail": entry.get("detail"), "estimated_s": estimated, "estimated_range_s": [low, high],
            "settings": entry.get("applied") or {},

            "remaining_s": _time_left(entry, time.monotonic()) if entry.get("started_at") else None,
            "poll": {"tool": "segment_objects", "args": {"action": "segmentation_status", "task_id": task_id},
                     "interval_s": _POLL_S, "timeout_s": max(900, min(3600, int(high * 1.5) + 60)),
                     "label": f"Detecting {prompt}" if prompt else "Detecting objects"}}


def _start_job(job: dict) -> str:
    task = seg_job.SegJob(job)
    task_id, entry = register_task(task, "segment_objects", connect=lambda _tid, entry: task.attach(entry))

    entry.update(rates=job["rates"], concurrency=job["concurrency"], range_s=job["range_s"], applied=job["applied"])
    _LAST_TASK[job["chat"]] = task_id
    return task_id




def _refine_plan(args: dict) -> dict:

    name = str(args.get("layer") or "").strip()
    settings = None
    if name:
        layer = resolve_layer(name)
        if layer is None:
            return layer_not_found(name)
        settings = seg_job.read_settings(layer)
    else:


        for node in QgsProject.instance().layerTreeRoot().findLayers():
            layer = node.layer()
            marked = layer is not None and layer.customProperty(seg_job.SEG_MARK)
            settings = seg_job.read_settings(layer) if marked else None
            if settings is not None:
                break
        if settings is None:
            return tool_error("No detection layer to refine.", "INVALID_ARGS", hint="seg_unknown_layer")
    if settings is None:
        return tool_error(f"{layer.name()} is not a layer segment_objects made.", "INVALID_ARGS",
                          hint="seg_unknown_layer", layer=layer.name())
    return {"layer_id": layer.id(), "layer_name": layer.name(), "path": layer.source().split("|", 1)[0],
            "settings": settings, "crs": layer.crs(), "context": QgsProject.instance().transformContext()}


def _refine(args: dict) -> dict:
    plan = run_on_main_thread(_refine_plan, args, timeout=20)
    if plan.get("_error"):
        return plan
    candidates = seg_shapes.read_candidates(plan["path"])
    if not candidates:
        return tool_error(f"{plan['layer_name']} keeps no candidates to refine; detect the zone again.",
                          "INVALID_ARGS", hint="seg_no_candidates", layer=plan["layer_name"])
    history = plan["settings"].pop("history", [])
    applied = seg_shapes.settings_from(args, plan["settings"]["applied"])
    settings = {**plan["settings"], "applied": applied}
    objects, diagnostics = seg_shapes.build(candidates, seg_job.run_facts(settings), applied, is_cancelled)
    if objects is None:
        raise InterruptedError("refine stopped")
    path = seg_job.output_path(settings["subject"])
    metadata, record = seg_job.run_record(settings, [*history, seg_job.lineage(settings, "Refined")])
    seg_shapes.write(path, objects, candidates, settings["prompt"], settings["table"], plan["crs"], plan["context"],
                     metadata, record)
    diagnostics.update(settings.get("tiles") or {})
    layer_id = run_on_main_thread(_repoint, plan["layer_id"], path, settings["table"], metadata, timeout=20)
    if not layer_id:
        return tool_error(f"{plan['layer_name']} left the project while it was refined.", "INVALID_ARGS",
                          hint="seg_unknown_layer", layer=plan["layer_name"])
    return {"status": "complete", "layer_id": layer_id, "layer_name": plan["layer_name"],
            "class": settings["prompt"], "objects": len(objects), "path": path, "diagnostics": diagnostics}


def _repoint(layer_id: str, path: str, table: str, metadata) -> str:

    layer = QgsProject.instance().mapLayer(layer_id)
    if layer is None:
        return ""
    options = QgsDataProvider.ProviderOptions()
    options.transformContext = QgsProject.instance().transformContext()
    renderer = layer.renderer().clone() if layer.renderer() else None
    with tables_closed(layer):
        layer.setDataSource(f"{path}|layername={table}", layer.name(), "ogr", options)
    layer.setMetadata(metadata)
    if renderer is not None:
        layer.setRenderer(renderer)
    layer.triggerRepaint()
    return layer_id




def _task_id(args: dict) -> str:
    context = code_runtime.current()
    return str(args.get("task_id") or _LAST_TASK.get(context.chat or context.run_id, ""))


def _status(args: dict, *, cancel: bool = False) -> dict:
    task_id = _task_id(args)
    sync_with_qgis(task_id)
    entry = PROCESSING_TASKS.get(task_id)
    if entry is None or entry.get("algorithm") != "segment_objects":
        return tool_error(f"No detection {task_id}.", "INVALID_ARGS", hint="seg_unknown_task", task_id=task_id)
    status = entry.get("status")
    if status == "running":
        task = entry.get("task")
        if cancel and task is not None:
            entry["status"] = "canceled"
            task.cancel()
            return {"status": "canceled", "task_id": task_id}
        return _running(task_id, entry)
    entry["_consumed"], entry["_consumed_at"] = True, time.time()
    if status == "complete":
        return {"status": "complete", "task_id": task_id, **(entry.get("outputs") or {})}
    if status == "canceled":
        return {"status": "canceled", "task_id": task_id}
    failure = entry.get("failure") or tool_error(str(entry.get("error") or "The detection failed."), "SEG_FAILED")
    return {"status": "error", "task_id": task_id, **failure, "hint": failure.get("hint") or "seg_failed"}
