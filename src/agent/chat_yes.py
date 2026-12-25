# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import ast
import os
import re

from ..core import code_effects as ce
from ..core import security
from ..core.context import _made_here
from ..core.plan import org_confirms_every_snippet
from ..core.protocol import Danger
from ..core.qgis_plugins import QGIS_PROVIDERS
from ..core.tool_registry import spec
from ..tools import guards
from ..tools._layers import resolve_layer_note
from ..tools.danger import processing_output_params
from ..tools.layer_files import layers_reading, same_file, saves_the_open_project

CODE_TOOL = "execute_code"

_EXPORTS_AND_SAVES = frozenset({
    "export_3d_model", "export_atlas", "export_document_report", "export_layer", "export_layout",
    "package_project", "save_layer_to_gpkg", "save_project", "save_style_qml", "write_html_report",
})
_STYLES_AND_LABELS = frozenset({
    "apply_style_qml", "configure_pointcloud_style", "set_layer_labels", "set_layer_style",
    "set_layer_symbology", "set_raster_class_style", "set_raster_style",
})
_ADDED_DATA = frozenset({
    "add_arcgis_rest_layer", "add_cog_layer", "add_data", "add_points_from_json", "add_stac_layer",
    "add_vector_from_url", "add_vector_layer", "add_wfs_layer", "add_wms_layer", "add_xyz_layer",
    "create_grid_layer", "create_memory_layer", "fetch_building_footprints", "fetch_osm_data", "fetch_overture",
})
_PROCESSING = frozenset({
    "create_hillshade", "delineate_watershed", "execute_processing_batch", "extract_stream_network",
    "georeference_raster", "raster_calculator", "run_processing", "spatial_join", "spatial_statistics",
    "terrain_visualisation", "zonal_statistics",
})
CHAT_TOOLS = _EXPORTS_AND_SAVES | _STYLES_AND_LABELS | _ADDED_DATA | _PROCESSING


_OWN_QUESTION = ("costly", "server_write", "unvouched", "write_folder", "no_undo_copy", "tripped")




_IMAGES = frozenset({".bmp", ".jpeg", ".jpg", ".png", ".svg", ".tif", ".tiff", ".webp"})
_BESIDE_AN_IMAGE = (".aux.xml", ".ovr", ".msk")


def chat_key(call: dict, danger: str, always: bool, thread_id: str = "") -> str:



    name = str(call.get("name") or "")
    if any(call.get(flag) for flag in _OWN_QUESTION):
        return ""
    if name == CODE_TOOL:
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        return name if _snippet_writes(call.get("code_plan") or {}, str(args.get("code") or "")) else ""
    if always or danger == Danger.READ or name not in CHAT_TOOLS:
        return ""
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    declared = spec(name)
    if declared is not None and declared.processing is not None and not _own_algorithm(
            str(declared.processing(args)[0] or "")):
        return ""

    if any(os.path.isdir(security.expand_path(target)) for target in guards.write_targets(name, args)):
        return ""
    if declared is not None and declared.saves_open_project and args.get("path") and not saves_the_open_project(
            security.expand_path(str(args["path"]))):
        return ""
    if name == "save_layer_to_gpkg" and _edited_by_the_user(args.get("layer")):
        return ""

    if any(not _made_here(layer, thread_id) for path in _named_files(name, args) for layer in layers_reading(path)):
        return ""
    return name


def _snippet_writes(plan: dict, code: str) -> bool:

    left_out = ("unread", "door", "removes", "drops_user", "server", "own_card")
    return (plan.get("cls") in (ce.FP, ce.FW) and not any(plan.get(fact) for fact in left_out)
            and not org_confirms_every_snippet() and not _runs_something_else(code))




_REACHES_FURTHER = frozenset({"plugins", "QDir", "QFile", "setFileName"})
_RUNS = frozenset({"run", "runAndLoadResults"})


def _runs_something_else(code: str) -> bool:


    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError):
        return True
    vouched = {id(node.func) for node in nodes if isinstance(node, ast.Call) and node.args
               and isinstance(node.args[0], ast.Constant) and _own_algorithm(str(node.args[0].value))}
    for node in nodes:
        names = {getattr(node, "attr", None), getattr(node, "id", None)}
        if isinstance(node, ast.alias):
            names = {node.name.rpartition(".")[2]}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = {node.value}
        if names & _REACHES_FURTHER or (names & _RUNS and id(node) not in vouched):
            return True
    return False


def _own_algorithm(algorithm: str) -> bool:


    provider = algorithm.partition(":")[0].lower()
    return provider in QGIS_PROVIDERS and bool(processing_output_params(algorithm))


def _edited_by_the_user(reference) -> bool:

    layer = resolve_layer_note(str(reference or ""))[0]
    return bool(getattr(layer, "isModified", bool)())


def _named_files(name: str, args: dict) -> list:


    targets = guards.write_targets(name, args)
    project = guards.saved_over_open_project(name, args)
    paths = [security.expand_path(target) for target in targets if target]
    return [path for path in paths if os.path.isfile(path) and not (project and same_file(path, project))]


def files_replaced(call: dict) -> list:


    name, args = str(call.get("name") or ""), call.get("args") or {}
    found = _named_files(name, args)
    for target in guards.write_targets(name, args):
        found += _beside_an_image(security.expand_path(target))
    return list(dict.fromkeys(found))


def _beside_an_image(path: str) -> list:
    folder, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    if ext.lower() not in _IMAGES:
        return []
    page = rf"{re.escape(stem)}(_\d+)?"
    world = rf"{re.escape(ext[:2] + ext[-1])}w"
    beside = "|".join(map(re.escape, _BESIDE_AN_IMAGE))
    wanted = re.compile(rf"{page}({world}|{re.escape(ext)}({beside})?)", re.IGNORECASE)
    try:
        names = os.listdir(folder or ".")
    except OSError:
        return []
    return [os.path.join(folder, name) for name in names if wanted.fullmatch(name) and name != base
            and os.path.isfile(os.path.join(folder, name))]
