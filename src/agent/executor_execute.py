# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import time
import traceback
from urllib.parse import urlsplit

from qgis.PyQt.QtCore import QTimer

from ..core import background, crash_note, datum_choice, file_opens, net, protocol, security, stalls, tuning
from ..core import code_effects as ce
from ..core.layer_release import PROCESSING_TASKS, note_adopted_bytes, settle_adopted
from ..core.logger import log, log_warning
from ..core.protocol import ClientErrorCode as Err
from ..core.protocol import Danger
from ..core.qt_compat import qgis_iface
from ..core.serialization import error_details
from ..core.tool_registry import coded_fact
from ..tools import code_runtime
from ..tools._layers import pinned_layer_gone
from .executor_code import CODE_TOOL, tr


_PROGRESS_MIN_BYTES = 1024 * 1024
_PROGRESS_EVERY_S = 0.5



def gone_layer_failure(gone: dict) -> tuple[str, str, dict]:






    facts = {k: v for k, v in gone.items() if k not in ("_error", "code")}
    return gone["_error"], "", error_details(facts)





CODE_CALL_CLOCK_S = 160.0

CODE_MIN_RUN_S = 20.0


def _phase(call: dict, key: str, since: float) -> None:



    phases = call.setdefault("phase_ms", {})
    phases[key] = phases.get(key, 0) + max(0, int(round((time.perf_counter() - since) * 1000)))


def _say_late_failure(call: dict, task_id: str) -> None:



    if (PROCESSING_TASKS.get(task_id) or {}).get("status") != "error":
        return
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    source = str(args.get("source") or args.get("path") or "")
    name = str(args.get("name") or "").strip() or urlsplit(source).path.rsplit("/", 1)[-1] or "AI Agent"
    text = tr("{name}: the download that was still running did not finish; nothing was added.").format(name=name)
    log_warning(text)
    iface = qgis_iface()
    if iface is None:
        return
    try:
        from qgis.core import Qgis

        iface.messageBar().pushMessage("AI Agent", text, Qgis.MessageLevel.Warning, 15)
    except (RuntimeError, AttributeError) as exc:
        log_warning(f"late failure not shown: {exc}")


class _ExecutorExecute:

    def _execute(self, call: dict) -> None:
        tool_call_id = str(call.get("tool_call_id"))
        if tool_call_id in self._executing or self._closed:
            return


        self._executing.add(tool_call_id)



        call.setdefault("clock_from", time.monotonic())
        try:
            self._prepare_and_execute(call)
        except Exception as exc:  # noqa: BLE001
            self._fail_unanswered(call, exc)

    def _fail_unanswered(self, call: dict, exc: Exception) -> None:










        tool_call_id = str(call.get("tool_call_id"))
        if self._table.get(tool_call_id) is not None or tool_call_id in self._answered:
            self._executing.discard(tool_call_id)
            log_warning(f"{call.get('name')}: {type(exc).__name__} after its answer was sent: {exc}")
            return
        self._fail(call, Err.EXECUTION_FAILED, f"{type(exc).__name__}: {exc}",
                   "The project may be partly changed.")

    def _prepare_and_execute(self, call: dict) -> None:
        run_id = str(call.get("run_id") or "")
        name, args, danger = str(call.get("name")), call.get("args") or {}, call.get("danger", Danger.READ)
        guard = self._crs_guard(name, args)
        if guard is not None:
            self._fail(call, Err.CRS_GUARD, guard[0], guard[1], details=error_details(guard[2]))
            return
        if self._table_taken_since(call):
            return
        if name == CODE_TOOL:
            self._code_note_edit_sessions(call)


        if danger != Danger.READ or call.get("own_backups"):
            if self._wait_for_last_copies(call):
                return
            try:
                snapshot = self._prepare_snapshot(
                    run_id, name, args, danger, (call.get("overwrites") or []) + (call.get("own_backups") or []),


                    ce.FW if call.get("chat_yes") else (call.get("code_plan") or {}).get("granted", ce.ASK))
            except OSError as exc:


                self._fail(call, Err.EXECUTION_FAILED, f"The backup failed; the operation was not started. {exc}",
                           "", details=error_details(coded_fact(hint="backup_failed")))
                return
            if (call.get("chat_yes") and name != CODE_TOOL
                    and not self._undo_holds_chat_call(call, run_id, name, args, snapshot)):
                self._chat_yes_not_enough(call)
                return
            if call.get("needs_undo_copy") and not self._undo_copy_made(run_id, name, args, snapshot):


                self._fail(call, Err.EXECUTION_FAILED, "The copy Undo needs could not be made, so this was not "
                           "done. Nothing changed.", "", details=error_details(coded_fact(hint="backup_failed")))
                return
            if name == CODE_TOOL and not self._code_restore_point(call):
                self._code_no_point(call)
                return
            if snapshot is not None and snapshot.has_pending_copies() and self._copy_then_run(call, snapshot):
                return
        self._run_prepared(call)

    def _wait_for_last_copies(self, call: dict) -> bool:


        after = self._after_copies
        if not self.when_files_copied():
            return False
        return self._start_after(call, after, after.wait_copied, lambda: None, self._prepare_and_execute)

    def _copy_then_run(self, call: dict, snapshot) -> bool:



        taken = snapshot.take_pending_copies()

        def settle() -> None:
            snapshot.adopt_copies()
            snapshot.forget_unmade(taken)

        return self._start_after(call, snapshot, lambda: snapshot.run_pending_copies(taken), settle, self._run_prepared)

    def _start_after(self, call: dict, snapshot, work, settle, start) -> bool:


        name = str(call.get("name") or "")
        tool_call_id = str(call.get("tool_call_id"))
        run_id = str(call.get("run_id") or "")
        copy_from = time.perf_counter()

        def done(_result, error_text: str):
            self._background.pop(tool_call_id, None)
            self._inflight.pop(tool_call_id, None)
            settle()
            if self._closed or tool_call_id in self._answered:
                return
            _phase(call, "backup_ms", copy_from)
            if run_id in self._cancelled:

                self._fail(call, Err.CANCELLED, tr("The run was cancelled by the user."),
                           "The user stopped the run.")
                return
            if error_text:
                cause = error_text.split(chr(10), 1)[0]
                log_warning(f"Backup before {name} failed: {cause}")
                if not self._closed:
                    self._fail(call, Err.EXECUTION_FAILED,
                               f"The backup failed; the operation was not started. {cause}", "",
                               details=error_details(coded_fact(hint="backup_failed")))
                return
            try:
                start(call)
            except Exception as exc:  # noqa: BLE001
                self._fail_unanswered(call, exc)

        task = background.run_off_thread(f"AI Agent: backup before {name}", work, self._main_callback(call, done))
        if task is None:
            work()
            _phase(call, "backup_ms", copy_from)
            return False
        self._background[tool_call_id] = (run_id, task, call)
        self._inflight[tool_call_id] = (run_id, name, time.monotonic(), True)
        stalls.mark(f"backup off-thread before {name}")
        if name == CODE_TOOL:
            left = self._code_clock_left(call) - tuning.ceiling("execute_code_min_run_s", CODE_MIN_RUN_S, 10.0)
            QTimer.singleShot(int(max(0.0, left) * 1000),
                              lambda: self._backup_overdue(call, task, snapshot, copy_from))
        return True

    @staticmethod
    def _code_clock_left(call: dict) -> float:

        clock = tuning.ceiling("execute_code_call_clock_s", CODE_CALL_CLOCK_S, 60.0)
        return clock - (time.monotonic() - float(call.get("clock_from") or time.monotonic()))

    def _backup_overdue(self, call: dict, task, snapshot, copy_from: float) -> None:





        tool_call_id = str(call.get("tool_call_id"))
        try:
            entry = self._background.get(tool_call_id)
            if self._closed or entry is None or entry[1] is not task or tool_call_id in self._answered:
                return
            self._inflight.pop(tool_call_id, None)
            _phase(call, "backup_ms", copy_from)
            done, listed = (list(snapshot.copy_progress) + [0, 0])[:2]
            seconds = round(time.perf_counter() - copy_from)
            log_warning(f"Backup before execute_code still running after {seconds}s ({done} of {listed}); "
                        "the snippet was not run")
            protocol.note_phases(tool_call_id, call.get("phase_ms") or {})
            self._fail(call, Err.EXECUTION_FAILED,
                       f"The copy of the project's files this snippet may change was still running after "
                       f"{seconds} s ({done} of {listed} files done); the snippet did not run. The copy goes "
                       "on, and the next snippet that may change files starts once it is done.", "",
                       details=error_details(coded_fact(hint="backup_failed", backup_s=seconds,
                                                        files_done=done, files_listed=listed)))
            self._answer_once(tool_call_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Backup deadline for {tool_call_id} not handled: {type(exc).__name__}: {exc}")

    def _run_prepared(self, call: dict) -> None:








        name = str(call.get("name") or "")
        tool = self._registry.get_tool(name)
        prepare = getattr(tool, "prepare", None)
        work = None
        if callable(prepare) and str(call.get("run_id") or "") not in self._cancelled:
            try:
                with stalls.probe(f"prepare.{name}"), background.calling(str(call.get("tool_call_id"))):
                    work = prepare(call.get("args") or {})
            except Exception as exc:  # noqa: BLE001
                log_warning(f"{name}: preparation skipped: {exc}")
        if not callable(work):
            self._execute_now(call)
            return
        tool_call_id = str(call.get("tool_call_id"))
        run_id = str(call.get("run_id") or "")
        prepare_from = time.perf_counter()

        def done(finish, error_text: str):
            self._background.pop(tool_call_id, None)
            self._inflight.pop(tool_call_id, None)
            _phase(call, "prepare_ms", prepare_from)
            try:
                if self._closed or tool_call_id in self._answered:
                    return
                if error_text:
                    log_warning(f"{name}: preparation failed, running without it: {error_text.splitlines()[0]}")
                elif callable(finish):
                    try:
                        note = finish()
                        if note:
                            call["prepared"] = note
                    except Exception as exc:  # noqa: BLE001
                        log_warning(f"{name}: preparation not applied: {exc}")
                try:
                    self._execute_now(call)
                except Exception as exc:  # noqa: BLE001
                    self._fail_unanswered(call, exc)
            finally:


                release = getattr(finish, "release", None)
                if callable(release):
                    try:
                        release()
                    except Exception as exc:  # noqa: BLE001
                        log_warning(f"{name}: preparation not released: {exc}")


        security.project_dir()
        task = background.run_off_thread(f"AI Agent: prepare {name}", work, self._main_callback(call, done))
        if task is None:
            self._execute_now(call)
            return
        self._background[tool_call_id] = (run_id, task, call)
        self._inflight[tool_call_id] = (run_id, name, time.monotonic(), True)
        stalls.mark(f"prepare off-thread before {name}")

    def _execute_now(self, call: dict) -> None:
        if self._closed or str(call.get("tool_call_id")) in self._answered:
            return
        run_id = str(call.get("run_id") or "")
        name, args, danger = str(call.get("name")), call.get("args") or {}, call.get("danger", Danger.READ)
        if run_id in self._cancelled:
            self._fail(call, Err.CANCELLED, tr("The run was cancelled by the user."),
                       "The user stopped the run.")
            return


        gone = pinned_layer_gone(args, call.get("layer_pins") or {})
        if gone:
            message, suggestion, details = gone_layer_failure(gone)
            self._fail(call, Err.LAYER_NOT_FOUND, message, suggestion, details=details)
            return



        if danger != Danger.READ:
            with stalls.probe("follow.approach"):
                self.follower.approach(name, args)


        if self._hold_changed_costly_inputs(call):
            return
        self.tool_started.emit(call)
        log(f"RUN {name} danger={danger} args={self._args_digest(args)}")
        started = time.monotonic()
        call["handler_from"] = time.perf_counter()
        tool_call_id = str(call.get("tool_call_id"))


        call["scratch_mark"] = self.scratch.mark()
        if danger != Danger.READ:

            call["journal_before"] = self._journal_before(run_id, name, args, call.get("code_plan"))
        file_opens.let_go()
        if self._start_background(call, name, args, started):
            return
        if name == CODE_TOOL:
            self._code_mark_start(call)



        self._inflight[tool_call_id] = (run_id, name, started, False)




        crash_note.write(run_id, tool_call_id, getattr(self._session, "session_id", "") or "", name, args)
        early: list = []

        def answer_now(result) -> bool:


            if early or self._closed or tool_call_id in self._answered:
                return False
            early.append(True)
            self._deliver(call, result, started)
            self._answer_once(tool_call_id)
            return True

        try:
            with stalls.probe(f"tool.{name}"), self._code_context(call), background.calling(tool_call_id), \
                    background.answerable(tool_call_id, answer_now), datum_choice.held():
                self._share_clock(call)
                result = self._registry.execute(name, args)
        except Exception as exc:  # noqa: BLE001
            result = {"_error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-2000:]}
        finally:
            crash_note.clear()
            call["datum_chosen"] = datum_choice.take()
            _phase(call, "handler_ms", call["handler_from"])
        if early:
            return
        if self._hold(call, result, started):
            return
        self._deliver(call, result, started)

    def _share_clock(self, call: dict) -> None:


        if str(call.get("name") or "") != CODE_TOOL:
            return
        context = code_runtime.current()
        left = max(tuning.ceiling("execute_code_min_run_s", CODE_MIN_RUN_S, 10.0), self._code_clock_left(call))
        if left < context.timeout_s:
            context.timeout_s = left

    def _start_background(self, call: dict, name: str, args: dict, started: float) -> bool:







        if not self._background_ok(name, args):
            return False
        if call.get("overwrites") and not getattr(self._registry.get_tool(name), "replaces_on_main", False):



            return False
        tool_call_id = str(call.get("tool_call_id"))


        context = self._code_context(call)

        heard = {"at": 0.0}

        def progress(done, total, stage=""):


            now = time.monotonic()
            if stage.startswith("wait:"):
                self._heard[tool_call_id] = (0, None, stage[5:])
            elif not stage and done and done >= _PROGRESS_MIN_BYTES:


                self._heard[tool_call_id] = (done, total, self._heard.get(tool_call_id, (0, None, ""))[2])
                if tool_call_id in self._handed_back:
                    note_adopted_bytes(self._handed_back[tool_call_id], done, total)
            if stage:
                if (stage, done, total) != heard.get("stage"):
                    heard["stage"] = (stage, done, total)
                    self.call_progress.emit(tool_call_id, done, total, stage)
            elif done >= _PROGRESS_MIN_BYTES and (now - heard["at"] >= _PROGRESS_EVERY_S
                                                  or (total and done >= total)):

                heard["at"] = now
                self.call_progress.emit(tool_call_id, done, total, "")

        hands_back = bool(getattr(self._registry.get_tool(name), "hands_back", False))

        def work():
            with context, background.calling(tool_call_id, hands_back):
                self._share_clock(call)
                net.set_progress_sink(progress)
                try:
                    return self._registry.execute(name, args)
                finally:
                    net.set_progress_sink(None)

        def done(result, error_text: str):
            self._background.pop(tool_call_id, None)
            background.forget_commit(tool_call_id)
            crash_note.forget_off_thread(tool_call_id)
            self._heard.pop(tool_call_id, None)
            task_id = self._handed_back.pop(tool_call_id, None)
            if task_id is not None:

                if isinstance(result, dict) and not error_text:
                    self._settle_late_layers(call, result)
                settle_adopted(task_id, result, error_text)
                if str(call.get("run_id") or "") not in self._threads:
                    _say_late_failure(call, task_id)
                return
            _phase(call, "handler_ms", call["handler_from"])
            if error_text:
                result = {"_error": error_text.split("\n", 1)[0], "traceback": error_text}
            try:
                self._deliver(call, result, started)
            except Exception as exc:  # noqa: BLE001
                self._inflight.pop(tool_call_id, None)
                self._fail_unanswered(call, exc)



        security.project_dir()

        task = background.run_off_thread(f"AI Agent: {name}", work, self._main_callback(call, done))
        if task is None:
            return False
        self._background[tool_call_id] = (str(call.get("run_id") or ""), task, call)
        crash_note.note_off_thread(call.get("run_id"), tool_call_id, name, args)


        self._inflight[tool_call_id] = (str(call.get("run_id") or ""), name, started, True)
        return True

    def _background_ok(self, name: str, args: dict) -> bool:



        tool = self._registry.get_tool(name)
        flag = getattr(tool, "background", False)
        if callable(flag):
            try:
                return bool(flag(args))
            except Exception as exc:  # noqa: BLE001
                log_warning(f"background predicate for {name} failed: {exc}")
                return False
        return bool(flag)
