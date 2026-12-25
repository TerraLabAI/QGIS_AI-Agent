# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from dataclasses import dataclass

from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer, QgsWkbTypes

from ..mention_search import LAYER
from ..shared import utf16_len

MARK = "{layer}"

OWN_KEY = "__own__"

_GEOMETRY = {
    QgsWkbTypes.GeometryType.PointGeometry: "point",
    QgsWkbTypes.GeometryType.LineGeometry: "line",
    QgsWkbTypes.GeometryType.PolygonGeometry: "polygon",
}


@dataclass(frozen=True)
class OwnLayer:


    id: str
    name: str
    kinds: frozenset



PROJECT = OwnLayer("", "", frozenset({"project"}))


def _kinds(layer) -> frozenset:
    if isinstance(layer, QgsVectorLayer):
        shape = _GEOMETRY.get(layer.geometryType())
        return frozenset({shape, "vector", "any"}) if shape else frozenset()
    if isinstance(layer, QgsRasterLayer) and layer.providerType() == "gdal":

        bands = layer.bandCount()
        numeric = bands == 1 and layer.dataProvider().sourceDataType(1) not in _BYTE_TYPES
        return frozenset({"raster", "any"} | ({"dem"} if numeric else set()))
    return frozenset()


def _byte_types() -> tuple:
    from qgis.core import Qgis

    scope = getattr(Qgis, "DataType", Qgis)
    return tuple(getattr(scope, name) for name in ("Byte", "UnknownDataType") if hasattr(scope, name))


_BYTE_TYPES = _byte_types()


def project_layers() -> list:




    from qgis.utils import iface

    active = iface.activeLayer() if iface is not None else None
    active_id = active.id() if active is not None else ""
    first, shown, hidden = [], [], []
    for node in QgsProject.instance().layerTreeRoot().findLayers():
        layer = node.layer()
        if layer is None or not layer.isValid():
            continue
        kinds = _kinds(layer)
        if kinds:
            part = first if layer.id() == active_id else shown if node.isVisible() else hidden
            part.append(OwnLayer(layer.id(), layer.name(), kinds))
    return first + shown + hidden


def fitting(case, layers: list) -> list:

    if case.layer is None or not layers:
        return []
    if case.layer.kind == "project":
        return [PROJECT]
    return [layer for layer in layers if case.layer.kind in layer.kinds]


def sentence(case, layer: OwnLayer | None) -> tuple:



    if layer is None or case.layer is None:
        return case.prompt, []
    before, found, after = case.layer.prompt.partition(MARK)
    if not found:
        return case.layer.prompt, []
    mark = {"kind": LAYER, "label": layer.name, "value": layer.id, "at": utf16_len(before)}
    return f"{before}@{layer.name}{after}", [mark]


def attached(case, layer: OwnLayer | None) -> tuple:

    return case.attach if layer is None or case.layer is None else case.layer.attach


def is_sent(case, text: str) -> bool:

    if case.prompt and case.prompt in text:
        return True
    if case.layer is None:
        return False
    at = 0
    for part in case.layer.prompt.split(MARK):
        found = text.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True
