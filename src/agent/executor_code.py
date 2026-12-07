# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














































from __future__ import annotations

import hashlib
import os
import shutil
import time
import uuid

from qgis.PyQt.QtCore import QCoreApplication

from ..core import code_effects as ce
from ..core import datum_choice, security, tuning
from ..core.context import _made_here
from ..core.host_platform import resolved, retry_file_op
from ..core.layer_release import remove_layers
from ..core.logger import log, log_warning
from ..core.plan import org_confirms_every_snippet
from ..core.protocol import Approval, Decision, Mode
from ..core.serialization import error_details
from ..core.snapshot import INLINE_BACKUP_BYTES, RunSnapshot, unsaved_edit_layers
from ..core.snapshot_files import _backup_size, _copy_files, _sidecars
from ..core.snapshot_in_place import last_refusal, put_back_in_place
from ..core.tool_registry import coded_fact
from ..tools import code_runtime, isolated_code
from ..tools.code_guard_runtime import DENIED_NAMES, build_safe_builtins
from ..tools.code_namespace import PRELUDE, console_names
from ..tools.code_owners import HELPER
from ..tools.code_tripwire import is_own, server_target
from ..tools.guards import file_part
from ..tools.layer_files import same_file

CODE_TOOL = "execute_code"

FILE_WRITES_GRANT = "execute_code:file_writes"








NO_CARD_BUDGET_S = 60.0
CARD_BUDGET_S = 120.0

CODE_POINT_SLOW_S = 5.0



def tr(text: str) -> str:
    return QCoreApplication.translate("ToolExecutor", text)


def _fingerprint(code: str) -> str:
    return hashlib.sha256(" ".join(str(code or "").split()).encode("utf-8", "replace")).hexdigest()[:24]


def _editing_layer_ids() -> set:
    from qgis.core import QgsProject, QgsVectorLayer

    ids = set()
    for layer in list(QgsProject.instance().mapLayers().values()):
        try:
            if isinstance(layer, QgsVectorLayer) and layer.isEditable():
                ids.add(layer.id())
        except RuntimeError:
            continue
    return ids


def _discard_new_edit_sessions(before: set) -> None:

    from qgis.core import QgsProject, QgsVectorLayer

    for layer in list(QgsProject.instance().mapLayers().values()):
        try:
            if isinstance(layer, QgsVectorLayer) and layer.isEditable() and layer.id() not in before:
                layer.rollBack()
                log(f"execute_code: discarded the edit session it opened on {layer.name()}")
        except RuntimeError:
            continue


def _ceiling(call: dict | None = None) -> str:





    return ce.FW if call is not None and call.get("served_recipe") is True else ce.FP





_DECLARED = {"read": ce.R, "project": ce.P, "write": ce.FW, "delete": ce.D}


def _declared(call: dict) -> str | None:
    if call.get("served_recipe") is not True:
        return None
    return _DECLARED.get(str(call.get("served_effect") or ""))


def _user_layer_reasons(layers, reasons: list) -> list:




    from qgis.core import QgsProject

    project = QgsProject.instance()
    names: list[str] = []
    for text in sorted(layers or ()):
        found = project.mapLayer(text)
        name = found.name() if found is not None else str(text)
        if name not in names:
            names.append(name)
    effects: list[str] = []
    for reason in reasons:
        verb, _, what = str(reason).partition(" ")
        if verb in ("set", "sets", "change") and what and what not in effects:
            effects.append(what)
    if not names:
        said = tr("changes a layer you had before this run")
    elif len(names) == 1:
        said = tr("changes your layer {name}").format(name=names[0])
    else:
        said = tr("changes your layers {names}").format(names=", ".join(names[:3]))
    if effects:
        said = f"{said}: {', '.join(effects[:3])}"
    return [said] + [r for r in reasons if r == "writes a file" or str(r).startswith(("saves ", "deletes "))]


def _card_words(reasons: list) -> str:


    return "; ".join(tr("its changes to your project cannot be shown before it runs")
                     if r == ce.UNSEEN else str(r) for r in reasons[:4])


def _layer_file(full: str) -> bool:

    from qgis.core import QgsProject, QgsProviderRegistry

    registry = QgsProviderRegistry.instance()
    for layer in QgsProject.instance().mapLayers().values():

        source = str(registry.decodeUri(layer.providerType(), layer.source()).get("path") or "")
        source = source or file_part(layer.source() or "")
        if source and same_file(source, full):
            return True
    return False


class _ExecutorCode:

    def _code_plan(self, call: dict, args: dict, danger: str) -> str:

        code = str(args.get("code") or "")
        run_id = str(call.get("run_id") or "")
        user_layer = self._user_layer_test(run_id)
        own_files = self._own_files_of(run_id)
        servers: list = []

        def commit_class(strings: list, deletes: bool = False) -> tuple[str, str]:
            cls, reason, server = self._commit_class(strings, deletes, own_files)
            servers.extend(server)
            return cls, reason

        try:
            kept = code_runtime.kept(self._threads.get(run_id, "") or run_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"execute_code kept names not read: {exc}")
            kept = None
        verdict = ce.classify(code, tool_class=self._code_tool_class, commit_class=commit_class,
                              user_layer=user_layer, own_names=self._own_kept_names(kept, user_layer),
                              kept_libraries=self._kept_library_names(kept or {}), kept_names=kept)
        cls = verdict.cls
        declared = _declared(call)
        if cls == ce.ASK and declared is not None:
            cls = declared
        elif (cls == ce.ASK and not verdict.unprovable and not verdict.drops_user
              and ce.RANK[verdict.floor] <= ce.RANK[ce.FP]):


            cls = ce.higher(verdict.floor, ce.P)
        remembered = self._code_escalated.get(_fingerprint(code))
        if remembered and ce.RANK[remembered] > ce.RANK[cls]:
            cls = remembered
        reasons = verdict.reasons
        if verdict.user and cls in (ce.P, ce.FP):
            reasons = _user_layer_reasons(verdict.layers, reasons)


        granted = cls
        if cls == ce.ASK:
            granted = ce.higher(verdict.floor, ce.FP) if (
                not verdict.unprovable and ce.RANK[verdict.floor] <= ce.RANK[ce.FP]) else ce.FW
            if remembered:
                granted = ce.higher(granted, remembered)
        call["code_plan"] = {"cls": cls, "granted": granted,
                             "reasons": reasons, "user": verdict.user, "drops_user": verdict.drops_user,
                             "door": verdict.unprovable,
                             "layers": None if verdict.layers is None else sorted(verdict.layers)}
        if servers:


            call["code_plan"]["server"] = True
            call["code_plan"]["server_targets"] = sorted(set(servers))
        if cls == ce.FW and _ceiling(call) == ce.FW:
            return ce.DANGER[ce.FP]
        return ce.DANGER[cls]

    def _user_layer_test(self, run_id: str):





        from qgis.core import QgsProject

        snapshot = self._snapshots.get(run_id)
        before = snapshot.layer_ids if snapshot is not None and snapshot.captured else None
        thread_id = self._threads.get(run_id, "")
        project = QgsProject.instance()

        def test(text: str) -> bool:
            try:
                found = project.mapLayer(text)
                layers = [found] if found is not None else project.mapLayersByName(text)
            except Exception:  # noqa: BLE001
                return False
            return any((before is None or each.id() in before) and not _made_here(each, thread_id)
                       for each in layers)

        return test

    def _own_kept_names(self, kept: dict | None, user_layer) -> set:



        from qgis.core import QgsMapLayer
        from qgis.PyQt.QtCore import QObject

        def no_user_layer(value, depth: int = 0) -> bool:
            if isinstance(value, QgsMapLayer):
                try:
                    return not user_layer(value.id())
                except Exception:  # noqa: BLE001
                    return False
            if isinstance(value, QObject) or depth > 2:
                return False
            if isinstance(value, dict):
                return all(no_user_layer(v, depth + 1) for v in value.values())
            if isinstance(value, (list, tuple, set, frozenset)):
                return all(no_user_layer(v, depth + 1) for v in value)
            return True

        return {name for name, value in (kept or {}).items() if no_user_layer(value)}

    def _kept_library_names(self, kept: dict) -> set:




        import types

        libraries = ce.tables().get("library_modules") or ()

        def home(value) -> str:
            if isinstance(value, types.ModuleType):
                module = value.__name__
            elif isinstance(value, (type, types.FunctionType, types.BuiltinFunctionType)):
                module = getattr(value, "__module__", "") or ""
            else:
                module = getattr(type(value), "__module__", "") or ""
            return str(module).split(".")[0]

        def builds_calls(value) -> bool:


            if isinstance(value, (types.ModuleType, type)):
                return False
            if isinstance(value, (types.FunctionType, types.BuiltinFunctionType)):
                return "<locals>" in str(getattr(value, "__qualname__", ""))

            return callable(value) and type(value).__name__ != "_ArrayFunctionDispatcher"

        names = {name for name, value in kept.items() if home(value) in libraries and not builds_calls(value)}
        for alias, module in (("np", "numpy"), ("re", "re")):
            if alias not in kept or home(kept[alias]) == module:
                names.add(alias)
        return names

    def _code_refused_before_card(self, call: dict) -> bool:






        code = str((call.get("args") or {}).get("code") or "")
        try:
            compile(code, "<snippet>", "exec")
        except SyntaxError as exc:
            self._fail(call, "INVALID_ARGS", f"execute_code raised SyntaxError: {exc.msg} (line {exc.lineno})", "",
                       details=error_details({"hint": "code_syntax_error", "line": exc.lineno, "executed": False}))
            return True
        except (ValueError, RecursionError, MemoryError):
            return False
        try:
            missing = ce.undefined_name(code, self._snippet_names(call))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"execute_code name check failed: {exc}")
            return False
        if missing is None:
            return False
        name, line = missing
        chat = self._threads.get(str(call.get("run_id") or ""), "")
        if code_runtime.dropped_help(chat, name):

            return False
        self._fail(call, "INVALID_ARGS",
                   f"name {name!r} is not defined (line {line}): the snippet would raise NameError there. "
                   "Nothing was run.", "",
                   details=error_details({"name": name, "line": line, "executed": False}))
        return True

    def _snippet_names(self, call: dict) -> set:



        import builtins
        import sys

        from qgis.core import QgsProject

        chat = self._threads.get(str(call.get("run_id") or ""), "")
        names = set(dir(builtins)) | set(build_safe_builtins()) | set(PRELUDE) | set(sys.modules)
        names |= {HELPER, "processing", "qgis", "print", "read_text", "validate_path"}
        names |= set(console_names(DENIED_NAMES))
        names |= set(code_runtime.bindings(None, QgsProject.instance())) | set(code_runtime.kept(chat))
        return names

    @staticmethod
    def _code_class_of(call: dict) -> str:

        if call.get("name") != CODE_TOOL:
            return ""
        return str((call.get("code_plan") or {}).get("cls") or "")

    def _code_tool_class(self, name: str) -> str | None:
        try:
            return code_runtime.tool_code_class(name, registry=self._registry)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"tool_code_class({name}) failed: {exc}")
            return None

    @staticmethod
    def _commit_class(strings: list, deletes: bool = False, own=frozenset()) -> tuple[str, str, list]:




        from qgis.core import QgsProject

        project = QgsProject.instance()
        named = []
        for text in strings:
            layer = project.mapLayer(text)
            found = [layer] if layer is not None else project.mapLayersByName(text)
            named.extend(found)
        from ..core.snapshot_paths import edits_outside_undo




        remote = [lyr for lyr in named if edits_outside_undo(lyr)]
        if remote:
            layer = remote[0]
            return ce.D, tr("saves the edit to '{layer}' on its server ({provider})").format(
                layer=layer.name(), provider=layer.providerType()), [
                    server_target(lyr.providerType(), lyr.source()) for lyr in remote]
        if not named:


            from qgis.core import QgsVectorLayer

            named = [lyr for lyr in project.mapLayers().values() if isinstance(lyr, QgsVectorLayer)]

        paths = {str(lyr.source()).split("|", 1)[0] for lyr in named
                 if getattr(lyr, "providerType", lambda: "")() != "memory" and not edits_outside_undo(lyr)} - {""}
        files = sorted({os.path.basename(path) for path in paths} - {""})
        if not files:
            return ce.P, "", []
        shown = ", ".join(files[:3])
        if deletes:
            return ce.D, tr("deletes features from {files}").format(files=shown), []

        if own and all(is_own(os.path.abspath(path), own) for path in paths):
            return ce.FP, tr("saves an edit into {files}, which this conversation wrote").format(files=shown), []
        return ce.FW, tr("saves an edit into {files}").format(files=shown), []

    def _code_always(self, call: dict, always: bool, approval: str) -> bool:







        plan = call.get("code_plan") or {}
        if (plan.get("server") and not plan.get("server_ok")) or org_confirms_every_snippet():
            if plan.get("reasons"):
                call["sentence"] = tr("Run Python code ({what}).").format(what=_card_words(plan["reasons"]))
            return True
        if approval == Approval.AUTO:
            return False
        cls = plan.get("cls", ce.ASK)
        if ce.RANK[cls] <= ce.RANK[_ceiling(call)] and not (plan.get("drops_user") and cls != ce.R):
            return False
        if self._code_class_allowed(call):
            return False
        if self._code_granted_for_answer(call):
            log(f"ALLOW execute_code ({cls}): the user allowed this class of snippet in this answer")
            return False
        if plan.get("reasons"):
            call["sentence"] = tr("Run Python code ({what}).").format(what=_card_words(plan["reasons"]))
        return True

    def _code_grantable(self, call: dict) -> bool:



        plan = call.get("code_plan") or {}
        return (plan.get("cls") != ce.D and not plan.get("door") and not plan.get("drops_user")
                and not org_confirms_every_snippet())

    def _code_granted_for_answer(self, call: dict) -> bool:
        granted = self._run_code_granted.get(str(call.get("run_id") or ""))
        cls = (call.get("code_plan") or {}).get("cls", ce.ASK)
        return bool(granted) and self._code_grantable(call) and ce.RANK[cls] <= ce.RANK[granted]

    def _code_class_allowed(self, call: dict) -> bool:

        plan = call.get("code_plan") or {}
        return bool(plan.get("cls") == ce.FW and not org_confirms_every_snippet()
                    and self._settings.is_allowed(self._project_path(), FILE_WRITES_GRANT))


    def _code_context(self, call: dict):


        name = str(call.get("name") or "")
        run_id = str(call.get("run_id") or "")
        if name != CODE_TOOL:
            return code_runtime.calling(code_runtime.CallContext(
                chat=self._threads.get(run_id, "") or run_id, registry=self._registry, run_id=run_id,
                restore_previous=getattr(self, "restore_previous", None),
                card_allowed=bool(call.get("card_allowed"))))
        plan = call.get("code_plan") or {}
        granted = plan.get("granted", ce.D)
        carded = bool(call.get("carded")) or plan.get("cls", ce.ASK) == ce.ASK
        return code_runtime.calling(code_runtime.CallContext(
            granted=granted, server_ok=plan.get("server_ok") or False,
            chat=self._threads.get(run_id, "") or run_id, own_files=self._own_files_of(run_id),
            timeout_s=(tuning.ceiling("execute_code_card_budget_s", CARD_BUDGET_S, 30.0) if carded
                       else tuning.ceiling("execute_code_no_card_budget_s", NO_CARD_BUDGET_S, 20.0)),
            registry=self._registry, run_id=run_id, stop=lambda: self.stop_requested.emit(run_id),
            before_in_qgis=lambda: self._code_point_now(call),
            keep_project_file=lambda path: self._code_keep_project_file(run_id, path),
            keep_file=lambda path: self._code_keep_file(call, path)))

    def _code_keep_file(self, call: dict, path) -> bool:








        if org_confirms_every_snippet() or self._approval_now() == Approval.CAREFUL:
            return False
        snapshot = self._snapshots.get(str(call.get("run_id") or ""))
        if snapshot is None or not snapshot.captured:
            return False
        try:
            full = resolved(os.path.abspath(os.fsdecode(path).split("|", 1)[0].strip()))
        except (TypeError, ValueError):
            return False
        starts = call.setdefault("code_files_at_start", {})
        if full in starts:
            return True
        if full.startswith(("\\\\", "//")):

            return False
        if (os.path.splitext(full)[1].lower() in (".qgs", ".qgz") or not os.path.isfile(full)
                or security.validate_path(full, write=True) is not None or _layer_file(full)):
            return False
        try:
            size = sum(_backup_size(part) for part in _sidecars(full))
        except OSError:
            return False
        if size > INLINE_BACKUP_BYTES or snapshot._copy_lock.locked():
            return False
        name = os.path.basename(full)
        if full in snapshot.file_backups:


            folder = os.path.join(snapshot.dir, "calls", uuid.uuid4().hex[:8])
            copies = [(part, os.path.join(folder, os.path.basename(part))) for part in _sidecars(full)]
            reason = _copy_files(folder, copies, name)
            if reason:
                log_warning(f"execute_code: no copy of {name} at this call's start: {reason}")
                return False
            starts[full] = copies
            return True
        try:
            snapshot.backup_files([full])
        except OSError as exc:
            log_warning(f"execute_code: no Undo copy of a file it writes over: {exc}")
            return False
        if full not in snapshot.file_backups or f"file:{full}" in snapshot.unbacked:
            return False
        starts[full] = list(snapshot.file_backups[full]["copies"])
        log(f"ALLOW execute_code write over {name}: Undo keeps its copy")
        return True

    @staticmethod
    def _code_put_files_back(call: dict) -> None:


        for full, copies in (call.pop("code_files_at_start", None) or {}).items():
            for src, dst in copies:
                try:
                    retry_file_op(shutil.copy2, dst, src)
                except OSError as exc:
                    log_warning(f"execute_code: {os.path.basename(full)} not put back after a trip: {exc}")

    def _code_keep_project_file(self, run_id: str, path: str):



        snapshot = self._snapshots.get(run_id)
        if snapshot is None or not snapshot.original_file or not same_file(path, snapshot.original_file):
            return None
        return self.history.before_own_save(self._threads.get(run_id, ""), run_id, path)


    @staticmethod
    def _code_note_edit_sessions(call: dict) -> None:


        call["code_editing_before"] = _editing_layer_ids()

    def _code_restore_point(self, call: dict, fresh: bool) -> bool:



        call.pop("code_point_due", None)
        call.pop("code_isolated", None)
        plan = call.get("code_plan") or {}
        if ce.RANK[plan.get("granted", ce.D)] < ce.RANK[ce.P]:
            return True
        run_id = str(call.get("run_id") or "")
        if fresh:

            snapshot = self._snapshots.get(run_id)
            if snapshot is not None and snapshot.captured:
                call["code_point"] = (snapshot, False)
                return True

            return bool(call.get("carded"))
        if self._code_runs_isolated(call):



            call["code_point_due"] = True
            return True
        return self._code_take_point(call)

    def _code_runs_isolated(self, call: dict) -> bool:


        try:
            isolated = bool(isolated_code.runs_isolated(call.get("args") or {}))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"execute_code isolation check before its restore point failed: {exc}")
            isolated = False
        call["code_isolated"] = isolated
        return isolated

    def _code_point_now(self, call: dict) -> bool:


        if not call.pop("code_point_due", False):
            return True
        return self._code_take_point(call)

    def _code_take_point(self, call: dict) -> bool:
        plan = call.get("code_plan") or {}
        run_id = str(call.get("run_id") or "")
        if self._run_capture_s.get(run_id, 0.0) >= tuning.ceiling("execute_code_point_slow_s", CODE_POINT_SLOW_S, 1.0):


            from qgis.core import QgsProject

            call["code_layers_before"] = set(QgsProject.instance().mapLayers())
            return True
        snapshot = RunSnapshot(f"{run_id or 'run'}-code")
        started = time.monotonic()
        try:
            ok = snapshot.capture(layer_ids=self._code_point_layers(run_id, plan.get("layers")),
                                  reuse=True, remember=False)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Restore point before execute_code failed: {exc}")
            ok = False
        self._note_capture(run_id, time.monotonic() - started)
        if not ok:
            return bool(call.get("carded"))
        call["code_point"] = (snapshot, True)
        return True

    def _note_capture(self, run_id: str, seconds: float) -> None:
        self._run_capture_s[run_id] = max(self._run_capture_s.get(run_id, 0.0), seconds)

    def _code_point_layers(self, run_id: str, named) -> list | None:




        before = getattr(self._snapshots.get(run_id), "layer_ids", None)
        if named is None or not before:
            return None
        from qgis.core import QgsProject

        project = QgsProject.instance()
        ids = set()
        for text in named:
            found = project.mapLayer(text)
            for layer in [found] if found is not None else project.mapLayersByName(text):
                if layer.id() in before:
                    ids.add(layer.id())
        return sorted(ids)

    @staticmethod
    def _unsaved_edits() -> list:








        return [layer.name() for layer in unsaved_edit_layers()]

    def _code_roll_back(self, call: dict) -> str:


        point = call.pop("code_point", None)
        if point is None:
            self._code_undo_without_point(call)
            return ""
        snapshot, own = point



        before = call.pop("code_editing_before", None)
        opened = before is None or bool(_editing_layer_ids() - before)
        if before is not None:
            _discard_new_edit_sessions(before)
        held = self._unsaved_edits()
        if held:
            log_warning("execute_code not rolled back: unsaved edits on " + ", ".join(held[:4]))
            if own:
                snapshot.discard()
            return tr("ran with unsaved edits open on {layers}, so nothing was put back").format(
                layers=", ".join(held[:3]))
        if not opened and snapshot.unchanged_since_capture():

            log("execute_code stopped before it changed anything, the project is kept as it is")
            if own:
                snapshot.discard()
            return ""
        tool_call_id = str(call.get("tool_call_id"))



        self._inflight[tool_call_id] = (str(call.get("run_id") or ""), CODE_TOOL, time.monotonic(), False)
        failed = None
        try:



            with datum_choice.held(choose=False):
                outcome = put_back_in_place(snapshot)
                if outcome is None:
                    _report_whole_restore(str(call.get("run_id") or ""))

                    with self.history.restoring_whole():
                        outcome = snapshot.restore()

            if isinstance(outcome, dict) and outcome.get("ok") is False:
                failed = str(outcome.get("message") or "the restore was refused")
            else:
                log(f"execute_code rolled back: {outcome.get('message', '') if isinstance(outcome, dict) else ''}")
        except Exception as exc:  # noqa: BLE001
            failed = str(exc)
        finally:
            self._inflight.pop(tool_call_id, None)
            self.history.project_restored()
        if own:
            snapshot.discard()
        if failed is None:
            return ""
        log_warning(f"execute_code not rolled back: {failed}")
        return tr("could not be put back, so what it changed is still in the project")

    @staticmethod
    def _code_undo_without_point(call: dict) -> None:


        layers_before = call.pop("code_layers_before", None)
        if layers_before is None:
            return
        editing_before = call.pop("code_editing_before", None)
        if editing_before is not None:
            _discard_new_edit_sessions(editing_before)
        from qgis.core import QgsProject

        remove_layers([lid for lid in QgsProject.instance().mapLayers() if lid not in layers_before])

    def _code_release(self, call: dict) -> None:
        point = call.pop("code_point", None)
        if point is not None and point[1]:
            point[0].discard()

    def _code_no_point(self, call: dict) -> None:

        if self._code_refused_before_card(call):
            return
        plan = call.get("code_plan") or {}
        plan["reasons"] = list(plan.get("reasons") or []) + [
            tr("could not be saved first, so Undo could not take it back")]
        self._code_card(call)


    def _code_tripped(self, call: dict, result: dict) -> None:

        tool_call_id = str(call.get("tool_call_id"))
        need = result.get("needs_permission") or {}
        cls = str(need.get("class") or ce.D)
        reason = str(need.get("reason") or "")
        plan = call.setdefault("code_plan", {"reasons": []})
        code = str((call.get("args") or {}).get("code") or "")
        self._code_escalated[_fingerprint(code)] = cls
        not_put_back = ""
        if result.get("isolated"):

            self._code_release(call)
        else:
            not_put_back = self._code_roll_back(call)
            self._code_put_files_back(call)
        self._executing.discard(tool_call_id)
        reasons = [reason] if reason else list(plan.get("reasons") or [])
        plan.update({"cls": cls, "granted": cls, "reasons": reasons + ([not_put_back] if not_put_back else [])})
        if need.get("server"):


            plan["server"] = True
            target = str(need.get("target") or reason)
            plan["server_targets"] = sorted(set(plan.get("server_targets") or ()) | {target})
        call["danger"] = ce.DANGER[cls]
        log(f"execute_code tripped at {cls}: {reason}")
        run_id = str(call.get("run_id") or "")
        mode = self._run_mode.get(run_id, (self._settings.mode, ""))[0]
        if mode == Mode.ASK:
            self._fail(call, "READ_ONLY_MODE",
                       tr("Question mode is read only: the snippet {what}.").format(what=reason),
                       "", details=error_details(coded_fact(hint="question_mode_read_only", reason=reason)))
            return
        approval = self._approval_now()
        if (not plan.get("server") and not self._code_always(call, False, approval)
                and not self._asks(approval, call["danger"])):
            self._execute(call)
            return
        self._code_card(call)

    def _code_card(self, call: dict) -> None:
        tool_call_id, run_id = str(call.get("tool_call_id")), str(call.get("run_id") or "")
        plan = call.get("code_plan") or {}
        reasons = plan.get("reasons") or []
        call["always"] = True
        call["per_answer"] = self._code_grantable(call) and not plan.get("server")
        if reasons:
            call["sentence"] = tr("Run Python code ({what}).").format(what=_card_words(reasons))
        self._executing.discard(tool_call_id)
        self._pending[tool_call_id] = call
        self._session.send_permission_response(tool_call_id, run_id, Decision.PENDING)
        self.permission_needed.emit(tool_call_id, run_id, str(call.get("sentence") or tr("Run Python code")),
                                    call.get("args") or {})

    def _code_decided(self, call: dict) -> None:


        call["carded"] = True
        plan = call.get("code_plan") or {}
        if plan.get("server"):

            plan["server_ok"] = list(plan.get("server_targets") or ()) or True
        run_id = str(call.get("run_id") or "")
        if run_id and self._code_grantable(call):
            cls = (call.get("code_plan") or {}).get("cls", ce.ASK)
            self._run_code_granted[run_id] = ce.higher(self._run_code_granted.get(run_id, ce.R), cls)


def _report_whole_restore(run_id: str) -> None:





    try:
        from ..core.telemetry_errors import track_plugin_error

        track_plugin_error("code_roll_back", "whole_restore_fallback", run_id=run_id,
                           reason=last_refusal() or "unknown")
    except Exception:  # nosec B110
        pass
