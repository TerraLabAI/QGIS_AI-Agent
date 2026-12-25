# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import base64
import time

from qgis.core import QgsGeometry, QgsTask, QgsVectorLayer, QgsWkbTypes
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt
from qgis.utils import iface

from ..api.account import stored_auth_header
from ..api.terralab_client import TerraLabClient
from ..core import layer_order, telemetry, zone_of_interest
from ..core import telemetry_events as ev
from ..core.background import run_on_main_thread
from ..core.feature_requests import feature_request, first_feature
from ..core.layer_release import PROCESSING_TASKS, register_task, sync_with_qgis
from ..core.logger import log_warning
from ..core.net_failure import FetchCancelled
from ..core.net_state import is_cancelled, report_stage
from ..core.output_paths import file_stem
from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ..tools import code_runtime
from ..tools._layers import layer_not_found, resolve_layer
from ..tools.zone_facts import _bbox_rect, _canvas_crs, _to_canvas_crs, ground_refusal, read_crs
from . import capture, client, grid, markup, place

ACTIONS = ("generate", "generation_status", "cancel")
_MAX_REFERENCES = 3

_REFERENCE_BYTES = 12_000_000
_POLL_S = 3

_MASK_PIXELS = 4_000_000
_POLL_TIMEOUT_S = 900

_LAST_TASK: dict = {}
_ATTEMPTS: dict = {}


def _tr(text: str) -> str:
    return QCoreApplication.translate("AIAgent", text)


def register_geoai_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="generate_image",
        danger="write",
        visible=15,
        label=QT_TRANSLATE_NOOP("AIAgent", "Generate an image[: {prompt}]"),
        input_schema={
            "type": "object",
            "x-native-image": True,
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "prompt": {"type": "string", "maxLength": 2000},
                "source": {"type": "string"},
                "use_zone": {"type": "boolean"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                "crs": {"type": "string"},
                "references": {"type": "array", "items": {"type": "string"}, "maxItems": _MAX_REFERENCES},
                "mask_layer": {"type": "string"},
                "task_id": {"type": "string"},

                "markup": {"type": "string"},
            },
        },
        handler=_generate_image,
        background=lambda args: str(args.get("action") or "generate") == "generate",
        action_danger={"generation_status": "read", "cancel": "write"},
        reads_when=lambda args: str(args.get("action") or "") == "generation_status",
    ))


def _generate_image(args: dict) -> dict:
    action = str(args.get("action") or "generate")
    if action == "generation_status":
        return _status(args)
    if action == "cancel":
        return _status(args, cancel=True)
    if action == "generate":
        from ..core import switches

        if not switches.on("geoai.image"):
            return tool_error("AI image generation is disabled for this plugin build.", "EXECUTION_FAILED",
                              hint="geoai_feature_disabled")
        return _generate(args)
    return tool_error(f"Unknown action: {action}", "INVALID_ARGS", hint="image_actions", actions=list(ACTIONS))




def _outline(args: dict, hints: tuple = ("image_no_zone", "image_bad_bbox")):


    if args.get("use_zone"):
        held = zone_of_interest.read_zone()
        moved = zone_of_interest.to_crs(held.geometry, held.crs, _canvas_crs()) if held is not None else None
        if moved is None or moved.isEmpty():
            return tool_error("No zone of interest is set in this project.", "INVALID_ARGS", hint=hints[0])
        return moved
    if args.get("bbox") is not None:
        box = _bbox_rect(args.get("bbox"))
        crs, named = read_crs(args)
        if box is not None and not box.isEmpty():

            refusal = ground_refusal(QgsGeometry.fromRect(box), crs, named, "The image was not made",
                                     str(args.get("crs") or ""))
            if refusal is not None:
                facts = {k: v for k, v in refusal.items() if k not in ("error", "code", "suggestion")}
                return tool_error(refusal["error"], refusal["code"], **facts)
        moved = _to_canvas_crs(QgsGeometry.fromRect(box), crs) if box is not None and not box.isEmpty() \
            and crs.isValid() else None
        if moved is None:
            return tool_error("bbox must be [xmin, ymin, xmax, ymax] in a CRS QGIS knows.", "INVALID_ARGS",
                              hint=hints[1])
        return moved
    return None



_WORLD_PROVIDERS = ("wms", "xyz", "wcs", "arcgismapserver", "vectortile", "mbtilesvectortiles")


def _misses(layer, rect) -> bool:


    if layer.providerType() in _WORLD_PROVIDERS:
        return False
    try:
        extent = layer_order.extent_known(layer)
        if extent is None or extent.isEmpty():
            return False


        inside = zone_of_interest.to_crs(QgsGeometry.fromRect(rect), _canvas_crs(), layer.crs())
        if inside is None or inside.isEmpty():
            return False
        if not inside.boundingBox().intersects(extent):
            return True
        if not isinstance(layer, QgsVectorLayer) or layer_order.is_remote_vector(layer):
            return False


        request = feature_request(attributes=[], geometry=False).setFilterRect(inside.boundingBox())
        return first_feature(layer, request) is None
    except Exception:  # noqa: BLE001
        return False


def _grid_for(outline, source_layer):


    canvas = _canvas_crs()
    if source_layer is not None and source_layer.customProperty(place.AI_MARK):
        inside = zone_of_interest.to_crs(outline, canvas, source_layer.crs()) if outline is not None else None
        return grid.of_result(source_layer, inside), "ai_image"
    if outline is not None:
        return grid.around(outline.boundingBox(), canvas, outline), "zone"
    map_canvas = iface.mapCanvas() if iface is not None else None
    if map_canvas is None:
        raise RuntimeError("No map canvas is available.")
    view = map_canvas.extent()
    if source_layer is not None:
        own = _to_canvas_crs(QgsGeometry.fromRect(source_layer.extent()), source_layer.crs())

        if own is not None and not own.boundingBox().contains(view):
            return grid.around(own.boundingBox(), canvas), "layer"
    return grid.around(view, canvas), "view"


def _layers_of(args: dict) -> tuple:

    if args.get("source"):
        source_layer = resolve_layer(str(args["source"]))
        return source_layer, [source_layer] if source_layer is not None else []
    zone_layer = zone_of_interest.zone_layer()
    map_canvas = iface.mapCanvas() if iface is not None else None
    if map_canvas is None:
        return None, []
    return None, [layer for layer in map_canvas.layers() if zone_layer is None or layer.id() != zone_layer.id()]


def _scaled_rings(rings: tuple, image_grid, image) -> tuple:

    sx, sy = image.width() / image_grid.width, image.height() / image_grid.height
    return tuple(tuple((x * sx, y * sy) for x, y in ring) for ring in rings)


def _rings_at(image_grid, image) -> tuple:

    return _scaled_rings(image_grid.rings, image_grid, image)


def _polygons_in_grid(layer: QgsVectorLayer, image_grid) -> list:

    from qgis.core import QgsCoordinateTransform, QgsProject

    from ..core.feature_requests import feature_request

    if layer.geometryType() != QgsWkbTypes.GeometryType.PolygonGeometry:
        return []
    move = QgsCoordinateTransform(layer.crs(), image_grid.crs, QgsProject.instance())
    back = QgsCoordinateTransform(image_grid.crs, layer.crs(), QgsProject.instance())
    box = QgsGeometry.fromRect(image_grid.rectangle)
    request = feature_request(attributes=[]).setFilterRect(back.transformBoundingBox(image_grid.rectangle))
    shapes: list = []
    for feature in layer.getFeatures(request):
        shape = feature.geometry()
        if shape.isNull() or shape.transform(move) != 0:
            continue
        shape = shape.intersection(box)
        if shape.isEmpty() or shape.type() != QgsWkbTypes.GeometryType.PolygonGeometry:
            continue
        shapes.append(shape)
    return shapes


def _mask_rings(layer: QgsVectorLayer, image_grid) -> tuple:

    shapes = _polygons_in_grid(layer, image_grid)
    if not shapes:
        return ()

    area = QgsGeometry.unaryUnion(shapes)
    return grid._pixel_rings(area, image_grid.extent, image_grid.width, image_grid.height)


def _references_of(args: dict) -> list:

    return [resolve_layer(str(name)) for name in (args.get("references") or [])[:_MAX_REFERENCES]]


def _zone_km2(outline, image_grid) -> float | None:


    if outline is not None:
        return zone_of_interest.area_km2(outline, _canvas_crs()) or None
    ground = image_grid.ground_resolution_m()
    return ground * ground * image_grid.width * image_grid.height / 1e6 if ground else None


def preview(args: dict, long_side: int):




    outline = _outline(args)
    if isinstance(outline, dict):
        return None
    source_layer, layers = _layers_of(args)
    if not layers:
        return None
    image_grid, _followed = _grid_for(outline, source_layer)
    if image_grid is None:
        return None
    facts = [_tr("1 image")]
    size = image_grid.scaled(long_side)
    edited = source_layer.name() if source_layer is not None else \
        _tr("{n} visible layers").format(n=len(layers)) if len(layers) > 1 else layers[0].name()
    drawn = capture.settings(layers, image_grid, size)
    roles = [(edited, "edited", drawn, [layer.id() for layer in layers])]
    roles += [(layer.name(), "reference", capture.reference(layer, image_grid, size), [layer.id()])
              for layer in _references_of(args) if layer is not None]
    return image_grid, drawn, " · ".join(facts), roles


def _plan(args: dict) -> dict:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return tool_error("prompt is required.", "INVALID_ARGS", hint="image_no_prompt")
    auth = stored_auth_header()
    if not auth:
        return tool_error("Not signed in to TerraLab.", "AUTH_REQUIRED", hint="image_signed_out")
    mask_layer = None
    if args.get("mask_layer"):
        mask_layer = resolve_layer(str(args["mask_layer"]))
        if not isinstance(mask_layer, QgsVectorLayer):
            return layer_not_found(str(args["mask_layer"]))
    outline = _outline(args)
    if isinstance(outline, dict) and mask_layer is not None and not args.get("bbox"):
        outline = None
    if isinstance(outline, dict):
        return outline
    if outline is None and mask_layer is not None:

        own = _to_canvas_crs(QgsGeometry.fromRect(mask_layer.extent()), mask_layer.crs())
        if own is not None and not own.isEmpty():
            outline = QgsGeometry.fromRect(own.boundingBox())
    source_layer, layers = _layers_of(args)
    if source_layer is None and args.get("source"):
        return layer_not_found(str(args["source"]))
    if not layers:
        return tool_error("No visible layer to generate from.", "INVALID_ARGS", hint="image_nothing_to_render")
    references = _references_of(args)
    for name, layer in zip(args.get("references") or [], references):
        if layer is None:
            return layer_not_found(str(name))
    image_grid, followed = _grid_for(outline, source_layer)
    if followed == "zone" and not args.get("use_zone"):
        followed = "bbox"
    if image_grid is None:
        return tool_error("The zone has no area.", "INVALID_ARGS", hint="image_bad_bbox")
    if followed in ("zone", "bbox") and source_layer is not None and _misses(source_layer, image_grid.rectangle):
        return tool_error(f"'{source_layer.name()}' covers none of the zone: the image would be drawn from "
                          "an empty picture.", "INVALID_ARGS", hint="image_source_outside",
                          layer=source_layer.name())
    for layer in references:
        if _misses(layer, image_grid.rectangle):
            return tool_error(f"The reference '{layer.name()}' covers none of the zone: it would be sent "
                              "as an empty picture.", "INVALID_ARGS", hint="image_reference_outside",
                              layer=layer.name())
    mask_rings = ()
    if mask_layer is not None:
        mask_rings = _mask_rings(mask_layer, image_grid)
        if not mask_rings:
            return tool_error(f"'{mask_layer.name()}' has no polygon over the picture: nothing would be edited. "
                              "It needs a polygon layer there.",
                              "INVALID_ARGS", hint="image_mask_outside", layer=mask_layer.name())
    ground = image_grid.ground_resolution_m()
    if source_layer is None:
        source_kind = "none"
    elif source_layer.customProperty(place.AI_MARK):
        source_kind = "ai_image"
    else:
        source_kind = "basemap" if source_layer.providerType() in ("wms", "xyz") else "layer"
    km2 = _zone_km2(outline, image_grid)
    facts = {"source_kind": source_kind, "zone_kind": followed, "cropped_to_zone": bool(image_grid.rings),
             "zone_km2_bucket": None if km2 is None else "lt_0_1" if km2 < 0.1 else "lt_1" if km2 < 1
             else "lt_10" if km2 < 10 else "ge_10"}
    return {
        "facts": facts,
        "prompt": prompt[:2000],
        "auth": auth,
        "grid": image_grid,
        "mask_rings": mask_rings,
        "source": capture.settings(layers, image_grid, image_grid.sent_size()),

        "source_file": source_layer.source() if source_kind == "ai_image" else "",

        "references": [(layer.name(), isinstance(layer, QgsVectorLayer),
                        capture.reference(layer, image_grid, image_grid.sent_size())) for layer in references],
        "bbox_wgs84": image_grid.bbox_wgs84(),
        "ground_resolution_m": ground,
        "parent_layer_id": source_layer.id() if source_layer is not None else "",
        "drawn_ids": [layer.id() for layer in layers],
        "layer_name": _tr("AI image: {subject}").format(subject=_short(prompt, 48)),
        "subject": file_stem(prompt, "image", cap=40),
        "run_token": layer_order.current_run(),
    }


def _short(text: str, limit: int) -> str:

    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit]
    return cut.rstrip(" ,.;:") + "…"




def _generate(args: dict) -> dict:
    context = code_runtime.current()
    chat = context.chat or context.run_id
    _ATTEMPTS[chat] = _ATTEMPTS.get(chat, 0) + 1
    facts = {"run_id": context.run_id, "chat": chat, "attempt_in_thread": _ATTEMPTS[chat],
             "started": time.monotonic(), "stage": "render"}
    try:
        answer = _submit_job(args, facts)
    except BaseException as exc:

        code = "CANCELLED" if isinstance(exc, (InterruptedError, FetchCancelled)) else "EXECUTION_FAILED"
        _report(facts, {"code": code})
        raise
    if answer.get("_error"):
        _report(facts, answer)
    return answer


def _report(facts: dict, failure: dict | None = None) -> None:


    now = time.monotonic()
    props = {key: facts.get(key) for key in (
        "run_id", "request_id", "stage", "source_kind", "zone_kind", "zone_km2_bucket", "cropped_to_zone",
        "ground_res_m", "submit_ms", "wait_ms", "place_ms", "images_left", "attempt_in_thread", "estimated_s",
        "failure_kind", "size_mismatch")}
    props.update(action="generate", ok=failure is None, resolution="2K",
                 code=str((failure or {}).get("code") or "") or None,
                 total_ms=int((now - facts["started"]) * 1000))
    telemetry.track(ev.AGENT_IMAGE_RESULT, {key: value for key, value in props.items() if value is not None})


def _submit_job(args: dict, facts: dict) -> dict:
    report_stage("render", 2, 100)
    plan = run_on_main_thread(_plan, args, timeout=20)
    if plan.get("_error"):
        return plan
    facts.update(plan["facts"])
    if plan["ground_resolution_m"]:
        facts["ground_res_m"] = round(plan["ground_resolution_m"], 1)
    sent = plan["grid"].sent_size()
    source = place.read_rgba(plan["source_file"], *sent) if plan["source_file"] else None
    if source is None or source.isNull() or (source.width(), source.height()) != sent:
        source = capture.render_drawn(plan["source"])
    if source is None:
        return tool_error("The area could not be drawn: the render stayed empty after three tries.",
                          "EXECUTION_FAILED", hint="image_render_failed")
    marks = markup.take(args.get("markup"))


    edit_rings = () if marks or plan["references"] else plan["mask_rings"]
    if edit_rings and source.width() * source.height() > _MASK_PIXELS:

        shrink = (_MASK_PIXELS / (source.width() * source.height())) ** 0.5
        source = run_on_main_thread(source.scaled, round(source.width() * shrink), round(source.height() * shrink),
                                    Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    references = []
    for name, vector, prepared in plan["references"]:

        image = capture.render(prepared) if vector else capture.render_drawn(prepared)
        data = capture.encoded(image, _REFERENCE_BYTES)[0] if image is not None and not image.isNull() else b""
        if not data:
            return tool_error(f"The reference '{name}' could not be drawn.", "EXECUTION_FAILED",
                              hint="image_render_failed", layer=name)
        references.append((name, base64.b64encode(data).decode("ascii")))
    report_stage("upload", 10, 100)
    facts["stage"] = "upload"
    site = TerraLabClient()
    auth = plan["auth"]


    marked = markup.paint(source, marks, _rings_at(plan["grid"], source)) if marks else None
    prompt = plan["prompt"]
    if marks:
        facts["marks"], facts["comments"] = markup.count(marks)
        said = markup.notes(marks)
        prompt = (prompt + "\n\n" + said)[:2000] if said else prompt
    tokens = []
    for picture in [marked or source, *([source] if marked is not None else [])]:
        sent = client.upload(site, auth, picture)
        if sent.get("error"):
            return client.refusal(sent)
        tokens.append(sent["upload_token"])
    image_grid = plan["grid"]
    wgs = plan["bbox_wgs84"]
    guidance = tokens.pop() if marked is not None else ""
    request = {
        "prompt": prompt, "upload_token": tokens[0],
        "aspect_ratio": image_grid.ratio, "bbox_wgs84": wgs,
        "bbox": dict(zip(("xmin", "ymin", "xmax", "ymax"), image_grid.extent)), "crs_authid": image_grid.crs_authid,
        "export_width": image_grid.width, "export_height": image_grid.height,
        "centroid_lat": (wgs["south"] + wgs["north"]) / 2, "centroid_lon": (wgs["west"] + wgs["east"]) / 2,
    }
    if references:


        request["context_images"] = [data for _name, data in references]
        request["context_image_meta"] = [{"kind": "layer_above", "name": name, "over_input": False}
                                         for name, _data in references]
    if edit_rings:

        sent_mask = capture.encoded(capture.zone_mask(_scaled_rings(edit_rings, image_grid, source),
                                                      (source.width(), source.height())), 0)[0]
        if sent_mask:
            request["mask_image"] = base64.b64encode(sent_mask).decode("ascii")
    if guidance:
        request["guidance_upload_token"] = guidance
        request["marks_on_input"] = True
    if plan["ground_resolution_m"]:
        request["ground_resolution_m"] = plan["ground_resolution_m"]
    report_stage("generate", 20, 100)
    facts["stage"] = "generate"
    answer = client.submit(site, auth, request)
    facts["submit_ms"] = int((time.monotonic() - facts["started"]) * 1000)
    if answer.get("error") or not answer.get("request_id"):
        return client.refusal(answer)
    facts["request_id"] = str(answer["request_id"])
    if answer.get("images_left") is not None:
        facts["images_left"] = answer["images_left"]
    facts["estimated_s"] = int(float(answer.get("estimated_time") or 30))
    job = {**plan, "facts": facts, "request_id": str(answer["request_id"]),
           "estimated_s": float(answer.get("estimated_time") or 30),
           "max_wait_s": float(answer.get("max_wait") or _POLL_TIMEOUT_S), "source_image": source,
           "quota": {key: answer.get(key) for key in ("images_left", "images_limit", "period_end")
                     if answer.get(key) is not None}}


    try:
        if is_cancelled():
            raise InterruptedError("Stopped after the submit.")
        task_id = run_on_main_thread(_start_job, job)
    except Exception:  # noqa: BLE001
        site.image_cancel(auth, job["request_id"])
        if not is_cancelled():
            raise
        return tool_error("Image cancelled.", "CANCELLED")

    return {**_running(task_id, 20, "generate"), "estimated_s": facts["estimated_s"]}


def _running(task_id: str, progress: int, stage: str) -> dict:
    return {"status": "running", "task_id": task_id, "progress": progress, "stage": stage,
            "poll": {"tool": "generate_image", "args": {"action": "generation_status", "task_id": task_id},
                     "interval_s": _POLL_S, "timeout_s": _POLL_TIMEOUT_S, "label": "Generating the image"}}


def _start_job(job: dict) -> str:
    task = ImageJob(job)
    task_id, _entry = register_task(task, "generate_image", connect=lambda _tid, entry: task.attach(entry))
    _LAST_TASK[job["facts"]["chat"]] = task_id
    return task_id


class ImageJob(QgsTask):



    def __init__(self, job: dict):
        super().__init__("AI Agent: generating an image", enum_member(QgsTask, "Flag", "CanCancel"))
        self.job = job
        self.entry: dict | None = None
        self.path = ""
        self.error: dict = {}
        self.delivered = False
        self.check: dict = {}

    def attach(self, entry: dict) -> None:
        self.entry = entry
        entry["stage"] = "generate"
        entry["progress"] = 20

    def _stage(self, stage: str, progress: int) -> None:
        if self.entry is not None:
            self.entry["stage"] = stage
        self.setProgress(progress)

    def _waited(self, seconds: float) -> None:


        share = seconds / max(5.0, self.job["estimated_s"])
        self._stage("generate", int(20 + 60 * share) if share < 1 else int(90 - 10 / share))

    def run(self) -> bool:
        job = self.job
        facts = job["facts"]
        waited = time.monotonic()
        answer = client.wait(TerraLabClient(), job["auth"], job["request_id"], job["max_wait_s"],
                             self.isCanceled, self._waited)
        status = str(answer.get("status") or "")


        if status != "completed" and (self.isCanceled() or status == "cancelled"):
            return False
        if status != "completed":
            self.error = client.refusal({**answer, "error": answer.get("error") or "The image could not be generated.",
                                         "code": answer.get("code") or "GENERATION_FAILED"})
            return False
        self.delivered = True
        facts["wait_ms"] = int((time.monotonic() - waited) * 1000)
        facts["stage"] = "download"
        self._stage("georeference", 92)
        picture = client.download(str(answer.get("image_url") or ""))
        if picture is None or picture.isNull():
            self.error = tool_error("The generated image could not be read.", "PLACE_FAILED",
                                    hint="image_place_failed")
            return False
        facts["stage"] = "place"
        if (picture.width(), picture.height()) != (job["grid"].width, job["grid"].height):

            facts["size_mismatch"] = True
        try:

            if job.get("mask_rings"):
                picture = run_on_main_thread(place.keep_outside, picture, job["source_image"], job["mask_rings"],
                                             job["grid"], timeout=60)
            merged = place.composite(picture, job["grid"])
            self.path = place.output_path(job["subject"])
            place.write_geotiff(merged, self.path, job["grid"], job["request_id"], job["prompt"])
        except Exception as exc:  # noqa: BLE001
            log_warning(f"generate_image: GeoTIFF: {exc}")
            facts["failure_kind"] = type(exc).__name__
            self.error = tool_error(f"The image could not be written: {exc}", "PLACE_FAILED",
                                    hint="image_place_failed")
            return False
        try:
            if not facts.get("size_mismatch"):
                self.check = place.source_check(job["source_image"], picture, job["ground_resolution_m"])
        except Exception as exc:  # noqa: BLE001
            log_warning(f"generate_image: source check: {exc}")
        self.setProgress(98)
        return True

    def finished(self, ok: bool) -> None:
        entry = self.entry
        if entry is None:
            return
        entry["task"] = None
        facts = self.job["facts"]
        if self.error:
            entry.update(status="error", failure=self.error, error=self.error["_error"])
            _report(facts, self.error)
            return
        if not (ok and self.delivered):
            entry["status"] = "canceled"
            _report(facts, {"code": "CANCELLED"})
            return
        job = self.job
        try:
            layer = place.add_layer(self.path, job["layer_name"], job["prompt"], job["request_id"],
                                    job["parent_layer_id"], job["run_token"], job["drawn_ids"])
        except Exception as exc:  # noqa: BLE001
            log_warning(f"generate_image: layer: {exc}")
            facts["failure_kind"] = type(exc).__name__
            failure = tool_error(f"The image layer could not be added: {exc}", "PLACE_FAILED",
                                 hint="image_place_failed")
            entry.update(status="error", failure=failure, error=failure["_error"])
            _report(facts, failure)
            return
        image_grid = job["grid"]
        ground = job["ground_resolution_m"]
        outputs = {"layer_id": layer.id(), "layer_name": layer.name(), "parent_layer_id": job["parent_layer_id"],
                   "crs": image_grid.crs_authid, "extent": list(image_grid.extent),
                   "pixels": [image_grid.width, image_grid.height], "ground_resolution_m": ground,
                   "cropped_to_zone": bool(image_grid.rings), "path": self.path, **job["quota"],
                   **({"source_check": self.check} if self.check else {})}
        entry.update(status="complete", progress=100, outputs=outputs, files_written=[self.path])
        facts["place_ms"] = int((time.monotonic() - facts["started"]) * 1000) - facts.get("submit_ms", 0) \
            - facts.get("wait_ms", 0)
        _report(facts)




def _task_id(args: dict) -> str:
    context = code_runtime.current()
    return str(args.get("task_id") or _LAST_TASK.get(context.chat or context.run_id, ""))


def _status(args: dict, *, cancel: bool = False) -> dict:
    task_id = _task_id(args)
    sync_with_qgis(task_id)
    entry = PROCESSING_TASKS.get(task_id)
    if entry is None or entry.get("algorithm") != "generate_image":
        return tool_error(f"No image job {task_id}.", "INVALID_ARGS", hint="image_unknown_task", task_id=task_id)
    status = entry.get("status")
    if status == "running":
        task = entry.get("task")
        if cancel and task is not None and not task.delivered:
            entry["status"] = "canceled"
            task.cancel()
            return {"status": "canceled", "task_id": task_id}
        return _running(task_id, int(entry.get("progress") or 20), str(entry.get("stage") or "generate"))
    entry["_consumed"], entry["_consumed_at"] = True, time.time()
    if status == "complete":
        return {"status": "complete", "task_id": task_id, **(entry.get("outputs") or {})}
    if status == "canceled":
        return {"status": "canceled", "task_id": task_id}
    failure = entry.get("failure") or tool_error(str(entry.get("error") or "The image could not be generated."),
                                                 "GENERATION_FAILED")
    return {"status": "error", "task_id": task_id, **failure, "hint": failure.get("hint") or "image_failed"}
