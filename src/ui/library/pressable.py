# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QLabel, QWidget

from ..cards_click import PressSurface
from ..shared import event_pos
from . import common


def mouse_through(*widgets) -> None:
    for widget in widgets:
        widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


def labels_through(root: QWidget) -> None:

    mouse_through(*root.findChildren(QLabel))


class Pressable(PressSurface):


    def __init__(self, parent=None, radius: int = 10, rest=None, hover=None, press=None,
                 focus: Qt.FocusPolicy = Qt.FocusPolicy.TabFocus):
        super().__init__(parent, focus)

        self._radius = radius
        self._rest = rest
        self._hover_colour = hover or (lambda: common.T.hover)
        self._press_colour = press or (lambda: common.T.press)
        self._hovered = False
        self._pressed = False
        self._focused = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _state_changed(self) -> None:

        self.update()

    def set_focused(self, focused: bool) -> None:
        self._focused = bool(focused)
        self.update()

    @staticmethod
    def _colour(value):
        value = value() if callable(value) else value
        return QColor(value) if value else None

    def enterEvent(self, event):  # noqa: N802
        self._hovered = True
        self._state_changed()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hovered = False
        self._pressed = False
        self._state_changed()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802


        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._state_changed()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            inside = self.rect().contains(event_pos(event))
            self._state_changed()
            event.accept()
            if inside:
                self.click()
            return
        super().mouseReleaseEvent(event)

    def background(self) -> QColor | None:
        if self._pressed:
            return self._colour(self._press_colour)
        if self._hovered:
            return self._colour(self._hover_colour) or self._colour(self._rest)
        return self._colour(self._rest)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def has_ring(self) -> bool:

        return self._focused or self.hasFocus()

    def _draw_ring(self) -> bool:
        return self.has_ring()

    def paintEvent(self, event):  # noqa: N802
        colour = self.background()
        ring = self._draw_ring()
        if (colour is not None and colour.alpha() > 0) or ring:
            painter = QPainter(self)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                if colour is not None and colour.alpha() > 0:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(colour)
                    painter.drawRoundedRect(QRectF(self.rect()), self._radius, self._radius)
                if ring:
                    painter.setPen(QPen(QColor(common.T.text), 2))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), self._radius, self._radius)
            finally:
                painter.end()
        super().paintEvent(event)
