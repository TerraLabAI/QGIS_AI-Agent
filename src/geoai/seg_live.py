# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsProject,
    QgsProperty,
    QgsSingleSymbolRenderer,
    QgsSpatialIndex,
    QgsSymbolLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QCoreApplication
from qgis.utils import iface

from ..core import layer_order
from ..core.layer_release import remove_layers
from ..core.qt_compat import enum_member, field_type

LIVE_MARK = "terralab/ai_segmentation_live"

_HUE = '((abs("det_id") * 67) % 48) * 7.5'
_LIVE: set = set()

_FIDS: dict = {}


def colour_by_object(layer: QgsVectorLayer, fill_alpha: int = 95) -> None:

    symbol = QgsFillSymbol.createSimple({"outline_width": "0.4"})
    fill = symbol.symbolLayer(0)
    fill.setDataDefinedProperty(enum_member(QgsSymbolLayer, "Property", "PropertyFillColor"),
                                QgsProperty.fromExpression(f"color_hsva({_HUE}, 75, 95, {fill_alpha * 100 // 255})"))
    fill.setDataDefinedProperty(enum_member(QgsSymbolLayer, "Property", "PropertyStrokeColor"),
                                QgsProperty.fromExpression(f"color_hsv({_HUE}, 80, 90)"))
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))


def open_layer(crs, name: str, run_token, group_name: str) -> str:

    layer = QgsVectorLayer(f"MultiPolygon?crs={crs.authid() or 'EPSG:4326'}", name, "memory")
    if not crs.authid():
        layer.setCrs(crs)
    layer.dataProvider().addAttributes([QgsField("det_id", field_type("Int")),
                                        QgsField("confidence", field_type("Double"))])
    layer.updateFields()
    colour_by_object(layer)
    layer.setCustomProperty(LIVE_MARK, True)
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    with layer_order.adopted(run_token):
        layer_order.keep_place(layer)
        project.addMapLayer(layer, False)
        (root.findGroup(group_name) or root.insertGroup(0, group_name)).insertLayer(0, layer)
    _LIVE.add(layer.id())
    return layer.id()


def show(layer_id: str, objects: list) -> None:




    layer = QgsProject.instance().mapLayer(layer_id)
    if layer is None:
        return
    held = _FIDS.setdefault(layer_id, {})
    provider = layer.dataProvider()
    wanted = {item["det_id"]: item for item in objects}
    gone = [held.pop(det_id)[0] for det_id in [d for d in held if d not in wanted]]
    if gone:
        provider.deleteFeatures(gone)
    reshaped, rescored, new = {}, {}, []
    for det_id, item in wanted.items():
        wkb, score = bytes(item["geometry"].asWkb()), round(item["score"], 3)
        if det_id not in held:
            feature = QgsFeature(layer.fields())
            feature.setGeometry(item["geometry"])
            feature.setAttributes([det_id, score])
            new.append((det_id, wkb, score, feature))
            continue
        fid, old_wkb, old_score = held[det_id]
        if wkb != old_wkb:
            reshaped[fid] = item["geometry"]
        if score != old_score:
            rescored[fid] = {1: score}
        held[det_id] = (fid, wkb, score)
    if reshaped:
        provider.changeGeometryValues(reshaped)
    if rescored:
        provider.changeAttributeValues(rescored)
    if new:
        ok, added = provider.addFeatures([entry[3] for entry in new])
        if ok:
            for (det_id, wkb, score, _), feature in zip(new, added):
                held[det_id] = (feature.id(), wkb, score)
    if gone or reshaped or rescored or new:


        canvas = iface.mapCanvas() if iface is not None else None
        layer.triggerRepaint(bool(canvas is not None and canvas.isDrawing()))


def keep_ids(objects: list, previous: list, next_id: int) -> int:



    index = QgsSpatialIndex()
    for number, item in enumerate(previous):
        index.addFeature(number, item["geometry"].boundingBox())
    taken = set()
    for item in objects:
        point = item["geometry"].pointOnSurface()
        hit = next((previous[n]["det_id"] for n in index.intersects(point.boundingBox())
                    if previous[n]["det_id"] not in taken and previous[n]["geometry"].intersects(point)), None)
        if hit is None:
            hit, next_id = next_id, next_id + 1
        taken.add(hit)
        item["det_id"] = hit
    return next_id


def close(layer_id: str) -> None:
    _LIVE.discard(layer_id)
    _FIDS.pop(layer_id, None)
    layer = QgsProject.instance().mapLayer(layer_id)
    if layer is not None:
        remove_layers([layer_id])


def close_all() -> None:

    for layer_id in list(_LIVE):
        close(layer_id)


def tr(text: str) -> str:
    return QCoreApplication.translate("AIAgent", text)
