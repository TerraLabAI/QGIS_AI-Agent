# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QPainter
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from .cards_click import PressSurface
from .font_scale import scale_qss_font_px
from .icons import pixmap_for
from .permission_chip import glyph_tile
from .shared import released_on
from .style import (
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    FONT_MICRO,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    LINE,
    LINE_STRONG,
    RADIUS_CARD,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_TIGHT,
    SURFACE,
    hover_pill,
    qcolor,
)

_ROW_RADIUS = RADIUS_CONTROL
_ROW_PAD_X = 8
_ROW_PAD_Y = 5
_TILE = 26
_BARE_GLYPH = 18


_POPOVER_QSS = scale_qss_font_px(
    f"QFrame#examplesPopover {{ background: {SURFACE};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CARD}px; }}"
    f"QLabel#examplesSection {{ font-size: {FONT_HINT}px; color: {INK_3};"
    " padding: 8px 8px 4px 8px; background: transparent; }"
    f"QLabel#exampleTitle {{ font-size: {FONT_BODY}px; color: {INK}; background: transparent; }}"
    f"QLabel#exampleNote {{ font-size: {FONT_HINT}px; color: {INK_2}; background: transparent; }}"
    f"QLabel#exampleTag {{ font-size: {FONT_MICRO}px; color: {INK_3}; background: transparent; }}"
    f"QLineEdit#examplesSearch {{ background: transparent; border: none; padding: 0;"
    f" font-size: {FONT_BASE}px; color: {INK};"
    f" selection-background-color: {LINE_STRONG}; }}"
    f"QLabel#examplesCount {{ font-size: {FONT_MICRO}px; color: {INK_3}; background: transparent; }}"
    f"QFrame#examplesRule {{ background: {LINE}; border: none;"
    " max-height: 1px; min-height: 1px; }"
    f"QLabel#examplesEmpty {{ font-size: {FONT_BODY}px; color: {INK_3};"
    " padding: 20px 8px; background: transparent; }"
    "QScrollArea#examplesScroll { background: transparent; border: none; }"
    "QScrollArea#examplesScroll > QWidget > QWidget { background: transparent; }"





    f"QScrollBar:vertical {{ background: {LINE}; width: 10px; margin: 2px;"
    f" border: none; border-radius: {RADIUS_CHIP}px; }}"
    f"QScrollBar::handle:vertical {{ background: {INK_3};"
    f" border-radius: {RADIUS_CHIP}px; min-height: 28px; margin: 1px; }}"
    f"QScrollBar::handle:vertical:hover {{ background: {INK_2}; }}"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
    "QScrollBar:horizontal { height: 0; }"
)


class _Row(PressSurface):



    def __init__(self, glyph: str, accent: str, title: str, note: str, tag: str = "", parent=None,
                 bare: bool = False):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = False
        self._down = False
        self._focused = False





        self._width_hint = 0
        self._full_title = title
        self._full_note = note
        row = QHBoxLayout(self)
        row.setContentsMargins(_ROW_PAD_X, _ROW_PAD_Y, _ROW_PAD_X, _ROW_PAD_Y)
        row.setSpacing(SPACE_CARD)
        self._bare = bool(bare)
        self._glyph_name = glyph
        if bare:
            mark = QLabel(self)
            mark.setFixedSize(_TILE, _TILE)
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setStyleSheet("background: transparent; border: none;")
            mark.setPixmap(pixmap_for(self, glyph, _BARE_GLYPH, qcolor(INK_2)))
        else:
            mark = glyph_tile(self, glyph, accent, _TILE, 15, tinted=bool(accent))
        self._mark = mark
        row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_TIGHT)
        self._title = QLabel(self)
        self._title.setObjectName("exampleTitle")
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(self._title)
        self._note = QLabel(self)
        self._note.setObjectName("exampleNote")
        self._note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if not note:
            self._note.hide()
        col.addWidget(self._note)
        row.addLayout(col, 1)
        self._tag = QLabel(tag, self)
        self._tag.setObjectName("exampleTag")
        self._tag.setVisible(bool(tag))
        row.addWidget(self._tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self._elide()

    def set_focused(self, focused: bool) -> None:
        self._focused = bool(focused)
        self.update()

    def natural_width(self) -> int:

        text = max(self._title.fontMetrics().horizontalAdvance(self._full_title),
                   self._note.fontMetrics().horizontalAdvance(self._full_note))
        tag = self._tag.sizeHint().width() + SPACE_CARD if self._tag.text() else 0
        return 2 * _ROW_PAD_X + _TILE + SPACE_CARD + text + tag + 2

    def text_width(self) -> int:

        base = self._width_hint or self.width()
        return max(40, base - 2 * _ROW_PAD_X - _TILE - 8 - self._tag.sizeHint().width() - 8)

    def set_width_hint(self, width: int) -> None:
        self._width_hint = max(0, int(width or 0))

    def _elide(self) -> None:

        self.setAccessibleName(self._full_title)
        self.setAccessibleDescription(", ".join(w for w in (self._full_note, self._tag.text()) if w))
        self._title.ensurePolished()
        self._note.ensurePolished()
        width = self._title.width()
        if width < 30 or self._width_hint:
            width = self.text_width()
        width = max(40, width)
        self._title.setText(self._title.fontMetrics().elidedText(
            self._full_title, Qt.TextElideMode.ElideRight, width))
        self._note.setText(self._note.fontMetrics().elidedText(
            self._full_note, Qt.TextElideMode.ElideRight, width))
        if self._bare:
            clipped = self._title.text() != self._full_title or self._note.text() != self._full_note
            self.setToolTip("\n".join(filter(None, (self._full_title, self._full_note))) if clipped else "")

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        try:
            if self._bare and event.type() in (QEvent.Type.EnabledChange, QEvent.Type.PaletteChange):
                colour = qcolor(INK_2 if self.isEnabled() else INK_3)
                self._mark.setPixmap(pixmap_for(self, self._glyph_name, _BARE_GLYPH, colour))
        except (RuntimeError, AttributeError):
            pass

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802

        if event.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._down = False
        self.update()
        if released_on(self, event):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):  # noqa: N802
        if self._hover or self._focused:
            painter = QPainter(self)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(qcolor(HOVER_ON) if self._down else hover_pill()))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                        _ROW_RADIUS, _ROW_RADIUS)
            finally:
                painter.end()
        super().paintEvent(event)


__all__ = [
    "_POPOVER_QSS",
    "_ROW_PAD_X",
    "_ROW_PAD_Y",
    "_Row",
    "_TILE",
]
