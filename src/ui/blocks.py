# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

from qgis.PyQt.QtCore import QRectF, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import openui, skills
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .shared import tr
from .style import (
    _BTN_GHOST,
    ACCENT,
    BTN_SMALL_PX,
    CARD_PADDING,
    FIELD,
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    INK,
    INK_2,
    INK_3,
    INSET,
    LINE,
    LINE_SOFT,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    TAGS,
    WEIGHT_MEDIUM,
    qcolor,
)
from .widgets import ChatLabel, ElidedLabel

_VALUE_PX = 15
_BAR_PX = 8

_LABEL_COL_PX = 168
_PROSE_INSET_PX = 3
_SHOWN_COL_PX = 64


def _label(text: str, px: int, color: str, weight: int = 400, wrap: bool = True,
           elide: bool = False, align=None) -> QLabel:
    label = ElidedLabel(text) if elide else ChatLabel(text, wrap=wrap, selectable=True)
    label.setStyleSheet(scale_qss_font_px(f"font-size: {px}px; color: {color}; font-weight: {weight};"
                                          " background: transparent; padding: 0; margin: 0;"))


    label.setIndent(0)
    if align is not None:
        label.setAlignment(align)
    if wrap and not elide:
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _tag(text: str, tone: str) -> QLabel:
    background, ink = TAGS.get(tone, TAGS["neutral"])
    label = ElidedLabel(text)
    label.setStyleSheet(scale_qss_font_px(f"font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; color: {ink};"
                                          f" background: {background};"
                        f" border-radius: {RADIUS_CHIP - 1}px; padding: 0 8px;"))
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return label


class _Bar(QWidget):


    def __init__(self, share: float, parent=None):
        super().__init__(parent)
        self._share = max(0.0, min(1.0, share))
        self.setFixedHeight(_BAR_PX)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, _BAR_PX)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(16, _BAR_PX)

    def paintEvent(self, _event):  # noqa: N802
        width = self.width() * self._share
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            radius = _BAR_PX / 2.0

            painter.setBrush(QBrush(qcolor(FIELD)))
            painter.drawRoundedRect(QRectF(0, 0, self.width(), _BAR_PX), radius, radius)
            if width <= 0:
                return
            painter.setBrush(QBrush(qcolor(ACCENT)))
            width = max(width, _BAR_PX)

            left = self.width() - width if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else 0
            painter.drawRoundedRect(QRectF(left, 0, width, _BAR_PX), radius, radius)
        finally:
            painter.end()


class BlockPlaceholder(QLabel):


    def __init__(self, parent=None):
        super().__init__(tr("Preparing a summary…"), parent)
        self.setObjectName("answerBlockPending")
        self.setStyleSheet(scale_qss_font_px(f"font-size: {FONT_BODY}px; color: {INK_3}; background: transparent;"))



SKILLS_PAGE_LINK = "ai-agent-settings:skills"


_SKILL_LINES_SHOWN = 6
_SKILL_CHARS_SHOWN = 400


class BlockView(QFrame):



    link_activated = pyqtSignal(str)

    def __init__(self, block: openui.Block, parent=None):
        super().__init__(parent)
        self.block = block
        self.setObjectName("answerBlock")
        self.setStyleSheet("QFrame#answerBlock { background: transparent; border: none; }")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, SPACE_TIGHT, 0, SPACE_OUTER)
        col.setSpacing(SPACE_CARD)
        build = getattr(self, "_build_" + block.kind.lower(), None)
        if build is not None:
            build(col)

    def text(self) -> str:
        return openui.to_text(self.block)

    def _build_stats(self, col: QVBoxLayout) -> None:
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(SPACE_CARD)
        for index, item in enumerate(self.block.items):
            card = QFrame(self)
            card.setObjectName("answerStat")
            card.setStyleSheet(f"QFrame#answerStat {{ background: {INSET}; border: 1px solid {LINE};"
                               f" border-radius: {RADIUS_CONTROL}px; }}")
            inner = QVBoxLayout(card)
            inner.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, SPACE_CARD)
            inner.setSpacing(SPACE_TIGHT)
            if item["label"]:
                inner.addWidget(_label(item["label"], FONT_HINT, INK_3, elide=True))
            inner.addWidget(_label(item["value"], _VALUE_PX, INK, 650, elide=True))
            if item["sub"]:
                inner.addWidget(_label(item["sub"], FONT_HINT, INK_2))
            inner.addStretch(1)

            alone = index % 2 == 0 and index == len(self.block.items) - 1
            grid.addWidget(card, index // 2, index % 2, 1, 2 if alone else 1)
        for column in range(2):
            grid.setColumnStretch(column, 1)
        col.addLayout(grid)

    def _build_bars(self, col: QVBoxLayout) -> None:

        if self.block.title:
            title = QHBoxLayout()
            title.setContentsMargins(_PROSE_INSET_PX, 0, 0, 0)
            title.addWidget(_label(self.block.title, FONT_BODY, INK, 600))
            col.addLayout(title)
        top = max((item["value"] for item in self.block.items), default=0.0) or 1.0
        grid = QGridLayout()
        grid.setContentsMargins(_PROSE_INSET_PX, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_OUTER)
        grid.setVerticalSpacing(SPACE_TIGHT)
        for row, item in enumerate(self.block.items):
            name = _label(item["label"], FONT_BODY, INK, elide=True)
            name.setMaximumWidth(_LABEL_COL_PX)
            grid.addWidget(name, row, 0)
            grid.addWidget(_Bar(item["value"] / top, self), row, 1, Qt.AlignmentFlag.AlignVCenter)
            shown = _label(item["shown"], FONT_BODY, INK_2, elide=True,
                           align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            shown.setMaximumWidth(_SHOWN_COL_PX + 30)
            grid.addWidget(shown, row, 2)
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)

    def _build_table(self, col: QVBoxLayout) -> None:
        columns = self.block.items
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        numeric = [c["kind"] == "number" for c in columns]
        rows = len(columns[0]["values"])
        for index, column in enumerate(columns):
            right = Qt.AlignmentFlag.AlignRight if numeric[index] else Qt.AlignmentFlag.AlignLeft
            head = _label(column["name"], FONT_HINT, INK_2, 600,
                          align=right | Qt.AlignmentFlag.AlignBottom)
            head.setStyleSheet(head.styleSheet() + f" background: {INSET}; padding: 4px 8px;")
            grid.addWidget(head, 0, index)
            for row in range(rows):
                value = column["values"][row]
                cell = QWidget(self)
                cell.setObjectName("answerCell")
                line = f"border-bottom: 1px solid {LINE_SOFT};" if row < rows - 1 else ""
                cell.setStyleSheet(f"QWidget#answerCell {{ background: transparent; {line} }}")
                cell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
                box = QHBoxLayout(cell)
                box.setContentsMargins(SPACE_CARD, SPACE_CARD, SPACE_CARD, SPACE_CARD)
                if isinstance(value, tuple):
                    box.addWidget(_tag(value[0], value[1]), 0, Qt.AlignmentFlag.AlignLeft)
                    box.addStretch(1)
                else:
                    box.addWidget(_label(value, FONT_BODY, INK, wrap=not numeric[index], elide=numeric[index],
                                         align=right | Qt.AlignmentFlag.AlignVCenter))
                grid.addWidget(cell, row + 1, index)
            grid.setColumnStretch(index, 1)
        col.addLayout(grid)
        rows_left, cols_left = self.block.more_rows, self.block.more_cols
        if rows_left or cols_left:
            said = []
            if rows_left:
                said.append(tr("+{0} more rows").format(rows_left) if rows_left > 1 else tr("+1 more row"))
            if cols_left:
                said.append(tr("+{0} more columns").format(cols_left) if cols_left > 1 else tr("+1 more column"))
            col.addWidget(_label(", ".join(said), FONT_HINT, INK_3))

    def _build_callout(self, col: QVBoxLayout) -> None:
        tone = self.block.tone


        ground = INSET if tone == "neutral" else TAGS.get(tone, TAGS["neutral"])[0]
        frame = f"1px solid {LINE}" if tone == "neutral" else "none"
        box = QFrame(self)
        box.setObjectName("answerCallout")
        box.setStyleSheet(f"QFrame#answerCallout {{ background: {ground}; border: {frame};"
                          f" border-radius: {RADIUS_CONTROL}px; }}")
        inner = QVBoxLayout(box)
        inner.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, SPACE_CARD)
        inner.setSpacing(SPACE_TIGHT)
        if self.block.title:
            inner.addWidget(_label(self.block.title, FONT_BODY, INK, 600))
        if self.block.text:
            inner.addWidget(_label(self.block.text, FONT_BODY, INK_2))
        col.addWidget(box)

    def _build_skill(self, col: QVBoxLayout) -> None:



        block = self.block
        box = QFrame(self)
        box.setObjectName("answerSkill")
        box.setStyleSheet(f"QFrame#answerSkill {{ background: {INSET}; border: 1px solid {LINE};"
                          f" border-radius: {RADIUS_CONTROL}px; }}")
        inner = QVBoxLayout(box)
        inner.setContentsMargins(CARD_PADDING, SPACE_OUTER, CARD_PADDING, SPACE_OUTER)
        inner.setSpacing(SPACE_TIGHT)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_CARD)
        mark = QLabel(box)
        mark.setPixmap(pixmap_for(mark, "lu.scroll-text", FONT_BASE + 1, qcolor(INK_2)))
        mark.setStyleSheet("background: transparent;")
        head.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(_label(block.title, FONT_BASE, INK, 600, elide=True), 1)
        inner.addLayout(head)
        when = block.items[0]["when"]
        if when:
            inner.addWidget(_label(when, FONT_HINT, INK_2))
        lines = block.text.split("\n")
        shown = "\n".join(lines[:_SKILL_LINES_SHOWN])
        if len(shown) > _SKILL_CHARS_SHOWN:
            shown = shown[:_SKILL_CHARS_SHOWN].rstrip() + "…"
        elif len(lines) > _SKILL_LINES_SHOWN:
            shown += "\n…"
        body = _label(shown, FONT_BODY, INK_2)
        body.setContentsMargins(0, SPACE_TIGHT, 0, SPACE_CARD)
        inner.addWidget(body)
        save = QPushButton(tr("Save as skill"), box)
        save.setObjectName("answerSkillSave")
        save.setStyleSheet(_BTN_GHOST)
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        save.setFixedHeight(scale_px_length(BTN_SMALL_PX))
        save.clicked.connect(lambda _checked=False: self._on_save_skill())
        inner.addWidget(save, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(box)

    def _on_save_skill(self) -> None:
        block = self.block
        if skills.offer_draft(block.title, block.items[0]["when"], block.text):
            self.link_activated.emit(SKILLS_PAGE_LINK)

    def _build_steps(self, col: QVBoxLayout) -> None:
        for number, item in enumerate(self.block.items, 1):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(SPACE_OUTER)
            digit = _label(str(number), FONT_BODY, INK_3, 600, wrap=False)
            digit.setFixedWidth(14)
            digit.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
            row.addWidget(digit, 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(SPACE_TIGHT)
            if item["title"]:
                words.addWidget(_label(item["title"], FONT_BASE, INK, 600))
            if item["detail"]:
                words.addWidget(_label(item["detail"], FONT_BODY, INK_2))
            row.addLayout(words, 1)
            col.addLayout(row)
