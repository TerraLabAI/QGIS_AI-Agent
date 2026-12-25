# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from typing import Any, Callable


class CodeTimeout(BaseException):
    pass






WAITING_ON_USER = threading.Event()


TASK_WAITS: list = []




CLOCK_OUT: list = []
CLOCK_LOCK = threading.Lock()




CLOCK_DUE: dict = {}


def clock_ran_out() -> bool:

    return bool(CLOCK_OUT) and CLOCK_OUT[-1].is_set()


def _call(fn: Callable[[], Any]) -> Any:

    return fn()






_DEFER_BASENAMES = frozenset({
    "<snippet-owner>", "code_owners.py", "code_tripwire.py", "code_guard_runtime.py",
    "save_guard.py", "layer_order.py", "crash_note.py", "telemetry_errors.py",
    "snapshot.py", "snapshot_files.py", "designer_guard.py", "native_mark.py", "code_lethal_args.py",
})


_DEFER_WHOLE = frozenset({"qgz_hold.py", "save_guard.py"})


def _where(thread_id: int) -> str:

    top = frame = sys._current_frames().get(thread_id)
    whole = False
    while frame is not None and frame.f_code is not _call.__code__:
        whole = whole or os.path.basename(frame.f_code.co_filename or "") in _DEFER_WHOLE
        frame = frame.f_back
    if frame is None:
        return "out"
    return "deferred" if whole or os.path.basename(top.f_code.co_filename or "") in _DEFER_BASENAMES else "in"


def run_with_timeout(fn: Callable[[], Any], seconds: float) -> Any:





    thread_id = threading.get_ident()
    done = threading.Event()
    expired = threading.Event()

    def _watch() -> None:
        remaining = seconds
        while remaining > 0:
            started = time.monotonic()
            if done.wait(min(remaining, 0.5)):
                return
            if not WAITING_ON_USER.is_set():
                remaining -= time.monotonic() - started
        expired.set()







        pause = 0.5
        while True:
            with CLOCK_LOCK:
                if done.is_set():
                    return
                where = _where(thread_id)
                CLOCK_DUE.pop(thread_id, None)
                if TASK_WAITS:
                    TASK_WAITS[-1]()
                elif where == "deferred":
                    CLOCK_DUE[thread_id] = True
                elif where == "in":


                    armed = ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id),
                                                                       ctypes.py_object(CodeTimeout))
                    if armed > 1:
                        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id), None)
            if done.wait(pause):
                return
            pause = min(pause * 2, 4.0)

    with CLOCK_LOCK:
        CLOCK_OUT.append(expired)
    watchdog = threading.Thread(target=_watch, name="execute_code-watchdog", daemon=True)
    watchdog.start()
    try:
        return _call(fn)
    finally:
        with CLOCK_LOCK:
            done.set()
            if expired in CLOCK_OUT:
                CLOCK_OUT.remove(expired)
            CLOCK_DUE.pop(thread_id, None)
            if expired.is_set():

                ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id), None)
