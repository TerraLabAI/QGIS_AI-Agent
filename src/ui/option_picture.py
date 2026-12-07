# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import re

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsProject,
    QgsRectangle,
)
from qgis.PyQt.QtCore import QRectF, QSize, Qt
from qgis.PyQt.QtGui import QImage, QPainter, QPainterPath, QPixmap
from qgis.PyQt.QtWidgets import QLabel

from .style import INSET, LINE, RADIUS_CONTROL

SIDE = 44
_DPR = 3
_NUMBER = r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*"
_EXTENT = re.compile(r"^" + ",".join([_NUMBER] * 4) + r"(?:(EPSG:\d+))?\s*$", re.IGNORECASE)


def _canvas():
    try:
        from qgis.utils import iface
        return iface.mapCanvas() if iface is not None else None
    except (ImportError, AttributeError, RuntimeError):
        return None


def _layer(spec: str):
    project = QgsProject.instance()
    layer = project.mapLayer(spec)
    if layer is not None:
        return layer
    found = project.mapLayersByName(spec)
    return found[0] if len(found) == 1 else None


def settings_for(spec: str) -> QgsMapSettings | None:


    from ..core.layer_order import source_gone
    from ..core.qt_compat import qt_deleted

    spec = " ".join(str(spec or "").split())
    canvas = _canvas()
    if not spec or canvas is None or qt_deleted(canvas):
        return None
    settings = QgsMapSettings(canvas.mapSettings())
    target = settings.destinationCrs()
    if spec.lower() == "view":
        extent = settings.visibleExtent()
    else:
        match = _EXTENT.match(spec)
        if match:
            xmin, ymin, xmax, ymax = (float(v) for v in match.groups()[:4])
            source = QgsCoordinateReferenceSystem(match.group(5)) if match.group(5) else target
            extent = QgsRectangle(xmin, ymin, xmax, ymax)
        else:
            layer = _layer(spec)
            if layer is None or qt_deleted(layer) or source_gone(layer):
                return None
            source, extent = layer.crs(), layer.extent()
            shown = settings.layers()
            if layer not in shown:
                settings.setLayers([layer, *shown])
        if not source.isValid():
            return None
        if source != target:
            try:
                extent = QgsCoordinateTransform(source, target, QgsProject.instance()).transformBoundingBox(extent)
            except Exception:  # noqa: BLE001
                return None
        if extent.width() == 0 or extent.height() == 0:

            extent = extent.buffered(max(extent.width(), extent.height(), settings.mapUnitsPerPixel() * 40))
        extent.scale(1.08)
    if extent.isEmpty():
        return None
    settings.setExtent(extent)
    settings.setOutputSize(QSize(SIDE * _DPR, SIDE * _DPR))
    settings.setDevicePixelRatio(1.0)
    return settings


def cover(image: QImage, side: int, radius: float = 0.0) -> QPixmap:

    px = side * _DPR
    scaled = image.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - px) // 2, (scaled.height() - px) // 2
    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, px, px), radius * _DPR, radius * _DPR)
        painter.setClipPath(path)
        painter.drawImage(0, 0, scaled, x, y, px, px)
    finally:
        painter.end()
    out.setDevicePixelRatio(_DPR)
    return out


_RETIRED_JOBS: set = set()


def _retire_job(job) -> None:

    if job is None:
        return
    try:
        job.setParent(None)
    except RuntimeError:
        return
    _RETIRED_JOBS.add(job)

    def _done(j=job):
        _RETIRED_JOBS.discard(j)
        try:
            j.deleteLater()
        except RuntimeError:
            pass

    try:
        job.finished.disconnect()
    except (TypeError, RuntimeError):
        pass
    try:
        job.finished.connect(_done)
        if job.isActive():
            job.cancelWithoutBlocking()
        else:
            _done()
    except RuntimeError:
        _RETIRED_JOBS.discard(job)


class OptionPicture(QLabel):


    def __init__(self, settings: QgsMapSettings, parent=None):
        super().__init__(parent)
        self.setObjectName("optionPicture")
        self.setFixedSize(SIDE, SIDE)
        self.setStyleSheet(f"QLabel#optionPicture {{ background: {INSET}; border: 1px solid {LINE};"
                           f" border-radius: {RADIUS_CONTROL}px; }}")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._settings = settings


        self._passes = 2
        self._job = None
        self.destroyed.connect(self._retire_current)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)

        if self._passes == 2 and self._job is None:
            self._start()

    def _retire_current(self, *_args) -> None:
        job, self._job = self._job, None
        self._passes = 0
        if job is not None:
            _retire_job(job)

    def _start(self) -> None:
        self._passes -= 1


        self._job = QgsMapRendererParallelJob(self._settings)
        self._job.finished.connect(self._rendered)
        self._job.start()

    def _rendered(self) -> None:
        from ..core.qt_compat import qt_deleted

        job, self._job = self._job, None
        if job is None:
            return
        if qt_deleted(self):
            _retire_job(job)
            return
        image = job.renderedImage()
        job.deleteLater()
        if not image.isNull():
            self.setStyleSheet("QLabel#optionPicture { background: transparent; border: none; }")
            self.setPixmap(cover(image, SIDE, RADIUS_CONTROL))
        if self._passes > 0:
            self._start()
