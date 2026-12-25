# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFontMetrics, QPainter
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from ..core.qt_compat import event_global_pos
from .cards_click import RowButtons
from .font_scale import scale_px_length
from .icons import pixmap_for
from .shared import OwnReadingDirection, keep_on_screen, screen_area_at, settle_hover, show_popped
from .style import (
    _SCROLL_AREA_QSS,
    FONT_BODY,
    HOVER_ON,
    INK,
    INK_3,
    LINE_STRONG,
    RADIUS_CARD,
    RADIUS_CHIP,
    SURFACE,
    paint_shadow,
)
from .tokens import GLYPH_SMALL, HEIGHT_ROW, MENU_PADDING, SPACE_CARD

_SHADOW = 16
_GAP = 4
_ICON_GAP = 8
_MAX_ROWS = 8


def _row_font(widget):
    font = widget.font()
    font.setPixelSize(scale_px_length(FONT_BODY))
    return font


class _Rows(QStyledItemDelegate):


    def __init__(self, box: SelectBox, view: QListView):
        super().__init__(view)
        self._box, self._view = box, view

    def sizeHint(self, option, index):  # noqa: N802
        return QSize(option.rect.width(), scale_px_length(HEIGHT_ROW))

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRect(option.rect)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        if enabled and index == self._view.currentIndex():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(HOVER_ON))
            painter.drawRoundedRect(QRectF(rect), RADIUS_CHIP, RADIUS_CHIP)
        glyph, pad = scale_px_length(GLYPH_SMALL), scale_px_length(SPACE_CARD)

        painter.setLayoutDirection(option.direction)
        text_rect = QStyle.visualRect(option.direction, rect, rect.adjusted(pad, 0, -(2 * pad + glyph), 0))
        painter.setFont(_row_font(self._view))
        painter.setPen(QColor(INK if enabled else INK_3))
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        if index.row() == self._box.currentIndex():
            mark = pixmap_for(self._view, "lu.check", glyph, QColor(INK))
            at = QRect(rect.right() - pad - glyph + 1, rect.top() + (rect.height() - glyph) // 2, glyph, glyph)
            painter.drawPixmap(QStyle.visualRect(option.direction, rect, at).topLeft(), mark)
        painter.restore()


class _Menu(QWidget):


    picked = pyqtSignal(int)

    def __init__(self, box: SelectBox):
        super().__init__(box, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setLayoutDirection(box.layoutDirection())
        self._box = box
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        self._card = QFrame(self)
        self._card.setObjectName("selectCard")
        self._card.setStyleSheet(f"QFrame#selectCard {{ background: {SURFACE}; border: 1px solid {LINE_STRONG};"
                                 f" border-radius: {RADIUS_CARD}px; }}")
        outer.addWidget(self._card)
        col = QVBoxLayout(self._card)
        pad = scale_px_length(MENU_PADDING)
        col.setContentsMargins(pad, pad, pad, pad)
        self.view = QListView(self._card)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setStyleSheet("QListView { background: transparent; border: none; outline: none; }"
                                + _SCROLL_AREA_QSS.replace("QScrollArea", "QListView", 1))
        self.view.setModel(box.model())
        self.view.setItemDelegate(_Rows(box, self.view))
        self.view.setMouseTracking(True)
        self.view.setUniformItemSizes(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.entered.connect(self._hover)
        self.view.clicked.connect(self._pick)
        self.view.installEventFilter(self)
        col.addWidget(self.view)

        self._rows = RowButtons(self.view, self._card, self._pick)

    def open(self, by_key: bool) -> None:
        box = self._box
        self.view.setAccessibleName(box.accessibleName() or box.currentText())
        row_px = scale_px_length(HEIGHT_ROW)
        shown = min(_MAX_ROWS, max(1, box.count()))
        pad = scale_px_length(MENU_PADDING)
        self.view.setFixedHeight(shown * row_px)
        card_h = shown * row_px + 2 * pad + 2
        self.setFixedSize(max(box.width(), self._widest()) + 2 * _SHADOW, card_h + 2 * _SHADOW)
        current_row = max(0, box.currentIndex())
        self.view.setCurrentIndex(self.view.model().index(current_row, 0))
        first = max(0, min(current_row - shown // 2, box.count() - shown))
        at = box.mapToGlobal(QPoint(0, 0))
        area = screen_area_at(at, box)
        x, y, below = at.x(), at.y() + box.height() + _GAP, True
        if area is not None and y + card_h > area.bottom() and at.y() - _GAP - card_h >= area.top():
            y, below = at.y() - _GAP - card_h, False
        self.move(*keep_on_screen(x - _SHADOW, y - _SHADOW, self.width(), self.height(), area))
        if by_key:
            self.setWindowOpacity(1.0)
            self.show()
        else:
            show_popped(self, below)

        self.view.verticalScrollBar().setValue(first * row_px)
        self._rows.sync()
        self.view.setFocus(Qt.FocusReason.PopupFocusReason)

    def _widest(self) -> int:


        self._box.ensurePolished()
        metrics = QFontMetrics(_row_font(self._box))
        words = max((metrics.horizontalAdvance(self._box.itemText(i)) for i in range(self._box.count())), default=0)
        pad = scale_px_length(SPACE_CARD)
        return words + 3 * pad + scale_px_length(GLYPH_SMALL) + 2 * scale_px_length(MENU_PADDING) + 2 + 8

    def _hover(self, index: QModelIndex) -> None:
        if index.isValid() and index.flags() & Qt.ItemFlag.ItemIsEnabled:
            self.view.setCurrentIndex(index)

    def _pick(self, index: QModelIndex | None = None) -> None:
        index = index if isinstance(index, QModelIndex) else self.view.currentIndex()
        if not index.isValid() or not index.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        self.hide()
        self.picked.emit(index.row())

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.view and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                self._pick()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):  # noqa: N802


        at = event_global_pos(event)

        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, self._box.rect().contains(self._box.mapFromGlobal(at)))
        super().mousePressEvent(event)

    def paintEvent(self, event):  # noqa: N802
        paint_shadow(self, self._card.geometry(), RADIUS_CARD, "overlay")
        super().paintEvent(event)

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._box.menu_closed()


class SelectBox(OwnReadingDirection, QComboBox):


    def __init__(self, parent=None):
        super().__init__(parent)
        self._menu: _Menu | None = None
        self._by_key = False

    def paintEvent(self, event):  # noqa: N802

        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        style = self.style()
        room = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, self).width()
        if not option.currentIcon.isNull():
            room -= option.iconSize.width() + _ICON_GAP
        option.currentText = option.fontMetrics.elidedText(
            option.currentText, Qt.TextElideMode.ElideRight, max(0, room))
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)

    def keyPressEvent(self, event):  # noqa: N802
        self._by_key = True
        try:
            super().keyPressEvent(event)
        finally:
            self._by_key = False

    def showPopup(self):  # noqa: N802
        if self.count() == 0:
            return
        if self._menu is None:
            self._menu = _Menu(self)
            self._menu.picked.connect(self._on_picked)
        self._menu.open(self._by_key)

    def hidePopup(self):  # noqa: N802
        if self._menu is not None and self._menu.isVisible():
            self._menu.hide()

    def menu_closed(self) -> None:
        settle_hover(self)
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def _on_picked(self, row: int) -> None:
        if row != self.currentIndex():
            self.setCurrentIndex(row)
        self.activated.emit(row)

    def menu(self) -> _Menu | None:
        return self._menu
