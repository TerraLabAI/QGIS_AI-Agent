# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import functools

from qgis.core import (
    QgsCoordinateTransform,
    QgsMapRendererParallelJob,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
)
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QCoreApplication, QPointF, QRectF, QSizeF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qgis.utils import iface

from ..core.render_jobs import retire_render_job
from ..ui import lucide
from ..ui.cards_click import LabelButton
from ..ui.shared import format_reset_date
from ..ui.style import (
    CARD_PADDING,
    FONT_BODY,
    FONT_HINT,
    INK,
    INK_2,
    INK_3,
    INSET,
    LINE,
    RADIUS_CARD,
    RADIUS_CONTROL,
    RED,
    SURFACE,
    WEIGHT_MEDIUM,
)
from ..ui.widgets import ElidedLabel, IconButton
from . import place

_THUMB = 48

_SPOKEN = ("PROMPT_NOT_ALLOWED", "RATE_LIMITED", "NOT_ENABLED")


def _tr(text: str) -> str:
    return QCoreApplication.translate("ImageCard", text)


def _label(text: str, size: int, colour: str, weight: int = 400, parent=None) -> QLabel:
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setStyleSheet(f"color: {colour}; font-size: {size}px; font-weight: {weight}; background: transparent;")
    return label


class _Badge(QWidget):


    def __init__(self, glyph: str, colour: str, parent=None):
        super().__init__(parent)
        self.setFixedSize(56, 56)
        self._glyph, self._colour = glyph, colour

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(INSET))
        painter.drawEllipse(QRectF(0, 0, 56, 56))
        painter.translate(16, 16)
        lucide.render(painter, "lu." + self._glyph, QColor(self._colour), 24)
        painter.end()


def _thumbnail(path: str, dim: bool = False) -> QPixmap:

    side = _THUMB * 2
    image = place.read_rgba(path, side * 2)
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, side, side), RADIUS_CONTROL * 2, RADIUS_CONTROL * 2)
    painter.setClipPath(clip)
    painter.fillRect(0, 0, side, side, QColor(INSET))
    if not image.isNull():
        scaled = image.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
        painter.setOpacity(0.4 if dim else 1.0)
        painter.drawImage(QPointF((side - scaled.width()) / 2, (side - scaled.height()) / 2), scaled)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


class _Curtain(QgsMapCanvasItem):








    def __init__(self, canvas, layer_id: str):
        super().__init__(canvas)
        self._canvas, self._layer_id = canvas, layer_id
        self._before = QImage()
        self._split = 0.5
        self._job = None
        self._again = False
        self._dragging = False
        self.setZValue(1000)
        canvas.mapCanvasRefreshed.connect(self._render_before)
        canvas.viewport().installEventFilter(self._filter())
        self._render_before()

    def _filter(self):
        from qgis.PyQt.QtCore import QObject

        curtain = self

        class _Drag(QObject):
            def eventFilter(self, _obj, event):  # noqa: N802
                return curtain.mouse(event)

        self._drag = _Drag()
        return self._drag

    def mouse(self, event) -> bool:
        from qgis.PyQt.QtCore import QEvent

        kind = event.type()
        width = max(1, self._canvas.viewport().width())
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if abs(event.pos().x() - self._split * width) <= 16:
                self._dragging = True
                return True
        elif kind == QEvent.Type.MouseMove and self._dragging:
            self._split = min(1.0, max(0.0, event.pos().x() / width))
            self.update()
            return True
        elif kind == QEvent.Type.MouseButtonRelease and self._dragging:
            self._dragging = False
            return True
        return False

    def _render_before(self) -> None:
        from ..core.qt_compat import qt_deleted
        if qt_deleted(self) or qt_deleted(self._canvas):
            return
        if self._job is not None:
            self._again = True
            return
        self._again = False
        settings = self._canvas.mapSettings()
        settings.setLayers([layer for layer in self._canvas.layers() if layer.id() != self._layer_id])
        self._job_extent = settings.visibleExtent()
        self._job = QgsMapRendererParallelJob(settings)
        self._job.finished.connect(self._rendered)
        self._job.start()

    def _rendered(self) -> None:
        from ..core.qt_compat import qt_deleted
        job, self._job = self._job, None
        if job is None:
            return
        if qt_deleted(self) or qt_deleted(self._canvas):
            retire_render_job(job)
            return
        self._before = job.renderedImage()
        job.deleteLater()
        if self._again:
            self._render_before()
            return
        self.setRect(self._job_extent)
        self.update()

    def boundingRect(self):  # noqa: N802
        size = self._canvas.viewport().size()
        return QRectF(-self.pos(), QSizeF(size.width(), size.height()))

    def updatePosition(self):  # noqa: N802
        self.prepareGeometryChange()
        super().updatePosition()

    def _before_target(self, width: float, height: float) -> QRectF:

        rect = self.rect()
        if rect is None or rect.isEmpty() or self._canvas.rotation() != 0:
            return QRectF(0, 0, width, height)
        top_left = self.toCanvasCoordinates(QgsPointXY(rect.xMinimum(), rect.yMaximum()))
        bottom_right = self.toCanvasCoordinates(QgsPointXY(rect.xMaximum(), rect.yMinimum()))
        target = QRectF(top_left, bottom_right).normalized()
        return target if target.isValid() else QRectF(0, 0, width, height)

    def paint(self, painter, *_args):
        if self._before.isNull():
            return
        width, height = self._canvas.viewport().width(), self._canvas.viewport().height()
        x = self._split * width
        painter.translate(-self.pos())
        painter.save()
        painter.setClipRect(QRectF(0, 0, x, height))
        painter.drawImage(self._before_target(width, height), self._before, QRectF(self._before.rect()))
        painter.restore()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, height))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("white"))
        painter.drawEllipse(QPointF(x, height / 2), 14, 14)
        pen = QPen(QColor(INK), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        mid = height / 2
        for sign in (-1, 1):
            tip = x + sign * 8
            painter.drawLine(QPointF(x + sign * 3, mid), QPointF(tip, mid))
            painter.drawLine(QPointF(tip, mid), QPointF(tip - sign * 3, mid - 3))
            painter.drawLine(QPointF(tip, mid), QPointF(tip - sign * 3, mid + 3))

    def remove(self) -> None:
        from ..core.qt_compat import qt_deleted
        job, self._job = self._job, None
        if job is not None:
            retire_render_job(job)
        if qt_deleted(self._canvas):
            return
        try:
            self._canvas.mapCanvasRefreshed.disconnect(self._render_before)
        except (TypeError, RuntimeError):
            pass
        try:
            vp = self._canvas.viewport()
            if vp is not None:
                vp.removeEventFilter(self._drag)
        except RuntimeError:
            pass
        if not qt_deleted(self):
            scene = self._canvas.scene()
            if scene is not None:
                scene.removeItem(self)
        self._canvas.refresh()


class ImageCard(QWidget):


    regenerate = pyqtSignal(str)
    rated = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layer_id = ""
        self._path = ""
        self._name = ""
        self._curtain: _Curtain | None = None

        self._held: dict = {}
        self.destroyed.connect(functools.partial(_drop_curtain, self._held))
        self._rating = ""
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._frame = QFrame(self)
        self._frame.setObjectName("imageCard")
        self._frame.setStyleSheet(f"QFrame#imageCard {{ background: {SURFACE}; border: 1px solid {LINE};"
                                  f" border-radius: {RADIUS_CARD}px; }}")
        self._outer.addWidget(self._frame, 0, Qt.AlignmentFlag.AlignLeft)

    def _clear(self) -> None:
        old = self._frame.layout()
        if old is not None:
            while old.count():
                item = old.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
                elif item.layout() is not None:
                    _drop_layout(item.layout())
            QWidget().setLayout(old)

    def _notice(self, glyph: str, colour: str, title: str, line: str) -> None:

        self._clear()
        self._frame.setFixedWidth(220)
        column = QVBoxLayout(self._frame)
        column.setContentsMargins(CARD_PADDING, 0, CARD_PADDING, CARD_PADDING)
        column.setSpacing(2)
        area = QWidget(self._frame)
        area.setFixedHeight(120)
        centre = QHBoxLayout(area)
        centre.addWidget(_Badge(glyph, colour, area), 0, Qt.AlignmentFlag.AlignCenter)
        column.addWidget(area)
        heading = _label(title, FONT_BODY, INK, WEIGHT_MEDIUM, self._frame)
        heading.setWordWrap(True)
        column.addWidget(heading)
        detail = _label(line, FONT_HINT, INK_2, parent=self._frame)
        detail.setWordWrap(True)
        column.addWidget(detail)



    def finish(self, ok: bool, result, summary: str = "") -> None:
        result = result if isinstance(result, dict) else {}
        if ok and result.get("layer_id"):
            self._show_result(result)
            return
        code = str(result.get("code") or "")
        if code == "IMAGES_EXHAUSTED":
            line = _tr("{used} of {limit} used, back on {date}.").format(
                used=result.get("used", "?"), limit=result.get("limit", "?"),
                date=format_reset_date(str(result.get("period_end") or "")))
            self._notice("image", INK_3, _tr("No images left this month"), line)
            return
        if code == "PLACE_FAILED":
            self._notice("triangle-alert", RED, _tr("Image not added"),
                         _tr("It was counted, but its layer could not be added."))
            return
        spoken = str(result.get("_error") or "") if code in _SPOKEN else ""
        self._notice("triangle-alert", RED, _tr("Image failed"), spoken or _tr("Nothing was counted."))



    def _show_result(self, result: dict) -> None:
        self._layer_id = str(result.get("layer_id") or "")
        self._path = str(result.get("path") or "")
        self._name = str(result.get("layer_name") or "")
        self._clear()
        self._frame.setMinimumWidth(0)
        self._frame.setMaximumWidth(16777215)
        self._outer.setAlignment(self._frame, Qt.AlignmentFlag(0))
        row = QHBoxLayout(self._frame)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(10)
        self._thumb = QLabel()
        self._thumb.setFixedSize(_THUMB, _THUMB)
        self._thumb.setPixmap(_thumbnail(self._path))
        thumb = LabelButton(self._thumb, self._frame)
        thumb.setAccessibleName(_tr("Show the image on the map"))
        thumb.clicked.connect(self._zoom)
        row.addWidget(thumb)
        text = QVBoxLayout()
        text.setSpacing(2)

        prefix = QCoreApplication.translate("AIAgent", "AI image: {subject}").split("{subject}")[0]
        shown = self._name[len(prefix):] if self._name.startswith(prefix) else self._name
        self._title = ElidedLabel(shown[:1].upper() + shown[1:])
        self._title.setMinimumWidth(60)
        self._title.setStyleSheet(f"color: {INK}; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM};")
        name = LabelButton(self._title, self._frame)
        name.setAccessibleName(self._name)
        name.clicked.connect(self._zoom)
        ground = result.get("ground_resolution_m")
        self._line = _label(_tr("{m} m/px").format(m=_metres(ground)) if ground else "", FONT_HINT, INK_2,
                            parent=self._frame)
        self._ground_text = self._line.text()
        self._line.setMinimumWidth(self._line.sizeHint().width())
        text.addWidget(name)
        text.addWidget(self._line)
        row.addLayout(text, 1)
        self._icons = QWidget(self._frame)
        icons = QHBoxLayout(self._icons)
        icons.setContentsMargins(0, 0, 0, 0)
        icons.setSpacing(0)
        self._compare = IconButton(self._icons, "lu.columns-2", 16, _tr("Compare before and after on the map"))
        self._compare.clicked.connect(self._toggle_compare)
        again = IconButton(self._icons, "lu.refresh-cw", 16, _tr("Regenerate"))
        again.clicked.connect(lambda: self.regenerate.emit(self._name))
        self._thumbs = {"up": IconButton(self._icons, "lu.thumbs-up", 16, _tr("Good image")),
                        "down": IconButton(self._icons, "lu.thumbs-down", 16, _tr("Bad image"))}
        for rating, button in self._thumbs.items():
            button.clicked.connect(lambda _=False, r=rating: self._rate(r))
        for button in (self._compare, again, *self._thumbs.values()):
            icons.addWidget(button)
        row.addWidget(self._icons)
        self._restore = IconButton(self._frame, "lu.undo-2", 16, _tr("Put the layer back"))
        self._restore.clicked.connect(self._put_back)
        self._restore.hide()
        row.addWidget(self._restore)
        QgsProject.instance().layersWillBeRemoved.connect(self._on_layers_removed)

    def _rate(self, rating: str) -> None:
        self._rating = "" if rating == self._rating else rating
        for name, button in self._thumbs.items():
            button.setProperty("active", name == self._rating)
            button.style().unpolish(button)
            button.style().polish(button)
        self.rated.emit(self._rating)

    def _layer(self):
        return QgsProject.instance().mapLayer(self._layer_id) if self._layer_id else None

    def _zoom(self, _checked=False) -> None:
        layer = self._layer()
        if layer is None:
            return
        canvas = iface.mapCanvas() if iface is not None else None
        if canvas is None:
            return
        extent = layer.extent()
        if extent.isNull() or extent.isEmpty():
            return
        try:
            move = QgsCoordinateTransform(layer.crs(), canvas.mapSettings().destinationCrs(), QgsProject.instance())
            canvas.setExtent(move.transformBoundingBox(extent))
            canvas.refresh()
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"Zoom to {layer.name()} failed: {exc}")

    def _toggle_compare(self) -> None:
        if self._curtain is not None:
            self._end_compare()
            return
        if self._layer() is None:
            return
        canvas = iface.mapCanvas() if iface is not None else None
        if canvas is None:
            return
        self._curtain = self._held["curtain"] = _Curtain(canvas, self._layer_id)
        self._compare.setProperty("active", True)
        self._compare.style().unpolish(self._compare)
        self._compare.style().polish(self._compare)

    def _end_compare(self) -> None:
        if self._curtain is not None:
            self._curtain.remove()
            self._curtain = None
            self._held.clear()
        self._compare.setProperty("active", False)
        self._compare.style().unpolish(self._compare)
        self._compare.style().polish(self._compare)

    def _on_layers_removed(self, ids) -> None:
        if self._layer_id not in list(ids or []):
            return
        self._end_compare()
        self._thumb.setPixmap(_thumbnail(self._path, dim=True))
        self._line.setText(_tr("Layer removed"))
        self._line.setMinimumWidth(self._line.sizeHint().width())
        self._icons.hide()
        self._restore.show()

    def _put_back(self) -> None:
        layer = QgsRasterLayer(self._path, self._name, "gdal")
        if not layer.isValid():
            return
        self._layer_id = place.put_back(layer)
        self._thumb.setPixmap(_thumbnail(self._path))
        self._line.setText(self._ground_text)
        self._restore.hide()
        self._icons.show()

    def closeEvent(self, event):  # noqa: N802
        self.release()
        super().closeEvent(event)

    def release(self) -> None:

        if self._curtain is not None:
            self._end_compare()
        try:
            QgsProject.instance().layersWillBeRemoved.disconnect(self._on_layers_removed)
        except (TypeError, RuntimeError):
            pass


def _drop_curtain(held: dict, *_args) -> None:
    curtain = held.pop("curtain", None)
    if curtain is not None:
        curtain.remove()


def _metres(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    from qgis.PyQt.QtCore import QLocale

    return QLocale().toString(number, "f", 2 if number < 10 else 1)


def _drop_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _drop_layout(item.layout())
