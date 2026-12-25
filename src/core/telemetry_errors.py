# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import collections
import functools
import hashlib
import os
import sys
import threading
import traceback

from . import telemetry_events as ev
from .log_scrub import scrub_secrets, scrub_user_paths
from .logger import log_warning


def _frames(error: BaseException) -> list[tuple[str, int, str]]:

    return [(frame.f_code.co_filename, line, frame.f_code.co_name)
            for frame, line in traceback.walk_tb(error.__traceback__)]


def _trace_details(error: BaseException) -> tuple[str, str, str]:



    try:
        frames = _frames(error)
        names = [f"{os.path.basename(path)}:{line}:{name}" for path, line, name in frames]
        raw = "\n".join([*names, error.__class__.__name__])
        fingerprint = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        ours = [i for i, (path, _, _) in enumerate(frames)
                if os.path.isabs(path) and os.path.normcase(os.path.abspath(path)).startswith(_PLUGIN_DIR)]
        where = names[-1] if names else ""
        if frames and frames[-1][0].startswith("<"):

            where = f"<generated>:{frames[-1][1]}:<generated>"
        if ours and ours[-1] != len(frames) - 1:
            return fingerprint, f"{where}<{names[ours[-1]]}", ""
        stack = "\n".join(names[i] for i in ours[-8:]) if len(ours) > 1 else ""
        return fingerprint, where, stack
    except Exception:  # nosec B110
        return "", "", ""


def track_plugin_error(stage: str, error_code: str, run_id: str = "", module: str = "",
                       traceback_hash: str = "", slot: str = "", where: str = "", reason: str = "",
                       retryable: bool | None = None, in_run: bool | None = None,
                       os_error: int | None = None, synced: bool | None = None,
                       missing_module: str = "", stack: str = "") -> None:

    props = {"stage": stage or "other", "error_code": error_code or "UNKNOWN"}
    if run_id:
        props["run_id"] = run_id
    if module:
        props["module"] = module.rsplit(".", 1)[-1]
    if traceback_hash:
        props["traceback_hash"] = traceback_hash



    if slot:
        props["slot"] = slot[:60]
    if where:
        props["where"] = where[:64]
    if stack:
        props["stack"] = stack

    if reason:
        props["reason"] = reason[:64]
    if retryable is not None:
        props["retryable"] = retryable
    if in_run is not None:
        props["in_run"] = in_run


    if isinstance(os_error, int):
        props["os_error"] = os_error
    if synced is not None:
        props["synced"] = synced
    if missing_module:
        props["missing_module"] = missing_module[:64]
    try:
        from . import telemetry
        telemetry.track(ev.PLUGIN_ERROR, props)
    except Exception:  # nosec B110
        pass



_RECENT_ERRORS: collections.deque = collections.deque(maxlen=5)
_TRACE_LINES = 14


def _keep_recent(error: BaseException) -> None:
    try:
        lines = "".join(traceback.format_exception(type(error), error, error.__traceback__)).splitlines()
        _RECENT_ERRORS.append(scrub_secrets(scrub_user_paths("\n".join(lines[-_TRACE_LINES:]))))
    except Exception:  # nosec B110
        pass


def report_exception(error: BaseException, stage: str, module: str = "", run_id: str = "",
                     slot: str = "") -> None:

    try:
        if getattr(error, "_ai_agent_reported", False):
            return
        error._ai_agent_reported = True
    except Exception:  # nosec B110
        pass
    _keep_recent(error)
    code = error.__class__.__name__ or "Exception"
    fingerprint, where, stack = _trace_details(error)


    missing = (getattr(error, "name", None) or "").split(".")[0] if isinstance(error, ImportError) else ""
    os_error = (getattr(error, "winerror", None) or error.errno) if isinstance(error, OSError) else None
    track_plugin_error(stage, code, run_id, module, fingerprint, slot=slot, where=where, stack=stack,
                       missing_module=missing if missing.isidentifier() else "", os_error=os_error)
    try:
        detail = scrub_secrets(scrub_user_paths(str(error).partition("\n")[0]))
    except Exception:  # noqa: BLE001
        detail = code
    log_warning(f"Unhandled {code} in {module or 'unknown'}{'.' + slot if slot else ''} ({stage}) at {where or '?'} "
                f"[{fingerprint or '-'}]: {detail[:160]}")


def slot_guard(stage: str):

    def decorator(function):
        @functools.wraps(function)
        def wrapped(self, *args, **kwargs):
            try:
                return function(self, *args, **kwargs)
            except Exception as error:  # noqa: BLE001
                run_id = ""
                try:
                    run_id = self.current_run_id()
                except Exception:  # nosec B110
                    pass
                report_exception(error, stage, function.__module__, run_id,
                                 slot=getattr(function, "__name__", ""))
                return None
        return wrapped
    return decorator


_PLUGIN_DIR = os.path.normcase(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + os.sep)
_PLUGINS_ROOT = os.path.normcase(os.path.dirname(_PLUGIN_DIR.rstrip(os.sep)) + os.sep)
_hooks: dict = {}
_reporting = threading.local()


def _from_this_plugin(error: BaseException) -> bool:


    try:
        paths = [os.path.normcase(os.path.abspath(path)) for path, _, _ in _frames(error)]
        if not paths or (paths[-1].startswith(_PLUGINS_ROOT) and not paths[-1].startswith(_PLUGIN_DIR)):
            return False
        return any(path.startswith(_PLUGIN_DIR) for path in paths)
    except Exception:  # nosec B110
        return False



_CONTROL_FLOW_SIGNALS = frozenset({"NeedsPermission", "Refused", "CodeTimeout"})


def _report_uncaught(error: BaseException | None) -> None:
    if error is None or getattr(_reporting, "busy", False) or not _from_this_plugin(error):
        return
    if type(error).__name__ in _CONTROL_FLOW_SIGNALS:
        return
    _reporting.busy = True
    try:
        report_exception(error, "uncaught")
    except Exception:  # nosec B110
        pass
    finally:
        _reporting.busy = False


def _stray_clock(exc_type) -> bool:



    try:
        return any(c.__name__ == "CodeTimeout" and c.__module__.endswith(".tools.code_clock")
                   for c in exc_type.__mro__)
    except Exception:  # nosec B110
        return False


def install_excepthooks() -> None:

    if _hooks:
        return
    previous_sys, previous_thread = sys.excepthook, threading.excepthook

    def sys_hook(exc_type, exc, tb):
        if _stray_clock(exc_type):
            return



        off_main = threading.current_thread() is not threading.main_thread()
        try:
            (sys.__excepthook__ if off_main else previous_sys)(exc_type, exc, tb)
        finally:
            if _hooks:
                _report_uncaught(exc)

    def thread_hook(args):
        try:
            previous_thread(args)
        finally:
            if _hooks:
                _report_uncaught(args.exc_value)

    _hooks.update(sys=(sys_hook, previous_sys), thread=(thread_hook, previous_thread))
    sys.excepthook = sys_hook
    threading.excepthook = thread_hook


def restore_excepthooks() -> None:

    if not _hooks:
        return
    mine_sys, previous_sys = _hooks["sys"]
    mine_thread, previous_thread = _hooks["thread"]
    _hooks.clear()
    if sys.excepthook is mine_sys:
        sys.excepthook = previous_sys
    if threading.excepthook is mine_thread:
        threading.excepthook = previous_thread


def _restore_error_code(result: dict) -> str:

    message = str(result.get("message") or "")
    if result.get("unreadable_copy"):
        return "COPY_UNREADABLE"
    if result.get("files_blocked"):
        return "FILES_BLOCKED"
    if message.startswith("No snapshot"):
        return "NO_SNAPSHOT"
    if not result.get("layers") and "project" in message:
        return "PROJECT_UNREADABLE"
    if result.get("file_restore_errors"):
        return "FILES_NOT_RESTORED"
    if result.get("memory_layers_incomplete"):
        return "MEMORY_INCOMPLETE"
    return "INCOMPLETE"


def track_restore_failure(result: dict, where: str) -> None:


    errors = [e for e in result.get("file_restore_errors") or result.get("files_blocked") or [] if isinstance(e, dict)]
    first = errors[0] if errors else {}
    kinds = "+".join(dict.fromkeys(str(e.get("kind")) for e in errors if e.get("kind")))
    track_plugin_error("restore", _restore_error_code(result), where=where, reason=kinds,
                       os_error=first.get("os_error"), synced=first.get("synced") if first else None)
