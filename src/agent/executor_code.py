# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














































from __future__ import annotations

import hashlib
import os
import shutil
import uuid

from qgis.PyQt.QtCore import QCoreApplication

from ..core import code_effects as ce
from ..core import security, tuning
from ..core.context import _made_here
from ..core.host_platform import is_remote_path, is_remote_target, resolved, retry_file_op
from ..core.layer_release import remove_layers
from ..core.logger import log, log_warning
from ..core.plan import org_confirms_every_snippet
from ..core.protocol import Approval, Decision, Mode
from ..core.serialization import error_details
from ..core.snapshot import INLINE_BACKUP_BYTES
from ..core.snapshot_files import _backup_size, _copy_files, _sidecars
from ..core.tool_registry import coded_fact
from ..tools import code_analysis, code_runtime
from ..tools.code_guard_runtime import DENIED_NAMES, build_safe_builtins
from ..tools.code_namespace import PRELUDE, console_names
from ..tools.code_owners import HELPER
from ..tools.code_tripwire import is_own, server_target
from ..tools.guards import file_part
from ..tools.layer_files import same_file
from . import chat_yes
from .chat_yes import CODE_TOOL


FILE_WRITES_GRANT = "execute_code:file_writes"








NO_CARD_BUDGET_S = 60.0
CARD_BUDGET_S = 120.0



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
        ran_tools: list = []

        def tool_class(name: str) -> str | None:
            cls = self._code_tool_class(name)
            if cls != ce.R:
                ran_tools.append(name)
            return cls

        def commit_class(strings: list, deletes: bool = False) -> tuple[str, str]:
            cls, reason, server = self._commit_class(strings, deletes, own_files)
            servers.extend(server)
            return cls, reason

        try:
            kept = code_runtime.kept(self._threads.get(run_id, "") or run_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"execute_code kept names not read: {exc}")
            kept = None
        verdict = code_analysis.analyze(code).effects(
            tool_class=tool_class, commit_class=commit_class, user_layer=user_layer,
            own_names=self._own_kept_names(kept, user_layer), kept_libraries=self._kept_library_names(kept or {}),
            kept_names=kept)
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
        call["code_plan"] = {"cls": cls, "granted": granted, "own_card": _fingerprint(code) in self._code_own_card,
                             "reasons": reasons, "user": verdict.user, "drops_user": verdict.drops_user,
                             "door": verdict.unprovable,

                             "unread": verdict.cls == ce.ASK, "removes": verdict.removes or bool(ran_tools),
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

        checked = {}

        def no_user_layer(value, depth: int = 0) -> bool:
            if isinstance(value, QgsMapLayer):
                key = id(value)
                known = checked.get(key)
                if known is not None and known[0] is value:
                    return known[1]
                try:
                    own = not user_layer(value.id())
                except Exception:  # noqa: BLE001
                    return False
                checked[key] = (value, own)
                return own
            if isinstance(value, QObject) or depth > 2:
                return False
            if not isinstance(value, (dict, list, tuple, set, frozenset)):
                return True

            key = (id(value), depth)
            known = checked.get(key)
            if known is not None and known[0] is value:
                return known[1]
            items = value.values() if isinstance(value, dict) else value
            own = all(no_user_layer(v, depth + 1) for v in items)
            if type(value) is list or type(value) is tuple or type(value) is dict:
                checked[key] = (value, own)
            return own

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






        analysis = code_analysis.analyze(str((call.get("args") or {}).get("code") or ""))
        try:
            exc = analysis.compile_error
        except (ValueError, RecursionError, MemoryError):
            return False
        if exc is not None:
            self._fail(call, "INVALID_ARGS", f"execute_code raised SyntaxError: {exc.msg} (line {exc.lineno})", "",
                       details=error_details({"hint": "code_syntax_error", "line": exc.lineno, "executed": False}))
            return True
        try:
            missing = analysis.undefined_name(self._snippet_names(call))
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

    def _code_card_covers(self, call: dict, approval: str, danger: str) -> bool:




        return self._code_grantable(call) and not self._asks(approval, danger)

    def _code_granted_for_answer(self, call: dict) -> bool:
        granted = self._answers.code_class(str(call.get("run_id") or ""))
        cls = (call.get("code_plan") or {}).get("cls", ce.ASK)
        return bool(granted) and self._code_grantable(call) and ce.RANK[cls] <= ce.RANK[granted]

    def _code_class_allowed(self, call: dict) -> bool:

        plan = call.get("code_plan") or {}
        return bool(plan.get("cls") == ce.FW and not org_confirms_every_snippet()
                    and self._answers.project_allows(self._project_path(), FILE_WRITES_GRANT))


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
        carded = bool(call.get("carded") or call.get("chat_yes")) or plan.get("cls", ce.ASK) == ce.ASK
        return code_runtime.calling(code_runtime.CallContext(
            granted=granted, server_ok=plan.get("server_ok") or False,
            chat=self._threads.get(run_id, "") or run_id, own_files=self._own_files_of(run_id),
            timeout_s=(tuning.ceiling("execute_code_card_budget_s", CARD_BUDGET_S, 30.0) if carded
                       else tuning.ceiling("execute_code_no_card_budget_s", NO_CARD_BUDGET_S, 20.0)),
            registry=self._registry, run_id=run_id, stop=lambda: self.stop_requested.emit(run_id),
            before_in_qgis=lambda: self._code_mark_start(call),
            keep_project_file=lambda path: self._code_keep_project_file(run_id, path),
            keep_file=lambda path: self._code_keep_file(call, path),
            keep_layer=(lambda path, layer_id: self._code_keep_layer(call, path, layer_id))
            if call.get("chat_yes") else None))

    def _code_keep_layer(self, call: dict, path: str, layer_id: str) -> bool:



        snapshot = self._snapshots.get(str(call.get("run_id") or ""))
        if snapshot is None or not snapshot.captured or layer_id in (call.get("code_editing_before") or ()):
            return False
        if not snapshot.holds_layer_file(os.path.abspath(path)):
            return False

        call["chat_saved"] = True
        return True

    def _code_keep_file(self, call: dict, path) -> bool:









        if org_confirms_every_snippet() or (self._approval_now() == Approval.CAREFUL and not call.get("chat_yes")):
            return False
        snapshot = self._snapshots.get(str(call.get("run_id") or ""))
        if snapshot is None or not snapshot.captured:
            return False
        try:
            target = os.fsdecode(path).split("|", 1)[0].strip()
            if is_remote_target(target):
                return False
            full = resolved(os.path.abspath(target))
        except (TypeError, ValueError):
            return False
        starts = call.setdefault("code_files_at_start", {})
        if full in starts:
            return True
        if is_remote_path(full):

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

    def _code_restore_point(self, call: dict) -> bool:






        plan = call.get("code_plan") or {}
        if ce.RANK[plan.get("granted", ce.D)] < ce.RANK[ce.P]:
            return True
        snapshot = self._snapshots.get(str(call.get("run_id") or ""))
        if snapshot is None or not snapshot.captured or not snapshot.copy_on_disk():

            return bool(call.get("carded"))
        return True

    @staticmethod
    def _code_mark_start(call: dict) -> None:


        from qgis.core import QgsProject

        call["code_layers_before"] = set(QgsProject.instance().mapLayers())

    @staticmethod
    def _code_undo_new(call: dict) -> None:


        editing_before = call.pop("code_editing_before", None)
        if editing_before is not None:
            _discard_new_edit_sessions(editing_before)
        layers_before = call.pop("code_layers_before", None)
        if layers_before is None:
            return
        from qgis.core import QgsProject

        remove_layers([lid for lid in QgsProject.instance().mapLayers() if lid not in layers_before])

    def _code_no_point(self, call: dict) -> None:

        if self._code_refused_before_card(call):
            return
        plan = call.get("code_plan") or {}
        plan["own_card"] = True
        self._drop_chat_yes(call)
        plan["reasons"] = list(plan.get("reasons") or []) + [
            tr("could not be saved first, so Undo could not take it back")]

        self._code_card(call, covers=False)


    def _code_tripped(self, call: dict, result: dict) -> None:


        tool_call_id = str(call.get("tool_call_id"))
        need = result.get("needs_permission") or {}
        cls = str(need.get("class") or ce.D)
        reason = str(need.get("reason") or "")
        plan = call.setdefault("code_plan", {"reasons": []})
        code = str((call.get("args") or {}).get("code") or "")
        self._code_escalated[_fingerprint(code)] = cls

        ran_under, saved = plan.get("granted", ce.D), call.pop("chat_saved", False)
        on_chat_yes = self._drop_chat_yes(call)
        if on_chat_yes:
            self._code_own_card.add(_fingerprint(code))
        plan["own_card"] = on_chat_yes or not need.get("layer_edit")
        left = {}
        if not result.get("isolated"):

            put_back = set((call.get("code_files_at_start") or {}).keys())
            self._code_undo_new(call)
            self._code_put_files_back(call)
            left = _code_left(result, put_back)
            if not left and (saved or ce.RANK.get(ran_under, 0) >= ce.RANK[ce.FW]):


                left = {"execution_state": "unknown"}
        self._executing.discard(tool_call_id)
        reasons = [reason] if reason else list(plan.get("reasons") or [])
        plan.update({"cls": cls, "granted": cls, "reasons": reasons})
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
                       "", details=error_details({**coded_fact(hint="question_mode_read_only", reason=reason),
                                                  **left}))
            return
        if left:
            if on_chat_yes:

                self._answers.forget_chat(CODE_TOOL)


            self._fail(call, "NEEDS_PERMISSION",
                       f"The snippet {reason}, which needs the user's permission. It stopped there, and what it "
                       "had already changed stays in the project (changed); the run's Undo takes it back. A "
                       "snippet that does this again is checked for that permission before it runs.",
                       "", details=error_details(left))
            return
        approval = self._approval_now()
        if (not plan.get("server") and not self._code_always(call, False, approval)
                and not self._asks(approval, call["danger"])):
            self._execute(call)
            return
        call["chat_key"] = "" if plan.get("server") else chat_yes.chat_key(call, call["danger"], True)
        if self._answered_for_chat(call, call["danger"], approval):
            return
        self._code_card(call)

    def _code_card(self, call: dict, covers: bool = True) -> None:
        tool_call_id, run_id = str(call.get("tool_call_id")), str(call.get("run_id") or "")
        plan = call.get("code_plan") or {}
        reasons = plan.get("reasons") or []
        call["always"] = True
        danger = str(call.get("danger") or "")
        call["per_answer"] = (covers and not plan.get("server")
                              and self._code_card_covers(call, self._approval_now(), danger))
        if reasons:
            call["sentence"] = tr("Run Python code ({what}).").format(what=_card_words(reasons))
        self._executing.discard(tool_call_id)
        self._pending[tool_call_id] = call
        self._session.send_permission_response(tool_call_id, run_id, Decision.PENDING)
        self.permission_needed.emit(tool_call_id, run_id, str(call.get("sentence") or tr("Run Python code")),
                                    call.get("args") or {})

    def _code_decided(self, call: dict, keep: bool = True) -> None:




        call["carded"] = True
        plan = call.get("code_plan") or {}
        if plan.get("server"):

            plan["server_ok"] = list(plan.get("server_targets") or ()) or True
        run_id = str(call.get("run_id") or "")
        if keep and run_id and self._code_grantable(call):
            self._answers.allow_code(run_id, (call.get("code_plan") or {}).get("cls", ce.ASK))


def _code_left(result: dict, put_back: set) -> dict:


    changed = {k: v for k, v in (result.get("changed") or {}).items() if k != "added"}
    files = [path for path in (result.get("files_written") or []) if resolved(str(path)) not in put_back]
    left = {}
    if changed:
        left["changed"] = changed
    if files:
        left["files_written"] = files
    return left
