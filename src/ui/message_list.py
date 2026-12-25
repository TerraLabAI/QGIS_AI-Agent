# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import contextlib
from functools import partial

from qgis.PyQt.QtCore import (
    QAbstractAnimation,
    QPropertyAnimation,
    QSize,
    Qt,
    QVariantAnimation,
)
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QLayout,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.qt_compat import qt_deleted
from .card_base import reduced_motion
from .icons import icon_for
from .style import (
    _BTN_SCROLL_PILL,
    _SCROLL_AREA_QSS,
    CARD_PADDING,
    EASE_ENTER,
    MOTION_FADE_MS,
    MOTION_MOVE_MS,
    SPACE_OUTER,
)



_NAV_KEYS = frozenset((
    Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
    Qt.Key.Key_Home, Qt.Key.Key_End,
))
_STICKY_SLACK = 4
_TOP_AIR = 24


_FADE_MS = MOTION_FADE_MS


_SCROLL_MS = MOTION_MOVE_MS


_PILL_PX = 28
_PILL_ICON_PX = 14
_BAR_PX = 8


_LIST_QSS = (_SCROLL_AREA_QSS
             + "QScrollBar::handle:vertical:disabled { background: transparent; }")


class _Column(QWidget):











    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())


class MessageList(QScrollArea):


    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("messageList")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)









        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.verticalScrollBar().setEnabled(False)
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)



        self._scroll_styled = False
        self.setStyleSheet(_LIST_QSS)

        self._build_content()

        self._stick = True
        self._clamped = False
        self._ride = None
        self._held = 0
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(self._on_range_changed)
        bar.valueChanged.connect(self._on_value_changed)
        bar.sliderPressed.connect(self._on_bar_pressed)
        bar.actionTriggered.connect(lambda _action: self._on_bar_pressed())

        self.tool_cards: dict = {}
        self.traces: dict = {}
        self.trace_blocks: dict = {}
        self.permission_cards: dict = {}

        self._pill = QToolButton(self)
        self._pill.setObjectName("scrollPill")
        self._pill.setStyleSheet(_BTN_SCROLL_PILL)


        self._pill.setToolTip(self.tr("Scroll to bottom"))
        self._pill.setAccessibleName(self.tr("Scroll to bottom"))
        self._pill.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._pill.setIconSize(QSize(_PILL_ICON_PX, _PILL_ICON_PX))
        self._pill.setFixedSize(_PILL_PX, _PILL_PX)
        self._pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pill.setFocusPolicy(Qt.FocusPolicy.NoFocus)


        self._pill.clicked.connect(lambda _checked=False: self.scroll_to_bottom())
        self._pill.hide()

    def _build_content(self) -> None:



        self._content = _Column(self)
        self._insert_before = None
        self._content.setObjectName("messageContent")
        self._content.setAutoFillBackground(False)
        self._layout = QVBoxLayout(self._content)


        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)




        self._layout.setContentsMargins(CARD_PADDING, _TOP_AIR, CARD_PADDING - _BAR_PX, SPACE_OUTER)
        self._layout.setSpacing(SPACE_OUTER)
        self._layout.addStretch(1)
        self.setWidget(self._content)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if not self._scroll_styled:
            self._scroll_styled = True
            self.setStyleSheet(_LIST_QSS)
            self._pill.setIcon(icon_for(self._pill, "arrow_down", _PILL_ICON_PX))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._update_pill()

    def _place_pill(self) -> None:


        viewport = self.viewport().geometry()
        x = viewport.x() + (viewport.width() - _PILL_PX) // 2
        y = viewport.y() + viewport.height() - _PILL_PX - SPACE_OUTER
        self._pill.setGeometry(max(0, x), max(0, y), _PILL_PX, _PILL_PX)
        self._pill.raise_()

    @contextlib.contextmanager
    def inserting_before(self, before: QWidget):





        previous = self._insert_before
        self._insert_before = before
        try:
            yield
        finally:
            self._insert_before = previous

    def add_widget(self, widget: QWidget, before: QWidget | None = None, animate: bool = True) -> None:





        if widget is None or widget is self._content:
            return


        if self._layout.indexOf(widget) >= 0:
            return
        index = self._layout.count() - 1
        if before is not None:
            found = self._layout.indexOf(before)
            if found >= 0:
                index = found
        if self._insert_before is not None:
            boundary = self._layout.indexOf(self._insert_before)
            if boundary >= 0:
                index = min(index, boundary)
        self._layout.insertWidget(index, widget)
        if animate and self.isVisible():
            self._fade_in(widget)

    def _fade_in(self, widget: QWidget) -> None:


        try:
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            fade = QPropertyAnimation(effect, b"opacity", widget)
            fade.setDuration(_FADE_MS)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(EASE_ENTER)
            fade.finished.connect(lambda: self._drop_effect(widget))







            widget._fade_anim = fade
            fade.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        except (RuntimeError, AttributeError, TypeError):
            self._drop_effect(widget)

    @staticmethod
    def _stop_fade(widget: QWidget) -> None:

        fade = getattr(widget, "_fade_anim", None)
        if fade is None:
            return
        try:
            fade.stop()
        except (RuntimeError, AttributeError):
            pass
        try:
            widget._fade_anim = None
        except (RuntimeError, AttributeError):
            pass

    @staticmethod
    def _drop_effect(widget: QWidget) -> None:
        try:
            widget.setGraphicsEffect(None)
        except (RuntimeError, AttributeError):
            pass

    def remove_widget(self, widget: QWidget) -> None:
        if widget is None:
            return
        if qt_deleted(widget):
            self._forget(widget)
            return
        if self._layout.indexOf(widget) < 0:
            return
        self._stop_widget(widget)
        try:
            self._layout.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        except (RuntimeError, AttributeError):
            pass




        self._forget(widget)

    def _forget(self, widget) -> None:

        for registry in (self.permission_cards, self.tool_cards, self.traces):
            for key in [k for k, v in registry.items() if v is widget]:
                registry.pop(key, None)
        for run_id, blocks in list(self.trace_blocks.items()):
            if widget in blocks:
                kept = [b for b in blocks if b is not widget]
                if kept:
                    self.trace_blocks[run_id] = kept
                else:
                    self.trace_blocks.pop(run_id, None)

    def _end(self) -> int:
        end = self._layout.count()
        if self._insert_before is not None:
            boundary = self._layout.indexOf(self._insert_before)
            if boundary >= 0:
                end = boundary
        return end

    def widgets(self) -> list:
        items = []
        for i in range(self._end()):
            item = self._layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None:
                items.append(w)
        return items

    def reverse_widgets(self):

        for i in range(self._end() - 1, -1, -1):
            item = self._layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None:
                yield w

    def last_widget(self, ignore=None) -> QWidget | None:

        return next((w for w in self.reverse_widgets() if w is not ignore), None)

    def is_empty(self) -> bool:
        return self._layout.count() <= 1

    def _stop_widget(self, widget: QWidget) -> None:
        self._stop_fade(widget)
        stop = getattr(widget, "cleanup", None)
        if callable(stop):
            try:
                stop()
            except (RuntimeError, AttributeError):
                pass

    def stop_animations(self) -> None:

        self._stop_ride()
        for widget in self.widgets():
            self._stop_widget(widget)

    def clear(self) -> None:




        self.stop_animations()
        old = self.takeWidget()
        self._build_content()
        if old is not None:
            old.hide()
            old.deleteLater()
        self.tool_cards.clear()
        self.traces.clear()
        self.trace_blocks.clear()
        self.permission_cards.clear()
        self._stick = True


        self._pill.hide()

    def register_tool_card(self, tool_call_id: str, card) -> None:
        self.tool_cards[tool_call_id] = card

    def tool_card(self, tool_call_id: str):
        return self.tool_cards.get(tool_call_id)

    def register_trace(self, run_id: str, trace) -> None:


        self.traces[run_id] = trace
        self.trace_blocks.setdefault(run_id, []).append(trace)

    def trace(self, run_id: str):
        return self.traces.get(run_id)

    def traces_of(self, run_id: str) -> list:
        return list(self.trace_blocks.get(run_id, ()))

    def register_permission_card(self, tool_call_id: str, card) -> None:
        self.permission_cards[tool_call_id] = card

    def permission_card(self, tool_call_id: str):
        return self.permission_cards.get(tool_call_id)

    def scroll_to_bottom(self, animate: bool = True) -> None:

        bar = self.verticalScrollBar()
        target = bar.maximum()
        self._stick = True
        self._pill.hide()
        if not animate or reduced_motion(self) or abs(target - bar.value()) < 8:
            bar.setValue(target)
            return
        self._stop_ride()
        ride = QVariantAnimation(self)
        ride.setDuration(_SCROLL_MS)
        ride.setStartValue(0.0)
        ride.setEndValue(1.0)
        ride.setEasingCurve(EASE_ENTER)


        ride.valueChanged.connect(partial(self._ride_to, bar.value()))



        ride.finished.connect(self._ride_finished)
        self._ride = ride
        ride.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _ride_to(self, start: int, share: float) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(round(start + (bar.maximum() - start) * share))

    def _stop_ride(self) -> None:

        ride = getattr(self, "_ride", None)
        self._ride = None
        if ride is None:
            return
        try:
            ride.stop()
        except (RuntimeError, AttributeError):
            pass

    def _ride_finished(self) -> None:

        self._ride = None
        self._update_pill()

    def hold_view(self) -> None:




        self._held += 1

    def release_view(self) -> None:

        self._held = max(0, self._held - 1)
        if not self._held:
            self._stick = self.at_bottom()
            self._update_pill()

    def at_bottom(self) -> bool:
        bar = self.verticalScrollBar()
        return bar.value() >= bar.maximum() - _STICKY_SLACK

    def wheelEvent(self, event):  # noqa: N802



        self._stop_ride()
        super().wheelEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in _NAV_KEYS:
            self._stop_ride()
        super().keyPressEvent(event)

    def _on_bar_pressed(self) -> None:
        self._stop_ride()

    def _on_value_changed(self, value: int) -> None:
        bar = self.verticalScrollBar()
        if self._clamped:




            self._clamped = False
        else:
            self._stick = value >= bar.maximum() - _STICKY_SLACK
        self._update_pill()

    def _on_range_changed(self, _low: int, high: int) -> None:
        bar = self.verticalScrollBar()

        self._clamped = bar.value() > high
        bar.setEnabled(high > 0)
        if self._stick and not self._held:
            self.verticalScrollBar().setValue(high)
        self._update_pill()

    def _update_pill(self) -> None:






        bar = self.verticalScrollBar()
        if bar.maximum() <= 0 or self.at_bottom() or getattr(self, "_ride", None) is not None:
            self._pill.hide()
            return
        self._place_pill()
        self._pill.show()
