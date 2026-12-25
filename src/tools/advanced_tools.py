# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
from __future__ import annotations

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core.tool_registry import Tool, ToolRegistry
from .advanced_debug import (
    _connect_message_log,
    _get_debug_info,
    _get_message_log,
)


def _execute_code(args: dict) -> dict:
    from .advanced_code import _execute_code as run

    return run(args)


def _code_runs_in_task(args: dict) -> bool:
    from . import isolated_code

    return isolated_code.runs_in_task(args)


def _code_only_reads(args: dict) -> bool:



    from ..core import code_effects
    from . import code_analysis

    return code_analysis.analyze(args.get("code")).effects(kept_names=None).cls == code_effects.R


def _render_map(args: dict) -> dict:
    from .advanced_render import _render_map as run

    return run(args)


def _prepare_render(args: dict):
    from . import raster_overviews

    return raster_overviews.prepare_render(args)


def _list_layouts(args: dict) -> dict:
    from .advanced_layouts import _list_layouts as run

    return run(args)


def _export_layout(args: dict) -> dict:
    from .advanced_layouts import _export_layout as run

    return run(args)


def _export_layout_separate(args: dict) -> bool:
    from . import layout_child

    return layout_child.separate(args)


def _prepare_export(args: dict):
    from .advanced_layouts import prepare_export

    return prepare_export(args)


def _export_layout_label(args: dict) -> str:

    if (str(args.get("format") or "").strip().lower() == "qpt"
            or str(args.get("output_path") or "").strip().lower().endswith(".qpt")):
        return QT_TRANSLATE_NOOP("AIAgent", "Save the layout as a template")
    return ""


def _render_label(args: dict) -> str:

    target = str(args.get("target") or "canvas")
    if target == "layout":
        return QT_TRANSLATE_NOOP("AIAgent", "Check the print layout[ {layout_name}][, page {page}]")
    if target == "file":
        return QT_TRANSLATE_NOOP("AIAgent", "Check the file {path}")
    names = args.get("layer_names")
    if isinstance(names, list) and len(names) == 1:
        return QT_TRANSLATE_NOOP("AIAgent", "Look at {layer_names} on the map")
    if isinstance(names, list) and names:
        return QT_TRANSLATE_NOOP("AIAgent", "Look at {layer_names} layers on the map")
    if args.get("extent"):
        return QT_TRANSLATE_NOOP("AIAgent", "Look at part of the map")
    return ""


def register_advanced_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="execute_code",
        long_main=True,
        danger="destructive",
        always_confirm=True,
        visible=7,
        label=QT_TRANSLATE_NOOP("AIAgent", "Run Python code[: {description}]"),
        input_schema={
            "type": "object",


            "x-file-modules": True,


            "x-code-classes": True,


            "x-page-rows": True,


            "x-own-work-card": True,



            "x-own-files": True,



            "x-user-layer-no-card": True,



            "x-workspace": True,



            "x-read-scope": True,


            "x-gdal-compute": True,



            "x-console-names": True,



            "x-export-drawn-apart": True,


            "x-result-images": True,
            "properties": {
                "code": {
                    "type": "string",
                },
            },
            "required": ["code"],
        },
        handler=_execute_code,
        background=_code_runs_in_task,
        reads_when=_code_only_reads,
    ))

    registry.register(Tool(
        name="render_map",
        layer_use="render",
        danger="read",
        render_size="clamped",
        writes_at=("save_path", "output_path"),
        reads_at=("path",),
        visible=8,
        label=QT_TRANSLATE_NOOP("AIAgent", "Look at the map as you see it"),
        label_for=_render_label,
        input_schema={
            "type": "object",



            "x-view-size": True,
            "properties": {



                "target": {
                    "type": "string",
                    "enum": ["canvas", "layout", "file"],
                },
                "layout_name": {"type": "string"},
                "path": {"type": "string"},
                "page": {"type": "integer", "minimum": 1, "maximum": 999},



                "crop": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "number", "minimum": 0, "maximum": 1},
                        "y": {"type": "number", "minimum": 0, "maximum": 1},
                        "width": {"type": "number", "minimum": 0, "maximum": 1},
                        "height": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["x", "y", "width", "height"],
                },
                "width": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3840,
                },
                "height": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 2160,
                },
                "extent": {
                    "type": "object",
                    "properties": {
                        "xmin": {"type": "number"},
                        "ymin": {"type": "number"},
                        "xmax": {"type": "number"},
                        "ymax": {"type": "number"},
                    },



                    "required": ["xmin", "ymin", "xmax", "ymax"],
                },
                "layer_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 200,
                },
                "crs": {"type": "string"},
                "background": {
                    "type": "string",
                },
                "save_path": {
                    "type": "string",
                },
                "overwrite": {"type": "boolean"},
            },
            "required": [],
        },
        handler=_render_map,
        background=True,



        prepare=_prepare_render,
    ))
    registry.register(Tool(
        name="list_layouts",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "List the layouts"),
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_list_layouts,
    ))

    registry.register(Tool(
        name="export_layout",
        long_main=True,
        layer_use="keep",



        danger="write",
        render_size="held",
        writes_at=("output_path",),
        label_for=_export_layout_label,
        builds_layout_at="layout_name",
        label=QT_TRANSLATE_NOOP("AIAgent", "Export the layout"),
        input_schema={
            "type": "object",


            "x-dpi-at-ceiling": True,



            "x-credit-check": True,
            "properties": {
                "layout_name": {"type": "string"},
                "output_path": {"type": "string"},
                "format": {
                    "type": "string",
                    "enum": ["pdf", "png", "jpg", "tif", "svg", "qpt"],
                },
                "dpi": {"type": "integer", "minimum": 10, "maximum": 600},
                "meters_per_pixel": {"type": "number", "exclusiveMinimum": 0},
                "overwrite": {
                    "type": "boolean",
                },
                "georeference": {
                    "type": "boolean",
                },
                "force_vector": {
                    "type": "boolean",
                },
                "create_folder": {"type": "boolean"},
                "scale": {"type": "number", "minimum": 1, "maximum": 1000000000},
            },
            "required": ["layout_name", "output_path"],



            "x-builds-overviews": True,
        },
        handler=_export_layout,


        background=_export_layout_separate,
        replaces_file_at="output_path",
        replaces_on_main=True,


        prepare=_prepare_export,
    ))

    registry.register(Tool(
        name="get_message_log",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000},
                "tag": {
                    "type": "string",
                },
                "level": {
                    "type": "string",
                    "enum": ["info", "warning", "critical"],
                },
                "search": {"type": "string"},
                "max_message_chars": {
                    "type": "integer",
                    "minimum": 40,
                    "maximum": 12000,
                },
            },
            "required": [],
        },
        handler=_get_message_log,
    ))

    registry.register(Tool(
        name="get_debug_info",
        danger="read",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_get_debug_info,
    ))

    _connect_message_log()

