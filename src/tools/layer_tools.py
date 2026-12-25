# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
from __future__ import annotations

import contextlib
import math
import os

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsField,
    QgsLayerTreeGroup,
    QgsLayerTreeLayer,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP
from qgis.utils import iface

from ..core import canvas_glide, designer_guard, ground, layer_order, output_paths, qgz_hold, security
from ..core.background import on_main_thread, run_on_main_thread, still_awaited
from ..core.context_layers import layer_kind, view_area_km2
from ..core.follow import hold_view
from ..core.host_platform import remove_quietly
from ..core.layer_release import remove_layers
from ..core.provider_uri import crs_problem  # noqa: E402
from ..core.qt_compat import enum_member, field_type
from ..core.security import validate_path
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from . import gpkg_apart, guards
from ._layers import (
    closest_layers,
    closest_names,
    layer_not_found,
    match_names,
    resolve_layer_note,
    source_gone_error,
    unreadable_error,
)
from .layer_io_tools import misspelt_folder
from .persist_tools import agent_layers_made_durable, default_gpkg_path, scratch_layers_summary
from .save_guard import temp_folder_ready



_WEB_MERCATOR_MAX = 20037508.34




def _memory_layer_table(args: dict, path: str) -> str:
    return str(args.get("name") or "").strip()


def _memory_layer_target(args: dict) -> str | None:
    if str(args.get("permanent")).lower() not in ("true", "1"):
        return None
    return default_gpkg_path(str(args.get("name") or "").strip())


def _saved_layer_table(args: dict, path: str) -> str:
    table = guards.layer_table_name(args.get("layer"), strip=True)
    layer = resolve_layer_note(str(args.get("layer") or ""))[0] if path else None
    if layer is not None and _same_gpkg_table(layer, path, table):
        return ""
    return table


def _saved_layer_target(args: dict) -> str | None:
    return default_gpkg_path(guards.layer_table_name(args.get("layer"), strip=True))


def register_layer_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="set_layers_visibility",
        layer_use="visibility",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "visible": {"type": "boolean"},
                "layers": {"type": "array", "items": {"type": "string"}, "maxItems": 5000},
                "pattern": {"type": "string"},
                "group": {"type": "string"},
            },
            "required": ["visible"],
        },
        handler=_set_layers_visibility,
    ))

    registry.register(Tool(
        name="set_layer_visibility",
        layer_use="visibility",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Show or hide {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "visible": {"type": "boolean"},
            },
            "required": ["layer_name", "visible"],
        },
        handler=_set_layer_visibility,
    ))

    registry.register(Tool(
        name="create_memory_layer",
        danger="write",
        check_shape="arrives",
        writes_at=("gpkg_path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Create the layer {name}"),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "geometry_type": {
                    "type": "string",
                    "enum": ["Point", "LineString", "Polygon", "MultiPoint", "MultiLineString", "MultiPolygon"],
                },
                "crs": {"type": "string"},
                "fields": {
                    "type": "array",
                    "maxItems": 1000,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": ["string", "integer", "double", "date"]},
                        },
                        "required": ["name", "type"],
                    },
                },
                "permanent": {
                    "type": "boolean",
                },
                "gpkg_path": {
                    "type": "string",
                },
                "overwrite": {"type": "boolean"},
            },
            "required": ["name", "geometry_type"],
        },
        handler=_create_memory_layer,
        gpkg_table=_memory_layer_table,
        default_target=_memory_layer_target,
    ))

    registry.register(Tool(
        name="save_layer_to_gpkg",
        layer_use="keep",
        danger="destructive",
        check_shape="arrives",
        writes_at=("gpkg_path",),
        card="gpkg",
        label=QT_TRANSLATE_NOOP("AIAgent", "Save {layer} to {gpkg_path}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer": {"type": "string"},
                "gpkg_path": {
                    "type": "string",
                },
                "keep_style": {
                    "type": "boolean",
                },
                "overwrite": {"type": "boolean"},
            },
            "required": ["layer"],
        },
        handler=_save_layer_to_gpkg,
        background=_saves_off_main,
        gpkg_table=_saved_layer_table,
        default_target=_saved_layer_target,
        moves_layer_at="layer",
    ))

    registry.register(Tool(
        name="get_layer_tree",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the layer tree"),
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_get_layer_tree,
    ))

    registry.register(Tool(
        name="create_layer_group",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Create the group {name}"),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "parent_group": {"type": "string"},
                "collapsed": {"type": "boolean"},
            },
            "required": ["name"],
        },
        handler=_create_layer_group,
    ))

    registry.register(Tool(
        name="move_layer_to_group",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Move {layer_name} to {group_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "group_name": {"type": "string"},
            },
            "required": ["layer_name", "group_name"],
        },
        handler=_move_layer_to_group,
    ))

    registry.register(Tool(
        name="transform_coordinates",
        danger="read",
        xy_crs=("source_crs",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Convert coordinates to {target_crs}"),
        input_schema={
            "type": "object",
            "properties": {
                "x": {
                    "type": "number",
                },
                "y": {
                    "type": "number",
                },
                "source_crs": {"type": "string"},
                "target_crs": {"type": "string"},
                "coordinates": {"type": "array", "maxItems": 100000, "items": {
                    "type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
            },
            "required": ["source_crs", "target_crs"],
        },
        handler=_transform_coordinates,
    ))

    registry.register(Tool(
        name="get_canvas_extent",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the map view"),
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_get_canvas_extent,
    ))

    registry.register(Tool(
        name="set_canvas_extent",
        sets_view=True,
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Move the map view"),
        input_schema={
            "type": "object",
            "properties": {
                "xmin": {"type": "number"},
                "ymin": {"type": "number"},
                "xmax": {"type": "number"},
                "ymax": {"type": "number"},
                "crs": {"type": "string"},
            },
            "required": ["xmin", "ymin", "xmax", "ymax"],
        },
        handler=_set_canvas_extent,
    ))

    registry.register(Tool(
        name="set_project_crs",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Set the project CRS to {crs}"),
        input_schema={
            "type": "object",
            "properties": {
                "crs": {"type": "string"},
            },
            "required": ["crs"],
        },
        handler=_set_project_crs,
    ))

    registry.register(Tool(
        name="save_project",


        danger="write",
        writes_at=("path",),
        visible=10,
        label=QT_TRANSLATE_NOOP("AIAgent", "Save the project[ to {path}]"),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "overwrite": {
                    "type": "boolean",
                },
            },
            "required": [],
        },
        handler=_save_project,
        saves_open_project=True,
    ))

    registry.register(Tool(
        name="load_project",
        long_main=True,
        danger="destructive",
        label=QT_TRANSLATE_NOOP("AIAgent", "Open the project {path}"),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
            },
            "required": ["path"],
        },
        handler=_load_project,
    ))

    registry.register(Tool(
        name="create_new_project",
        danger="destructive",
        writes_at=("path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Start a new project"),
        input_schema={
            "type": "object",
            "x-save-before-clear": True,
            "properties": {
                "path": {"type": "string"},
                "crs": {"type": "string"},
                "overwrite": {"type": "boolean"},
            },
            "required": [],
        },
        handler=_create_new_project,
    ))


def _visibility_candidates(missing: list[str], limit: int = 4) -> list[dict]:




    layers = [layer for layer in QgsProject.instance().mapLayers().values() if layer is not None]
    out: list[dict] = []
    seen: set[str] = set()
    for name in missing:
        for candidate in closest_layers(str(name), layers):
            if candidate["id"] in seen:
                continue
            seen.add(candidate["id"])
            out.append(candidate)
            if len(out) >= limit:
                return out
    return out


def _set_layers_visibility(args: dict) -> dict:
    visible = bool(args.get("visible"))
    root = QgsProject.instance().layerTreeRoot()
    targets: dict[str, object] = {}


    missing: list[str] = []
    notes: list[str] = []
    for name in args.get("layers") or []:
        layer, note = resolve_layer_note(str(name))
        if layer is None:
            missing.append(str(name))
            continue
        targets[layer.id()] = layer
        if note:
            notes.append(note)
    pattern = str(args.get("pattern") or "").strip().lower()
    if pattern:
        for layer in QgsProject.instance().mapLayers().values():
            if pattern in layer.name().lower():
                targets[layer.id()] = layer
    group_name = str(args.get("group") or "").strip()
    if group_name:
        group = _find_group(root, group_name)
        if group is None:
            return _group_not_found(root, group_name)
        for node in group.findLayers():
            if node.layer() is not None:
                targets[node.layer().id()] = node.layer()
    if not targets:
        if len(missing) == 1:
            return layer_not_found(missing[0])
        listed = ", ".join(repr(name) for name in missing)
        close = _visibility_candidates(missing) if missing else []
        if close:
            listing = ", ".join(f"{c['name']!r} (id {c['id']})" for c in close)
            return tool_error(f"No layer matched: {listed}. Did you mean: {listing}?", "LAYER_NOT_FOUND")
        return tool_error(
            f"No layer matched{': ' + listed if listed else ''}.",
            "LAYER_NOT_FOUND" if missing else "INVALID_ARGS",
            hint="layer_visibility_no_match")
    touched: list = []
    nodes_by_id = {n.layerId(): n for n in root.findLayers()}
    ctx = layer_order.canvas_frozen() if len(targets) > 1 else contextlib.nullcontext()
    with ctx:
        for layer_id, layer in targets.items():
            node = nodes_by_id.get(layer_id)
            if node is None or (node.isVisible() == visible and node.itemVisibilityChecked() == visible):
                continue
            node.setItemVisibilityChecked(visible)
            if visible:
                parent = node.parent()
                while parent is not None and parent is not root:
                    if isinstance(parent, QgsLayerTreeGroup) and not parent.itemVisibilityChecked():
                        parent.setItemVisibilityChecked(True)
                    parent = parent.parent()
            touched.append((layer, node))


    changed = [layer.name() for layer, node in touched if node.isVisible() == visible]
    off = [(layer, node) for layer, node in touched if node.isVisible() != visible]
    out = {"visible": visible, "matched": len(targets), "changed": changed,
           "unchanged": len(targets) - len(touched)}
    if off:
        out["not_applied"] = [layer.name() for layer, _node in off]
        exclusive = sorted({node.parent().name() for _layer, node in off
                            if isinstance(node.parent(), QgsLayerTreeGroup) and node.parent().isMutuallyExclusive()})
        out["not_applied_note"] = ("these layers read " + ("hidden" if visible else "drawn")
                                   + " in the layer tree after the call")
        if exclusive and visible:
            out["exclusive_groups"] = exclusive
            out["not_applied_why_hint"] = "visibility_exclusive_group"
    if missing:
        out["not_found"] = missing
        note = "No layer answers to " + ", ".join(repr(name) for name in missing) + "."
        close = _visibility_candidates(missing)
        if close:
            out["_candidates"] = close
            note += " Closest: " + ", ".join(f"{c['name']!r} (id {c['id']})" for c in close) + "."
        notes.append(note + " The rest were set already.")
    if notes:
        out["note"] = " ".join(notes)
    return out


def _set_layer_visibility(args: dict) -> dict:
    layer, note = resolve_layer_note(args["layer_name"])
    if not layer:
        return layer_not_found(args["layer_name"])

    root = QgsProject.instance().layerTreeRoot()
    node = root.findLayer(layer.id())
    unhidden_groups: list[str] = []
    if node is not None:
        node.setItemVisibilityChecked(args["visible"])
        if args["visible"]:
            parent = node.parent()
            while parent is not None and parent is not root:
                if isinstance(parent, QgsLayerTreeGroup) and not parent.isVisible():
                    parent.setItemVisibilityChecked(True)
                    unhidden_groups.append(parent.name())
                parent = parent.parent()
    out = {
        "layer": layer.name(),
        "layer_id": layer.id(),
        "visible": args["visible"],
        "effective_visible": node.isVisible() if node is not None else args["visible"],
        "unhidden_parent_groups": unhidden_groups,
    }
    if note:
        out["note"] = note
    return out


def _same_gpkg_table(layer, gpkg_path: str, table: str) -> bool:






    import os

    try:
        from qgis.core import QgsProviderRegistry

        if layer.providerType() != "ogr":
            return False
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source())
    except Exception:  # noqa: BLE001
        return False
    path = str(parts.get("path") or "")
    if not path or os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(gpkg_path)):
        return False
    name = str(parts.get("layerName") or "")
    return bool(name) and name.casefold() == str(table or "").casefold()


def _write_layer_to_gpkg(layer, gpkg_path: str, layer_name: str):








    import os
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = layer_name
    options.fileEncoding = "UTF-8"
    if os.path.exists(gpkg_path):
        options.actionOnExistingFile = enum_member(
            QgsVectorFileWriter, "ActionOnExistingFile", "CreateOrOverwriteLayer")

    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, gpkg_path, QgsProject.instance().transformContext(), options
    )
    error_code = result[0]
    if error_code != enum_member(QgsVectorFileWriter, "WriterError", "NoError"):
        number = getattr(error_code, "value", error_code)
        error_msg = (result[1] if len(result) > 1 else "") or f"QGIS gave no reason (error {number})"
        return None, f"GeoPackage write failed: {error_msg}"
    return _open_table(gpkg_path, layer_name)


def _open_table(gpkg_path: str, layer_name: str):

    new_layer = QgsVectorLayer(f"{gpkg_path}|layername={layer_name}", layer_name, "ogr")
    if not new_layer.isValid():
        return None, f"Wrote GeoPackage but could not reopen layer '{layer_name}' from {gpkg_path}"
    return new_layer, None


def _create_memory_layer(args: dict) -> dict:
    geom_type = args["geometry_type"]
    crs = args.get("crs", "EPSG:4326")
    name = str(args["name"]).strip()
    if not name:
        return tool_error("Layer name cannot be empty.", "INVALID_ARGS")
    fields_def = args.get("fields", [])
    permanent = args.get("permanent", False)

    problem = crs_problem(crs)
    if problem:
        return tool_error(problem, "INVALID_ARGS")
    uri = f"{geom_type}?crs={crs}"
    field_specs = []
    seen_fields = set()
    for field in fields_def:
        field_name = str(field["name"]).strip()
        folded = field_name.casefold()
        if not field_name:
            return tool_error("Field names cannot be empty.", "INVALID_ARGS")
        if folded in seen_fields:
            return tool_error(f"Duplicate field name: {field_name}", "INVALID_ARGS")
        seen_fields.add(folded)
        type_map = {"string": "String", "integer": "LongLong", "double": "Double", "date": "Date"}
        field_specs.append(QgsField(field_name, field_type(type_map[field["type"]])))

    layer = QgsVectorLayer(uri, name, "memory")
    if not layer.isValid():
        return tool_error("Failed to create memory layer", "EXECUTION_FAILED")
    if field_specs:
        provider = layer.dataProvider()
        if not provider.addAttributes(field_specs):
            return tool_error("Failed to add fields to the memory layer", "EXECUTION_FAILED")
        layer.updateFields()

    if not permanent:
        QgsProject.instance().addMapLayer(layer)
        return {
            "name": layer.name(), "layer_id": layer.id(), "crs": crs,
            "geometry_type": geom_type, "storage": "memory",
        }

    gpkg_path = args.get("gpkg_path")
    if not gpkg_path:
        return tool_error("gpkg_path is missing.", "INVALID_ARGS")

    path_error = validate_path(gpkg_path, write=True)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")

    refused = _gpkg_folder(gpkg_path)
    if refused:
        return refused
    new_layer, error = _write_layer_to_gpkg(layer, gpkg_path, name)
    if error:
        return tool_error(error, "EXECUTION_FAILED")

    QgsProject.instance().addMapLayer(new_layer)
    return {
        "name": new_layer.name(), "layer_id": new_layer.id(), "crs": crs,
        "geometry_type": geom_type, "storage": "gpkg", "gpkg_path": gpkg_path,
    }


def _saves_off_main(args: dict) -> bool:

    layer = resolve_layer_note(str(args.get("layer") or ""))[0] if isinstance(args, dict) else None
    return gpkg_apart.writes_apart(layer)


def _gpkg_folder(gpkg_path: str) -> dict | None:

    misspelt = misspelt_folder(gpkg_path)
    if misspelt:
        return misspelt
    folder = os.path.dirname(os.path.abspath(os.path.expanduser(gpkg_path)))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return tool_error(f"The folder {folder} could not be created: {exc.strerror or exc}.", "EXECUTION_FAILED")
    return None


def _save_layer_to_gpkg(args: dict) -> dict:


    if on_main_thread():
        plan = _save_plan(args)
        if "out" in plan:
            return plan["out"]
        new_layer, error = _write_layer_to_gpkg(plan["layer"], plan["gpkg_path"], plan["name"])
        return tool_error(error, "EXECUTION_FAILED") if error else _put_in_place(plan, new_layer)

    def planned() -> dict:
        plan = _save_plan(args)
        if "out" not in plan:
            layer = plan.pop("layer")
            plan["watched"] = gpkg_apart.Watched(layer)
        return plan

    def finished() -> dict:
        name, gpkg_path = plan["name"], plan["gpkg_path"]
        if not plan["watched"].same():
            return tool_error(f"'{name}' changed while it was written to {gpkg_path}, so the project keeps the layer "
                              "it had. The table holds the layer as it was before the change.", "EXECUTION_FAILED")
        new_layer, error = _open_table(gpkg_path, name)
        if error:
            return tool_error(error, "EXECUTION_FAILED")
        if not still_awaited():
            return {}
        return _put_in_place({**plan, "layer": QgsProject.instance().mapLayer(plan["layer_id"])}, new_layer)

    plan = run_on_main_thread(planned, timeout=60)
    if "out" in plan:
        return plan["out"]
    why = gpkg_apart.write(plan["layer_id"], plan["gpkg_path"], plan["name"])
    if why:
        return tool_error(f"GeoPackage write failed: {why}", "EXECUTION_FAILED")
    return run_on_main_thread(finished, timeout=120)


def _save_plan(args: dict) -> dict:

    layer, note = resolve_layer_note(args["layer"])
    if not layer:
        return {"out": layer_not_found(args["layer"])}
    if not isinstance(layer, QgsVectorLayer):
        return {"out": tool_error(f"Layer '{args['layer']}' is not a vector layer", "INVALID_ARGS")}
    unreadable = unreadable_error(layer)
    if unreadable is not None:
        return {"out": unreadable}

    name = layer.name()
    source = str(layer.source() or "")
    if "/vsicurl/" in source and any(ext in source.lower() for ext in (".fgb", ".parquet", ".gpkg")):



        return {"out": tool_error(
            f"'{name}' streams a remote file in place; saving it copies the whole tile, not the area on the map, "
            "and holds QGIS for minutes.",
            "INVALID_ARGS", hint="gpkg_streamed_remote_file")}
    gpkg_path = args.get("gpkg_path")
    if not gpkg_path:
        return {"out": tool_error("gpkg_path is missing.", "INVALID_ARGS")}

    path_error = validate_path(gpkg_path, write=True)
    if path_error:
        return {"out": tool_error(path_error, "INVALID_ARGS")}

    if _same_gpkg_table(layer, gpkg_path, name):
        out = {"name": name, "layer_id": layer.id(), "storage": "gpkg", "gpkg_path": gpkg_path,
               "already_saved": True,
               "note": (f"'{name}' is already table {name!r} of {gpkg_path}: nothing was copied, the layer "
                        "and its style stay as they are.")}
        if layer.isEditable() and layer.isModified():
            committed = layer.commitChanges(False)
            out["edits_committed"] = bool(committed)
            if not committed:
                out["commit_errors"] = [str(line) for line in layer.commitErrors()][:5]
        if note:
            out["layer_note"] = note
        return {"out": out}

    refused = _gpkg_folder(gpkg_path)
    if refused:
        return {"out": refused}
    return {"layer": layer, "layer_id": layer.id(), "name": name, "gpkg_path": gpkg_path, "note": note,
            "keep_style": args.get("keep_style", True)}


def _put_in_place(plan: dict, new_layer) -> dict:

    layer, gpkg_path, keep_style, note = plan["layer"], plan["gpkg_path"], plan["keep_style"], plan["note"]


    style_ok = False
    style_error = ""
    if keep_style:
        try:
            new_layer.setRenderer(layer.renderer().clone())
            style_ok = True
        except Exception as exc:  # noqa: BLE001
            style_error = str(exc)

    project = QgsProject.instance()
    root = project.layerTreeRoot()
    old_node = root.findLayer(layer.id())
    parent = old_node.parent() if old_node else root
    index = parent.children().index(old_node) if old_node else -1


    was_checked = old_node.itemVisibilityChecked() if old_node else True
    try:
        was_active = iface.activeLayer() is layer
    except Exception:  # noqa: BLE001
        was_active = False



    layer_order.keep_place(new_layer)
    project.addMapLayer(new_layer, False)
    if index >= 0:
        parent.insertLayer(index, new_layer)
    else:
        root.addLayer(new_layer)
    new_node = root.findLayer(new_layer.id())
    if new_node is not None:
        new_node.setItemVisibilityChecked(was_checked)

    old_id = layer.id()
    remove_layers([old_id])
    if was_active:
        try:
            iface.setActiveLayer(new_layer)
        except Exception:  # nosec B110
            pass

    out = {
        "name": new_layer.name(),
        "layer_id": new_layer.id(),
        "replaced_layer_id": old_id,
        "storage": "gpkg",
        "gpkg_path": gpkg_path,
        "kept_style": style_ok,
    }
    if keep_style and not style_ok:
        out["style_warning"] = (f"The data was saved but the style could not be copied: "
                                f"{style_error or 'the layer has no renderer to clone'}.")
        out["restyle_hint"] = "saved_style_not_copied"
    if note:
        out["note"] = note
    return out


def _get_layer_tree(args: dict) -> dict:

    root = QgsProject.instance().layerTreeRoot()

    def _tree_node(node):
        if isinstance(node, QgsLayerTreeGroup):
            children = [_tree_node(child) for child in node.children()]
            return {"type": "group", "name": node.name(), "visible": node.isVisible(), "children": children}
        if isinstance(node, QgsLayerTreeLayer):
            layer = node.layer()
            return {
                "type": "layer",
                "name": layer.name() if layer else "(invalid)",
                "visible": node.isVisible(),
                "layer_type": layer_kind(layer) if layer else "unknown",
            }
        return {"type": "unknown"}

    children = [_tree_node(child) for child in root.children()]
    return {"tree": children}


def _create_layer_group(args: dict) -> dict:
    name = args["name"]
    parent_name = args.get("parent_group")
    root = QgsProject.instance().layerTreeRoot()

    if parent_name:
        container = _find_group(root, parent_name)
        if container is None:
            return _group_not_found(root, parent_name)
    else:
        container = root

    group = next((child for child in container.children()
                  if isinstance(child, QgsLayerTreeGroup) and child.name() == name), None)
    existed = group is not None
    if group is None:
        group = container.addGroup(name)
    out = {"created": name, "existed": existed}



    collapsed = args.get("collapsed")
    if collapsed is not None:
        group.setExpanded(not collapsed)
        out["collapsed"] = not group.isExpanded()
    return out


def _group_names(root) -> list[str]:

    out: list[str] = []

    def walk(node):
        for child in node.children():
            if isinstance(child, QgsLayerTreeGroup):
                out.append(child.name())
                walk(child)

    walk(root)
    return out


def _find_group(root, name: str):






    wanted = str(name or "").strip()
    if not wanted:
        return None
    group = root.findGroup(wanted)
    if group is not None:
        return group
    names = _group_names(root)
    matched, _stage = match_names(wanted, names)
    if len(matched) != 1:
        return None
    return root.findGroup(matched[0])


def _group_not_found(root, name: str) -> dict:

    names = _group_names(root)
    message = f"Group not found: {name!r}."
    if names:
        close = closest_names(str(name or ""), names) or names[:6]
        message += " Groups in this project: " + ", ".join(repr(item) for item in close) + "."
        variant = ""
    else:
        message += " The project has no group."
        variant = "none"
    return tool_error(message, "INVALID_ARGS", hint="layer_group_not_found", variant=variant)


def _visible_above(root, layer) -> dict:

    out: dict = {}
    for other in root.layerOrder():
        if other is None:
            continue
        if other.id() == layer.id():
            return out
        node = root.findLayer(other.id())
        if node is not None and node.isVisible():
            out[other.id()] = other.name()
    return out


def _move_layer_to_group(args: dict) -> dict:
    layer, note = resolve_layer_note(args["layer_name"])
    if not layer:
        return layer_not_found(args["layer_name"])

    root = QgsProject.instance().layerTreeRoot()
    wanted = str(args.get("group_name") or "").strip()
    created = False
    group = _find_group(root, wanted)
    if group is None:




        if not wanted or match_names(wanted, _group_names(root))[0]:
            return _group_not_found(root, wanted)
        group = root.insertGroup(0, wanted)
        created = True

    above_before = _visible_above(root, layer)
    node = root.findLayer(layer.id())
    if node is None:



        group.insertChildNode(0, QgsLayerTreeLayer(layer))
    else:
        clone = node.clone()
        group.insertChildNode(0, clone)
        node.parent().removeChildNode(node)

    out = {"moved": layer.name(), "layer_id": layer.id(), "to_group": group.name()}


    if node is not None:
        above_after = _visible_above(root, layer)
        under = [name for lid, name in above_after.items() if lid not in above_before]
        over = [name for lid, name in above_before.items() if lid not in above_after]
        if under:
            out["now_draws_under"] = under
        if over:
            out["now_draws_over"] = over
    if created:
        out["group_created"] = True
    if node is None:
        out["added_to_tree"] = True
    if note:
        out["note"] = note
    return out







_CRS_AUTHORITIES = ("EPSG", "ESRI", "IGNF")


def _resolve_crs(text) -> tuple:


    given = str(text or "").strip()
    crs = QgsCoordinateReferenceSystem(given)
    if crs.isValid() or not given:
        return crs, given
    _, _, number = given.rpartition(":")
    number = number.strip()
    if not number.isdigit():
        return crs, given
    for authority in _CRS_AUTHORITIES:
        candidate = QgsCoordinateReferenceSystem(f"{authority}:{number}")
        if candidate.isValid():
            return candidate, f"{authority}:{number}"
    return crs, given


def _zone_prefixed_easting(crs, x) -> tuple | None:








    import re

    match = re.search(r"zone\s*(\d+)", str(crs.description() or ""), re.IGNORECASE)
    if not match:
        return None
    zone = match.group(1)
    try:
        digits = str(int(abs(float(x))))
    except (TypeError, ValueError):
        return None
    if not digits.startswith(zone) or len(digits) <= len(zone):
        return None
    stripped = float(digits[len(zone):])

    if not 100_000.0 <= stripped <= 900_000.0:
        return None
    return stripped, int(zone)


def _transform_coordinates(args: dict) -> dict:
    source, source_used = _resolve_crs(args["source_crs"])
    target, target_used = _resolve_crs(args["target_crs"])

    if not source.isValid():
        return tool_error(f"Invalid source CRS: {args['source_crs']}", "INVALID_ARGS")
    if not target.isValid():
        return tool_error(f"Invalid target CRS: {args['target_crs']}", "INVALID_ARGS")

    def _outside(detail: str) -> dict:
        prefixed = _zone_prefixed_easting(source, args.get("x"))
        if prefixed:
            stripped, zone = prefixed
            return tool_error(detail, "INVALID_ARGS", hint="transform_zone_prefixed", x=args.get("x"),
                              crs=source_used, crs_name=source.description(), stripped=stripped, zone=zone)
        return tool_error(detail, "INVALID_ARGS", hint="transform_outside_crs", x=args.get("x"),
                          y=args.get("y"), crs=source_used)

    coords = args.get("coordinates")
    if coords is not None:
        if not isinstance(coords, list) or not coords:
            return tool_error("coordinates must be a non-empty array of [x, y] pairs.", "INVALID_ARGS")
        try:
            points = [QgsPointXY(float(pair[0]), float(pair[1])) for pair in coords]
        except (TypeError, ValueError, IndexError):
            return tool_error("Each coordinate must be a numeric [x, y] pair.", "INVALID_ARGS")
        try:
            transform = QgsCoordinateTransform(source, target, QgsProject.instance())
            converted = [transform.transform(point) for point in points]
        except Exception as e:
            return _outside(f"Coordinate transform failed: {e}")
        if not all(math.isfinite(point.x()) and math.isfinite(point.y()) for point in converted):
            return _outside("The batch transform produced a coordinate outside the operation domain.")
        return {"coordinates": [[point.x(), point.y()] for point in converted],
                "count": len(converted), "crs": target_used}

    if args.get("x") is None or args.get("y") is None:
        return tool_error("x and y, or a non-empty coordinates array, are needed.", "INVALID_ARGS")

    try:
        transform = QgsCoordinateTransform(source, target, QgsProject.instance())
        point = transform.transform(QgsPointXY(args["x"], args["y"]))
    except Exception as e:
        return _outside(f"Coordinate transform failed: {e}")

    x, y = point.x(), point.y()


    if not (math.isfinite(x) and math.isfinite(y)):
        return _outside(f"The transform from {source_used} to {target_used} produced no usable coordinate "
                        f"for ({args['x']}, {args['y']}): the point is outside the area that operation covers.")
    out = {"x": x, "y": y, "crs": target_used}
    if source_used != str(args["source_crs"]).strip() or target_used != str(args["target_crs"]).strip():
        out["note"] = (f"Read {args['source_crs']} as {source_used} and {args['target_crs']} as {target_used}: "
                       "that code belongs to another authority.")
    return out


def _get_canvas_extent(args: dict) -> dict:
    canvas = iface.mapCanvas()
    extent = canvas.extent()
    return {
        "xmin": extent.xMinimum(),
        "ymin": extent.yMinimum(),
        "xmax": extent.xMaximum(),
        "ymax": extent.yMaximum(),
        "scale": canvas.scale(),
        "crs": canvas.mapSettings().destinationCrs().authid(),

        "area_km2": view_area_km2(extent, canvas.mapSettings().destinationCrs(), QgsProject.instance()),
    }


def _set_canvas_extent(args: dict) -> dict:
    canvas = iface.mapCanvas()
    canvas_crs = canvas.mapSettings().destinationCrs()
    xmin, ymin, xmax, ymax = args["xmin"], args["ymin"], args["xmax"], args["ymax"]










    source = args.get("crs")
    if source:
        source_crs = QgsCoordinateReferenceSystem(str(source))
        if not source_crs.isValid():
            return tool_error(f"Invalid CRS: {source}", "INVALID_ARGS")
        if source_crs != canvas_crs:
            try:
                transform = QgsCoordinateTransform(source_crs, canvas_crs, QgsProject.instance())
                box = transform.transformBoundingBox(QgsRectangle(xmin, ymin, xmax, ymax))
            except Exception as exc:  # noqa: BLE001
                return tool_error(f"Cannot transform the extent from {source_crs.authid()} to "
                                  f"{canvas_crs.authid()}: {exc}", "INVALID_ARGS")
            if box.isEmpty():
                return tool_error(f"The extent is empty once transformed from {source_crs.authid()} "
                                  f"to {canvas_crs.authid()}.", "INVALID_ARGS", hint="extent_swapped_axes")
            xmin, ymin, xmax, ymax = box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()

    assumed = None
    assumed_note = None
    if not source and canvas_crs.isGeographic():
        if abs(xmin) > 180 or abs(xmax) > 180 or abs(ymin) > 90 or abs(ymax) > 90:








            if max(abs(xmin), abs(xmax), abs(ymin), abs(ymax)) > _WEB_MERCATOR_MAX:
                return tool_error(
                    f"Coordinates look like meters but canvas CRS is {canvas_crs.authid()} (degrees), "
                    f"and they fall outside the Web Mercator world too.", "INVALID_ARGS",
                    hint="extent_metres_unknown_crs")
            assumed_source = QgsCoordinateReferenceSystem("EPSG:3857")
            try:
                transform = QgsCoordinateTransform(assumed_source, canvas_crs, QgsProject.instance())
                box = transform.transformBoundingBox(QgsRectangle(xmin, ymin, xmax, ymax))
            except Exception as exc:  # noqa: BLE001
                return tool_error(f"Coordinates look like meters but canvas CRS is {canvas_crs.authid()} "
                                  f"(degrees), and reading them as EPSG:3857 failed: {exc}", "INVALID_ARGS")
            if box.isEmpty():
                return tool_error(f"Coordinates look like meters but canvas CRS is {canvas_crs.authid()} "
                                  f"(degrees), and read as EPSG:3857 they give an empty extent.", "INVALID_ARGS",
                                  hint="extent_swapped_axes", variant="easting")
            xmin, ymin, xmax, ymax = box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()
            assumed = "EPSG:3857"
            assumed_note = "extent_assumed_metres"
    elif not source and not canvas_crs.isGeographic():
        if abs(xmax) < 180 and abs(ymax) < 90 and abs(xmin) < 180 and abs(ymin) < 90:
            return tool_error(
                f"Coordinates look like degrees (lat/lon) but canvas CRS is {canvas_crs.authid()} (meters).",
                "INVALID_ARGS", hint="extent_degrees_on_metre_canvas")

    extent = QgsRectangle(xmin, ymin, xmax, ymax)





    before = canvas.extent()
    with canvas_glide.gliding(canvas):
        canvas.setExtent(extent)
        unchanged = _same_box(before, canvas.extent())
        if not unchanged:
            canvas.refresh()
    reprojected = hold_view(canvas, prefer=QgsCoordinateReferenceSystem(str(source)) if source else None)
    if reprojected:
        canvas_crs = canvas.mapSettings().destinationCrs()
        extent = canvas.extent()
    out = {"extent_set": True, "canvas_crs": canvas_crs.authid(), "scale": canvas.scale()}
    if reprojected:
        out["project_crs_changed"] = reprojected
    if assumed:
        out["assumed_crs"] = assumed
        out["note_hint"] = assumed_note
    if unchanged and not reprojected:
        out["unchanged"] = True
        out["view_note"] = "The canvas already showed this extent before the call: the view did not move."





    shown = extent
    try:
        shown = canvas.extent()
    except Exception:  # noqa: BLE001
        pass  # nosec B110
    out.update(_extent_span(shown, canvas_crs))
    out.update(ground.shape_on_screen(canvas_crs, shown))


    try:
        digits = 6 if canvas_crs.isGeographic() else 2
        out["extent"] = {"xmin": round(shown.xMinimum(), digits), "ymin": round(shown.yMinimum(), digits),
                         "xmax": round(shown.xMaximum(), digits), "ymax": round(shown.yMaximum(), digits)}
    except Exception:  # noqa: BLE001
        pass  # nosec B110
    return out


def _same_box(before, after) -> bool:

    try:
        tolerance = max(abs(after.width()), abs(after.height())) * 1e-6
        return (not before.isEmpty()
                and abs(before.xMinimum() - after.xMinimum()) <= tolerance
                and abs(before.yMinimum() - after.yMinimum()) <= tolerance
                and abs(before.xMaximum() - after.xMaximum()) <= tolerance
                and abs(before.yMaximum() - after.yMaximum()) <= tolerance)
    except Exception:  # noqa: BLE001
        return False


def _extent_span(box, crs) -> dict:

    try:
        width, height = box.width(), box.height()
    except Exception:  # noqa: BLE001
        return {}
    if crs is not None and crs.isGeographic():


        import math
        middle = math.radians((box.yMinimum() + box.yMaximum()) / 2.0)
        width = width * 111320.0 * max(0.0, math.cos(middle))
        height = height * 111320.0
    elif crs is not None:


        centre = box.center()
        scale = ground.metres_per_unit(crs, centre.x(), centre.y())
        if ground.distorted(scale):
            width, height = width * scale, height * scale
    return {"width_m": round(width), "height_m": round(height),
            "area_km2": round(width * height / 1e6, 2)}


def _set_project_crs(args: dict) -> dict:
    from ..core.context_layers import box_to_4326, crs_units
    from ..core.follow import _crs_holds

    crs, used = _resolve_crs(args["crs"])
    if not crs.isValid():
        return tool_error(f"Invalid CRS: {args['crs']}", "INVALID_ARGS", hint="project_crs_invalid")
    project = QgsProject.instance()
    before = project.crs()
    before_id = before.authid() if before.isValid() else ""
    warning = ""
    canvas = iface.mapCanvas() if iface is not None else None
    if canvas is not None and project.mapLayers():
        try:
            extent = canvas.extent()
            canvas_crs = canvas.mapSettings().destinationCrs()
            if not extent.isNull() and canvas_crs.isValid() and canvas_crs != crs:
                projected = QgsCoordinateTransform(canvas_crs, crs, project).transformBoundingBox(extent)
                corners = (projected.xMinimum(), projected.yMinimum(), projected.xMaximum(), projected.yMaximum())
                if projected.isNull() or not all(math.isfinite(v) for v in corners):
                    return tool_error(
                        f"{used} ({crs.description()}) cannot transform the current map view; project CRS stayed "
                        f"{before_id or 'unchanged'}.",
                        "CRS_GUARD",
                    )
                geo_rect = box_to_4326(extent, canvas_crs, project)
                if geo_rect is not None and not _crs_holds(crs, geo_rect):
                    warning = (f"The current map view lies outside the area of use published for {used} "
                               f"({crs.description()}).")
        except QgsCsException:
            return tool_error(
                f"{used} ({crs.description()}) cannot transform the current map view; project CRS stayed "
                f"{before_id or 'unchanged'}.",
                "CRS_GUARD",
            )
        except Exception:  # noqa: BLE001
            warning = ""
    project.setCrs(crs)
    if canvas is not None:
        with contextlib.suppress(Exception):
            canvas.refresh()
    out = {
        "project_crs": used,
        "previous_crs": before_id,
        "crs_name": str(crs.description() or ""),
        "units": crs_units(crs),
        "is_geographic": bool(crs.isGeographic()),
        "changed": before != crs,
    }
    if used != str(args["crs"]).strip():
        out["note"] = (f"{args['crs']} is not an EPSG code; {used} is the same system under the authority "
                       f"that publishes it ({crs.description()}).")
    if warning:
        out["warning"] = warning
    return out


def _write_failure(project, path: str) -> str:







    import os
    import tempfile

    try:
        reason = (project.error() or "").strip()
    except Exception:  # noqa: BLE001
        reason = ""
    folder = os.path.dirname(path) or "."
    if not os.path.isdir(folder):


        reason = f"no such folder: {folder}" + (f" ({reason})" if reason else "")
    elif not reason:




        try:
            handle, probe = tempfile.mkstemp(prefix=".qgis-write-", dir=folder)
        except OSError as exc:
            reason = f"folder is not writable: {folder} ({exc.strerror or exc})"
        else:
            os.close(handle)


            remove_quietly(probe)
            if os.path.exists(path) and not os.access(path, os.W_OK):
                reason = "the file exists and is not writable"
    return f"Failed to save project to {path}" + (f": {reason}" if reason else "")


def _new_project_path() -> str:








    import os
    from datetime import datetime

    folder = output_paths.exports_folder()
    title = str(QgsProject.instance().title() or "").strip()
    stem = output_paths.safe_file_name(title or f"QGIS project {datetime.now():%Y-%m-%d}", "QGIS project")
    path = output_paths.free_name(os.path.join(folder, f"{stem}.qgz"))
    os.makedirs(folder, exist_ok=True)
    return path


def _new_project_folder(path: str) -> list:







    folder = os.path.dirname(os.path.abspath(path))
    if not folder or os.path.isdir(folder) or security.refused_share(folder) \
            or output_paths.near_existing_folder(folder):
        return []
    made, current = [], folder
    while current and not os.path.isdir(current):
        made.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            return []
        current = parent
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return []
    return made


def _active_processing_task() -> str:

    from qgis.core import QgsApplication, QgsProcessingAlgRunnerTask

    from ..core.layer_release import PROCESSING_TASKS

    for entry in list(PROCESSING_TASKS.values()):
        if entry.get("status") == "running" and entry.get("algorithm"):
            return str(entry.get("algorithm"))
    try:
        manager = QgsApplication.taskManager()
        active = manager.activeTasks() if manager is not None else ()
    except Exception:  # noqa: BLE001
        active = ()
    for task in active:
        try:
            if isinstance(task, QgsProcessingAlgRunnerTask) or "processing" in type(task).__name__.lower():
                return str(task.description() or type(task).__name__)
        except RuntimeError:
            continue
    return ""


def _save_project(args: dict) -> dict:
    from ..core.security import validate_path
    project = QgsProject.instance()
    gone = layer_order.write_blocked_by(project)
    if gone is not None:
        return source_gone_error(gone, writing=True)
    running_task = _active_processing_task()
    if running_task:
        return tool_error(
            f"Cannot save the project while a Processing task ({running_task}) is still running; "
            "wait for it to finish and try saving again.",
            "EXECUTION_FAILED",
            hint="save_blocked_by_processing_task",
        )
    path = args.get("path")
    chosen = ""
    before = project.fileName()
    temp_folder_ready("agent")
    if path:
        path_error = validate_path(path, write=True)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")
        output_paths.make_exports_folder(path)
        made = _new_project_folder(path)
        ok = project.write(path)
        for folder in made if not ok else ():
            try:
                os.rmdir(folder)
            except OSError:
                break
    elif not project.fileName():
        chosen = _new_project_path()
        path_error = validate_path(chosen, write=True)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")
        ok = project.write(chosen)
    else:
        path_error = validate_path(project.fileName(), write=True)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")
        ok = project.write()
    put_back = qgz_hold.end(failed=not ok)
    ok = ok and not put_back

    if not ok:

        reason = _write_failure(project, path or chosen or project.fileName())
        if path or chosen:
            from ..core.snapshot_project import put_file_name

            put_file_name(project, before)
        if put_back:
            reason += ". The file saved before is back in its place."
        return tool_error(reason, "EXECUTION_FAILED")

    result: dict = {"saved": project.fileName() or path or chosen}
    if chosen:
        result["path_chosen"] = chosen
        result["note_hint"] = "project_saved_to_default_path"



    durable = agent_layers_made_durable(project)
    if durable:
        result["layers_stored"] = durable
    memory_layers, temporary_layers = scratch_layers_summary(project)
    if memory_layers:
        result["memory_layers"] = memory_layers
    if temporary_layers:
        result["temporary_layers"] = temporary_layers

    return result







_FOREIGN_PROJECTS = {
    ".ppkx": "an ArcGIS Pro project package",
    ".aprx": "an ArcGIS Pro project",
    ".mxd": "an ArcMap document",
    ".mpkx": "an ArcGIS Pro map package",
    ".mpk": "an ArcMap map package",
    ".lpkx": "an ArcGIS Pro layer package",
    ".lpk": "an ArcMap layer package",
    ".qpt": "a QGIS print layout template, not a project",
}


def _project_parses(path: str) -> bool:

    import zipfile

    from qgis.PyQt.QtXml import QDomDocument

    _MAX_PROJECT_PARSE_BYTES = 100 * 1024 * 1024
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                names = [name for name in archive.namelist() if name.lower().endswith(".qgs")]
                if not names or archive.getinfo(names[0]).file_size > _MAX_PROJECT_PARSE_BYTES:
                    return False
                data = archive.read(names[0])
        else:
            if os.path.getsize(path) > _MAX_PROJECT_PARSE_BYTES:
                return False
            with open(path, "rb") as handle:
                data = handle.read(_MAX_PROJECT_PARSE_BYTES + 1)
            if len(data) > _MAX_PROJECT_PARSE_BYTES:
                return False
    except (OSError, zipfile.BadZipFile):
        return False
    parsed = QDomDocument().setContent(data)

    return bool(parsed[0] if isinstance(parsed, tuple) else parsed)


def _load_project(args: dict) -> dict:
    import os

    from ..core.security import validate_path
    path = args["path"]
    path_error = validate_path(path, write=False)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")
    if not os.path.exists(path):
        return tool_error(f"File not found: {path}", "INVALID_ARGS")
    foreign = _FOREIGN_PROJECTS.get(os.path.splitext(path)[1].lower())
    if foreign:
        return tool_error(
            f"{path} is {foreign}; QGIS opens .qgz and .qgs projects only. Nothing was read.",
            "INVALID_ARGS", hint="project_foreign_file")

    project = QgsProject.instance()
    identity = (project.fileName(), project.presetHomePath(), project.isDirty())




    from qgis.core import QgsSettings
    settings = QgsSettings()
    overrides = {
        "qgis/enableMacros": 0,
        "qgis/enablePythonEmbedded": "Never",
        "/core/code-execution-behavior-undetermined-projects": "Never",
    }
    previous = {key: (settings.contains(key), settings.value(key, None)) for key in overrides}
    ok = False
    try:
        for key, value in overrides.items():
            settings.setValue(key, value)
        layout_3d = designer_guard.holds_3d()
        designer_guard.before_own_read()
        if layout_3d and _project_parses(path):



            project.clear()
            designer_guard.settle_deletes()
        ok = project.read(path)
    finally:
        for key, (existed, value) in previous.items():
            if existed:
                settings.setValue(key, value)
            else:
                settings.remove(key)
        if not ok:


            from ..core.snapshot_project import put_file_name

            put_file_name(project, identity[0])
            project.setPresetHomePath(identity[1])
            project.setDirty(identity[2])
    if not ok:
        return tool_error(f"Failed to load project: {path}", "EXECUTION_FAILED")
    result = {"loaded": path, "layer_count": len(project.mapLayers())}
    macro, has_macro = project.readEntry("Macros", "/pythonCode", "")
    functions, has_functions = project.readEntry("ExpressionFunctions", "/pythonCode", "")
    if (has_macro and str(macro).strip()) or (has_functions and str(functions).strip()):
        result["note"] = "This project carries embedded Python. It did not run; the user can enable it in QGIS."
    return result


def _create_new_project(args: dict) -> dict:
    from ..core.security import validate_path
    project = QgsProject.instance()



    crs_obj, crs = _resolve_crs(args.get("crs", "EPSG:4326"))
    if not crs_obj.isValid():
        return tool_error(f"Invalid CRS: {args.get('crs')}", "INVALID_ARGS", hint="project_crs_invalid",
                          variant="new_project")

    path = args.get("path")
    if path:
        path_error = validate_path(path, write=True)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")

    if path:
        output_paths.make_exports_folder(path)


        prepared = QgsProject()
        prepared.setCrs(crs_obj)
        if not prepared.write(path):
            return tool_error(_write_failure(prepared, path), "EXECUTION_FAILED")
        had_3d = designer_guard.holds_3d()
        designer_guard.before_own_read()
        project.clear()
        if had_3d:
            designer_guard.settle_deletes()
        project.setCrs(crs_obj)
        project.setFileName(prepared.fileName())
        project.setDirty(False)
        return {"created": path, "crs": crs}
    had_3d = designer_guard.holds_3d()
    designer_guard.before_own_read()
    project.clear()
    if had_3d:
        designer_guard.settle_deletes()
    project.setCrs(crs_obj)
    return {"created": "(unsaved)", "crs": crs}
