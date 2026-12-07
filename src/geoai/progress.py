# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import time

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject, QgsRectangle
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QPointF, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QTransform

from ..core.logger import log_warning



_STEPS = (6, 9, 13, 18, 25, 34, 46)
_TICK_MS = 500
_SHOWN: dict = {}


class _Mosaic(QgsMapCanvasItem):
    def __init__(self, canvas, grid, source: QImage, estimated_s: float):
        super().__init__(canvas)
        self._canvas, self._grid = canvas, grid
        self._began = time.monotonic()
        self._estimated = max(5.0, float(estimated_s or 30))
        self._source = source
        self._small: dict = {}
        self._step = -1
        self.setZValue(900)
        self._timer = QTimer(canvas)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        try:
            canvas.destroyed.connect(self._timer.stop)
        except (TypeError, RuntimeError):
            pass
        self.setRect(self._canvas_rect())
        self._tick()

    def _to_canvas(self) -> QgsCoordinateTransform | None:
        source = QgsCoordinateReferenceSystem.fromWkt(self._grid.crs_wkt)
        target = self._canvas.mapSettings().destinationCrs()
        if source == target:
            return None
        return QgsCoordinateTransform(source, target, QgsProject.instance())

    def _canvas_rect(self) -> QgsRectangle:
        move = self._to_canvas()
        rect = QgsRectangle(*self._grid.extent)
        return move.transformBoundingBox(rect) if move is not None else rect

    def _screen(self, move, px: float, py: float) -> QPointF:

        xmin, ymin, xmax, ymax = self._grid.extent
        point = QgsPointXY(xmin + px / self._grid.width * (xmax - xmin), ymax - py / self._grid.height * (ymax - ymin))
        if move is not None:
            point = move.transform(point)
        return self.toCanvasCoordinates(point) - self.pos()

    def _tick(self) -> None:
        from ..core.qt_compat import qt_deleted
        if qt_deleted(self) or qt_deleted(self._canvas):
            try:
                self._timer.stop()
            except RuntimeError:
                pass
            return
        share = (time.monotonic() - self._began) / self._estimated
        step = min(len(_STEPS) - 1, int(share * len(_STEPS)))
        if step != self._step:
            self._step = step
            self.update()

    def _blocks(self) -> QImage:
        blocks = _STEPS[max(0, self._step)]
        if blocks not in self._small:
            width, height = self._grid.width, self._grid.height
            long_side = max(width, height)
            size = (max(1, round(blocks * width / long_side)), max(1, round(blocks * height / long_side)))

            self._small[blocks] = self._source.scaled(size[0], size[1], Qt.AspectRatioMode.IgnoreAspectRatio,
                                                      Qt.TransformationMode.SmoothTransformation)
        return self._small[blocks]

    def paint(self, painter, *_args):
        from ..core.qt_compat import qt_deleted
        if self._source.isNull() or qt_deleted(self) or qt_deleted(self._canvas):
            return
        move = self._to_canvas()
        width, height = self._grid.width, self._grid.height
        top_left = self._screen(move, 0, 0)
        top_right = self._screen(move, width, 0)
        bottom_left = self._screen(move, 0, height)
        outline = QPainterPath()
        outline.setFillRule(Qt.FillRule.OddEvenFill)
        for ring in self._grid.rings or (((0, 0), (width, 0), (width, height), (0, height)),):
            if not ring:
                continue
            points = [self._screen(move, x, y) for x, y in ring]
            outline.moveTo(points[0])
            for point in points[1:]:
                outline.lineTo(point)
            outline.closeSubpath()
        small = self._blocks()
        if small.isNull() or small.width() <= 0 or small.height() <= 0:
            return


        place = QTransform(
            (top_right.x() - top_left.x()) / small.width(), (top_right.y() - top_left.y()) / small.width(),
            (bottom_left.x() - top_left.x()) / small.height(), (bottom_left.y() - top_left.y()) / small.height(),
            top_left.x(), top_left.y())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.setClipPath(outline)
        painter.setTransform(place, True)
        painter.drawImage(QPointF(0, 0), small)
        painter.restore()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = QColor("white")
        edge.setAlphaF(0.85)
        painter.setPen(QPen(edge, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)
        painter.restore()

    def updatePosition(self):  # noqa: N802
        self.setRect(self._canvas_rect())

    def remove(self) -> None:
        from ..core.qt_compat import qt_deleted
        if not qt_deleted(self._timer):
            self._timer.stop()
            try:
                self._timer.timeout.disconnect(self._tick)
            except (TypeError, RuntimeError):
                pass
        if qt_deleted(self._canvas):
            return
        scene = self._canvas.scene()
        if scene is not None and not qt_deleted(self):
            scene.removeItem(self)
            self._canvas.refresh()


def show(key: str, canvas, grid, source: QImage, estimated_s: float) -> None:

    hide(key)
    if canvas is None or source is None or source.isNull() or not grid.width or not grid.height:
        return
    try:
        _SHOWN[key] = _Mosaic(canvas, grid, source, estimated_s)
    except Exception as exc:  # noqa: BLE001
        _SHOWN.pop(key, None)
        log_warning(f"generate_image: map progress: {exc}")


def hide(key: str) -> None:
    item = _SHOWN.pop(key, None)
    if item is not None:
        try:
            item.remove()
        except RuntimeError:
            pass


def stop() -> None:

    for key in list(_SHOWN):
        hide(key)

