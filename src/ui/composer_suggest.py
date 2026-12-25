# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

import re

from qgis.PyQt.QtCore import QEvent, QObject, QPointF, Qt

from ..core import security, telemetry
from ..core import telemetry_events as ev
from ..core.qt_compat import qt_deleted
from .style import HIT_PX

_POINTER_EVENTS = (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                   QEvent.Type.Leave)


def _goes_on_from(suggestion: str, typed: str) -> bool:
    return bool(typed) and suggestion.casefold().startswith(typed.casefold()) and len(suggestion) > len(typed)


class ComposerSuggest(QObject):


    def __init__(self, composer, text_box):
        super().__init__(composer)
        self._composer = composer
        self._box = text_box
        self._suggester = None
        self._rows: list[tuple[str, str]] = []
        self._predictions: dict[str, tuple[str, str]] = {}
        self._counted = ""
        self._shown_runs: dict[str, None] = {}
        self._word_taken = ""
        self._writing = False
        self._on_key = False
        text_box.installEventFilter(self)
        self._viewport = text_box.viewport()
        self._viewport.setMouseTracking(True)
        self._viewport.installEventFilter(self)
        text_box.textChanged.connect(self._on_text)
        text_box.cursorPositionChanged.connect(self.sync)

    def attach(self, suggester) -> None:
        self._suggester = suggester
        suggester.ready.connect(self._on_ready)
        suggester.predicted.connect(self._on_predicted)



    def _typed(self) -> str:
        return self._box.text().lstrip()

    def _quiet(self) -> bool:
        cursor = self._box.textCursor()
        return (self._suggester is None or not self._suggester.predictions_enabled or self._composer.suggest_quiet()
                or self._box.isReadOnly() or self._box.sheet().isVisible() or bool(self._box.mentions())
                or cursor.hasSelection() or not cursor.atEnd())

    @property
    def _prediction(self) -> tuple[str, str]:
        return self._predictions.get(self._composer.thread_key(), ("", ""))

    def _drop_prediction(self) -> None:
        self._predictions.pop(self._composer.thread_key() or "", None)

    def _suggestion(self) -> tuple[str, str, str]:

        if self._quiet():
            return "", "", ""
        typed = self._typed()
        if typed and not self._box.hasFocus():
            return "", "", ""
        _, prediction = self._prediction
        if prediction and (not typed or _goes_on_from(prediction, typed)):
            return "next", "", prediction
        if not self._suggester.available:
            return "", "", ""
        intent, text = next((row for row in self._rows if _goes_on_from(row[1], typed)), ("", ""))
        return ("typing", intent, text) if text else ("", "", "")

    def predicting(self) -> bool:
        return bool(self._prediction[1]) and not self._typed() and not self._quiet()

    def refresh(self) -> None:

        if self._suggester is not None:
            self._suggester.cancel()
        self._rows = []
        self._paint()

    def sync(self) -> None:

        if self._suggester is not None and self._quiet():
            self._suggester.cancel()
            self._rows = []
        self._paint()

    def _paint(self) -> str:
        kind, intent, whole = self._suggestion()
        self._box.set_ghost(whole[len(self._typed()):] if whole else "")
        self._composer.suggestion_drawn()
        if kind == "next":
            run = self._run_id()
            if run and run not in self._shown_runs:
                self._shown_runs[run] = None
                if len(self._shown_runs) > 24:
                    self._shown_runs.pop(next(iter(self._shown_runs)))
                self._track(ev.AGENT_SUGGESTION_SHOWN, "next", "", choice_count=1)
        elif whole and whole != self._counted:
            self._counted = whole
            self._track(ev.AGENT_SUGGESTION_SHOWN, kind, intent, choice_count=1)
        return kind

    def _run_id(self) -> str:
        return self._prediction[0]

    def _track(self, event: str, kind: str, intent: str, run_id: str = "", **extra) -> None:
        props = {"kind": kind, **extra}
        if intent:
            props["intent"] = intent
        if kind == "next" and (run_id or self._run_id()):
            props["run_id"] = run_id or self._run_id()
        telemetry.track(event, props)

    def _on_text(self) -> None:
        if self._writing or self._suggester is None:
            return
        typed = self._typed()


        kind = self._paint()
        quiet = kind == "next" or not self._box.hasFocus() or self._quiet()
        self._suggester.typed(typed, quiet=quiet, thread_id=self._composer.thread_key())

    def _on_ready(self, items, asked: str) -> None:
        typed = self._typed()
        if not typed.casefold().startswith(asked.strip().casefold()):
            return
        rows = [(str(i.get("intent") or ""), str(i.get("text") or "")) for i in items or [] if isinstance(i, dict)]
        rows = [row for row in rows if row[1]]

        self._rows = rows + [row for row in self._rows if row not in rows and _goes_on_from(row[1], typed)]
        self._paint()

    def _on_predicted(self, thread_id: str, run_id: str, text: str) -> None:
        here = thread_id == self._composer.thread_key()
        if not thread_id or not run_id or self._suggester is None or not self._suggester.predictions_enabled:
            return
        if here and self._composer.is_running():
            return
        self._predictions.pop(thread_id, None)
        self._predictions[thread_id] = (run_id, text)
        if len(self._predictions) > 24:
            self._predictions.pop(next(iter(self._predictions)))
        if here and self._paint() == "next":
            self._suggester.cancel()

    def forget_prediction(self) -> None:
        self._drop_prediction()
        self.refresh()



    def _take(self, key: str, kind: str, intent: str, text: str) -> None:
        if not text:
            return
        self._rows = []
        typed = self._typed()
        run_id = self._run_id()
        self._drop_prediction()
        security.note_model_text(text, typed)
        self._writing = True
        try:
            self._box.set_text(text)
        finally:
            self._writing = False
        self._paint()
        self._track(ev.AGENT_SUGGESTION_TAKEN, kind, intent, run_id, key=key)
        if self._suggester is not None:
            self._suggester.taken()
            self._suggester.typed(text, quiet=True)

    def _take_word(self) -> None:

        kind, intent, whole = self._suggestion()
        typed = self._box.text()
        rest = whole[len(self._typed()):]
        word = re.match(r"\s*\S+", rest)
        if not whole or word is None:
            return
        security.note_model_text(typed + word.group(), typed)
        self._writing = True
        try:
            self._box.set_text(typed + word.group())
        finally:
            self._writing = False
        self._paint()
        if whole != self._word_taken:
            self._word_taken = whole
            self._track(ev.AGENT_SUGGESTION_TAKEN, kind, intent, key="word")

    def _dismiss(self) -> None:
        kind, intent, _text = self._suggestion()
        self._rows = []
        run_id = self._run_id()
        self._drop_prediction()
        self._paint()
        self._track(ev.AGENT_SUGGESTION_DISMISSED, kind or "next", intent, run_id)
        if self._suggester is not None:
            self._suggester.dismissed()

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._box:
            if event.type() == QEvent.Type.FocusIn:
                self._paint()
            elif event.type() == QEvent.Type.FocusOut:
                if self._suggester is not None:
                    self._suggester.cancel()

                if self._typed():
                    self._box.set_ghost("")
                return False
        if watched is not self._box:
            if watched is self._viewport and event.type() in _POINTER_EVENTS and not qt_deleted(self._box):
                return self._pointer(event)
            return False
        kind = event.type()
        if kind not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        key, modifiers = event.key(), event.modifiers()
        if not self._box.ghost():
            return False
        by_word = key == Qt.Key.Key_Right and modifiers in (Qt.KeyboardModifier.ControlModifier,
                                                            Qt.KeyboardModifier.AltModifier)
        if not by_word and modifiers not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
            return False
        if key not in (Qt.Key.Key_Tab, Qt.Key.Key_Right, Qt.Key.Key_Escape):
            return False
        if kind == QEvent.Type.ShortcutOverride:

            event.accept()
            return True
        if by_word:
            self._take_word()
        elif key == Qt.Key.Key_Escape:
            self._dismiss()
        else:
            self._take("tab" if key == Qt.Key.Key_Tab else "right", *self._suggestion())
        return True

    def _pointer(self, event) -> bool:

        kind = event.type()
        if kind == QEvent.Type.Leave:
            self._point_at_key(False)
            return False
        hot = False
        if self._box.ghost():
            rect = self._box.ghost_key_rect()
            grow = max(0.0, (HIT_PX - rect.height()) / 2)
            hot = not rect.isEmpty() and rect.adjusted(-4, -grow, 4, grow).contains(QPointF(event.pos()))
        self._point_at_key(hot and event.buttons() in (Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton))
        if not hot or kind == QEvent.Type.MouseMove or event.button() != Qt.MouseButton.LeftButton:
            return False
        self._point_at_key(False)
        self._box.setFocus()
        self._take("click", *self._suggestion())
        return True

    def _point_at_key(self, hot: bool) -> None:
        if hot == self._on_key:
            return
        self._on_key = hot
        self._box.set_ghost_key_hot(hot)
        self._viewport.setCursor(
            Qt.CursorShape.PointingHandCursor if hot else Qt.CursorShape.IBeamCursor)

    def shutdown(self) -> None:
        if self._suggester is not None:
            pairs = ((self._suggester.ready, self._on_ready), (self._suggester.predicted, self._on_predicted))
            for signal, slot in pairs:
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            self._suggester = None
