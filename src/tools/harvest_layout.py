# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import os
import time

from qgis.core import (
    QgsCoordinateTransform,
    QgsCsException,
    QgsExpression,
    QgsLayoutExporter,
    QgsLayoutFrame,
    QgsLayoutItemAttributeTable,
    QgsLayoutItemMap,
    QgsLayoutItemPicture,
    QgsProject,
)

from ..core import limits, net
from ..core.background import on_main_thread, run_on_main_thread
from ..core.output_paths import FORBIDDEN_CHARS, RESERVED_NAMES, safe_file_name
from ..core.qt_compat import enum_member
from ..core.security import expand_path, validate_path
from ..core.serialization import CodedText
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from . import layout_child, layout_ready, layout_scenes
from ._compat import enum_value
from .export_rules import _IMAGE_FORMATS, _dpi_for_ground, _ground_per_pixel, export_flags
from .layer_lookup import require_vector
from .layout_facts import _apply_scale
from .layout_pixel_units import PixelSizeHold
from .layout_tools import _first_map_item, _mm_point, _mm_size, _resolve_layout, _with_new_item, place_item

_PICTURE_MODES = ["zoom", "stretch", "clip", "zoom_resize_frame", "frame_to_image_size"]
_ATLAS_FORMATS = ["pdf", "png", "jpg", "tif", "svg"]



_LAYOUT_TABLE_ROWS = 20


def register_harvest_layout_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="add_layout_picture",
        danger="write",
        builds_layout_at="layout_name",
        input_schema={
            "type": "object",
            "properties": {
                "layout_name": {"type": "string"},
                "path": {"type": "string"},
                "x": {"type": "number", "minimum": -10000, "maximum": 10000},
                "y": {"type": "number", "minimum": -10000, "maximum": 10000},
                "width": {"type": "number", "minimum": 0.001, "maximum": 10000},
                "height": {"type": "number", "minimum": 0.001, "maximum": 10000},
                "resize_mode": {"type": "string", "enum": _PICTURE_MODES},
            },
            "required": ["layout_name", "path"],
        },
        handler=_add_layout_picture,
    ))

    registry.register(Tool(
        name="add_layout_table",
        danger="write",
        builds_layout_at="layout_name",
        input_schema={
            "type": "object",
            "properties": {
                "layout_name": {"type": "string"},
                "layer_name": {"type": "string"},
                "x": {"type": "number", "minimum": -10000, "maximum": 10000},
                "y": {"type": "number", "minimum": -10000, "maximum": 10000},
                "width": {"type": "number", "minimum": 0.001, "maximum": 10000},
                "height": {"type": "number", "minimum": 0.001, "maximum": 10000},
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 5000,
                             "default": _LAYOUT_TABLE_ROWS},
                "fields": {"type": "array", "items": {"type": "string"}, "maxItems": 1000},
                "filter_expression": {"type": "string"},
                "visible_only": {"type": "boolean"},
                "selected_only": {"type": "boolean"},
            },
            "required": ["layout_name", "layer_name"],
        },
        handler=_add_layout_table,
    ))

    registry.register(Tool(
        name="configure_atlas",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "layout_name": {"type": "string"},
                "coverage_layer": {"type": "string"},
                "enabled": {"type": "boolean"},
                "page_name_expression": {"type": "string"},
                "filter_expression": {"type": "string"},
                "sort_expression": {"type": "string"},
                "sort_ascending": {"type": "boolean"},
                "drive_maps": {"type": "boolean"},
                "margin": {"type": "number", "minimum": 0, "maximum": 100},
                "hide_coverage": {"type": "boolean"},
                "scale": {"type": "number", "minimum": 1, "maximum": 1000000000},
            },
            "required": ["layout_name", "coverage_layer"],
        },
        handler=_configure_atlas,
    ))

    registry.register(Tool(
        name="export_atlas",
        long_main=True,
        danger="destructive",
        render_size="held",
        writes_at=("output_path",),
        input_schema={
            "type": "object",
            "x-dpi-at-ceiling": True,
            "properties": {
                "layout_name": {"type": "string"},
                "output_path": {"type": "string"},
                "format": {"type": "string", "enum": _ATLAS_FORMATS},
                "dpi": {"type": "integer", "minimum": 10, "maximum": 600},
                "scale": {"type": "number", "minimum": 1, "maximum": 1000000000},
                "meters_per_pixel": {"type": "number", "exclusiveMinimum": 0},
                "filename_expression": {"type": "string"},
                "overwrite": {"type": "boolean"},
                "single_file": {"type": "boolean"},
            },
            "required": ["layout_name", "output_path"],
        },
        handler=_export_atlas,
        background=layout_child.separate_atlas,
        replaces_on_main=True,
        prepare=_prepare_atlas,
    ))


def _layout_success():
    return enum_value((QgsLayoutExporter, "Success"), (QgsLayoutExporter, "ExportResult.Success"))


def _export_failed(result) -> bool:
    success = _layout_success()
    try:
        return int(result) != int(success)
    except (TypeError, ValueError):
        return result != success


def _expression_error(text, field_name: str):

    if not isinstance(text, str) or not text.strip():
        return None
    expression = QgsExpression(text)
    if not expression.hasParserError():
        return None
    return tool_error(f"{field_name} does not parse: {expression.parserErrorString()}",
                      "INVALID_ARGS", hint="expression_quoting")


def _layout_or_error(name: str):

    layout, error = _resolve_layout(name)
    if error and not error.get("hint"):
        error["hint"] = "layout_not_found"
    return layout, error



_PICTURE_MODE_MEMBERS = {"zoom": "Zoom", "stretch": "Stretch", "clip": "Clip",
                         "zoom_resize_frame": "ZoomResizeFrame", "frame_to_image_size": "FrameToImageSize"}


def _box_from_args(args: dict, width: float, height: float) -> dict:

    return {"x": args.get("x", 10), "y": args.get("y", 10),
            "width": args.get("width", width), "height": args.get("height", height)}


def _put_on_page(item, box: dict) -> None:
    item.attemptMove(_mm_point(box["x"], box["y"]))
    item.attemptResize(_mm_size(box["width"], box["height"]))


def _add_layout_picture(args: dict) -> dict:
    layout, error = _layout_or_error(args["layout_name"])
    if error:
        return error
    path = expand_path(args["path"])
    if not os.path.isfile(path):
        return tool_error(f"Picture file not found: {path}", "INVALID_ARGS", hint="layout_picture_missing")

    member = _PICTURE_MODE_MEMBERS[args.get("resize_mode") or "zoom"]
    resize_mode = enum_value((QgsLayoutItemPicture, member), (QgsLayoutItemPicture, f"ResizeMode.{member}"))
    picture = QgsLayoutItemPicture(layout)
    picture.setPicturePath(path)
    if resize_mode is not None:
        picture.setResizeMode(resize_mode)
    box = _box_from_args(args, 30, 30)
    _put_on_page(picture, box)
    layout.addLayoutItem(picture)
    placement = place_item(layout, picture, box, resizable=True)

    summary = _with_new_item(layout, picture)
    summary.update(placement)
    summary["path"] = path
    if hasattr(picture, "isMissingImage") and picture.isMissingImage():
        summary["warning"] = "QGIS could not read the image; check the file format"
    return summary


def _table_filter(args: dict, layer):






    parts = []
    if args.get("filter_expression"):
        parts.append(f"({args['filter_expression']})")
    if args.get("selected_only"):
        selected = list(layer.selectedFeatureIds())
        parts.append("$id IN (" + ",".join(str(fid) for fid in selected) + ")" if selected else "FALSE")
    return " AND ".join(parts) if parts else None


def _add_layout_table(args: dict) -> dict:
    layout, error = _layout_or_error(args["layout_name"])
    if error:
        return error
    layer, error = require_vector(args["layer_name"])
    if error:
        return error

    columns = list(args.get("fields") or [])
    fields = layer.fields()
    missing = [name for name in columns if fields.indexOf(name) < 0]
    if missing:
        return tool_error(f"Unknown field(s) {missing} on layer {layer.name()!r}", "INVALID_ARGS",
                          f"Available: {fields.names()}")


    problem = _expression_error(args.get("filter_expression"), "filter_expression")
    if problem:
        return problem
    follow_map = None
    if args.get("visible_only"):
        follow_map = _first_map_item(layout)
        if follow_map is None:
            return tool_error("visible_only needs a map frame in the layout", "INVALID_ARGS", hint="layout_no_map")

    feature_filter = _table_filter(args, layer)
    max_rows = int(args.get("max_rows") or _LAYOUT_TABLE_ROWS)
    box = _box_from_args(args, 180, 80)
    table = QgsLayoutItemAttributeTable.create(layout)

    layout.addMultiFrame(table)
    table.setVectorLayer(layer)
    table.setMaximumNumberOfFeatures(max_rows)
    if columns:
        table.setDisplayedFields(columns)
    if feature_filter is not None:
        table.setFilterFeatures(True)
        table.setFeatureFilter(feature_filter)
    if follow_map is not None:
        table.setMap(follow_map)
        table.setDisplayOnlyVisibleFeatures(True)


    frame = QgsLayoutFrame(layout, table)
    _put_on_page(frame, box)
    table.addFrame(frame)
    placement = place_item(layout, frame, box, resizable=True)

    summary = _with_new_item(layout, frame)
    summary.update(placement)
    summary["table_uuid"] = table.uuid()
    summary["layer"] = layer.name()
    summary["max_rows"] = table.maximumNumberOfFeatures()
    return summary


def _configure_atlas(args: dict) -> dict:
    layout, error = _layout_or_error(args["layout_name"])
    if error:
        return error
    layer, error = require_vector(args["coverage_layer"])
    if error:
        return error



    for key in ("filter_expression", "sort_expression", "page_name_expression"):
        problem = _expression_error(args.get(key), key)
        if problem:
            return problem

    atlas = layout.atlas()
    atlas.setEnabled(bool(args.get("enabled", True)))
    atlas.setCoverageLayer(layer)
    atlas.setHideCoverage(bool(args.get("hide_coverage", False)))
    if args.get("page_name_expression"):
        atlas.setPageNameExpression(args["page_name_expression"])
    refusal = _apply_atlas_filter(atlas, args)
    if refusal:
        return refusal
    _apply_atlas_sort(atlas, args)
    driven = _follow_atlas(layout, args.get("margin", 0.1)) if args.get("drive_maps", True) else 0







    wanted_scale = args.get("scale")
    if wanted_scale is not None:
        _changed, scale_error = _apply_atlas_scale(layout, wanted_scale, args["layout_name"])
        if scale_error:
            return scale_error

    atlas.updateFeatures()
    summary = {
        "layout": layout.name(),
        "coverage_layer": layer.name(),
        "enabled": atlas.enabled(),
        "count": atlas.count(),
        "driven_maps": driven,
        "page_names": _leading_page_names(atlas, 5),
    }
    if driven == 0:
        summary["note"] = coded_fact(hint="atlas_no_driven_frame")
    if wanted_scale is not None:
        summary["scale"] = int(wanted_scale)
        summary["scale_mode"] = "fixed"
    return summary


def _is_blank_given(args: dict, key: str) -> bool:

    return key in args and not str(args[key] or "").strip()


def _apply_atlas_filter(atlas, args: dict):





    if _is_blank_given(args, "filter_expression"):
        atlas.setFilterFeatures(False)
        atlas.setFilterExpression("")
        return None
    expression = args.get("filter_expression")
    if not expression:
        return None
    atlas.setFilterFeatures(True)

    answer = atlas.setFilterExpression(expression)
    if isinstance(answer, (list, tuple)):
        accepted, message = answer[0], answer[1]
    else:
        accepted, message = bool(answer), ""
    if accepted:
        return None
    atlas.setFilterFeatures(False)
    return tool_error(f"Invalid filter_expression: {message}", "INVALID_ARGS", hint="atlas_expression_check")


def _apply_atlas_sort(atlas, args: dict) -> None:

    if _is_blank_given(args, "sort_expression"):
        atlas.setSortFeatures(False)
    elif args.get("sort_expression"):
        atlas.setSortFeatures(True)
        atlas.setSortExpression(args["sort_expression"])
        atlas.setSortAscending(bool(args.get("sort_ascending", True)))


def _frames_keep_their_box(layout) -> None:




    coverage = layout.atlas().coverageLayer()
    if coverage is None:
        return
    for frame in layout.items():
        if not isinstance(frame, QgsLayoutItemMap) or not frame.atlasDriven() or not frame.extent().isEmpty():
            continue
        try:
            box = QgsCoordinateTransform(coverage.crs(), frame.crs(), QgsProject.instance()).transformBoundingBox(
                coverage.extent())
        except QgsCsException:
            continue
        if box.width() <= 0 or box.height() <= 0:
            box = box.buffered(max(box.width(), box.height(), 1.0))
        if box.isFinite():
            frame.zoomToExtent(box)


def _follow_atlas(layout, margin) -> int:

    fraction = float(margin)

    if fraction > 1.0:
        fraction = fraction / 100.0
    auto = enum_value((QgsLayoutItemMap, "Auto"), (QgsLayoutItemMap, "AtlasScalingMode.Auto"))
    frames = [item for item in layout.items() if isinstance(item, QgsLayoutItemMap)]
    for frame in frames:
        frame.setAtlasDriven(True)
        if auto is not None:
            frame.setAtlasScalingMode(auto)
        frame.setAtlasMargin(fraction)
    _frames_keep_their_box(layout)
    return len(frames)


def _leading_page_names(atlas, limit: int) -> list:

    names = []
    for page in range(min(atlas.count(), limit)):
        try:
            name = atlas.nameForPage(page)
        except Exception:  # noqa: BLE001
            break
        if name:
            names.append(name)
    return names


def _apply_atlas_scale(layout, wanted_scale, layout_name: str):







    driven = [item for item in layout.items()
              if isinstance(item, QgsLayoutItemMap) and item.atlasDriven()]
    if not driven:
        return [], tool_error(
            f"Layout '{layout_name}' has no map driven by the atlas, so there is no map to hold "
            "that scale.",
            "INVALID_ARGS", hint="atlas_no_driven_map",
        )
    fixed_mode = enum_value((QgsLayoutItemMap, "Fixed"), (QgsLayoutItemMap, "AtlasScalingMode.Fixed"))
    changed = []
    for item in driven:
        prev_mode = item.atlasScalingMode()
        prev_scale = item.scale()
        applied = _apply_scale(item, wanted_scale, layout_name)
        if isinstance(applied, dict):
            _restore_atlas_scale(changed)
            return [], applied
        if fixed_mode is not None:
            item.setAtlasScalingMode(fixed_mode)
        changed.append((item, prev_mode, prev_scale))
    return changed, None


def _restore_atlas_scale(changed) -> None:



    for item, prev_mode, prev_scale in changed:
        try:
            item.setAtlasScalingMode(prev_mode)
            item.setScale(prev_scale)
        except (RuntimeError, AttributeError):
            pass


def _atlas_dpi_for_ground(layout, atlas, fmt: str, metres, max_dpi: int):







    if fmt not in _IMAGE_FORMATS:
        return tool_error(f"meters_per_pixel sets the pixel size of an image, and {fmt} is not one.",
                          "INVALID_ARGS", hint="layout_ground_size_format")
    reference = layout.referenceMap()
    if reference is None:
        return tool_error(f"Layout '{layout.name()}' has no map item, so a pixel size on the ground has no dpi.",
                          "INVALID_ARGS", hint="atlas_ground_size_needs_map")
    exporter = QgsLayoutExporter(layout)
    widths = []

    def widest() -> float:
        if not atlas.beginRender():
            return 0.0
        try:
            for index in range(atlas.count()):
                if not atlas.seekTo(index):
                    break
                size = _ground_per_pixel(exporter, reference, 100)[0]
                if size > 0:
                    widths.append(size)
        finally:
            atlas.endRender()
        return max(widths, default=0.0)

    dpi = _dpi_for_ground(exporter, reference, metres, max_dpi, measure=widest)
    if isinstance(dpi, dict):
        return dpi
    finest, coarsest = min(widths) * 100.0 / dpi, max(widths) * 100.0 / dpi
    facts = {"meters_per_pixel": round(coarsest, 4)}
    if coarsest > finest * 1.01:
        facts["meters_per_pixel_range"] = [round(finest, 4), round(coarsest, 4)]
        facts["meters_per_pixel_note"] = coded_fact(hint="atlas_pixel_size_varies")
    return dpi, facts


def _atlas_dpi(args: dict) -> tuple:







    max_dpi = int(limits.current("MAX_RENDER_DPI"))
    requested = int(args.get("dpi") or min(300, max_dpi))
    return max(10, min(requested, max_dpi)), requested, max_dpi


def atlas_view(args: dict):







    layout = QgsProject.instance().layoutManager().layoutByName(str(args.get("layout_name") or ""))
    atlas = layout.atlas() if layout is not None and hasattr(layout, "atlas") else None
    if (atlas is None or not atlas.enabled() or atlas.coverageLayer() is None
            or args.get("meters_per_pixel") is not None):
        return None
    fmt = (args.get("format") or "pdf").lower()
    dpi = _atlas_dpi(args)[0]
    wanted = args.get("scale")

    def scale_setter(target):
        _apply_atlas_scale(target, wanted, target.name())

    return layout_ready.paint_dpi(fmt, dpi), export_flags(fmt), (scale_setter if wanted is not None else None)


def _prepare_atlas(args: dict):
    return layout_ready.prepare_atlas(args, None if layout_child.separate_atlas(args) else atlas_view(args))


def _export_atlas(args: dict) -> dict:
    if not on_main_thread():
        return _export_atlas_in_separate_qgis(args)
    return _drive_atlas(_export_atlas_steps(args, separate=False))


def _atlas_step(steps, sent):

    try:
        return "child", steps.send(sent)
    except StopIteration as stop:
        return "done", stop.value


def _drive_atlas(steps) -> dict:
    try:
        steps.send(None)
    except StopIteration as stop:
        return stop.value
    raise RuntimeError("a main-thread atlas export asked for a separate QGIS")


def _export_atlas_in_separate_qgis(args: dict) -> dict:

    steps = _export_atlas_steps(args, separate=True)
    step = run_on_main_thread(_atlas_step, steps, None, timeout=120)
    if step[0] == "done":
        return step[1]
    budget = float(limits.current("CALL_MAX_SECONDS_BACKGROUND")) * 0.8
    report = layout_child.run(step[1], net.current_cancel_check(), budget)
    return run_on_main_thread(_atlas_step, steps, report, timeout=120)[1]


def _export_atlas_steps(args: dict, separate: bool):


    ready = layout_ready.take("atlas:" + str(args.get("layout_name") or ""))
    try:
        return (yield from _export_atlas_with(args, ready, separate))
    finally:
        layout_ready.discard(ready)


def _atlas_in_separate_qgis(layout, fmt: str, dpi: int, one_pdf: bool, folder_base: str):

    held = PixelSizeHold(layout, dpi)
    started = time.monotonic()
    try:
        copy = layout_child.write_copy()
    except Exception as exc:  # noqa: BLE001
        held.restore()
        return {"drawn": False, "reason": f"project copy not written: {exc}"}, None
    held_units = held.report()
    held.restore()
    copy_s = round(time.monotonic() - started, 2)
    staged = os.path.join(os.path.dirname(copy), "atlas.pdf" if one_pdf else "atlas_pages")
    job = {
        "project_path": copy,
        "layout_name": layout.name(),
        "format": fmt,
        "output_path": staged,
        "dpi": dpi,
        "simplify_for_print": False,
        "settings": layout_child.settings(),
        "keep_layers": layout_child.keep_layers(layout),
        "atlas": {"mode": "one_pdf" if one_pdf else "folder", "base_name": folder_base},
    }
    report = yield job
    report = report if isinstance(report, dict) else {}
    kept = ("init_s", "read_s", "export_s", "wall_s", "layers_left_out", "layouts_left_out")
    facts = {"copy_s": copy_s, **{key: report[key] for key in kept if report.get(key)}}
    if report.get("stopped"):
        return {"drawn": False, "stopped": True, **facts}, None
    success = enum_member(QgsLayoutExporter, "ExportResult", "Success")
    success = int(getattr(success, "value", success))
    if report.get("ok") and report.get("result") == success:
        return {"drawn": True, "staged": staged, "pixel_units": held_units, **facts}, True
    reason = str(report.get("error") or report.get("error_text") or f"export result {report.get('result')}")
    out = {"drawn": False, "reason": reason[:300], **facts}
    if report.get("timed_out"):
        out["timed_out"] = True
    if report.get("crashed"):
        out["crashed"] = True
    return out, None


def _place_atlas_child_output(job: dict, child_info: dict, one_pdf: bool, already_there: set, page_names: list):

    staged = child_info["staged"]
    pixel_units = child_info.get("pixel_units")
    facts = {k: v for k, v in child_info.items() if k not in ("staged", "pixel_units")}
    target, fmt, dpi = job["path"], job["fmt"], job["dpi"]
    if one_pdf:
        pages = job["atlas"].count()
        if not os.path.exists(staged):
            return None
        try:
            facts["placed"] = layout_child.put_in_place(staged, target)
        except OSError as exc:
            facts["drawn"] = False
            facts["reason"] = f"the atlas PDF could not take the place of {target}: {exc}"
            return None
        written = {"exported": target, "format": fmt, "dpi": dpi, "pages": pages,
                   "file_size": os.path.getsize(target), "separate_qgis": facts}
        if job["scale"] is not None:
            written["scale"] = int(job["scale"])
        if pixel_units:
            written["pixel_units"] = pixel_units
        written.update(job["at_ceiling"])
        return written
    if not os.path.isdir(staged):
        return None
    with os.scandir(staged) as entries:
        produced = sorted(entry.name for entry in entries if entry.is_file())
    if not produced:
        return None
    placed = []
    try:
        for name in produced:
            placed.append(layout_child.put_in_place(os.path.join(staged, name), os.path.join(target, name)))
    except OSError as exc:
        facts["drawn"] = False
        facts["reason"] = f"an atlas page could not be moved into {target}: {exc}"
        return None
    facts["placed"] = placed[0] if len(set(placed)) == 1 else "mixed"
    written = _atlas_files(job, page_names, already_there, pixel_units, produced)
    written["separate_qgis"] = facts
    return written


def _export_atlas_with(args: dict, ready, separate: bool = False):
    layout, error = _layout_or_error(args["layout_name"])
    if error:
        return error
    atlas = layout.atlas()
    if not atlas.enabled() or atlas.coverageLayer() is None:
        return tool_error("Atlas not enabled on this layout", "INVALID_ARGS", hint="atlas_not_enabled")

    output_path = expand_path(args["output_path"])
    fmt = (args.get("format") or "pdf").lower()
    dpi, requested, max_dpi = _atlas_dpi(args)


    at_ceiling = ({"dpi_note": f"Exported at {dpi} dpi, this computer's ceiling at the moment, rather "
                               f"than {requested}.", "dpi_lowered_from": requested}
                  if requested > max_dpi and args.get("meters_per_pixel") is None else {})
    path_error = validate_path(output_path, write=True)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS",
                          hint="" if isinstance(path_error, CodedText) else "layout_path_writable",
                          param="output_path")

    if args.get("filename_expression"):
        outcome = atlas.setFilenameExpression(args["filename_expression"])
        ok, detail = (outcome[0], outcome[1]) if isinstance(outcome, (list, tuple)) else (bool(outcome), "")
        if not ok:
            return tool_error(f"Invalid filename_expression: {detail}", "INVALID_ARGS",
                              hint="atlas_filename_expression")
    atlas.updateFeatures()
    if atlas.count() == 0:
        return tool_error("The atlas has no page: the coverage layer is empty or the filter matches nothing",
                          "INVALID_ARGS", hint="atlas_no_pages")

    _frames_keep_their_box(layout)
    wanted_scale = args.get("scale")
    scale_changed = []
    if wanted_scale is not None:
        scale_changed, scale_error = _apply_atlas_scale(layout, wanted_scale, layout.name())
        if scale_error:
            return scale_error

    ground = {}
    if args.get("meters_per_pixel") is not None:
        planned = _atlas_dpi_for_ground(layout, atlas, fmt, args["meters_per_pixel"], max_dpi)
        if isinstance(planned, dict):
            _restore_atlas_scale(scale_changed)
            return planned
        dpi, ground = planned

    one_pdf = fmt == "pdf" and args.get("single_file") is not False
    page_names, already_there, base_name = [], set(), ""
    if separate and one_pdf:
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
    elif separate:
        prepared, refusal = _atlas_folder(output_path, fmt, atlas, layout)
        if refusal:
            _restore_atlas_scale(scale_changed)
            return refusal
        page_names, already_there, base_name = prepared

    if (ready is not None and (ready["stopped"] or ready["unfinished"])
            and ready["dpi"] == layout_ready.paint_dpi(fmt, dpi)):


        _restore_atlas_scale(scale_changed)
        if ready["stopped"]:
            return tool_error("The atlas export was stopped while its maps were being drawn; no file was "
                              "written.", "CANCELLED")
        late = ready["unfinished"]
        return tool_error(f"The maps of the atlas of '{layout.name()}' did not finish drawing in the time a "
                          f"call has, so nothing was exported. Still drawing: {', '.join(late[:6])}.",
                          "TIMEOUT", hint="atlas_export_not_drawn", slow_layers=late)
    job = {"layout": layout, "atlas": atlas, "path": output_path, "fmt": fmt, "dpi": dpi,
           "scale": wanted_scale, "at_ceiling": at_ceiling, "ground": ground, "ready": ready}
    separate_info = None
    if separate:
        separate_info, ok = yield from _atlas_in_separate_qgis(layout, fmt, dpi, one_pdf, base_name)
        if separate_info.get("stopped"):
            _restore_atlas_scale(scale_changed)
            return tool_error("The atlas export was stopped while its pages were being drawn; no file was written.",
                              "CANCELLED")
        if separate_info.get("timed_out") or separate_info.get("crashed"):
            _restore_atlas_scale(scale_changed)
            code = "TIMEOUT" if separate_info.get("timed_out") else "EXECUTION_FAILED"
            why = separate_info.get("reason") or ("timed out" if separate_info.get("timed_out") else "crashed")
            return tool_error(
                f"Atlas export of '{layout.name()}' stopped in the isolated QGIS worker ({why}). "
                "Lower the DPI or filter the atlas coverage layer to fewer pages before retrying.",
                code, hint="atlas_export_child_failed",
                separate_qgis={k: v for k, v in separate_info.items() if k not in ("staged", "pixel_units")})
        if ok:
            placed_outcome = _place_atlas_child_output(job, separate_info, one_pdf, already_there, page_names)
            if placed_outcome is not None:
                return placed_outcome
    ended_by = layout_scenes.load(layout, dpi)
    if ended_by:
        _restore_atlas_scale(scale_changed)
        return layout_scenes.refusal(ended_by, layout)
    if one_pdf:
        outcome = _atlas_to_one_pdf(job)
    else:
        outcome = _atlas_to_folder(job)
    if separate_info and isinstance(outcome, dict):
        outcome["separate_qgis"] = {k: v for k, v in separate_info.items()
                                    if k not in ("staged", "pixel_units")}
    if "_error" in outcome:

        _restore_atlas_scale(scale_changed)
    return outcome


def _atlas_writer(job: dict, base: str):

    atlas, dpi, fmt = job["atlas"], job["dpi"], job["fmt"]
    if fmt == "pdf":


        pdf = QgsLayoutExporter.PdfExportSettings()
        pdf.dpi = dpi
        return lambda: QgsLayoutExporter.exportToPdfs(atlas, base, pdf)
    if fmt == "svg":
        svg = QgsLayoutExporter.SvgExportSettings()
        svg.dpi = dpi
        return lambda: QgsLayoutExporter.exportToSvg(atlas, base, svg)
    image = QgsLayoutExporter.ImageExportSettings()
    image.dpi = dpi
    return lambda: QgsLayoutExporter.exportToImage(atlas, base, fmt, image)


def _atlas_to_one_pdf(job: dict) -> dict:

    target, dpi = job["path"], job["dpi"]
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    pdf = QgsLayoutExporter.PdfExportSettings()
    pdf.dpi = dpi
    (code, message), pixel_units = _held_export(
        job, lambda: QgsLayoutExporter.exportToPdf(job["atlas"], target, pdf))
    if _export_failed(code):
        return tool_error(f"Atlas export failed: {message or code}")
    if not os.path.exists(target):
        return tool_error(f"Export reported success but no file was found at {target}")
    written = {"exported": target, "format": job["fmt"], "dpi": dpi, "pages": job["atlas"].count(),
               "file_size": os.path.getsize(target)}
    if job["scale"] is not None:
        written["scale"] = int(job["scale"])
    if pixel_units:
        written["pixel_units"] = pixel_units
    written.update(job["at_ceiling"])
    return written


def _atlas_folder(folder, fmt, atlas, layout):

    if os.path.exists(folder) and not os.path.isdir(folder):
        what = "PDF" if fmt == "pdf" else "image"
        return None, tool_error(f"Atlas {what} output_path is not a folder: {folder}", "INVALID_ARGS",
                                hint="atlas_output_not_folder")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return None, tool_error(f"Could not create atlas output folder {folder}: {exc}", "EXECUTION_FAILED")




    page_names, refusal = _atlas_page_names(atlas)
    if refusal:
        return None, refusal
    already_there = set(os.listdir(folder))

    return (page_names, already_there, safe_file_name(layout.name(), "layout")), None


def _atlas_to_folder(job: dict) -> dict:

    folder, fmt, atlas = job["path"], job["fmt"], job["atlas"]
    prepared, refusal = _atlas_folder(folder, fmt, atlas, job["layout"])
    if refusal:
        return refusal
    page_names, already_there, base_name = prepared
    base = os.path.join(folder, base_name)
    (code, message), pixel_units = _held_export(job, _atlas_writer(job, base))
    if _export_failed(code):
        return tool_error(f"Atlas export failed: {message or code}")
    return _atlas_files(job, page_names, already_there, pixel_units)


def _atlas_files(job, page_names, already_there, pixel_units, produced=None):
    folder, fmt, pages = job["path"], job["fmt"], job["atlas"].count()
    if produced is None:
        with os.scandir(folder) as entries:
            new_files = sorted(e.name for e in entries if e.name not in already_there and e.is_file())
    else:

        existing = {os.path.normcase(name) for name in already_there}
        new_files = [name for name in produced if os.path.normcase(name) not in existing]
    kind = "pdf" if fmt == "pdf" else "image"


    written = {"exported": folder, "format": fmt, "dpi": job["dpi"], "pages": pages,
               "files": [{"path": os.path.join(folder, name), "kind": kind} for name in new_files[:20]],
               "file_count": len(new_files)}
    if page_names:
        written["page_names"] = page_names[:20]
    if len(new_files) != pages:


        written["file_count_note"] = (f"{pages} pages were rendered and {len(new_files)} file names are "
                                      f"new in the folder; the rest replaced files that were already there.")
    if job["scale"] is not None:
        written["scale"] = int(job["scale"])
    written.update(job["ground"])
    written.update(job["at_ceiling"])
    if pixel_units:
        written["pixel_units"] = pixel_units
    return written


def _held_export(job: dict, run):


    layout, dpi = job["layout"], job["dpi"]
    held = PixelSizeHold(layout, dpi)
    try:
        answer = layout_ready.drawn(layout, job.get("ready"), run, layout_ready.paint_dpi(job["fmt"], dpi))
    finally:
        held.restore()
    return answer, held.report()


def _atlas_page_names(atlas) -> tuple:













    try:
        if not (atlas.filenameExpression() or "").strip():
            return [], None
    except Exception:  # nosec B110
        pass
    try:
        count = int(atlas.count())
    except Exception:  # noqa: BLE001
        return [], None
    max_pages = 500
    if count > max_pages:
        return [], tool_error(
            f"This atlas has {count:,} pages, above the {max_pages}-page safety cap for one export. "
            "Set a filter_expression on the atlas to export a smaller subset.",
            "INVALID_ARGS", hint="atlas_too_many_pages", pages=count, max_pages=max_pages)

    names = []
    try:
        if not atlas.beginRender():
            return [], None
        try:
            for index in range(count):
                if not atlas.seekTo(index):
                    break
                names.append(str(atlas.currentFilename() or ""))
        finally:
            atlas.endRender()
    except Exception as exc:  # noqa: BLE001


        return [], tool_error(
            f"The page names of this atlas could not be worked out before exporting ({exc}), so the export "
            f"was not started.",
            "EXECUTION_FAILED", hint="atlas_page_names_unresolved",
        )

    problems = _bad_page_names(names)
    if problems:
        return names, tool_error(
            "The filename expression produces page names that are not plain file names: "
            + "; ".join(problems[:5]) + ("" if len(problems) <= 5 else f" (and {len(problems) - 5} more)"),
            "INVALID_ARGS", hint="atlas_page_names_invalid",
        )
    return names, None


def _bad_page_names(names: list) -> list:


    problems = []
    seen: dict = {}
    for name in names:
        text = str(name or "")
        if not text.strip():
            problems.append("one page has an empty name")
            continue
        if os.path.isabs(text) or (len(text) > 1 and text[1] == ":"):
            problems.append(f"{text!r} is an absolute path")
            continue
        if "/" in text or "\\" in text:
            problems.append(f"{text!r} carries a path separator")
            continue
        if text in (".", "..") or ".." in text.split(os.sep):
            problems.append(f"{text!r} points outside the output folder")
            continue
        forbidden = sorted({c for c in text if c in FORBIDDEN_CHARS or ord(c) < 32})
        if forbidden:
            problems.append(f"{text!r} holds {' '.join(repr(c) for c in forbidden)}, which Windows refuses")
            continue
        if os.path.splitext(text)[0].strip(" .").lower() in RESERVED_NAMES:
            problems.append(f"{text!r} is a reserved device name on Windows")
            continue
        key = text.lower()
        if key in seen:

            problems.append(f"{text!r} is used by more than one page, so they would overwrite each other")
            continue
        seen[key] = True
    return problems
