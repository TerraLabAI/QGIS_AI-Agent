# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import QLabel, QSizePolicy, QVBoxLayout

from ..shared import tr
from . import common as C
from .common import escape
from .own_layers import attached, sentence
from .parts import primary_button
from .pictures import PictureView
from .pressable import Pressable, labels_through

_CAPTION_LINE = 135


def _lines_html(lines: tuple) -> str:


    body = "<br>".join(escape(line) for line in lines)
    return f'<div style="line-height: {_CAPTION_LINE}%;">{body}</div>'


def elide_lines(metrics, text: str, width: int, count: int) -> tuple:






    words = str(text or "").split()
    if not words or width < 20:
        return (str(text or ""),)
    lines: list = []
    while words and len(lines) < count - 1:
        taken = 0
        while taken < len(words) and metrics.horizontalAdvance(" ".join(words[:taken + 1])) <= width:
            taken += 1
        if taken:
            lines.append(" ".join(words[:taken]))
            words = words[taken:]
            continue

        long, end = words[0], 1
        while end < len(long) and metrics.horizontalAdvance(long[:end + 1]) <= width:
            end += 1
        lines.append(long[:end])
        words = [long[end:], *words[1:]] if long[end:] else words[1:]
    if words:
        lines.append(metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, width))
    return tuple(lines)


def has_picture(case) -> bool:
    return bool(getattr(case, "image", "") or getattr(case, "image_small", "")
                or (getattr(case, "before", "") and getattr(case, "after", "")))


def tile_line(case) -> str:

    return " ".join(str(case.outcome or case.prompt or "").split())


def tile_height(width: int) -> int:

    return round(width * 9 / 16) + C.px(C.TILE_TEXT_H)


def is_try_shortcut(event) -> bool:
    return (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier)


class ExampleTile(Pressable):



    try_requested = pyqtSignal(object, object)

    def __init__(self, case, parent=None, show_note: bool = True, own=None):

        super().__init__(parent, radius=C.RADIUS_TILE, hover=lambda: None, press=lambda: None)
        self.case = case
        self.own = own
        self._direct = bool(case.prompt) and not attached(case, own)
        self._quick = None
        self._title_text = str(case.title or "")
        self._note_text = tile_line(case) if own is None else " ".join(sentence(case, own)[0].split())
        self.setAccessibleName(self._title_text)
        self.setAccessibleDescription(self._note_text)
        self._pictured = has_picture(case)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self._picture = PictureView(case.preview(), owner=self, parent=self, radius=C.px(C.RADIUS_TILE),
                                    label="" if self._pictured else self._title_text)
        self._picture.setAccessibleName(self._note_text)
        col.addWidget(self._picture)
        col.addSpacing(C.px(C.SPACE_1))
        self._title = QLabel(self)
        self._title.setStyleSheet(C.text_qss(C.CAPTION_PX, C.T.text, C.MEDIUM))
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._title.setVisible(self._pictured)
        col.addWidget(self._title)
        col.addSpacing(C.px(4) if self._pictured else 0)
        self._note = QLabel(self)
        self._note.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text_2))
        self._note.setTextFormat(Qt.TextFormat.RichText)
        self._note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._note.setVisible(show_note)
        col.addWidget(self._note)
        col.addStretch(1)
        labels_through(self)
        self._laid_width = -1

    def _state_changed(self) -> None:
        self._picture.set_shade(1.0 if self._pressed else 0.6 if self._hovered else 0.0)
        self._picture.set_hover(self._hovered)
        self._show_action()
        self.update()

    def set_focused(self, focused: bool) -> None:
        super().set_focused(focused)
        self._show_action()

    def _draw_ring(self) -> bool:

        return False

    def _show_action(self) -> None:
        self._picture.set_focused(self._focused or self.hasFocus())

        if not self._direct:
            return
        if not (self._hovered or self._focused or self.hasFocus()):
            if self._quick is not None:
                self._quick.hide()
            return
        if self._quick is None:
            self._quick = primary_button(self, tr("Try in chat"))
            self._quick.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            shortcut = QKeySequence("Ctrl+Return").toString(QKeySequence.SequenceFormat.NativeText)
            self._quick.setToolTip(f"{self._quick.text()} · {shortcut}")
            self._quick.clicked.connect(self.try_in_chat)
            self._quick.adjustSize()
        inset = C.px(10)
        self._quick.move(self.width() - self._quick.width() - inset,
                         self._picture.height() - self._quick.height() - inset)
        self._quick.setVisible(self.width() >= self._quick.width() + 2 * inset)

    def try_in_chat(self) -> None:
        if self._direct:
            self.try_requested.emit(self.case, self.own)
        else:
            self.click()

    def keyPressEvent(self, event):  # noqa: N802
        if is_try_shortcut(event):
            if not event.isAutoRepeat():
                self.try_in_chat()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self._show_action()

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self._show_action()

    def set_tile_width(self, width: int) -> None:
        width = max(1, int(width))
        self.setFixedWidth(width)
        self.setFixedHeight(tile_height(width))
        self._picture.setFixedHeight(round(width * 9 / 16))
        self._relayout(width)

    def _relayout(self, width: int) -> None:
        if width == self._laid_width:
            return
        self._laid_width = width
        room = max(1, width)
        title: tuple = ("",)
        if self._pictured:
            self._title.ensurePolished()
            title = elide_lines(self._title.fontMetrics(), self._title_text, room, 2)
            self._title.setText("\n".join(title))
        self._note.ensurePolished()

        self._note.setText(_lines_html(
            elide_lines(self._note.fontMetrics(), self._note_text, room, 4 - len(title))))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._picture.setFixedHeight(round(self.width() * 9 / 16))
        self._relayout(self.width())
        self._show_action()
