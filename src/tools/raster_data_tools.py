# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import collections
import math
import os
import re
import threading
import uuid

from qgis.core import (
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsFeatureRequest,
    QgsFeedback,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRaster,
    QgsRasterLayer,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import background, net, output_paths, security
from ..core.background import run_on_main_thread
from ..core.file_opens import create_writer
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ._compat import QVAR_DOUBLE, QVAR_LONGLONG
from ._layers import resolve_layer


def register_raster_data_tools(registry: ToolRegistry) -> None:
    registry.register(Tool(
        name="set_raster_nodata",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Set NoData on {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "band": {"type": "integer", "minimum": 1},
                "value": {"type": "number"},
            },
            "required": ["layer_name", "value"],
            "additionalProperties": False,
        },
        handler=_set_raster_nodata,
    ))
    registry.register(Tool(
        name="sample_rasters_at_points",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Sample several rasters at points"),
        input_schema={
            "type": "object",
            "properties": {
                "point_layer": {"type": "string"},
                "raster_layers": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 32},
                "output_name": {"type": "string"},
                "field_prefix": {"type": "string"},
            },
            "required": ["point_layer", "raster_layers"],
            "additionalProperties": False,
        },
        background=_samples_off_main,
        handler=_sample_rasters_at_points,
    ))


def _set_raster_nodata(args: dict) -> dict:
    layer = resolve_layer(str(args.get("layer_name") or ""))
    if layer is None:
        return tool_error(f"Layer {args.get('layer_name')!r} was not found.", "LAYER_NOT_FOUND")
    if not isinstance(layer, QgsRasterLayer):
        return tool_error("set_raster_nodata needs a raster layer.", "INVALID_ARGS")
    try:
        band = int(args.get("band") or 1)
        value = float(args["value"])
    except (KeyError, TypeError, ValueError):
        return tool_error("value must be a finite number and band must be a positive integer.", "INVALID_ARGS")
    if not math.isfinite(value):
        return tool_error("value must be finite.", "INVALID_ARGS")
    if band < 1 or band > layer.bandCount():
        return tool_error(f"Band {band} is outside 1..{layer.bandCount()}.", "INVALID_ARGS")
    provider = layer.dataProvider()
    setter = getattr(provider, "setNoDataValue", None)
    if setter is None:
        return tool_error("This raster provider cannot persist a NoData value.", "UNSUPPORTED",
                          hint="raster_nodata_unsupported")
    try:
        changed = setter(band, value)
    except Exception as exc:  # noqa: BLE001
        return tool_error(f"QGIS could not set NoData on band {band}: {exc}", "WRITE_FAILED")
    if changed is False:
        return tool_error("The raster provider refused the NoData value.", "WRITE_FAILED",
                          hint="raster_nodata_refused")
    layer.triggerRepaint()
    declared = provider.sourceNoDataValue(band) if provider.sourceHasNoDataValue(band) else None
    return {"layer_name": layer.name(), "layer_id": layer.id(), "band": band,
            "nodata": declared if declared is not None else value, "persisted": True}


def _field_name(name: str, used: set[str], prefix: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", f"{prefix}{name}").strip("_").lower() or "raster_value"
    if base[0].isdigit():
        base = f"r_{base}"
    base = base[:63]
    candidate = base
    index = 2
    while candidate.casefold() in used:
        suffix = f"_{index}"
        candidate = f"{base[:63-len(suffix)]}{suffix}"
        index += 1
    used.add(candidate.casefold())
    return candidate


def _sample_inputs(args: dict):

    from ..core import layer_order
    from ..core.qt_compat import enum_member

    points = resolve_layer(str(args.get("point_layer") or ""))
    if points is None:
        return tool_error(f"Layer {args.get('point_layer')!r} was not found.", "LAYER_NOT_FOUND")
    point_geom = enum_member(QgsWkbTypes, "GeometryType", "PointGeometry")
    if not isinstance(points, QgsVectorLayer) or points.geometryType() != point_geom:
        return tool_error("point_layer must be a point vector layer.", "INVALID_ARGS")
    if not points.isValid() or layer_order.source_gone(points):
        return tool_error(f"Layer {points.name()!r} has no readable data source.", "INVALID_ARGS",
                          hint="layer_source_gone", layer=points.name())
    names = args.get("raster_layers")
    if not isinstance(names, list) or not names:
        return tool_error("raster_layers must contain at least one raster layer.", "INVALID_ARGS")
    rasters = []
    for requested in names:
        layer = resolve_layer(str(requested or ""))
        if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
            return tool_error(f"{requested!r} is not a valid loaded raster layer.", "INVALID_ARGS")
        rasters.append(layer)
    return points, rasters, str(args.get("output_name") or f"{points.name()} raster samples")[:120]


def _output_fields(points, rasters, prefix: str, reserved=()) -> tuple:


    fields = QgsFields()
    fields.append(QgsField("source_fid", QVAR_LONGLONG))
    used = {"source_fid", *reserved}
    for source_field in points.fields():
        fields.append(QgsField(_field_name(source_field.name(), used, ""), source_field.type(),
                               source_field.typeName(), source_field.length(), source_field.precision(),
                               source_field.comment()))
    names = []
    for raster in rasters:
        name = _field_name(raster.name(), used, prefix)
        fields.append(QgsField(name, QVAR_DOUBLE))
        names.append(name)
    return fields, names


def _transforms(points, rasters) -> list:

    return [QgsCoordinateTransform(points.crs(), raster.crs(), QgsProject.instance())
            if points.crs() != raster.crs() else None for raster in rasters]


def _sample_answer(points, rasters, fields: list, count: int, nulls: list, method: str) -> dict:
    return {
        "source_layer": points.name() if points is not None else "",
        "rasters": [r.name() for r in rasters],
        "fields": fields,
        "sampled_features": count,



        "null_samples": dict(zip(fields, nulls)),
        "method": method,
        "native_algorithm_note": "native:rastersampling handles one raster per call; this folded tool "
                                 "samples all requested rasters in one call.",
    }


def _samples_off_main(args: dict) -> bool:




    from ..core.snapshot_features import expression_fields

    found = _sample_inputs(args or {})
    return (isinstance(found, tuple) and not expression_fields(found[0].fields())
            and all(r.providerType() == "gdal" for r in found[1]))


def _sample_rasters_at_points(args: dict) -> dict:
    if background.on_main_thread():
        return _sample_on_main(args)
    state: dict = {}
    plan = run_on_main_thread(_sample_plan, args, state, timeout=30)
    if "_error" in plan or "error" in plan:
        return plan
    if plan.get("on_main"):
        return run_on_main_thread(_sample_on_main, args, timeout=300)
    cancelled = net.current_cancel_check()
    counts = {"written": 0, "nulls": [0] * len(plan["rasters"]), "unreadable": ""}
    halted, over, failure = threading.Event(), threading.Event(), []

    def reader(source, request, feedback):
        try:
            with background.on_any_failure(failure.append):
                _sample_and_write(source, request, plan, counts, halted)
        finally:
            over.set()

    background.start_kept_thread(reader, state.pop("source"), state.pop("request"), state["feedback"],
                                 name="sample_rasters_at_points read")
    if background.stop_came_first(over, cancelled):
        halted.set()
        state["feedback"].cancel()
        return tool_error("Stopped before the samples were written.", "CANCELLED")
    if failure:
        raise failure[0]
    if counts["unreadable"]:

        return run_on_main_thread(_sample_on_main, args, timeout=300)
    return run_on_main_thread(_sample_finish, plan, counts, timeout=60)


def _sample_plan(args: dict, state: dict) -> dict:

    found = _sample_inputs(args)
    if not isinstance(found, tuple):
        return found
    points, rasters, output_name = found
    from ..core.snapshot_features import expression_fields
    if expression_fields(points.fields()):
        return {"on_main": True}
    fields, names = _output_fields(points, rasters, str(args.get("field_prefix") or ""), reserved={"fid", "geom"})
    sources = []
    for raster in rasters:
        provider = raster.dataProvider()
        sources.append({
            "source": str(raster.source() or ""),
            "use_nodata": bool(provider.sourceHasNoDataValue(1) and provider.useSourceNoDataValue(1)),
            "nodata": float(provider.sourceNoDataValue(1)) if provider.sourceHasNoDataValue(1) else None,
            "user_nodata": [(float(r.min()), float(r.max())) for r in provider.userNoDataValues(1)]})
    folder = create_managed_temp_dir("raster-samples")
    stem = output_paths.safe_file_name(output_name, "samples").replace(" ", "_")[:80]
    path = os.path.join(folder, f"{stem}.gpkg")
    if not security.fits_path(path):
        path = os.path.join(folder, f"samples-{uuid.uuid4().hex[:8]}.gpkg")
    request = QgsFeatureRequest()
    feedback = background.prime(QgsFeedback())
    if hasattr(request, "setFeedback"):
        request.setFeedback(feedback)
    from .layer_lookup import safe_feature_source
    source, src_err = safe_feature_source(points)
    if src_err:
        return src_err
    state.update(source=source, request=request, feedback=feedback)
    return {"points_id": points.id(), "raster_ids": [r.id() for r in rasters], "rasters": sources,
            "transforms": _transforms(points, rasters), "fields": fields, "names": names,
            "output_name": output_name, "path": path,
            "wkb_type": QgsWkbTypes.singleType(points.wkbType()), "source_wkb_type": points.wkbType(),
            "crs": points.crs(),
            "transform_context": QgsProject.instance().transformContext()}




_SAMPLE_CACHE_MAX_PIXELS = 256 * 1024
_SAMPLE_CACHE_MAX_BLOCKS = 16
_SAMPLE_WRITE_BATCH = 2000


class _BlockSampler:








    def __init__(self, grid: tuple, band, spec: dict):
        self._origin_x, self._width_x, self._origin_y, self._height_y, self._cols, self._rows = grid
        self._grid = grid
        self._band = band
        self._use_nodata = bool(spec["use_nodata"]) and spec["nodata"] is not None
        self._nodata = spec["nodata"]
        self._user_nodata = tuple(spec["user_nodata"])
        scale = band.GetScale()
        offset = band.GetOffset()
        self._scale = scale if scale is not None else 1.0
        self._offset = offset or 0.0
        self._has_scale_offset = (scale not in (None, 1.0)) or (offset not in (None, 0.0))
        self._spec = {**spec, "scale": scale, "offset": offset}
        bw, bh = band.GetBlockSize()
        self._bw = max(1, int(bw or 0))
        self._bh = max(1, int(bh or 0))
        self._cache_blocks = (self._bw * self._bh) <= _SAMPLE_CACHE_MAX_PIXELS
        self._blocks: collections.OrderedDict[tuple[int, int], tuple[memoryview, int]] = collections.OrderedDict()

    def sample(self, x: float, y: float, fallback):
        col = int(math.floor((x - self._origin_x) / self._width_x))
        row = int(math.floor((y - self._origin_y) / self._height_y))
        if not (0 <= col < self._cols and 0 <= row < self._rows):
            return False
        if not self._cache_blocks:
            return fallback(self._grid, self._band, x, y, self._spec)
        bx, lx = divmod(col, self._bw)
        by, ly = divmod(row, self._bh)
        key = (bx, by)
        entry = self._blocks.get(key)
        if entry is None:
            xoff, yoff = bx * self._bw, by * self._bh
            rw = min(self._bw, self._cols - xoff)
            rh = min(self._bh, self._rows - yoff)
            buf = self._band.ReadRaster(xoff, yoff, rw, rh, buf_type=7)
            if not buf:
                return None
            view = memoryview(buf).cast("d")
            entry = (view, rw)
            self._blocks[key] = entry
            if len(self._blocks) > _SAMPLE_CACHE_MAX_BLOCKS:
                self._blocks.popitem(last=False)
        else:
            self._blocks.move_to_end(key)
        raw = entry[0][ly * entry[1] + lx]
        if raw != raw or (self._use_nodata and raw == self._nodata):
            return False
        if self._user_nodata:
            for low, high in self._user_nodata:
                if low <= raw <= high:
                    return False
        if self._has_scale_offset:
            raw = raw * self._scale + self._offset
        return raw


def _sample_and_write(source, request, plan: dict, counts: dict, halted) -> None:



    from osgeo import gdal

    from .query_tools import pixel_grid, pixel_value

    datasets, samplers = [], []
    for spec in plan["rasters"]:
        try:
            dataset = gdal.OpenEx(spec["source"], gdal.OF_RASTER | gdal.OF_READONLY)
        except RuntimeError:
            dataset = None
        grid = pixel_grid(dataset) if dataset is not None else None
        if grid is None:
            counts["unreadable"] = spec["source"]
            return
        datasets.append(dataset)
        samplers.append(_BlockSampler(grid, dataset.GetRasterBand(1), spec))
    transforms = [QgsCoordinateTransform(t) if t is not None else None for t in plan["transforms"]]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "samples"
    options.fileEncoding = "UTF-8"
    fields = plan["fields"]
    writer = create_writer(plan["path"], fields, plan["wkb_type"], plan["crs"],
                           plan["transform_context"], options)
    if writer.hasError() != enum_member(QgsVectorFileWriter, "WriterError", "NoError"):
        message = writer.errorMessage()
        del writer
        raise OSError(message or "the GeoPackage could not be created")
    nulls = counts["nulls"]
    features = source.getFeatures(request)
    is_halted = halted.is_set
    is_multi = QgsWkbTypes.isMultiType(plan["source_wkb_type"])
    batch: list = []
    written = 0
    try:
        for index, feature in enumerate(features, 1):
            if (index & 255) == 0 and is_halted():
                return
            geometry = feature.geometry()
            if geometry is None or geometry.isEmpty():
                continue
            fid = feature.id()
            attributes = feature.attributes()
            parts = ((geometry.asPoint(), geometry),) if not is_multi else (
                (QgsPointXY(v), QgsGeometry(v.clone())) for v in geometry.vertices()
            )
            for point, out_geom in parts:
                values = [fid, *attributes]
                for position, sampler in enumerate(samplers):
                    value = None
                    try:
                        transform = transforms[position]
                        moved = transform.transform(point) if transform else point
                        value = sampler.sample(moved.x(), moved.y(), pixel_value)
                    except QgsCsException:
                        pass
                    if value is None or value is False:
                        nulls[position] += 1
                        value = None
                    values.append(value)
                out_feature = QgsFeature(fields)
                out_feature.setGeometry(out_geom)
                out_feature.setAttributes(values)
                batch.append(out_feature)
            if len(batch) >= _SAMPLE_WRITE_BATCH:
                if not writer.addFeatures(batch):
                    raise OSError(writer.errorMessage() or f"points near {fid} could not be written")
                written += len(batch)
                batch.clear()
            background.breathe(index)
        if batch and not is_halted():
            if not writer.addFeatures(batch):
                raise OSError(writer.errorMessage() or "final sample batch could not be written")
            written += len(batch)
            batch.clear()
    finally:
        counts["written"] = written
        features.close()
        del writer
        samplers.clear()
        datasets.clear()


def _sample_finish(plan: dict, counts: dict) -> dict:

    layer = QgsVectorLayer(f"{plan['path']}|layername=samples", plan["output_name"], "ogr")
    if not layer.isValid():
        return tool_error(f"The samples were written to {plan['path']} but QGIS cannot open it.",
                          "EXECUTION_FAILED")
    if not background.still_awaited():
        return tool_error("Stopped before the samples were added.", "CANCELLED")
    QgsProject.instance().addMapLayer(layer)
    project = QgsProject.instance()
    points = project.mapLayer(plan["points_id"])
    rasters = [project.mapLayer(i) for i in plan["raster_ids"]]
    answer = _sample_answer(points, [r for r in rasters if r is not None], plan["names"], counts["written"],
                            counts["nulls"], "gdal_read")
    return {"layer_name": layer.name(), "layer_id": layer.id(), "path": plan["path"], **answer}


def _sample_on_main(args: dict) -> dict:

    found = _sample_inputs(args)
    if not isinstance(found, tuple):
        return found
    points, rasters, output_name = found
    point_type = QgsWkbTypes.displayString(QgsWkbTypes.singleType(points.wkbType()))
    output = QgsVectorLayer(point_type, output_name, "memory")
    output.setCrs(points.crs())
    if not output.isValid():
        return tool_error("QGIS could not create the point output layer.", "WRITE_FAILED")
    out_fields, fields = _output_fields(points, rasters, str(args.get("field_prefix") or ""))
    output.dataProvider().addAttributes(out_fields.toList())
    output.updateFields()
    transforms = _transforms(points, rasters)
    features = []
    nulls = [0] * len(rasters)
    value_format = enum_member(QgsRaster, "IdentifyFormat", "IdentifyFormatValue")
    output_fields = output.fields()
    providers = [raster.dataProvider() for raster in rasters]
    for feature in points.getFeatures():
        geometry = feature.geometry()
        if geometry is None or geometry.isEmpty():
            continue
        fid = feature.id()
        attributes = feature.attributes()
        for vertex in geometry.vertices():
            point = QgsPointXY(vertex)
            values = [fid, *attributes]
            for position, provider in enumerate(providers):
                sample_point = point
                transform = transforms[position]
                if transform is not None:
                    try:
                        sample_point = transform.transform(point)
                    except QgsCsException:
                        sample_point = None
                result = None if sample_point is None else provider.identify(sample_point, value_format)
                identified = result.results() if result is not None and result.isValid() else {}
                value = identified.get(1)
                try:
                    value = float(value) if value is not None else None
                except (TypeError, ValueError):
                    value = None
                if value is None or math.isnan(value):
                    nulls[position] += 1
                values.append(value)
            out_feature = QgsFeature(output_fields)
            out_feature.setGeometry(QgsGeometry(vertex.clone()))
            out_feature.setAttributes(values)
            features.append(out_feature)
    output.dataProvider().addFeatures(features)
    if not background.still_awaited():
        return tool_error("The call was given up before its layer was added.", "CANCELLED")
    QgsProject.instance().addMapLayer(output)
    return {"layer_name": output.name(), "layer_id": output.id(),
            **_sample_answer(points, rasters, fields, len(features), nulls, "provider_identify")}


__all__ = ["register_raster_data_tools"]
