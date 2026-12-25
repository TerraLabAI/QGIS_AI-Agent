# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



























from __future__ import annotations

import math
import statistics
import threading

from qgis.core import (
    Qgis,
    QgsDoubleRange,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsFeedback,
    QgsGeometry,
    QgsMapLayerElevationProperties,
    QgsMeshLayer,
    QgsPointCloudLayer,
    QgsProject,
    QgsProperty,
    QgsPropertyCollection,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import background, limits, net
from ..core.background import run_cleanup_on_main_thread, run_on_main_thread
from ..core.geometry_budget import VertexBudget
from ..core.layer_order import is_remote_vector
from ..core.numbers import as_float
from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ._layers import layer_not_found, resolve_layer
from .layer_lookup import _field_not_found_error, _is_qgis_null
from .query_tools import STATS_CHUNK
from .style_3d import SYMBOL_CLASSES, kept_renderer, line_width_px, material_access, paint, painted_renderer

_RASTER_MODES = {"surface": "RepresentsElevationSurface", "fixed_range": "FixedElevationRange",
                 "range_per_band": "FixedRangePerBand"}
_MESH_MODES = {"from_vertices": "FromVertices", "fixed_range": "FixedElevationRange",
               "range_per_group": "FixedRangePerGroup"}
_MODES = ("surface", "fixed_range", "range_per_band", "from_vertices", "range_per_group", "off")
_CLAMPING = {"terrain": "Terrain", "relative": "Relative", "absolute": "Absolute"}
_BINDING = {"vertex": "Vertex", "centroid": "Centroid"}
_VECTOR_KEYS = ("clamping", "binding", "z_from", "extrusion", "extrusion_height", "height_from", "default_height",
                "size")
_LEVEL_KEYS = ("mode", "band", "elevation_range", "level_ranges")
_POINTCLOUD_TOOL = "configure_pointcloud_style"
_RANGE = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}


def register_layer_elevation_tools(registry: ToolRegistry):

    registry.register(Tool(
        name="set_layer_elevation",
        danger="write",
        label=QT_TRANSLATE_NOOP(
        "AIAgent", "Set the elevation of {layer_name}[, extruded by {height_from}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "mode": {"type": "string", "enum": list(_MODES)},
                "band": {"type": "integer", "minimum": 1},
                "elevation_range": _RANGE,
                "level_ranges": {
                    "type": "array", "minItems": 1, "maxItems": 500,
                    "items": {"type": "object",
                              "properties": {"index": {"type": "integer", "minimum": 0},
                                             "lower": {"type": "number"}, "upper": {"type": "number"}},
                              "required": ["index", "lower", "upper"]},
                },
                "z_offset": {"type": "number"},
                "z_scale": {"type": "number", "exclusiveMinimum": 0},
                "clamping": {"type": "string", "enum": list(_CLAMPING)},
                "binding": {"type": "string", "enum": list(_BINDING)},
                "z_from": {"type": "string", "minLength": 1},
                "extrusion": {"type": "boolean"},
                "extrusion_height": {"type": "number", "exclusiveMinimum": 0},
                "height_from": {"type": "string", "minLength": 1},
                "default_height": {"type": "number", "exclusiveMinimum": 0},
                "size": {"type": "number", "exclusiveMinimum": 0},
            },
            "required": ["layer_name"],


            "x-colours-3d": True,
        },
        handler=_set_layer_elevation,
        background=True,
    ))


def _member(owner, scope: str, name: str):
    return enum_member(owner, scope, name, None)


def _name_of(value, names: dict, owner, scope: str) -> str | None:

    for word, member in names.items():
        found = _member(owner, scope, member)
        if found is not None and found == value:
            return word
    return None


def _range_list(value: QgsDoubleRange | None) -> list | None:
    if value is None or value.isInfinite():
        return None
    return [_num(value.lower()), _num(value.upper())]


def _num(value: float) -> float:
    return round(float(value), 6)


def _pair(value, label: str) -> tuple:
    try:
        low, high = (float(v) for v in value)
    except (TypeError, ValueError):
        return None, tool_error(f"{label} must be two numbers, lower then upper.", "INVALID_ARGS",
                                hint="elevation_range_pair", label=label)
    if not (math.isfinite(low) and math.isfinite(high)) or low > high:
        return None, tool_error(f"{label} {value!r} is not a range: lower must not be above upper.",
                                "INVALID_ARGS", hint="elevation_range_pair", label=label)
    return (low, high), None


def _level_ranges(levels: list) -> dict:



    uppers = {high for _, low, high in levels if high > low}
    return {index: QgsDoubleRange(low, high, not (high > low and low in uppers), True)
            for index, low, high in levels}


def _levels_out(ranges: dict) -> list:
    return [{"index": int(index), "lower": _num(r.lower()), "upper": _num(r.upper())}
            for index, r in sorted(ranges.items())]


def _plan(args: dict) -> dict:

    plan = {"layer_name": str(args.get("layer_name") or "").strip(), "mode": args.get("mode"),
            "given": [key for key, value in args.items() if value is not None]}
    if not plan["layer_name"]:
        return tool_error("layer_name is required.", "INVALID_ARGS", hint="elevation_layer_name")
    if plan["mode"] is not None and plan["mode"] not in _MODES:
        return tool_error(f"mode {plan['mode']!r} is not one of {', '.join(_MODES)}.", "INVALID_ARGS",
                          hint="elevation_modes")
    for key in ("z_offset", "z_scale", "extrusion_height", "default_height", "size"):
        if args.get(key) is not None:
            value = as_float(args[key])
            if value is None:
                return tool_error(f"{key} must be a number.", "INVALID_ARGS")
            if not math.isfinite(value) or (key != "z_offset" and value <= 0):
                return tool_error(f"{key} {args[key]!r} is out of range.", "INVALID_ARGS",
                                  hint="elevation_number_finite" if key == "z_offset" else "elevation_number_positive",
                                  argument=key)
            plan[key] = value
    if args.get("band") is not None:
        plan["band"] = int(args["band"])
    if args.get("elevation_range") is not None:
        pair, error = _pair(args["elevation_range"], "elevation_range")
        if error:
            return error
        plan["elevation_range"] = pair
    if args.get("level_ranges") is not None:
        levels, seen = [], set()
        for item in args["level_ranges"] or []:
            if not isinstance(item, dict) or item.get("index") is None:
                return tool_error("Each level_ranges entry needs index, lower and upper.", "INVALID_ARGS",
                                  hint="elevation_level_form")
            pair, error = _pair([item.get("lower"), item.get("upper")], f"level {item.get('index')}")
            if error:
                return error
            index = int(item["index"])
            if index in seen:
                return tool_error(f"Level index {index} is given twice.", "INVALID_ARGS",
                                  hint="elevation_level_once")
            seen.add(index)
            levels.append((index, pair[0], pair[1]))
        plan["level_ranges"] = levels
    for key in ("clamping", "binding", "z_from", "height_from"):
        if args.get(key) is not None:
            plan[key] = str(args[key]).strip()
    if plan.get("clamping") is not None and plan["clamping"] not in _CLAMPING:
        return tool_error(f"clamping {plan['clamping']!r} is not terrain, relative or absolute.", "INVALID_ARGS")
    if plan.get("binding") is not None and plan["binding"] not in _BINDING:
        return tool_error(f"binding {plan['binding']!r} is not vertex or centroid.", "INVALID_ARGS")
    if plan.get("height_from") and plan.get("extrusion_height") is not None:
        return tool_error("height_from and extrusion_height both give the extrusion height.", "INVALID_ARGS",
                          hint="elevation_height_sources")
    if args.get("extrusion") is not None:
        plan["extrusion"] = bool(args["extrusion"])
    elif plan.get("height_from") or plan.get("extrusion_height") is not None:
        plan["extrusion"] = True
    if plan.get("extrusion") is False and (plan.get("height_from") or plan.get("extrusion_height") is not None):
        return tool_error("extrusion is false but a height was given.", "INVALID_ARGS",
                          hint="elevation_extrusion_off")
    return plan


def _source(layer, text: str, context) -> dict:

    fields = layer.fields()
    index = fields.lookupField(text)
    if index >= 0:
        name = fields.at(index).name()
        return {"label": name, "text": QgsExpression.quotedColumnRef(name), "index": index}
    expression = QgsExpression(text)
    if expression.hasParserError():
        return tool_error(f"{text[:120]!r} is neither a field of {layer.name()} nor an expression that parses: "
                          f"{' '.join(expression.parserErrorString().split())[:160]}", "INVALID_ARGS",
                          hint="elevation_source_form", fields=fields.names()[:12])
    for column in expression.referencedColumns():
        everything = getattr(QgsFeatureRequest, "ALL_ATTRIBUTES", "#!allattributes!#")
        if column != everything and fields.lookupField(column) < 0:
            return _field_not_found_error(layer, column)
    expression.prepare(context)
    return {"label": text, "text": f"({text})", "expression": expression}


def _kind(layer) -> str:
    if isinstance(layer, QgsVectorLayer):
        return "vector"
    if isinstance(layer, QgsRasterLayer):
        return "raster"
    if isinstance(layer, QgsMeshLayer):
        return "mesh"
    if isinstance(layer, QgsPointCloudLayer):
        return "pointcloud"
    return "other"


def _open(plan: dict) -> dict:

    layer = resolve_layer(plan["layer_name"])
    if layer is None:
        return layer_not_found(plan["layer_name"])
    kind = _kind(layer)
    if kind == "pointcloud":
        return tool_error(f"{layer.name()} is a point cloud: its elevation is set with {_POINTCLOUD_TOOL}.",
                          "INVALID_ARGS", hint="elevation_pointcloud_keys", tool=_POINTCLOUD_TOOL)
    if kind == "other" or layer.elevationProperties() is None:
        return tool_error(f"{layer.name()} has no elevation properties in QGIS.", "INVALID_ARGS",
                          hint="elevation_layer_kinds")
    state = {"layer_id": layer.id(), "layer_name": layer.name(), "kind": kind, "plan": plan, "sources": []}

    other, where = (_LEVEL_KEYS, "raster or mesh only") if kind == "vector" else (_VECTOR_KEYS, "vector only")
    state["not_applied"] = {key: where for key in other if key in plan["given"]}
    if state["not_applied"] and not [key for key in plan["given"]
                                     if key != "layer_name" and key not in state["not_applied"]]:
        state["unchanged"] = True
        return state
    props = layer.elevationProperties()
    if kind == "raster":
        return _open_raster(layer, props, plan, state)
    if kind == "mesh":
        return _open_mesh(layer, props, plan, state)
    state["geometry"] = _geometry_kind(layer)
    if state["geometry"] == "polygon" and "size" in plan["given"]:
        state["not_applied"]["size"] = "point or line only"
    state["has_z"] = QgsWkbTypes.hasZ(layer.wkbType())
    if state["geometry"] == "polygon" and not is_remote_vector(layer) and (
            plan.get("extrusion") or kept_renderer(layer, "polygon")[0] is not None):
        request = QgsFeatureRequest()
        request.setNoAttributes()
        feedback = background.prime(QgsFeedback())
        if hasattr(request, "setFeedback"):
            request.setFeedback(feedback)
        from .layer_lookup import safe_feature_source
        ring_source, ring_err = safe_feature_source(layer)
        if ring_err:
            return ring_err
        state["rings"] = {"source": ring_source, "request": request, "feedback": feedback}
    context =QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    for key, positive in (("height_from", True), ("z_from", False)):
        if not plan.get(key):
            continue
        source = _source(layer, plan[key], context)
        if "_error" in source:
            return source
        source.update(key=key, positive=positive, valid=[], missing=0, not_positive=0)
        state["sources"].append(source)
    if not state["sources"]:
        return state
    request = QgsFeatureRequest()
    expressions = [s["expression"] for s in state["sources"] if "expression" in s]
    if not any(e.needsGeometry() for e in expressions):
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    columns = set()
    for source in state["sources"]:
        columns |= ({layer.fields().at(source["index"]).name()} if "index" in source
                    else set(source["expression"].referencedColumns()))
    if columns and all(layer.fields().lookupField(c) >= 0 for c in columns):
        request.setSubsetOfAttributes(sorted(columns), layer.fields())
    state.update(context=context, features=layer.getFeatures(request), total=layer.featureCount(),
                 read=0, cap=int(limits.current("MAX_FEATURES_MATERIALISED")))
    return state


def _geometry_kind(layer) -> str | None:

    for kind, member, before in (("point", "Point", "PointGeometry"), ("line", "Line", "LineGeometry"),
                                 ("polygon", "Polygon", "PolygonGeometry")):
        found = _member(Qgis, "GeometryType", member)
        if found is None:
            found = enum_member(QgsWkbTypes, "GeometryType", before, None)
        if found is not None and layer.geometryType() == found:
            return kind
    return None


def _version_error(what: str) -> dict:
    return tool_error(f"{what} needs QGIS 3.38 or newer.", "UNSUPPORTED_QGIS_VERSION",
                      hint="elevation_version_keys")


def _open_raster(layer, props, plan: dict, state: dict) -> dict:
    mode = plan.get("mode") or ("range_per_band" if plan.get("level_ranges") else
                                "fixed_range" if plan.get("elevation_range") else "surface")
    if mode not in ("surface", "fixed_range", "range_per_band", "off"):
        return tool_error(f"mode {mode} does not apply to a raster.", "INVALID_ARGS",
                          hint="elevation_raster_modes")
    count = layer.bandCount()
    if plan.get("band") is not None and not 1 <= plan["band"] <= count:
        return tool_error(f"band {plan['band']} is not a band of {layer.name()} (it has {count}).", "INVALID_ARGS",
                          hint="elevation_raster_bands", count=count)
    if mode != "surface" and mode != "off" and not hasattr(props, "setMode"):
        return _version_error(f"A raster {mode.replace('_', ' ')}")
    if mode == "fixed_range" and not plan.get("elevation_range"):
        return tool_error("mode fixed_range needs elevation_range.", "INVALID_ARGS",
                          hint="elevation_fixed_range", kind="raster")
    if mode == "range_per_band":
        levels = plan.get("level_ranges")
        if not levels:
            names = [layer.bandName(b) for b in range(1, min(count, 12) + 1)]
            return tool_error("mode range_per_band needs level_ranges, one [lower, upper] per band.", "INVALID_ARGS",
                              hint="elevation_levels_raster", layer=layer.name(), bands=names)
        wrong = [index for index, _, _ in levels if not 1 <= index <= count]
        if wrong:
            return tool_error(f"Band {wrong[0]} is not a band of {layer.name()} (bands 1 to {count}).",
                              "INVALID_ARGS", hint="elevation_raster_bands", count=count)
    state["mode"] = mode
    return state


def _open_mesh(layer, props, plan: dict, state: dict) -> dict:
    mode = plan.get("mode") or ("range_per_group" if plan.get("level_ranges") else
                                "fixed_range" if plan.get("elevation_range") else None)
    if mode is not None and mode not in _MESH_MODES:
        return tool_error(f"mode {mode} does not apply to a mesh.", "INVALID_ARGS",
                          hint="elevation_mesh_modes")
    if plan.get("band") is not None:
        return tool_error("band applies to a raster; a mesh has dataset groups.", "INVALID_ARGS",
                          hint="elevation_mesh_groups")
    if mode is not None and not hasattr(props, "setMode"):
        return _version_error(f"A mesh {mode.replace('_', ' ')}")
    if mode == "fixed_range" and not plan.get("elevation_range"):
        return tool_error("mode fixed_range needs elevation_range.", "INVALID_ARGS",
                          hint="elevation_fixed_range", kind="mesh")
    if mode == "range_per_group":
        count = layer.datasetGroupCount()
        levels = plan.get("level_ranges")
        if not levels:
            names = [f"{g}: {layer.datasetGroupMetadata(g).name()}" for g in range(min(count, 12))]
            return tool_error("mode range_per_group needs level_ranges, one [lower, upper] per dataset group.",
                              "INVALID_ARGS", hint="elevation_levels_mesh", layer=layer.name(), groups=names)
        wrong = [index for index, _, _ in levels if not 0 <= index < count]
        if wrong:
            return tool_error(f"Dataset group {wrong[0]} is not a group of {layer.name()} (0 to {count - 1}).",
                              "INVALID_ARGS")
    state["mode"] = mode
    return state


def _read(state: dict) -> bool:

    context = state["context"]
    for count, feature in enumerate(state["features"], 1):
        state["read"] += 1
        context.setFeature(feature)
        for source in state["sources"]:
            if "index" in source:
                value = feature[source["index"]]
            else:
                value = source["expression"].evaluate(context)
                if source["expression"].hasEvalError():
                    value = None
            try:
                number = None if _is_qgis_null(value) else float(value)
            except (TypeError, ValueError):
                number = None
            if number is None or not math.isfinite(number):
                source["missing"] += 1
            elif source["positive"] and number <= 0:
                source["not_positive"] += 1
            else:
                source["valid"].append(number)
        if state["read"] >= state["cap"]:
            return True
        if count >= STATS_CHUNK:
            return False
    return True


def _close(state: dict) -> None:
    state["features"] = None
    state.pop("context", None)
    for source in state["sources"]:
        source.pop("expression", None)


def _decide(state: dict) -> dict:

    plan, decided = state["plan"], {"notes": []}
    if state["sources"] and state["read"] < state["total"]:
        decided["notes"].append(f"Counted the first {state['read']:,} of {state['total']:,} features.")
    for source in state["sources"]:
        valid = source.pop("valid")
        counted = {"read": state["read"], "real": len(valid), "missing": source["missing"]}
        if valid:
            counted.update(min=_num(min(valid)), max=_num(max(valid)))
        if source["key"] == "height_from":
            counted["not_positive"] = source["not_positive"]
            default = plan.get("default_height")
            if default is None:
                if not valid:
                    return tool_error(f"{source['label']} holds no height above zero in the {state['read']:,} "
                                      f"features read of {state['layer_name']}.", "INVALID_ARGS",
                                      hint="elevation_no_heights")
                default = round(statistics.median(valid), 1) or 1.0
                decided["default_from"] = "median of the real heights"
            else:
                decided["default_from"] = "default_height"
            decided["default_height"] = default
            number = f"to_real({source['text']})"
            decided["height_expression"] = f"if(coalesce({number}, 0) > 0, {number}, {_literal(default)})"
            decided["heights"] = counted
        else:
            decided["z_expression"] = f"coalesce(to_real({source['text']}), 0)"
            decided["z_values"] = counted
    return decided


def _literal(value: float) -> str:
    return repr(float(value)) if not float(value).is_integer() else str(int(value))


def _apply(state: dict, decided: dict) -> dict:
    layer = QgsProject.instance().mapLayer(state["layer_id"])
    if layer is None:
        return tool_error(f"{state['layer_name']} was removed while it was read.", "LAYER_NOT_FOUND",
                          hint="elevation_layer_removed")
    plan, props = state["plan"], layer.elevationProperties()
    if state.get("unchanged"):
        decided["notes"].insert(0, f"Nothing changed on {layer.name()}: every key sent is for another kind of layer.")
    else:
        if plan.get("z_offset") is not None:
            props.setZOffset(plan["z_offset"])
        if plan.get("z_scale") is not None:
            props.setZScale(plan["z_scale"])
        if state["kind"] == "raster":
            _apply_raster(props, plan, state["mode"])
        elif state["kind"] == "mesh":
            _apply_mesh(props, plan, state["mode"])
        else:
            _apply_vector(layer, props, plan, state, decided)
        layer.triggerRepaint()
    result = {"layer_name": layer.name(), "layer_type": state["kind"], "elevation": _read_back(layer),
              "has_elevation": bool(props.hasElevation())}
    if state.get("not_applied"):
        result["not_applied"] = state["not_applied"]
    for key in ("heights", "default_height", "default_from", "z_values", "renderer_3d"):
        if decided.get(key) is not None:
            result[key] = decided[key]
    if decided.get("notes"):
        result["note"] = " ".join(decided["notes"])
    return result


def _apply_raster(props, plan: dict, mode: str) -> None:
    if mode == "off":
        props.setEnabled(False)
        return
    props.setEnabled(True)
    if hasattr(props, "setMode"):
        props.setMode(_member(Qgis, "RasterElevationMode", _RASTER_MODES[mode]))
    if mode == "surface":
        props.setBandNumber(plan.get("band") or props.bandNumber() or 1)
    elif mode == "fixed_range":
        props.setFixedRange(QgsDoubleRange(*plan["elevation_range"]))
    else:
        props.setFixedRangePerBand(_level_ranges(plan["level_ranges"]))


def _apply_mesh(props, plan: dict, mode: str | None) -> None:
    if mode is None:
        return
    props.setMode(_member(Qgis, "MeshElevationMode", _MESH_MODES[mode]))
    if mode == "fixed_range":
        props.setFixedRange(QgsDoubleRange(*plan["elevation_range"]))
    elif mode == "range_per_group":
        props.setFixedRangePerGroup(_level_ranges(plan["level_ranges"]))


def _property_key(name: str):
    return _member(QgsMapLayerElevationProperties, "Property", name)


def _symbol_key(name: str):


    from qgis.core import QgsAbstract3DSymbol

    key = _member(QgsAbstract3DSymbol, "Property", name)
    return key if key is not None else _member(QgsAbstract3DSymbol, "Property", "Property" + name)


def _apply_vector(layer, props, plan: dict, state: dict, decided: dict) -> None:
    clamping = plan.get("clamping")
    if clamping is None and decided.get("z_expression") and not state["has_z"]:

        clamping = "absolute"
        decided["notes"].append("Clamping set to absolute: the z comes from the field on a layer without z.")
    if clamping is not None:
        props.setClamping(_member(Qgis, "AltitudeClamping", _CLAMPING[clamping]))
    if plan.get("binding") is not None:
        props.setBinding(_member(Qgis, "AltitudeBinding", _BINDING[plan["binding"]]))
    collection = QgsPropertyCollection(props.dataDefinedProperties())
    if decided.get("z_expression"):
        collection.setProperty(_property_key("ZOffset"), QgsProperty.fromExpression(decided["z_expression"]))
    extrusion = plan.get("extrusion")
    if extrusion is not None:
        props.setExtrusionEnabled(extrusion)
        if extrusion:
            height = decided.get("default_height") or plan.get("extrusion_height") or props.extrusionHeight() or 10.0
            props.setExtrusionHeight(float(height))
        if decided.get("height_expression"):
            collection.setProperty(_property_key("ExtrusionHeight"),
                                   QgsProperty.fromExpression(decided["height_expression"]))
        elif plan.get("extrusion_height") is not None or not extrusion:
            collection.setProperty(_property_key("ExtrusionHeight"), QgsProperty())
    props.setDataDefinedProperties(collection)
    kind = state["geometry"]
    if kind is None:
        return


    if kept_renderer(layer, kind)[0] is not None or extrusion or (kind != "polygon" and (
            plan.get("size") is not None or not hasattr(layer, "renderer3D") or layer.renderer3D() is None)):
        decided["renderer_3d"] = _set_renderer_3d(layer, props, kind, extrusion is not None, plan.get("size"))


def _set_renderer_3d(layer, props, kind: str, extrusion_asked: bool, size: float | None) -> dict | str:










    try:
        import qgis._3d as q3d
    except ImportError:
        return "unavailable: this QGIS build has no 3D support"
    old, symbols = kept_renderer(layer, kind)

    new = getattr(q3d, SYMBOL_CLASSES[kind])() if old is None else None
    out = {"symbol": kind}
    for index, symbol in enumerate(symbols or [new]):
        facts = _follow_layer(symbol, layer, props, kind, old is None or extrusion_asked, size,
                              keep_extrusion=old is not None and not extrusion_asked)
        if index == 0:
            out.update(facts)
    painted = None
    if old is not None:
        kept = material_access(symbols[0])[0]()
        color = kept.diffuse() if hasattr(kept, "diffuse") else None
        layer.setRenderer3D(old)
    elif kind == "polygon":

        painted, color = paint(new, layer), None
        layer.setRenderer3D(q3d.QgsVectorLayer3DRenderer(new))
    else:
        renderer, painted = painted_renderer(new, layer)
        color = None
        layer.setRenderer3D(renderer)
    out["kept_style"] = old is not None
    if color is not None:
        out["color"] = color.name()
    if painted:
        out.update(painted)
    return out


def _follow_layer(symbol, layer, props, kind: str, reshape: bool, size: float | None,
                  keep_extrusion: bool) -> dict:

    height_key = _symbol_key("ExtrusionHeight")
    if kind != "point":
        kept_height, kept_expression = symbol.extrusionHeight(), _property_of(symbol, height_key)
    symbol.setDefaultPropertiesFromLayer(layer)
    collection = QgsPropertyCollection(symbol.dataDefinedProperties())
    if kind == "point":

        collection.setProperty(height_key, QgsProperty())
    elif keep_extrusion:
        symbol.setExtrusionHeight(kept_height)
        collection.setProperty(height_key, kept_expression)
    elif not props.extrusionEnabled():

        collection.setProperty(height_key, QgsProperty())
    symbol.setDataDefinedProperties(collection)
    out = {}
    if kind == "point":
        out.update(_point_shape(symbol, props, reshape, size))
    else:
        if kind == "line":
            out.update(_line_look(symbol, layer, props, reshape, size))
        dd = QgsPropertyCollection(symbol.dataDefinedProperties())
        out["extrusion"] = "data-defined" if dd.isActive(height_key) else _num(symbol.extrusionHeight())
    out["clamping"] = _clamping_word(symbol.altitudeClamping())
    if QgsPropertyCollection(symbol.dataDefinedProperties()).isActive(_symbol_key("Height")):
        out["z"] = "data-defined"
    return out


def _line_look(symbol, layer, props, reshape: bool, size: float | None) -> dict:




    if reshape or size is not None:
        if props.extrusionEnabled() or size is not None:
            symbol.setRenderAsSimpleLines(False)
            if size is not None:
                symbol.setWidth(float(size))
            if not props.extrusionEnabled():
                symbol.setExtrusionHeight(float(size))
        else:
            symbol.setRenderAsSimpleLines(True)
            symbol.setWidth(line_width_px(layer))
    if symbol.renderAsSimpleLines():
        return {"look": "line", "width_px": _num(symbol.width())}
    return {"look": "wall" if props.extrusionEnabled() else "tube", "width": _num(symbol.width())}


def _point_shape(symbol, props, reshape: bool, size: float | None) -> dict:





    from qgis._3d import QgsPoint3DSymbol
    from qgis.PyQt.QtGui import QMatrix4x4

    shapes = getattr(QgsPoint3DSymbol, "Shape", QgsPoint3DSymbol)
    if reshape:
        symbol.setShape(shapes.Cylinder if props.extrusionEnabled() else shapes.Sphere)
    cylinder = symbol.shape() == shapes.Cylinder
    held = dict(symbol.shapeProperties())
    radius = float(size) / 2 if size is not None else float(held.get("radius") or 10.0)
    held = {"radius": radius} if not cylinder else {"radius": radius, "length": float(held.get("length") or 10.0)}
    collection = QgsPropertyCollection(symbol.dataDefinedProperties())
    scale, lift = (getattr(QgsPoint3DSymbol, name, None) for name in ("ScaleZ", "TranslationZ"))
    for key in (scale, lift):
        if key is not None:
            collection.setProperty(key, QgsProperty())
    z = _property_of(props, _property_key("ZOffset"))
    z_text = (z.expressionString() or QgsExpression.quotedColumnRef(z.field())) if z.isActive() else None
    height = _property_of(props, _property_key("ExtrusionHeight"))
    height_text = None
    if cylinder and props.extrusionEnabled():
        held["length"] = float(props.extrusionHeight() or 10.0)
        if height.isActive() and scale is not None:
            height_text = height.expressionString() or QgsExpression.quotedColumnRef(height.field())
            collection.setProperty(scale, QgsProperty.fromExpression(height_text))
            held["length"] = 1.0

    half = f"({height_text}) / 2" if height_text else (repr(held["length"] / 2) if cylinder else None)
    offset = float(props.zOffset())
    out = {}
    symbol.setTransform(QMatrix4x4())
    if lift is not None:
        parts = [part for part in (f"({z_text})" if z_text else None, repr(offset) if offset else None, half) if part]
        if parts:
            collection.setProperty(lift, QgsProperty.fromExpression(" + ".join(parts)))
    else:
        rise = offset + (held["length"] / 2 if cylinder else 0.0)
        if rise:


            lifted = QMatrix4x4()
            z_up = int(Qgis.QGIS_VERSION_INT) >= 34400
            lifted.translate(0, 0 if z_up else rise, rise if z_up else 0)
            symbol.setTransform(lifted)
        if z_text:
            out["z_not_drawn"] = ("this QGIS draws a point's 3D shape at the point's own z: the shape has no "
                                  "data-defined lift before QGIS 4")
    symbol.setShapeProperties(held)
    symbol.setDataDefinedProperties(collection)
    out.update(shape=QgsPoint3DSymbol.shapeToString(symbol.shape()), size=_num(2 * radius))
    if cylinder:
        out["height"] = "data-defined" if height_text else _num(held["length"])
    if z_text and lift is not None:
        out["z"] = "data-defined"
    return out


def _clamping_word(value) -> str | None:
    return _name_of(value, _CLAMPING, Qgis, "AltitudeClamping")


def _property_of(owner, key) -> QgsProperty:







    collection = QgsPropertyCollection(owner.dataDefinedProperties())
    found = collection.property(key)
    return QgsProperty(found) if found is not None else QgsProperty()


def _expression_of(props, name: str) -> str | None:
    prop = _property_of(props, _property_key(name))
    if not prop.isActive():
        return None
    return prop.expressionString() or prop.field() or None


def _read_back(layer) -> dict:

    props, kind = layer.elevationProperties(), _kind(layer)
    out = {"z_offset": _num(props.zOffset()), "z_scale": _num(props.zScale())}
    if kind == "vector":
        out.update(clamping=_clamping_word(props.clamping()),
                   binding=_name_of(props.binding(), _BINDING, Qgis, "AltitudeBinding"),
                   extrusion=bool(props.extrusionEnabled()))
        if props.extrusionEnabled():
            out["extrusion_height"] = _num(props.extrusionHeight())
        for key, name in (("z_expression", "ZOffset"), ("extrusion_expression", "ExtrusionHeight")):
            text = _expression_of(props, name)
            if text:
                out[key] = text
        return out
    if kind == "raster":
        out["represents_elevation"] = bool(props.isEnabled())
        mode = props.mode() if hasattr(props, "mode") else None
        word = _name_of(mode, _RASTER_MODES, Qgis, "RasterElevationMode") if mode is not None else "surface"
        out["mode"] = word or "dynamic_range_per_band"
        if word == "surface":
            out["band"] = props.bandNumber()
        elif word == "fixed_range":
            out["elevation_range"] = _range_list(props.fixedRange())
        elif word == "range_per_band":
            out["level_ranges"] = _levels_out(props.fixedRangePerBand())
        return out
    if hasattr(props, "mode"):
        word = _name_of(props.mode(), _MESH_MODES, Qgis, "MeshElevationMode")
        out["mode"] = word
        if word == "fixed_range":
            out["elevation_range"] = _range_list(props.fixedRange())
        elif word == "range_per_group":
            out["level_ranges"] = _levels_out(props.fixedRangePerGroup())
    return out


def _rings_meet(read: dict, cancelled) -> dict:







    halted, over, failure = threading.Event(), threading.Event(), []
    meet = {"count": 0, "fids": [], "read": 0, "oversize": 0, "cut": None}

    def reader(source, request, feedback):
        try:
            with background.on_any_failure(failure.append):
                _scan_rings(source, request, meet, halted)
        finally:
            over.set()

    background.start_kept_thread(reader, read["source"], read["request"], read["feedback"],
                                 name="set_layer_elevation rings")
    if background.stop_came_first(over, cancelled):
        halted.set()
        read["feedback"].cancel()
        raise InterruptedError("Stopped while the polygons' rings were read")
    if failure:
        raise failure[0]
    return meet


def _scan_rings(source, request, meet: dict, halted) -> None:
    budget = VertexBudget()
    features = source.getFeatures(request)
    try:
        for count, feature in enumerate(features, 1):
            if halted.is_set():
                return
            geometry = feature.geometry()
            if geometry is None or geometry.isEmpty():
                continue
            meet["read"] += 1
            if budget.oversize(geometry) is not None:
                meet["oversize"] += 1
            elif _a_vertex_repeats(geometry):
                meet["count"] += 1
                if len(meet["fids"]) < 3:
                    meet["fids"].append(feature.id())
            why = budget.exhausted()
            if why:
                meet["cut"] = budget.stop_reason(why)
                return
            background.breathe(count)
    finally:
        features.close()


def _a_vertex_repeats(geometry) -> bool:


    if QgsWkbTypes.isCurvedType(geometry.wkbType()):
        geometry = QgsGeometry(geometry.constGet().segmentize())
    for rings in geometry.asMultiPolygon() if geometry.isMultipart() else [geometry.asPolygon()]:
        seen = set()
        for ring in rings:
            last = None
            for point in ring[:-1]:
                key = (point.x(), point.y())
                if key == last:
                    continue
                if key in seen:
                    return True
                seen.add(key)
                last = key
    return False


def _stopped() -> dict:
    return tool_error("Stopped while the layer's heights were read.", "CANCELLED", hint="elevation_stopped")


def _set_layer_elevation(args: dict) -> dict:
    plan = _plan(args)
    if "_error" in plan:
        return plan
    cancelled = net.current_cancel_check()
    meet = None
    try:
        state = run_on_main_thread(_open, plan, timeout=60)
        if "_error" in state:
            return state
        if state["sources"]:
            try:
                while True:
                    if cancelled is not None and cancelled():
                        return _stopped()
                    if run_on_main_thread(_read, state, timeout=120):
                        break
            finally:
                run_cleanup_on_main_thread(_close, state, timeout=30)
        if state.get("rings"):
            meet = _rings_meet(state.pop("rings"), cancelled)
            if meet["count"]:
                return tool_error(
                    f"{meet['count']:,} polygon(s) of {state['layer_name']} have rings that meet at a point "
                    f"(fid {', '.join(str(fid) for fid in meet['fids'])}): QGIS 3.44 to 4.2 crash drawing such a "
                    "polygon in 3D, so nothing was set on the layer.", "GEOMETRY_CRASHES_3D",
                    hint="elevation_rings_meet", layer=state["layer_name"], count=meet["count"], fids=meet["fids"])
        decided = _decide(state)
        if "_error" in decided:
            return decided
        if meet and meet.get("cut"):
            decided["notes"].append(f"Rings checked on the first {meet['read']:,} polygons ({meet['cut']}).")
        if meet and meet["oversize"]:
            decided["notes"].append(f"Rings not checked on {meet['oversize']:,} polygons past the vertex cap.")
        return run_on_main_thread(_apply, state, decided, timeout=60)
    except InterruptedError:
        return _stopped()


__all__ = ["register_layer_elevation_tools"]
