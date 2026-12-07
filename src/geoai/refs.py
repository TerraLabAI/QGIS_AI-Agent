# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import functools

from qgis.core import QgsMapRendererParallelJob, QgsMapSettings
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QObject, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QImage, QPixmap
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core.logger import log_warning
from ..ui.cards_click import _ClickRow
from ..ui.font_scale import scale_qss_font_px
from ..ui.style import FONT_BODY, FONT_HINT, HOVER, INK, INK_2, INSET, LINE, RADIUS_CHIP, WEIGHT_MEDIUM
from ..ui.widgets import ElidedLabel

LINE_THUMB = 20
LIST_THUMB = 36
_RENDER_SIDE = 108
_LINE_MAX = 2


def _tr(text: str) -> str:
    return QCoreApplication.translate("ImageSources", text)


def wanted(name: str, args) -> bool:
    return (name == "generate_image" and isinstance(args, dict)
            and str(args.get("action") or "generate") == "generate" and bool(args.get("references")))


def _cover(image: QImage | None, side: int) -> QPixmap | None:
    if image is None or image.isNull():
        return None
    dpr = 3
    scaled = image.scaled(side * dpr, side * dpr, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - side * dpr) // 2, (scaled.height() - side * dpr) // 2
    pixmap = QPixmap.fromImage(scaled.copy(x, y, side * dpr, side * dpr))
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def _tile(parent, side: int) -> QLabel:
    tile = QLabel(parent)
    tile.setFixedSize(side, side)
    tile.setScaledContents(False)
    radius = RADIUS_CHIP if side <= LINE_THUMB else RADIUS_CHIP + 2
    tile.setStyleSheet(f"background: {INSET}; border: 1px solid {LINE}; border-radius: {radius}px;")
    tile.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return tile


class Sources(QObject):


    rendered = pyqtSignal()

    def __init__(self, args: dict, parent=None):
        super().__init__(parent)
        self.items: list[dict] = []
        self._jobs: list = []
        self._read(args)

    def _read(self, args: dict) -> None:
        roles = None
        try:
            from . import tool

            preview = tool.preview(args, _RENDER_SIDE)
            roles = preview[3] if preview else None
        except Exception as exc:  # noqa: BLE001
            log_warning(f"generate_image sources: {exc}")
        if roles:
            self.items = [{"name": name, "base": role == "edited", "ids": list(ids), "image": None}
                          for name, role, _settings, ids in roles]
            from .cards import _retire_render_job
            for index, (_name, _role, settings, _ids) in enumerate(roles):


                job = QgsMapRendererParallelJob(QgsMapSettings(settings))
                job.finished.connect(functools.partial(self._done, index, job))
                self._jobs.append(job)
                job.start()
            self.destroyed.connect(lambda _obj=None, jobs=self._jobs: [_retire_render_job(j) for j in list(jobs)])
            return

        base = str(args.get("source") or "") or _tr("Visible layers")
        names = [str(n) for n in args.get("references") or []]
        self.items = [{"name": base, "base": True, "ids": [], "image": None}] + \
            [{"name": n, "base": False, "ids": [], "image": None} for n in names]

    def _done(self, index: int, job) -> None:
        if sip.isdeleted(self):
            return
        if job in self._jobs:
            self._jobs.remove(job)
        image = job.renderedImage()
        job.deleteLater()
        if index < len(self.items) and not image.isNull():
            self.items[index]["image"] = image
            self.rendered.emit()

    def count_text(self) -> str:
        return _tr("· {n} references").format(n=len(self.items))


class LineThumbs(QWidget):


    def __init__(self, sources: Sources, parent=None):
        super().__init__(parent)
        self._sources = sources
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._tiles = [_tile(self, LINE_THUMB) for _ in sources.items[:_LINE_MAX]]
        for tile in self._tiles:
            row.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        sources.rendered.connect(self._paint)
        self._paint()

    def _paint(self) -> None:
        for tile, item in zip(self._tiles, self._sources.items):
            pixmap = _cover(item["image"], LINE_THUMB)
            if pixmap is not None:
                tile.setPixmap(pixmap)


class SourceList(QWidget):


    def __init__(self, sources: Sources, parent=None):
        super().__init__(parent)
        self._sources = sources
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        self._tiles = []
        name_qss = scale_qss_font_px(f"font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {INK};"
                                     " background: transparent;")
        role_qss = scale_qss_font_px(f"font-size: {FONT_HINT}px; color: {INK_2}; background: transparent;")
        for item in sources.items:
            row = _ClickRow(self) if item["ids"] else QWidget(self)
            row.setObjectName("imageSource")
            row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            role = _tr("The base: the image starts from this layer") if item["base"] else \
                _tr("Reference: the image draws on it")
            if item["ids"]:
                row.setStyleSheet(f"QWidget#imageSource {{ background: transparent; border-radius: {RADIUS_CHIP}px; }}"
                                  f"QWidget#imageSource:hover {{ background: {HOVER}; }}")
                row.setAccessibleName(f"{item['name']}, {role}")
                row.setToolTip(_tr("Zoom to {name}").format(name=item["name"]))
                row.clicked.connect(lambda _checked=False, ids=item["ids"]: _zoom_to(ids))
            line = QHBoxLayout(row)
            line.setContentsMargins(4, 2, 4, 2)
            line.setSpacing(10)
            tile = _tile(row, LIST_THUMB)
            self._tiles.append(tile)
            line.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
            words = QVBoxLayout()
            words.setContentsMargins(0, 0, 0, 0)
            words.setSpacing(0)
            name = ElidedLabel(item["name"], row, Qt.TextElideMode.ElideRight)
            name.setStyleSheet(name_qss)
            tag = ElidedLabel(role, row, Qt.TextElideMode.ElideRight)
            tag.setStyleSheet(role_qss)
            for label in (name, tag):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                words.addWidget(label)
            line.addLayout(words, 1)
            col.addWidget(row)
        sources.rendered.connect(self._paint)
        self._paint()

    def _paint(self) -> None:
        for tile, item in zip(self._tiles, self._sources.items):
            pixmap = _cover(item["image"], LIST_THUMB)
            if pixmap is not None:
                tile.setPixmap(pixmap)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().sizeHint().height())


def _zoom_to(ids: list) -> None:
    from ..ui import map_preview

    map_preview.show_on_map({"layer_id": ids[0]})
