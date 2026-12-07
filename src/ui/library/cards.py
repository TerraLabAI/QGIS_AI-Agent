# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




























from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from ..shared import event_pos
from . import common as C
from .common import escape
from .pictures import PictureView
from .pressable import Pressable, labels_through

_INSET = 0
_ROW_PAD = 6


_CAPTION_LINE = 135


def _lines_html(first: str, second: str) -> str:


    body = escape(first) + ("<br>" + escape(second) if second else "")
    return f'<div style="line-height: {_CAPTION_LINE}%;">{body}</div>'


def elide_two_lines(metrics, text: str, width: int) -> tuple:






    words = str(text or "").split()
    if not words or width < 20:
        return (str(text or ""), "")
    first: list = []
    index = 0
    while index < len(words):
        trial = " ".join([*first, words[index]])
        if first and metrics.horizontalAdvance(trial) > width:
            break
        first.append(words[index])
        index += 1
    rest = " ".join(words[index:])
    if not rest:
        return (" ".join(first), "")
    return (" ".join(first), metrics.elidedText(rest, Qt.TextElideMode.ElideRight, width))


def tile_picture(case, owner, parent, radius: int, label: str = "") -> PictureView:


    before, after = case.pair(small=True) if hasattr(case, "pair") else ("", "")
    single = getattr(case, "image_small", "") or getattr(case, "image", "")
    return PictureView(single, owner=owner, parent=parent, radius=radius, label=label,
                       pair=(before, after), split=getattr(case, "split", 0.5))


def has_picture(case) -> bool:
    return bool(getattr(case, "image", "") or getattr(case, "image_small", "")
                or (getattr(case, "before", "") and getattr(case, "after", "")))


class PictureHover:




    def _hover_picture(self) -> None:
        self._picture.set_shade(1.0 if self._pressed else 0.6 if self._hovered else 0.0)
        self._picture.set_hover(self._hovered)
        if not self._hovered:
            self._picture.rest()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._hovered and self._picture.is_pair():
            self._picture.follow(event_pos(event).x() - self._picture.x())
        super().mouseMoveEvent(event)



_PROMPT_LINE_MAX = 120


def tile_line(case) -> str:


    prompt = " ".join(str(getattr(case, "prompt", "") or "").split())
    if prompt and len(prompt) <= _PROMPT_LINE_MAX:
        return prompt
    return str(case.outcome or "")


def tile_height(width: int) -> int:

    return round(width * 9 / 16) + C.px(C.TILE_TEXT_H)


class ExampleTile(PictureHover, Pressable):


    def __init__(self, case, parent=None, show_note: bool = True):
        super().__init__(parent, radius=C.RADIUS_TILE, hover=lambda: None, press=lambda: None)
        self.case = case
        self._title_text = str(case.title or "")
        self._note_text = tile_line(case)
        self.setAccessibleName(self._title_text)
        self.setAccessibleDescription(self._note_text)
        self._pictured = has_picture(case)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self._picture = tile_picture(case, self, self, C.RADIUS_TILE,
                                     "" if self._pictured else self._title_text)
        self._picture.setAccessibleName(self._note_text)
        col.addWidget(self._picture)
        col.addSpacing(C.px(C.SPACE_1))
        self._title = QLabel(self)
        self._title.setStyleSheet(C.text_qss(C.CAPTION_PX, C.T.text, C.MEDIUM))
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._title.setContentsMargins(_INSET, 0, _INSET, 0)
        self._title.setVisible(self._pictured)
        col.addWidget(self._title)
        col.addSpacing(C.px(C.SPACE_1) if self._pictured else 0)
        self._note = QLabel(self)
        self._note.setStyleSheet(C.text_qss(C.CAPTION_PX, C.T.text_2))
        self._note.setTextFormat(Qt.TextFormat.RichText)
        self._note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._note.setContentsMargins(_INSET, 0, _INSET, 0)
        self._note.setVisible(show_note)
        col.addWidget(self._note)
        col.addStretch(1)
        labels_through(self)
        self._laid_width = -1

    def _state_changed(self) -> None:
        self._hover_picture()
        self.update()

    def set_focused(self, focused: bool) -> None:
        super().set_focused(focused)
        self._picture.set_focused(focused)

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
        room = max(1, width - 2 * _INSET)
        title_wraps = False
        if self._pictured:
            self._title.ensurePolished()
            first, second = elide_two_lines(self._title.fontMetrics(), self._title_text, room)
            self._title.setText(first + ("\n" + second if second else ""))
            title_wraps = bool(second)
        self._note.ensurePolished()
        metrics = self._note.fontMetrics()

        if title_wraps:
            self._note.setText(_lines_html(metrics.elidedText(
                " ".join(self._note_text.split()), Qt.TextElideMode.ElideRight, room), ""))
        else:
            self._note.setText(_lines_html(*elide_two_lines(metrics, self._note_text, room)))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._picture.setFixedHeight(round(self.width() * 9 / 16))
        self._relayout(self.width())



ROW_THUMB_W = 112


class ExampleRow(PictureHover, Pressable):



    def __init__(self, case, parent=None):
        super().__init__(parent, radius=C.RADIUS_TILE)
        self.case = case
        self._title_text = str(case.title or "")
        self._note_text = str(case.outcome or "")
        self.setAccessibleName(self._title_text)
        self.setAccessibleDescription(self._note_text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(6), C.px(_ROW_PAD), C.px(10), C.px(_ROW_PAD))
        row.setSpacing(C.px(C.SPACE_2))
        self._picture = tile_picture(case, self, self, C.px(10))
        self._picture.setAccessibleName(self._note_text)
        self._picture.setFixedSize(C.px(ROW_THUMB_W), round(C.px(ROW_THUMB_W) * 9 / 16))
        row.addWidget(self._picture, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(C.px(2))
        words.addStretch(1)
        self._title = QLabel(self)
        self._title.setStyleSheet(C.text_qss(C.CAPTION_PX, C.T.text, C.MEDIUM))
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        words.addWidget(self._title)
        self._note = QLabel(self)
        self._note.setStyleSheet(C.text_qss(C.SMALL_PX, C.T.text_2))
        self._note.setTextFormat(Qt.TextFormat.PlainText)
        self._note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._note.setVisible(bool(self._note_text))
        words.addWidget(self._note)
        words.addStretch(1)
        row.addLayout(words, 1)
        labels_through(self)
        self.setFixedHeight(self._picture.height() + 2 * C.px(_ROW_PAD))
        self._laid_width = -1

    def _state_changed(self) -> None:
        self._hover_picture()
        self.update()

    def set_focused(self, focused: bool) -> None:
        super().set_focused(focused)
        self._picture.set_focused(focused)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        width = self.width()
        if width == self._laid_width:
            return
        self._laid_width = width
        room = max(1, width - C.px(ROW_THUMB_W) - C.px(C.SPACE_2) - C.px(16))
        self._title.ensurePolished()
        first, second = elide_two_lines(self._title.fontMetrics(), self._title_text, room)
        self._title.setText(first + ("\n" + second if second else ""))
        if self._note_text:
            self._note.ensurePolished()
            self._note.setText(self._note.fontMetrics().elidedText(
                " ".join(self._note_text.split()), Qt.TextElideMode.ElideRight, room))
