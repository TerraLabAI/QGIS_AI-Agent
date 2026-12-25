# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import os

from ..core.snapshot_features import filtered_in_memory


def fits(layer) -> bool:


    from qgis.PyQt.QtCore import QMetaType

    if layer.providerType() != "memory" or not layer.isValid() or filtered_in_memory(layer) or (
            layer.isEditable() and layer.isModified()):
        return False
    fields = layer.dataProvider().fields()
    names = [field.name().casefold() for field in fields]
    if len(set(names)) < len(names) or not {"geom", "rowid", "gpkg_fid", ""}.isdisjoint(names):
        return False
    kinds = {int(getattr(kind, "value", kind)) for kind in (
        QMetaType.Type.Int, QMetaType.Type.LongLong, QMetaType.Type.Double, QMetaType.Type.QString,
        QMetaType.Type.Bool, QMetaType.Type.QDate, QMetaType.Type.QDateTime)}
    return all(int(getattr(field.type(), "value", field.type())) in kinds for field in fields)


def of(layer, selected: bool = False) -> dict | None:


    from .layer_lookup import safe_feature_source
    from .persist_tools import _stored_fields

    source, error = safe_feature_source(layer)
    if error or source is None:
        return None
    indexes, fields = _stored_fields(layer)
    return {"source": source, "count": layer.featureCount(), "fields": fields, "indexes": indexes,
            "wkb": layer.wkbType(), "crs": layer.crs(), "table": "rows", "name": layer.name(),
            "fids": list(layer.selectedFeatureIds()) if selected else None}


def write(item: dict, path: str, stopped=None) -> str:






    from qgis.core import QgsCoordinateTransformContext

    from .persist_tools import _staged

    package, ids = path.endswith(".gpkg"), []
    try:
        table = item["table"] if package else os.path.splitext(os.path.basename(path))[0]
        why = _staged({**item, "ids": ids, "stopped": stopped, "table": table,
                       "driver": "GPKG" if package else "FlatGeobuf"}, path, QgsCoordinateTransformContext())
        if package and not why:
            _renumber(path, ids, item["fields"])
        return why
    except Exception as exc:  # noqa: BLE001
        return str(exc) or type(exc).__name__


_FAR = 1 << 60


def _renumber(path: str, ids: list, fields) -> None:


    import sqlite3

    moves = [(layer_id + _FAR, number) for number, layer_id in enumerate(ids, 1) if layer_id != number]
    if not moves:
        return
    column = "gpkg_fid" if any(field.name().casefold() == "fid" for field in fields) else "fid"
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.executemany(f'UPDATE "rows" SET "{column}" = ? WHERE "{column}" = ?',  # nosec B608
                                   moves)
            connection.execute(f'UPDATE "rows" SET "{column}" = "{column}" - {_FAR} '  # nosec B608
                               f'WHERE "{column}" > {_FAR >> 1}')
    finally:
        connection.close()
