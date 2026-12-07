# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import functools

from qgis.core import QgsCoordinateTransform, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRectangle
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QCoreApplication, QItemSelectionModel, QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget
from qgis.utils import iface

from ..core import zone_of_interest
from ..core.logger import log_warning
from ..ui import lucide
from ..ui.cards_click import _ClickRow
from ..ui.style import FONT_BASE, FONT_HINT, HOVER, INK, INK_2, INK_3, INSET, LINE, SPACE_CARD, SURFACE, WEIGHT_MEDIUM
from ..ui.widgets import ChatLabel, ElidedLabel
from . import markup

_THUMB = 72
_PREVIEW_SIDE = 1024

_ROLE_THUMB = 20
_ROLE_SIDE = 256


def _tr(text: str) -> str:
    return QCoreApplication.translate("ImageAsk", text)


class _ZoneBox(QgsMapCanvasItem):



    def __init__(self, canvas, grid, held: bool = False):
        super().__init__(canvas)
        self._canvas, self._grid, self._held = canvas, grid, held
        self.setZValue(890)
        self.updatePosition()

    def _move(self):
        target = self._canvas.mapSettings().destinationCrs()
        source = self._grid.crs
        return None if source == target else QgsCoordinateTransform(source, target, QgsProject.instance())

    def _box(self) -> QgsRectangle:
        move = self._move()
        rect = QgsRectangle(*self._grid.extent)
        return move.transformBoundingBox(rect) if move is not None else rect

    def _point(self, move, px, py) -> QPointF:
        from qgis.core import QgsPointXY

        xmin, ymin, xmax, ymax = self._grid.extent
        point = QgsPointXY(xmin + px / self._grid.width * (xmax - xmin), ymax - py / self._grid.height * (ymax - ymin))
        if move is not None:
            point = move.transform(point)
        return self.toCanvasCoordinates(point) - self.pos()

    def paint(self, painter, *_args):
        if not self._grid.rings or (self._held and self._zone_layer_shown()):
            return
        move = self._move()
        path = QPainterPath()
        for ring in self._grid.rings:
            points = [self._point(move, x, y) for x, y in ring]
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
            path.closeSubpath()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(zone_of_interest.ZONE_COLOR), 2.3, Qt.PenStyle.DashLine,
                            Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        painter.restore()

    def _zone_layer_shown(self) -> bool:
        layer = zone_of_interest.zone_layer()
        return layer is not None and layer in self._canvas.layers()

    def updatePosition(self):  # noqa: N802
        self.setRect(self._box())

    def remove(self) -> None:
        scene = self._canvas.scene()
        if scene is not None:
            scene.removeItem(self)
            self._canvas.refresh()


def _show_layers(ids: list) -> None:


    layers = [layer for layer in (QgsProject.instance().mapLayer(i) for i in ids) if layer is not None]
    if not layers or iface is None:
        return
    view = iface.layerTreeView()
    if view is not None:
        picked = []
        for layer in layers:
            view.setCurrentLayer(layer)
            picked.append(view.currentIndex())
        view.setCurrentLayer(layers[0])
        for index in picked[1:]:
            view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.Select
                                         | QItemSelectionModel.SelectionFlag.Rows)
        view.scrollTo(view.currentIndex())
    iface.setActiveLayer(layers[0])
    from ..ui.map_preview import flash_native

    flash_native(layers[0].id())


def _cover(image: QImage, side: int) -> QPixmap:

    dpr = 3
    scaled = image.scaled(side * dpr, side * dpr, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - side * dpr) // 2, (scaled.height() - side * dpr) // 2
    pixmap = QPixmap.fromImage(scaled.copy(x, y, side * dpr, side * dpr))
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def _drop_zone(zone, *_args) -> None:
    try:
        zone.remove()
    except RuntimeError:
        pass


class ImageAsk(QWidget):




    def __init__(self, args: dict, parent=None, title: str = "", tile: QWidget | None = None):
        super().__init__(parent)
        self._args = dict(args)
        self._marks: dict = {}
        self._key = ""
        self._grid = None
        self._picture: QImage | None = None
        self._rings: list = []
        self._job = None
        self._zone = None
        self._dialog = None
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)
        top = QHBoxLayout()
        top.setSpacing(SPACE_CARD + 4)
        self.thumb = QToolButton(self)
        self.thumb.setObjectName("agentImageMarkup")
        self.thumb.setFixedSize(_THUMB, _THUMB)
        self.thumb.setIconSize(QSize(_THUMB, _THUMB))
        self.thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.thumb.setAccessibleName(_tr("Mark up the zone"))
        self.thumb.setToolTip(_tr("Draw or comment on the zone before generating"))
        self.thumb.setStyleSheet(f"QToolButton {{ background: {INSET}; border: 1px solid {LINE};"
                                 " border-radius: 8px; }")
        self.thumb.clicked.connect(self._open_markup)
        top.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)

        head = _ClickRow(self)
        head.setObjectName("imageZoneTitle")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        head.setStyleSheet(f"QWidget#imageZoneTitle {{ background: transparent; border-radius: 4px; }}"
                           f"QWidget#imageZoneTitle:hover {{ background: {HOVER}; }}")
        head.setAccessibleName(_tr("Show the zone on the map"))
        head.setToolTip(_tr("Show the zone on the map"))
        head_box = QHBoxLayout(head)
        head_box.setContentsMargins(2, 1, 4, 1)
        head_box.setSpacing(6)
        if tile is not None:
            tile.setParent(head)
            tile.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            head_box.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        title = QLabel(title or _tr("Generate an image"), head)
        title.setObjectName("askText")
        title.setStyleSheet(f"color: {INK}; font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM};"
                            " background: transparent;")
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        head_box.addWidget(title, 1)
        head.clicked.connect(self._show_zone)
        words.addWidget(head)
        self._facts = QLabel("", self)
        self._facts.setStyleSheet(f"color: {INK_2}; font-size: {FONT_HINT}px; background: transparent;")
        words.addWidget(self._facts)
        self._marks_line = QLabel("", self)
        self._marks_line.setStyleSheet(f"color: {INK_2}; font-size: {FONT_HINT}px; background: transparent;")
        self._marks_line.hide()
        words.addWidget(self._marks_line)
        self._roles_box = QVBoxLayout()
        self._roles_box.setSpacing(4)
        words.addLayout(self._roles_box)
        words.addStretch(1)
        top.addLayout(words, 1)
        col.addLayout(top)
        prompt = ChatLabel(str(self._args.get("prompt") or ""), self, wrap=True, selectable=True)
        prompt.setObjectName("imagePrompt")
        prompt.setStyleSheet(f"color: {INK}; font-size: {FONT_BASE}px; background: transparent;")
        col.addWidget(prompt)
        self._roles: list = []
        self._role_jobs: list = []
        self._paint_thumb()
        self._start()



    def _start(self) -> None:
        from .tool import preview

        try:
            planned = preview(self._args, _PREVIEW_SIDE)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"generate_image card: no preview: {exc}")
            planned = None
        if planned is None:
            self.thumb.setEnabled(False)
            return
        self._grid, settings, facts, roles = planned
        self._facts.setText(facts)
        self._show_roles(roles)
        canvas = iface.mapCanvas() if iface is not None else None
        if canvas is not None:
            self._zone = _ZoneBox(canvas, self._grid, held=bool(self._args.get("use_zone")))

            self.destroyed.connect(functools.partial(_drop_zone, self._zone))
            from ..core import follow

            follow.move_to(self._zone._box(), canvas)
        self._job = QgsMapRendererParallelJob(settings)
        self._job.finished.connect(self._rendered)
        self._job.start()

    def _show_zone(self, *_args) -> None:

        if self._grid is None:
            return
        from qgis.core import QgsGeometry, QgsPointXY

        from ..ui.map_preview import show_shape

        xmin, ymin, xmax, ymax = self._grid.extent
        sx, sy = (xmax - xmin) / self._grid.width, (ymax - ymin) / self._grid.height
        rings = self._grid.rings or (((0, 0), (self._grid.width, 0), (self._grid.width, self._grid.height),
                                      (0, self._grid.height), (0, 0)),)
        shapes = [QgsGeometry.fromPolygonXY([[QgsPointXY(xmin + x * sx, ymax - y * sy) for x, y in ring]])
                  for ring in rings]
        show_shape(shapes, self._grid.crs)

    def _show_roles(self, roles: list) -> None:


        self._roles = [{"name": name, "role": role, "ids": ids, "image": None, "label": None}
                       for name, role, _settings, ids in roles]
        for role in self._roles:
            row = _ClickRow(self)
            row.setObjectName("imageRole")
            row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            row.setStyleSheet(f"QWidget#imageRole {{ background: transparent; border-radius: 4px; }}"
                              f"QWidget#imageRole:hover {{ background: {HOVER}; }}")
            kind = _tr("Edited") if role["role"] == "edited" else _tr("Guide")
            row.setAccessibleName(f"{kind} {role['name']}")
            row.setToolTip(_tr("Show {name} in the Layers panel").format(name=role["name"]))
            box = QHBoxLayout(row)
            box.setContentsMargins(2, 1, 4, 1)
            box.setSpacing(6)
            picture = QLabel(row)
            picture.setFixedSize(_ROLE_THUMB, _ROLE_THUMB)
            picture.setStyleSheet(f"background: {INSET}; border: 1px solid {LINE}; border-radius: 4px;")
            role["label"] = picture

            tag = QLabel(kind, row)
            tag.setStyleSheet(f"font-size: {FONT_HINT}px; color: {INK_3}; background: transparent;")
            text = ElidedLabel(role["name"], row, Qt.TextElideMode.ElideMiddle)
            text.setStyleSheet(f"font-size: {FONT_HINT}px; color: {INK}; background: transparent;")
            for child in (picture, tag, text):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            box.addWidget(picture, 0, Qt.AlignmentFlag.AlignVCenter)
            box.addWidget(tag, 0)
            box.addWidget(text, 1)
            row.clicked.connect(lambda _checked=False, ids=role["ids"]: _show_layers(ids))
            self._roles_box.addWidget(row)
        for index, (_name, _role, settings, _ids) in enumerate(roles):
            small = QgsMapSettings(settings)
            small.setOutputSize(self._grid_size(_ROLE_SIDE))
            job = QgsMapRendererParallelJob(small)
            job.finished.connect(functools.partial(self._role_rendered, index, job))
            self._role_jobs.append(job)
            job.start()

    def _grid_size(self, long_side: int) -> QSize:
        width, height = self._grid.scaled(long_side)
        return QSize(width, height)

    def _role_rendered(self, index: int, job) -> None:
        from ..core.qt_compat import qt_deleted
        if qt_deleted(self):
            from .cards import _retire_render_job
            _retire_render_job(job)
            return
        if job in self._role_jobs:
            self._role_jobs.remove(job)
        image = job.renderedImage()
        job.deleteLater()
        if image.isNull() or index >= len(self._roles):
            return
        role = self._roles[index]
        role["image"] = image
        if role["label"] is not None and not qt_deleted(role["label"]):
            role["label"].setPixmap(_cover(image, _ROLE_THUMB))

    def roles(self) -> list:

        return [(r["name"], r["role"], r["image"]) for r in self._roles]

    def _rendered(self) -> None:
        from ..core.qt_compat import qt_deleted
        job, self._job = self._job, None
        if job is None:
            return
        if qt_deleted(self):
            from .cards import _retire_render_job
            _retire_render_job(job)
            return
        image = job.renderedImage()
        job.deleteLater()
        if image.isNull() or self._grid is None:
            return
        factor = image.width() / max(1, self._grid.width)
        rings = [[(x * factor, y * factor) for x, y in ring] for ring in self._grid.rings]
        self._picture = markup.cutout(image, rings)
        self._rings = rings
        self._paint_thumb()

    def _paint_thumb(self) -> None:
        dpr = 3
        pixmap = QPixmap(_THUMB * dpr, _THUMB * dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            area = QRectF(0, 0, _THUMB * dpr, _THUMB * dpr)
            if self._picture is not None:
                shown = markup.paint(self._picture, self._marks, self._rings) if self._marks else self._picture
                if shown is not None and not shown.isNull() and shown.width() > 0 and shown.height() > 0:

                    k = max(area.width() / shown.width(), area.height() / shown.height())
                    w, h = shown.width() * k, shown.height() * k
                    clip = QPainterPath()
                    clip.addRoundedRect(area, 8 * dpr, 8 * dpr)
                    p.setClipPath(clip)
                    p.drawImage(QRectF((area.width() - w) / 2, (area.height() - h) / 2, w, h), shown)
                    p.setClipping(False)
            badge = QRectF(area.right() - 24 * dpr, area.bottom() - 24 * dpr, 20 * dpr, 20 * dpr)
            p.setPen(QPen(QColor(LINE), dpr))
            p.setBrush(QColor(SURFACE))
            p.drawEllipse(badge)
            p.save()
            p.translate(badge.left() + 4 * dpr, badge.top() + 4 * dpr)
            lucide.render(p, lucide.PREFIX + "pencil", QColor(INK), 12 * dpr)
            p.restore()
        finally:
            p.end()
        pixmap.setDevicePixelRatio(dpr)
        self.thumb.setIcon(QIcon(pixmap))



    def _open_markup(self, _checked=False) -> None:
        if self._picture is None:
            return
        dialog = markup.MarkupDialog(self._picture, self._rings, self._marks, self.window(),
                                     sources=[s for s in self.roles() if s[2] is not None])
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.marked.connect(self._take_marks)
        self._dialog = dialog
        dialog.open()

    def _take_marks(self, marks: dict) -> None:
        strokes, comments = markup.count(marks)
        self._marks = marks if strokes or comments else {}
        self._key = ""
        parts = []
        if strokes:
            parts.append(_tr("{n} marks").format(n=strokes) if strokes > 1 else _tr("1 mark"))
        if comments:
            parts.append(_tr("{n} comments").format(n=comments) if comments > 1 else _tr("1 comment"))
        self._marks_line.setText(" · ".join(parts))
        self._marks_line.setVisible(bool(parts))
        self._paint_thumb()

    def edits(self) -> dict:

        if not self._marks:
            return {}
        if not self._key:
            self._key = markup.keep(self._marks)
        return {"markup": self._key}

    def close_ask(self) -> None:

        from .cards import _retire_render_job
        if self._zone is not None:
            try:
                self._zone.remove()
            except RuntimeError:
                pass
            self._zone = None
        for job in self._role_jobs:
            _retire_render_job(job)
        self._role_jobs = []
        if self._job is not None:
            _retire_render_job(self._job)
            self._job = None
        if self._dialog is not None:
            try:
                self._dialog.close()
            except RuntimeError:
                pass
            self._dialog = None

    def closeEvent(self, event) -> None:  # noqa: N802
        self.close_ask()
        super().closeEvent(event)
