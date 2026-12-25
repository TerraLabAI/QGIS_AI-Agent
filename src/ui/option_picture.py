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

from ..core.qt_compat import qt_deleted
from ..core.render_jobs import render_jobs_for, retire_render_job
from .image_guard import cover_image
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
    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, px, px), radius * _DPR, radius * _DPR)
        painter.setClipPath(path)
        painter.drawImage(0, 0, cover_image(image, px, px))
    finally:
        painter.end()
    out.setDevicePixelRatio(_DPR)
    return out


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
        self._jobs = render_jobs_for(self)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)

        if self._passes == 2 and not self._jobs:
            self._start()

    def _start(self) -> None:
        self._passes -= 1


        job = QgsMapRendererParallelJob(self._settings)
        self._jobs.append(job)
        job.finished.connect(self._rendered)
        job.start()

    def _rendered(self) -> None:
        job = self._jobs.pop() if self._jobs else None
        if job is None:
            return
        if qt_deleted(self):
            retire_render_job(job)
            return
        image = job.renderedImage()
        job.deleteLater()
        if not image.isNull():
            self.setStyleSheet("QLabel#optionPicture { background: transparent; border: none; }")
            self.setPixmap(cover(image, SIDE, RADIUS_CONTROL))
        if self._passes > 0:
            self._start()
