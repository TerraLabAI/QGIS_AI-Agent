# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import importlib
import os

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core.qgis_plugins import QGIS_PROVIDERS
from ..core.tool_registry import NAMED_LAYER, Tool, ToolRegistry



MODEL_FORMATS = ("obj", "stl")
MODEL_MAX_CELLS = 1_000_000


def _lazy(module_name: str, attr: str):

    target = None

    def call(*args, **kwargs):
        nonlocal target
        if target is None:
            target = getattr(importlib.import_module(f".{module_name}", __package__), attr)
        return target(*args, **kwargs)

    call.__name__ = attr
    return call


_add_vector_source = _lazy("data_inspect", "_add_vector_source")
_add_field = _lazy("layer_io_tools", "_add_field")
_add_field_off_main = _lazy("layer_io_tools", "_add_field_off_main")
_export_layer = _lazy("layer_io_tools", "_export_layer")
_export_3d_model = _lazy("model_export", "_export_3d_model")
_get_algorithm_help = _lazy("processing_help", "_get_algorithm_help")
_list_algorithms = _lazy("processing_help", "_list_algorithms")
_cancel_task = _lazy("processing_run", "_cancel_task")
_get_task_status = _lazy("processing_run", "_get_task_status")
_list_tasks = _lazy("processing_run", "_list_tasks")
_run_processing = _lazy("processing_run", "_run_processing")
prepare_inputs = _lazy("processing_run", "prepare_inputs")
_get_layer_info = _lazy("project_tools", "_get_layer_info")
_info_apart = _lazy("whole_file", "info_apart")
_get_project_context = _lazy("project_tools", "_get_project_context")
_get_project_info = _lazy("project_tools", "_get_project_info")
_list_layers = _lazy("project_tools", "_list_layers")
_remove_layer = _lazy("project_tools", "_remove_layer")
_zoom_to_layer = _lazy("project_tools", "_zoom_to_layer")
_check_geometry_validity = _lazy("query_tools", "_check_geometry_validity")
_evaluate_expression = _lazy("query_tools", "_evaluate_expression")
_get_features = _lazy("query_tools", "_get_features")
_get_features_off_main = _lazy("query_tools", "_get_features_off_main")
_get_field_statistics = _lazy("query_tools", "_get_field_statistics")
_get_provider_capabilities = _lazy("query_tools", "_get_provider_capabilities")
_get_raster_band_stats = _lazy("query_tools", "_get_raster_band_stats")
_get_renderer_info = _lazy("query_tools", "_get_renderer_info")
_raster_sample = _lazy("query_tools", "_raster_sample")
_samples_in_worker = _lazy("query_tools", "_samples_in_worker")
_flash_features = _lazy("style_tools", "_flash_features")
_set_layer_labels = _lazy("style_tools", "_set_layer_labels")
_set_layer_style = _lazy("style_tools", "_set_layer_style")
_style_reads_rows = _lazy("style_tools", "_style_reads_rows")
_prepare_layer_style = _lazy("raster_overviews", "prepare_layer_style")
_paid_algorithm_refusal = _lazy("guards", "paid_algorithm_refusal")
_labels_field_refusal = _lazy("guards", "labels_field_refusal")
resolve_layer = _lazy("_layers", "resolve_layer")


_PYTHON_ALGORITHMS = frozenset({"qgis:advancedpythonfieldcalculator"})



_FORMULA_FILE_NAMES = frozenset({
    "load", "loads", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt", "fromfile",
    "tofile", "memmap", "fromregex", "DataSource", "ctypeslib", "lib", "f2py", "testing", "distutils",
    "info", "source", "dump", "dumps",
})


def _plain_formula(formula: object) -> bool:






    import ast

    try:
        tree = ast.parse(str(formula or ""), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    try:
        import numpy
    except ImportError:
        numpy = None

    def numpy_name(name: str) -> bool:
        return (not name.startswith("_") and name not in _FORMULA_FILE_NAMES
                and (numpy is None or hasattr(numpy, name)))

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, complex, bool)):


            return False
        if isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
                             ast.Constant, ast.Load, ast.operator, ast.unaryop, ast.boolop, ast.cmpop,
                             ast.Tuple, ast.List, ast.Subscript, ast.Slice, ast.keyword)):
            continue
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                return False
            continue
        if isinstance(node, ast.Attribute):
            if not (isinstance(node.value, ast.Name) and node.value.id in ("numpy", "np")
                    and numpy_name(node.attr)):
                if node.attr.startswith("_") or node.attr in _FORMULA_FILE_NAMES or not (
                        isinstance(node.value, ast.Name) and len(node.value.id) == 1):
                    return False
            continue
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and not numpy_name(func.id):
                return False
            if not isinstance(func, (ast.Name, ast.Attribute)):
                return False
            continue
        return False
    return True


def _gdal_command_line_is_code(args: dict) -> bool:









    algorithm = str(args.get("algorithm_id") or "").strip().lower()
    if not algorithm.startswith("gdal:"):
        return False
    params = args.get("parameters") if isinstance(args.get("parameters"), dict) else {}
    folded = [str(key).upper() for key in params]
    if len(set(folded)) != len(folded):
        return True
    for key, value in params.items():
        name = str(key).upper()
        if name == "EXTRA" and str(value or "").strip():
            return True
        if name == "FORMULA" and algorithm == "gdal:rastercalculator" and not _plain_formula(value):
            return True
        for text in (value if isinstance(value, (list, tuple)) else [value]):
            if isinstance(text, str) and any(mark in text for mark in '"%`$\n\r'):
                return True
    return False


def _runs_a_script(args: dict) -> bool:









    algorithm = str(args.get("algorithm_id") or "").strip().lower()
    return (algorithm.startswith(("script:", "model:", "project:")) or algorithm in _PYTHON_ALGORITHMS
            or (":" in algorithm and algorithm.split(":", 1)[0] not in QGIS_PROVIDERS)
            or algorithm.endswith(("postgisexecutesql", "spatialiteexecutesql", "postgisexecuteandloadsql"))
            or _gdal_command_line_is_code(args))


def _processing_plan(args: dict) -> tuple[str, list]:
    return str(args.get("algorithm_id") or ""), [args.get("parameters")]


def _export_gpkg_table(args: dict, path: str) -> str | None:

    if os.path.splitext(path)[1].lower() != ".gpkg":
        return None
    if args.get("layer_name_in_file"):
        return str(args["layer_name_in_file"])
    from . import guards

    return guards.layer_table_name(args.get("layer_name"), strip=False)


def register_core_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="get_project_context",
        danger="read",
        visible=1,
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the project"),
        input_schema={
            "type": "object",
            "properties": {
                "verbose": {"type": "boolean"},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                },
            },
            "required": [],
        },
        handler=_get_project_context,
    ))

    registry.register(Tool(
        name="get_project_info",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the project details"),
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_get_project_info,
    ))

    registry.register(Tool(
        name="list_layers",
        danger="read",
        visible=2,
        label=QT_TRANSLATE_NOOP("AIAgent", "List the layers"),
        input_schema={
            "type": "object",


            "x-verbose-extent": True,
            "properties": {
                "verbose": {
                    "type": "boolean",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                },
            },
            "required": [],
        },
        handler=_list_layers,
    ))

    registry.register(Tool(
        name="get_layer_info",
        danger="read",
        visible=3,
        label=QT_TRANSLATE_NOOP("AIAgent", "Inspect {layer_name}"),
        input_schema={
            "type": "object",
            "x-summary-without-rows": True,
            "properties": {
                "layer_name": {"type": "string"},
                "detail": {"type": "string", "enum": ["summary", "full"]},
            },
            "required": ["layer_name"],
        },
        handler=_get_layer_info,
        background=_info_apart,
    ))

    registry.register(Tool(
        name="add_vector_layer",
        danger="write",
        loads_source=True, check_shape="arrives",
        label=QT_TRANSLATE_NOOP("AIAgent", "Add {path}[ as {name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                },
                "name": {"type": "string"},
                "layer": {"type": "string"},


                "crs": {"type": "string"},
            },
            "required": ["path"],
        },
        handler=_add_vector_source,


        background=True,
    ))






    registry.register(Tool(
        name="remove_layer",
        danger="destructive",
        check_shape="removed",
        removes_layer_at="layer_name",
        label=QT_TRANSLATE_NOOP("AIAgent", "Remove {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
            },
            "required": ["layer_name"],
        },
        handler=_remove_layer,
    ))

    registry.register(Tool(
        name="zoom_to_layer",
        layer_use="keep",
        sets_view=True,
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Zoom to {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
            },
            "required": ["layer_name"],
        },
        handler=_zoom_to_layer,
    ))

    registry.register(Tool(
        name="get_features",
        danger="read",
        visible=4,
        label=QT_TRANSLATE_NOOP("AIAgent", "Read features of {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "expression": {"type": "string"},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 1000000000,
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 1000,
                },
                "order_by": {"type": "string", "minLength": 1},
                "descending": {"type": "boolean"},
                "include_geometry": {
                    "type": "boolean",
                },
            },
            "required": ["layer_name"],


            "x-field-expressions": True,
        },
        handler=_get_features,


        background=_get_features_off_main,
    ))

    registry.register(Tool(
        name="run_processing",
        derives_layers=True,
        danger="write",
        visible=6,
        card="algorithm",
        input_schema={
            "type": "object",


            "x-source-expression": True,
            "properties": {
                "algorithm_id": {
                    "type": "string",
                },
                "parameters": {"type": "object", "maxProperties": 500},
                "output_name": {
                    "type": "string",
                },


                "add_to_project": {
                    "type": "boolean",
                },
                "async": {
                    "type": "boolean",
                },
                "confirm_large": {
                    "type": "boolean",
                },
                "invalid_geometry_filter": {
                    "type": "string",
                    "enum": ["default", "skip", "abort"],
                },
            },
            "required": ["algorithm_id", "parameters"],
        },
        handler=_run_processing,


        prepare=prepare_inputs,
        always_confirm=_runs_a_script,
        argument_check=_paid_algorithm_refusal,
        processing=_processing_plan,
    ))

    registry.register(Tool(
        name="get_task_status",
        reads_task=True,
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Check the running task"),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
            },
            "required": ["task_id"],
        },
        handler=_get_task_status,
    ))

    registry.register(Tool(
        name="cancel_task",
        reads_task=True,
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Cancel the running task"),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
            },
            "required": ["task_id"],
        },
        handler=_cancel_task,
    ))

    registry.register(Tool(
        name="list_tasks",
        reads_task=True,
        danger="read",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_list_tasks,
    ))

    registry.register(Tool(
        name="evaluate_expression",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Evaluate an expression"),
        input_schema={
            "type": "object",
            "properties": {
                "expression": {"type": "string"},
                "layer_name": {
                    "type": "string",
                },
                "feature_id": {
                    "type": "integer",
                    "minimum": -1,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000,
                },
            },
            "required": ["expression"],
        },
        handler=_evaluate_expression,
    ))

    registry.register(Tool(
        name="get_field_statistics",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Statistics of {field} in {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "field": {"type": "string"},
                "group_by": {"type": "string"},
                "filter": {"type": "string"},
            },
            "required": ["layer_name", "field"],


            "x-field-expression": True,


            "x-group-by-expression": True,
        },
        handler=_get_field_statistics,



        background=True,
    ))

    registry.register(Tool(
        name="get_renderer_info",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the style of {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "filter": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000},
            },
            "required": ["layer_name"],
        },
        handler=_get_renderer_info,
    ))

    registry.register(Tool(
        name="raster_sample",
        danger="read",
        xy_crs=("crs", NAMED_LAYER),
        label=QT_TRANSLATE_NOOP("AIAgent", "Sample {layer_name} at a point"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "band": {"type": "integer", "minimum": 1, "maximum": 65535},
                "crs": {"type": "string"},
            },
            "required": ["layer_name", "x", "y"],
        },
        handler=_raster_sample,

        background=_samples_in_worker,
    ))

    registry.register(Tool(
        name="get_raster_band_stats",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Statistics of {layer_name}[, band {band}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "band": {"type": "integer", "minimum": 1, "maximum": 65535},
                "class_counts": {"type": "boolean"},
                "ranges": {"type": "array", "items": {"type": "array", "items": {"type": ["number", "null"]},
                                                      "minItems": 2, "maxItems": 2}, "maxItems": 50},
            },
            "required": ["layer_name"],
        },
        handler=_get_raster_band_stats,





        background=True,
    ))

    registry.register(Tool(
        name="get_provider_capabilities",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
            },
            "required": ["layer_name"],
        },
        handler=_get_provider_capabilities,
    ))

    registry.register(Tool(
        name="check_geometry_validity",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Check the geometries of {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000},
            },
        },
        handler=_check_geometry_validity,
        background=True,
    ))

    registry.register(Tool(
        name="set_layer_style",
        layer_use="keep",
        danger="write",
        check_shape="layer",
        visible=9,
        label=QT_TRANSLATE_NOOP("AIAgent", "Style {layer_name}"),
        input_schema={
            "type": "object",


            "x-carto-defaults": True,
            "properties": {
                "layer_name": {"type": "string"},
                "style_type": {
                    "type": "string",
                    "enum": ["single", "categorized", "graduated", "cluster", "pie", "bar", "diagram"],
                },
                "field": {
                    "type": "string",
                },
                "color": {
                    "type": "string",
                },
                "color_ramp": {
                    "type": "string",
                },
                "classification_mode": {
                    "type": "string",
                    "enum": ["equal_interval", "quantile", "jenks", "pretty"],
                },
                "classes": {"type": "integer", "minimum": 1, "maximum": 100},
                "max_classes": {"type": "integer", "minimum": 1, "maximum": 500},
                "null_class_color": {
                    "type": "string",
                },
                "size_expression": {
                    "type": "string",
                },
                "fill": {
                    "type": "string",
                    "enum": ["solid", "none"],
                },
                "opacity": {"type": "number", "minimum": 0, "maximum": 1},
                "stroke_color": {"type": "string"},
                "stroke_width": {"type": "number", "minimum": 0, "maximum": 1000},
                "size": {"type": "number", "minimum": 0, "maximum": 1000},
                "cluster_distance": {"type": "number", "minimum": 0, "maximum": 10000},
                "min_size": {"type": "number", "minimum": 0, "maximum": 1000},
                "max_size": {"type": "number", "minimum": 0, "maximum": 1000},
                "label_color": {"type": "string"},
                "fields": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 12},
                "diagram_fields": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 12},
                "diagram_type": {"type": "string", "enum": ["pie", "bar", "stacked_bar"]},
                "diagram_scale": {"type": "string", "enum": ["total", "fixed"]},
                "size_field": {"type": "string"},
                "colors": {"type": "array", "items": {"type": "string"}, "maxItems": 12},
                "diagram_size": {"type": "number", "minimum": 1, "maximum": 1000},
                "multi_channel": {"type": "boolean"},
                "multi_channel_min_size": {"type": "number", "minimum": 0.1, "maximum": 1000},
                "multi_channel_max_size": {"type": "number", "minimum": 0.1, "maximum": 1000},
                "legend_image": {"type": "string"},
                "color_field": {"type": "string"},
                "keep_colors": {"type": "boolean"},
                "stroke_width_unit": {"type": "string", "enum": ["mm", "map_units"]},
                "label_field": {"type": "string"},


                "breaks": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 101},
                "invert_ramp": {"type": "boolean"},
                "color_stops": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 8},
                "null_class_label": {"type": "string"},
                "value_expression": {"type": "string"},
                "categories": {"type": "array", "items": {
                    "type": "object", "required": ["value"], "properties": {
                        "value": {"type": ["string", "number", "boolean", "null"]}, "label": {"type": "string"},
                        "color": {"type": "string"}, "size": {"type": "number"}, "width": {"type": "number"}}}},


                "symbol": {"type": "string"},
            },
            "required": ["layer_name", "style_type"],


            "x-colours-3d": True,
        },
        handler=_set_layer_style,



        background=_style_reads_rows,


        prepare=_prepare_layer_style,
    ))

    registry.register(Tool(
        name="list_algorithms",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Search the processing tools[ for {search}]"),
        input_schema={
            "type": "object",
            "properties": {
                "search": {
                    "type": "string",
                },
                "limit": {"type": "integer", "minimum": 0, "maximum": 5000},
            },
            "required": [],
        },
        handler=_list_algorithms,
    ))

    registry.register(Tool(
        name="get_algorithm_help",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read the help of {algorithm_id}"),
        input_schema={
            "type": "object",
            "properties": {
                "algorithm_id": {"type": "string"},
            },
            "required": ["algorithm_id"],
        },
        handler=_get_algorithm_help,
    ))

    registry.register(Tool(
        name="set_layer_labels",
        layer_use="keep",
        danger="write",
        check_shape="layer",
        label=QT_TRANSLATE_NOOP("AIAgent", "Label {layer_name}[ by {field}]"),
        input_schema={
            "type": "object",


            "x-carto-defaults": True,
            "properties": {
                "layer_name": {"type": "string"},
                "field": {"type": "string"},
                "expression": {"type": "string"},
                "rules": {"type": "array", "items": {"type": "object"}},
                "placement": {"type": "string", "enum": ["curved", "parallel", "line", "around_point", "horizontal",
                                                         "cartographic", "over_point", "perimeter",
                                                         "perimeter_curved", "free"]},
                "format_numbers": {"type": "boolean"},
                "decimals": {"type": "integer", "minimum": 0, "maximum": 10},
                "suppress_edge": {"type": "boolean"},
                "size": {"type": "number", "minimum": 0.1, "maximum": 1000},
                "color": {"type": "string"},
                "enabled": {"type": "boolean"},
                "avoid_overlaps": {
                    "type": "boolean",
                },
                "buffer_size": {"type": "number", "minimum": 0, "maximum": 1000},
                "buffer_color": {"type": "string"},
                "min_scale": {"type": "number", "minimum": 0},
                "max_scale": {"type": "number", "minimum": 0},
                "segment_lengths": {"type": "boolean"},
                "output_name": {"type": "string"},
                "line_position": {"type": "string", "enum": ["on", "above", "below", "above_below", "on_above_below"]},
                "merge_lines": {"type": "boolean"},
                "distance": {"type": "number", "minimum": 0, "maximum": 1000},
                "offset": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "data_defined": {"type": "object"},
                "font": {"type": "string"},
                "italic": {"type": "boolean"},
                "bold": {"type": "boolean"},
                "unit": {"type": "string", "enum": ["m", "km", "ft"]},
                "ellipsoid": {"type": "string"},
                "priority": {"type": "integer", "minimum": 0, "maximum": 10},
                "z_index": {"type": "number"},
                "obstacle": {"type": "boolean"},
                "repeat_distance": {"type": "number", "minimum": 0, "maximum": 1000},
                "letter_spacing": {"type": "number", "minimum": -10, "maximum": 50},
                "capitalization": {"type": "string", "enum": ["upper", "lower", "title", "small_caps", "none"]},
                "opacity": {"type": "number", "minimum": 0, "maximum": 1},
                "reset": {"type": "boolean"},
                "in_3d": {"type": "boolean"},
            },








            "required": ["layer_name"],
        },
        handler=_set_layer_labels,
        argument_check=_labels_field_refusal,
    ))

    registry.register(Tool(
        name="export_layer",
        layer_use="keep",
        danger="destructive",
        writes_at=("path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Export {layer_name} to {path}"),
        input_schema={
            "type": "object",


            "x-replaces-file-set": True,
            "properties": {
                "layer_name": {"type": "string"},
                "path": {
                    "type": "string",
                },
                "layer_name_in_file": {"type": "string", "minLength": 1},
                "crs": {"type": "string"},
                "selected_only": {"type": "boolean"},
                "geometryless": {
                    "type": "boolean",
                },
                "overwrite": {
                    "type": "boolean",
                },


                "encoding": {"type": "string"},
                "polygons_as_lines": {"type": "boolean"},
                "cad_layer_field": {"type": "string"},
                "extra_layers": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["layer_name", "path"],
        },
        handler=_export_layer,
        replaces_file_at="path",
        gpkg_table=_export_gpkg_table,
        table_at="layer_name_in_file",
    ))

    registry.register(Tool(
        name="export_3d_model",
        layer_use="keep",
        danger="destructive",
        writes_at=("path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Export {layer_name} as a 3D model to {path}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "path": {"type": "string"},



                "format": {"type": "string", "enum": list(MODEL_FORMATS)},
                "extent": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                },
                "z_factor": {"type": "number", "minimum": 1e-9, "maximum": 1e9},
                "base_thickness": {"type": "number", "minimum": 1e-9, "maximum": 1e12},
                "max_cells": {"type": "integer", "minimum": 9, "maximum": MODEL_MAX_CELLS},
                "band": {"type": "integer", "minimum": 1},
                "overwrite": {"type": "boolean"},
            },
            "required": ["layer_name", "path"],
        },


        background=True,
        handler=_export_3d_model,
        replaces_file_at="path",
    ))

    registry.register(Tool(
        name="add_field",
        danger="write",
        mutates_data=True, check_shape="field",
        label=QT_TRANSLATE_NOOP("AIAgent", "Add the field {field_name} to {layer_name}"),
        input_schema={
            "type": "object",
            "x-atomic-field-edit": True,
            "properties": {
                "layer_name": {"type": "string"},
                "field_name": {"type": "string"},
                "field_type": {
                    "type": "string",



                    "enum": ["string", "text", "int", "integer", "long", "double", "float", "real",
                             "bool", "boolean", "date", "datetime"],
                },
                "measurement_mode": {
                    "type": "string",
                    "enum": ["ground", "planar_project"],
                    "default": "ground",
                },
                "expression": {
                    "type": "string",
                },
            },
            "required": ["layer_name", "field_name"],
        },
        handler=_add_field,
        background=_add_field_off_main,
    ))




    registry.register(Tool(
        name="flash_features",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "fids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 1,
                    "maxItems": 200,
                },
                "expression": {"type": "string"},
                "flashes": {"type": "integer", "minimum": 1, "maximum": 10},
                "duration": {"type": "integer", "minimum": 50, "maximum": 5000},
            },
            "required": ["layer_name"],
        },
        handler=_flash_features,
    ))
