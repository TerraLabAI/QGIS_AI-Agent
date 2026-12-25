# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

from qgis.PyQt.QtCore import QPoint, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from qgis.PyQt.QtGui import (
    QCursor,
    QFont,
    QFontMetrics,
    QPainter,
    QStandardItem,
    QStandardItemModel,
)
from qgis.PyQt.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ..core.host_platform import prefers_reduced_motion
from ..core.i18n import layout_direction
from ..core.numbers import as_float
from .cards_click import RowButtons
from .font_scale import scale_px_length, scale_qss_font_px, widget_pixel_ratio
from .icons import has_glyph, icon_for, pixmap_for
from .layer_icons import layer_icon
from .mention_search import FILES, SKILL, SOURCE, TOOL
from .shared import event_pos, keep_on_screen, screen_area_at
from .style import (
    _COMPLETER_POPUP_QSS,
    EASE_ENTER,
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    INK,
    INK_2,
    INK_3,
    LINE,
    LINE_STRONG,
    MONO_FAMILY,
    MOTION_POP_MS,
    RADIUS_CARD,
    RADIUS_CONTROL,
    SURFACE,
    hover_pill,
    medium_font_weight,
    paint_shadow,
    qcolor,
)
from .widgets import plain_tip





SHEET_WIDTH = 420
_SHEET_MIN_WIDTH = 240
_SHEET_MAX_WIDTH = 560
_SHEET_PAD = 6
_SHEET_GAP = 6
_SHADOW = 16
_MAX_VISIBLE_ROWS = 8
_ROW_HEIGHT = 36
_ROW_RADIUS = RADIUS_CONTROL
_ROW_PAD = 8
_GLYPH = 16


_MARK = 20
_MARK_RADIUS = 5
_MARK_INSET = 2
_GLYPH_GAP = 10
_DETAIL_GAP = 8
_DEPTH_INDENT = 14
_ROW_SLACK = 6
_POP_RISE = 4

_POPUP_KEYS = None

_SHEET_QSS = scale_qss_font_px(
    f"QFrame#mentionSheet {{ background: {SURFACE}; border: 1px solid {LINE_STRONG};"
    f" border-radius: {RADIUS_CARD}px; }}"
    f"QFrame#mentionRule {{ background: {LINE}; border: none; max-height: 1px; min-height: 1px; }}"
    f"QLabel#mentionFooter {{ font-size: {FONT_HINT}px; color: {INK_3};"
    " background: transparent; border: none; padding: 8px 8px 4px 8px; }"
) + _COMPLETER_POPUP_QSS + (

    "QListView#qt_rubberband { background: transparent; border: none; padding: 0; }"
)


def popup_keys():

    global _POPUP_KEYS
    if _POPUP_KEYS is None:
        _POPUP_KEYS = (
            Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Escape,
            Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
        )
    return _POPUP_KEYS


def _font(base: QFont, px: int, weight: int = 400, mono: bool = False) -> QFont:

    font = QFont(base)
    if mono:
        families = [f.strip().strip("'") for f in MONO_FAMILY.split(",")]
        font.setFamilies(families)
        font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPixelSize(scale_px_length(px))
    font.setWeight(medium_font_weight() if weight >= 500 else QFont.Weight.Normal)
    return font


class _SheetDelegate(QStyledItemDelegate):












    def __init__(self, parent, marks):
        super().__init__(parent)
        self._marks = marks

    def paint(self, painter, option, index):  # noqa: N802
        data = index.data(Qt.ItemDataRole.UserRole)
        data = data if isinstance(data, dict) else {}
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        rect = QRectF(opt.rect)
        if data.get("kind") == "header":
            self._paint_header(painter, opt, rect)
            return
        depth = int(data.get("depth") or 0)
        if depth:
            rect = rect.adjusted(min(depth, 4) * _DEPTH_INDENT, 0, 0, 0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        states = QStyle.StateFlag
        if opt.state & states.State_Selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(hover_pill())
            painter.drawRoundedRect(QRectF(opt.rect), _ROW_RADIUS, _ROW_RADIUS)
        left = rect.left() + _ROW_PAD
        mark = self._marks(data) if data.get("kind") in (SKILL, SOURCE, TOOL) else None
        if mark is not None:
            painter.drawPixmap(int(left), int(round(rect.center().y() - _MARK / 2.0)), mark)
        elif not opt.icon.isNull():
            top = rect.center().y() - _GLYPH / 2.0
            opt.icon.paint(painter, int(left + (_MARK - _GLYPH) / 2), int(top), _GLYPH, _GLYPH)
        left += _MARK + _GLYPH_GAP
        edge = rect.right() - _ROW_PAD
        name_font = _font(opt.font, FONT_BASE, 500)
        detail_font = _font(opt.font, FONT_BODY)
        name_metrics = QFontMetrics(name_font)
        detail_metrics = QFontMetrics(detail_font)
        detail = str(data.get("detail") or "")
        room = max(40.0, edge - left)
        detail_width = detail_metrics.horizontalAdvance(detail) if detail else 0
        if detail:

            detail_alloc = min(detail_width, max(0.0, room * 0.40 - _DETAIL_GAP))
            name_room = max(room * 0.60, room - detail_alloc - _DETAIL_GAP)
        else:
            name_room = room


        elide = (Qt.TextElideMode.ElideMiddle if str(data.get("kind") or "") in ("layer", FILES)
                 else Qt.TextElideMode.ElideRight)
        name = name_metrics.elidedText(opt.text, elide, int(name_room))
        painter.setFont(name_font)
        painter.setPen(qcolor(INK))
        painter.drawText(QRectF(left, rect.top(), name_room, rect.height()),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), name)
        if detail:
            start = left + name_metrics.horizontalAdvance(name) + _DETAIL_GAP
            painter.setFont(detail_font)
            painter.setPen(qcolor(INK_2))
            painter.drawText(QRectF(start, rect.top(), max(0.0, edge - start), rect.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             detail_metrics.elidedText(detail, Qt.TextElideMode.ElideRight,
                                                       int(max(0.0, edge - start))))
        painter.restore()

    def _paint_header(self, painter, opt, rect) -> None:

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = _font(opt.font, FONT_BODY)
        painter.setFont(font)
        painter.setPen(qcolor(INK_3))
        left = rect.left() + _ROW_PAD
        metrics = QFontMetrics(font)
        room = max(40.0, rect.right() - _ROW_PAD - left)
        painter.drawText(QRectF(left, rect.top(), room, rect.height() - 4),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                         metrics.elidedText(opt.text, Qt.TextElideMode.ElideRight, int(room)))
        painter.restore()

    def sizeHint(self, option, index):  # noqa: N802
        hint = super().sizeHint(option, index)
        hint.setHeight(scale_px_length(_ROW_HEIGHT))
        return hint


class _SheetView(QListView):









    picked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setIconSize(QSize(_GLYPH, _GLYPH))
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self._rest = QPoint()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._rest = QCursor.pos()

    def mouseMoveEvent(self, event):  # noqa: N802

        at = self.viewport().mapToGlobal(event_pos(event))
        if at == self._rest:
            return
        self._rest = at
        index = self.indexAt(event_pos(event))
        if index.isValid() and index != self.currentIndex() and index.flags() & Qt.ItemFlag.ItemIsSelectable:
            self.setCurrentIndex(index)

    def mouseReleaseEvent(self, event):  # noqa: N802
        index = self.indexAt(event_pos(event))
        if event.button() == Qt.MouseButton.LeftButton and index.isValid():
            self.picked.emit(index)
            return
        super().mouseReleaseEvent(event)


class MentionSheet(QWidget):










    picked = pyqtSignal(object)

    def __init__(self, owner: QWidget):
        super().__init__(owner, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setLayoutDirection(layout_direction())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("mentionSheetHost")
        self.setFocusProxy(owner)
        self._owner = owner
        self._model = QStandardItemModel(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        outer.setSpacing(0)
        self._frame = QFrame(self)
        self._frame.setObjectName("mentionSheet")
        self._frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._frame.setStyleSheet(_SHEET_QSS)
        outer.addWidget(self._frame)
        col = QVBoxLayout(self._frame)
        col.setContentsMargins(_SHEET_PAD, _SHEET_PAD, _SHEET_PAD, _SHEET_PAD)
        col.setSpacing(_SHEET_GAP)
        self._view = _SheetView(self._frame)
        self._view.setModel(self._model)


        self._mark_cache: dict = {}
        self._delegate = _SheetDelegate(self._view, self._mark)
        self._view.setItemDelegate(self._delegate)
        self._view.picked.connect(self._on_picked)
        self._row_buttons = RowButtons(self._view, self._frame, self._on_picked, visible_only=True)
        col.addWidget(self._view, 1)
        self._rule = QFrame(self._frame)
        self._rule.setObjectName("mentionRule")
        self._rule.setFrameShape(QFrame.Shape.NoFrame)
        col.addWidget(self._rule)
        self._footer = QLabel(self._frame)
        self._footer.setObjectName("mentionFooter")
        col.addWidget(self._footer)
        self._pop = QVariantAnimation(self)
        self._pop.setDuration(MOTION_POP_MS)
        self._pop.setEasingCurve(EASE_ENTER)
        self._pop.valueChanged.connect(self._on_pop)
        self._final = QPoint()
        self._rise = _POP_RISE

        self._mark_repaint = QTimer(self)
        self._mark_repaint.setSingleShot(True)
        self._mark_repaint.setInterval(60)
        self._mark_repaint.timeout.connect(self._view.viewport().update)
        from .library.pictures import store

        store().ready.connect(self._on_mark_ready)

    def _mark(self, data: dict):

        ratio = widget_pixel_ratio(self)
        if data.get("kind") in (SKILL, TOOL):
            glyph = str(data.get("glyph") or "lu.sparkles")
            tone = str(data.get("tone") or "neutral")
            tkey = ("tool", glyph, tone, round(ratio, 3))
            cached = self._mark_cache.get(tkey)
            if cached is not None:
                return cached[0]
            pixmap = self._tool_mark(glyph, tone, ratio)
            self._mark_cache[tkey] = (pixmap, frozenset())
            return pixmap
        row = data.get("mark")
        if not isinstance(row, dict):
            row = {"id": data.get("value"), "glyph": data.get("glyph")}
        key = (str(row.get("id") or ""), round(ratio, 3))
        cached = self._mark_cache.get(key)
        if cached is not None:
            return cached[0]
        from .library.pictures import mark_urls, square_mark_pixmap

        urls = mark_urls(row)
        if urls:
            pixmap = square_mark_pixmap(row, "", _MARK, ratio, _MARK_RADIUS, _MARK_INSET)
        else:

            from .source_marks import source_mark_pixmap

            pixmap = source_mark_pixmap(key[0], _MARK, ratio, round_=False,
                                        glyph=str(row.get("glyph") or ""), tinted=True)
        self._mark_cache[key] = (pixmap, frozenset(urls))
        return pixmap

    def _tool_mark(self, glyph: str, tone: str, ratio: float):

        from qgis.PyQt.QtGui import QColor, QPixmap

        from . import tokens
        from .style import DARK_UI

        tags = tokens.TAGS_DARK if DARK_UI else tokens.TAGS_LIGHT
        ground, ink = tags.get(tone) or tags["neutral"]
        side = max(1, round(_MARK * ratio))
        pm = QPixmap(side, side)
        pm.setDevicePixelRatio(ratio)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(ground))
            painter.drawRoundedRect(QRectF(0, 0, _MARK, _MARK), _MARK_RADIUS, _MARK_RADIUS)
            name = glyph if has_glyph(glyph) else "lu.sparkles"
            gpm = pixmap_for(self, name, 12, QColor(ink))
            if not gpm.isNull():
                off = (_MARK - 12) / 2.0
                painter.drawPixmap(QPoint(round(off), round(off)), gpm)
        finally:
            painter.end()
        return pm

    def _on_mark_ready(self, url: str) -> None:
        stale = [key for key, (_pixmap, urls) in self._mark_cache.items() if url in urls]
        for key in stale:
            del self._mark_cache[key]
        if stale and self.isVisible():
            self._mark_repaint.start()

    def set_rows(self, items, footer: str = "") -> None:


        items = [i for i in list(items or []) if isinstance(i, dict)]
        hints = [str(i.get("label") or "") for i in items if i.get("kind") == "footer"]
        items = [i for i in items if i.get("kind") != "footer"]
        footer = footer or (hints[0] if hints else "")
        self._footer.setText(footer)
        self._footer.setVisible(bool(footer))
        self._rule.setVisible(bool(footer))
        self._model.clear()
        fallback = icon_for(self._view, "layers", _GLYPH, qcolor(INK_3))
        for item in list(items or [])[:500]:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("value") or "")[:200]
            if not label:
                continue
            row = QStandardItem(label)
            row.setData(dict(item), Qt.ItemDataRole.UserRole)

            row.setData(str(item.get("detail") or ""), Qt.ItemDataRole.AccessibleDescriptionRole)
            row.setEditable(False)
            kind = str(item.get("kind") or "")
            if kind == "header":


                row.setEnabled(False)
                row.setSelectable(False)
                self._model.appendRow(row)
                continue
            glyph = str(item.get("glyph") or "")
            logo = self._logo(str(item.get("icon") or ""))
            if logo is not None:



                row.setIcon(logo)
            elif kind == "layer":
                icon = layer_icon(str(item.get("value") or ""))
                row.setIcon(icon if not icon.isNull() else fallback)
            elif kind == FILES:
                row.setIcon(icon_for(self._view, "paperclip", _GLYPH, qcolor(INK_3)))
            elif glyph and kind not in (SKILL, SOURCE, TOOL):
                row.setIcon(icon_for(self._view, glyph, _GLYPH, qcolor(INK_3)))

            detail = str(item.get("detail") or "")[:240]
            row.setToolTip(plain_tip(detail or label))
            self._model.appendRow(row)
        self._view.setCurrentIndex(self._first_choice())

    def _logo(self, path: str):

        if not path:
            return None
        try:
            from qgis.PyQt.QtGui import QIcon

            from .logo_tile import logo_pixmap

            chip = logo_pixmap(path, _GLYPH, widget_pixel_ratio(self))
            return QIcon(chip) if chip is not None else None
        except Exception:  # noqa: BLE001
            return None

    def row_count(self) -> int:
        return self._model.rowCount()

    def content_width(self) -> int:






        base = self._view.font()
        name_font = QFontMetrics(_font(base, FONT_BASE, 500))
        detail_font = QFontMetrics(_font(base, FONT_BODY))
        widest = 0
        for row in range(self._model.rowCount()):
            index = self._model.index(row, 0)
            data = index.data(Qt.ItemDataRole.UserRole)
            data = data if isinstance(data, dict) else {}
            if data.get("kind") == "header":
                continue
            width = 2 * _ROW_PAD + _MARK + _GLYPH_GAP
            width += name_font.horizontalAdvance(str(index.data() or ""))
            detail = str(data.get("detail") or "")
            if detail:
                width += _DETAIL_GAP + detail_font.horizontalAdvance(detail)
            widest = max(widest, width)


        widest += _ROW_SLACK
        if self._model.rowCount() > _MAX_VISIBLE_ROWS:

            widest += self._view.verticalScrollBar().sizeHint().width()
        return widest + 2 * _SHEET_PAD

    def _first_choice(self):

        for row in range(self._model.rowCount()):
            index = self._model.index(row, 0)
            data = index.data(Qt.ItemDataRole.UserRole)
            if not (isinstance(data, dict) and data.get("kind") == "header"):
                return index
        return self._model.index(0, 0)

    def step(self, step: int) -> None:

        count = self._model.rowCount()
        if not count:
            return
        current = self._view.currentIndex().row() if self._view.currentIndex().isValid() else -1
        for _ in range(count):
            current = (current + step) % count
            index = self._model.index(current, 0)
            if bool(self._model.flags(index) & Qt.ItemFlag.ItemIsSelectable):
                self._view.setCurrentIndex(index)
                self._view.scrollTo(index)
                return

    def page(self, step: int) -> None:

        current = self._view.currentIndex().row()
        stop = self._model.rowCount() if step > 0 else -1
        left = _MAX_VISIBLE_ROWS - 1
        target = None
        for row in range(current + step, stop, step):
            index = self._model.index(row, 0)
            if self._model.flags(index) & Qt.ItemFlag.ItemIsSelectable:
                target = index
                left -= 1
                if not left:
                    break
        if target is not None:
            self._view.setCurrentIndex(target)
            self._view.scrollTo(target)

    def take_current(self) -> None:

        index = self._view.currentIndex()
        if index.isValid():
            self._on_picked(index)

    def open_above(self, anchor: QWidget, pop: bool = False) -> None:






        width = max(_SHEET_MIN_WIDTH, min(SHEET_WIDTH, anchor.width()))
        width = max(width, min(_SHEET_MAX_WIDTH, self.content_width()))
        top_left = anchor.mapToGlobal(QPoint(0, 0))
        area = screen_area_at(top_left, anchor)
        if area is not None:
            width = min(width, max(_SHEET_MIN_WIDTH, area.width() - 2 * _SHADOW - 16))
        rows = min(_MAX_VISIBLE_ROWS, max(1, self._model.rowCount()))
        self._view.setFixedHeight(rows * _ROW_HEIGHT)
        self.setFixedWidth(width + 2 * _SHADOW)
        self._frame.layout().activate()
        self.setFixedHeight(self._frame.sizeHint().height() + 2 * _SHADOW)
        x = top_left.x() - _SHADOW
        y = top_left.y() - self.height() + _SHADOW - 4
        if area is not None:
            x = max(area.left(), min(x, area.right() - self.width()))
            if y < area.top():
                y = top_left.y() + anchor.height() - _SHADOW + 4
        self._final = QPoint(*keep_on_screen(x, y, self.width(), self.height(), area))
        was_visible = self.isVisible()
        self.move(self._final)
        if not was_visible:
            self.show()


            if pop:
                self._pop_in(anchor)
            else:
                self._pop.stop()
                self.setWindowOpacity(1.0)
        else:
            self.update()

    def _pop_in(self, anchor: QWidget) -> None:


        self._pop.stop()
        if not anchor.isVisible():
            self.setWindowOpacity(1.0)
            return
        self._rise = 0 if prefers_reduced_motion() else _POP_RISE
        self.setWindowOpacity(0.0)
        self._pop.setStartValue(0.0)
        self._pop.setEndValue(1.0)
        self._pop.start()

    def paintEvent(self, event):  # noqa: N802
        paint_shadow(self, self._frame.geometry(), RADIUS_CARD, "overlay")
        super().paintEvent(event)

    def _on_pop(self, value) -> None:
        progress = as_float(value, 1.0)
        self.setWindowOpacity(progress)
        self.move(QPoint(self._final.x(), self._final.y() + int(self._rise * (1.0 - progress))))

    def hideEvent(self, event):  # noqa: N802
        self._pop.stop()
        super().hideEvent(event)

    def keyPressEvent(self, event):  # noqa: N802

        QApplication.sendEvent(self._owner, event)

    def _on_picked(self, index) -> None:
        data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict) or data.get("kind") == "header":
            return
        self.hide()
        self.picked.emit(data)
