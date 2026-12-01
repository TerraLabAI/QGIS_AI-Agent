# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later















from __future__ import annotations

import dataclasses
import os
import posixpath
import re
import urllib.parse

from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import accounts, dataset_docs, ground, links, net, siblings
from ..core.background import on_main_thread, run_on_main_thread
from ..core.context_layers import crs_units
from ..core.crs_ref import crs_ref
from ..core.layer_order import feature_count_of, is_remote_vector
from ..core.logger import log_warning
from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from . import aiseg_vectorize, cloud_data, data_basemaps, data_inspect, data_ogc, ogc_inspect
from . import integration_tools as _integration
from . import layer_io_tools as _layer_io
from . import sibling_setup as _setup
from . import stac_tools as _stac
from .adapters.ai_edit_access import ACCESS as _AIEDIT
from .crs_at_load import check_loaded
from .csv_loader import CSV_EXTENSIONS
from .data_basemaps import VECTOR_TILE_EXTENSIONS, _add_oapif_layer, _add_vector_tile_layer, _oapif_collection
from .data_inspect import hosted_department_url
from .data_ogc import _add_wcs_layer, _wfs_typenames, _wms_capabilities
from .harvest_remote import _add_arcgis_rest_layer, _arcgis_parse
from .layer_io_tools import NO_CRS_WARNING, _add_point_cloud_layer, _add_raster_layer, point_cloud_provider



AI_EDIT_ACTIONS = ("status", "generate", "generation_status", "select_version", "vectorize", "cancel", "presets",
                   "setup", "credits", "prepare")
AI_SEGMENT_ACTIONS = (
    "status", "detect_auto", "auto_status", "set_zone", "presets", "cancel", "setup",
    "detect_points", "prepare", "quote", "capabilities",
)



AI_EDIT_ACTION_DANGER = {
    "status": "read",
    "generation_status": "read",
    "presets": "read",
    "select_version": "write",
    "cancel": "write",
    "generate": "destructive",
    "vectorize": "destructive",

    "setup": "write",
    "prepare": "write",
}
AI_SEGMENT_ACTION_DANGER = {
    "status": "read",
    "auto_status": "read",
    "presets": "read",
    "install_status": "read",
    "set_zone": "write",
    "cancel": "write",
    "detect_auto": "destructive",
    "setup": "write",
    "prepare": "write",

    "quote": "read",
    "capabilities": "read",
}

_CRS_CHECKED_KINDS = frozenset({"vector", "raster", "pointcloud", "geojson", "gpkg", "cog"})
ADD_DATA_KINDS = ("auto", "vector", "raster", "wms", "wfs", "xyz", "vectortile", "stac", "cog", "pmtiles",
                  "pointcloud", "csv", "geojson", "gpkg", "wcs")

_VECTOR_EXT = {
    ".shp", ".gpkg", ".geojson", ".json", ".kml", ".kmz", ".gml", ".csv", ".zip", ".fgb", ".sqlite", ".tab",
    ".mif", ".dxf", ".dwg", ".gpx",

    ".gdb",




    ".parquet", ".geoparquet", ".arrow",
}
_RASTER_EXT = {
    ".tif", ".tiff", ".vrt", ".jp2", ".img", ".asc", ".png", ".jpg", ".jpeg", ".nc", ".hdf", ".ecw", ".sid", ".grd",
}

def register_facade_tools(registry: ToolRegistry):

    registry.register(Tool(
        name="add_data",
        danger="write",
        own_area_rule=True, loads_source=True, check_shape="arrives",
        visible=5,
        label=QT_TRANSLATE_NOOP("AIAgent", "Add {name}[ from {source}]"),
        input_schema={
            "type": "object",


            "x-raster-window": True,
            "properties": {
                "source": {
                    "type": "string",
                },
                "kind": {
                    "type": "string",
                    "enum": list(ADD_DATA_KINDS),
                },
                "name": {
                    "type": "string",
                },
                "layer": {
                    "type": "string",
                },
                "crs": {
                    "type": "string",
                },
                "encoding": {"type": "string"},
                "group": {
                    "type": "string",
                },
                "style": {
                    "type": "string",
                },
                "bbox": {
                    "type": "array",
                    "items": {"type": "number"},
                },
                "mode": {
                    "type": "string",
                    "enum": ["extract", "tiles"],
                },
                "zmin": {"type": "integer"},
                "zmax": {"type": "integer"},

                "max_features": {"type": "integer", "minimum": 1},


                "where": {"type": "string"},
                "full_extent": {
                    "type": "object",
                    "properties": {"quote": {"type": "string"}, "place": {"type": "string"}},
                    "required": ["quote", "place"],
                },
            },
            "required": ["source"],


            "x-folder-merge": True,



            "x-zip-listing": True,

            "x-kind-from-header": True,


            "x-own-drives": True,
        },
        handler=_add_data,
        background=_add_data_off_main,
        hands_back=True,
    ))

    registry.register(Tool(
        name="ai_edit",
        long_main=True,
        danger="write",
        visible=11,
        label=QT_TRANSLATE_NOOP("AIAgent", "AI Edit: {action}"),
        label_for=_setup_label("ai_edit"),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(AI_EDIT_ACTIONS)},
                "confirm_area_km2": {
                    "type": "number",
                },
                "prompt": {
                    "type": "string",
                },
                "bbox": {
                    "type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                },

                "crs": {"type": "string"},
                "use_canvas_extent": {
                    "type": "boolean",
                },
                "use_zone": {
                    "type": "boolean",
                },
                "resolution": {
                    "type": "string",
                    "enum": ["1K", "2K", "4K"],
                },
                "reference_layers": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "template_id": {"type": "string"},
                "index": {"type": "integer"},
                "layer_name": {
                    "type": "string",
                },
                "target_rgb": {
                    "type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3,
                },
                "tolerance": {"type": "integer"},
                "simplify_factor": {"type": "number"},
                "class_label": {
                    "type": "string",
                },
                "exit": {"type": "boolean"},
                "interaction": {"type": "string", "enum": ["review", "draw_zone", "markup"]},
                "markup_wkt": {"type": "string"},
            },
            "required": ["action"],
            "x-interactive-prepare": True,
        },
        handler=_ai_edit,
        action_danger=AI_EDIT_ACTION_DANGER,
    ))

    registry.register(Tool(
        name="ai_segment",
        long_main=True,
        danger="write",
        visible=12,
        label=QT_TRANSLATE_NOOP("AIAgent", "AI Segmentation[: detect {object_class}][ ({action})]"),
        label_for=_setup_label("ai_segment"),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(AI_SEGMENT_ACTIONS)},
                "confirm_area_km2": {
                    "type": "number",
                },
                "object_class": {
                    "type": "string",
                },
                "positive_points": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "minItems": 1,
                },
                "negative_points": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                },
                "zone_wkt": {
                    "type": "string",
                },
                "use_zone": {
                    "type": "boolean",
                },
                "bbox": {
                    "type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                },

                "crs": {"type": "string"},
                "use_canvas_extent": {
                    "type": "boolean",
                },
                "layer_name": {
                    "type": "string",
                },
                "detail": {
                    "type": "integer", "minimum": 1, "maximum": 7,
                },
                "exemplars": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                            "label": {"type": "integer", "enum": [0, 1]},
                            "polygon_wkt": {"type": "string"},
                        },
                        "required": ["bbox"],
                    },
                },
                "confidence": {
                    "type": "number", "minimum": 0.05, "maximum": 0.95,
                },
                "accept_weak_class": {
                    "type": "boolean",
                },
                "interaction": {
                    "type": "string", "enum": ["review", "draw_zone", "add_positive", "add_negative"],
                },
                "refine": {
                    "type": "object",
                    "properties": {
                        "simplify_px": {"type": "number"},
                        "expand_px": {"type": "integer"},
                        "fill_holes": {"type": "boolean"},
                        "right_angles": {"type": "boolean"},
                        "min_size_m2": {"type": "number"},
                    },
                },
                "run_id": {"type": "string"},

                "capability": {"type": "string",
                               "enum": list(aiseg_vectorize.vectorize_contract()["capability_kinds"])},
                "output_geometry": {"type": "string",
                                    "enum": list(aiseg_vectorize.vectorize_contract()["output_geometries"])},
            },
            "required": ["action"],
            "x-interactive-prepare": True,
        },
        handler=_ai_segment,
        background=_integration.aiseg_points_off_main,
        action_danger=AI_SEGMENT_ACTION_DANGER,
        argument_check=_integration.aiseg_argument_refusal,
    ))

    registry.register(Tool(
        name="ask_user",
        danger="read",
        visible=13,
        waits_on_user=True,
        input_schema={
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "recommended": {
                    "type": ["integer", "string"],
                },
                "why": {
                    "type": "string",
                },
                "multiple": {
                    "type": "boolean",
                },
                "details": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": ["question"],
        },
        handler=_ask_user_direct,
    ))


def _ask_user_direct(args: dict) -> dict:

    return tool_error("ask_user needs the chat panel to show the question.", hint="ask_user_direct")


def _is_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://", "ftp://", "/vsicurl/"))


def _extension(source: str) -> str:
    if _is_url(source):
        path = urllib.parse.urlparse(source.replace("/vsicurl/", "", 1)).path
        return posixpath.splitext(path)[1].lower()
    return os.path.splitext(source)[1].lower()


def _raster_tiles_only(path: str, ext: str) -> bool:



    import pathlib
    import sqlite3

    if path.startswith(("\\\\", "//")):
        return False
    query = ("SELECT group_concat(DISTINCT data_type) FROM gpkg_contents" if ext == ".gpkg"
             else "SELECT value FROM metadata WHERE name = 'format'")
    try:
        connection = sqlite3.connect(pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            found = (connection.execute(query).fetchone() or [""])[0] or ""
        finally:
            connection.close()
    except (OSError, ValueError, sqlite3.Error):
        return False
    kinds = {kind.strip().lower() for kind in found.split(",") if kind.strip()}
    if ext == ".gpkg":
        return bool(kinds) and kinds <= {"tiles", "2d-gridded-coverage"}

    return not kinds & {"pbf", "mvt"}


def deduce_kind(source: str, kind: str | None = None, open_file: bool = True) -> str:




    kind = (kind or "auto").strip().lower()
    if kind in ("csv", "geojson", "gpkg"):
        return "vector"
    path = source.strip()
    local = not _is_url(path)




    ext = _extension(path)
    guessed = local and (kind in ("wms", "wfs", "wcs")
                         or (kind == "pmtiles" and ext != ".pmtiles")
                         or (kind == "vectortile" and ext not in (".mbtiles", ".pmtiles", *VECTOR_TILE_EXTENSIONS)
                             and "{z}" not in source.lower()))
    if kind != "auto" and not guessed:
        return kind
    text = source.strip()
    lower = text.lower()
    ext = _extension(text)
    if "{z}" in lower and "{x}" in lower and "{y}" in lower:



        return "vectortile" if ext in VECTOR_TILE_EXTENSIONS else "xyz"
    if _is_url(text):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(text).query.lower())
        service = (query.get("service") or [""])[0]

        if (service == "wcs" or "/wcs" in lower) and (query.get("request") or [""])[0] != "getcoverage":
            return "wcs"
        if service == "wms" or "/wms" in lower or "wmts" in lower:
            return "wms"
        if service == "wfs" or "/wfs" in lower:
            return "wfs"
        if ".pmtiles" in text.lower():
            return "pmtiles"




        if point_cloud_provider(text):
            return "pointcloud"
        if ext in (".tif", ".tiff"):
            return "cog"




        if "/collections/" in lower and _oapif_collection(text) is None and "/items/" in lower:
            return "stac"
        if ext == ".json" and "stac" in lower:
            return "stac"
        if ext in _VECTOR_EXT or ext == "":
            return "vector"
        if ext in _RASTER_EXT:
            return "cog"
        return "vector"


    path = text.split("|", 1)[0]
    ext = _extension(path)
    if ext == ".pmtiles":
        return "pmtiles"
    if point_cloud_provider(path):
        return "pointcloud"
    if ext in _RASTER_EXT:
        return "raster"
    if open_file and ext in (".gpkg", ".mbtiles") and path == text and _raster_tiles_only(path, ext):
        return "raster"
    if ext in _VECTOR_EXT:
        return "vector"

    if ext in CSV_EXTENSIONS:
        return "vector"
    if os.path.exists(path):


        if not open_file:
            return "vector"
        from .data_inspect import _gdal_reads_raster, _gdal_reads_vector
        return "raster" if not _gdal_reads_vector(path) and _gdal_reads_raster(path) else "vector"

    return "xyz"








def _service_layer(kind: str, source: str) -> str | dict:

    request = ogc_inspect.ogc_request(source)
    if request and request["service"].lower() == kind and len(request["layers"]) == 1:
        return request["layers"][0]
    base = ogc_inspect.service_base(links.clean(source))
    if kind == "wfs":
        names = _wfs_typenames(base)
        titled: list[tuple[str, str]] = []
    elif kind == "wms":
        titled = ogc_inspect.wms_named_layers(_wms_capabilities(base)[0])
        names = [name for name, _title in titled]
    else:
        return ""
    if len(names) == 1:
        return names[0]
    if not names:
        return ""
    shown = names[:_SERVICE_NAMES_SHOWN]
    if kind == "wfs":
        listed, label = {"type_names": shown, "type_name_count": len(names)}, "type names"
    else:
        listed = {"layers": [{"name": n, **({"title": t} if t else {})} for n, t in titled[:_SERVICE_NAMES_SHOWN]],
                  "layer_count": len(names)}
        label = "layer names"
    service = kind.upper()
    return {"loaded": False, "service": service, **listed,
            "note": (f"This {service} publishes {len(names)} {label} and the call named none. "
                     "layer=<one of them> on add_data loads one"
                     + (", or inspect_data_source lists them all." if len(names) > len(shown) else "."))}


_SERVICE_NAMES_SHOWN = 40


def _drawn_service(kind: str, source: str) -> str:

    if kind == "wms":
        return "a WMS service"
    if not _is_url(source) or kind == "xyz":
        return ""
    query = {key.lower(): value.lower() for key, value in urllib.parse.parse_qsl(urllib.parse.urlsplit(source).query)}
    if query.get("request") == "getmap" or query.get("service") == "wms":
        return "a WMS service"
    parsed = _arcgis_parse(source)


    if parsed is not None and (kind == "raster" or parsed[1] == "imageserver"
                               or (parsed[1] == "mapserver" and parsed[2] is None)):
        return "an ArcGIS map or image service"
    return ""


def _add_local_copy(path: str, args: dict) -> tuple[str, dict]:

    kind = deduce_kind(path, args.get("kind"))
    return kind, _dispatch_add(kind, dict(args, source=path))


def _dispatch_add(kind: str, args: dict) -> dict:
    source = args["source"]
    name = args.get("name")
    layer = args.get("layer")
    crs = args.get("crs")



    raw_bbox = args.get("bbox")
    bbox = _stac._parse_bbox(raw_bbox) if raw_bbox else None
    if raw_bbox and bbox is None:
        return tool_error(
            "That bbox is not a usable box.",
            "INVALID_ARGS",
            hint="bbox_not_usable",
        )
    drawn = bbox and _drawn_service(kind, source)
    if drawn:



        result = _dispatch_add(kind, {key: value for key, value in args.items() if key != "bbox"})
        if isinstance(result, dict) and result.get("_error") is None:
            note = (f"bbox was not applied: {drawn} is drawn whole for the view, so the whole service "
                    "was added. set_canvas_extent shows that area.")
            result["_note"] = f"{result['_note']} {note}" if result.get("_note") else note
        return result
    where = str(args.get("where") or "").strip()
    if where and not (kind == "wfs" or (kind in ("vector", "raster") and _is_url(source)
                                        and _arcgis_parse(source) is not None)):

        return tool_error("where is read for a WFS type or an ArcGIS feature layer, and this source is "
                          "neither; nothing was loaded.", "INVALID_ARGS", hint="add_data_where_unused")
    if kind == "vector":
        if _is_url(source):









            if _arcgis_parse(source) is not None:



                return _add_arcgis_rest_layer({"url": source, "name": name, "crs": crs, "bbox": bbox,
                                               "where": where, "full_extent": args.get("full_extent")})



            if _oapif_collection(source) is not None:
                return _add_oapif_layer({"url": source, "name": name, "bbox": bbox})
            return data_inspect._add_vector_from_url({"url": source.replace("/vsicurl/", "", 1),
                                                      "layer_name": name, "layer": layer, "bbox": bbox, "crs": crs,
                                                      "full_extent": args.get("full_extent")})
        return _layer_io._add_vector_layer({"path": source, "name": name, "crs": crs, "layer": layer,
                                            "encoding": args.get("encoding")})
    if kind == "raster":
        if _is_url(source):
            if _arcgis_parse(source) is not None:
                return _add_arcgis_rest_layer({"url": source, "name": name, "crs": crs, "kind": "map",
                                               "where": where, "full_extent": args.get("full_extent")})
            address = source.replace("/vsicurl/", "", 1)
            if urllib.parse.urlsplit(address).path.lower().endswith(".zip"):


                return data_inspect._add_vector_from_url({"url": address, "layer_name": name, "layer": layer,
                                                          "crs": crs})
            streamed = _stac._add_cog_layer({"url": address, "name": name, "bbox": bbox})








            tried = str(streamed.get("hint") or "").startswith(("download_", "stac_download", "raster_variable"))
            if streamed.get("_error") and not tried and (
                    streamed.get("code") or streamed.get("_code")) != "PERMISSION_DENIED" and (
                    not bbox or str(streamed["_error"]).startswith("Could not open the raster")):



                downloaded = _stac.add_raster_downloaded(address, name, layer=layer)
                if bbox and not downloaded.get("_error"):
                    downloaded["warning"] = ("The bbox was not applied: this file cannot be streamed, so it "
                                             "was downloaded and added whole.")
                return downloaded
            return streamed
        return _add_raster_layer({"path": source, "name": name, "layer": layer})
    if kind == "cog":
        return _stac._add_cog_layer({"url": source.replace("/vsicurl/", "", 1), "name": name, "bbox": bbox})
    if kind == "stac":
        return _stac._add_stac_layer({"item_url": source, "name": name, "asset": layer, "bbox": bbox})
    if kind == "pmtiles":


        return _stac._add_pmtiles_layer({"url": source, "name": name, "layer": layer,
                                         "bbox": bbox or args.get("bbox"), "mode": args.get("mode"),
                                         "full_extent": args.get("full_extent")})
    if kind == "pointcloud":
        return _add_point_cloud_layer({"path": source, "name": name})
    if kind == "xyz":

        return data_basemaps._add_xyz_layer({"source": source, "name": name, "bbox": bbox or args.get("bbox"),
                                             "zmin": args.get("zmin"), "zmax": args.get("zmax")})
    if kind == "vectortile":
        return _add_vector_tile_layer({
            "url": source, "name": name, "style": args.get("style"),
            "zmin": args.get("zmin"), "zmax": args.get("zmax"),
        })
    if kind in ("wms", "wfs") and not layer:
        found = _service_layer(kind, source)
        if isinstance(found, dict):
            return found
        layer = found
    if kind == "wms":
        if not layer:
            return tool_error(
                "A WMS source needs the layer name to show.",
                "INVALID_ARGS",
                hint="add_data_service_layer_missing", what="WMS layer name",
            )
        wms_args = {"url": source, "layers": layer, "name": name}
        if crs:
            wms_args["crs"] = crs
        return data_ogc._add_wms_layer(wms_args)
    if kind == "wfs":
        if not layer:
            return tool_error(
                "A WFS source needs the type name to load.",
                "INVALID_ARGS",
                hint="add_data_service_layer_missing", what="WFS typename",
            )


        wfs_args = {"url": source, "typename": layer, "name": name, "bbox": bbox, "where": where,
                    "max_features": args.get("max_features"), "full_extent": args.get("full_extent")}
        if crs:
            wfs_args["crs"] = crs
        return data_ogc._add_wfs_layer(wfs_args)
    if kind == "wcs":
        if not layer:
            return tool_error(
                "A WCS source needs the coverage to load.",
                "INVALID_ARGS",
                hint="add_data_service_layer_missing", what="coverage id",
            )
        return _add_wcs_layer({"url": source, "coverage": layer, "name": name, "crs": crs, "bbox": bbox})
    return tool_error(f"Unknown kind: {kind}", "INVALID_ARGS", f"kind must be one of {list(ADD_DATA_KINDS)}.")


def _describe_layer(layer, kind: str, known_count=None) -> dict:
    extent = layer.extent()
    out = {
        "layer_id": layer.id(),
        "name": layer.name(),

        "kind": "raster" if kind == "vector" and isinstance(layer, QgsRasterLayer) else kind,
        "crs": crs_ref(layer.crs()),
        "extent": {
            "xmin": extent.xMinimum(),
            "ymin": extent.yMinimum(),
            "xmax": extent.xMaximum(),
            "ymax": extent.yMaximum(),
        },
        "units": crs_units(layer.crs()),
    }
    if not out["crs"]:


        out["crs_name"] = layer.crs().description() if layer.crs().isValid() else "none declared"
    if isinstance(layer, QgsVectorLayer):





        out["feature_count"] = known_count if known_count is not None else feature_count_of(layer)
        out["count_units"] = "features"
        try:
            from qgis.core import QgsWkbTypes

            out["geometry_type"] = QgsWkbTypes.geometryDisplayString(layer.geometryType())
        except Exception:
            out["geometry_type"] = str(layer.geometryType())
    elif isinstance(layer, QgsRasterLayer):
        out["band_count"] = layer.bandCount()
        out["width"] = layer.width()
        out["height"] = layer.height()
        out["size_units"] = "pixels"
        out.update(ground.pixel_facts(layer))
    else:
        out["layer_type"] = type(layer).__name__
    return out


def _move_to_group(layer, group_name: str):
    root = QgsProject.instance().layerTreeRoot()
    group = root.findGroup(group_name)
    if group is None:
        group = root.addGroup(group_name)
    node = root.findLayer(layer.id())
    if node is None:
        return
    clone = node.clone()
    group.addChildNode(clone)
    parent = node.parent()
    if parent is not None:
        parent.removeChildNode(node)





_REMOTE_KINDS = frozenset({"cog", "stac", "pmtiles", "wms", "wfs", "vectortile", "wcs"})


_LOCAL_FILE_KINDS = frozenset({"vector", "raster"})


def _add_data_off_main(args: dict) -> bool:

    if _add_data_is_remote(args):
        return True
    source = str(args.get("source") or "").strip()
    if not source:
        return False
    kind = deduce_kind(source, args.get("kind"), open_file=False)

    return kind in _LOCAL_FILE_KINDS or (kind == "xyz" and data_basemaps.add_xyz_runs_in_background(args))





_REMOTE_ZIP_MEMBER = re.compile(r"(?i)^/vsizip/\{?/vsicurl(?:_streaming)?/(https?://[^{}]+?\.zip)\}?(?:/(.*))?$")


def _remote_zip_member(source: str) -> tuple[str, str] | None:

    found = _REMOTE_ZIP_MEMBER.match(source.strip())
    return (found.group(1), (found.group(2) or "").strip("/")) if found else None


def _add_data_is_remote(args: dict) -> bool:

    source = str(args.get("source") or "").strip()
    if not source:
        return False
    if _remote_zip_member(source) or cloud_data.ref_of(source):
        return True
    kind = deduce_kind(source, args.get("kind"), open_file=False)
    if kind in _REMOTE_KINDS:
        return True

    return kind in ("vector", "raster", "xyz") and _is_url(source)


_TEMPLATE_FIELD = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")


def _merge_crs_check(described: dict, found: dict) -> None:








    described["crs_check"] = found["crs_check"]
    if described.get("warning") == NO_CRS_WARNING:
        del described["warning"]


def _add_data(args: dict) -> dict:
    source = links.query_separators(hosted_department_url(str(args.get("source") or "").strip()))
    if not source:
        return tool_error("source is empty.", "INVALID_ARGS", hint="add_data_source_empty")
    args = dict(args, source=source)
    archive = _remote_zip_member(source)
    if archive:
        source = archive[0]
        args = dict(args, source=source, layer=args.get("layer") or archive[1] or None)





    unfilled = _TEMPLATE_FIELD.findall(urllib.parse.unquote(source))
    if unfilled:
        names = ", ".join(sorted(set(unfilled)))
        return tool_error(
            f"The URL still carries the template field {{{names}}}: it stands for several files.",
            "INVALID_ARGS", hint="add_data_template_field", fields=names)



    refusal = net.withdrawn_reason(urllib.parse.urlsplit(source).hostname or "")
    if refusal:
        return tool_error(refusal, "INVALID_ARGS", hint="add_data_withdrawn_source")

    cloud = cloud_data.ref_of(source)
    if cloud is not None:
        handled = cloud_data.add(cloud, args, lambda local: _add_local_copy(local, args))
        if handled is not None:
            kind, result = handled
            if not isinstance(result, dict) or result.get("_error") is not None or accounts.MARK in result:
                return result
            return _finished_add(result, kind, args, source)
        public = cloud_data.public_address(cloud)
        if public:
            source = public
            args = dict(args, source=source)




    resolved_from = ""
    if _is_url(source) and not source.startswith("/vsicurl/"):
        link = links.resolve(source)
        if link.kind in ("listing", "inline", "unreachable"):
            args = dict(args, kind="vector")
        elif link.kind != "unchanged":
            resolved_from, source = source, link.url
            args = dict(args, source=source)
    kind = deduce_kind(source, args.get("kind"))
    result = _dispatch_add(kind, args)
    if cloud is not None and isinstance(result, dict) and (result.get("_error") is not None or accounts.MARK in result):
        return cloud_data.after_failure(cloud, result)
    if not isinstance(result, dict) or result.get("_error") is not None:
        return result
    if resolved_from:
        result["resolved_from"] = resolved_from


    if _add_data_is_remote(args):
        dataset_docs.attach(result, source)
    return _finished_add(result, kind, args, source)


def _finished_add(result: dict, kind: str, args: dict, source: str) -> dict:


    def _finish():
        layer_id = result.get("layer_id")
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        if layer is None:
            result.setdefault("kind", kind)
            return result
        group = args.get("group")
        if group:
            try:
                _move_to_group(layer, group)
                result["group"] = group
            except Exception as e:
                result["group_error"] = str(e)
        described = _describe_layer(layer, kind, known_count=result.get("feature_count"))
        for key in (
            "url", "source", "provider", "item_id", "collection", "asset_key", "_note",
            "wms_layers", "typename", "group", "group_error",


            "warning", "suggestion", "size", "size_bytes", "layers_available", "styled", "zmin", "zmax",


            "bbox", "box_km2", "path", "gpkg_path", "source_format", "layer", "seconds",

            "window",

            "where",


            "truncated", "features_available", "feature_ceiling", "restricted_to_view", "coverage",
            "suggestion_hint",


            "dataset_notes",

            "resolved_from",


            "licence", "attribution",

            "data_date",

            "crs_assigned",

            "layers",

            "not_loaded",

            "description_fields",

            "scale_range",

            "encoding",

            "line_endings",
        ):
            if key in result:
                described[key] = result[key]



        if kind in _CRS_CHECKED_KINDS and not source.lower().split("?", 1)[0].endswith(CSV_EXTENSIONS):
            found = check_loaded(layer, crs_assigned=bool(result.get("crs_assigned")))
            if found:
                _merge_crs_check(described, found)
        return described



    return run_on_main_thread(_finish, timeout=120)


def _plugin_missing(label: str, tool: str) -> dict:
    return tool_error(
        f"{label} is not installed in this QGIS.",
        "PERMISSION_DENIED",
        hint="sibling_not_installed", tool=tool, label=label,
    )


def _signed_out(tool: str, label: str) -> dict:

    return tool_error(
        f"{label} is not connected to a TerraLab account.",
        "PERMISSION_DENIED",
        hint="sibling_signed_out", tool=tool,
    )


def _aiseg_not_running(presence: dict) -> dict:





    if presence.get("state") == "absent":
        return _plugin_missing("AI Segmentation by TerraLab", "ai_segment")
    status = _integration.aiseg_not_running_status(presence)
    return tool_error(
        f"AI Segmentation by TerraLab is installed but not running ({status['state']}).",
        "PERMISSION_DENIED",
        hint="sibling_disabled" if status["state"] == "PLUGIN_DISABLED" else "sibling_not_started",
        tool="ai_segment",
    )


def _ai_edit(args: dict) -> dict:
    action = args.get("action")
    if action == "status":
        return _integration._aiedit_status(args)
    if action == "setup":
        return _setup.setup("ai_edit")
    if action == "prepare":
        from .integration_handoff import prepare
        return prepare("ai_edit", args)
    if siblings.find(siblings.AI_EDIT)[1] is None:
        found = _setup.presence(siblings.AI_EDIT)
        if found["state"] == "absent":
            return _plugin_missing("AI Edit by TerraLab", "ai_edit")
        return tool_error(
            "AI Edit by TerraLab is installed but not running.", "PERMISSION_DENIED",
            hint="sibling_disabled" if found["state"] == "disabled" else "sibling_not_started",
            tool="ai_edit",
        )
    if _setup.outdated("ai_edit", _setup.presence(siblings.AI_EDIT)["plugin"]):
        return tool_error(
            "AI Edit by TerraLab is older than this agent supports.", "PLUGIN_OUTDATED",
            hint="ai_edit_outdated",
        )
    if action == "generate":
        if "prompt" in args and not str(args.get("prompt") or "").strip():
            return tool_error(
                "The supplied prompt is empty.", "INVALID_ARGS", hint="ai_edit_prompt_missing",
            )
        if _setup.signed_in("ai_edit", _setup.presence(siblings.AI_EDIT)["plugin"]) is False:
            return _signed_out("ai_edit", siblings.AI_EDIT.label)
        return _integration._aiedit_generate(args)
    if action == "generation_status":
        return _AIEDIT.generation_status()
    if action == "select_version":
        if args.get("index") is None:
            return tool_error(
                "select_version needs index.", "INVALID_ARGS", hint="ai_edit_select_version_index",
            )
        return _integration._aiedit_select_version(args)
    if action == "vectorize":
        if not args.get("target_rgb"):
            return tool_error(
                "vectorize needs target_rgb.", "INVALID_ARGS", hint="ai_edit_vectorize_target_rgb",
            )
        return _integration._aiedit_vectorize(args)
    if action == "cancel":
        return _integration._aiedit_cancel(args)
    if action == "presets":
        return _integration._aiedit_get_presets(args)
    if action == "credits":
        return _integration._aiedit_get_credits(args)
    return tool_error(f"Unknown action: {action}", "INVALID_ARGS", hint="facade_action_unknown",
                      actions=list(AI_EDIT_ACTIONS))


def _setup_label(tool: str):

    words = {"ai_edit": QT_TRANSLATE_NOOP("AIAgent", "Set up AI Edit"),
             "ai_segment": QT_TRANSLATE_NOOP("AIAgent", "Set up AI Segmentation")}[tool]

    def label(args: dict) -> str:
        return words if args.get("action") == "setup" else ""

    return label


def _ai_segment(args: dict) -> dict:
    action = args.get("action")
    if action == "status":
        return _integration._aiseg_status(args)
    if action == "install_status":


        return _integration._aiseg_status(args)
    if action == "setup":
        return _setup.setup("ai_segment")
    if action == "prepare":
        from .integration_handoff import prepare
        return prepare("ai_segment", args)
    if action == "detect_points" and not on_main_thread():
        return _integration.aiseg_detect_points_waiting(args)
    presence = _integration.aiseg_presence()
    if presence["plugin"] is None:
        return _aiseg_not_running(presence)
    if action == "detect_auto":
        if _setup.signed_in("ai_segment", presence["plugin"]) is False:
            return _signed_out("ai_segment", siblings.AI_SEGMENTATION.label)
        return _integration._aiseg_detect_auto(args)
    if action == "detect_points":
        return _integration._aiseg_detect_points(args)
    if action == "auto_status":
        return _integration._aiseg_auto_status(args)
    if action == "set_zone":
        return _integration._aiseg_set_zone(args)
    if action == "presets":
        return _integration._aiseg_get_presets(args)
    if action == "cancel":
        return _integration._aiseg_auto_cancel(args)
    if action == "quote":
        return _integration._aiseg_quote(args)
    if action == "capabilities":
        return _integration._aiseg_capabilities(args)
    return tool_error(f"Unknown action: {action}", "INVALID_ARGS", hint="facade_action_unknown",
                      actions=list(AI_SEGMENT_ACTIONS))


_LAYER_EXT = _VECTOR_EXT | _RASTER_EXT


def complete_facade_tools(registry: ToolRegistry):






    tool = registry.get_tool("run_processing")
    if tool is not None and not getattr(tool.handler, "_facade_wrapped", False):
        inner = tool.handler

        def run_processing(args: dict) -> dict:
            return _run_processing_guarded(args, inner)

        run_processing._facade_wrapped = True
        registry.register(dataclasses.replace(tool, handler=run_processing), replace=True)

    status_tool = registry.get_tool("get_task_status")
    if status_tool is not None and not getattr(status_tool.handler, "_facade_wrapped", False):
        inner_status = status_tool.handler

        def get_task_status(args: dict) -> dict:
            result = inner_status(args)
            if (
                isinstance(result, dict)
                and result.get("status") == "complete"
                and isinstance(result.get("outputs"), dict)
            ):
                status, message = annotate_outputs(result["outputs"])
                result["output_status"] = status
                if message:
                    result["message"] = message
            return result

        get_task_status._facade_wrapped = True
        registry.register(dataclasses.replace(status_tool, handler=get_task_status), replace=True)


def _processing_config():
    try:
        from processing.core.ProcessingConfig import ProcessingConfig
    except Exception:
        return None
    return ProcessingConfig


def _invalid_geometry_indexes(config) -> tuple:

    setting = config.settings.get(config.FILTER_INVALID_GEOMETRIES)
    options = list(getattr(setting, "options", None) or [])
    if not options:
        return None, None
    skip = next((i for i, label in enumerate(options) if "skip" in str(label).lower()), None)
    if skip is None and len(options) > 1:
        skip = 1
    default = getattr(setting, "default", None)
    default_index = options.index(default) if default in options else None
    return skip, default_index


def _run_processing_guarded(args: dict, inner) -> dict:








    config = _processing_config()
    restore = None
    if config is not None:
        try:
            skip, default_index = _invalid_geometry_indexes(config)
            previous = config.getSetting(config.FILTER_INVALID_GEOMETRIES)
            if skip is not None and previous != skip:
                config.setSettingValue(config.FILTER_INVALID_GEOMETRIES, skip)
                restore = previous if isinstance(previous, int) else default_index
        except Exception as e:
            log_warning(f"Could not set FILTER_INVALID_GEOMETRIES to skip: {e}")
            restore = None
    try:
        result = inner(args)
    finally:
        if restore is not None:
            try:
                config.setSettingValue(config.FILTER_INVALID_GEOMETRIES, restore)
            except Exception as e:
                log_warning(f"Could not restore FILTER_INVALID_GEOMETRIES: {e}")
    return check_processing_result(result)


def check_processing_result(result):

    if not isinstance(result, dict) or result.get("_error") is not None:
        return result
    if result.get("task_id") and result.get("status") == "running":
        return result
    outputs = result.get("outputs")
    if not isinstance(outputs, dict):
        return result
    status, message = annotate_outputs(outputs)
    result["status"] = status
    if message:
        result["message"] = message
    return result


def _output_layer(value: dict):

    project = QgsProject.instance()
    layer_id = value.get("layer_id")
    if layer_id:
        layer = project.mapLayer(str(layer_id))
        if layer is not None:
            return layer
    name = value.get("layer_name")
    if not name:
        return None
    candidates = project.mapLayersByName(str(name))
    path = value.get("path")
    if path and len(candidates) > 1:

        from ._layers import _source_key

        wanted = _source_key(str(path).split("|")[0])
        candidates = [c for c in candidates if _source_key(str(c.source() or "").split("|")[0]) == wanted]
    if len(candidates) != 1:
        return None
    return candidates[0]


_VECTOR_COUNT_CAP = 10_000


def _vector_count(layer) -> tuple:

    from qgis.core import QgsFeatureRequest

    if is_remote_vector(layer):



        return -1, False
    count = layer.featureCount()
    if count is not None and count >= 0:
        return int(count), False
    request = QgsFeatureRequest()
    request.setNoAttributes()
    request.setLimit(_VECTOR_COUNT_CAP + 1)
    try:
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    except Exception:  # nosec B110
        pass
    scanned = sum(1 for _ in layer.getFeatures(request))
    if scanned > _VECTOR_COUNT_CAP:
        return _VECTOR_COUNT_CAP, True
    return scanned, False


def annotate_outputs(outputs: dict) -> tuple:

    problems = []
    for key, value in outputs.items():
        if not isinstance(value, dict):
            continue
        if value.get("added_to_project") is False:



            continue
        layer = _output_layer(value)
        if layer is None:
            path = value.get("path")
            if path and not value.get("layer_name") and os.path.splitext(str(path))[1].lower() in _LAYER_EXT:
                problems.append(f"{key} ({os.path.basename(str(path))}) could not be opened as a layer")
            continue
        value.setdefault("layer_id", layer.id())
        if not layer.isValid():
            value["valid"] = False
            problems.append(f"{key} ({layer.name()}) is not a valid layer")
            continue
        if isinstance(layer, QgsVectorLayer):
            count, approximate = _vector_count(layer)
            value["feature_count"] = count
            if approximate:
                value["feature_count_approximate"] = True
            if count == 0:
                problems.append(f"{key} ({layer.name()}) has no features")
    if problems:
        return "ambiguous", (
            "The algorithm finished but " + "; ".join(problems) + ". The inputs (CRS, extent, "
            "filters, selection) may explain this output."
        )
    return "ok", ""
