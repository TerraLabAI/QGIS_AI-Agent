# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import contextlib
import os

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import telemetry, telemetry_events
from ..core.protocol import StopCode
from ..core.qt_compat import qt_deleted
from ..core.settings import Settings
from . import style as S
from .account_card import AccountCard
from .cards_proposal import DiffTableCard, RecommendationCard
from .cards_question import QuestionCard
from .cards_run import _NEW_CHAT, _NO_RETRY, ErrorCard, InstallWaitCard, PermissionCard, QuotaPauseCard, run_ending
from .confirm_dialog import BADGE_PX, ROW_SPACING, SIDE_PAD, ConfirmDialog
from .folder_card import FolderCard
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .loader import DotsLoader, ElapsedClock, ShimmerLabel, user_waiting
from .mascot_stage import CARD, QUESTION
from .plain_fallback import built_or_plain
from .plugin_self_update import one_click_result_tracker, start_plugin_self_update
from .shared import AGENT_ACTION, PLUGIN_DIR
from .style import FONT_BASE, FONT_BODY, FONT_HINT, SPACE_CARD, SPACE_STAGE, SPACE_TIGHT
from .terralab_menu import open_plugin_manager_updates
from .widgets import ElidedLabel, Spinner


class _ChatPanelPrompts:

    def ask_folder(self, folder: str) -> None:


        self.close_folder_card()
        card = FolderCard(folder)
        card.decided.connect(self.folder_decided.emit)
        self._folder_card = card
        self._add(card)
        QTimer.singleShot(0, self._show_pending_card)

    def close_folder_card(self) -> None:

        card, self._folder_card = getattr(self, "_folder_card", None), None
        if not qt_deleted(card):
            card.close_unanswered()

    def set_folder_grants(self, grants) -> None:
        self.composer._folder_chip.set_grants(grants)

    def ask_permission(self, tool_call_id: str, run_id: str, sentence: str, args, addresses=None,
                       grant: str = "", group: str = "", preview=None) -> None:
        run = self._live_run(run_id)
        if run is None:






            self.permission_decided.emit(tool_call_id, "deny", False)
            return
        tool = self.message_list.tool_card(tool_call_id)
        name = tool.name if tool is not None else ""


        if tool is not None:
            self._reopened_tools[tool_call_id] = tool.is_expanded()
            tool.set_expanded(True)


            reveal = getattr(tool, "reveal_source", None)
            if callable(reveal):
                reveal(True)



        joined = next((c for c in reversed(run.permissions)
                       if isinstance(c, PermissionCard) and group and c.add_call(
                           tool_call_id, sentence, dict(args or {}), name=name, addresses=addresses,
                           group=group)), None)
        if joined is not None:
            joined.quiet = joined.quiet and tool is not None
            self.message_list.register_permission_card(tool_call_id, joined)

            self._wait_on_user(run_id, self.tr("Waiting for your approval"))
            QTimer.singleShot(0, self._show_pending_card)
            return
        card = PermissionCard(tool_call_id, sentence, dict(args or {}), name=name, addresses=addresses,
                              grant=grant, group=group, preview=preview)

        card.quiet = tool is not None
        card.decided.connect(self.permission_decided.emit)
        self._wait_on_user(run_id, self.tr("Waiting for your approval"))
        self.message_list.register_permission_card(tool_call_id, card)
        run.permissions.append(card)
        self._add(card)
        self.mascot_stage.card_shown(CARD, card, "card.permission")
        for button in card.findChildren(QPushButton):
            action = button.property(AGENT_ACTION)
            if action in ("allow", "deny"):
                self.mascot_stage.watch(button, f"permission.hover.{action}")



        QTimer.singleShot(0, self._show_pending_card)

    def show_call_running(self, run_id: str, tool_call_id: str) -> None:



        tool = self.message_list.tool_card(tool_call_id)
        if tool is not None and self._live_run(run_id) is not None:
            self.set_status_line(run_id, self.tr("Working"))

    def _wait_on_user(self, run_id: str, text: str) -> None:








        user_waiting(True)
        self.set_status_line(run_id, text)
        if self._status is not None:
            self._status.stop()
            for clock in self._status.findChildren(ElapsedClock):
                clock.hide()
        run = self._live_run(run_id)
        if run is not None and run.trace is not None and run.trace.is_live():
            self._hold_motion(run.trace)

    def _hold_motion(self, block) -> None:




        held = self.__dict__.setdefault("_held_motion", [])
        for kind in (Spinner, ShimmerLabel, DotsLoader):
            for part in block.findChildren(kind):


                if not part.isHidden():
                    part.stop()
                    if not any(part is h for h in held):
                        held.append(part)
        for clock in block.findChildren(ElapsedClock):
            if not clock.isHidden():
                clock.stop()
                clock.hide()
                held.append(clock)

    def _release_motion(self) -> None:
        user_waiting(False)
        for part in self.__dict__.pop("_held_motion", []):
            try:
                if isinstance(part, ElapsedClock):
                    part.show()
                elif not part.isHidden():
                    part.start()
            except RuntimeError:
                pass

    def _resume_line(self, run_id: str, tool_call_id: str = "") -> None:







        self.mascot_stage.cards_changed()
        run = self._live_run(run_id) if run_id else None
        if run is None or run_id != self._current_run:
            self._release_motion()
            self.composer.set_reply_placeholder("")
            return
        if any(callable(getattr(c, "is_open", None)) and c.is_open() for c in run.permissions):
            return
        self._release_motion()
        self.composer.set_reply_placeholder("")
        tool = self.message_list.tool_card(tool_call_id) if tool_call_id else None
        line = ""
        if tool is not None and getattr(tool, "ok", True) is None:
            line = tool.line()




        self._drop_status()
        self.set_status_line(run_id, line or self.tr("Thinking..."))

    def _show_pending_card(self) -> None:
        try:
            self.message_list.scroll_to_bottom()
        except (AttributeError, RuntimeError):
            pass

    def ask_question(self, tool_call_id: str, run_id: str, question: str, options,
                     allow_free_text: bool, recommended: int = -1, why: str = "",
                     multiple: bool = False, details=None,
                     header: str = "", pictures=None) -> None:











        run = self._live_run(run_id)
        task = run is None and self.tasks_panel.is_live(run_id)
        if run is None and not task:

            self.question_answered.emit(tool_call_id, "")
            return

        cards = self._task_cards.setdefault(run_id, []) if task else run.permissions
        open_card = next((c for c in reversed(cards)
                          if isinstance(c, QuestionCard) and c.is_open()), None)
        if open_card is not None:
            open_card.add_page(tool_call_id, question, list(options or []), allow_free_text,
                               recommended=recommended, why=why,
                               multiple=multiple, details=details, header=header, pictures=pictures)
            self.message_list.register_permission_card(tool_call_id, open_card)
            for row in open_card.option_rows():
                self.mascot_stage.watch(row, "question.hover")
            return
        card = QuestionCard(tool_call_id, question, list(options or []), allow_free_text,
                            recommended=recommended, why=why,
                            multiple=multiple, details=details, header=header, pictures=pictures)
        card.answered.connect(self.question_answered.emit)
        if not task:
            self._wait_on_user(run_id, self.tr("Waiting for your answer"))
        self.composer.set_reply_placeholder(self.tr("Reply"))
        self.message_list.register_permission_card(tool_call_id, card)
        cards.append(card)
        self._add(card)
        self.mascot_stage.card_shown(QUESTION, card, "card.question")
        for row in card.option_rows():
            self.mascot_stage.watch(row, "question.hover")
        if not self._composer_is_being_typed_in():
            card.focus()

    def show_install_wait(self, tool_call_id: str, run_id: str, name: str) -> None:


        run = self._live_run(run_id)
        if run is None:
            self.question_answered.emit(tool_call_id, "")
            return
        card = InstallWaitCard(tool_call_id, str(name or ""))
        card.answered.connect(self.question_answered.emit)
        self._wait_on_user(run_id, self.tr("Waiting for the install"))
        self.message_list.register_permission_card(tool_call_id, card)
        run.permissions.append(card)
        self._add(card)

    def ask_account(self, tool_call_id: str, run_id: str, need) -> None:


        run = self._live_run(run_id)
        if run is None:
            self.question_answered.emit(tool_call_id, "")
            return
        card = AccountCard(tool_call_id, dict(need or {}))
        card.answered.connect(self.question_answered.emit)
        self._wait_on_user(run_id, self.tr("Waiting for your answer"))
        self.message_list.register_permission_card(tool_call_id, card)
        run.permissions.append(card)
        self._add(card)

    def ask_recommendation(self, tool_call_id: str, run_id: str, title: str, proposal: str,
                           entity: str = "", value: str = "", confidence: str = "high",
                           alternatives=None) -> None:




        run = self._live_run(run_id)
        if run is None:

            self.recommendation_decided.emit(tool_call_id, "dismiss")
            return
        card = RecommendationCard(tool_call_id, run_id, title, proposal, entity, value,
                                  confidence, list(alternatives or []))
        card.decided.connect(self._on_recommendation_decided)
        self._wait_on_user(run_id, self.tr("Waiting for your answer"))
        self.message_list.register_permission_card(tool_call_id, card)
        run.permissions.append(card)
        self._add(card)

    def _on_recommendation_decided(self, tool_call_id: str, decision: str) -> None:
        self._card_answered(tool_call_id)
        self.recommendation_decided.emit(tool_call_id, decision)

    def _card_answered(self, tool_call_id: str) -> None:


        card = self.message_list.permission_card(tool_call_id)
        run_id = ""
        for run in self._runs.values():
            if card is not None and card in run.permissions:
                run_id = run.run_id
                break
        self._resume_line(run_id or self._current_run)

    def show_diff_table(self, run_id: str, title: str, columns, rows) -> None:





        card = DiffTableCard(run_id, title, list(columns or []), list(rows or []))
        card.applied.connect(self.diff_applied.emit)
        self._add(card)

    def _restore_tool_card(self, tool_call_id: str) -> None:

        was_open = self._reopened_tools.pop(tool_call_id, None)
        if was_open is None:
            return
        tool = self.message_list.tool_card(tool_call_id)
        if tool is not None:
            reveal = getattr(tool, "reveal_source", None)
            if callable(reveal):
                reveal(False)
            tool.set_expanded(bool(was_open))

    def resolve_question(self, tool_call_id: str, answer: str) -> None:
        card = self.message_list.permission_card(tool_call_id)
        if card is None:
            return
        if hasattr(card, "is_answered"):
            if not card.is_answered(tool_call_id):
                card.collapse(answer, tool_call_id)
            if card.is_open():
                return
        elif getattr(card, "answer", None) is None:
            card.collapse(answer)
        if isinstance(card, InstallWaitCard):

            card.cleanup()
            self.message_list.remove_widget(card)
        run_id = ""
        for run in self._runs.values():
            if card in run.permissions:
                run_id = run.run_id
                break
        self._resume_line(run_id or self._current_run)

    def resolve_permission(self, tool_call_id: str, decision: str, reason: str = "denied") -> None:
        self._restore_tool_card(tool_call_id)
        card = self.message_list.permission_card(tool_call_id)
        if card is None:
            return

        said = card.sentence_for(tool_call_id) if hasattr(card, "sentence_for") else card.sentence
        if hasattr(card, "resolve") and not card.resolve(tool_call_id):
            self.message_list.permission_cards.pop(tool_call_id, None)
            self._resolved_one_of_many(card, tool_call_id, decision, reason, said)
            return
        run_id = ""
        for run in self._runs.values():
            if card in run.permissions:
                run_id = run.run_id
                break
        if reason == "denied":



            if card.decision is None:
                card.collapse(decision)
            if run_id:
                for run in self._runs.values():
                    if card in run.permissions:
                        run.permissions.remove(card)
                self._mark_denied(run_id, tool_call_id, decision, reason, said, card)
                self._resume_line(run_id, tool_call_id if decision != "deny" else "")
            return


        if card.decision is None and not run_id:
            card.collapse(decision)
        self._release_motion()
        if run_id:



            if hasattr(card, "cleanup"):
                card.cleanup()
            self.message_list.remove_widget(card)
            for run in self._runs.values():
                if card in run.permissions:
                    run.permissions.remove(card)
            self._mark_denied(run_id, tool_call_id, decision, reason, said, card)

    def _resolved_one_of_many(self, card, tool_call_id: str, decision: str, reason: str,
                              said: str) -> None:

        run_id = next((r.run_id for r in self._runs.values() if card in r.permissions), "")
        if run_id:
            self._mark_denied(run_id, tool_call_id, decision, reason, said, card)

    def _mark_denied(self, run_id: str, tool_call_id: str, decision: str, reason: str, said: str,
                     card) -> None:




        if decision != "deny":
            return
        tool = self.message_list.tool_card(tool_call_id)
        if tool is not None and tool.ok is None:
            tool.mark_unfinished(reason)
        elif reason == "stopped":
            self._trace_for(run_id).add_note(f"{self.tr('Stopped')}: {said}")
        elif reason == "unanswered":
            self._trace_for(run_id).add_note(f"{self.tr('Not answered')}: {said}")
        else:
            self._trace_for(run_id).add_note(f"{card.decision_text('deny')}: {said}", failed=True)

    def show_error(self, run_id, code: str, message: str, retryable: bool,
                   details: str = "", retry_key: str = "", reason: str = "") -> None:
        run_id = str(run_id or "")[:256]
        if run_id and self._live_run(run_id) is None:
            return
        code = str(code or "UNKNOWN")[:100]
        message = str(message or "")[:2000]
        details = str(details or "")[:4000]
        self._last_error = message or code
        self.mascot_stage.troubled()



        self._error_said[run_id or ""] = (message or "").strip()




        ending = (code, str(reason or ""))
        short, more = run_ending(code, reason, message)
        retryable = bool(retryable) and ending not in _NO_RETRY
        run = self._runs.get(run_id) if run_id else None

        def build():
            card = ErrorCard(run_id or "", code, short, retryable, details,
                             continuable=str(code or "") in StopCode.RESUMABLE, more=more,
                             new_chat=ending in _NEW_CHAT, glyph=run is None or run.trace is None)
            card.new_chat_requested.connect(self.new_thread_requested.emit)
            key = str(retry_key or "")[:256]
            if key and not run_id:

                card.retry_requested.connect(lambda _run_id, key=key: self.retry_requested.emit(key))
            else:
                card.retry_requested.connect(self.retry_requested.emit)
            card.continue_requested.connect(self.continue_requested.emit)
            if run_id and retryable:
                card.undo_retry_requested.connect(self.undo_retry_requested.emit)
                if self._current_run is None:
                    card.set_undo_retry(self._answer_points().get(run_id, ("",))[0] == "undo")
                self._error_cards[run_id] = card
            return card

        self._add(built_or_plain(build, "\n".join(part for part in (short or message or code, more) if part),
                                 "ErrorCard", run_id))

    def open_checkpoints(self) -> None:







        self.header.open_checkpoints()

    def show_restore_warning(self, checkpoint_id: str, discard: bool = False, edits: bool = False,
                             whole: bool = True, requests: int = 0, layers=None, hand_files=None,
                             forward: bool = False) -> None:












        old = getattr(self, "_restore_dialog", None)
        if old is not None:
            try:
                old.reject()
            except RuntimeError:
                pass
        requests = max(0, int(requests or 0))
        hand = [str(name) for name in (hand_files or []) if name]
        if hand:

            title = (self.tr("You changed {file} by hand").format(file=hand[0]) if len(hand) == 1
                     else self.tr("You changed {n} files by hand").format(n=len(hand)))
        elif discard:
            title = self.tr("Go back to the start of the chat?")
        elif forward:
            title = self.tr("Redo changes?")
        elif requests > 1:
            title = self.tr("Undo {n} requests?").format(n=requests)
        else:
            title = self.tr("Undo changes?")
        points = []
        if hand:
            points.append(("pencil", self.tr("Undo would put the AI agent's version over your changes. Yours stays in "
                                             "Map history as Your edits.")))
        if discard:
            points.append(("lu.history", self.tr("Back to the project as this chat found it.") if whole
                           else self.tr("Back to the oldest version still kept.")))
        elif requests > 1:
            later = requests - 1
            points.append(("lu.undo-2", self.tr("This also removes the changes from 1 later request.")
                           if later == 1 else
                           self.tr("This also removes the changes from {n} later requests.").format(n=later)))
        if edits and not hand:
            points.append(("pencil", self.tr("Edits made since this point are kept in Map history first.")))
        dialog = ConfirmDialog(self.window(), title=title,
                               confirm_text=(self.tr("Undo anyway") if hand else
                                             self.tr("Redo") if forward else self.tr("Undo")),
                               cancel_text=self.tr("Keep my edits") if hand else "",
                               note=", ".join(hand) if len(hand) > 1 else "",
                               points=points, object_name="restoreConfirm")
        items = [item for item in (layers or []) if isinstance(item, dict) and item.get("name")]
        if items:
            dialog.layout().insertWidget(2, _LayerList(items, dialog))
        dialog.checkpoint_id, dialog.discard = checkpoint_id, bool(discard)
        dialog.accepted.connect(lambda: self._on_restore_confirmed(checkpoint_id, discard))
        dialog.finished.connect(lambda _code: dialog.deleteLater())
        self._restore_dialog = dialog
        dialog_id = id(dialog)
        dialog.destroyed.connect(lambda *_a: self._forget_restore_dialog(dialog_id))
        dialog.open()

    def _forget_restore_dialog(self, dialog_id: int) -> None:
        dialog = getattr(self, "_restore_dialog", None)
        if dialog is not None and id(dialog) == dialog_id:
            self._restore_dialog = None

    def _on_restore_confirmed(self, checkpoint_id: str, discard: bool) -> None:



        if discard:
            QTimer.singleShot(1, lambda: None if qt_deleted(self) else self.discard_all_requested.emit(True))
        else:
            QTimer.singleShot(
                1, lambda: None if qt_deleted(self) else self.restore_requested.emit(checkpoint_id, True))

    def show_quota_pause(self, run_id: str, message: str) -> None:

        paid = bool(self._paid_plan if self._plan_known else (self._usage[1] > 0 and self._usage[3]))
        card = QuotaPauseCard(run_id, message, offer_pro=not paid)
        card.upgrade_requested.connect(lambda: self._on_upgrade("quota_card"))

        self._error_said[run_id or ""] = card.message.strip()
        self._add(card)
        if not paid:
            self._note_upsell("quota_card")

    def show_notice(self, notice: dict) -> None:

        if notice:
            self.notice_bar.show_notice(notice)
        else:
            self.notice_bar.clear()

    def offer_crash_comment(self, key: str) -> None:

        self.crash_comment_bar.offer(key)

    def crash_comment_done(self, key: str) -> None:
        self.crash_comment_bar.confirm(key)

    def crash_comment_failed(self, key: str) -> None:
        self.crash_comment_bar.failed(key)

    def show_update(self, version: str, note: str = "", required: bool = False,
                    installed: str = "") -> None:


        if required or self._update_refused:
            self.update_banner.hide()
            self.update_gate.offer(version, note, installed)
        else:
            self.update_gate.hide()
            self.update_banner.offer(version, note)
        self._show_thread_surface()

    def show_update_required(self, sentence: str) -> None:



        self._update_refused = True
        if not self.update_gate.version:
            self.update_banner.hide()
            self.update_gate.refuse(sentence)
        self._show_thread_surface()

    def show_update_download(self, version: str) -> None:

        self.update_gate.hide()
        self.update_banner.offer_download(version)
        self._show_thread_surface()

    def _update_now(self, version: str) -> None:






        if not version:
            open_plugin_manager_updates()
            return
        self.update_clicked.emit(version)



        telemetry.track(telemetry_events.PLUGIN_UPDATE_PROMPT_CLICKED, {
            "offered_version": version, "action": "one_click", "result": "started"})
        Settings().update_pressed = version
        self.update_banner.set_busy(True)
        self.update_gate.set_busy(True)

        def fallback() -> None:
            for card in (self.update_banner, self.update_gate):
                with contextlib.suppress(RuntimeError):
                    card.set_busy(False)
            open_plugin_manager_updates()

        start_plugin_self_update(os.path.basename(PLUGIN_DIR), version, fallback,
                                 on_result=one_click_result_tracker(version),
                                 is_busy=self.composer.is_running)

    def clear_update(self) -> None:

        if self._update_refused:
            return
        was_gated = self.update_gate.isVisibleTo(self)
        self.update_gate.hide()
        self.update_banner.hide()
        if was_gated:
            self._show_thread_surface()


_LIST_SHOWN = 4


def _layer_glyph(name: str, layer_id: str = "") -> str:




    try:
        from qgis.core import QgsProject

        from .layer_links import _glyph_from_project

        project = QgsProject.instance()
        layer = project.mapLayer(layer_id) if layer_id else None
        if layer is None and not layer_id:
            found = project.mapLayersByName(name)
            layer = found[0] if len(found) == 1 else None
        if layer is None:
            return "layers"
        provider = str(layer.providerType() or "").lower()
        if provider in ("wms", "xyz", "arcgismapserver") or "vectortile" in provider:
            return "globe"
        return _glyph_from_project(layer.id())
    except Exception:  # noqa: BLE001
        return "layers"


class _LayerList(QWidget):




    def __init__(self, items: list, parent=None):
        super().__init__(parent)

        self._qss_label = scale_qss_font_px(
            f"font-size: {FONT_HINT}px; color: {S.INK_3}; background: transparent;")
        self._qss_name = scale_qss_font_px(f"font-size: {FONT_BASE}px; color: {S.INK}; background: transparent;")
        self._ink = S.INK_2
        col = QVBoxLayout(self)
        indent = scale_px_length(BADGE_PX) + ROW_SPACING
        col.setContentsMargins(SIDE_PAD + indent, 0, SIDE_PAD, SPACE_STAGE)
        col.setSpacing(SPACE_TIGHT)
        known = all(item.get("group") in ("removed", "restored") for item in items)
        if known:

            groups = [(self.tr("Taken off the map"), [i for i in items if i["group"] == "removed"]),
                      (self.tr("Put back as before"), [i for i in items if i["group"] == "restored"])]
        else:
            groups = [(self.tr("Layers affected"), list(items))]
        self._hidden: list = []
        shown = 0
        for label, members in groups:
            if not members:
                continue
            head = QLabel(label, self)
            head.setStyleSheet(self._qss_label)
            col.addSpacing(2 if col.count() == 0 else 6)
            col.addWidget(head)
            hidden_head = shown >= _LIST_SHOWN
            if hidden_head:
                head.hide()
                self._hidden.append(head)
            for item in members:
                row = self._row(str(item["name"]), str(item.get("id") or ""))
                col.addWidget(row)
                if shown >= _LIST_SHOWN:
                    row.hide()
                    self._hidden.append(row)
                shown += 1
        rest = shown - _LIST_SHOWN
        if rest > 0:
            self._more = QPushButton(self.tr("+{n} more").format(n=rest), self)
            self._more.setObjectName("restoreLayersMore")
            self._more.setCursor(Qt.CursorShape.PointingHandCursor)
            self._more.setStyleSheet(scale_qss_font_px(
                "QPushButton { background: transparent; border: none; padding: 4px 0; text-align: left;"
                f" font-size: {FONT_BODY}px; color: {S.INK_2}; }}"
                f"QPushButton:hover {{ color: {S.INK}; }}"))
            self._more.clicked.connect(self._expand)
            col.addWidget(self._more, 0, Qt.AlignmentFlag.AlignLeft)

    def _row(self, name: str, layer_id: str = "") -> QWidget:
        from qgis.PyQt.QtGui import QColor

        row = QWidget(self)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_CARD)
        glyph = QLabel(row)
        glyph.setFixedSize(14, 14)
        glyph.setPixmap(pixmap_for(row, _layer_glyph(name, layer_id), 14, QColor(self._ink)))
        line.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        label = ElidedLabel(name, row, mode=Qt.TextElideMode.ElideMiddle)
        label.setStyleSheet(self._qss_name)
        line.addWidget(label, 1)
        return row

    def _expand(self) -> None:
        for widget in self._hidden:
            widget.show()
        self._hidden = []
        self._more.hide()
        dialog = self.window()
        if dialog is not None:
            dialog.adjustSize()
