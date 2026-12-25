# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

import html

from qgis.core import QgsTask
from qgis.PyQt.QtCore import QEvent, Qt
from qgis.PyQt.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ..api.terralab_client import TerraLabClient
from ..core.host_platform import prefers_reduced_motion, report_versions
from ..core.log_scrub import scrub_secrets, scrub_user_paths
from ..core.logger import log_warning, recent_logs
from ..core.privacy_notice import has_accepted_privacy_notice
from ..core.prompt_intent import looks_like_gis_prompt
from ..core.served_state import PRODUCT_ID, get_contact_url
from ..core.task_start import add_task
from .dock.about import CONTACT_QSS
from .font_scale import apply_font_scale_to_tree, scale_px_length, scale_qss_font_px
from .mascot import GAZE, LIVE, Mascot
from .session_export import render_markdown
from .shared import exec_dialog, tr
from .style import (
    _BTN_GHOST,
    _BTN_PRIMARY,
    ACCENT,
    BTN_PILL_PX,
    BTN_SMALL_PX,
    CARD_PADDING,
    DIALOG_PADDING,
    FONT_BASE,
    FONT_HINT,
    INK,
    INSET,
    LINE,
    LINE_INPUT,
    RADIUS_CONTROL,
    RED,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_STAGE,
    SPACE_TIGHT,
    SURFACE,
    keyboard_ring,
    with_platform_font,
)
from .transcript import redact_signed_urls
from .widgets import placeholder_ink, start_at_reading_edge

_BOX_QSS = scale_qss_font_px(
    f"QPlainTextEdit#fbBox {{ font-size: {FONT_BASE}px; color: {INK}; background: {SURFACE};"
    f" border: 1px solid {LINE_INPUT}; border-radius: {RADIUS_CONTROL}px; padding: 8px 8px; }}"
    f"QPlainTextEdit#fbBox:focus {{ border-color: {ACCENT}; }}"
    f"QFrame#fbPromptBar {{ background: {INSET}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_CONTROL}px; }}"
    f"QLabel#fbPromptHint {{ font-size: {FONT_HINT}px; color: {INK}; background: transparent; }}")


def _form_link() -> str:

    return f'<a href="form" style="color: {INK};">{html.escape(tr("contact form"))}</a>'




_LOG_LINES_MAX = 300
_CONVERSATION_CHARS_MAX = 380_000


def _clean(text: str) -> str:

    return scrub_secrets(scrub_user_paths(text))


def diagnostic_text(error_message: str = "", run_id: str = "") -> str:

    lines = ["=== AI Agent error report ===", ""]
    if error_message:
        lines.extend(["--- Error ---", _clean(error_message), ""])
    if run_id:
        lines.extend(["--- Run ---", f"Run ID: {run_id}", ""])
    found = report_versions()
    lines.extend([
        "--- Plugin ---",
        f"Version: {found.get('plugin_version', 'unknown')}",
        "",
        "--- System ---",
        f"OS: {found.get('os', '')} {found.get('os_version', '')}".rstrip(),
        f"Architecture: {found.get('arch', 'unknown')}",
        f"Python: {found['python_version']}",
        f"QGIS: {found.get('qgis_version', 'unknown')}",
    ])
    lines.extend(["", "--- Server policy ---", _policy_line()])
    lines.extend(["", "--- Recent logs ---", recent_logs(), "", "=== End of report ==="])
    return _clean("\n".join(lines))


def _policy_line() -> str:







    try:
        from ..core import tuning

        snap = tuning.snapshot()
    except Exception:  # noqa: BLE001
        return "unavailable"
    tuned = {key: value for key, value in snap.items() if key != "version" and value}
    if not tuned:
        return "none in force (the values this build shipped with)"
    parts = [f"v{snap.get('version', 0)}"]
    parts += [f"{section}: {values}" for section, values in sorted(tuned.items())]
    return "; ".join(parts)


def feedback_payload(message: str, conversation: str, run_id: str, entry: str, rating: str = "") -> dict:


    accepted = has_accepted_privacy_notice()
    lines = [_clean(line) for line in recent_logs().splitlines()][-_LOG_LINES_MAX:] if accepted else []
    conversation = conversation if accepted else ""
    try:
        from ..core import telemetry
        session = telemetry.session_id()
    except Exception:  # noqa: BLE001
        session = ""
    context = {**report_versions(), "session_id": session, "run_id": run_id, "entry": entry}
    body = {
        "product_id": PRODUCT_ID, "kind": "feedback",
        "message": redact_signed_urls((message or "").strip())[:1500],
        "conversation": conversation,
        "context": {key: value for key, value in context.items() if value},
        "log_lines": lines, "line_count": len(lines), "truncated": False,
    }
    if rating in ("up", "down"):
        body["rating"] = rating
    return body


class _SendTask(QgsTask):


    def __init__(self, report: dict, auth: dict, done):
        from ..core.qt_compat import task_flags

        super().__init__("AI Agent feedback", task_flags(QgsTask, hidden=True))
        self._report, self._auth, self._done = report, dict(auth), done
        self.answer: dict = {}

    def run(self) -> bool:

        try:
            self.answer = TerraLabClient().send_feedback(self._report, self._auth) or {}
        except Exception as exc:  # noqa: BLE001
            self.answer = {"error": str(exc), "code": "CLIENT_ERROR"}
        return not self.answer.get("error")

    def finished(self, ok: bool) -> None:
        self._auth.clear()
        done, self._done = self._done, None
        if done is not None:
            done(bool(ok), self.answer)


class FeedbackDialog(QDialog):


    def __init__(self, error_message: str = "", run_id: str = "", parent=None, report_provider=None,
                 auth_provider=None, entry: str = "panel", move_to_chat=None):
        super().__init__(parent)
        with_platform_font(self)
        self.setWindowTitle(tr("Report a problem"))
        self.setModal(True)
        self.setMinimumWidth(scale_px_length(440))
        self._run_id = str(run_id or "")
        self._error = str(error_message or "")
        self._entry = entry


        self._provider = report_provider
        self._auth_provider = auth_provider
        self._move_to_chat = move_to_chat
        self._export: dict | None = None
        self._task = None
        self.sent = False
        self.moved_to_chat = False

        self.setObjectName("feedbackDialog")
        self.setStyleSheet(CONTACT_QSS + _BOX_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING)
        layout.setSpacing(SPACE_OUTER)
        head = QHBoxLayout()
        head.setSpacing(SPACE_OUTER)
        self._seat = QWidget(self)
        self._seat.setFixedSize(scale_px_length(46), scale_px_length(54))
        self._mascot = Mascot(self._seat)
        self._mascot.set_watch(self)
        self._mascot.set_mode(GAZE if prefers_reduced_motion() else LIVE)
        self._mascot.set_mood("listen")
        head.addWidget(self._seat, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(SPACE_TIGHT)
        title = QLabel(tr("Report a problem"), self)
        title.setObjectName("ctTitle")
        words.addWidget(title)
        subtitle = QLabel(tr("We read every message and use it to improve AI Agent."), self)
        subtitle.setObjectName("ctSub")
        subtitle.setWordWrap(True)
        words.addWidget(subtitle)
        head.addLayout(words, 1)
        layout.addLayout(head)

        card = QFrame(self)
        card.setObjectName("ctCard")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(SPACE_STAGE, SPACE_STAGE, SPACE_STAGE, CARD_PADDING)
        inner.setSpacing(SPACE_OUTER)
        self._text = QPlainTextEdit(card)
        self._text.setObjectName("fbBox")
        self._text.setAccessibleName(tr("Describe what happened"))
        self._text.setPlaceholderText(tr("What happened, and what did you expect? E.g. the buffer came out in degrees, "
                                         "not metres."))
        placeholder_ink(self._text)
        start_at_reading_edge(self._text)
        self._text.setTabChangesFocus(True)
        self._text.installEventFilter(self)
        self._text.setFixedHeight(scale_px_length(132))
        self._text.textChanged.connect(self._sync_send)
        inner.addWidget(self._text)


        self._prompt_bar = QFrame(card)
        self._prompt_bar.setObjectName("fbPromptBar")
        prompt_row = QHBoxLayout(self._prompt_bar)
        prompt_row.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        prompt_row.setSpacing(SPACE_CARD)
        self._prompt_hint = QLabel(tr("This looks like a map task for AI Agent, not a bug report."), self._prompt_bar)
        self._prompt_hint.setObjectName("fbPromptHint")
        self._prompt_hint.setWordWrap(True)
        prompt_row.addWidget(self._prompt_hint, 1)
        self._move_btn = QPushButton(tr("Move to chat"), self._prompt_bar)
        self._move_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._move_btn.setStyleSheet(_BTN_GHOST)
        keyboard_ring(self._move_btn)
        self._move_btn.setFixedHeight(scale_px_length(BTN_SMALL_PX))
        self._move_btn.setAutoDefault(False)
        self._move_btn.clicked.connect(self._on_move_to_chat)
        prompt_row.addWidget(self._move_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._prompt_bar.hide()
        inner.addWidget(self._prompt_bar)
        self._note = QLabel(self._note_text(), card)
        self._note.setObjectName("ctNote")
        self._note.setWordWrap(True)
        inner.addWidget(self._note)
        self._failure = QLabel(card)
        self._failure.setWordWrap(True)
        for label in (self._note, self._failure):
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            label.linkActivated.connect(self._open_form)
        self._failure.setStyleSheet(
            scale_qss_font_px(f"color: {RED}; font-size: {FONT_HINT}px; background: transparent;"))
        self._failure.hide()
        inner.addWidget(self._failure)
        layout.addWidget(card)

        row = QHBoxLayout()
        row.setSpacing(SPACE_CARD)
        row.addStretch(1)
        self._cancel = QPushButton(tr("Cancel"), card)
        self._cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel.setStyleSheet(_BTN_GHOST)
        keyboard_ring(self._cancel)
        self._cancel.setFixedHeight(scale_px_length(BTN_PILL_PX))
        self._cancel.setAutoDefault(False)
        self._cancel.clicked.connect(self.reject)
        row.addWidget(self._cancel)
        self._send = QPushButton(tr("Send"), card)
        self._send.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send.setStyleSheet(_BTN_PRIMARY)
        keyboard_ring(self._send)
        self._send.setFixedHeight(scale_px_length(BTN_PILL_PX))

        self._send.ensurePolished()
        metrics = self._send.fontMetrics()
        self._send.setMinimumWidth(max(scale_px_length(84), 32 + max(
            metrics.horizontalAdvance(tr("Send")), metrics.horizontalAdvance(tr("Sending...")))))
        self._send.clicked.connect(self._on_send)
        row.addWidget(self._send)
        inner.addSpacing(SPACE_TIGHT)
        inner.addLayout(row)
        apply_font_scale_to_tree(self)
        self.adjustSize()
        from .shared import available_screen_rect
        available = available_screen_rect(self)
        target_w = max(self.width(), scale_px_length(520))
        target_h = self.height()
        if available is not None:
            target_w = min(target_w, max(320, available.width() - 48))
            target_h = min(target_h, max(280, available.height() - 48))
        self.resize(target_w, target_h)
        self._mascot.put(self._seat.width() / 2.0, self._seat.height() - 2.0, scale_px_length(44))
        self._sync_send()
        self._text.setFocus()

    def _auth(self) -> dict:
        try:
            headers = self._auth_provider() if callable(self._auth_provider) else {}
        except Exception:  # noqa: BLE001
            return {}
        return headers if isinstance(headers, dict) and headers.get("Authorization") else {}

    def _note_text(self) -> str:
        if not self._auth():
            return tr("Sign in to send this report here, or use the {link}.").format(link=_form_link())
        if not has_accepted_privacy_notice():
            return tr("Sent with plugin, QGIS and system versions, without the log or this chat.")
        return tr("Sent with this conversation and the plugin's recent log.")

    def _open_form(self, _href: str = "") -> None:
        from .external_links import open_external_url
        from .team_questions import contact_form_url

        open_external_url(contact_form_url(get_contact_url(), "plugin", "bug"), parent=self)

    def eventFilter(self, obj, event):  # noqa: N802

        if obj is self._text and event.type() == QEvent.Type.KeyPress \
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            self._on_send()
            return True
        return super().eventFilter(obj, event)

    def _sync_send(self) -> None:
        raw = self._text.toPlainText()
        self._send.setEnabled(bool(raw.strip()) and self._task is None
                              and bool(self._auth()))
        show_prompt_bar = callable(self._move_to_chat) and self._task is None and looks_like_gis_prompt(raw)
        self._prompt_bar.setVisible(show_prompt_bar)

    def _on_move_to_chat(self) -> None:
        text = self._text.toPlainText().strip()
        if not text or not callable(self._move_to_chat) or self._task is not None:
            return
        self._move_to_chat(text)
        self.moved_to_chat = True
        self.reject()

    def report(self) -> dict | None:

        if self._export is None and self._provider is not None:
            try:
                self._export = self._provider(self._run_id, self._error)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"The session report could not be built: {exc}")
                self._provider = None
        return self._export

    def conversation(self) -> str:

        export = self.report()
        if export is None:
            return diagnostic_text(self._error, self._run_id)

        return _clean(render_markdown(export))[-_CONVERSATION_CHARS_MAX:]

    def payload(self) -> dict:

        return feedback_payload(self._text.toPlainText(), self.conversation(), self._run_id, self._entry)

    def _on_send(self) -> None:
        auth = self._auth()
        if not auth or not self._text.toPlainText().strip() or self._task is not None:
            return
        self._failure.hide()
        self._send.setText(tr("Sending..."))
        self._text.setReadOnly(True)
        task = _SendTask(self.payload(), auth, self._on_answer)
        self._task = task

        _IN_FLIGHT.add(task)
        task.taskCompleted.connect(lambda t=task: _IN_FLIGHT.discard(t))
        task.taskTerminated.connect(lambda t=task: _IN_FLIGHT.discard(t))
        self._sync_send()
        if not add_task(task):
            _IN_FLIGHT.discard(task)
            self._on_answer(False, {"code": "CLIENT_ERROR"})

    def _on_answer(self, ok: bool, answer: dict) -> None:
        from ..core.qt_compat import qt_deleted

        if qt_deleted(self):
            return
        self._task = None
        try:
            self._send.setText(tr("Send"))
            self._text.setReadOnly(False)
        except RuntimeError:
            return
        if ok:
            self.sent = True
            self.accept()
            return
        if answer.get("code") == "RATE_LIMITED":
            self._failure.setText(tr("Several reports in a short time. Try again in a few minutes."))
        else:
            self._failure.setText(tr("Could not send. Check your connection, or use the {link}.")
                                  .format(link=_form_link()))
        self._failure.show()
        self._sync_send()

    def reject(self) -> None:

        super().reject()


def _near(widget, name: str):

    node = widget
    for _ in range(12):
        if node is None:
            return None
        found = getattr(node, name, None)
        if callable(found):
            return found
        node = node.parent() if hasattr(node, "parent") else None
    return None


def _owner_window(widget):
    try:
        from qgis.utils import iface
        main = iface.mainWindow() if iface is not None else None
    except Exception:  # noqa: BLE001
        main = None
    if main is not None:
        return main
    return widget.window() if widget is not None else None


def show_feedback(parent=None, error_message: str = "", run_id: str = "", entry: str = "panel") -> bool:





    try:
        from ..core import telemetry
        from ..core import telemetry_events as ev

        telemetry.track(ev.ERROR_REPORT_OPENED, {"has_error": bool(error_message)})
    except Exception:  # nosec B110
        pass


    dialog = FeedbackDialog(error_message, run_id, _owner_window(parent), _near(parent, "diagnostics_provider"),
                            _near(parent, "auth_header_provider"), entry,
                            move_to_chat=_near(parent, "move_feedback_to_chat"))
    from ..core.qt_compat import qt_deleted

    _IN_FLIGHT.add(dialog)
    try:
        exec_dialog(dialog)
    finally:
        _IN_FLIGHT.discard(dialog)
        if not qt_deleted(dialog):
            dialog.deleteLater()
    sent = False if qt_deleted(dialog) else bool(dialog.sent)
    if sent and (parent is None or not qt_deleted(parent)):
        host = _near(parent, "feedback_sent")
        if host is not None:
            host()
    return sent


def send_answer_words(widget, run_id: str, rating: str, text: str, done) -> bool:




    auth_provider = _near(widget, "auth_header_provider")
    try:
        auth = auth_provider() if auth_provider is not None else {}
    except Exception:  # noqa: BLE001
        auth = {}
    if not text.strip() or not isinstance(auth, dict) or not auth.get("Authorization"):
        return False
    conversation = ""
    provider = _near(widget, "diagnostics_provider")
    if provider is not None:
        try:
            from .session_export import render_markdown

            conversation = _clean(render_markdown(provider(run_id, "")))[-_CONVERSATION_CHARS_MAX:]
        except Exception as exc:  # noqa: BLE001
            log_warning(f"The session report could not be built: {exc}")
    task = _SendTask(feedback_payload(text, conversation, run_id, "answer", rating), auth,
                     lambda ok, _answer: done(ok))
    _IN_FLIGHT.add(task)
    task.taskCompleted.connect(lambda: _IN_FLIGHT.discard(task))
    task.taskTerminated.connect(lambda: _IN_FLIGHT.discard(task))
    if not add_task(task):
        _IN_FLIGHT.discard(task)
        return False
    return True



_IN_FLIGHT: set = set()
