# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import time

from qgis.core import (
    Qgis,
    QgsFillSymbol,
    QgsLineSymbol,
    QgsMapLayerStyle,
    QgsMapSettings,
    QgsProject,
    QgsRenderContext,
    QgsUnitTypes,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QSize, Qt
from qgis.PyQt.QtGui import QColor, QImage

from ..core import layer_order
from ..core.background import run_on_main_thread
from ..core.net_state import is_cancelled
from ..core.qt_compat import enum_member
from ..tools._compat import enum_value
from ..tools.advanced_render import _apply_quality_flags, _encode_jpeg, _render_pass_async
from .grid import ImageGrid



_GUIDE_STROKE_MM = 1.5


def settings(layers: list, grid: ImageGrid, size: tuple | None = None, ground: QColor | None = None,
             overrides: dict | None = None) -> QgsMapSettings:

    width, height = size or (grid.width, grid.height)
    out = QgsMapSettings()
    out.setOutputSize(QSize(width, height))
    out.setDestinationCrs(grid.crs)
    out.setTransformContext(QgsProject.instance().transformContext())
    out.setLayers(layers)
    out.setExtent(grid.rectangle)
    out.setBackgroundColor(ground if ground is not None else QColor(0, 0, 0, 0))
    if overrides:
        out.setLayerStyleOverrides(overrides)
    _apply_quality_flags(out)
    return out


def reference(layer, grid: ImageGrid, size: tuple) -> QgsMapSettings:




    overrides = {}


    if (isinstance(layer, QgsVectorLayer) and layer.renderer() is not None
            and not layer_order.is_remote_vector(layer)):
        copy = layer.clone()
        try:
            for symbol in copy.renderer().symbols(QgsRenderContext()):
                _widen(symbol)
            style = QgsMapLayerStyle()
            style.readFromLayer(copy)
            overrides[layer.id()] = style.xmlData()
        finally:
            copy.deleteLater()
    return settings([layer], grid, size, QColor("white"), overrides)


def _widen(symbol) -> None:

    mm = enum_value((Qgis, "RenderUnit.Millimeters"), (QgsUnitTypes, "RenderMillimeters"))
    line, fill = isinstance(symbol, QgsLineSymbol), isinstance(symbol, QgsFillSymbol)
    for part in symbol.symbolLayers():
        if part.outputUnit() != mm:
            continue
        if line and hasattr(part, "setWidth") and part.width() < _GUIDE_STROKE_MM:
            part.setWidth(_GUIDE_STROKE_MM)
        elif fill and hasattr(part, "setStrokeWidth") and 0 < part.strokeWidth() < _GUIDE_STROKE_MM:
            part.setStrokeWidth(_GUIDE_STROKE_MM)
        sub = part.subSymbol()
        if sub is not None:
            _widen(sub)





_BLANK_SAMPLE_PX = 64
_BLANK_MAX_CONTENT = 4
_BLANK_RETRIES = 2
_BLANK_RETRY_WAIT_S = 4.0


def blank(image: QImage) -> bool:

    thumb = image.scaled(_BLANK_SAMPLE_PX, _BLANK_SAMPLE_PX, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.FastTransformation).convertToFormat(QImage.Format.Format_ARGB32)
    content = 0
    for y in range(thumb.height()):
        for x in range(thumb.width()):
            colour = thumb.pixelColor(x, y)
            if colour.alpha() and min(colour.red(), colour.green(), colour.blue()) < 253:
                content += 1
                if content > _BLANK_MAX_CONTENT:
                    return False
    return True


def render(prepared: QgsMapSettings) -> QImage | None:

    image, _errors, _labels = _render_pass_async(prepared)
    return image


def render_drawn(prepared: QgsMapSettings) -> QImage | None:

    for attempt in range(_BLANK_RETRIES + 1):
        image = render(prepared)
        if image is None or image.isNull() or not blank(image):
            return image
        if attempt < _BLANK_RETRIES:
            waited = 0.0
            while waited < _BLANK_RETRY_WAIT_S:
                if is_cancelled():
                    raise InterruptedError("Stopped while the area was drawn.")
                time.sleep(0.25)
                waited += 0.25
    return None


def encoded(image: QImage, max_bytes: int) -> tuple:

    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice

    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(enum_member(QIODevice, "OpenModeFlag", "WriteOnly"))
    image.save(buffer, "PNG")
    buffer.close()
    if not max_bytes or raw.size() <= max_bytes:
        return bytes(raw), "png"
    for quality in (92, 85, 75):

        data = _encode_jpeg(run_on_main_thread(image.convertToFormat, QImage.Format.Format_RGB888), quality)
        if len(data) <= max_bytes:
            return data, "jpeg"
    return b"", ""


def zone_mask(rings: tuple, size: tuple) -> QImage:


    from qgis.PyQt.QtCore import QPointF, Qt
    from qgis.PyQt.QtGui import QPainter, QPainterPath, QPolygonF

    mask = QImage(size[0], size[1], QImage.Format.Format_RGB32)
    mask.fill(Qt.GlobalColor.black)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for ring in rings:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ring]))
    painter = QPainter(mask)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(path, Qt.GlobalColor.white)
    finally:
        painter.end()
    return mask
