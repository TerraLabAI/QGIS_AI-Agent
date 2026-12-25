# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import contextlib
import math
import os
import re

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsProcessing,
    QgsProcessingFeatureSourceDefinition,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)

from ..core import ground, limits, tool_rules, tuning, vsi
from ..core.bounded_read import read_rows
from ..core.host_platform import is_remote_path
from ..core.layer_order import extent_known, source_gone
from ..core.logger import log_debug
from ..core.numbers import as_float, as_int
from ..core.policy import create_managed_temp_dir
from ..core.processing_inputs import parameter_sources
from ..core.qt_compat import enum_member
from ..core.tool_registry import tool_error
from ._layers import _by_source_file, resolve_layer, source_gone_error
from .elevation_style import RELIEF_PROPERTY
from .processing_crs_checks import _TERRAIN_BY_CELL, is_metric
from .processing_decisions import _type_name, nodata_sentinel
from .processing_destinations import (
    _LAYER_LIST_TYPES,
    _definitions,
    _is_optional,
    _required_input,
    _type_of,
    layer_input_types,
)
from .project_tools import _is_remote_vector


def _guards() -> dict:


    return tool_rules.section("guards")


def _distance_sanity(parameters: dict, confirmed: bool) -> dict | None:


    if confirmed:
        return None
    distance = parameters.get("DISTANCE")
    if isinstance(distance, bool) or not isinstance(distance, (int, float)):
        return None
    source = parameters.get("INPUT")
    layer = resolve_layer(source) if isinstance(source, str) else None
    extent = extent_known(layer) if layer is not None and hasattr(layer, "extent") else None
    if extent is None:
        return None
    span = max(extent.width(), extent.height()) if not extent.isEmpty() else 0.0
    cuts = _guards().get("distance") or {}
    if layer.crs().isValid() and layer.crs().isGeographic():
        limit, unit = cuts.get("degrees_max"), "degrees"
    else:
        ratio, floor = cuts.get("span_ratio"), cuts.get("floor")
        limit, unit = (max(floor, ratio * span) if ratio is not None and floor is not None else None), "layer units"
    if limit is None:
        return None
    if abs(float(distance)) <= limit:
        return None




    return tool_error(
        f"DISTANCE_SUSPICIOUS: DISTANCE {distance:g} {unit} is far beyond the input layer, whose "
        f"extent spans {span:g} {unit}.", "INVALID_ARGS",
        hint="distance_suspicious", variant="point" if span == 0 else "", distance=float(distance),
        unit=unit, span=float(span))







_GRID_CELLS_MAX = 2_000_000


def _grid_cells_max() -> int:

    return tuning.ceiling("processing_grid_cells_max", _GRID_CELLS_MAX, 100_000)


_EXTENT_RE = re.compile(r"^\s*(-?[\d.eE+]+)\s*,\s*(-?[\d.eE+]+)\s*,\s*(-?[\d.eE+]+)\s*,\s*(-?[\d.eE+]+)")


def _extent_numbers(value) -> tuple[float, float, float, float] | None:


    if isinstance(value, (list, tuple)):
        numbers = [as_float(v) for v in value]
        if len(numbers) == 4 and all(n is not None for n in numbers):
            return tuple(numbers)  # type: ignore[return-value]
        return None
    if not isinstance(value, str):
        return None
    found = _EXTENT_RE.match(value)
    if not found:
        return None
    try:
        return tuple(float(n) for n in found.groups())  # type: ignore[return-value]
    except ValueError:
        return None


def _cells(width: float, height: float, hspacing: float, vspacing: float) -> float:
    if width <= 0 or height <= 0 or hspacing <= 0 or vspacing <= 0:
        return 0.0
    if not (math.isfinite(width) and math.isfinite(height)):
        return math.inf
    return math.ceil(width / hspacing) * math.ceil(height / vspacing)


def _grid_sanity(parameters: dict, confirmed: bool) -> dict | None:








    if confirmed:
        return None
    numbers = _extent_numbers(parameters.get("EXTENT"))
    if numbers is None:
        return None
    spacing = as_float(parameters.get("SPACING"))
    hspacing = as_float(parameters.get("HSPACING", parameters.get("SPACING")))
    vspacing = as_float(parameters.get("VSPACING", parameters.get("SPACING")))
    hspacing = hspacing if hspacing is not None else spacing
    vspacing = vspacing if vspacing is not None else spacing
    if hspacing is None or vspacing is None:
        return None
    a, b, c, d = numbers
    value = parameters.get("EXTENT")
    tag = _WINDOW_CRS_RE.search(value) if isinstance(value, str) else None
    target = parameters.get("CRS") if isinstance(parameters.get("CRS"), str) else ""

    def spans(x0: float, x1: float, y0: float, y1: float) -> tuple[float, float]:




        width, height = abs(x1 - x0), abs(y1 - y0)
        if not tag or not target or tag.group(1).upper() == target.strip().upper():
            return width, height
        try:
            box = QgsCoordinateTransform(QgsCoordinateReferenceSystem(tag.group(1).upper()),
                                         QgsCoordinateReferenceSystem(target.strip()),
                                         QgsProject.instance()).transformBoundingBox(
                QgsRectangle(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
            width, height = box.width(), box.height()
        except Exception:  # noqa: BLE001
            return math.inf, math.inf
        return (width, height) if math.isfinite(width) and math.isfinite(height) else (math.inf, math.inf)


    width, height = spans(a, b, c, d)
    asked = _cells(width, height, hspacing, vspacing)
    most = _grid_cells_max()
    if asked <= most:
        return None

    alt_width, alt_height = spans(a, c, b, d)
    meant = _cells(alt_width, alt_height, hspacing, vspacing)
    swapped = 0 < meant <= most
    return tool_error(
        f"GRID_TOO_LARGE: this EXTENT and spacing build {asked:,.0f} cells, over a box spanning "
        f"{width:,.0f} by {height:,.0f}.", "INVALID_ARGS",
        hint="grid_too_large", variant="swapped" if swapped else "", cells=f"{asked:,.0f}",
        **({"alt_width": f"{alt_width:,.0f}", "alt_height": f"{alt_height:,.0f}", "meant": f"{meant:,.0f}"}
           if swapped else {}))






_REMOTE_RASTER_PIXELS_MAX = 60_000_000


def _remote_raster_pixels_max() -> int:

    return tuning.ceiling("processing_remote_raster_pixels_max", _REMOTE_RASTER_PIXELS_MAX, 1_000_000)




def _raster_ids(parameters: dict):

    for key in tool_rules.names("guards", "raster_input_keys"):
        value = parameters.get(key)
        if isinstance(value, str) and value:
            yield key, value
    for key in tool_rules.names("guards", "raster_list_keys"):
        values = parameters.get(key)
        if isinstance(values, (list, tuple)):
            for value in values:
                if isinstance(value, str) and value:
                    yield key, value


def nice_pixel_size(value: float) -> float:

    if not math.isfinite(value) or value <= 0:
        return 0.0
    power = 10 ** math.floor(math.log10(value))
    for step in (1.0, 2.0, 2.5, 5.0, 10.0):
        if value <= step * power * (1 + 1e-9):
            return float(f"{step * power:.6g}")
    return float(f"{10 * power:.6g}")


def fitting_pixel_size(width: float, height: float, budget: float) -> float:

    if width <= 0 or height <= 0 or budget <= 0:
        return 0.0
    size = nice_pixel_size(math.sqrt(width * height / budget))

    while size > 0 and math.ceil(width / size) * math.ceil(height / size) > budget:
        size = nice_pixel_size(size * 1.01)
    return size


def _units_word(crs) -> str:
    try:
        return "degrees" if crs.isGeographic() else "metres" if is_metric(crs) else "map units"
    except Exception:  # noqa: BLE001
        return "map units"




_EXTRA_SIZE_RE = re.compile(r"-(tr|ts|outsize)\s+([-+\d.eE]+%?)\s+([-+\d.eE]+%?)")


def _target_extent(layer, parameters: dict):

    extent = layer.extent()
    target = parameters.get("TARGET_CRS")
    target_id = target if isinstance(target, str) else getattr(target, "authid", lambda: "")()
    if not target_id or str(target_id).strip().upper() == layer.crs().authid().upper():
        return extent.width(), extent.height()
    box = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem(str(target_id).strip()),
                                 QgsProject.instance()).transformBoundingBox(extent)
    return box.width(), box.height()


def _resampled_pixels(layer, algorithm_id: str, parameters: dict) -> float | None:

    if algorithm_id not in tool_rules.names("guards", "resample_algorithms"):
        return None
    try:
        width, height = (_target_extent(layer, parameters) if algorithm_id == "gdal:warpreproject"
                         else (layer.extent().width(), layer.extent().height()))
    except Exception:  # noqa: BLE001
        return None
    resolution = parameters.get("TARGET_RESOLUTION") if algorithm_id == "gdal:warpreproject" else None
    if isinstance(resolution, (int, float)) and not isinstance(resolution, bool) and resolution > 0:
        return math.ceil(width / resolution) * math.ceil(height / resolution)
    extra = parameters.get("EXTRA") if isinstance(parameters.get("EXTRA"), str) else ""
    found = _EXTRA_SIZE_RE.search(extra or "")
    if not found:
        return None
    flag, first, second = found.groups()
    try:
        if flag == "tr":
            xres, yres = abs(float(first)), abs(float(second))
            return math.ceil(width / xres) * math.ceil(height / yres) if xres and yres else None
        cols, rows = int(layer.width()), int(layer.height())

        def size(text: str, whole: int) -> float:
            return whole * float(text[:-1]) / 100.0 if text.endswith("%") else float(text)

        out_x, out_y = size(first, cols), size(second, rows)

        if out_x <= 0 < out_y:
            out_x = out_y * cols / max(rows, 1)
        if out_y <= 0 < out_x:
            out_y = out_x * rows / max(cols, 1)
        return out_x * out_y if out_x > 0 and out_y > 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _has_overviews(layer) -> bool:
    try:
        return bool(layer.dataProvider().hasPyramids())
    except Exception:  # noqa: BLE001
        return True


def _zone_of(layer, parameters: dict):





    extent = layer.extent()
    for key in ("EXTENT", "PROJWIN", "TARGET_EXTENT"):
        value = parameters.get(key)
        if not isinstance(value, str):
            continue
        tag = _WINDOW_CRS_RE.search(value)
        if tag and tag.group(1).upper() != layer.crs().authid().upper():
            continue
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", value.split("[")[0])]
        if len(numbers) == 4:
            width, height = abs(numbers[1] - numbers[0]), abs(numbers[3] - numbers[2])
            if width > 0 and height > 0:
                return width, height, f"the {key} window"
    return extent.width(), extent.height(), "the whole raster"


def _resample_facts(layer, parameters: dict, budget: float, algorithm_id: str = "") -> tuple[str, dict]:



    try:
        width, height, words = _zone_of(layer, parameters)
        size = fitting_pixel_size(width, height, budget)
        native = float(layer.rasterUnitsPerPixelX())
    except Exception:  # noqa: BLE001
        return "", {}
    if size <= 0:
        return "", {}
    source = f" (the source is {_plain(native) if native >= 1e-6 else f'{native:g}'})" if native > 0 else ""
    fits = (f" {words[:1].upper() + words[1:]} fits at a pixel size of {size:g} {_units_word(layer.crs())}"
            f"{source}: {math.ceil(width / size):,} by {math.ceil(height / size):,} pixels, under the "
            f"{budget / 1e6:,.0f} million a streamed call reads.")
    if not _has_overviews(layer):
        return fits + " This file has no overviews.", {"variant": "no_overviews", "size": float(f"{size:g}")}
    variant = {"gdal:warpreproject": "warp", "gdal:translate": "translate"}.get(
        algorithm_id, "resample" if words == "the whole raster" else "resample_window")
    return fits, {"variant": variant, "size": float(f"{size:g}")}


def _raster_size_sanity(parameters: dict, confirmed: bool, algorithm_id: str = "") -> dict | None:











    windowed = any(parameters.get(key) for key in tool_rules.names("guards", "window_keys"))

    if confirmed or (windowed and (not algorithm_id
                                   or algorithm_id in tool_rules.names("guards", "window_algorithms"))):
        return None
    project = QgsProject.instance()
    for key, value in _raster_ids(parameters):
        layer = project.mapLayer(value)
        if layer is None or not isinstance(layer, QgsRasterLayer):
            continue
        source = str(layer.source() or "")
        if "/vsicurl" not in source and not source.startswith(("http://", "https://")):
            continue
        pixels = int(layer.width()) * int(layer.height())
        most = _remote_raster_pixels_max()
        if pixels <= most:
            continue
        written = _resampled_pixels(layer, algorithm_id, parameters)
        if written is not None and written <= most and _has_overviews(layer):
            continue
        coarser = ""
        if written is not None and written > most:
            coarser = f" This call would write {written / 1e6:,.0f} million."
        fits, facts = _resample_facts(layer, parameters, most, algorithm_id)
        return tool_error(
            f"RASTER_TOO_LARGE: {key} is a remote raster of {pixels / 1e6:,.0f} million pixels "
            f"({layer.width():,} by {layer.height():,}); every derivative streams the whole file and "
            f"takes minutes.{coarser}{fits}", "INVALID_ARGS", hint="raster_too_large", key=key, **facts)
    return None













_STREAMED_COPY_MAX_BYTES = 32 * 1024 * 1024
_STREAMED_COPIES: dict[str, str] = {}


def _is_streamed(layer) -> bool:
    source = str(layer.source() or "")
    return any(prefix in source for prefix in vsi.STREAMED_PREFIXES) or source.startswith(("http://", "https://"))


def _sample_bytes(layer) -> int:
    try:
        from qgis.core import QgsRasterBlock

        size = int(QgsRasterBlock.typeSize(layer.dataProvider().dataType(1)))
        return size if size > 0 else 8
    except Exception:  # noqa: BLE001
        return 8


def plan_streamed_copies(algorithm_id: str, parameter_sets: list) -> list[tuple[str, str]]:


    provider = str(algorithm_id or "").split(":", 1)[0].lower()
    if provider not in tool_rules.names("guards", "external_providers"):
        return []
    cap = min(
        tuning.ceiling("processing_streamed_copy_max_bytes", _STREAMED_COPY_MAX_BYTES, 1024 * 1024),
        int(limits.current("MAX_DOWNLOAD_BYTES")),
    )
    project = QgsProject.instance()
    planned, seen = [], set()
    for parameters in parameter_sets:
        if not isinstance(parameters, dict):
            continue
        for value in parameters.values():
            items = list(value) if isinstance(value, (list, tuple)) else [value]
            for item in items:
                if isinstance(item, QgsRasterLayer):
                    layer = item
                elif isinstance(item, str) and item:
                    layer = project.mapLayer(item) or resolve_layer(item)
                else:
                    layer = None
                if not isinstance(layer, QgsRasterLayer) or not _is_streamed(layer):
                    continue
                source = str(layer.source() or "")
                if not source or source in seen:
                    continue
                cached = _STREAMED_COPIES.get(source)
                if cached and os.path.exists(cached):
                    continue
                raw = int(layer.width()) * int(layer.height()) * max(1, int(layer.bandCount())) * _sample_bytes(layer)
                if raw > cap:
                    continue
                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", layer.name())[:60] or "raster"
                seen.add(source)
                planned.append((source, stem))
    return planned


def make_streamed_copy(source: str, stem: str, cancel=None) -> str | None:

    try:
        from osgeo import gdal
    except ImportError:
        return None
    path = os.path.join(create_managed_temp_dir("streamed_inputs"), f"{stem}.tif")

    def _cb(_complete, _message, _data):
        return 0 if (cancel is not None and cancel()) else 1

    try:
        with vsi.scoped_read(gdal):
            dataset = gdal.Translate(
                path, source, format="GTiff",
                creationOptions=["COMPRESS=LZW", "TILED=YES", "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"],
                callback=_cb if cancel is not None else None,
            )
            copied = dataset is not None
            del dataset
    except Exception:  # noqa: BLE001
        copied = False
    if not copied or not os.path.exists(path) or (cancel is not None and cancel()):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        return None
    return path


def remember_streamed_copy(source: str, path: str) -> None:

    if source and path and os.path.exists(path):
        _STREAMED_COPIES[source] = path


def _local_copy(layer, algorithm_id: str, key: str) -> dict:

    source = str(layer.source() or "")
    cached = _STREAMED_COPIES.get(source)
    if cached and os.path.exists(cached):
        return {"path": cached, "megabytes": os.path.getsize(cached) / 1e6}
    raw = int(layer.width()) * int(layer.height()) * max(1, int(layer.bandCount())) * _sample_bytes(layer)
    cap = min(
        tuning.ceiling("processing_streamed_copy_max_bytes", _STREAMED_COPY_MAX_BYTES, 1024 * 1024),
        int(limits.current("MAX_DOWNLOAD_BYTES")),
    )
    provider = algorithm_id.split(":", 1)[0]


    if raw > cap:
        return tool_error(f"{key} is {layer.name()}, streamed over HTTP, and {provider} only reads files; a local copy "
                          f"would be {raw / 1e6:,.0f} MB, over the {cap / 1e6:,.0f} MB copied before a call.",
                          "INVALID_ARGS")
    try:
        from osgeo import gdal
    except ImportError:
        return tool_error("GDAL is missing, so the streamed raster cannot be copied.")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", layer.name())[:60] or "raster"
    path = os.path.join(create_managed_temp_dir("streamed_inputs"), f"{stem}.tif")
    reason = ""
    try:
        with vsi.scoped_read(gdal):
            dataset = gdal.Translate(
                path, source, format="GTiff",
                creationOptions=["COMPRESS=LZW", "TILED=YES", "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"],
            )
            copied = dataset is not None
            del dataset
    except Exception as exc:  # noqa: BLE001
        copied, reason = False, " ".join(str(exc).split())[:200]
    if not copied or not os.path.exists(path):
        return tool_error(f"{layer.name()} could not be copied from where it is streamed. {reason}".strip())
    _STREAMED_COPIES[source] = path
    return {"path": path, "megabytes": os.path.getsize(path) / 1e6}


def localise_streamed_rasters(algorithm_id: str, parameters: dict) -> tuple[dict, list[str], dict | None]:





    provider = str(algorithm_id or "").split(":", 1)[0].lower()
    if provider not in tool_rules.names("guards", "external_providers"):
        return parameters, [], None
    project = QgsProject.instance()
    out, notes = dict(parameters), []
    for key, value in parameters.items():
        items = list(value) if isinstance(value, (list, tuple)) else [value]
        changed = False
        for index, item in enumerate(items):
            layer = item if isinstance(item, QgsRasterLayer) else (
                project.mapLayer(item) if isinstance(item, str) and item else None)
            if not isinstance(layer, QgsRasterLayer) or not _is_streamed(layer):
                continue
            copied = _local_copy(layer, algorithm_id, key)
            if "_error" in copied:
                return parameters, [], copied
            items[index] = copied["path"]
            changed = True
            notes.append(f"{key}: {layer.name()} is streamed over HTTP and {provider} reads files, so it ran on a "
                         f"local copy ({copied['megabytes']:.1f} MB)")
        if changed:
            out[key] = items if isinstance(value, (list, tuple)) else items[0]
    return out, notes, None




_WINDOW_CRS_RE = re.compile(r"\[\s*(EPSG:\d+)\s*\]", re.IGNORECASE)


def _plain(value: float) -> str:

    return f"{value:.6f}".rstrip("0").rstrip(".")


def _raster_input(parameters: dict):
    project = QgsProject.instance()
    for _key, value in _raster_ids(parameters):
        layer = project.mapLayer(value)
        if isinstance(layer, QgsRasterLayer):
            return layer
    return None


def _window_readings(value, layer):

    numbers = _extent_numbers(value)
    if numbers is None:
        return None
    a, b, c, d = numbers
    rect = QgsRectangle(min(a, b), min(c, d), max(a, b), max(c, d))
    tag = _WINDOW_CRS_RE.search(value) if isinstance(value, str) else None
    if tag and tag.group(1).upper() != layer.crs().authid().upper():
        try:
            transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem(tag.group(1).upper()),
                                               layer.crs(), QgsProject.instance())
            rect = transform.transformBoundingBox(rect)
        except Exception:  # noqa: BLE001
            return None
    extent = layer.extent()
    ratio_max = _guards().get("window_ratio_max")
    if ratio_max is None:
        return None
    return rect, rect.intersects(extent) and rect.area() <= ratio_max * extent.area()








_ELLIPSOIDAL_METHOD = 2


def _ground_measure_repair(alg, parameters: dict) -> list[str]:

    algorithm_id = alg.id() if alg is not None else ""
    names = (_guards().get("ground_method") or {}).get(algorithm_id.split(":")[-1].lower())
    if not names:
        return []
    declared = {definition.name() for definition in alg.parameterDefinitions()}
    key = next((name for name in names if name in declared), None)
    if key is None or parameters.get(key, 0) not in (0, "0"):
        return []
    source = parameters.get("INPUT")
    layer = resolve_layer(source) if isinstance(source, str) else source
    if layer is None or not hasattr(layer, "crs") or not layer.crs().isValid():
        return []
    crs = layer.crs()
    if crs.isGeographic():
        reason = f"is in {crs.authid()}, whose units are degrees"
    else:
        scale = ground.layer_metres_per_unit(layer)
        if not ground.distorted(scale):
            return []
        reason = f"is in {crs.authid()}, where one unit is {scale:.3g} m of ground"
    parameters[key] = _ELLIPSOIDAL_METHOD
    return [f"{key} set to {_ELLIPSOIDAL_METHOD} (ellipsoidal): layer '{layer.name()}' {reason}, so its "
            f"area and length fields are in ground square metres and metres"]


def _window_sanity(parameters: dict) -> dict | None:







    for key in ("PROJWIN", "EXTENT", "TARGET_EXTENT"):
        value = parameters.get(key)
        if _extent_numbers(value) is None:
            continue
        layer = _raster_input(parameters)
        if layer is None or layer.extent().isEmpty():
            return None
        readings = _window_readings(value, layer)
        if readings is None:
            return None
        rect, fits = readings
        if fits:
            return None
        extent = layer.extent()
        problem = ("does not overlap" if not rect.intersects(extent)
                   else f"is {rect.area() / extent.area():,.0f} times the size of")
        return tool_error(
            f"WINDOW_OFF_RASTER: {key} spans {rect.width():,.6g} by {rect.height():,.6g} in the "
            f"raster's CRS and {problem} {layer.name()} ({layer.crs().authid()}, extent {_plain(extent.xMinimum())}, "
            f"{_plain(extent.yMinimum())} to {_plain(extent.xMaximum())}, {_plain(extent.yMaximum())}).",
            "INVALID_ARGS", hint="window_off_raster", key=key)
    return None





_NOT_A_LAYER_NAME = ("|", "://", "/", "\\", "memory:")
_OUTPUT_SENTINELS = ("TEMPORARY_OUTPUT", "memory:")


def _resolve_layer_inputs(parameters: dict, alg=None) -> tuple[dict, list[str]]:









    resolved = dict(parameters)
    rewritten: list[str] = []
    for key, kind in layer_input_types(alg).items():
        value = parameters.get(key)
        if kind in _LAYER_LIST_TYPES and isinstance(value, list):
            swapped = [_layer_id_for(item) for item in value]
        elif isinstance(value, str):
            swapped = _layer_id_for(value)
        else:
            continue
        if swapped != value:
            resolved[key] = swapped
            rewritten.append(key)
    return resolved, rewritten


def _names_a_layer(value) -> bool:

    if not isinstance(value, str) or not value.strip():
        return False
    value = value.strip()
    if value in _OUTPUT_SENTINELS or any(mark in value for mark in _NOT_A_LAYER_NAME):
        return False
    return not os.path.exists(value)


def _list_entry_name(item):

    return item.get("layer") if isinstance(item, dict) else item


def _layer_id_for(item):

    if isinstance(item, dict):
        named = item.get("layer")
        swapped = _layer_id_for(named)
        return item if swapped == named else {**item, "layer": swapped}
    if not _names_a_layer(item):
        return item
    layer = resolve_layer(item.strip())
    try:
        return layer.id() if layer is not None and layer.id() else item
    except (AttributeError, RuntimeError):
        return item


def _takes_rasters(definition) -> bool:

    try:
        wanted = (enum_member(Qgis, "ProcessingSourceType", "Raster", None)
                  or enum_member(QgsProcessing, "SourceType", "TypeRaster", None))
        return wanted is not None and definition.layerType() == wanted
    except Exception:  # noqa: BLE001
        return False


def streamable_path(text) -> str | None:









    text = text.strip() if isinstance(text, str) else ""
    if not text.lower().startswith(("http://", "https://")):
        return None
    listed = tuple(ext for ext in vsi.VSICURL_ALLOWED_EXTENSIONS if ext != "{noext}")
    head = text.split("?", 1)[0]
    opens = head.lower().endswith(listed) or (
        "{noext}" in vsi.VSICURL_ALLOWED_EXTENSIONS and "." not in head.rsplit("/", 1)[-1])
    return "/vsicurl/" + text if opens else None


def streamed_raster_addresses(alg, parameters: dict, opened=()) -> tuple[dict, list[str]]:




















    out = dict(parameters)
    repairs: list[str] = []
    try:
        definitions = list(alg.parameterDefinitions()) if alg is not None else []
    except Exception:  # noqa: BLE001
        return out, repairs

    def streamed(item):
        path = streamable_path(item)
        return path if path is not None and path in opened else item

    for definition in definitions:
        try:
            kind, name = definition.type(), definition.name()
        except Exception:  # nosec B112
            continue
        value = parameters.get(name)
        if kind == "raster" and isinstance(value, str):
            swapped = streamed(value)
        elif kind == "multilayer" and isinstance(value, list) and _takes_rasters(definition):
            swapped = [streamed(item) for item in value]
        else:
            continue
        if swapped != value:
            out[name] = swapped
            repairs.append(f"{name}: a web address read as a /vsicurl/ path. Handed to Processing as it was, an "
                           "address is downloaded whole on QGIS's main thread before the run; /vsicurl/ reads only "
                           "the parts the algorithm asks for.")
    return out, repairs







_SOURCE_KEYS = ("source", "layer", "layer_name")
_SOURCE_OPTIONS = ("selected_only", "expression")


EMPTY_SELECTION_MARK = "has no selected features"


def selected_sources(alg, parameters: dict) -> tuple[dict, dict, dict | None]:










    plain = dict(parameters)
    selected: dict = {}
    algorithm = alg.id() if alg is not None else "this algorithm"
    for key, value in parameters.items():
        if not isinstance(value, dict) or not any(name in value for name in _SOURCE_KEYS):
            continue
        source = next((value[name] for name in _SOURCE_KEYS if name in value), None)
        unknown = sorted(set(value) - set(_SOURCE_KEYS) - set(_SOURCE_OPTIONS))
        expression = value.get("expression")
        definition = alg.parameterDefinition(key) if alg is not None else None
        kind = _type_of(definition) if definition is not None else ""
        if (unknown or not isinstance(source, str) or not source.strip()
                or not (expression is None or isinstance(expression, str))):
            return plain, selected, tool_error(
                f"{key} of {algorithm} is an object, and the only form it reads is "
                f'{{"source": "<layer name or id>", "selected_only": true, '
                f'"expression": "<QGIS expression>"}}, both options optional. '
                + (f"It does not read {', '.join(unknown)}. " if unknown else "")
                + "Nothing was run.", "INVALID_ARGS")
        plain[key] = source.strip()
        expression = (expression or "").strip()
        only_selected = _truthy(value.get("selected_only"))
        if definition is None or not (only_selected or expression):

            continue
        if kind != "source":
            return plain, selected, tool_error(
                f"{key} of {algorithm} is a {kind or 'non-vector'} input, and only a vector feature "
                f"source reads a selection or an expression (QGIS's 'Selected features only' box). "
                f"Nothing was run.", "INVALID_ARGS", hint="processing_subset_not_vector", parameter=key)
        if any(mark in source for mark in _NOT_A_LAYER_NAME):

            layer = (_by_source_file(list(QgsProject.instance().mapLayers().values()), os.path.expanduser(source))
                     if only_selected else file_layer(source.strip()))
        else:
            layer = resolve_layer(source.strip())
        if layer is None or not hasattr(layer, "selectedFeatureCount"):
            if layer is None and not any(mark in source for mark in _NOT_A_LAYER_NAME):
                return plain, selected, _no_such_layers(alg, key, [source.strip()])
            return plain, selected, tool_error(
                f"{key} names {source.strip()!r}, which is not a vector layer of this project"
                + (", and only a project layer holds a selection." if only_selected
                   else ", nor a vector file on this computer that opens here (a GeoPackage, FlatGeobuf or "
                        "Shapefile of any size, another format up to 32 MB).")
                + " Nothing was run.", "INVALID_ARGS", hint="processing_subset_not_project_layer")
        reference = layer.id() if QgsProject.instance().mapLayer(layer.id()) is not None else layer.source()
        try:
            total = -1 if _is_remote_vector(layer) else int(layer.featureCount())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            total = -1
        count, refused = _subset_count(layer, key, only_selected, expression)
        if refused:
            return plain, selected, refused
        plain[key] = reference
        selected[key] = (reference, count, total, layer.name(), only_selected, expression)
    return plain, selected, None




_INDEXED_FILES = (".gpkg", ".fgb", ".shp")
_READ_THROUGH_MAX_BYTES = 32 * 1024 * 1024


def file_layer(source: str):

    path = os.path.expanduser(source)
    file = path.split("|", 1)[0]

    if "://" in path or is_remote_path(file) or not os.path.isfile(file):
        return None
    if not file.lower().endswith(_INDEXED_FILES) and os.path.getsize(file) > _READ_THROUGH_MAX_BYTES:
        return None
    layer = QgsVectorLayer(path, os.path.splitext(os.path.basename(file))[0], "ogr")
    return layer if layer.isValid() else None




_ASYNC_FEATURES = 1_000


def _subset_count(layer, key: str, only_selected: bool, expression: str) -> tuple[int, dict | None]:

    try:
        selection = int(layer.selectedFeatureCount()) if only_selected else -1
    except (AttributeError, RuntimeError, TypeError, ValueError):
        selection = 0
    if only_selected and selection <= 0:
        return 0, tool_error(
            f"Layer '{layer.name()}' {EMPTY_SELECTION_MARK}, so {key} with selected_only would "
            f"read nothing. Nothing was run.", "INVALID_ARGS", hint="processing_selection_empty")
    if not expression:
        return selection, None
    parsed = QgsExpression(expression)
    if parsed.hasParserError():
        return 0, tool_error(
            f"The expression of {key} does not parse: "
            f"{' '.join(parsed.parserErrorString().split())}. Nothing was run.",
            "INVALID_ARGS", hint="processing_expression_quotes")
    fields = [field.name() for field in layer.fields()]
    missing = sorted(set(parsed.referencedColumns()) - set(fields) - {QgsFeatureRequest.ALL_ATTRIBUTES})
    if missing:

        return 0, tool_error(
            f"The expression of {key} names {', '.join(missing)}, which '{layer.name()}' does not "
            f"have. Nothing was run.", "INVALID_ARGS",
            f"The fields of '{layer.name()}' are {', '.join(fields[:30])}.")
    if _is_remote_vector(layer):

        return -1, None
    candidates = selection if only_selected else layer.featureCount()
    if not 0 <= candidates <= _ASYNC_FEATURES:
        return -1, None
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    request = QgsFeatureRequest(parsed, context)
    if not parsed.needsGeometry():
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))


    if only_selected:
        selected = QgsFeatureRequest().setFilterFids(layer.selectedFeatureIds())
        selected.setFlags(request.flags())
        found = any(request.acceptFeature(feature) for feature in layer.getFeatures(selected))
    else:
        request.setLimit(1)
        found = next(iter(layer.getFeatures(request)), None) is not None
    if not found:
        return 0, tool_error(
            f"No feature of '{layer.name()}'" + (" selected" if only_selected else "")
            + f" matches {expression}, so {key} would read nothing. Nothing was run.",
            "INVALID_ARGS", hint="processing_subset_no_match", layer=layer.name())
    return -1, None


def source_definition(reference: str, only_selected: bool, expression: str):







    definition = QgsProcessingFeatureSourceDefinition(reference, bool(only_selected))
    if not expression:
        return definition
    if hasattr(definition, "filterExpression"):
        definition.filterExpression = expression
        return definition
    layer = QgsProject.instance().mapLayer(reference) or file_layer(reference)
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    request = QgsFeatureRequest(QgsExpression(expression), context)
    if only_selected:
        request.combineFilterExpression("is_selected()")
    return layer.materialize(request)


def _truthy(value) -> bool:
    return value is True or str(value).strip().casefold() in ("true", "1", "yes")


def _unresolved_input_check(alg, parameters: dict) -> dict | None:










    for key, kind in layer_input_types(alg).items():
        items = parameters.get(key)
        if isinstance(items, str):
            if _names_a_layer(items) and resolve_layer(items.strip()) is None:
                return _no_such_layers(alg, key, [items.strip()])
            continue
        if kind not in _LAYER_LIST_TYPES or not isinstance(items, list):
            continue
        names = [_list_entry_name(item).strip() for item in items if _names_a_layer(_list_entry_name(item))]
        found = {name: resolve_layer(name) for name in names}
        missing = [name for name, layer in found.items() if layer is None]
        if missing:
            return _no_such_layers(alg, key, missing)


        broken = [layer.name() for layer in found.values() if not layer.isValid()]
        if broken:
            quoted = ", ".join(repr(name) for name in broken)
            return tool_error(f"{PARAMETER_MARK} {quoted} in {key} cannot be read from its source, so "
                              f"{alg.id() if alg is not None else 'this algorithm'} would refuse the whole "
                              "list. Leave it out or repair its source. Nothing was run.", "INVALID_ARGS")
    return None


def _no_such_layers(alg, key: str, missing: list) -> dict:

    names = [layer.name() for layer in QgsProject.instance().mapLayers().values()][:20]
    quoted = ", ".join(repr(value) for value in missing)
    return {
        "_error": (f"No layer in this project is called {quoted} ({key}), so "
                   f"{alg.id() if alg is not None else 'this algorithm'} has nothing to read."),
        "code": "INVALID_ARGS",
        "layers": names,
        "hint": "processing_layer_not_found",
    }










PARAMETER_MARK = "PARAMETER_INVALID:"


_NUMERIC_TYPES = frozenset({"number", "distance", "area", "volume", "duration", "scale"})
_SKIPPED_TYPES = frozenset({"matrix", "range", "aggregates", "fieldmapping", "tininputlayers",
                            "vectortilewriterlayers", "dxflayers", "meshdatasetgroups",
                            "meshdatasettime", "alignrasterlayers", "rasterdemparameters"})


def _static_enum_repair(alg, parameters: dict) -> list[str]:






    notes = []
    for definition in _definitions(alg):
        name = definition.name()
        value = parameters.get(name)
        if value is None or isinstance(value, bool) or _type_of(definition) != "enum":
            continue
        try:
            if not definition.usesStaticStrings():
                continue
            options = [str(option) for option in definition.options()]
        except (AttributeError, TypeError, RuntimeError):
            continue
        items = list(value) if isinstance(value, (list, tuple)) else [value]
        chosen = []
        for item in items:
            text = str(item).strip()
            if text in options:
                chosen.append(text)
            elif text.lstrip("-").isdigit() and 0 <= int(text) < len(options):
                chosen.append(options[int(text)])
            else:
                chosen.append(next((o for o in options if o.casefold() == text.casefold()), item))
        if chosen != items:
            parameters[name] = chosen if isinstance(value, (list, tuple)) else chosen[0]
            notes.append(f"{name} sent as {parameters[name]!r}: this enum takes its choice's text, "
                         f"and {value!r} named that choice")
    return notes


def _gdal_calc_formula_repair(alg, parameters: dict) -> list[str]:










    import ast

    try:
        if alg is None or alg.id() != "gdal:rastercalculator":
            return []
    except (AttributeError, RuntimeError):
        return []
    formula = parameters.get("FORMULA")
    if not isinstance(formula, str) or not set("<>|&^") & set(formula) or any(c.isspace() for c in formula.strip()) \
            or not hasattr(ast, "unparse"):
        return []
    try:
        spaced = ast.unparse(ast.parse(formula.strip(), mode="eval"))
    except (SyntaxError, ValueError, RecursionError):
        return []
    if " " not in spaced:
        return []
    parameters["FORMULA"] = spaced
    return [f"FORMULA sent as {spaced!r}, the same expression spaced out: QGIS quotes a formula on "
            "gdal_calc's command line only when it holds a space, and on Windows an unquoted < > | & "
            "is a redirect or a pipe"]


_RASTER_CALCULATORS = frozenset({"native:rastercalc", "native:modelerrastercalc", "qgis:rastercalculator"})


def _raster_formula_check(alg, parameters: dict) -> dict | None:






    formula = parameters.get("EXPRESSION")
    try:
        if alg is None or alg.id() not in _RASTER_CALCULATORS or not isinstance(formula, str) or not formula.strip():
            return None
        from qgis.analysis import QgsRasterCalcNode

        def reads(text: str) -> bool:
            node = QgsRasterCalcNode.parseRasterCalcString(text, "")
            return (node[0] if isinstance(node, tuple) else node) is not None

        if reads(formula):
            return None
    except (AttributeError, ImportError, RuntimeError, TypeError):
        return None
    bare = re.sub(r'"[^"]*"', " 1 ", formula)
    unknown, takes = [], []
    for word in dict.fromkeys(re.findall(r"(?<![\w.@])[^\W\d]\w*(?!\w*@)", bare)):
        count = next((n for n in (1, 2, 3) if reads(f"{word}({', '.join('1' * n)})")), 0)
        if count:
            takes.append(f"{word} takes {count}")
        elif not reads(f"1 {word} 1"):
            unknown.append(word)
    unknown += [sign for sign in dict.fromkeys(re.findall(r"[^\w\s().,@]+", bare)) if not reads(f"1 {sign} 1")]
    missing = bare.count("(") - bare.count(")")
    facts = []
    if unknown:
        facts.append(f"it does not know {', '.join(unknown[:8])}")
    if missing:
        facts.append(f"{abs(missing)} {'closing' if missing > 0 else 'opening'} bracket"
                     f"{'s are' if abs(missing) > 1 else ' is'} missing")
    if not facts and takes:
        facts.append(f"number of values: {', '.join(takes)}")
    grammar = (' It reads "layer@band", + - * / ^, = != < > <= >=, AND, OR, abs, min, max, sqrt, ln, log10, '
               "sin, cos, tan, asin, acos, atan and if(condition, then, else)." if unknown or not facts else "")
    return tool_error(f"QGIS's raster calculator cannot read this EXPRESSION{': ' + '; '.join(facts) if facts else ''}."
                      f"{grammar} Nothing was run.", "INVALID_ARGS", hint="raster_formula_unreadable")


def _target_in_other_units(parameters: dict) -> bool:

    value, target = parameters.get("INPUT"), parameters.get("TARGET_CRS")
    layer = QgsProject.instance().mapLayer(value) if isinstance(value, str) else value
    if isinstance(layer, str) or layer is None:
        layer = QgsRasterLayer(value, "", "gdal") if isinstance(value, str) and os.path.isfile(value) else None
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid() or not target:
        return False
    crs = target if isinstance(target, QgsCoordinateReferenceSystem) else QgsCoordinateReferenceSystem(str(target))
    return crs.isValid() and layer.crs().isValid() and crs.mapUnits() != layer.crs().mapUnits()


def _clip_tap_repair(alg, parameters: dict) -> list[str]:










    try:
        if alg is None or alg.id() != "gdal:cliprasterbymasklayer":
            return []
    except (AttributeError, RuntimeError):
        return []

    def on(key):
        value = parameters.get(key)
        return value is True or str(value).strip().lower() in ("true", "1", "yes")

    notes = []
    if on("KEEP_RESOLUTION") and on("SET_RESOLUTION"):
        parameters["KEEP_RESOLUTION"] = False
        notes.append("KEEP_RESOLUTION sent as false: SET_RESOLUTION gives the resolution, and the two each "
                     "write -tr and -tap, which gdalwarp refuses twice")
    if on("KEEP_RESOLUTION") and _target_in_other_units(parameters):
        parameters["KEEP_RESOLUTION"] = False
        notes.append("KEEP_RESOLUTION sent as false: it copies the input's pixel size as a bare number, and "
                     "TARGET_CRS counts in another unit (0.0003 degree would become 0.0003 metre). gdalwarp "
                     "computed the matching pixel size")
    extra = parameters.get("EXTRA")
    if (on("KEEP_RESOLUTION") or on("SET_RESOLUTION")) and isinstance(extra, str) and "-tap" in extra.split():
        kept = " ".join(flag for flag in extra.split() if flag != "-tap")
        parameters["EXTRA"] = kept
        notes.append(f"EXTRA sent as {kept!r}: QGIS already writes -tap with the resolution, and gdalwarp "
                     "refuses it twice")
    return notes




_CUTLINE_MAX_FEATURES = 20000


def _linear_cutline(alg, parameters: dict) -> list[str]:








    from qgis.core import QgsFeature, QgsFeatureRequest, QgsGeometry, QgsVectorFileWriter, QgsWkbTypes

    try:
        if alg is None or alg.id() != "gdal:cliprasterbymasklayer":
            return []
    except (AttributeError, RuntimeError):
        return []
    value = parameters.get("MASK")
    project = QgsProject.instance()
    named = project.mapLayersByName(value) if isinstance(value, str) else []
    layer = (project.mapLayer(value) if isinstance(value, str) else None) or (named[0] if len(named) == 1 else None)
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() \
            or layer.providerType() not in ("ogr", "memory", "spatialite") \
            or "/vsicurl" in layer.source().lower() or "://" in layer.source() \
            or layer.geometryType() != enum_member(QgsWkbTypes, "GeometryType", "PolygonGeometry") \
            or not 0 <= layer.featureCount() <= _CUTLINE_MAX_FEATURES:
        return []

    raw_path = layer.source().split("|", 1)[0].lower()
    if not QgsWkbTypes.isCurvedType(layer.wkbType()) and raw_path.endswith((".shp", ".geojson", ".json", ".fgb")):
        return []
    geom_req = QgsFeatureRequest().setNoAttributes()
    has_curved = QgsWkbTypes.isCurvedType(layer.wkbType()) or any(
        f.hasGeometry() and QgsWkbTypes.isCurvedType(f.geometry().wkbType()) for f in layer.getFeatures(geom_req)
    )
    if not has_curved:
        return []
    features = list(layer.getFeatures(geom_req))
    straight = QgsVectorLayer("MultiPolygon", "cutline", "memory")
    straight.setCrs(layer.crs())
    written = []
    for feature in features:
        if not feature.hasGeometry():
            continue
        geometry = feature.geometry()
        if geometry is None or geometry.isNull() or geometry.isEmpty():
            continue
        if QgsWkbTypes.isCurvedType(geometry.wkbType()):
            abstract = geometry.constGet()
            if abstract is None:
                continue
            geometry = QgsGeometry(abstract.segmentize())
        geometry.convertToMultiType()
        copy = QgsFeature()
        copy.setGeometry(geometry)
        written.append(copy)
    straight.dataProvider().addFeatures(written)
    path = os.path.join(create_managed_temp_dir("cutline"), "cutline.gpkg")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "cutline"
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        straight, path, QgsProject.instance().transformContext(), options)
    if result[0] != enum_member(QgsVectorFileWriter, "WriterError", "NoError") or not os.path.exists(path):
        return []
    parameters["MASK"] = path
    return [f"MASK given to gdalwarp as {layer.name()}'s polygons in straight segments: it holds curved "
            f"polygons ({QgsWkbTypes.displayString(layer.wkbType())}), and gdalwarp clips by Polygon or "
            "MultiPolygon only"]


def _enum_labels_read(definition, value):

    try:
        if definition.usesStaticStrings():
            return value
        labels = [str(option).casefold() for option in definition.options()]
    except (AttributeError, TypeError, RuntimeError):
        return value

    def read(item):

        text = item.strip().casefold() if isinstance(item, str) else "0"
        return labels.index(text) if text in labels and not text.lstrip("-").isdigit() else item

    return [read(item) for item in value] if isinstance(value, (list, tuple)) else read(value)


def _enum_problem(definition, value) -> str:

    try:
        options = [str(option) for option in definition.options()]
    except (AttributeError, TypeError, RuntimeError):
        return ""
    if not options:
        return ""
    try:
        static = bool(definition.usesStaticStrings())
    except (AttributeError, TypeError, RuntimeError):
        static = False
    if static:



        listed = ", ".join(options)
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if item is None or str(item) in options:
                continue
            text = str(item).strip()
            if text.lstrip("-").isdigit() and 0 <= int(text) < len(options):
                return f"is {text}, and this enum takes the option's text, not its index: send '{options[int(text)]}'."
            match = next((option for option in options if option.casefold() == text.casefold()), None)
            if match is not None:
                return f"is '{item}', and this enum takes the text exactly as QGIS spells it: send '{match}'."
            return f"is '{item}', which is not one of its choices. Choices: {listed}"
        return ""
    listed = ", ".join(f"{index}={option}" for index, option in enumerate(options))
    for item in (value if isinstance(value, (list, tuple)) else [value]):
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, str) and not item.strip().lstrip("-").isdigit():
            return f"is '{item}', which is not one of its choices. Choices: {listed}"
        index = as_int(item)
        if index is None:
            continue
        if index < 0 or index >= len(options):
            return f"is {index}, outside its choices. Choices: {listed}"
    return ""


_FIELDS_LISTED = 60


def _field_parent_layer(value):

    if isinstance(value, QgsVectorLayer):
        return value
    source = getattr(value, "source", None)
    if source is not None:
        try:
            value = source.staticValue()
        except (AttributeError, RuntimeError):
            return None
    if not _names_a_layer(value):
        return None
    layer = QgsProject.instance().mapLayer(value.strip()) or resolve_layer(value.strip())
    return layer if isinstance(layer, QgsVectorLayer) else None


def _field_problem(definition, value, parameters: dict) -> str:






    try:
        parent = definition.parentLayerParameterName()
    except (AttributeError, RuntimeError):
        return ""
    layer = _field_parent_layer(parameters.get(parent)) if parent else None
    if layer is None:
        return ""
    try:
        fields = layer.fields()
        names = list(fields.names())
    except RuntimeError:
        return ""
    listed = ", ".join(names[:_FIELDS_LISTED]) + (f" and {len(names) - _FIELDS_LISTED} more"
                                                   if len(names) > _FIELDS_LISTED else "")
    items = value if isinstance(value, (list, tuple)) else [value]
    for item in items:
        if item is None or isinstance(item, bool):
            continue
        text = str(item).strip()
        if not text or fields.lookupField(text) >= 0:
            continue
        if ";" in text and all(fields.lookupField(part.strip()) >= 0 for part in text.split(";") if part.strip()):
            continue
        if isinstance(item, (int, float)) or text.lstrip("-").isdigit():
            return (f"is {text}, a position, and a field parameter takes the field's name: QGIS finds no field "
                    f"named {text} in '{layer.name()}' ({parent}). Its fields: {listed}")
        return f"is '{text}', and '{layer.name()}' ({parent}) has no field of that name. Its fields: {listed}"
    return ""


def field_parameter_problem(alg, parameters: dict) -> str:




    algorithm = alg.id() if alg is not None else "this algorithm"
    for definition in _definitions(alg):
        value = parameters.get(definition.name())
        if value is None or _type_of(definition) != "field":
            continue
        problem = _field_problem(definition, value, parameters)
        if problem:
            return f"{PARAMETER_MARK} {algorithm} parameter '{definition.name()}' {problem}. Nothing was run."
    return ""


def _no_layers(definition, value) -> bool:


    return _type_of(definition) == "multilayer" and isinstance(value, (list, tuple)) and not value





_TABLE, _POINT, _LINE, _POLYGON = "NullGeometry", "PointGeometry", "LineGeometry", "PolygonGeometry"
_DIES_ON_TYPE = {
    "native:angletonearest": (_TABLE,), "native:categorizeusingstyle": (_TABLE,),
    "native:nearestneighbouranalysis": (_TABLE,),
    "native:concavehull": (_LINE, _POLYGON), "native:delaunaytriangulation": (_LINE, _POLYGON),
    "native:rastersampling": (_LINE, _POLYGON), "native:voronoipolygons": (_LINE, _POLYGON),
    "native:transect": (_POINT, _POLYGON), "native:transectfixeddistance": (_POINT, _POLYGON),
    "native:fixgeometryduplicatenodes": (_POINT,), "native:pointstopath": (_LINE, _POLYGON),
}

_DIES_ON_EMPTY = {
    "native:extractwithindistance": "REFERENCE", "native:selectwithindistance": "REFERENCE",
    "native:fixgeometryduplicatenodes": "INPUT", "native:fixgeometrymissingvertex": "INPUT",
    "native:fixgeometrymultipart": "INPUT", "native:converttocurves": "INPUT",
    "native:densifygeometries": "INPUT", "native:densifygeometriesgivenaninterval": "INPUT",
    "native:generatepointspixelcentroidsinsidepolygons": "INPUT_VECTOR", "native:orthogonalize": "INPUT",
    "native:linestopolygons": "INPUT", "qgis:linestopolygons": "INPUT",
}
_NOT_EMPTY = "coalesce(is_empty($geometry), 0) = 0"

_READS_A_PART = ("native:fixgeometryduplicatenodes", "native:fixgeometrymissingvertex")


def _input_layer(value):

    source = getattr(value, "source", None)
    if source is not None and hasattr(source, "staticValue"):
        value = source.staticValue()
    if isinstance(value, str):
        value = (QgsProject.instance().mapLayer(value)
                 or next(iter(QgsProject.instance().mapLayersByName(value)), None) or file_layer(value))
    return value if isinstance(value, QgsVectorLayer) and value.isValid() else None


def _missing_part(layer, parameters: dict) -> str:


    errors = _input_layer(parameters.get("ERRORS"))
    unique = str(parameters.get("UNIQUE_ID") or "id")
    part = str(parameters.get("PART_IDX") or "gc_partidx")
    if errors is None or errors.fields().lookupField(part) < 0 or min(
            errors.fields().lookupField(unique), layer.fields().lookupField(unique)) < 0:
        return ""
    no_shape = QgsFeatureRequest().setSubsetOfAttributes([unique, part], errors.fields())

    def parts_named(rows) -> dict:
        named: dict = {}
        for row in rows:
            number = as_float(row[part])
            if number is not None and number > 0:
                named[str(row[unique])] = max(number, named.get(str(row[unique]), 0))
        return named

    def first_gone(features) -> tuple | None:
        for feature in features:
            number = named.get(str(feature[unique]))
            geometry = feature.geometry()
            if number is None or geometry.isNull() or not geometry.isMultipart():
                continue
            if number >= geometry.constGet().numGeometries():
                return number, feature[unique], geometry.constGet().numGeometries()
        return None

    named = read_rows(errors, no_shape.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry")), parts_named)
    gone = named and read_rows(layer, QgsFeatureRequest().setSubsetOfAttributes([unique], layer.fields()), first_gone)
    if not gone:
        return ""
    return (f"'{errors.name()}' names part {gone[0]:g} of the shape {unique} {gone[1]}, which has {gone[2]} part(s) "
            f"counted from 0. Run the geometry check again on '{layer.name()}' as it is now.")


def wrong_geometry_refusal(alg, parameters: dict) -> str:

    from qgis.core import QgsWkbTypes

    algorithm = alg.id() if alg is not None else ""
    deadly = _DIES_ON_TYPE.get(algorithm, ())
    layer = _input_layer(parameters.get("INPUT")) if deadly or algorithm in _READS_A_PART else None
    if layer is None:
        return ""
    held = f"'{layer.name()}' holds {QgsWkbTypes.displayString(layer.wkbType())}"
    if algorithm in _READS_A_PART:
        gone = _missing_part(layer, parameters)
        if gone:
            return f"{algorithm} would crash QGIS: {gone}"
    if algorithm == "native:transect" and Qgis.QGIS_VERSION_INT < 40400 and QgsWkbTypes.isCurvedType(layer.wkbType()):

        return (f"{algorithm} crashes this QGIS on curves, and {held}: run native:segmentizebymaxangle on it "
                f"first, then {algorithm} on the result.")
    extent = extent_known(layer) if algorithm == "native:nearestneighbouranalysis" else None
    if (extent is not None and extent.isNull() and Qgis.QGIS_VERSION_INT >= 40000
            and layer.isSpatial() and layer.featureCount()):
        return f"{algorithm} crashes this QGIS when no feature has a geometry, and '{layer.name()}' has none."
    if layer.geometryType() not in [enum_member(QgsWkbTypes, "GeometryType", name) for name in deadly]:
        return ""
    if _TABLE in deadly:
        return f"{algorithm} crashes QGIS on a table, and '{layer.name()}' has no geometry."
    if _LINE in deadly:
        return (f"{algorithm} reads points only and crashes QGIS on anything else, and {held}. native:centroids "
                f"gives one point per feature, native:extractvertices one per vertex.")
    if _POLYGON in deadly:
        return f"{algorithm} reads lines only and crashes QGIS on anything else, and {held}."
    return f"{algorithm} crashes QGIS on points, and {held}."




_STEP_ALONG = {"native:densifygeometriesgivenaninterval": "INTERVAL", "native:pointsalonglines": "DISTANCE",
               "native:splitlinesbylength": "LENGTH"}
_CURVE_STEP = {"native:segmentizebymaxangle": ("ANGLE", 0.001), "native:segmentizebymaxdistance": ("DISTANCE", 0.0)}

_MOST_POINTS_PER_LINE, _MOST_POINTS = 20_000_000, 200_000_000
_LINES_MEASURED = 500


def fine_step_refusal(alg, parameters: dict) -> str:

    algorithm = alg.id() if alg is not None else ""
    if algorithm in _CURVE_STEP:
        key, least = _CURVE_STEP[algorithm]
        step = as_float(parameters.get(key))
        if step is None or step > least:
            return ""
        return f"{key} {step:g} would cut each curve into pieces without end: it must be above {least:g}."
    key = _STEP_ALONG.get(algorithm)
    step = as_float(parameters.get(key)) if key else None
    if step is None:
        return ""
    if step <= 0:
        return f"{key} {step:g} never ends on a line: it must be above 0." if algorithm.endswith("bylength") else ""
    layer = _input_layer(parameters.get("INPUT"))
    if layer is None or _is_remote_vector(layer):
        return ""
    lengths = read_rows(layer, QgsFeatureRequest().setNoAttributes().setLimit(_LINES_MEASURED),
                        lambda features: [feature.geometry().length() for feature in features])
    lengths = [length for length in lengths or () if math.isfinite(length)]
    if not lengths:
        return ""
    points = sum(lengths) / len(lengths) * max(len(lengths), layer.featureCount()) / step
    if points <= _MOST_POINTS and max(lengths) / step <= _MOST_POINTS_PER_LINE:
        return ""
    return (f"{key} {step:g} {_units_word(layer.crs())} would write about {points:,.0f} points on '{layer.name()}', "
            "which can fill the memory. The step is in the layer's own units.")


def empty_geometry_note(algorithm: str, parameters: dict) -> list:

    key = _DIES_ON_EMPTY.get(algorithm)
    return [f"rows of {key} whose geometry is empty are left out: QGIS crashes on them"] if key in parameters else []


def without_empty_geometries(algorithm: str, parameters: dict) -> dict:


    key = _DIES_ON_EMPTY.get(algorithm)
    value = parameters.get(key) if key else None

    if value is None or not hasattr(QgsProcessingFeatureSourceDefinition(), "filterExpression"):
        return parameters
    if isinstance(value, QgsProcessingFeatureSourceDefinition):
        definition = QgsProcessingFeatureSourceDefinition(value)
    elif isinstance(value, QgsVectorLayer):
        if QgsProject.instance().mapLayer(value.id()) is None:

            return {**parameters, key: value.materialize(QgsFeatureRequest(QgsExpression(_NOT_EMPTY)))}
        definition = QgsProcessingFeatureSourceDefinition(value.id())
    elif isinstance(value, str):
        definition = QgsProcessingFeatureSourceDefinition(value)
    else:
        return parameters
    given = definition.filterExpression
    definition.filterExpression = f"({given}) and {_NOT_EMPTY}" if given else _NOT_EMPTY
    return {**parameters, key: definition}


def crash_refusal(alg, parameters: dict) -> str:




    gone = _gone_input_check(parameters)
    if gone:
        return str(gone.get("_error") or "")



    overlay = parameters.get("OVERLAY")
    if (isinstance(overlay, QgsProcessingFeatureSourceDefinition)
            and getattr(overlay, "filterExpression", "")
            and alg.id() in ("native:intersection", "native:union")):
        return (f"{alg.id()} cannot safely use a filtered OVERLAY. Extract matching features "
                "with native:extractbyexpression first, then pass the extracted layer as OVERLAY.")
    wrong = wrong_geometry_refusal(alg, parameters)
    if wrong:
        return wrong
    fine = fine_step_refusal(alg, parameters)
    if fine:
        return fine
    empty = [d.name() for d in _definitions(alg)
             if d.name() in parameters and _no_layers(d, parameters[d.name()]) and not _is_optional(d)]
    return f"{', '.join(empty)} lists no layer: {alg.id()} needs at least one." if empty else ""


def _parameter_sanity(alg, parameters: dict) -> dict | None:

    definitions = _definitions(alg)
    if not definitions:
        return None
    by_name = {definition.name(): definition for definition in definitions}
    algorithm = alg.id() if alg is not None else "this algorithm"




    import difflib
    for key in parameters:
        if key in by_name:
            continue
        near = difflib.get_close_matches(str(key), list(by_name), n=1, cutoff=0.75)
        if not near:




            folded = str(key).casefold()
            holders = [name for name in by_name
                       if folded and folded != name.casefold() and folded in name.casefold()]
            near = holders if len(holders) == 1 else []
        if near:
            definition = by_name[near[0]]
            return {
                **tool_error(f"{PARAMETER_MARK} {algorithm} has no parameter '{key}'. Its parameter "
                             f"'{near[0]}' ({_type_of(definition) or 'value'}) is the one this spelling means. "
                             f"Nothing was run.", "INVALID_ARGS"),
                "parameters": [f"{d.name()} ({_type_of(d) or 'value'})" for d in definitions],
            }



    absent = []
    for definition in definitions:
        name = definition.name()
        value = parameters.get(name)
        if name in parameters and value not in (None, "") and not _no_layers(definition, value):
            continue
        if getattr(definition, "isDestination", lambda: False)():
            continue
        try:
            if not _required_input(definition):
                continue
        except Exception as exc:  # noqa: BLE001
            log_debug(f"required parameter check: {name!r} could not say if it is optional: {exc}")
            continue
        absent.append(f"{name} ({_type_of(definition) or 'value'})")
    if absent:
        return {
            **tool_error(f"{PARAMETER_MARK} {algorithm} needs {', '.join(absent)}, and the call gives "
                         f"no value for {'them' if len(absent) > 1 else 'it'}. Nothing was run.", "INVALID_ARGS"),
            "parameters": [f"{d.name()} ({_type_of(d) or 'value'})" for d in definitions],
        }



    for name, value in parameters.items():
        definition = by_name.get(name)
        if definition is None or value is None:
            continue
        kind = _type_of(definition)
        if kind in _SKIPPED_TYPES:
            continue
        if kind == "enum":
            value = parameters[name] = _enum_labels_read(definition, value)
            problem = _enum_problem(definition, value)
            if problem:
                return tool_error(f"{PARAMETER_MARK} {algorithm} parameter '{name}' {problem}. Nothing was run.",
                                  "INVALID_ARGS")
            continue
        if kind == "field":
            problem = _field_problem(definition, value, parameters)
            if problem:
                return tool_error(f"{PARAMETER_MARK} {algorithm} parameter '{name}' {problem}. Nothing was run.",
                                  "INVALID_ARGS")
            continue
        if kind in _NUMERIC_TYPES and isinstance(value, str) and value.strip():
            try:
                float(value.strip())
            except ValueError:
                return tool_error(f"{PARAMETER_MARK} {algorithm} parameter '{name}' is a {kind} and the call "
                                  f"sends the text '{value}'. Nothing was run.",
                                  "INVALID_ARGS", hint="processing_number_units", parameter=str(name))
    return None


def ignored_parameters(alg, parameters: dict) -> list:






    definitions = _definitions(alg)
    if not definitions:
        return []
    names = {definition.name() for definition in definitions}
    return [f"{key} is not a parameter of {alg.id()} and was ignored"
            for key in parameters if key not in names]


def _gone_input_check(parameters: dict) -> dict | None:





    project = QgsProject.instance()
    lookup = None
    for item in parameter_sources(parameters):
        source = getattr(item, "source", None)
        if source is not None and hasattr(source, "staticValue"):
            item = source.staticValue()
        if not isinstance(item, str) or not item:
            layer = item if hasattr(item, "dataProvider") else None
        elif "INTERPOLATION_DATA" in parameters:
            from qgis.core import QgsProcessingContext, QgsProcessingUtils

            if lookup is None:
                lookup = QgsProcessingContext()
                lookup.setProject(project)

            layer = QgsProcessingUtils.mapLayerFromString(item, lookup, False)
        else:
            layer = project.mapLayer(item) or next(iter(project.mapLayersByName(item)), None)
        if layer is not None and source_gone(layer):
            return source_gone_error(layer)
    return None


def _empty_input_check(alg, parameters: dict) -> dict | None:









    for key in ("INPUT", "INPUT_LAYER", "LAYER", "SOURCE", "INPUT_VECTOR"):
        source = parameters.get(key)
        if isinstance(source, str) and any(mark in source for mark in _NOT_A_LAYER_NAME):


            layer = QgsProject.instance().mapLayer(source)
        else:
            layer = resolve_layer(source) if isinstance(source, str) else source
        if layer is None or not hasattr(layer, "featureCount"):
            continue
        if _is_remote_vector(layer):


            continue
        try:
            count = int(layer.featureCount())
        except Exception:  # nosec B112
            continue
        if count != 0:
            return None
        return tool_error(
            f"Layer '{layer.name()}' has no features, so {alg.id() if alg is not None else 'this algorithm'} "
            f"would produce an empty layer.", "INVALID_ARGS", hint="processing_input_empty")
    return None


_ZONAL_ALGORITHMS = frozenset()


def _undeclared_nodata_check(algorithm_id: str, parameters: dict, confirmed: bool) -> dict | None:






    if confirmed or algorithm_id not in tuning.check_algs("zonal_algorithms", _ZONAL_ALGORITHMS):
        return None
    source = parameters.get("INPUT_RASTER")
    layer = source if hasattr(source, "dataProvider") else (resolve_layer(source) if isinstance(source, str) else None)
    if not isinstance(layer, QgsRasterLayer):
        return None
    band = as_int(parameters.get("RASTER_BAND") or 1, 1)
    sentinel = nodata_sentinel(layer, band)
    if sentinel is None:
        return None
    return tool_error(
        f"UNDECLARED_NODATA: '{layer.name()}' band {band} declares no NoData, and its minimum is {sentinel:g}, "
        f"the usual missing-data marker: every statistic would count those cells as {sentinel:g}.",
        "INVALID_ARGS", hint="processing_undeclared_nodata", sentinel=sentinel)







HILLSHADE_PROPERTY = "ai_agent/hillshade_of"


def _hillshade_patterns():


    words = _guards().get("hillshade") or {}

    def alternatives(key: str):
        found = [re.escape(word).replace(r"\ ", "[ _-]?") for word in words.get(key) or ()]
        return "|".join(found)

    algorithm, name = alternatives("algorithm_words"), alternatives("name_words")

    history = re.compile(r"(?:UTC: |TerraLab AI Agent with )([\w.:-]*(?:" + algorithm + r")[\w.:-]*)",
                         re.IGNORECASE)
    return (history if algorithm else None, re.compile(name, re.IGNORECASE) if name else None)


_COMMAND_INPUT = re.compile(r"""['"]INPUT['"]\s*:\s*['"]([^'"]+)['"]""")


def _dem_named(value: str, shade) -> str:

    if not value:
        return ""
    project = QgsProject.instance()
    layer = project.mapLayer(value)
    if layer is None:

        layer = next((other for other in project.mapLayersByName(value)
                      if isinstance(other, QgsRasterLayer) and other.id() != shade.id()), None)
    if layer is None:
        wanted = os.path.normcase(os.path.normpath(value.split("|", 1)[0]))
        layer = next((other for other in project.mapLayers().values()
                      if isinstance(other, QgsRasterLayer) and other.id() != shade.id()
                      and os.path.normcase(os.path.normpath(other.source().split("|", 1)[0])) == wanted), None)
    return layer.name() if layer is not None and layer.id() != shade.id() else ""


def computed_hillshade(layer) -> dict:







    if not isinstance(layer, QgsRasterLayer):
        return {}
    try:
        if layer.customProperty(RELIEF_PROPERTY, ""):
            return {}
        dem_id = str(layer.customProperty(HILLSHADE_PROPERTY, "") or "")
        if dem_id:
            return {"how": "made by create_hillshade", "dem": _dem_named(dem_id, layer)}
        history = " ".join(str(item) for item in layer.metadata().history())
        history_pattern, name_pattern = _hillshade_patterns()
        found = history_pattern.search(history) if history_pattern else None
        if found:
            source = _COMMAND_INPUT.search(history, found.end())
            return {"how": f"made by {found.group(1).rstrip('.')}",
                    "dem": _dem_named(source.group(1), layer) if source else ""}
        if name_pattern and name_pattern.search(layer.name()) and layer.bandCount() == 1:
            if _type_name(layer) == "Byte":
                return {"how": "named a hillshade, one band of 0-255 light values", "dem": ""}
    except Exception:  # noqa: BLE001
        return {}
    return {}


def hillshade_of_hillshade(layer, what: str) -> dict | None:

    found = computed_hillshade(layer)
    if not found:
        return None
    dem = f"'{found['dem']}'" if found["dem"] else "the elevation raster (DEM) it was computed from"
    return tool_error(
        f"HILLSHADE_OF_HILLSHADE: '{layer.name()}' is already a hillshade ({found['how']}): its values "
        f"are light, not heights, so {what} on it would shade the shading. Nothing was changed.",
        "INVALID_ARGS", hint="processing_hillshade_of_hillshade", dem=dem)


def _hillshade_input_check(algorithm_id: str, parameters: dict) -> dict | None:

    if algorithm_id not in tuning.check_algs("terrain_by_cell", _TERRAIN_BY_CELL):
        return None
    source = parameters.get("INPUT")
    layer = source if hasattr(source, "crs") else (resolve_layer(source) if isinstance(source, str) else None)
    return hillshade_of_hillshade(layer, algorithm_id)




SPATIAL_INDEX_MIN_FEATURES = 5000
_SPATIAL_INDEX_ALGORITHMS = frozenset({
    "joinattributesbylocation",
    "joinbylocationsummary",
    "joinbynearest",
    "intersection",
    "clip",
    "clipvectorbypolygon",
    "clipvectorbyextent",
    "difference",
    "symmetricaldifference",
    "union",
    "selectbylocation",
    "extractbylocation",
    "countpointsinpolygon",
    "overlap",
    "calculatevectoroverlaps",
    "lineintersections",
    "splitwithlines",
    "distancetonearesthubpoints",
    "distancetonearesthublinetohub",
    "nearestneighbouranalysis",
    "spatialjoin",
})


def _is_spatial_overlay_algorithm(algorithm_id: str) -> bool:
    short = str(algorithm_id or "").rsplit(":", 1)[-1].strip().lower()
    if not short:
        return False
    if short in _SPATIAL_INDEX_ALGORITHMS:
        return True
    return any(tok in short for tok in ("bylocation", "joinbynearest", "intersection", "overlap"))


def _spatial_index_not_present(layer) -> bool:

    try:
        presence = layer.hasSpatialIndex()
    except Exception:  # noqa: BLE001
        return False
    from qgis.core import QgsFeatureSource

    not_present = []
    for owner, scope, member in (
        (Qgis, "SpatialIndexPresence", "NotPresent"),
        (QgsFeatureSource, "SpatialIndexPresence", "SpatialIndexNotPresent"),
    ):
        val = enum_member(owner, scope, member, None)
        if val is not None:
            not_present.append(val)
    if presence in not_present:
        return True
    name = str(getattr(presence, "name", "") or "")
    return name in ("NotPresent", "SpatialIndexNotPresent")


def spatial_index_preflight(alg, algorithm_id: str, parameters: dict) -> list[str]:






    if not _is_spatial_overlay_algorithm(algorithm_id) or not isinstance(parameters, dict):
        return []
    dest_names = set()
    if alg is not None:
        try:
            dest_names = {
                d.name() for d in alg.parameterDefinitions()
                if getattr(d, "isDestination", lambda: False)()
            }
        except Exception:  # noqa: BLE001
            dest_names = set()
    project = QgsProject.instance()
    notes: list[str] = []
    seen_ids: set[str] = set()
    for key, value in parameters.items():
        if key in dest_names:
            continue
        items = list(value) if isinstance(value, (list, tuple)) else [value]
        for item in items:
            layer = None
            if isinstance(item, QgsVectorLayer):
                layer = item
            elif isinstance(item, str) and item.strip():
                layer = project.mapLayer(item) or resolve_layer(item)
            elif hasattr(item, "source") and isinstance(getattr(item, "source", None), str):
                src_ref = item.source
                layer = project.mapLayer(src_ref) or resolve_layer(src_ref)
            if layer is None or not isinstance(layer, QgsVectorLayer):
                continue
            lid = None
            with contextlib.suppress(Exception):
                lid = str(layer.id() or layer.name() or "")
            if lid is None or lid in seen_ids:
                continue
            seen_ids.add(lid)
            count = 0
            with contextlib.suppress(Exception):
                provider = str(layer.providerType() or "").lower()
                if provider == "memory" or _is_remote_vector(layer):
                    continue
                src = str(layer.source() or "").split("|", 1)[0]
                if src and is_remote_path(src):
                    continue
                count = int(layer.featureCount())
            if count < SPATIAL_INDEX_MIN_FEATURES:
                continue
            if not _spatial_index_not_present(layer):
                continue
            notes.append(
                f"Input '{layer.name()}' ({count:,} features) has no spatial index; "
                "run 'native:createspatialindex' on it to speed up spatial overlays and joins."
            )
    return notes
