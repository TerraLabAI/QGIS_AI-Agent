# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import os
from array import array

from qgis.core import Qgis, QgsFields, QgsStringStatisticalSummary

from ..core.logger import log_debug
from ..core.qt_compat import enum_member
from .data_common import close_dataset



_DRIVERS = ("GPKG", "ESRI Shapefile", "FlatGeobuf", "Parquet")
_ROWS_PER_BATCH = 65_536

_MIN_GDAL = 3_080_000


def plan(layer, index: int, group_index: int = -1) -> dict | None:






    if layer.providerType() != "ogr" or layer.isEditable() or layer.subsetString():
        return None
    driver = layer.storageType()
    if driver not in _DRIVERS:
        return None
    path, _, rest = layer.source().partition("|")
    table = None
    if rest:
        key, _, value = rest.partition("=")
        if key != "layername" or not value or "|" in value:
            return None
        table = value
    if not os.path.isfile(path):
        return None
    fields = layer.fields()
    stored = enum_member(Qgis, "FieldOrigin", "Provider", None)
    if stored is None:
        stored = QgsFields.FieldOrigin.OriginProvider
    names = []
    for i in (index, group_index):
        if i < 0:
            names.append(None)
            continue
        if fields.fieldOrigin(i) != stored:
            return None
        names.append(fields.at(i).name())
    return {"path": path, "table": table, "driver": driver, "field": names[0], "group": names[1],
            "rows": layer.featureCount()}


def read(what: dict, halted) -> dict | None:





    try:
        import numpy as np
        from osgeo import gdal
        if int(gdal.VersionInfo("VERSION_NUM")) < _MIN_GDAL:
            return None
        dataset = gdal.OpenEx(what["path"], gdal.OF_VECTOR | gdal.OF_READONLY, allowed_drivers=[what["driver"]])
        if dataset is None:
            return None
        try:
            return _read(np, dataset, what, halted)
        finally:
            close_dataset(dataset)
    except Exception as exc:  # noqa: BLE001
        log_debug(f"columnar read skipped: {type(exc).__name__}: {exc}")
        return None


def _kind(definition, name: str, driver: str):

    from osgeo import ogr
    found = [i for i in range(definition.GetFieldCount()) if definition.GetFieldDefn(i).GetName() == name]
    if len(found) != 1:
        return None
    field = definition.GetFieldDefn(found[0])
    if field.GetSubType() != ogr.OFSTNone:
        return None
    if field.GetType() in (ogr.OFTInteger, ogr.OFTInteger64, ogr.OFTReal):
        return "number"
    if field.GetType() == ogr.OFTString and driver != "ESRI Shapefile":
        return "text"
    return None


def _split(np, column):

    if isinstance(column, np.ma.MaskedArray):
        return column.data, ~np.ma.getmaskarray(column)
    if column.dtype == object:
        return column, np.fromiter((v is not None for v in column), dtype=bool, count=len(column))
    return column, np.ones(len(column), dtype=bool)


def _text(value) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _read(np, dataset, what: dict, halted) -> dict | None:
    layer = dataset.GetLayerByName(what["table"]) if what["table"] else (
        dataset.GetLayer(0) if dataset.GetLayerCount() == 1 else None)
    if layer is None:
        return None
    definition = layer.GetLayerDefn()
    field, group = what["field"], what["group"]
    kind = _kind(definition, field, what["driver"])
    group_kind = _kind(definition, group, what["driver"]) if group else None
    if kind is None or (group and group_kind is None):
        return None
    others = [definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())
              if definition.GetFieldDefn(i).GetName() not in (field, group)]
    if layer.SetIgnoredFields(others + ["OGR_GEOMETRY"]) != 0:
        return None
    stream = layer.GetArrowStreamAsNumPy(
        options=["USE_MASKED_ARRAYS=YES", "INCLUDE_FID=NO", f"MAX_FEATURES_IN_BATCH={_ROWS_PER_BATCH}"])
    if stream is None:
        return None
    total = missing = empties = 0
    numbers, seen = array("d"), set()
    codes, keys = [], {}
    row_values, row_valid = [], []
    try:
        for batch in stream:
            if halted():
                return None
            values, valid = _split(np, batch[field])
            total += len(values)
            missing += int(len(values) - valid.sum())
            if kind == "number":
                if values.dtype.kind not in "iuf":
                    return None
                numbers.frombytes(values[valid].astype(np.float64).tobytes())
            else:
                kept = values[valid].tolist()
                empties += kept.count(b"") + kept.count("")
                seen.update(kept)
            if group:
                batch_codes = _group_codes(np, batch[group], group_kind, keys)
                if batch_codes is None:
                    return None
                codes.append(batch_codes)
                if kind == "number":
                    row_values.append(np.where(valid, values, 0).astype(np.float64))
                    row_valid.append(valid)
    finally:
        del stream
    if 0 <= what["rows"] != total:
        return None
    out = {"total": total, "missing": missing, "numeric_only": kind == "number", "texts": None,
           "numbers": numbers, "groups": None}
    if kind == "text" and seen:



        texts = QgsStringStatisticalSummary()
        for value in seen:
            if value not in (b"", ""):
                texts.addString(_text(value))
        for _ in range(empties):
            texts.addString("")
        out["texts"] = texts
    if group:
        out["groups"] = _fold(np, codes, keys, row_values, row_valid)
        if out["groups"] is None:
            return None
    return out


def _group_codes(np, column, kind: str, keys: dict):

    values, valid = _split(np, column)
    if kind == "number":
        if values.dtype.kind not in "iuf" or (values.dtype.kind == "f" and not np.isfinite(values[valid]).all()):
            return None
        distinct, first, inverse = np.unique(values[valid], return_index=True, return_inverse=True)
        names = distinct.tolist()
    else:
        distinct, first, inverse = np.unique(np.asarray(values[valid].tolist(), dtype=object),
                                             return_index=True, return_inverse=True)
        names = [_text(value) for value in distinct.tolist()]
    rows = np.flatnonzero(valid)
    null_at = int(np.argmin(valid)) if not valid.all() else -1
    numbers = np.empty(len(names), dtype=np.int64)
    for at, local in sorted(zip(rows[first].tolist(), range(len(names)))):
        if 0 <= null_at < at:
            keys.setdefault(None, len(keys))
            null_at = -1
        numbers[local] = keys.setdefault(names[local], len(keys))
    if null_at >= 0:
        keys.setdefault(None, len(keys))
    out = np.full(len(values), keys.get(None, -1), dtype=np.int64)
    out[rows] = numbers[inverse.reshape(-1)]
    return out


def _fold(np, codes: list, keys: dict, row_values: list, row_valid: list):

    if not codes:
        return {}
    code = np.concatenate(codes)
    size = len(keys)
    rows = np.bincount(code, minlength=size).tolist()
    counted, sums, low, high = [0] * size, [0.0] * size, [None] * size, [None] * size
    if row_values:
        valid = np.concatenate(row_valid)
        code, values = code[valid], np.concatenate(row_values)[valid]
        if not np.isfinite(values).all():
            return None
        counted = np.bincount(code, minlength=size).tolist()

        sums = np.bincount(code, weights=values, minlength=size).tolist()
        order = np.argsort(code, kind="stable")
        ordered, sorted_code = values[order], code[order]
        starts = np.flatnonzero(np.diff(sorted_code, prepend=-1))
        if len(starts):
            for number, least, most in zip(sorted_code[starts].tolist(),
                                           np.minimum.reduceat(ordered, starts).tolist(),
                                           np.maximum.reduceat(ordered, starts).tolist()):
                low[number], high[number] = least, most
    return {key: [rows[n], counted[n], sums[n], low[n], high[n]] for key, n in keys.items()}
