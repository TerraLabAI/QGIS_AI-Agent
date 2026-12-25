# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import math

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFontMetricsF
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..icons import has_glyph, pixmap_for
from ..widgets import ElidedLabel
from . import common as C
from .pressable import Pressable, labels_through

_ROW_H = 36
_ROW_PAD = 10
_GLYPH_PX = 18
_RAIL_PAD = 12
_RAIL_MAX_W = 280


class RailRow(Pressable):


    selected = pyqtSignal(str)

    def __init__(self, key: str, text: str, glyph: str, parent=None, primary: bool = False):
        super().__init__(parent, radius=C.RADIUS_ROW,
                         rest=lambda: C.T.selected if self._current else None,
                         hover=lambda: C.T.selected if self._current else C.T.hover,
                         press=lambda: C.T.press)
        self.setCheckable(True)
        self.key = key
        self._current = False
        self.setFixedHeight(C.px(_ROW_H))
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(_ROW_PAD), 0, C.px(_ROW_PAD), 0)
        row.setSpacing(C.px(_ROW_PAD))
        self._glyph_name = glyph
        self._glyph = bool(glyph)
        self._icon = None
        if glyph:
            self._icon = QLabel(self)
            self._icon.setStyleSheet("background: transparent;")
            self._icon.setFixedWidth(C.px(_GLYPH_PX))
            row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)
            self._paint_glyph()
        self._label = ElidedLabel(text, self)
        self._label.setStyleSheet(C.text_qss(C.NAME_PX if primary else C.BODY_PX, C.T.text,
                                           C.MEDIUM if primary else 400))
        row.addWidget(self._label, 1, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.clicked.connect(lambda: self.selected.emit(self.key))
        self.setAccessibleName(text)
        self.setToolTip(text)

    def nextCheckState(self) -> None:  # noqa: N802

        pass

    def natural_width(self) -> int:

        self._label.ensurePolished()


        width = math.ceil(QFontMetricsF(self._label.font()).horizontalAdvance(self._label.full_text()))
        if self._glyph:
            width += C.px(_GLYPH_PX) + C.px(_ROW_PAD)
        return width + 2 * C.px(_ROW_PAD)

    def set_current(self, current: bool) -> None:
        if self._current != bool(current):
            self._current = bool(current)
            self.setChecked(self._current)
            self._paint_glyph()
            self.update()

    def _paint_glyph(self) -> None:

        if self._icon is not None:
            self._icon.setPixmap(pixmap_for(self._icon, C.line_glyph(self._glyph_name), C.px(_GLYPH_PX),
                                            QColor(C.T.text if self._current else C.T.text_2)))


class LibraryRail(QFrame):


    selected = pyqtSignal(str)

    def __init__(self, places: list, active: str, parent=None, quiet: tuple = ()):
        super().__init__(parent)
        self.setObjectName("librarySidebar")
        self.setStyleSheet(f"QFrame#librarySidebar {{ background: {C.T.rail}; border-right: 1px solid {C.T.border}; }}")
        self._active = active
        self._rows: dict[str, RailRow] = {}
        self._owner: dict[str, str] = {}
        self._groups: dict[str, list] = {}
        col = QVBoxLayout(self)
        col.setContentsMargins(0, C.px(C.SPACE_2), 0, C.px(C.SPACE_1))
        col.setSpacing(C.px(12))
        places_col = QVBoxLayout()
        pad = C.px(_RAIL_PAD)
        places_col.setContentsMargins(pad, 0, pad, 0)
        places_col.setSpacing(C.px(2))
        for key, glyph, name in places:

            places_col.addWidget(self._place_row(key, glyph, name, primary=key not in quiet))
        col.addLayout(places_col)
        rule = QFrame(self)
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {C.T.border}; margin: 0 {pad + C.px(_ROW_PAD)}px;")
        col.addWidget(rule)
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(C.scroll_qss())
        self._body = QWidget(self._scroll)
        self._col = QVBoxLayout(self._body)
        self._col.setContentsMargins(pad, 0, pad, 0)
        self._col.setSpacing(C.px(2))
        self._col.addStretch(1)
        self._scroll.setWidget(self._body)
        col.addWidget(self._scroll, 1)
        self.set_place(active)

    def _place_row(self, key: str, glyph: str, name: str, primary: bool = False) -> RailRow:
        self._groups[key] = []
        row = RailRow(key, name, glyph, self, primary=primary)
        row.selected.connect(self.selected.emit)
        self._rows[key] = row
        return row

    def set_place(self, place: str) -> None:
        if place not in self._groups:
            return
        if place != self._active:
            self._scroll.verticalScrollBar().setValue(0)
        self._active = place
        for key in self._groups:
            self._rows[key].set_current(key == place)
        for key, owner in self._owner.items():
            self._rows[key].setVisible(owner == place)

    def set_groups(self, place: str, groups: list, looks: dict | None = None) -> None:

        for key in self._groups[place]:
            row = self._rows.pop(key)
            self._owner.pop(key)
            self._col.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._groups[place] = []
        for key, text in groups:
            if key in self._rows:
                continue
            glyph = (looks or {}).get(key, ("", ""))[0]
            row = RailRow(key, text, glyph if has_glyph(glyph) else "layers", self._body)
            row.selected.connect(self.selected.emit)
            self._col.insertWidget(self._col.count() - 1, row)
            row.setVisible(place == self._active)
            self._rows[key] = row
            self._owner[key] = place
            self._groups[place].append(key)
        widest = max(row.natural_width() for row in self._rows.values())
        width = widest + 2 * C.px(_RAIL_PAD) + 12
        self._preferred = max(C.px(C.RAIL_W), min(C.px(_RAIL_MAX_W), width))
        self.fit_width(self.window().width())

    def fit_width(self, available: int) -> None:
        self.setFixedWidth(min(self._preferred, max(C.px(194), round(available * 0.28))))

    def set_current(self, key: str) -> None:
        place = self._owner.get(key, key)
        if place in self._groups and place != self._active:
            self.set_place(place)
        for group in self._owner:
            self._rows[group].set_current(group == key)

    def place(self) -> str:
        return self._active

    def keys(self) -> list:
        return list(self._rows)
