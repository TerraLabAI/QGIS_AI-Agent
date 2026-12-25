# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import time

from qgis.PyQt.QtCore import QCoreApplication, QEvent, Qt, QTimer, QUrl, pyqtSignal

from ..core import openui, telemetry, tuning
from ..core import telemetry_events as ev
from ..core.qt_compat import one_shot, qt_deleted
from ..core.snapshot_report import run_change_items
from ..core.threads import now_iso
from .blocks import SKILLS_PAGE_LINK
from .bubbles import AgentBubble, StatusLine, UserBubble, take_stream_stats
from .cards_run import RunSummaryCard
from .cards_tool import ToolCard
from .chat_panel_shared import CompactionDivider, _is_nothing_changed, _Run
from .external_links import open_local_path
from .feedback_dialog import send_answer_words
from .file_card import FileCardStack, in_layers_panel
from .file_links import (
    SOURCE_SCHEME,
    gis_data_path,
    is_safe_to_open,
    note_written_page,
    path_from_url,
    reveal_target,
)
from .layer_links import RunChangesRow, layer_id_from_url, layer_of_file, linkify_files, linkify_layers
from .loader import quiet_words, user_is_waiting, user_waiting, waited_between
from .mascot import step_event
from .plain_fallback import built_or_plain
from .plan_card import PlanCard
from .shared import TURN_DIVIDER_OBJECT
from .trace import RunTrace
from .transform_row import TransformationRow


REPORT_BUILT_CALLS = 20


YEARLY_NOTICE_ID = "yearly_offer_2026_11"


def _worth_a_report(run: _Run) -> bool:







    text = run.bubble.text().strip() if run.bubble is not None else ""
    if not text or text.endswith("?") or not run.tools or run.wrote_page:
        return False
    if run.produced and len(run.tools) > REPORT_BUILT_CALLS:
        return False
    if openui.FENCE_TAG in text:
        return True
    rows = 0
    for line in text.splitlines():
        line = line.strip()
        item = line.startswith(("- ", "* ", "|")) or line[:1].isdigit() and line.split(" ", 1)[0].rstrip(".)").isdigit()
        rows += item and any(ch.isdigit() for ch in line.lstrip("0123456789.) "))
    return rows >= 3





QUIET_LINE_S = 15.0


REPORT_DECISION_WAIT_MS = 4000


def _track(event: str, run_id: str, **props) -> None:
    try:
        telemetry.track(event, {"run_id": run_id, **props})
    except Exception:  # nosec B110
        pass


class _ChatPanelRuns:

    regenerate_requested = pyqtSignal(str)

    def _run(self, run_id: str) -> _Run:
        run = self._runs.get(run_id)
        if run is None:
            run = _Run(run_id)
            self._runs[run_id] = run
        return run

    def _live_run(self, run_id: str) -> _Run | None:








        run_id = str(run_id or "")
        if not run_id or run_id != self._current_run:
            return None
        run = self._runs.get(run_id)
        if run is not None and run.trace is not None and qt_deleted(run.trace):

            run.trace = None
        return run

    def _bubble_for(self, run_id: str) -> AgentBubble:




        run = self._run(run_id)
        last = self.message_list.last_widget(ignore=self._status)
        if run.bubble is None or last is not run.bubble:
            run.bubble = AgentBubble()
            run.bubble.run_id = run_id
            run.bubble.link_activated.connect(self._on_bubble_link)
            self._add(run.bubble)
            if run.trace is not None:
                run.trace.close()
            if run_id == self._current_run:



                self._show_status(run, self._status.text() if self._status_alive()
                                  else self.tr("Thinking"))
        return run.bubble

    def answer_row(self, run_id: str, animate: bool = True) -> AgentBubble:


        bubble = AgentBubble()
        bubble.run_id = run_id
        bubble.link_activated.connect(self._on_bubble_link)
        bubble.set_wordless(True)
        self._wire_answer(bubble, run_id)
        self._add(bubble, animate=animate)
        return bubble

    def _trace_for(self, run_id: str) -> RunTrace:





        run = self._run(run_id)







        last = next((w for w in self.message_list.reverse_widgets()
                     if w is run.trace or not self._leaves_block_last(run, w)), None)
        if run.trace is None or last is not run.trace:
            self._drop_status()
            if run.trace is not None:
                run.trace.close()
            if run.bubble is not None and last is run.bubble:
                run.bubble.end_text()
            run.trace = RunTrace(run_id, started=time.monotonic(),
                                 reduced_motion=self._reduced_motion)
            self.message_list.register_trace(run_id, run.trace)
            self._add(run.trace)
        return run.trace

    def _plan_card_for(self, run_id: str) -> PlanCard:






        run = self._run(run_id)
        if run.plan is None:
            run.plan = PlanCard(run_id, reduced_motion=self._reduced_motion)
            last = self.message_list.last_widget(ignore=self._status)
            if run.trace is not None and last is run.trace and run.trace.is_live():
                self.message_list.add_widget(run.plan, before=run.trace)
            else:
                self._add(run.plan)
        return run.plan

    def _leaves_block_last(self, run: _Run, widget) -> bool:








        if widget is self._status or widget.isHidden() or getattr(widget, "decision", None) is not None:
            return True
        return any(card is widget for card in run.permissions) and \
            callable(getattr(widget, "is_open", None)) and bool(widget.is_open())

    def _show_status(self, run: _Run, text: str) -> None:



        if run.trace is not None:
            run.trace.close()
        if self._status is None:
            self._status = StatusLine(text, reduced_motion=self._reduced_motion)
            self.message_list.add_widget(self._status)
        else:
            self._status.set_text(text)

    def _status_alive(self) -> bool:

        if qt_deleted(self._status):
            self._status = None
        return self._status is not None

    def _drop_status(self) -> None:
        if self._status is not None:
            self.message_list.remove_widget(self._status)
            self._status = None

    def begin_run(self, run_id: str) -> None:
        run_id = str(run_id or "").strip()
        if not run_id:
            return
        self._end_feedback_ask()
        self._run(run_id).started = time.monotonic()
        self._current_run = run_id
        self._last_run = run_id
        self._changed_layers = []
        self._run_changes = None
        self._drop_status()
        self._show_status(self._run(run_id), self.tr("Thinking"))
        self._quiet_said = None
        self._news(run_id)
        if self.__dict__.get("_quiet_timer") is None:
            self._quiet_timer = QTimer(self)
            self._quiet_timer.setInterval(1000)
            self._quiet_timer.timeout.connect(self._quiet_tick)
        self._quiet_timer.start()
        self.composer.set_running(True)
        self.mascot_stage.run_began()
        self._watch_canvas()



        self._changed_count = 0

        for widget in self.message_list.widgets():
            if isinstance(widget, AgentBubble):
                widget.set_report_offer(False)
        self._sync_answer_restores()
        self._show_thread_surface()
        self._sync_queue()

    def _news(self, run_id: str) -> None:

        if run_id and run_id == self._current_run:
            self._quiet_since = time.monotonic()
            self._show_quiet("")

    def _quiet_tick(self) -> None:


        run = self._live_run(self._current_run)
        timer = self.__dict__.get("_quiet_timer")
        if run is None:
            if timer is not None:
                timer.stop()
            return
        now = time.monotonic()
        since = self.__dict__.get("_quiet_since") or now
        quiet = now - since - waited_between(since, now)
        text = ""
        if quiet >= tuning.threshold("quiet_line_s", QUIET_LINE_S, 10.0, 600.0) \
                and not user_is_waiting() and not getattr(self, "_link_prev", None) \
                and not self.__dict__.get("_compacting"):

            running = next((c for c in reversed(run.tools) if c.ok is None and not c.ended), None)
            text = quiet_words(quiet, running.name if running is not None else None)
        self._show_quiet(text)

    def _show_quiet(self, text: str) -> None:


        run = self._live_run(self._current_run)
        status = self._status_alive()
        if status:
            self._status.set_quiet(text)
        block = run.trace if run is not None else None
        if block is not None and not qt_deleted(block):
            block.set_quiet("" if status else text)

    def _watch_canvas(self) -> None:




        if getattr(self, "_draw_timer", None) is not None:
            return
        try:
            from qgis.utils import iface

            canvas = iface.mapCanvas() if iface is not None else None
        except Exception:  # noqa: BLE001
            canvas = None
        if canvas is None:
            return
        self._draw_timer = one_shot(self, lambda: self._on_long_draw(canvas), 500)
        self._drawing_block = None
        self._watched_canvas = canvas
        canvas.renderStarting.connect(self._draw_timer.start)
        canvas.mapCanvasRefreshed.connect(self._on_draw_done)

    def _unwatch_canvas(self) -> None:
        canvas = getattr(self, "_watched_canvas", None)
        timer = getattr(self, "_draw_timer", None)
        self._watched_canvas = None
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
        if canvas is not None:
            from ..core.qt_compat import disconnect_quietly
            if timer is not None:
                disconnect_quietly(canvas, "renderStarting", timer.start)
            disconnect_quietly(canvas, "mapCanvasRefreshed", self._on_draw_done)

    def _on_long_draw(self, canvas) -> None:
        from ..core.qt_compat import qt_deleted
        if qt_deleted(self) or qt_deleted(canvas):
            return
        run = self._live_run(self._current_run)
        block = run.trace if run is not None else None
        if block is None or not block.is_live() or not canvas.isDrawing():
            return
        block.set_note(self.tr("Drawing the map"))
        self._drawing_block = block
        self._news(self._current_run)

    def _on_draw_done(self) -> None:
        from ..core.qt_compat import qt_deleted
        if qt_deleted(self):
            return
        timer = getattr(self, "_draw_timer", None)
        if timer is not None and not qt_deleted(timer):
            timer.stop()
        block, self._drawing_block = self._drawing_block, None
        if block is not None:
            try:
                block.set_note("")
            except RuntimeError:
                pass

    def append_user_message(self, run_id: str, text: str, chips, attachments, selection=None) -> None:
        if self._live_run(run_id) is None:
            return
        self._last_run = run_id or self._last_run
        self._queue_row_opened(text)
        bubble = UserBubble(text, list(chips or []), list(attachments or []), selection=selection,
                            sent_at=now_iso())
        bubble.run_id = str(run_id or "")
        self._add_user(bubble)
        if run_id == self._current_run:
            self._sync_answer_restores()
        self._show_thread_surface()


        def _scroll():
            from ..core.qt_compat import qt_deleted
            if not qt_deleted(self) and not qt_deleted(self.message_list):
                self.message_list.scroll_to_bottom(animate=False)

        QTimer.singleShot(0, _scroll)

    def show_sent(self) -> None:






        if getattr(self, "_composer_sending", False):
            self.composer.clear()


        for widget in self.message_list.widgets():
            if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
                widget.show()
        QCoreApplication.sendPostedEvents(self.message_list, QEvent.Type.LayoutRequest)
        QCoreApplication.sendPostedEvents(self, QEvent.Type.LayoutRequest)
        self.message_list.scroll_to_bottom(animate=False)
        self.repaint()

    def drop_turn(self, run_id: str) -> None:



        run_id = str(run_id or "")

        for registry in (self._runs, self._error_cards):
            registry.pop(run_id, None)
        widgets = [w for w in self.message_list.widgets()
                   if w is not self._status and w is not getattr(self, "_replay_boundary", None)]
        start = next((i for i, w in enumerate(widgets)
                      if run_id and isinstance(w, UserBubble) and w.run_id == run_id), None)
        if start is None:
            return

        end = next((i for i in range(start + 1, len(widgets))
                    if isinstance(widgets[i], UserBubble) and widgets[i].run_id not in ("", run_id)),
                   len(widgets))
        doomed = widgets[start:end]


        if start > 0 and widgets[start - 1].objectName() == TURN_DIVIDER_OBJECT:
            doomed.insert(0, widgets[start - 1])
            if end < len(widgets) and widgets[end - 1].objectName() == TURN_DIVIDER_OBJECT:
                doomed.remove(widgets[end - 1])
        for widget in doomed:
            self.message_list.remove_widget(widget)

    def reset_answer(self, run_id: str) -> None:






        run = self._live_run(run_id)
        if run is None or run.bubble is None:
            return
        if self.message_list.last_widget(ignore=self._status) is not run.bubble:


            return
        run.bubble.set_text("")
        run.segment_break = False

    def take_stream_stats(self, run_id: str):

        return take_stream_stats(run_id)

    def append_token(self, run_id: str, text: str) -> None:
        if not isinstance(text, str) or not text:
            return
        run = self._live_run(run_id)
        if run is None:
            return
        self._news(run_id)
        if self.__dict__.get("_compacting") == run_id:


            self._end_compacting()
            if self._status_alive():
                self._status.set_text(self.tr("Thinking"))
        if not text.strip() and (run.bubble is None or self.message_list.last_widget(
                ignore=self._status) is not run.bubble):


            return
        before = run.bubble
        bubble = self._bubble_for(run_id)
        if bubble is not before:


            self._wire_answer(bubble, run_id)
        if run.segment_break:
            run.segment_break = False
            current = bubble.text()
            if current and not current.endswith("\n"):
                text = "\n\n" + text.lstrip()
        bubble.append_token(text)
        self.mascot_stage.fire("run.write")

    def set_status_line(self, run_id: str, text: str, progress=None) -> None:
        text = str(text or "").strip()[:300] or self.tr("Thinking")


        run = self._live_run(run_id)
        if run is None:
            return
        said = (text.rstrip(". \u2026"), repr(progress or {}))
        if said != self.__dict__.get("_quiet_said"):

            self._quiet_said = said
            self._news(run_id)
        block = run.trace if run is not None else None
        if block is not None and block.is_live() and self._block_is_tail(block):
            block.set_activity(text, progress)
            if self.__dict__.get("_held_motion"):

                self._hold_motion(block)
            self._drop_status()
            return
        self._show_status(run, text)

    def set_compaction(self, run_id: str, state: str) -> None:







        run = self._live_run(run_id)
        if run is None:
            return
        self._news(run_id)
        if state == "started":
            block = run.trace
            words = self._status.text() if self._status_alive() else \
                block.running_title() if block is not None and block.is_live() else ""
            self._show_status(run, words)
            self._status.set_clock(time.monotonic())
            self._compacting = run_id
            return
        self._end_compacting()
        if state == "done" and not isinstance(
                self.message_list.last_widget(ignore=self._status), CompactionDivider):
            if run.trace is not None:
                run.trace.close()
            if run.bubble is not None and self.message_list.last_widget(ignore=self._status) is run.bubble:
                run.bubble.end_text()
            run.compacted = True
            self._add_compaction_divider()
        self._show_status(run, self.tr("Thinking"))

    def _end_compacting(self) -> None:
        self._compacting = None
        if self._status_alive():
            self._status.set_clock(None)

    def set_link_notice(self, run_id: str, text: str) -> None:



        run = self._live_run(run_id)
        if run is None:
            return
        text = str(text or "").strip()[:300]
        held = getattr(self, "_link_prev", None)
        if text:
            if not held or held[0] != run_id:
                block = run.trace
                self._link_prev = (run_id, self._status.text() if self._status_alive()
                                   else block.running_title() if block is not None else "")
            self.set_status_line(run_id, text)
        else:
            self._link_prev = None
            if held and held[0] == run_id and held[1]:
                self.set_status_line(run_id, held[1])

    def _block_is_tail(self, block) -> bool:


        run = self._runs.get(block.run_id)
        if run is None:
            return False
        for w in self.message_list.reverse_widgets():
            if w is block:
                return True
            if not self._leaves_block_last(run, w):
                return False
        return False

    def set_plan(self, run_id: str, steps) -> None:
        if self._live_run(run_id) is None:
            return
        self._news(run_id)
        self._plan_card_for(run_id).set_steps(steps or [])

    def update_plan_step(self, run_id: str, step_id: str, state: str) -> None:
        run = self._live_run(run_id)
        if run is not None and run.plan is not None:
            self._news(run_id)
            run.plan.update_step(step_id, state)

    def add_tool_call(self, tool_call_id: str, run_id: str, name: str, args,
                      danger: str, sentence: str) -> None:
        run = self._live_run(run_id)
        if run is None:
            return
        run.segment_break = True
        self._news(run_id)
        args = dict(args) if isinstance(args, dict) else {}
        self.mascot_stage.fire(step_event(str(name or ""), args))
        tool_call_id = str(tool_call_id or "")[:256]
        name = str(name or "")[:200]
        sentence = str(sentence or "")[:1000]
        trace = self._trace_for(run_id)
        last = trace.last_tool()
        if last is not None and last.same_call(name, args) and last.can_fold():



            last.add_repeat(tool_call_id)
            self.message_list.register_tool_card(tool_call_id, last)
            run.tools.append(last)
            return
        card = ToolCard(tool_call_id, name, args, danger, sentence,
                        animate=not self._reduced_motion())
        self.message_list.register_tool_card(tool_call_id, card)
        run.tools.append(card)
        trace.add_tool(card)

    def _add_image_card(self, tool_call_id: str, run_id: str, ok: bool, result, summary: str) -> None:



        from ..geoai.cards import ImageCard

        shown = self.__dict__.setdefault("_image_cards", set())
        if tool_call_id in shown or (isinstance(result, dict) and result.get("status") == "canceled") \
                or str(summary or "").startswith("CANCELLED"):
            return
        shown.add(tool_call_id)
        card = ImageCard(self.message_list)
        card.run_id = run_id
        card.regenerate.connect(self._regenerate_image)
        card.rated.connect(lambda rating: self.answer_rated.emit(run_id, str(rating)))
        card.finish(bool(ok), result, str(summary or ""))
        self.message_list.add_widget(card)

    def _regenerate_image(self, layer_name: str) -> None:

        text = self.tr('Regenerate the image "{name}"').format(name=layer_name)
        if self._current_run:
            self.composer.set_text(text)
            return
        self.regenerate_requested.emit(text)

    def set_call_progress(self, tool_call_id: str, done, total=None, stage: str = "") -> None:

        card = self.message_list.tool_card(str(tool_call_id or ""))
        if card is None:
            return
        self._news(self._current_run)
        for run in self._runs.values():
            for block in self.message_list.traces_of(run.run_id):
                for row in block.rows():
                    if card in row.cards:
                        row.set_call_progress(done, total, stage)
                        return

    def finish_tool_call(self, tool_call_id: str, ok: bool, summary: str,
                         duration_s: float, detail: str = "", result=None) -> None:



        try:
            duration_s = max(0.0, float(duration_s or 0.0))
        except (TypeError, ValueError, OverflowError):
            duration_s = 0.0
        card = self.message_list.tool_card(str(tool_call_id or ""))
        if (card is not None and card.name == "generate_image"
                and str(card.args.get("action") or "generate") == "generate"
                and isinstance(result, dict) and result.get("status") != "running"):
            owner = next((r.run_id for r in self._runs.values() if card in r.tools), self._current_run or "")
            self._add_image_card(str(tool_call_id or ""), owner, ok, result, summary)
        if self._current_run:
            self.mascot_stage.fire("run.think")
            self._news(self._current_run)
        running = isinstance(result, dict) and result.get("status") == "running"
        if card is not None and running and result.get("task_id"):

            return
        if card is not None:
            if isinstance(result, dict) and ok:

                card.map_result = {k: result[k] for k in ("layer_id", "output_layer_id", "layer_ids",
                                                          "layers_added") if k in result}
            hint = str(result.get("hint") or "") if isinstance(result, dict) and not ok else ""
            card.finish(bool(ok), str(summary or "")[:1000], duration_s, str(detail or "")[:2000], hint)
            if isinstance(result, dict) and (result.get("tell_user") or result.get("tell_user_hint")):
                for run in self._runs.values():
                    if card in run.tools:
                        run.handed_back = True

    def _offer_yearly(self) -> None:





        from ..core.served_state import get_yearly_offer

        offer = get_yearly_offer()
        if not offer or self.notice_bar.notice_id():
            return
        if self.notice_bar.show_notice({"id": YEARLY_NOTICE_ID, "text": offer["label"], "level": "info",
                                        "url": offer["url"], "link_text": offer["cta"]}):
            telemetry.track(ev.NOTICE_SHOWN, {"surface": "yearly_offer"})

    def _on_notice_dismissed(self, notice_id: str) -> None:
        if notice_id == YEARLY_NOTICE_ID:
            telemetry.track(ev.NOTICE_SHOWN, {"surface": "yearly_offer", "action": "dismissed"})

    def _on_notice_link(self, _url: str) -> None:
        if self.notice_bar.notice_id() == YEARLY_NOTICE_ID:
            telemetry.track(ev.SUBSCRIBE_LINK_CLICKED, {"where": "yearly_offer", "source": "yearly_offer"})

    def end_run(self, run_id: str, status: str, summary: str, usage, verification) -> None:
        self.composer.set_reply_placeholder("")
        if self.__dict__.get("_quiet_timer") is not None and run_id == self._current_run:
            self._quiet_timer.stop()
            self._show_quiet("")
        if getattr(self, "_draw_timer", None) is not None:
            self._on_draw_done()
        run = self._live_run(run_id)
        if run is None:
            return
        self.mascot_stage.run_ended(status)
        if status == "done" and run.produced:
            self._offer_yearly()


        try:
            self._schedule_queue_after_run(status)
            if run is not None and run.bubble is not None:
                run.bubble.flush()
            usage = usage if isinstance(usage, dict) else {}
            seconds = usage.get("duration_s", usage.get("elapsed_s"))
            if seconds is None and run is not None:
                seconds = time.monotonic() - run.started
            try:
                seconds = max(0.0, float(seconds)) if seconds is not None else None
            except (TypeError, ValueError, OverflowError):
                seconds = time.monotonic() - run.started if run is not None else 0.0
            if run is not None and seconds is not None:
                user_waiting(False)
                seconds = max(0.0, float(seconds) - waited_between(run.started))
            blocks = self.message_list.traces_of(run_id)
            streamed = run.bubble.text().strip() if run is not None and run.bubble is not None else ""
            summary = (summary or "").strip()
            if streamed:
                summary = ""
            elif summary and status == "done":
                bubble = self._bubble_for(run_id)
                self._wire_answer(bubble, run_id)
                bubble.set_text(summary)
                summary = ""


            reason = "" if status == "done" else "stopped"
            for block in blocks:
                for card in block.tools:
                    if card.ok is None and not getattr(card, "ended", ""):
                        card.mark_unfinished(reason)


            ended = ("waiting" if status == "done" and run.handed_back and not run.produced
                     and self._changed_count <= 0 else status)
            for block in blocks:


                if not block.is_empty():
                    block.finish(ended, seconds)
            if run.plan is not None:
                run.plan.finish(status)
            if status == "failed":



                for block in reversed(blocks):
                    if block.reveal_failure() or block.ended_well():
                        break


            lines = RunSummaryCard._verification_lines(verification, with_changes=self._changed_count <= 0)
            if status == "done":
                lines = [line for line in lines if not _is_nothing_changed(line)]
            said = self._error_said.pop(run_id, "")





            repeat = bool(said) and (said == (summary or "").strip() or not (summary or lines))




            bare = not (summary or lines) and (status == "cancelled" or any(not block.is_empty() for block in blocks))
            if not repeat and not bare and status != "done":
                headed = any(not block.is_empty() for block in blocks)
                self._add(built_or_plain(
                    lambda: RunSummaryCard(status, summary, usage, {"lines": lines} if lines else None,
                                           duration_s=seconds, headed=headed),
                    "\n".join([summary or status, *lines]), "RunSummaryCard", run_id))
            last = self.message_list.last_widget(ignore=self._status)
            if run.bubble is not None and status != "done" and last is not run.bubble \
                    and last in blocks:



                run.bubble.end_text()
                run.bubble = None
            if run.bubble is None and status != "done":






                run.bubble = self.answer_row(run_id, animate=False)
            if run is not None and run.bubble is not None:
                run.bubble.finish_streaming()
            self._add_layer_links(run_id)
            if status == "done" and run.bubble is not None:
                if run.report_wait in ("yes", "no"):
                    self._decide_report(run, run.report_wait == "yes")
                elif run.report_wait == "awaited":
                    run.report_wait = "pending"
                    one_shot(self, lambda: self._report_fallback(run_id), REPORT_DECISION_WAIT_MS).start()
                elif _worth_a_report(run):
                    self._offer_report(run, "rule")
            if not run.compacted:
                self._mark_compaction(usage)
        finally:
            self._drop_status()
            if self._current_run == run_id or self._current_run is None:
                self._current_run = None
                self.composer.set_running(False)

                self._apply_quota()

        self._sync_answer_restores()

    def _on_bubble_link(self, href: str) -> None:









        if href.startswith(SOURCE_SCHEME):
            return
        if href == SKILLS_PAGE_LINK:

            self.composer.open_skills()
            return
        layer_id = layer_id_from_url(href)
        if layer_id:
            self.layer_action_requested.emit(layer_id, "show")
            return
        path = path_from_url(href)
        if not path:
            return
        layername = ""
        if "layername=" in href:
            layername = QUrl.fromPercentEncoding(
                href.split("layername=", 1)[1].split("&", 1)[0].encode("utf-8"))
            path = path.split("|", 1)[0]
        if self._open_in_qgis(path, layername):
            return
        if is_safe_to_open(path):
            open_local_path(path, self, where="link")
            return
        open_local_path(reveal_target(path), self)

    def _answer_bubble(self, run_id: str) -> AgentBubble | None:

        run = self._runs.get(run_id)
        if run is not None and run.bubble is not None:
            return run.bubble
        for widget in self.message_list.reverse_widgets():
            if isinstance(widget, AgentBubble):
                return widget
        return None

    def _wire_answer(self, bubble: AgentBubble, run_id: str) -> None:

        if bubble.property("wired"):
            return
        bubble.setProperty("wired", True)
        bubble.restore_clicked.connect(lambda: self._on_answer_restore(run_id))
        bubble.rated.connect(lambda rating: self.answer_rated.emit(run_id, str(rating)))

        bubble.rated.connect(lambda _rating: self.composer.focus_input())
        bubble.rating_words.connect(
            lambda rating, code, text: self._send_rating_words(bubble, run_id, rating, code, text))
        bubble.report_clicked.connect(lambda: self._on_report_offer(run_id))
        bubble.copied.connect(lambda: _track(ev.AGENT_ANSWER_COPIED, run_id))
        bubble.ask_answered.connect(lambda answer: self._end_feedback_ask(run_id, str(answer)))

    def ask_feedback(self, run_id: str) -> None:



        run = self._runs.get(run_id)
        bubble = run.bubble if run is not None else None
        entry = self._queue() if self._queue_key is not None else None
        if entry and entry["items"] and not entry["paused"]:

            self.feedback_ask_state.emit(run_id, "skipped", "queued")
            return
        skip = "gone" if qt_deleted(bubble) else bubble.ask()
        if skip:
            self.feedback_ask_state.emit(run_id, "skipped", skip)
            return
        self._wire_answer(bubble, run_id)
        self._asked_run = run_id
        self.feedback_ask_state.emit(run_id, "shown", "")

    def _end_feedback_ask(self, run_id: str = "", state: str = "dismissed") -> None:


        asked = self._asked_run
        if not asked or (run_id and run_id != asked):
            return
        self._asked_run = ""
        run = self._runs.get(asked)
        if run is not None and not qt_deleted(run.bubble):
            run.bubble.end_ask()
        self.feedback_ask_state.emit(asked, state, "")

    def _offer_report(self, run: _Run, source: str) -> None:
        self._wire_answer(run.bubble, run.run_id)
        run.bubble.set_report_offer(True)
        run.offer_source = source
        _track(ev.AGENT_REPORT_OFFER_SHOWN, run.run_id, source=source)

    def await_report_decision(self, run_id: str) -> None:

        run = self._runs.get(run_id)
        if run is not None and not run.report_wait:
            run.report_wait = "awaited"

    def set_report_decision(self, run_id: str, show: bool) -> None:

        run = self._runs.get(run_id)
        if run is None:
            return
        if run.report_wait == "awaited":
            run.report_wait = "yes" if show else "no"
        elif run.report_wait == "pending":
            self._decide_report(run, show)

    def _decide_report(self, run: _Run, show: bool) -> None:
        run.report_wait = ""

        if show and run.bubble is not None and not qt_deleted(run.bubble) and _worth_a_report(run):
            self._offer_report(run, "decision")

    def _report_fallback(self, run_id: str) -> None:

        run = self._runs.get(run_id)
        if run is None or run.report_wait != "pending":
            return
        run.report_wait = ""
        if run.bubble is not None and not qt_deleted(run.bubble) and _worth_a_report(run):
            self._offer_report(run, "rule")

    def _on_report_offer(self, run_id: str) -> None:

        self.composer.add_prompt(self.tr("Make an HTML report of this analysis, with its maps, charts and method."))
        run = self._runs.get(run_id)
        _track(ev.AGENT_REPORT_OFFER_CLICKED, run_id, source=(run.offer_source if run is not None else "") or "rule")

    def _send_rating_words(self, bubble: AgentBubble, run_id: str, rating: str, code: str, text: str) -> None:


        self.answer_reason.emit(run_id, rating, code, text)
        if not text:
            bubble.words_done(True)
        elif not send_answer_words(self, run_id, rating, text, bubble.words_done):
            bubble.words_done(False)

    def set_sources(self, run_id: str, items) -> None:


        if run_id not in self._runs:
            return
        bubble = self._answer_bubble(run_id)
        if bubble is None:
            return
        if self._runs[run_id].bubble is bubble:

            self._wire_answer(bubble, run_id)
        bubble.set_sources([x for x in list(items or [])[:50] if isinstance(x, dict)])

    def _add_layer_links(self, run_id: str = "") -> None:


        layers, self._changed_layers = self._changed_layers, []
        changes, self._run_changes = self._run_changes, None
        self.add_run_changes(run_id, changes if changes is not None else run_change_items(None, layers))

    def add_run_changes(self, run_id: str, changes, animate: bool = True) -> None:









        data = changes if isinstance(changes, dict) else {}
        for entry in data.get("files") or ():
            if isinstance(entry, dict) and entry.get("written") is True:
                note_written_page(str(entry.get("path") or ""))
        row = RunChangesRow(data)
        files = [x for x in data.get("files") or () if isinstance(x, dict)]
        in_layers = [x for x in files if in_layers_panel(x, row.layers())]
        stack = FileCardStack([x for x in files if x not in in_layers], objects=data.get("objects"))
        transforms = TransformationRow(data.get("transformations"), project_crs=data.get("project_crs"))
        if row.is_empty() and stack.is_empty() and transforms.is_empty():
            row.deleteLater()
            stack.deleteLater()
            transforms.deleteLater()
            return
        run = self._runs.get(run_id)
        bubble = run.bubble if run is not None else None
        if run is not None:
            run.produced = True
        on_disk = [card.path for card in stack.cards() if getattr(card, "on_disk", False)]
        on_disk += [x["path"] for x in in_layers if x.get("exists")]
        if run is not None and any(str(path).lower().endswith((".html", ".htm")) for path in on_disk):
            run.wrote_page = True
            if bubble is not None:
                bubble.set_report_offer(False)
        if row.layers() or on_disk:



            for said in self.message_list.widgets():
                if isinstance(said, AgentBubble) and (said is bubble or (run_id and said.run_id == run_id)):
                    linked = linkify_files(linkify_layers(said.text(), row.layers()), on_disk)
                    if linked != said.text():
                        said.set_linked_text(linked)
        row.layer_action_requested.connect(self.layer_action_requested.emit)
        stack.action_requested.connect(self._on_file_action)
        for widget, empty in ((stack, stack.is_empty()), (row, row.is_empty()),
                              (transforms, transforms.is_empty())):
            if empty:
                widget.deleteLater()
                continue
            if bubble is not None:
                bubble.set_changes(widget, animate=animate)
            else:
                self._add(widget, animate=animate)

    def _on_file_action(self, path: str, action: str) -> None:








        if not path:
            return
        if action == "add":
            self.file_add_requested.emit(path)
            return
        if action == "open" and self._open_in_qgis(path):
            return



        target = path if action == "open" and is_safe_to_open(path) else reveal_target(path)
        open_local_path(target, self, where="row")

    def _open_in_qgis(self, path: str, layername: str = "") -> bool:





        data = gis_data_path(path)
        if not data:
            return False
        layer_id = layer_of_file(data, layername)
        if layer_id:
            self.layer_action_requested.emit(layer_id, "show")
        else:


            self.file_add_requested.emit(f"{data}|layername={layername}" if layername else data)
        return True

    def set_run_changes(self, changed_layers: int, restore_available: bool,
                        layers: list | None = None, changes: dict | None = None) -> None:











        self._changed_count = int(changed_layers or 0)
        self._changed_layers = [x for x in (layers or []) if isinstance(x, dict)]
        self._run_changes = changes if isinstance(changes, dict) else None
        if restore_available:
            self.header.set_restore_available(True)
