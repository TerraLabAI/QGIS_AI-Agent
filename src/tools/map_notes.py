# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import json
import os

import qgis.core as qc
from qgis.core import (
    QgsAnnotationLayer,
    QgsAnnotationMarkerItem,
    QgsAnnotationPointTextItem,
    QgsFillSymbol,
    QgsMarkerSymbol,
    QgsPoint,
    QgsPointXY,
    QgsProject,
    QgsRasterMarkerSymbolLayer,
    QgsRectangle,
    QgsRenderContext,
    QgsSvgMarkerSymbolLayer,
    QgsTextFormat,
    QgsTextRenderer,
    QgsUnitTypes,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QSizeF, Qt
from qgis.PyQt.QtGui import QColor

from ..core.layer_release import remove_layers
from ..core.qt_compat import enum_member
from ._compat import enum_value
from .colour_text import hex_from_qcolor, qcolor_from_text

KINDS = ("title", "copyright", "image")
LAYER_NAME = QT_TRANSLATE_NOOP("AIAgent", "Map notes")
_LAYER_PROPERTY = "terralab/map_notes"
_ITEM_PROPERTY = "terralab/map_note/{kind}"
_ARGS_PROPERTY = "terralab/map_note/{kind}/args"

_DEFAULTS = {
    "title": {"placement": "top_center", "font_size": 16.0, "color": "#222222", "background_color": "#ffffffd9"},
    "copyright": {"placement": "bottom_right", "font_size": 9.0, "color": "#444444", "background_color": "#ffffffb3"},
    "image": {"placement": "bottom_left", "size": 16.0},
}
_SAVED = ("text", "color", "background_color", "font_size", "path", "size", "placement",
          "margin_x", "margin_y", "margin_unit")
_PAD_MM = 1.5
_MARGIN_MM = 4.0
_NARROWER_BY = 0.3


def _frame_relative():

    mode = getattr(getattr(qc.Qgis, "AnnotationPlacementMode", None), "RelativeToMapFrame", None)
    if mode is None or not hasattr(qc, "QgsAnnotationRectangleTextItem") or not hasattr(qc, "QgsAnnotationPictureItem"):
        return None
    return mode


def _canvas():
    try:
        from qgis.utils import iface
    except ImportError:
        return None
    return iface.mapCanvas() if iface is not None else None


def find_layer():

    for layer in QgsProject.instance().mapLayers().values():
        if isinstance(layer, QgsAnnotationLayer) and layer.customProperty(_LAYER_PROPERTY):
            return layer
    return None


def state(kind: str) -> dict:

    layer = find_layer()
    item_id = str(layer.customProperty(_ITEM_PROPERTY.format(kind=kind)) or "") if layer is not None else ""
    if layer is None or not item_id or layer.item(item_id) is None:
        return {"decoration": kind, "enabled": False}
    saved = _saved(layer, kind)
    return {"decoration": kind, "enabled": True, "layer": layer.name(), **saved}


def _saved(layer, kind: str) -> dict:
    try:
        saved = json.loads(str(layer.customProperty(_ARGS_PROPERTY.format(kind=kind)) or "{}"))
    except ValueError:
        saved = {}
    return saved if isinstance(saved, dict) else {}


def remove(kind: str) -> bool:

    layer = find_layer()
    if layer is None:
        return False
    key = _ITEM_PROPERTY.format(kind=kind)
    item_id = str(layer.customProperty(key) or "")
    removed = bool(item_id) and layer.item(item_id) is not None and layer.removeItem(item_id)
    layer.removeCustomProperty(key)
    layer.removeCustomProperty(_ARGS_PROPERTY.format(kind=kind))
    if not layer.items():
        remove_layers([layer])
    else:
        layer.triggerRepaint()
    return bool(removed)


def put(kind: str, args: dict) -> dict:


    canvas = _canvas()
    if canvas is None:
        return {"error": "Map notes need the QGIS map window."}
    layer = find_layer()
    settings = dict(_DEFAULTS[kind])
    if layer is not None:
        settings.update(_saved(layer, kind))
    settings.update({key: args[key] for key in _SAVED if args.get(key) is not None})
    if kind == "image":
        if not settings.get("path"):
            return {"error": "An image on the map needs the image file."}
    elif not str(settings.get("text") or "").strip():
        return {"error": f"A {kind} on the map needs its text."}

    created = layer is None
    if created:
        project = QgsProject.instance()
        layer = QgsAnnotationLayer(QCoreApplication.translate("AIAgent", LAYER_NAME),
                                   QgsAnnotationLayer.LayerOptions(project.transformContext()))
        layer.setCrs(canvas.mapSettings().destinationCrs())
        layer.setCustomProperty(_LAYER_PROPERTY, "1")
    item = _item(kind, settings, canvas)
    key = _ITEM_PROPERTY.format(kind=kind)
    old = str(layer.customProperty(key) or "")
    if old and layer.item(old) is not None:
        layer.removeItem(old)
    layer.setCustomProperty(key, layer.addItem(item))
    layer.setCustomProperty(_ARGS_PROPERTY.format(kind=kind), json.dumps(settings))
    if created:
        QgsProject.instance().addMapLayer(layer)
    else:
        layer.triggerRepaint()
    return {"decoration": kind, "enabled": True, "layer": layer.name(), **settings,
            "fixed_on_screen": _frame_relative() is not None}


def _item(kind: str, settings: dict, canvas):
    map_settings = canvas.mapSettings()
    context = QgsRenderContext.fromMapSettings(map_settings)
    px_per_mm = context.scaleFactor() or 3.78
    size = map_settings.outputSize()
    width_px, height_px = max(1, size.width()), max(1, size.height())

    if kind == "image":
        box_mm = (float(settings["size"]), float(settings["size"]))
    else:
        fmt = _text_format(settings)
        lines = str(settings["text"]).split("\n")
        box_mm = ((QgsTextRenderer.textWidth(context, fmt, lines) / px_per_mm) + 2 * _PAD_MM,
                  (QgsTextRenderer.textHeight(context, fmt, lines) / px_per_mm) + 2 * _PAD_MM)
    margin = _margin_px(settings, px_per_mm, width_px, height_px)
    box_px = (box_mm[0] * px_per_mm, box_mm[1] * px_per_mm)
    cx, cy = _centre(settings["placement"], box_px, margin, width_px, height_px)

    mode = _frame_relative()
    if mode is not None:
        half_w, half_h = box_px[0] / width_px / 2, box_px[1] / height_px / 2
        bounds = QgsRectangle(cx - half_w, cy - half_h, cx + half_w, cy + half_h)
        if kind == "image":
            path = str(settings["path"])
            picture = enum_member(qc.Qgis, "PictureFormat", "SVG" if path.lower().endswith(".svg") else "Raster")
            item = qc.QgsAnnotationPictureItem(picture, path, bounds)
            item.setLockAspectRatio(True)
        else:
            item = qc.QgsAnnotationRectangleTextItem(str(settings["text"]), bounds)
            item.setFormat(fmt)
            item.setAlignment(enum_member(Qt, "AlignmentFlag", "AlignCenter"))
        item.setPlacementMode(mode)
        item.setFixedSize(QSizeF(*box_mm))
        item.setFixedSizeUnit(enum_member(qc.Qgis, "RenderUnit", "Millimeters"))
        background = _colour(settings.get("background_color"))
        item.setBackgroundEnabled(background is not None and background.alpha() > 0)
        if background is not None:
            item.setBackgroundSymbol(QgsFillSymbol.createSimple(
                {"color": f"{background.red()},{background.green()},{background.blue()},{background.alpha()}",
                 "outline_style": "no"}))
        item.setFrameEnabled(False)
        return item

    anchor = map_settings.mapToPixel().toMapCoordinates(int(cx * width_px), int(cy * height_px))
    point = QgsPoint(anchor.x(), anchor.y())
    if kind == "image":
        path = str(settings["path"])
        size_mm = float(settings["size"])
        marker = QgsSvgMarkerSymbolLayer(path, size_mm) if path.lower().endswith(".svg") \
            else QgsRasterMarkerSymbolLayer(path, size_mm)
        item = QgsAnnotationMarkerItem(point)
        item.setSymbol(QgsMarkerSymbol([marker]))
        return item
    item = QgsAnnotationPointTextItem(str(settings["text"]), QgsPointXY(anchor))
    item.setFormat(fmt)
    if hasattr(item, "setAlignment"):
        item.setAlignment(enum_member(Qt, "AlignmentFlag", "AlignCenter"))
    return item


def _colour(text):
    if not text:
        return None
    colour = qcolor_from_text(str(text))
    return colour if colour.isValid() else None


def _text_format(settings: dict) -> QgsTextFormat:
    fmt = QgsTextFormat()
    fmt.setSize(float(settings.get("font_size") or 12.0))
    fmt.setSizeUnit(enum_value((qc.Qgis, "RenderUnit.Points"), (QgsUnitTypes, "RenderPoints")))
    fmt.setColor(_colour(settings.get("color")) or QColor("#222222"))
    if _frame_relative() is None:

        background = _colour(settings.get("background_color"))
        if background is not None and background.alpha() > 0:
            shape = fmt.background()
            shape.setEnabled(True)
            shape.setFillColor(background)
            shape.setStrokeWidth(0)
            shape.setSize(QSizeF(_PAD_MM, _PAD_MM))
            fmt.setBackground(shape)
    return fmt


def _margin_px(settings: dict, px_per_mm: float, width_px: int, height_px: int) -> tuple:
    unit = settings.get("margin_unit") or "mm"
    mx = settings.get("margin_x")
    my = settings.get("margin_y")
    mx = float(mx) if mx is not None else (_MARGIN_MM if unit == "mm" else 0.0)
    my = float(my) if my is not None else (_MARGIN_MM if unit == "mm" else 0.0)
    if unit == "pixels":
        return mx, my
    if unit == "percent":
        return mx * width_px / 100.0, my * height_px / 100.0
    return mx * px_per_mm, my * px_per_mm


def _centre(placement: str, box_px: tuple, margin: tuple, width_px: int, height_px: int) -> tuple:





    half_w, half_h = box_px[0] / 2, box_px[1] / 2
    narrow = width_px * (1 - _NARROWER_BY)
    if placement.endswith("left"):
        x = (margin[0] + half_w) / narrow
    elif placement.endswith("right"):
        x = 1 - (margin[0] + half_w) / narrow
    else:
        x = 0.5
    y = (margin[1] + half_h) / height_px if placement.startswith("top") else 1 - (margin[1] + half_h) / height_px
    return min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)


def describe(settings: dict) -> dict:

    out = dict(settings)
    for key in ("color", "background_color"):
        colour = _colour(out.get(key))
        if colour is not None:
            out[key] = hex_from_qcolor(colour)
    if out.get("path"):
        out["path"] = os.path.abspath(str(out["path"]))
    return out
