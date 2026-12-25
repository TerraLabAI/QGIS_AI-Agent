# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later































from __future__ import annotations

import os

from qgis.core import (
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsProject,
    QgsVectorLayer,
)

from ..core import ground, invariants, tuning
from ..core.bounded_read import read_rows
from ..core.feature_requests import feature_request
from ..core.geometry_budget import VertexBudget
from ..core.layer_order import extent_known, slow_first_rows, source_gone
from ._layers import _source_key, loaded_feature_count, resolve_layer
from .processing_crs_checks import _TERRAIN_BY_CELL, is_metric


_PRIMARY_INPUTS = ("INPUT", "INPUT_LAYER", "LAYER", "SOURCE", "INPUT_VECTOR")



_GEOMETRY_SAMPLE = 1000
_CONNECTION_WAIT_MS = 1000



_KEY_SAMPLE = 5

_FILLED_SAMPLE = 1000
_FILLED_COLUMNS = 6




JOIN_WARN_RATIO = 0.8


class _Coded(str):









    finding: dict

    def __new__(cls, text: str, code: str, **facts):
        made = super().__new__(cls, text)
        made.finding = {"code": code, **facts}
        return made



_JOIN_ALGORITHMS = frozenset()


_OVERLAY_ALGORITHMS = frozenset()


def _parameter_names(section: str) -> tuple:

    return tuple((tuning.service_doc("processing_rules") or {}).get(section) or ())



_REDUCES_ROWS = frozenset()
_PRESERVES_ROWS = frozenset()



_NEVER_GROWS = frozenset()




_FIELD_TO_A_COPY = frozenset()









_RASTER_PRESERVES = frozenset()


_RASTER_MASKED = frozenset()


_RASTER_SAMPLE_PIXELS = 250_000


_PIXEL_SIZE_TOLERANCE = 0.01












def _algs(key: str, shipped: frozenset) -> frozenset:
    return tuning.check_algs(key, shipped)


def _selection_source(value) -> str | None:


    if not getattr(value, "selectedFeaturesOnly", False) or getattr(value, "filterExpression", ""):
        return None
    source = getattr(value, "source", None)
    try:
        return str(source.staticValue())
    except (AttributeError, RuntimeError, TypeError):
        return None


def _layer_of(value):


    if value is None:
        return None
    if hasattr(value, "crs") and hasattr(value, "extent"):
        return value
    selected_from = _selection_source(value)
    if selected_from is not None:
        return QgsProject.instance().mapLayer(selected_from)
    if isinstance(value, str):
        try:
            if "/" in value or "\\" in value or "|" in value:
                return _layer_reading(value)
            return resolve_layer(value)
        except Exception:  # nosec B110
            return None
    return None


def _layer_reading(path: str):







    wanted = _source_key(path)
    matches = [layer for layer in QgsProject.instance().mapLayers().values()
               if _source_key(layer.source()) == wanted]
    return matches[0] if len(matches) == 1 else None


def _input_layer(parameters: dict):

    for key in _PRIMARY_INPUTS:
        layer = _layer_of(parameters.get(key))
        if layer is not None:
            return layer
    return None


def _features_read(parameters: dict, layer) -> int | None:


    for key in _PRIMARY_INPUTS:
        value = parameters.get(key)
        if value is None:
            continue
        if _selection_source(value) is not None:
            try:
                return int(layer.selectedFeatureCount())
            except (AttributeError, RuntimeError, TypeError, ValueError):
                return None
        break
    return _feature_count(layer)


def _overlay_layer(parameters: dict):

    for key in _parameter_names("overlay_parameters"):
        layer = _layer_of(parameters.get(key))
        if layer is not None:
            return layer
    return None


def _feature_count(layer) -> int | None:





    try:
        count = int(layer.featureCount())
    except Exception:
        return None


    return None if count < 0 else loaded_feature_count(layer, count)


def _primary_output(outputs: dict) -> tuple[str, dict] | tuple[None, None]:

    if not isinstance(outputs, dict):
        return None, None
    entry = outputs.get("OUTPUT")

    if isinstance(entry, dict) and ("layer_id" in entry or "path" in entry):
        return "OUTPUT", entry
    layers = [(key, value) for key, value in outputs.items()
              if isinstance(value, dict) and "layer_id" in value]
    if len(layers) == 1:
        return layers[0]
    return None, None


def _output_layer(entry: dict):
    if not isinstance(entry, dict):
        return None
    layer_id = entry.get("layer_id")
    if not layer_id:
        return None
    try:
        return QgsProject.instance().mapLayer(layer_id)
    except Exception:
        return None


def _count_output(value) -> int | None:

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        for key in ("value", "feature_count"):
            inner = _count_output(value.get(key))
            if inner is not None:
                return inner
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _key_sample(layer, field_name) -> list[str]:












    if layer is None or not isinstance(field_name, str) or not field_name:
        return []
    try:
        index = layer.fields().indexOf(field_name)
        if index < 0:
            return []
        values = layer.uniqueValues(index, limit=_KEY_SAMPLE)
    except Exception:
        return []
    return sorted(str(value) for value in list(values)[:_KEY_SAMPLE])


def _pop_ahead(kind: str, layer) -> dict | None:
    if layer is None:
        return None
    found = _READ_AHEAD.pop((kind, layer.id()), None)
    if found is not None:
        return found
    try:
        src = str(layer.source() or "")
    except Exception:  # noqa: BLE001
        return None
    return _READ_AHEAD.pop((kind, _source_key(src)), None) if src else None


def _joined_columns_filled(input_layer, output_layer) -> dict:






    if input_layer is None or not isinstance(output_layer, QgsVectorLayer):
        return {}
    ahead = _pop_ahead("filled", output_layer)
    if ahead is not None:
        return ahead
    try:
        had = set(input_layer.fields().names())

        keys = set(output_layer.primaryKeyAttributes())
        added = [field.name() for index, field in enumerate(output_layer.fields())
                 if field.name() not in had and index not in keys][:_FILLED_COLUMNS]
        if not added:
            return {}
        request = feature_request(attributes=added, geometry=False, limit=_FILLED_SAMPLE,
                                  fields=output_layer.fields())
        with_value = dict.fromkeys(added, 0)
        read = 0
        for feature in output_layer.getFeatures(request):
            read += 1
            for name in added:
                value = feature[name]
                if value is not None and not (hasattr(value, "isNull") and value.isNull()):
                    with_value[name] += 1
    except Exception:  # noqa: BLE001
        return {}
    return {"rows_read": read, "joined_columns_with_value": with_value} if read else {}


def _join_checks(algorithm_id: str, parameters: dict, outputs: dict,
                 input_layer, output_layer) -> tuple[dict | None, list[str]]:

    if algorithm_id not in _algs("join_algorithms", _JOIN_ALGORITHMS):
        return None, []
    matched = _count_output((outputs or {}).get("JOINED_COUNT"))
    unmatched = _count_output((outputs or {}).get("UNJOINABLE_COUNT"))
    features_in = _feature_count(input_layer) if input_layer is not None else None
    if matched is None and unmatched is not None and features_in is not None:
        matched = max(0, features_in - unmatched)
    if unmatched is None and matched is not None and features_in is not None:
        unmatched = max(0, features_in - matched)
    if matched is None and unmatched is None:


        features_out = _feature_count(output_layer) if output_layer is not None else None
        if features_in is None or features_out is None:
            return None, []
        matched, unmatched = min(features_out, features_in), max(0, features_in - features_out)

    report: dict = {"matched": matched, "unmatched": unmatched}
    total = (matched or 0) + (unmatched or 0)
    ratio = (matched / total) if total else None
    if ratio is not None:
        report["match_ratio"] = round(ratio, 4)
    report.update(_joined_columns_filled(input_layer, output_layer))

    warnings: list[str] = []
    if total and ratio is not None and ratio < tuning.threshold("join_warn_ratio", JOIN_WARN_RATIO, 0.5, 0.99):
        join_layer = _layer_of(parameters.get("INPUT_2") or parameters.get("JOIN"))
        left_field = parameters.get("FIELD") or parameters.get("FIELD_1")
        right_field = parameters.get("FIELD_2")
        left = _key_sample(input_layer, left_field)
        right = _key_sample(join_layer, right_field)
        if left:
            report["input_key_sample"] = left
        if right:
            report["join_key_sample"] = right
        detail = ""
        if left and right:
            detail = (f" The keys do not look alike: {left_field} holds {', '.join(left)}"
                      f" and {right_field} holds {', '.join(right)}.")
        warnings.append(_Coded(
            f"the join matched {matched} of {total} rows ({ratio:.0%}).{detail}",
            "join_low_match", matched=matched, total=total, ratio=ratio, variant="keys" if detail else "",
            input_field=left_field, join_field=right_field, input_keys=left, join_keys=right))
    return report, warnings


def _extent_intersects(input_layer, overlay_layer) -> bool | None:





    if input_layer is None or overlay_layer is None:
        return None
    try:
        first = extent_known(input_layer)
        second = extent_known(overlay_layer)
        if first is None or second is None or first.isEmpty() or second.isEmpty():
            return None
        source_crs, target_crs = overlay_layer.crs(), input_layer.crs()
        if source_crs.isValid() and target_crs.isValid() and source_crs != target_crs:
            transform = QgsCoordinateTransform(source_crs, target_crs, QgsProject.instance())
            second = transform.transformBoundingBox(second)
        return bool(first.intersects(second))
    except Exception:
        return None





_MASK_COVERED_WARN_PCT = 90.0


def _mask_covered_pct(input_layer, mask_layer) -> float | None:




    if input_layer is None or mask_layer is None:
        return None
    try:
        raster, mask = extent_known(input_layer), extent_known(mask_layer)
        if raster is None or mask is None or raster.isEmpty() or mask.isEmpty():
            return None
        source_crs, target_crs = mask_layer.crs(), input_layer.crs()
        if source_crs.isValid() and target_crs.isValid() and source_crs != target_crs:
            mask = QgsCoordinateTransform(source_crs, target_crs, QgsProject.instance()).transformBoundingBox(mask)
        area = mask.width() * mask.height()
        if area <= 0:
            return None
        shared = raster.intersect(mask)
        covered = 0.0 if shared.isEmpty() else shared.width() * shared.height()
        return round(100.0 * covered / area, 1)
    except Exception:  # nosec B110
        return None






_READ_AHEAD: dict = {}
_READ_AHEAD_KEPT = 64


def joined_input_fields(algorithm_id: str, parameters: dict) -> list | None:


    if str(algorithm_id or "").lower() not in _algs("join_algorithms", _JOIN_ALGORITHMS):
        return None
    layer = _input_layer(parameters if isinstance(parameters, dict) else {})
    return list(layer.fields().names()) if layer is not None else None





_CALC_INPUTS = ("INPUT_A", "INPUT_B", "INPUT_C", "INPUT_D", "INPUT_E", "INPUT_F")
_CALC_GRID = 256


_CALC_MAX_INPUTS = 4
_CALC_SKIP_EXTS = (".vrt", ".xml", ".ovr")


def _plain_local_raster(path: str) -> bool:
    text = str(path or "").strip()
    if not text or "://" in text or text.lower().startswith("/vsi"):
        return False
    if text.lstrip().startswith(("\\\\", "//")):
        return False
    if os.path.splitext(text)[1].lower() in _CALC_SKIP_EXTS:
        return False
    try:
        return os.path.isfile(text)
    except (OSError, ValueError):
        return False


def calculator_inputs(algorithm_id: str, parameters: dict) -> list | None:


    if str(algorithm_id or "").lower() != "gdal:rastercalculator" or not isinstance(parameters, dict):
        return None
    if "hidenodata" in str(parameters.get("EXTRA") or "").lower():
        return None
    inputs = []
    for key in _CALC_INPUTS:
        value = parameters.get(key)
        if value in (None, ""):
            continue
        layer = _layer_of(value)
        path = str(layer.source()) if layer is not None else str(value)
        if not _plain_local_raster(path):
            return None
        try:
            band = int(parameters.get("BAND_" + key[-1]) or 1)
        except (TypeError, ValueError):
            band = 1
        inputs.append((path, band))
    return inputs if 2 <= len(inputs) <= _CALC_MAX_INPUTS else None


def _calc_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path).split("|", 1)[0]))


def read_raster_ahead(path: str, inputs: list) -> None:







    if not inputs or len(inputs) > _CALC_MAX_INPUTS or not _plain_local_raster(path):
        return
    if not all(_plain_local_raster(source) for source, _band in inputs):
        return
    out = None
    try:
        from osgeo import gdal

        out = gdal.OpenEx(path, gdal.OF_RASTER | gdal.OF_READONLY)
        if out is None:
            return
        out_driver = out.GetDriver()
        if out_driver is not None and out_driver.ShortName == "VRT":
            return
        gt = out.GetGeoTransform(can_return_null=True)
        if gt is None or gt[2] or gt[4]:
            return
        width, height = out.RasterXSize, out.RasterYSize
        if width <= 0 or height <= 0:
            return
        bounds = (gt[0], gt[3] + gt[5] * height, gt[0] + gt[1] * width, gt[3])
        wkt = out.GetProjection()
        out = None
        step = max(1, max(width, height) // _CALC_GRID)
        size = (max(1, width // step), max(1, height // step))

        def covered(source: str, band: int):
            probe = single = warped = None
            try:
                probe = gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY)
                if probe is None:
                    return None
                driver = probe.GetDriver()
                if driver is not None and driver.ShortName == "VRT":
                    return None
                if band < 1 or band > probe.RasterCount:
                    return None
                probe = None
                single = gdal.Translate("", source, format="VRT", bandList=[band])
                if single is None:
                    return None
                warped = gdal.Warp("", single, format="MEM", outputBounds=bounds, width=size[0], height=size[1],
                                   dstSRS=wkt or None, resampleAlg="near", dstAlpha=True)
                if warped is None or warped.RasterCount < 1:
                    return None
                arr = warped.GetRasterBand(warped.RasterCount).ReadAsArray()
                return None if arr is None else (arr > 0)
            finally:
                warped = None
                single = None
                probe = None

        masks = []
        for source, band in inputs:
            mask = covered(source, band)
            if mask is None:
                return
            masks.append(mask)
        output = covered(path, 1)
        if output is None:
            return
    except Exception:  # noqa: BLE001  # nosec B110
        return
    finally:
        out = None
    cells = float(output.size)
    anyone, every = masks[0].copy(), masks[0].copy()
    for mask in masks[1:]:
        anyone |= mask
        every &= mask
    _remember("calc", _calc_key(path), {
        "inputs_pct": [round(100.0 * int(mask.sum()) / cells, 1) for mask in masks],
        "any_input_pct": round(100.0 * int(anyone.sum()) / cells, 1),
        "every_input_pct": round(100.0 * int(every.sum()) / cells, 1),
        "output_pct": round(100.0 * int(output.sum()) / cells, 1),
        "grid": list(size)})


def _calculator_footprint(entry) -> tuple[dict, str | None]:


    path = entry.get("path") if isinstance(entry, dict) else None
    found = _READ_AHEAD.pop(("calc", _calc_key(path)), None) if path else None
    if not found:
        return {}, None
    anyone, kept = found["any_input_pct"], found["output_pct"]
    if anyone <= 0 or kept >= tuning.threshold("calc_kept_warn_ratio", 0.5, 0.1, 0.95) * anyone:
        return {"calc_coverage": found}, None
    return {"calc_coverage": found}, _Coded(
        f"the output has data on {kept:g}% of its grid, where some input has data on {anyone:g}% and every "
        f"input on {found['every_input_pct']:g}%: gdal:rastercalculator writes NoData wherever any input reads "
        f"NoData, whatever FORMULA says.", "calc_nodata_intersection",
        output_pct=kept, any_input_pct=anyone, every_input_pct=found["every_input_pct"])


def read_ahead(layer, layer_id: str, joined_from: list | None = None) -> None:










    try:
        source = str(layer.source())
        src_key = _source_key(source)
        found = _geometry_sample(_ogr_rows(source))
        if found is not None:
            _remember("geometries", layer_id, found)
            if src_key:
                _remember("geometries", src_key, found)
        if joined_from is not None:
            filled = _ogr_filled(source, set(joined_from))
            if filled is not None:
                _remember("filled", layer_id, filled)
                if src_key:
                    _remember("filled", src_key, filled)
    except Exception:  # noqa: BLE001  # nosec B110
        pass


def read_ahead_memory(source, layer_id: str) -> None:


    try:
        found = _geometry_sample((feature.id(), feature.geometry()) for feature in source.getFeatures(_request()))
        if found is not None:
            _remember("geometries", layer_id, found)
    except Exception:  # noqa: BLE001  # nosec B110
        pass


def _remember(kind: str, layer_id: str, found: dict) -> None:
    _READ_AHEAD[(kind, layer_id)] = found
    while len(_READ_AHEAD) > _READ_AHEAD_KEPT:
        _READ_AHEAD.pop(next(iter(_READ_AHEAD)), None)






_REPORTED: dict = {}


_EDIT_WATCHED: set = set()


def _reported(layer, found: dict) -> None:
    try:
        layer_id = layer.id()
        if layer_id not in _EDIT_WATCHED:
            if len(_EDIT_WATCHED) > 4 * _READ_AHEAD_KEPT:
                _EDIT_WATCHED.clear()
            layer.editingStarted.connect(lambda lid=layer_id: _REPORTED.pop(lid, None))
            _EDIT_WATCHED.add(layer_id)
        _REPORTED[layer_id] = dict(found)
        while len(_REPORTED) > _READ_AHEAD_KEPT:
            _REPORTED.pop(next(iter(_REPORTED)), None)
    except Exception:  # noqa: BLE001  # nosec B110
        _REPORTED.pop(layer.id(), None)


def _ogr_rows(source: str):



    from osgeo import gdal

    path, _, options = source.partition("|")
    table = None
    if options:
        key, _, table = options.partition("=")
        if key != "layername" or "|" in table:
            return None
    dataset = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_READONLY)
    if dataset is None:
        return None
    try:
        if table is None and dataset.GetLayerCount() != 1:
            return None
        ogr_layer = dataset.GetLayerByName(table) if table else dataset.GetLayer(0)
        if ogr_layer is None:
            return None
        rows = []
        for feature in ogr_layer:
            geometry = feature.GetGeometryRef()
            wkb = bytes(geometry.ExportToIsoWkb()) if geometry is not None else None
            rows.append((feature.GetFID(), _from_wkb(wkb) if wkb else None))
            if len(rows) >= _GEOMETRY_SAMPLE:
                break
        return rows
    finally:
        dataset = None


def _ogr_filled(source: str, had: set) -> dict | None:



    from osgeo import gdal

    path, _, options = source.partition("|")
    table = None
    if options:
        key, _, table = options.partition("=")
        if key != "layername" or "|" in table:
            return None
    dataset = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_READONLY)
    if dataset is None:
        return None
    try:
        if table is None and dataset.GetLayerCount() != 1:
            return None
        ogr_layer = dataset.GetLayerByName(table) if table else dataset.GetLayer(0)
        if ogr_layer is None:
            return None
        definition = ogr_layer.GetLayerDefn()
        names = [definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())]
        added = [(index, name) for index, name in enumerate(names) if name not in had][:_FILLED_COLUMNS]
        if not added:
            return {}
        ogr_layer.SetIgnoredFields(["OGR_GEOMETRY"])
        with_value = {name: 0 for _index, name in added}
        read = 0
        for feature in ogr_layer:
            read += 1
            for index, name in added:
                if feature.IsFieldSetAndNotNull(index):
                    with_value[name] += 1
            if read >= _FILLED_SAMPLE:
                break
        return {"rows_read": read, "joined_columns_with_value": with_value} if read else {}
    finally:
        dataset = None


def _from_wkb(wkb: bytes):

    geometry = QgsGeometry()
    made = geometry.fromWkb(wkb)
    return made if isinstance(made, QgsGeometry) else geometry


def _request() -> QgsFeatureRequest:
    request = QgsFeatureRequest().setLimit(_GEOMETRY_SAMPLE).setNoAttributes()

    request.setTimeout(_CONNECTION_WAIT_MS)
    return request


def sampled_invalid_geometries(layer) -> dict | None:


    if not isinstance(layer, QgsVectorLayer):
        return None
    reported = _REPORTED.get(layer.id())
    if reported is not None:
        return dict(reported)



    if slow_first_rows(layer) or source_gone(layer):
        return None
    return read_rows(layer, _request(), _sample_of)


def _sample_of(features) -> dict | None:
    return _geometry_sample((feature.id(), feature.geometry()) for feature in features)


def _geometry_sample(rows) -> dict | None:





    if rows is None:
        return None




    budget = VertexBudget()
    try:
        invalid = 0
        checked = 0



        no_geometry = 0
        skipped = []
        invalid_fids = []
        for fid, geometry in rows:
            if budget.exhausted():
                break
            if geometry is None or geometry.isNull() or geometry.isEmpty():
                no_geometry += 1
                continue
            if budget.oversize(geometry):
                skipped.append(fid)
                continue
            checked += 1
            if not geometry.isGeosValid():
                invalid += 1
                if len(invalid_fids) < 5:
                    invalid_fids.append(fid)
    except Exception:
        return None
    if not checked and not no_geometry:
        return None
    out = {"invalid": invalid, "sampled": checked}
    if invalid_fids:
        out["invalid_fids"] = invalid_fids
    if no_geometry:
        out["no_geometry"] = no_geometry
    if skipped:



        out["unchecked_large"] = len(skipped)
        out["unchecked_large_fids"] = skipped[:10]
        out["note"] = (f"{len(skipped)} geometr{'y was' if len(skipped) == 1 else 'ies were'} past the vertex cap "
                       "and not checked: validity unknown, not valid.")
    return out


def skipped_invalid_inputs(parameters: dict) -> list:





    found, seen = [], set()
    for value in parameters.values():
        for one in value if isinstance(value, (list, tuple)) else (value,):
            layer = _layer_of(one)
            if not isinstance(layer, QgsVectorLayer) or layer.id() in seen:
                continue
            seen.add(layer.id())
            try:
                if slow_first_rows(layer) or source_gone(layer):
                    continue


                selected = _selection_source(one) is not None
                sample = (_sample_of(layer.getSelectedFeatures(_request())) if selected
                          else read_rows(layer, _request(), _sample_of))
            except Exception:  # noqa: BLE001
                sample = None
            if sample and sample.get("invalid"):
                found.append({"layer": layer.name(), "count": sample["invalid"], "sampled": sample["sampled"],
                              "fids_sample": sample.get("invalid_fids", [])})
    return found


def _dissolves(algorithm_id: str, parameters: dict | None) -> bool:

    return (algorithm_id in _algs("preserves_rows", _PRESERVES_ROWS)
            and str((parameters or {}).get("DISSOLVE")).strip().lower() in ("true", "1"))


def _row_count_note(algorithm_id: str, features_in: int | None, features_out: int | None,
                    parameters: dict | None = None) -> str | None:
    if features_in is None or features_out is None or not features_in:
        return None
    if algorithm_id in _algs("reduces_rows", _REDUCES_ROWS) and features_out > features_in:
        return (f"{algorithm_id.split(':')[-1]} should reduce the row count and it grew: "
                f"{features_in} in, {features_out} out.")
    if algorithm_id in _algs("never_grows", _NEVER_GROWS) and features_out > features_in:
        return (f"{algorithm_id.split(':')[-1]} cannot return more features than its input: "
                f"{features_in} in, {features_out} out.")
    if (algorithm_id in _algs("preserves_rows", _PRESERVES_ROWS)
            and not _dissolves(algorithm_id, parameters) and features_out != features_in):
        return (f"{algorithm_id.split(':')[-1]} should keep one row per input feature: "
                f"{features_in} in, {features_out} out.")
    return None


def _is_raster(layer) -> bool:


    return layer is not None and hasattr(layer, "bandCount") and hasattr(layer, "dataProvider")


def _pixel_size(layer) -> tuple[float, float] | None:
    try:
        x = float(layer.rasterUnitsPerPixelX())
        y = float(layer.rasterUnitsPerPixelY())
    except Exception:
        return None
    return (x, y) if x > 0 and y > 0 else None


def _nodata_value(layer):

    try:
        provider = layer.dataProvider()
        if not provider.sourceHasNoDataValue(1):
            return None
        return float(provider.sourceNoDataValue(1))
    except Exception:
        return None


def _alpha_band(layer) -> int | None:

    try:
        from qgis.core import QgsRaster

        from ..core.qt_compat import enum_member

        alpha = enum_member(QgsRaster, "ColorInterpretation", "AlphaBand")
        provider = layer.dataProvider()
        for band in range(1, min(int(layer.bandCount()), 64) + 1):
            if provider.colorInterpretation(band) == alpha:
                return band
    except Exception:
        return None
    return None


def has_any_data(layer) -> bool | None:

    sampled = _sampled_range(layer)
    return None if sampled is None else sampled[0] <= sampled[1]


def _sampled_range(layer) -> tuple[float, float] | None:







    if invariants._is_remote_or_vrt_raster(layer):
        return None
    try:
        import warnings as _warnings

        from qgis.core import QgsRasterBandStats

        from ..core.qt_compat import enum_member

        provider = layer.dataProvider()
        with _warnings.catch_warnings():


            _warnings.simplefilter("ignore", DeprecationWarning)
            wanted = (enum_member(QgsRasterBandStats, "Stats", "Min")
                      | enum_member(QgsRasterBandStats, "Stats", "Max"))
            stats = provider.bandStatistics(1, wanted, layer.extent(), _RASTER_SAMPLE_PIXELS)
        low, high = float(stats.minimumValue), float(stats.maximumValue)
    except Exception:
        return None




    return low, high


def _raster_checks(algorithm_id: str, parameters: dict, input_layer, output_layer) -> tuple[dict, list[str]]:

    checks: dict = {}
    warnings: list[str] = []
    if not _is_raster(output_layer):
        return checks, warnings

    try:
        bands_out = int(output_layer.bandCount())
    except Exception:
        bands_out = 0
    if bands_out:
        checks["bands_out"] = bands_out
    bands_in = None
    if _is_raster(input_layer):
        try:
            bands_in = int(input_layer.bandCount())
        except Exception:
            bands_in = None
        if bands_in:
            checks["bands_in"] = bands_in
    if (bands_in and bands_out and bands_out < bands_in
            and algorithm_id in _algs("raster_preserves", _RASTER_PRESERVES)):
        lost = f"the output has {bands_out} band(s) and the input had {bands_in}."
        alpha_in = _alpha_band(input_layer)
        if alpha_in is not None and _alpha_band(output_layer) is None and bands_out == bands_in - 1:
            cause = "alpha"
            lost += " The source alpha band is absent."
        elif bands_out == 1 and bands_in >= 3:
            cause = "colour"
        else:
            cause = "other"
        warnings.append(_Coded(lost, "raster_bands_lost", bands_in=bands_in, bands_out=bands_out, variant=cause))

    nodata = _nodata_value(output_layer)
    checks["has_nodata_out"] = nodata is not None
    if nodata is not None:
        checks["nodata_out"] = nodata
    alpha_band = _alpha_band(output_layer)
    if alpha_band is not None:
        checks["alpha_band_out"] = alpha_band


    has_cutline = algorithm_id not in {"gdal:cliprasterbyextent", "native:cliprasterbyextent"}
    if (nodata is None and alpha_band is None and has_cutline
            and algorithm_id in _algs("raster_masked", _RASTER_MASKED)):
        warnings.append(_Coded(
            "the masked output declares neither nodata nor an alpha band.", "raster_no_mask"))

    size_out = _pixel_size(output_layer)
    if size_out:
        checks["pixel_size_out"] = [round(size_out[0], 6), round(size_out[1], 6)]
    size_in = _pixel_size(input_layer) if _is_raster(input_layer) else None
    if size_in:
        checks["pixel_size_in"] = [round(size_in[0], 6), round(size_in[1], 6)]

    asked = any(parameters.get(key) not in (None, "", 0) for key in _parameter_names("resolution_parameters"))
    same_crs = False
    try:
        source_crs, output_crs = input_layer.crs(), output_layer.crs()
        same_crs = source_crs.isValid() and output_crs.isValid() and source_crs == output_crs
    except (AttributeError, RuntimeError):
        same_crs = False
    if size_in and size_out and not same_crs:
        checks["pixel_size_comparison"] = "not_compared: different or unknown CRS coordinate units"
    if (size_in and size_out and same_crs and not asked
            and algorithm_id in _algs("raster_preserves", _RASTER_PRESERVES)
            and any(abs(after - before) > _PIXEL_SIZE_TOLERANCE * before
                    for before, after in zip(size_in, size_out))):
        warnings.append(_Coded(
            f"the pixel size changed without being asked to in the same CRS: "
            f"{size_in[0]:.6g} x {size_in[1]:.6g} in, {size_out[0]:.6g} x {size_out[1]:.6g} out.",
            "raster_pixel_size_changed", size_in=list(size_in), size_out=list(size_out)))

    try:
        width, height = int(output_layer.width()), int(output_layer.height())
    except Exception:
        width = height = 0
    if width and height:
        checks["size_out"] = [width, height]

    sampled = _sampled_range(output_layer)
    if sampled is not None:
        low, high = sampled
        checks["has_data"] = low <= high
        checks["_sampled_range"] = sampled
        if low > high:
            warnings.append(_Coded(
                f"every one of the {_RASTER_SAMPLE_PIXELS} sampled pixels is nodata.",
                "raster_all_nodata", sampled=_RASTER_SAMPLE_PIXELS))
        elif low == high:


            warnings.append(_Coded(
                f"every one of the {_RASTER_SAMPLE_PIXELS} sampled pixels holds {low:g}.",
                "raster_single_value", sampled=_RASTER_SAMPLE_PIXELS, value=low))
    return checks, warnings


def _field_in_place_note(algorithm_id: str, parameters: dict, input_layer, output_layer) -> str | None:

    if algorithm_id not in _algs("field_to_a_copy", _FIELD_TO_A_COPY):
        return None
    if input_layer is None or output_layer is None or input_layer is output_layer:
        return None
    field = parameters.get("FIELD_NAME") or parameters.get("FIELD")
    field = str(field).strip() if field else ""
    try:
        before = [f.name() for f in input_layer.fields()]
        after = [f.name() for f in output_layer.fields()]
    except Exception:  # noqa: BLE001
        return None
    gained = [name for name in after if name not in before]
    if field and field in before:
        return None
    if not gained:
        return None
    named = field or gained[0]





    origin = _same_fields_layer(before, (input_layer, output_layer))
    home = origin.name() if origin is not None else input_layer.name()
    return _Coded(
        f"'{named}' is on the new layer '{output_layer.name()}'. '{home}' still has "
        f"{', '.join(before) or 'no fields'} and did not gain it.",
        "field_on_copy", field=named, output_layer=output_layer.name(), home_layer=home, home_fields=before)


def _same_fields_layer(names: list[str], skip: tuple):

    try:
        wanted = list(names)
        skip_ids = {layer.id() for layer in skip if layer is not None}
        for layer in QgsProject.instance().mapLayers().values():
            if layer.id() in skip_ids or not isinstance(layer, QgsVectorLayer):
                continue
            if [f.name() for f in layer.fields()] == wanted:
                return layer
    except Exception:  # noqa: BLE001
        return None
    return None


def compute_checks(algorithm_id: str, parameters: dict, outputs: dict, skips_invalid: bool = False) -> dict | None:






    try:
        algorithm_id = str(algorithm_id or "").lower()
        parameters = parameters if isinstance(parameters, dict) else {}
        input_layer = _input_layer(parameters)
        _key, entry = _primary_output(outputs)
        output_layer = _output_layer(entry)

        features_in = _features_read(parameters, input_layer) if input_layer is not None else None
        features_out = _feature_count(output_layer) if output_layer is not None else None
        if features_out is None and isinstance(entry, dict):
            count = entry.get("feature_count")
            features_out = count if isinstance(count, int) and count >= 0 else None

        checks: dict = {}
        warnings: list[str] = []

        if features_in is not None:
            checks["features_in"] = features_in
        if features_out is not None:
            checks["features_out"] = features_out
        if features_in and features_out == 0:
            warnings.append(_Coded(f"output is empty: {features_in} features in, 0 out.",
                                   "output_empty", features_in=features_in))

        if input_layer is not None and input_layer.crs().isValid():
            checks["crs_in"] = input_layer.crs().authid()
        if output_layer is not None and output_layer.crs().isValid():
            checks["crs_out"] = output_layer.crs().authid()
        if (checks.get("crs_in") and checks.get("crs_out")
                and checks["crs_in"] != checks["crs_out"]
                and "reproject" not in algorithm_id and "project" not in algorithm_id
                and not parameters.get("TARGET_CRS")):
            warnings.append(_Coded(
                f"the CRS changed without being asked to: {checks['crs_in']} in, {checks['crs_out']} out.",
                "crs_changed", crs_in=checks["crs_in"], crs_out=checks["crs_out"]))

        join_report, join_warnings = _join_checks(algorithm_id, parameters, outputs,
                                                  input_layer, output_layer)
        if join_report is not None:
            checks["join_matched"] = join_report
        warnings.extend(join_warnings)

        if algorithm_id in _algs("overlay_algorithms", _OVERLAY_ALGORITHMS):
            overlaps = _extent_intersects(input_layer, _overlay_layer(parameters))
            if overlaps is not None:
                checks["extent_intersects_input"] = overlaps
                if not overlaps:
                    warnings.append(_Coded("the two inputs do not overlap on the ground.", "no_overlap"))

        raster_report, raster_warnings = _raster_checks(algorithm_id, parameters,
                                                        input_layer, output_layer)
        checks.update(raster_report)
        warnings.extend(raster_warnings)
        coverage, calc_warning = _calculator_footprint(entry)
        checks.update(coverage)
        if calc_warning:
            warnings.append(calc_warning)
        terrain = _terrain_cell_note(algorithm_id, parameters, input_layer)
        if terrain:
            checks["ground_metres_per_input_unit"] = terrain[0]
            warnings.append(terrain[1])
        if algorithm_id in _algs("raster_masked", _RASTER_MASKED) and _is_raster(input_layer):
            covered = _mask_covered_pct(input_layer, _overlay_layer(parameters))
            if covered is not None:
                checks["mask_covered_pct"] = covered
                if covered < tuning.threshold("mask_covered_warn_pct", _MASK_COVERED_WARN_PCT, 50.0, 100.0):
                    warnings.append(_Coded(f"the input raster covers only {covered:g}% of the mask's box.",
                                           "mask_partly_covered", covered_pct=covered))

        geometry = _pop_ahead("geometries", output_layer)
        if geometry is None:
            geometry = sampled_invalid_geometries(output_layer)
        if geometry is not None:
            _reported(output_layer, geometry)
            checks["invalid_geometries"] = geometry
            if geometry["invalid"]:
                warnings.append(_Coded(
                    f"{geometry['invalid']} of {geometry['sampled']} sampled output geometries are invalid.",
                    "invalid_geometries", invalid=geometry["invalid"], sampled=geometry["sampled"]))
            if geometry.get("no_geometry"):
                checks["no_geometry"] = geometry["no_geometry"]
                warnings.append(_Coded(
                    f"{geometry['no_geometry']} of the output rows read have no geometry (null or empty).",
                    "rows_without_geometry", rows=geometry["no_geometry"]))

        in_place = _field_in_place_note(algorithm_id, parameters, input_layer, output_layer)
        if in_place:
            checks["field_added_to_output_only"] = True
            warnings.append(in_place)

        note = _row_count_note(algorithm_id, features_in, features_out, parameters)
        if note:
            checks["row_count_reconciled"] = False
            warnings.append(note)
        elif (algorithm_id in _algs("reduces_rows", _REDUCES_ROWS)
              or algorithm_id in _algs("preserves_rows", _PRESERVES_ROWS)
              or algorithm_id in _algs("never_grows", _NEVER_GROWS)):
            if features_in is not None and features_out is not None:
                grew = (algorithm_id in _algs("never_grows", _NEVER_GROWS)
                        and features_out > features_in)
                if (features_in and features_out == features_in
                        and algorithm_id in _algs("reduces_rows", _REDUCES_ROWS)):
                    warnings.append(f"{algorithm_id.split(':')[-1]} returned as many features as it received: "
                                    f"{features_in} in, {features_out} out, so none were merged or dropped.")
                elif not _dissolves(algorithm_id, parameters) and not grew:
                    checks["row_count_reconciled"] = True

        sampled_range = checks.pop("_sampled_range", None)
        _invariant_checks(algorithm_id, parameters, output_layer, features_in, features_out,
                          checks, warnings, sampled_range=sampled_range)



        need_skip_scan = skips_invalid and not (
            features_in is not None and features_out is not None and features_out >= features_in
        )
        skipped = skipped_invalid_inputs(parameters) if need_skip_scan else []
        if skipped:
            checks["skipped_invalid"] = skipped
            checks["row_count_reconciled"] = False
            for entry in skipped:
                warnings.append(_Coded(
                    f"{entry['count']} of {entry['sampled']} sampled features of '{entry['layer']}' have invalid "
                    "geometry and were skipped by the run: they are missing from the output.",
                    "skipped_invalid", layer=entry["layer"], count=entry["count"], sampled=entry["sampled"]))

        if warnings:
            checks["warnings"] = [str(text) for text in warnings]
            findings = [{**text.finding, "at": at} for at, text in enumerate(warnings) if isinstance(text, _Coded)]
            if findings:
                checks["findings"] = findings
        return checks or None
    except Exception:  # nosec B110
        return None


def _terrain_cell_note(algorithm_id: str, parameters: dict, input_layer):







    if algorithm_id not in tuning.check_algs("terrain_by_cell", _TERRAIN_BY_CELL) or not _is_raster(input_layer):
        return None
    crs = input_layer.crs()


    if not crs.isValid() or crs.isGeographic() or not is_metric(crs):
        return None
    metres = ground.layer_metres_per_unit(input_layer)
    try:
        factor = metres * float(parameters.get("Z_FACTOR") or 1) / float(parameters.get("SCALE") or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if metres is None or abs(factor - 1.0) <= ground.TOLERANCE:
        return None
    import math
    read = math.degrees(math.atan(math.tan(math.radians(35)) * factor))
    return round(metres, 3), (
        f"one {crs.authid() or 'input'} unit is {metres:.3g} m of ground where this DEM sits, while its heights "
        f"are metres: the gradient it gives is {factor:.3g} times the ground's, so a 35 degree slope reads "
        f"{read:.0f} degrees and the relief is shaded {'flatter' if factor < 1 else 'steeper'} than it is.")



_FIELD_CALCULATORS = frozenset({"native:fieldcalculator", "qgis:fieldcalculator"})


def _invariant_checks(algorithm_id: str, parameters: dict, output_layer, features_in, features_out,
                      checks: dict, warnings: list, sampled_range=None) -> None:









    note = invariants.join_rows(algorithm_id, parameters, features_in, features_out)
    if note:
        checks["join_rows_reconciled"] = False
        warnings.append(note)
    if algorithm_id in _FIELD_CALCULATORS and output_layer is not None:
        found = invariants.unit_factor(output_layer, str(parameters.get("FIELD_NAME") or "").strip())
        if found is not None:
            checks["unit_factor"] = found
            if found.get("warning"):
                warnings.append(found["warning"])
    overlay = _overlay_layer(parameters)
    clipped = invariants.clip_extent(algorithm_id, parameters, output_layer, overlay)
    if clipped is not None:
        checks["inside_clip_extent"] = clipped["inside_clip_extent"]
        if clipped.get("warning"):


            warnings.append(clipped["warning"])
            return
    if _is_raster(output_layer):
        measured = [("value_range", invariants.index_range(
            output_layer, invariants.expected_range(algorithm_id, parameters), sampled=sampled_range))]
    else:
        measured = [("area_of_interest", invariants.overlay_area(algorithm_id, output_layer, overlay)),
                    ("zone_coverage", invariants.zonal_coverage(algorithm_id, parameters, output_layer))]
    for key, found in measured:
        if found is not None:
            checks[key] = found
            if found.get("warning"):
                warnings.append(found["warning"])


def report_checks(out: dict, algorithm_id: str, parameters: dict, skips_invalid: bool = False) -> None:

    checks = compute_checks(algorithm_id, parameters, out.get("outputs") or {}, skips_invalid)
    if checks:
        out["checks"] = checks
