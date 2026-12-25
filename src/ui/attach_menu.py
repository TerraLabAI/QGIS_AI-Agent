# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

from qgis.PyQt.QtCore import QPoint, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QFrame, QVBoxLayout, QWidget

from ..core import skills
from ..core.i18n import layout_direction
from .popover_rows import _POPOVER_QSS, _Row
from .shared import (
    keep_on_screen,
    paint_styled_ground,
    place_by_box,
    round_popup_corners,
    screen_area_at,
    show_popped,
    tr,
)
from .style import INK_3, LINE_STRONG, RADIUS_PANEL, SPACE_CARD, SPACE_TIGHT, SURFACE

SHEET_WIDTH = 260
_MIN_WIDTH = 200
_SHEET_QSS = _POPOVER_QSS + (
    f"QFrame#attachPopover {{ background: {SURFACE};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_PANEL}px; }}"
    f"QFrame#attachPopover QLabel#exampleTitle:disabled {{ color: {INK_3}; }}"
)


def _anchored_x(top_left: QPoint, panel: QWidget | None, width: int) -> int:

    x = top_left.x()
    if panel is None:
        return x
    left = panel.mapToGlobal(QPoint(0, 0)).x() + 4
    right = left + panel.width() - 8
    return max(left, min(x, right - width))


def place_below(popover: QWidget, anchor: QWidget, panel: QWidget | None, width: int) -> None:






    top_left = anchor.mapToGlobal(QPoint(0, 0))
    x = _anchored_x(top_left, panel, width)
    y = top_left.y() + anchor.height() + 6
    area = screen_area_at(top_left, anchor)
    if area is not None:
        bottom = area.bottom()
        if y + popover.height() > bottom:
            above = top_left.y() - popover.height() - 6


            y = above if above >= area.top() else max(area.top(), bottom - popover.height())
    popover.move(QPoint(*keep_on_screen(x, y, width, popover.height(), area)))


def next_enabled(enabled: list, current: int, key) -> int:

    step = 1 if key == Qt.Key.Key_Down else -1
    if current not in enabled:
        return enabled[0 if step == 1 else -1]
    return enabled[(enabled.index(current) + step) % len(enabled)]


class AttachPopover(QFrame):


    add_files_requested = pyqtSignal()
    add_layer_requested = pyqtSignal()
    examples_requested = pyqtSignal()
    sources_requested = pyqtSignal()
    skills_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setLayoutDirection(layout_direction())
        round_popup_corners(self)
        self.setObjectName("attachPopover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_SHEET_QSS)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._rows: list[_Row] = []
        self._focus = -1

        self._col = QVBoxLayout(self)

        self._col.setContentsMargins(SPACE_CARD, SPACE_CARD, SPACE_CARD, SPACE_CARD)
        self._col.setSpacing(SPACE_TIGHT)
        self._add_row(
            _Row("lu.paperclip", "", self.tr("Add files from your computer"), "", "", self, bare=True),
            self.add_files_requested)
        self._layer_row = _Row(
            "lu.layers", "", self.tr("Attach a layer of this project"), "", "", self, bare=True)
        self._add_row(



            self._layer_row,
            self.add_layer_requested)
        rule = QFrame(self)
        rule.setObjectName("examplesRule")
        rule.setFixedHeight(1)
        holder = QVBoxLayout()
        holder.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        holder.addWidget(rule)
        self._col.addLayout(holder)
        for glyph, title, signal in (
            ("lu.image", tr("Examples"), self.examples_requested),
            ("lu.globe", self.tr("Data sources"), self.sources_requested),
            ("lu.scroll-text", tr("Skills"), self.skills_requested),
        ):
            self._add_row(_Row(glyph, "", title, "", "", self, bare=True), signal)
        self._skills_row = self._rows[-1]

    def set_layers_available(self, available: bool) -> None:







        row = self._layer_row
        row.setEnabled(bool(available))
        row.setCursor(Qt.CursorShape.PointingHandCursor if available else Qt.CursorShape.ArrowCursor)
        row._full_note = "" if available else self.tr("No layers in this project yet.")
        row._note.setVisible(not available)
        row._elide()

    def _add_row(self, row: _Row, signal) -> None:
        row.clicked.connect(lambda: self._choose(signal))
        self._col.addWidget(row)
        self._rows.append(row)

    def _choose(self, signal) -> None:
        self.hide()
        signal.emit()

    def show_by(self, box: QWidget, panel: QWidget | None = None) -> None:

        panel = panel or box.window()

        self._skills_row.setVisible(bool(skills.mine()))
        self.ensurePolished()
        natural = max(row.natural_width() for row in self._rows) + 2 * (SPACE_CARD + self.frameWidth())
        width = min(max(SHEET_WIDTH, natural), max(_MIN_WIDTH, box.width()))
        self._set_focus(-1)
        if panel is not None:
            width = min(width, panel.width() - 8)
        self.setFixedWidth(max(1, width))
        for row in self._rows:
            row._elide()
        self._col.activate()
        self.setFixedHeight(self._col.sizeHint().height())
        show_popped(self, place_by_box(self, box))
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        for row in self._rows:
            row._elide()

    def paintEvent(self, event):  # noqa: N802
        paint_styled_ground(self)
        super().paintEvent(event)

    def _set_focus(self, index: int) -> None:
        for i, row in enumerate(self._rows):
            row.set_focused(i == index)
        self._focus = index

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide()
            return
        enabled = [i for i, row in enumerate(self._rows) if row.isEnabled() and not row.isHidden()]
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and enabled:
            self._set_focus(next_enabled(enabled, self._focus, key))
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self._focus in enabled:
            self._rows[self._focus].click()
            return
        super().keyPressEvent(event)
