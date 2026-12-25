# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import math
import os
import re
import shutil
import unicodedata
from functools import lru_cache

from qgis.core import (
    QgsApplication,
    QgsMapLayer,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProject,
    QgsRasterLayer,
    QgsRasterRange,
    QgsReferencedRectangle,
    QgsVectorLayer,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import output_paths
from ..core.context_layers import crs_units
from ..core.host_platform import remove_quietly
from ..core.numbers import as_int
from ..core.output_paths import file_stem
from ..core.postcondition import _band_range
from ..core.qgis_plugins import algorithm_refusal
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from . import zonal_exact
from ._compat import is_raster
from ._layers import error_summary, take_layer_name
from .data_common import worker_options
from .harvest_analysis import _expand
from .layer_lookup import _field_not_found_error, require_raster, require_vector
from .postconditions import compute_checks
from .processing_decisions import calculator_inputs_on_grid, nodata_sentinel
from .processing_guards import _gone_input_check, fitting_pixel_size
from .processing_help import call_parameters
from .processing_run import _ASYNC_PIXELS, _heavy_inputs, _start_async_processing, raster_file_problem
from .project_tools import is_remote_raster

ZONAL_STATS = {
    0: "count", 1: "sum", 2: "mean", 3: "median", 4: "stdev", 5: "min",
    6: "max", 7: "range", 8: "minority", 9: "majority", 10: "variety", 11: "variance",
}
JOIN_PREDICATES = {0: "intersects", 1: "contains", 2: "equals", 3: "touches", 4: "overlaps", 5: "within", 6: "crosses"}
JOIN_METHODS = {0: "one-to-many", 1: "first match", 2: "largest overlap"}


_RASTER_CALC_ERRORS = {
    1: "could not create the output file",
    2: "an input layer is invalid",
    3: "cancelled",
    4: "the expression does not parse",
    5: "out of memory",
    6: "a band number is out of range",
    7: "the calculation failed",
}


def register_harvest_processing_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="zonal_statistics",
        danger="write",
        writes_at=("output_path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Zonal statistics of {raster_layer} in {polygon_layer}"),
        input_schema={
            "type": "object",
            "properties": {
                "polygon_layer": {"type": "string"},
                "raster_layer": {"type": "string"},
                "band": {"type": "integer", "minimum": 1},
                "nodata": {
                    "type": "number",
                },
                "prefix": {"type": "string"},
                "stats": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "maxItems": 20,
                },
                "output_path": {
                    "type": "string",
                },
                "name": {"type": "string"},
                "overwrite": {"type": "boolean"},
            },
            "required": ["polygon_layer", "raster_layer"],
        },
        handler=_zonal_statistics,
    ))

    registry.register(Tool(
        name="spatial_join",
        danger="write",
        writes_at=("output_path",),
        label=QT_TRANSLATE_NOOP("AIAgent", "Join {join_layer} onto {target_layer}"),
        input_schema={
            "type": "object",
            "properties": {
                "target_layer": {"type": "string"},
                "join_layer": {"type": "string"},
                "predicates": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "maxItems": 20,
                },
                "join_fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 1000,
                },
                "method": {
                    "oneOf": [
                        {"type": "integer"},
                        {"type": "string", "enum": ["one_to_many", "first_match", "largest_overlap"]},
                    ],
                },
                "prefix": {"type": "string"},
                "output_path": {"type": "string"},
                "name": {"type": "string"},
                "overwrite": {"type": "boolean"},
            },
            "required": ["target_layer", "join_layer"],
        },
        handler=_spatial_join,
    ))

    registry.register(Tool(
        name="raster_calculator",
        derives_layers=True,
        danger="write",
        takes_temporary_output=True, own_area_rule=True,
        writes_at=("output_path", "output"),
        label=QT_TRANSLATE_NOOP("AIAgent", "Raster calculation[ as {name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "description": {"type": "string", "maxLength": 80},
                "expression": {
                    "type": "string",
                },
                "output_path": {"type": "string"},
                "reference_layer": {
                    "type": "string",
                },
                "bbox": {
                    "type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                },
                "name": {"type": "string"},
                "overwrite": {"type": "boolean"},
            },
            "required": ["expression", "output_path"],
        },
        handler=_raster_calculator,
    ))

    registry.register(Tool(
        name="find_processing_algorithm",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Search the processing tools[ for {query}]"),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "provider": {
                    "type": "string",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 5000},



                "refresh": {"type": "boolean"},
            },
            "required": ["query"],



            "x-server-vocabulary": True,
        },
        handler=_find_processing_algorithm,
    ))


def dialog_call(name: str, args) -> tuple[str, dict]:




    args = args if isinstance(args, dict) else {}
    if name == "zonal_statistics":
        return "native:zonalstatisticsfb", {
            "INPUT": args.get("polygon_layer"), "INPUT_RASTER": args.get("raster_layer"),
            "RASTER_BAND": args.get("band") or 1, "COLUMN_PREFIX": args.get("prefix") or "_",
            "STATISTICS": args.get("stats") or [0, 1, 2]}
    if name == "spatial_join":
        method = {"one_to_many": 0, "first_match": 1, "largest_overlap": 2}.get(
            args.get("method", 1), args.get("method", 1))
        return "native:joinattributesbylocation", {
            "INPUT": args.get("target_layer"), "JOIN": args.get("join_layer"),
            "PREDICATE": args.get("predicates") or [0], "JOIN_FIELDS": args.get("join_fields") or [],
            "METHOD": method, "PREFIX": args.get("prefix", "")}
    return "", {}


def _run_alg(alg_id: str, params: dict):
    import processing

    if QgsApplication.processingRegistry().algorithmById(alg_id) is None:
        return None, tool_error(f"Algorithm not found: {alg_id}", "INVALID_ARGS", hint="processing_algorithm_find")
    feedback = QgsProcessingFeedback()
    try:
        result = processing.run(alg_id, params, feedback=feedback)
    except Exception as e:
        return None, tool_error(f"{alg_id} failed: {e}", "PROCESSING_FAILED", hint="processing_alg_failed")
    return result, None


def _run_or_defer(alg_id: str, params: dict, output_name: str):













    gone = _gone_input_check(params)
    if gone:
        return None, gone, None
    if _heavy_inputs(params):
        alg = QgsApplication.processingRegistry().algorithmById(alg_id)
        if alg is not None:
            return None, None, _start_async_processing(alg, alg_id, params, output_name,
                                                       destination_paths=_new_file(params.get("OUTPUT")))
    result, error = _run_alg(alg_id, params)
    return result, error, None


def _new_file(target) -> list:




    if not isinstance(target, str) or not target or target.startswith("memory:") or os.path.exists(target):
        return []
    return [target]


def _register_output(out, name: str) -> dict:

    layer = None
    if isinstance(out, QgsMapLayer):
        layer = out
        layer.setName(name)
    elif isinstance(out, str) and os.path.exists(out):
        layer = QgsVectorLayer(out, name, "ogr")
        if not layer.isValid():
            layer = QgsRasterLayer(out, name)
    if layer is None or not layer.isValid():
        return {"output": out if isinstance(out, str) else str(out), "added_to_project": False}

    final_name, renamed = take_layer_name(name, keep_id=layer.id())
    layer.setName(final_name)
    QgsProject.instance().addMapLayer(layer)
    info = {
        "layer_id": layer.id(),
        "name": layer.name(),
        "crs": layer.crs().authid(),
        "units": crs_units(layer.crs()),
        "added_to_project": True,
    }
    if renamed:
        info["renamed_intermediates"] = renamed
    if isinstance(layer, QgsVectorLayer):
        info["feature_count"] = layer.featureCount()
        info["fields"] = [f.name() for f in layer.fields()]
    if isinstance(out, str):
        info["path"] = out
    return info


_TEMPORARY_SPELLINGS = frozenset({"temporary_output", "temporary", "temp", "memory", "memory:"})


def _overwritten_input(output_path: str | None, inputs, algorithm: str) -> dict | None:


    text = str(output_path or "").strip()
    if not text or text.lower() in _TEMPORARY_SPELLINGS or text.lower().startswith("memory:"):
        return None
    from .layer_files import reads_file

    path = _expand(output_paths.resolve(text)[0])
    if not any(reads_file(layer, path) for layer in inputs):
        return None
    return tool_error(f"output_path is {path}, which this call also reads: writing there replaces the input before "
                      f"it is read, and its data would be lost. Nothing was run.",
                      "INVALID_ARGS", hint="output_overwrites_input", algorithm=algorithm, destination=path)


def _output_target(output_path: str | None, memory_name: str, inputs=()) -> str:



    text = str(output_path or "").strip()
    if not text or text.lower() in _TEMPORARY_SPELLINGS or text.lower().startswith("memory:"):
        return f"memory:{memory_name}"

    path = _expand(output_paths.resolve(text)[0])
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    if os.path.isfile(path):





        from .layer_files import release_layers_at_path

        release_layers_at_path(path, skip_ids={layer.id() for layer in inputs if layer is not None},
                               delete_existing=True)
    return path


def _zonal_statistics(args: dict) -> dict:
    poly, error = require_vector(args["polygon_layer"])
    if error:
        return error
    rast, error = require_raster(args["raster_layer"])
    if error:
        return error
    band = int(args.get("band") or 1)
    if not 1 <= band <= rast.bandCount():
        return tool_error(
            f"band={band} is out of range: {rast.name()!r} has {rast.bandCount()} band(s).", "INVALID_ARGS")
    stats = [int(s) for s in (args.get("stats") or [0, 1, 2])]
    bad = [s for s in stats if s not in ZONAL_STATS]
    if bad:
        return tool_error(
            f"Unknown stat code(s): {bad}.", "INVALID_ARGS", hint="zonal_stat_codes",
            codes=[f"{k}={v}" for k, v in ZONAL_STATS.items()])


    provider = rast.dataProvider()
    declared = provider.sourceHasNoDataValue(band) and provider.useSourceNoDataValue(band)
    declared = declared or bool(provider.userNoDataValues(band))
    values_raster = rast
    nodata = args.get("nodata")
    if nodata is not None:
        try:
            nodata = float(nodata)
        except (TypeError, ValueError):
            return tool_error(f"nodata={args.get('nodata')!r} is not a number.", "INVALID_ARGS",
                              hint="zonal_nodata_number")


        values_raster = rast.clone()
        values_raster.dataProvider().setUserNoDataValue(band, [QgsRasterRange(nodata, nodata)])
    elif not declared:
        sentinel = nodata_sentinel(rast, band)
        if sentinel is not None:
            return tool_error(
                f"{rast.name()!r} band {band} declares no NoData, and its minimum is {sentinel:g}, the usual "
                f"missing-data marker: a mean would count those cells as {sentinel:g}.",
                "INVALID_ARGS", hint="zonal_undeclared_nodata", sentinel=sentinel,
            )


    prefix = args.get("prefix") or "_"
    refused = _overwritten_input(args.get("output_path"), (poly, values_raster), "native:zonalstatisticsfb")
    if refused:
        return refused
    params = {
        "INPUT": poly,
        "INPUT_RASTER": values_raster,
        "RASTER_BAND": band,
        "COLUMN_PREFIX": prefix,
        "STATISTICS": stats,
        "OUTPUT": _output_target(args.get("output_path"), "zonal_stats", (poly, values_raster)),
    }
    name = args.get("name") or "zonal_stats"
    result, error, deferred = _run_or_defer("native:zonalstatisticsfb", params, name)
    if deferred is not None:
        deferred["new_columns"] = [f"{prefix}{ZONAL_STATS[s]}" for s in stats]
        deferred["raster_band"] = band
        deferred["value_units"] = (f"raster band {band} values; the count statistic is the number of valid "
                                   f"raster cells inside each zone, not a number of features")
        return deferred
    if error:
        return error
    out = _register_output(result.get("OUTPUT"), name)
    out["stats"] = [ZONAL_STATS[s] for s in stats]
    out["new_columns"] = [f"{prefix}{ZONAL_STATS[s]}" for s in stats]
    out["raster_band"] = band
    out["value_units"] = (f"raster band {band} values of {rast.name()!r}; the count statistic is the valid "
                          f"raster cells inside each zone (a cell's share where small_zones says exact), "
                          f"not a number of features")
    out["zone_count"] = out.get("feature_count")
    zonal_exact.report(out, "native:zonalstatisticsfb", params,
                       QgsProject.instance().mapLayer(out.get("layer_id") or ""))
    return out


def _discard_partial_raster(path: str) -> bool:






    gone = False
    for candidate in (path, f"{path}.aux.xml"):
        if os.path.isfile(candidate) and remove_quietly(candidate):
            gone = gone or candidate == path
    return gone


def _spatial_join(args: dict) -> dict:
    target, error = require_vector(args["target_layer"])
    if error:
        return error
    join, error = require_vector(args["join_layer"])
    if error:
        return error
    predicates = [int(p) for p in (args.get("predicates") or [0])]
    bad = [p for p in predicates if p not in JOIN_PREDICATES]
    if bad:
        return tool_error(
            f"Unknown predicate code(s): {bad}.", "INVALID_ARGS", hint="spatial_join_predicate_codes",
            codes=[f"{k}={v}" for k, v in JOIN_PREDICATES.items()])
    raw_method = args.get("method", 1)
    names = {"one_to_many": 0, "first_match": 1, "largest_overlap": 2}





    method = as_int(names.get(raw_method, raw_method) if isinstance(raw_method, (str, int, float)) else None)
    if method not in JOIN_METHODS:
        return tool_error(
            f"method {raw_method!r} is not one of {sorted(names)} or {sorted(JOIN_METHODS)}.",
            "INVALID_ARGS", hint="spatial_join_method")
    join_fields = args.get("join_fields") or []
    missing = [f for f in join_fields if join.fields().indexOf(f) < 0]
    if missing:
        return _field_not_found_error(join, missing[0])
    note = None
    if target.crs() != join.crs():
        note = (
            f"target CRS {target.crs().authid()} and join CRS {join.crs().authid()} differ; "
            "QGIS reprojects on the fly for the predicate test"
        )
    refused = _overwritten_input(args.get("output_path"), (target, join), "native:joinattributesbylocation")
    if refused:
        return refused
    params = {
        "INPUT": target,
        "JOIN": join,
        "PREDICATE": predicates,
        "JOIN_FIELDS": join_fields,
        "METHOD": method,
        "PREFIX": args.get("prefix", ""),
        "OUTPUT": _output_target(args.get("output_path"), "joined", (target, join)),
    }
    name = args.get("name") or "joined"
    result, error, deferred = _run_or_defer("native:joinattributesbylocation", params, name)
    if deferred is not None:
        deferred["predicates"] = [JOIN_PREDICATES[p] for p in predicates]
        deferred["method"] = JOIN_METHODS[method]
        if note:
            deferred["crs_note"] = note
        return deferred
    if error:
        return error
    out = _register_output(result.get("OUTPUT"), name)
    out["predicates"] = [JOIN_PREDICATES[p] for p in predicates]
    out["method"] = JOIN_METHODS[method]
    if "JOINED_COUNT" in result:
        out["joined_count"] = result["JOINED_COUNT"]
        out["count_units"] = "features"
    if out.get("layer_id"):
        checks = compute_checks("native:joinattributesbylocation", params,
                                {"OUTPUT": out, "JOINED_COUNT": result.get("JOINED_COUNT")})
        if checks:
            out["checks"] = checks
    if note:
        out["crs_note"] = note
    return out


_REF_RE = re.compile(r'"([^"]+)@(\d+)"|([A-Za-z0-9_.\-]+)@(\d+)')






_CALC_MAX_PIXELS = 60_000_000


def _calc_window(grid, bbox):








    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRectangle

    full = grid.extent()
    cols, rows = int(grid.width()), int(grid.height())
    if cols <= 0 or rows <= 0:
        return None
    size_x, size_y = full.width() / cols, full.height() / rows
    west, south, east, north = bbox
    box = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), grid.crs(),
                                 QgsProject.instance().transformContext()).transformBoundingBox(
        QgsRectangle(west, south, east, north))
    box = box.intersect(full)
    if box.isEmpty() or box.width() <= 0 or box.height() <= 0:
        return None
    first_col = max(0, math.floor((box.xMinimum() - full.xMinimum()) / size_x + 1e-9))
    last_col = min(cols, math.ceil((box.xMaximum() - full.xMinimum()) / size_x - 1e-9))
    first_row = max(0, math.floor((full.yMaximum() - box.yMaximum()) / size_y + 1e-9))
    last_row = min(rows, math.ceil((full.yMaximum() - box.yMinimum()) / size_y - 1e-9))
    if last_col <= first_col or last_row <= first_row:
        return None
    window = QgsRectangle(full.xMinimum() + first_col * size_x, full.yMaximum() - last_row * size_y,
                          full.xMinimum() + last_col * size_x, full.yMaximum() - first_row * size_y)
    return window, last_col - first_col, last_row - first_row


def _remote_input_too_large(referenced: list, refs: dict, pixels: int, grid=None, extent=None):














    if pixels <= _CALC_MAX_PIXELS:
        return None
    remote = sorted({
        refs[ref].name() for ref in referenced
        if ref in refs and ("/vsicurl" in str(refs[ref].source() or "")
                            or str(refs[ref].source() or "").startswith(("http://", "https://")))
    })
    if not remote:
        return None
    view = None
    try:
        from ..core.context_layers import canvas_bbox_4326

        canvas = None if extent is not None else canvas_bbox_4326()
        window = _calc_window(grid, canvas) if canvas else None
        if window and window[1] * window[2] <= _CALC_MAX_PIXELS and window[1] * window[2] < pixels:
            view = (canvas, window[1] * window[2])
    except Exception:  # noqa: BLE001
        view = None
    size = 0.0
    try:
        box = extent if extent is not None else grid.extent()
        size = fitting_pixel_size(box.width(), box.height(), _CALC_MAX_PIXELS)
        units = "degrees" if grid.crs().isGeographic() else "map units"
    except Exception:  # noqa: BLE001
        units = ""
    if view:
        west, south, east, north = view[0]
        facts = {"west": west, "south": south, "east": east, "north": north, "million": view[1] / 1e6}
        variant = "view"
    else:
        facts = {"size": size, "units": units}
        variant = f"{'box' if extent is not None else 'grid'}_{'resample' if size > 0 else 'coarser'}"
    return tool_error(
        f"{', '.join(remote)} is read over HTTP where it is published, and this calculation covers "
        f"{pixels / 1e6:,.0f} million pixels; every block would be fetched across the network, which takes "
        f"minutes whichever thread it runs on.",
        "INVALID_ARGS", hint="raster_calc_remote", variant=variant, **facts)


def _disk_room_for(directory: str, pixels: int):






    needed = pixels * 4
    try:
        free = shutil.disk_usage(directory or ".").free
    except OSError:  # nosec B110
        return None
    if free >= needed * 1.1:
        return None
    return tool_error(
        f"The result would be {needed / 1e6:,.0f} MB (Float32 over {pixels / 1e6:,.0f} million pixels) and the "
        f"drive holding the output folder has {free / 1e6:,.0f} MB free.",
        "INVALID_ARGS", hint="raster_calc_disk_room")


def _band_references(rasters: list, entry_class):








    owners: dict = {}
    entries = []
    for layer in rasters:
        for number in range(1, layer.bandCount() + 1):
            text = f"{layer.name()}@{number}"
            owners.setdefault(text, []).append(layer)
            entry = entry_class()
            entry.ref, entry.raster, entry.bandNumber = text, layer, number
            entries.append(entry)
    refs = {text: layers[-1] for text, layers in owners.items()}
    ambiguous = {text: [layer.id() for layer in layers] for text, layers in owners.items() if len(layers) > 1}
    return entries, refs, ambiguous


class _RasterGridCalculator(QgsProcessingAlgorithm):












    def __init__(self, template, cols: int, rows: int):
        super().__init__()
        self.template, self.cols, self.rows = template, cols, rows
        self.inputs = []

    def name(self):
        return "rastercalc_grid"

    def displayName(self):
        return self.template.displayName()

    def group(self):
        return self.template.group()

    def groupId(self):
        return self.template.groupId()

    def createInstance(self):
        return _RasterGridCalculator(self.template, self.cols, self.rows)

    def initAlgorithm(self, config=None):
        for parameter in self.template.parameterDefinitions():
            if parameter.name() != "CELL_SIZE":
                self.addParameter(parameter.clone())

    def prepareAlgorithm(self, parameters, context, feedback):
        from qgis.core import QgsCoordinateReferenceSystem
        from qgis.PyQt.QtCore import QFileInfo

        project = context.project()
        values = parameters.get("LAYERS") or []
        self.inputs = []
        for value in values if isinstance(values, (list, tuple)) else [values]:
            layer = value if isinstance(value, QgsRasterLayer) else (
                project.mapLayer(value) if project is not None and isinstance(value, str) else None)
            if isinstance(layer, QgsRasterLayer):
                self.inputs.append((layer.source(), layer.name(), layer.providerType(),
                                    QgsCoordinateReferenceSystem(layer.crs())))
            elif isinstance(value, str) and value:


                self.inputs.append((value, QFileInfo(value).completeBaseName(), "gdal", None))
        if not self.inputs:
            feedback.reportError("No raster layers selected.")
            return False
        return True

    def processAlgorithm(self, parameters, context, feedback):
        from qgis.analysis import QgsRasterCalculator, QgsRasterCalculatorEntry

        calc = None
        entries = []
        layers = []
        try:
            for source, name, provider, crs in self.inputs:
                options = worker_options(QgsRasterLayer)
                options.transformContext = context.transformContext()
                layer = QgsRasterLayer(source, name, provider, options)
                layers.append(layer)
                if not layer.isValid():
                    raise QgsProcessingException(f"Could not open raster input {name}: {error_summary(layer)}")
                if crs is not None and crs.isValid():
                    layer.setCrs(crs)
            crs = self.parameterAsCrs(parameters, "CRS", context)
            extent = self.parameterAsExtent(parameters, "EXTENT", context, crs)
            output = self.parameterAsOutputLayer(parameters, "OUTPUT", context)
            expression = self.parameterAsString(parameters, "EXPRESSION", context)
            entries, _, _ = _band_references(layers, QgsRasterCalculatorEntry)
            calc = QgsRasterCalculator(expression, output, "GTiff", extent, crs, self.cols, self.rows,
                                       entries, context.transformContext())
            options = self.parameterAsString(parameters, "CREATION_OPTIONS", context).strip()
            if options:
                calc.setCreationOptions(options.split("|"))
            code = int(calc.processCalculation(feedback))
            if code:
                detail = calc.lastError() or _RASTER_CALC_ERRORS.get(code, f"error code {code}")
                raise QgsProcessingException(f"Raster calculation failed: {detail}.")
            return {"OUTPUT": output}
        finally:


            calc = None
            entries.clear()
            for layer in layers:
                sip.delete(layer)
            layers.clear()


def _raster_calculator(args: dict) -> dict:
    from qgis.analysis import QgsRasterCalculator, QgsRasterCalculatorEntry

    expression = str(args.get("expression") or "").strip()
    if not expression:
        return tool_error("expression is empty.", "INVALID_ARGS", hint="raster_calc_expression_example")
    wanted_path = str(args.get("output_path") or "").strip()
    temp_words = ("TEMPORARY_OUTPUT", "TEMP", "MEMORY")
    if not wanted_path or wanted_path.upper() in temp_words or wanted_path.startswith("memory:"):


        from ..core.policy import create_managed_temp_dir


        stem = file_stem(args.get("name"), "calc")
        wanted_path = os.path.join(create_managed_temp_dir("calc"), f"{stem}.tif")
    output_path = _expand(wanted_path)
    project = QgsProject.instance()

    rasters = [layer for layer in project.mapLayers().values() if is_raster(layer)]
    entries, refs, ambiguous = _band_references(rasters, QgsRasterCalculatorEntry)
    if not rasters:
        return tool_error(
            "No raster layers loaded to compute from.", "INVALID_ARGS", hint="raster_calc_no_rasters"
        )

    referenced = []
    for quoted_name, quoted_band, bare_name, bare_band in _REF_RE.findall(expression):
        referenced.append(f"{quoted_name}@{quoted_band}" if quoted_name else f"{bare_name}@{bare_band}")








    clashing = {ref: ids for ref, ids in ambiguous.items() if ref in referenced}
    if clashing:
        names = sorted({ref.rsplit("@", 1)[0] for ref in clashing})
        return tool_error(
            f"More than one loaded raster is named {', '.join(repr(n) for n in names)}, so a band "
            f"reference cannot say which one to read.",
            "INVALID_ARGS", hint="raster_calc_ambiguous_ids",
            ids=sorted({i for ids in clashing.values() for i in ids}),
        )
    unknown = [r for r in referenced if r not in refs]
    if unknown:
        return tool_error(
            f"Unknown raster reference(s): {unknown}.",
            "INVALID_ARGS", hint="raster_calc_unknown_reference", references=sorted(refs)[:20],
        )

    if args.get("reference_layer"):
        ref_layer, error = require_raster(args["reference_layer"])
        if error:
            return error
    elif referenced:
        ref_layer = refs[referenced[0]]
    else:
        ref_layer = rasters[0]




    warped = calculator_inputs_on_grid([refs[r] for r in dict.fromkeys(referenced)], ref_layer)


    reprojected = sorted({refs[r].name() for r in referenced if refs[r].crs() != ref_layer.crs()})
    reprojected_note = (
        f"{', '.join(reprojected)} not in {ref_layer.crs().authid()}: resampled onto {ref_layer.name()}'s grid "
        "(nearest neighbour)."
    ) if reprojected else ""
    reprojected_advice = coded_fact(hint="raster_calc_reprojected") if reprojected else None
    if warped:
        names = sorted(layer.name() for layer in rasters if layer.id() in warped)
        reprojected_note = (reprojected_note + " " if reprojected_note else "") + (
            f"Cells of {ref_layer.name()}'s grid that {', '.join(names)} "
            f"{'does' if len(names) == 1 else 'do'} not cover are NoData in the result.")

    directory = os.path.dirname(output_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    extent = ref_layer.extent()
    cols, rows = ref_layer.width(), ref_layer.height()



    windowed = args.get("bbox") not in (None, [], "")
    if windowed:
        from .stac_tools import _parse_bbox

        bbox = _parse_bbox(args.get("bbox"))
        if bbox is None:
            return tool_error("That bbox is not a usable box.", "INVALID_ARGS", hint="bbox_not_usable")
        window = _calc_window(ref_layer, bbox)
        if window is None:
            return tool_error(
                f"The bbox {bbox} does not overlap {ref_layer.name()}.", "INVALID_ARGS",
                hint="raster_calc_bbox_off_layer")
        extent, cols, rows = window


    pixels = cols * rows








    read = list({refs[r].id(): refs[r] for r in referenced}.values()) or [ref_layer]
    streamed = sorted({layer.name() for layer in read if is_remote_raster(layer)})
    if pixels > _ASYNC_PIXELS or streamed:
        blocked = _remote_input_too_large(referenced, refs, pixels, ref_layer, extent if windowed else None)
        if blocked:
            return blocked
        room = _disk_room_for(directory, pixels)
        if room:
            return room
        alg = QgsApplication.processingRegistry().algorithmById("native:rastercalc")
        if alg is not None:
            alg = _RasterGridCalculator(alg, cols, rows)
            alg.initAlgorithm()
            crs = ref_layer.crs()
            params = {
                "LAYERS": [warped.get(layer.id(), layer.id()) for layer in read],
                "EXPRESSION": expression,
                "EXTENT": QgsReferencedRectangle(extent, crs),
                "CRS": crs,
                "OUTPUT": output_path,
            }

            name = args.get("name") or os.path.splitext(os.path.basename(output_path))[0]
            started = _start_async_processing(alg, "rastercalc_grid", params, name,
                                              destination_paths=_new_file(output_path))
            started["note"] = (
                f"{'The bbox window of ' if windowed else ''}{ref_layer.name()} is {cols:,} by {rows:,} pixels "
                f"({pixels / 1e6:,.0f} million), "
                + (f"{', '.join(streamed)} read over the network" if pixels <= _ASYNC_PIXELS
                   else "too many for the interface thread")
                + ", so the calculation runs in the "
                "background with the reference grid. "
                + ("That window" if windowed else "The whole grid")
                + " is computed at full resolution, nothing is sampled, "
                f"and the GeoTIFF is about {pixels * 4 / 1e6:,.0f} MB.")
            started["note_advice"] = coded_fact(hint="raster_calc_running")
            started["computed"] = {"width": cols, "height": rows, "pixels": pixels, "sampled": False}
            if reprojected_note:
                started["crs_note"] = reprojected_note
                started["crs_advice"] = reprojected_advice
            return started



    if pixels > _CALC_MAX_PIXELS:
        return tool_error(
            f"This calculation is {cols:,} by {rows:,} pixels ({pixels / 1e6:,.0f} million); this QGIS has no "
            f"native:rastercalc to run it in the background, and on the interface thread the cap is "
            f"{_CALC_MAX_PIXELS / 1e6:,.0f} million.",
            "INVALID_ARGS", hint="raster_calc_main_thread_cap")
    replaced = []
    if os.path.isfile(output_path):





        from .layer_files import release_layers_at_path, same_file

        inputs = [refs[r] for r in dict.fromkeys(referenced)] + [ref_layer]
        if not any(same_file((layer.source() or "").split("|", 1)[0], output_path) for layer in inputs):


            leaving = {layer.id() for layer in rasters
                       if same_file((layer.source() or "").split("|", 1)[0], output_path)}
            entries = [entry for entry in entries if entry.raster.id() not in leaving]
            replaced = release_layers_at_path(output_path, delete_existing=True)



    output_existed = os.path.isfile(output_path)



    crs = ref_layer.crs()

    warped_layers = {}
    for entry in entries:
        path = warped.get(entry.raster.id())
        if path:
            if path not in warped_layers:
                warped_layers[path] = QgsRasterLayer(path, entry.raster.name(), "gdal")
            if warped_layers[path].isValid():
                entry.raster = warped_layers[path]
    try:
        calc = QgsRasterCalculator(
            expression, output_path, "GTiff", extent, crs, cols, rows, entries, project.transformContext()
        )
    except TypeError:
        try:
            calc = QgsRasterCalculator(
                expression, output_path, "GTiff", extent, cols, rows, entries, project.transformContext()
            )
        except TypeError:
            calc = QgsRasterCalculator(expression, output_path, "GTiff", extent, cols, rows, entries)
    code = int(calc.processCalculation())
    if code != 0:
        reason = _RASTER_CALC_ERRORS.get(code, f"error code {code}")
        variant = ""
        if code == 4:



            parser = str(getattr(calc, "lastError", lambda: "")() or "").strip()
            if parser:
                reason += f" ({parser})"
            variant = "parse"
        elif code == 1:
            variant = "output"
        elif code == 5:


            variant = "memory"



        removed = False if output_existed else _discard_partial_raster(output_path)
        left = ""
        if removed:
            left = " The partly written output was removed."
        elif output_existed:
            left = (f" {os.path.basename(output_path)} was already there before this run and was left "
                    f"alone; it may now hold the previous result or a partial write.")
        return tool_error(f"Raster calculation failed: {reason}.{left}", "RASTER_CALC_FAILED",
                          hint="raster_calc_failed", **({"variant": variant} if variant else {}))




    problem = raster_file_problem(output_path)
    if problem:
        free = ""
        try:
            free_mb = shutil.disk_usage(directory or ".").free / 1e6
            free = f" The drive holding it has {free_mb:,.1f} MB free."
        except OSError:  # nosec B110
            pass
        removed = False if output_existed else _discard_partial_raster(output_path)
        return tool_error(
            f"The calculation wrote an incomplete file: GDAL cannot read {os.path.basename(output_path)} back "
            f"({problem[:200]}). QGIS reports success when a write fails.{free}"
            + (" The partial file was removed." if removed else ""),
            "RASTER_CALC_FAILED", hint="raster_calc_incomplete_file")

    name = args.get("name") or os.path.splitext(os.path.basename(output_path))[0]
    layer = QgsRasterLayer(output_path, name)
    if not layer.isValid():
        return {"path": output_path, "reference_layer": ref_layer.name(), "added_to_project": False}
    project.addMapLayer(layer)
    out = {
        "layer_id": layer.id(),
        "name": layer.name(),
        "path": output_path,
        "reference_layer": ref_layer.name(),
        "band_count": layer.bandCount(),
        "width": layer.width(),
        "height": layer.height(),
        "size_units": "pixels",
        "crs": layer.crs().authid(),
        "units": crs_units(layer.crs()),
        "extent": {
            "xmin": extent.xMinimum(), "ymin": extent.yMinimum(),
            "xmax": extent.xMaximum(), "ymax": extent.yMaximum(),
        },
        "added_to_project": True,
    }
    if reprojected_note:
        out["crs_note"] = reprojected_note
        out["crs_advice"] = reprojected_advice
    if replaced:
        out["replaced_layers"] = replaced


    out.update(_band_range(layer))
    return out


_algorithm_catalog_cache: dict = {"catalog": None}

def _algorithm_texts(alg) -> tuple[str, list[str], str]:

    try:
        name = alg.displayName() or ""
    except Exception:
        name = ""
    try:
        tags = [str(t).lower() for t in (alg.tags() or [])]
    except Exception:
        tags = []
    try:
        description = alg.shortDescription() or ""
    except Exception:
        description = ""
    return name, tags, description


def _algorithm_catalog(refresh: bool = False) -> list[dict]:

    from ..core import tuning
    from ..core.i18n import qgis_locale_names

    locale = qgis_locale_names()
    source = tuning.service_doc("processing_texts")
    algorithms = list(QgsApplication.processingRegistry().algorithms())
    ids = tuple(alg.id() for alg in algorithms)
    cache = _algorithm_catalog_cache
    if (refresh or ids != cache.get("ids") or locale != cache.get("locale")
            or source is not cache.get("source") or cache["catalog"] is None):
        english = source or {}
        catalog = [_catalog_entry(alg, english.get(key)) for key, alg in zip(ids, algorithms)]
        cache.update(catalog=catalog, ids=ids, locale=locale, source=source)
    return cache["catalog"]


def _catalog_entry(alg, english) -> dict:

    name, tags, description = _algorithm_texts(alg)
    try:
        provider_id = alg.provider().id()
    except Exception:
        provider_id = ""
    entry = {"id": alg.id(), "name": name, "provider": provider_id, "tags": tags, "description": description}
    if english and english != (name, tags, description):
        entry["source"] = english
    return entry




_UNSPACED_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]+")


def _label(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _fold(text: str) -> str:

    text = _label(text)
    if text.isascii():
        return text
    return "".join(unicodedata.normalize("NFD", ch)[0] if not ch.isascii()
                   and unicodedata.name(ch, "").startswith("LATIN ") else ch for ch in text)


def _words(text: str) -> list[str]:

    return "".join(ch if ch.isalpha() or unicodedata.category(ch).startswith("M") else " "
                   for ch in _UNSPACED_RE.sub(" ", text)).split()


_rarity_cache: dict = {"catalog": None}


def _entry_texts(entry: dict) -> list:
    texts = [(entry["name"], entry["tags"], entry["description"])]
    if entry.get("source"):
        texts.append(entry["source"])
    return texts


def _rate_tokens(tokens: list[str], catalog: list[dict]) -> None:




    import math

    cache = _rarity_cache
    if cache["catalog"] is not catalog:
        cache["catalog"], cache["texts"], cache["df"] = catalog, {}, {}
        cache["labels"] = {
            entry["id"]: tuple(_label(name) for name, _, _ in _entry_texts(entry)) for entry in catalog
        }
        cache["blobs"] = [
            _fold(" ".join([entry["id"], *(" ".join([name, *tags, description])
                                           for name, tags, description in _entry_texts(entry))]))
            for entry in catalog
        ]
        lengths = [len(description.split()) for entry in catalog for _, _, description in _entry_texts(entry)]
        cache["mean_words"] = max(1.0, sum(lengths) / len(lengths)) if lengths else 1.0
    total, df, blobs = len(catalog), cache["df"], cache["blobs"]
    if len(df) + len(tokens) > 8192:
        df.clear()
    cache["rarity"] = {}
    for token in tokens:
        if token not in df:
            df[token] = sum(1 for blob in blobs if token in blob)
        count = df[token]
        cache["rarity"][token] = math.log(total / count) / math.log(total) if total > 1 and count > 0 else 1.0


def _query_tokens(query: str) -> list[str]:

    rules = _search_rules()
    stop, shortest = set(rules.get("stopwords") or ()), rules.get("min_word_len", 1)
    folded = _fold(query or "")
    words = [word for word in _words(folded) if (len(word) >= shortest or not word.isascii()) and word not in stop]
    for run in _UNSPACED_RE.findall(folded):
        words.append(run)
        words.extend(run[start:start + 2] for start in range(len(run) - 1))
    return list(dict.fromkeys(words))


def _search_rules() -> dict:


    from ..core import tool_rules
    from ..core.tool_registry import ServedValueMissing

    rules = tool_rules.section("algorithm_search")
    if not rules.get("weights"):
        raise ServedValueMissing("services.tool_rules.algorithm_search")
    return rules


@lru_cache(maxsize=8192)
def _stem(word: str) -> str:


    if not word.isascii():
        return word
    stem = word
    if len(stem) > 4 and stem.endswith("ies"):
        stem = stem[:-3] + "y"
    elif len(stem) > 4 and stem.endswith("sses") or len(stem) > 4 and stem.endswith("es") and stem[-3] in "sxz":
        stem = stem[:-2]
    elif len(stem) > 3 and stem.endswith("s") and not stem.endswith(("ss", "us", "is")):
        stem = stem[:-1]
    for suffix in ("ing", "ed"):
        if len(stem) >= len(suffix) + 4 and stem.endswith(suffix):
            stem = stem[:-len(suffix)]
            if stem[-1] == stem[-2] and stem[-1] not in "aeiouls":
                stem = stem[:-1]
            break
    if len(stem) > 4 and stem.endswith("e"):
        stem = stem[:-1]
    return stem


def _title_weight(token: str, title: str, title_words: set, weights: dict) -> float:


    stem = _stem(token)
    if token in title_words or stem in title_words:
        return weights.get("title_word", 0.0)
    if any(token in word or stem in word for word in title_words):
        return weights.get("title_part", 0.0)


    return weights.get("title_text", 0.0) if token in title else 0.0


def _text_score(tokens: list[str], name: str, tags: list[str], description: str, weights: dict) -> float:


    key = (name, description, tuple(tags))
    words = _rarity_cache["texts"].get(key)
    if words is None:
        title = _fold(name)
        title_words = set(_words(title))
        name_size = len(title_words)
        title_words.update([_stem(word) for word in title_words])
        about = _fold(description)
        about_words = {_stem(word) for word in _words(about)}
        tag_text = _fold(" ".join(tags))
        tag_words = {_stem(word) for word in _words(tag_text)}

        length = 0.75 + 0.25 * max(1.0, len(about.split()) / _rarity_cache["mean_words"])
        words = (title, title_words, name_size, about, about_words, tag_text, tag_words, length)
        _rarity_cache["texts"][key] = words
    title, title_words, name_size, about, about_words, tag_text, tag_words, length = words
    total = 0.0
    matched = 0.0
    possible = 0.0
    rarity = _rarity_cache["rarity"]
    df = _rarity_cache["df"]
    about_weight = weights.get("description", 0.0) / length
    title_parts = [_title_weight(token, title, title_words, weights) for token in tokens]

    covered = sum(1 for value in title_parts if value > 0)
    name_share = 0.75 + 0.25 * min(1.0, covered / name_size) if name_size else 1.0
    for token, part in zip(tokens, title_parts):
        stem = _stem(token)
        part *= name_share
        whole = stem.isascii()
        if stem in tag_words if whole else stem in tag_text:
            part += weights.get("tag", 0.0)
        if stem in about_words if whole else about and stem in about:
            part += about_weight
        weight = rarity.get(token, 1.0)
        total += part * weight

        if part > 0:
            matched += weight
            possible += weight
        elif df.get(token, 1) > 0:
            possible += weight
    return total * matched / possible if possible > 0 else 0.0


def _score_algorithm(tokens: list[str], entry: dict, weights: dict) -> float:







    rarity = _rarity_cache["rarity"]
    best = max(_text_score(tokens, *text, weights) for text in _entry_texts(entry))
    alg_id = entry["id"].lower()
    best += weights.get("id_token", 0.0) * sum(rarity.get(token, 1.0) for token in tokens if token in alg_id)
    return best


def _search_terms(args: dict) -> list[str]:

    terms = _query_tokens(str(args.get("query") or ""))
    for keyword in args.get("keywords") or []:
        terms += [token for token in _query_tokens(str(keyword)) if token not in terms]
    return terms


def _rank_algorithms(query: str, tokens: list[str], catalog: list[dict], provider: str = "") -> list[tuple]:

    _rate_tokens(tokens, catalog)
    weights = _search_rules()["weights"]
    label = _label(query)
    labels = _rarity_cache["labels"]


    typed = set(_query_tokens(query))
    rarity = _rarity_cache["rarity"]
    df = _rarity_cache["df"]
    unmatched = 1 - sum(1 for token in typed if df.get(token, 0) > 0) / max(1, len(typed))
    keyword_weight = 0.5 + 0.5 * min(1.0, max(0.0, 4 * unmatched - 2))
    for token in tokens:
        if token not in typed:
            rarity[token] *= keyword_weight
    ranked = []
    prefix = label + " " if " " in label else ""
    for entry in catalog:
        allowed = not provider or entry["provider"].lower() == provider
        if entry["id"].casefold() == label:
            return [(True, 0.0, entry)] if allowed else []
        if not allowed:
            continue
        names = labels[entry["id"]]
        exact = bool(label) and label in names


        continuation = min((len(name.split()) for name in names if name.startswith(prefix)), default=0) if prefix else 0
        score = _score_algorithm(tokens, entry, weights)
        if exact or continuation or score > 0:
            order = (not exact, exact and names[0] != label, not continuation, continuation, -score,
                     entry["provider"] != "native", len(entry["name"].split()))
            ranked.append((order, exact, score, entry))
    ranked.sort(key=lambda hit: hit[0])
    return [(exact, score, entry) for _, exact, score, entry in ranked]


def _find_processing_algorithm(args: dict) -> dict:
    query = str(args.get("query") or "")
    provider = (args.get("provider") or "").strip().lower()
    tokens = _search_terms(args)
    label = _label(query)
    refresh = bool(args.get("refresh"))
    registry = QgsApplication.processingRegistry()
    direct = registry.algorithmById(label) if ":" in label and not refresh else None

    if direct is not None and direct.id().casefold() == label:
        entry = _catalog_entry(direct, None)
        ranked = [(True, 0.0, entry)] if not provider or entry["provider"].lower() == provider else []
        total = len(registry.algorithms())
    else:
        catalog = _algorithm_catalog(refresh=refresh)
        ranked = _rank_algorithms(query, tokens, catalog, provider)
        total = len(catalog)
    if not tokens and not ranked:
        return tool_error(
            "The query has no searchable words.", "INVALID_ARGS", hint="algorithm_search_no_words",
        )
    size = max(1, min(int(args.get("limit") or 15), 50))
    matches = []
    for exact, score, entry in ranked:
        if len(matches) >= size:
            break
        if algorithm_refusal(entry["id"], resolve=False):
            continue
        shown = {key: value for key, value in entry.items() if key != "source"}
        if exact:
            shown["exact"] = True
        else:
            shown["score"] = round(score, 1)


        if len(matches) < 3:
            alg = QgsApplication.processingRegistry().algorithmById(entry["id"])
            if alg is not None:
                shown["required"], shown["destinations"] = call_parameters(alg)
        matches.append(shown)
    out = {
        "query": query,
        "tokens": tokens,
        "matches": matches,
        "count": len(matches),
        "total": total,
        "next": coded_fact(hint="algorithm_search_next"),
    }
    if not matches:
        out["suggestion"] = coded_fact(hint="algorithm_search_empty")
    return out
