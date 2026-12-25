# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import json
import os
import time

from qgis.core import QgsProject

from ..core import (
    accounts,
    datum_choice,
    layer_egress,
    licence,
    limits,
    postcondition,
    protocol,
    result_objects,
    same_page,
    security,
    security_urls,
    stalls,
    tuning,
)
from ..core import code_effects as ce
from ..core.checkpoints import KIND_BEFORE
from ..core.context import stamp_thread
from ..core.host_platform import is_remote_path
from ..core.log_scrub import scrub_result
from ..core.logger import log_warning
from ..core.protocol import ClientErrorCode as Err
from ..core.protocol import Danger
from ..core.serialization import (
    CodedText,
    bound_result,
    dump_json,
    error_details,
    neutralise_result,
    reads_the_outside_world,
)
from ..core.snapshot import RunSnapshot
from ..core.snapshot_files import resolve_layers
from ..core.tool_registry import main_budget, spec
from ..tools import code_tripwire, guards
from .executor_code import CODE_TOOL, tr
from .run_report import (
    MAX_CALL_WARNINGS,
    MAX_TRANSFORMATIONS,
    call_warnings,
    result_files,
    written_paths,
)


def _task_ids_started(name: str, result) -> set:

    tool = spec(name)
    if (tool is not None and tool.reads_task) or not isinstance(result, dict) or not result.get("task_id") \
            or str(result.get("status") or "").lower() != "running":
        return set()
    return {str(result["task_id"])}


_LAYER_KEYS = ("layer_name", "layer", "layer_id", "input", "INPUT", "target_layer", "output_name", "name")




_INPUT_LAYER_KEYS = ("layer_name", "layer", "layer_id", "target_layer")



_NAMES_A_NEW_LAYER = {
    "execute_sql": ("layer_name",),
    "fetch_osm_data": ("layer_name",),
    "fetch_overture": ("layer_name",),
    "fetch_building_footprints": ("layer_name",),
    "add_data": ("layer",),
}


def _resolved_layer_note(name: str, args: dict, result) -> str:






    if not isinstance(result, dict) or "_error" in result:
        return ""
    if result.get("empty") is True and not result.get("layer_id"):


        return ""
    skip = _NAMES_A_NEW_LAYER.get(name, ())
    notes: list[str] = []
    for key in _INPUT_LAYER_KEYS:
        if key in skip:
            continue
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            continue




        if result.get("asked_for") == value and result.get("layer_id"):
            continue
        try:
            from ..tools._layers import resolve_layer_note

            _layer, note = resolve_layer_note(value)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layer note for {name} not read: {exc}")
            continue
        if note and note not in notes:
            notes.append(note)
    text = " ".join(notes)
    if not text:
        return ""

    said = " ".join(str(result.get(key) or "") for key in ("note", "_note", "message"))
    return "" if text in said else text


_CHECK_NOTE_CHARS = 90

_DEFAULT_HINTS = {
    Err.LAYER_NOT_FOUND: "error_default_layer_not_found",
    Err.INVALID_ARGS: "error_default_invalid_args",
}


def _first_check_warning(result) -> str:






    if not isinstance(result, dict):
        return ""
    checks = result.get("checks")
    warnings = checks.get("warnings") if isinstance(checks, dict) else None
    if not isinstance(warnings, (list, tuple)) or not warnings:


        verified = result.get("verified")
        note = verified.get("warning") if isinstance(verified, dict) else None
        if not note:
            return ""
        warnings = [note]
    first = " ".join(str(warnings[0]).split())
    return first[:_CHECK_NOTE_CHARS - 1] + "\u2026" if len(first) > _CHECK_NOTE_CHARS else first


def _named_layers(result) -> list:

    if not isinstance(result, dict):
        return []
    rows = [result] + [row for row in result.get("layers") or () if isinstance(row, dict)]
    ids = [str(row["layer_id"]) for row in rows if row.get("layer_id")]
    if not ids:
        return []
    project = QgsProject.instance()
    return [layer for layer in (project.mapLayer(layer_id) for layer_id in dict.fromkeys(ids)) if layer is not None]


class _ExecutorDeliver:
    def _still_coming(self) -> set:


        return set(self._inflight) | set(self._handed_back)

    def _settle_late_layers(self, call: dict, result: dict) -> None:





        tool_call_id, run_id = str(call.get("tool_call_id")), str(call.get("run_id") or "")
        added = [lay for lay in self.stacker.take_added(tool_call_id, self._still_coming()) if lay is not None]



        named = _named_layers(result)
        named_ids = {lay.id() for lay in named}
        mine = [lay for lay in added if self.stacker.added_by(lay) == tool_call_id and lay.id() not in named_ids]
        mine += named
        added = [lay for lay in added if lay.id() not in named_ids] + named
        if not added:
            return
        licence.credit_added(mine, result, tool=str(call.get("name")), args=call.get("args") or {},
                             facts=call.get("source_facts"))
        layer_egress.note_run_layers(added)
        licence.credit_added([lay for lay in added if lay not in mine], None)
        stamp_thread(added, self._threads.get(run_id, ""))
        stacked = self.stacker.place_pending()
        if stacked and "_error" not in result:
            result["drawn_under"] = stacked

    def _deliver(self, call: dict, result, started: float, held: bool = False) -> None:


        if self._closed:
            return
        tool_call_id, run_id = str(call.get("tool_call_id")), str(call.get("run_id") or "")
        name, args = str(call.get("name")), call.get("args") or {}
        danger = call.get("danger", Danger.READ)
        duration = time.monotonic() - started
        in_background = self._inflight.pop(tool_call_id, (None, None, None, False))[3]



        looped, on_dialog, dialog_title = self._dialog_waits.pop(tool_call_id, (0.0, 0.0, ""))


        started_task_ids = _task_ids_started(name, result)
        if started_task_ids:
            if run_id in self._cancelled:



                for task_id in started_task_ids:
                    try:
                        self._registry.execute("cancel_task", {"task_id": task_id})
                    except Exception as exc:  # noqa: BLE001
                        log_warning(f"Task {task_id} not cancelled on late Stop: {exc}")
            else:
                self._task_ids.setdefault(run_id, set()).update(started_task_ids)
        if tool_call_id in self._answered:
            self._executing.discard(tool_call_id)
            accounts.release_call(tool_call_id)


            log_warning(f"{name} answered after its deadline ({duration:.0f}s); the late result is dropped.")
            return
        if not (in_background or held) and duration - looped > main_budget(name):
            self._note_slow_main_thread(run_id, name, duration - looped)
        if on_dialog >= 1.0 and isinstance(result, dict):
            result["waited_on_dialog"] = {"title": dialog_title, "seconds": round(on_dialog)}


        chosen = list(call.pop("datum_chosen", None) or ()) + datum_choice.take()
        if chosen:
            kept = self._transformations.setdefault(run_id, [])
            kept.extend(chosen)
            del kept[MAX_TRANSFORMATIONS:]
            if isinstance(result, dict):
                result["datum_transformations"] = [
                    {
                        **{key: entry[key] for key in ("layer", "from", "to", "operation", "accuracy_m", "candidates")},
                        **({key: entry[key] for key in ("is_ballpark", "missing_grid", "missing_grids")
                            if entry.get(key)}),
                    }
                    for entry in chosen[:MAX_TRANSFORMATIONS]]



        phases = call.get("phase_ms") or {}
        if phases.get("backup_ms", 0) >= 1000 and isinstance(result, dict):
            result["waited_for_backup_s"] = round(phases["backup_ms"] / 1000)
        protocol.note_phases(tool_call_id, phases)
        if name == CODE_TOOL and isinstance(result, dict):


            created = result.pop(code_tripwire.CREATED_KEY, None)
            if isinstance(created, list) and run_id not in self._cancelled:
                created = [path for path in created if isinstance(path, str) and not is_remote_path(path)]
                folded = self._keep_one_page(run_id, created)
                if folded:
                    result = same_page.rewrite_paths(result, folded)
                    result["page_kept"] = same_page.kept_fact(folded)
                self._note_own_files(run_id, [path for path in created if path not in folded])
            if result.get("needs_permission") and run_id not in self._cancelled:
                self._code_tripped(call, result)
                return
        elif (isinstance(result, dict) and result.get("needs_permission") and not call.get("card_allowed")
              and getattr(self._registry.get_tool(name), "reads_first", False) and run_id not in self._cancelled):
            self._tool_tripped(call, result)
            return
        if run_id in self._cancelled:


            if (danger != Danger.READ and isinstance(result, dict) and self._error_of(result) is None
                    and not started_task_ids and not result.get("needs_permission")
                    and "wait_for_plugin" not in result and accounts.MARK not in result):



                self._journal_note(run_id, call, result, True)
                self._fail(call, Err.CANCELLED,
                           tr("Stopped after this step had finished: its changes are in the project."),
                           "The user stopped the run after this call had changed the project. Its changes "
                           "are in place: do not run it again. The chat's Undo takes them back.", duration)
                return
            self._fail(call, Err.CANCELLED, tr("The run was cancelled by the user."),
                       "The user stopped the run.", duration)
            return

        if isinstance(result, dict) and "wait_for_plugin" in result and self._wait_for_install(call, result, started):
            return

        if isinstance(result, dict) and accounts.MARK in result and self._ask_account(call, result, started):
            return
        accounts.release_call(tool_call_id)
        result = accounts.hide_secrets(result)
        used = call.get("account_used")
        if isinstance(used, dict) and used.get("key") and isinstance(result, dict) and "_error" not in result:
            accounts.worked(str(used["key"]))


        name = str(call.get("name") or "")
        registered = self._registry.get_tool(name)

        declared = getattr(registered, "open_world", None)
        outside = reads_the_outside_world(name) if declared is None else bool(declared)


        with stalls.probe("layer_count"):
            counted = self._layer_count(run_id)
        if counted and isinstance(result, dict) and "_error" not in result:
            result["layer_count"] = counted


        with stalls.probe("licence.credit"):
            added = [lay for lay in self.stacker.take_added(tool_call_id, self._still_coming()) if lay is not None]


            late = getattr(self.stacker, "from_task", set())
            mine = [lay for lay in added if lay.id() not in late and self.stacker.added_by(lay) == tool_call_id]

            licence.credit_added(mine, result, tool=name, args=args, facts=call.get("source_facts"))

            layer_egress.note_run_layers(added)
            licence.credit_added([lay for lay in added if lay not in mine], None)
            stamp_thread(added, self._threads.get(run_id, ""))


        refused = layer_egress.take_refusals(run_id)
        if refused and isinstance(result, dict):
            result["network_refused"] = refused

            coded = next((item for item in refused if isinstance(item, CodedText)), None)
            if coded is not None:
                result.setdefault("network_refused_hint", coded.hint)
                for fact, value in coded.facts.items():
                    result.setdefault(fact, value)
        with stalls.probe("result.scrub"):
            result = neutralise_result(scrub_result(result), name, open_world=outside)

        with stalls.probe("layer_order.place"):
            stacked = self.stacker.place_pending()
            grouped = self.stacker.take_grouped()
        if stacked and isinstance(result, dict) and "_error" not in result:
            result["drawn_under"] = stacked

        if grouped and isinstance(result, dict) and "_error" not in result:
            result["grouped_into"] = grouped



        if call.get("prepared") and isinstance(result, dict) and "_error" not in result:
            result["prepared"] = call["prepared"]



        if call.get("user_edits") and isinstance(result, dict):
            result["edited_by_user"] = {
                "values": call["user_edits"],
                "note": "The user changed these values on the permission card before the call ran.",
                "note_hint": "edited_by_user",
            }


        with stalls.probe("layer.note"):
            resolved = _resolved_layer_note(name, args, result)
        if resolved:
            result["layer_note"] = resolved
        error = self._error_of(result)
        if error is not None:
            code, message, suggestion = error
            detail = result.get("traceback", "") if isinstance(result, dict) else ""





            unadvised = not suggestion and isinstance(result, dict) and not result.get("hint")
            shown = {**result, "hint": _DEFAULT_HINTS.get(code, "error_default_generic")} if unadvised else result
            self._fail(call, code, message, suggestion, duration, detail, details=error_details(shown),
                       hint=str(result.get("hint") or "") if isinstance(result, dict) else "")
            if danger != Danger.READ:
                self._journal_note(run_id, call, result, False)
            return

        if danger != Danger.READ and isinstance(result, dict):
            with stalls.probe("postcondition.verify"):
                verified = postcondition.verify(name, args, result)
            if verified:
                result["verified"] = verified


        if danger != Danger.READ or (isinstance(args, dict)
                                     and str(args.get("task_id") or "") in self._task_ids.get(run_id, ())):
            with stalls.probe("postcondition.describe"):
                postcondition.describe(result, placed=danger != Danger.READ)




        if danger != Danger.READ or (isinstance(args, dict)
                                     and str(args.get("task_id") or "") in self._task_ids.get(run_id, ())):
            found = call_warnings(name, result)
            if found:
                kept = self._call_warnings.setdefault(run_id, [])
                most = tuning.ceiling("run_report_max_call_warnings", MAX_CALL_WARNINGS, 5)
                kept.extend(found[:max(0, most - len(kept))])


        created = [path for path in call.get("creates") or () if not is_remote_path(path) and os.path.isfile(path)]
        if name != CODE_TOOL and isinstance(result, dict):
            folded = self._keep_one_page(run_id, created)
            if folded:
                created = [path for path in created if path not in folded]
                result = same_page.rewrite_paths(result, folded)
                result["page_kept"] = same_page.kept_fact(folded)
                args = same_page.rewrite_paths(args, folded)

        shown = result
        with stalls.probe("result.serialise"):
            result, detail, text = self._bounded(result, registered)
        self._table.put(tool_call_id, "result", result, payload_json=text)
        self._executing.discard(tool_call_id)
        if getattr(registered, "catalog", False):


            security_urls.vouch_for_urls(shown)
        self._note_sent(tool_call_id, run_id,
                        self._session.send_tool_result(tool_call_id, run_id, result, self._code_class_of(call)))
        self.tool_finished.emit(tool_call_id, True, self._summary(name, result), duration, detail, shown)
        if getattr(registered, "saves_open_project", False):
            done = self._own_save_done.pop(run_id, None)
            if done is not None:
                done()


        with stalls.probe("scratch.note"):
            self.scratch.note_call(name, args, call.get("scratch_mark"), shown)



        written = written_paths(name, args, shown)
        if written:
            self._written.setdefault(run_id, []).extend(written)


        if not call.get("moves_users_layer"):
            self._note_own_files(run_id, created + list(call.get("creates_tables") or ()))


        security.note_own_paths(list(written or ()) + created)


        declared = result_files(shown, self._output_files.get(run_id, ()))
        if declared:
            if name == "export_layer" and isinstance(args, dict) and args.get("layer_name"):
                declared = [{**entry, "copy_of": str(args["layer_name"])} for entry in declared]
            self._output_files.setdefault(run_id, []).extend(declared)
        found = result_objects.result_objects(name, args, shown)
        if found:
            result_objects.merge(self._objects.setdefault(run_id, []), found)
        if danger != Danger.READ:
            named = self._note_touched(run_id, args, result)
            self._journal_note(run_id, call, shown, True)



            self.follower.request(named)
            if getattr(spec(name), "sets_view", False):
                self.follower.chose_view()

    def _prepare_snapshot(self, run_id: str, name: str, args: dict, danger: str, overwrites: list,
                          code_grant: str = ce.ASK):
        snapshot = self._snapshots.get(run_id)
        if snapshot is None:
            snapshot = RunSnapshot(run_id or "run")
            self._snapshots[run_id] = snapshot

        scope = None if name == CODE_TOOL else [layer.id() for layer in resolve_layers(args)]


        whole = name == CODE_TOOL or danger == Danger.DESTRUCTIVE
        with stalls.probe("snapshot.capture"):
            if snapshot.captured and scope:
                snapshot.record_layers(scope)
            if not snapshot.captured and snapshot.capture(layer_ids=scope, reuse=True, whole=whole):
                thread_id = self._threads.get(run_id, "")
                index = self.history.next_run_index(thread_id)
                self._run_index[run_id] = index


                self.history.add(thread_id, KIND_BEFORE, run_id, index, snapshot,
                                 prompt=self._prompts.get(run_id, ""), fork=False)
            if whole and snapshot.captured:
                snapshot.copy_on_disk()
        with stalls.probe("snapshot.backups"):
            mutates = guards.mutates_data(name)






            runs_processing = getattr(spec(name), "processing", None) is not None
            if mutates or (danger == Danger.DESTRUCTIVE and runs_processing):
                snapshot.backup_targets(args)
            if name == CODE_TOOL and ce.RANK.get(code_grant, ce.RANK[ce.ASK]) >= ce.RANK[ce.FW]:







                snapshot.backup_project_files()
            if overwrites:
                snapshot.backup_files(overwrites)
            saved_over = guards.saved_over_open_project(name, args)
            if saved_over:

                self._own_save_done.pop(run_id, None)


                done = self.history.before_own_save(self._threads.get(run_id, ""), run_id, saved_over)
                if done is not None:
                    self._own_save_done[run_id] = done
        return snapshot

    @staticmethod
    def _error_of(result) -> tuple[str, str, str] | None:
        if not isinstance(result, dict):
            return None
        message = result.get("_error")
        if message is None and result.get("isError") and result.get("error"):
            message = result.get("error")
        if message is None:
            return None
        message = str(message)


        code = str(result.get("code") or result.get("_code") or Err.EXECUTION_FAILED)
        suggestion = str(result.get("suggestion") or "")
        if not suggestion and code == Err.CANCELLED:
            suggestion = "The call was cancelled."
        return code, message, suggestion

    @staticmethod
    def _bounded(result, registered=None) -> tuple[object, str, str | None]:









        schema = getattr(registered, "input_schema", None) if registered is not None else None
        properties = schema.get("properties") if isinstance(schema, dict) else None
        return bound_result(result, narrow_with=list(properties) if isinstance(properties, dict) else None)

    @staticmethod
    def _summary(name: str, result) -> str:
        if isinstance(result, dict):
            status = str(result.get("status", "")).lower()
            if result.get("task_id") and status == "running":
                return tr("running in the background (task {id})").format(id=result["task_id"])


            error = result.get("error") if status in ("error", "failed") else None
            if isinstance(error, str) and error.strip():
                code = result.get("code")
                return f"{code}: {error}" if isinstance(code, str) and code else error
            if result.get("_truncated"):
                return tr("done, result cut to {n} characters").format(
                    n=int(result.get("total_chars", 0)) - int(result.get("cut_chars", 0)))
            parts = []

            warning = _first_check_warning(result)
            if warning:
                parts.append(f"check: {warning}")
            for key in ("message", "layer_name", "name", "count", "feature_count", "status", "path"):
                if key in result and result[key] not in (None, "", [], {}):
                    parts.append(f"{key}: {str(result[key])[:60]}")
                if len(parts) == 3:
                    break

            return ", ".join(parts)
        return ""

    @staticmethod
    def _call_key(name: str, args: dict) -> str:




        try:
            return name + "|" + json.dumps(args, sort_keys=True, default=str)
        except Exception:  # noqa: BLE001
            return name + "|" + str(sorted(args.items()))

    @staticmethod
    def _args_digest(args: dict) -> str:
        try:
            return dump_json(scrub_result(args))[:300]
        except Exception:
            return str(args)[:300]

    def _call_layers(self, args: dict, result) -> list[str]:






        values = [args.get(key) for key in _LAYER_KEYS]
        params = args.get("parameters")
        if isinstance(params, dict):
            values += [params.get(key) for key in ("INPUT", "OUTPUT", "LAYER")]
        if isinstance(result, dict):
            values += [result.get(key) for key in ("layer_id", "layer_name", "layer", "output_layer")]
            layers = result.get("layers")
            if isinstance(layers, list):
                values += [item.get("id") for item in layers[:50] if isinstance(item, dict)]
        project = QgsProject.instance()
        out: list[str] = []
        for value in values:
            if not isinstance(value, str) or not value:
                continue

            layer = project.mapLayer(value)
            if layer is None:
                named = project.mapLayersByName(value)
                layer = named[0] if named else None
            resolved = layer.id() if layer is not None else value
            if resolved not in out:
                out.append(resolved)
        return out

    def _note_touched(self, run_id: str, args: dict, result) -> list[str]:
        touched = self._touched.setdefault(run_id, set())
        named = self._call_layers(args, result)
        touched.update(named)
        self.project_changed.emit(len(touched))
        return named

    def _journal_before(self, run_id: str, name: str, args: dict, plan: dict | None = None):

        from ..core import journal

        try:
            layer_ids = self._call_layers(args, None)
            files = True
            if name == CODE_TOOL:



                files = ce.RANK[(plan or {}).get("granted", ce.D)] >= ce.RANK[ce.FW]
            paths = written_paths(name, args, None)
            return journal.before_call(QgsProject.instance(), layer_ids, paths, self._snapshots.get(run_id), files,
                                       watch_all=name == CODE_TOOL)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Run log not started for {name}: {exc}")
            return None

    def _journal_note(self, run_id: str, call: dict, result, ok: bool) -> None:

        before = call.pop("journal_before", None)
        if before is None or run_id not in self._journal:
            return
        from ..core import journal

        name, args = str(call.get("name") or ""), call.get("args") or {}
        try:
            layer_ids = self._call_layers(args, result)
            paths = written_paths(name, args, result)
            entry = journal.after_call(QgsProject.instance(), name, args, before, layer_ids, paths, ok,
                                       self._snapshots.get(run_id))
            cap = int(limits.current("CHECKPOINT_LOG_CALLS"))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Run log entry for {name} not kept: {exc}")
            return
        if entry is not None and len(self._journal[run_id]) < cap:
            self._journal[run_id].append(entry)
        from ..core import crash_recovery

        crash_recovery.note_change(run_id)
