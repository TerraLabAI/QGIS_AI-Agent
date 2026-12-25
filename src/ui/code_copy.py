# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QApplication

from ..core.qt_compat import one_shot
from .shared import tr
from .style import GREEN, HIT_PX, HOVER, INK_3, RADIUS_CONTROL
from .widgets import IconButton

_COPIED_MS = 1500
_QSS = (
    f"QToolButton {{ background: transparent; border: none; border-radius: {RADIUS_CONTROL}px; padding: 0; }}"
    f"QToolButton:hover {{ background: {HOVER}; }}"
)


class CodeCopyButton(IconButton):


    def __init__(self, viewport):
        super().__init__(viewport, None, 14, tr("Copy"), _QSS)
        self.setFixedSize(HIT_PX, HIT_PX)
        self._code = ""
        self._timer = one_shot(self, self._reset, _COPIED_MS)
        self.clicked.connect(self._on_click)
        self._reset()
        self.hide()

    def show_on(self, seat, code: str) -> None:

        if code != self._code:
            self._code = code
            self._reset()
        self.move(seat.topLeft())
        self.show()
        self.raise_()

    def _on_click(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None or not self._code:
            return
        clipboard.setText(self._code)
        self.set_icon("lu.check", 14, QColor(GREEN))
        self.setToolTip(tr("Copied"))
        self._timer.start()

    def _reset(self) -> None:
        self._timer.stop()
        self.set_icon("lu.copy", 14, QColor(INK_3))
        self.setToolTip(tr("Copy"))
