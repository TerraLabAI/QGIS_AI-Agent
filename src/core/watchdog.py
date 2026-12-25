# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














































from __future__ import annotations

import contextlib
import os
import sys
import threading
import time

from . import crash_note, limits, native_mark, stalls, tuning
from .logger import log, log_warning








STALL_REPORT_S = 8.0

STALL_REPEAT_S = 30.0
STALL_FRAMES = 3
HELPER_THREAD_NAME = "ai-agent-stall-watch"






_SLEEP_DRIFT_S = 2.0
_WALL_SLEEP_DRIFT_S = 10.0
_HELPER_SLEEP_MIN_S = 5.0

_UNBIASED_FN_INIT = False
_UNBIASED_FN = None


def _windows_unbiased_time() -> float | None:

    global _UNBIASED_FN_INIT, _UNBIASED_FN
    if sys.platform != "win32":
        return None
    if not _UNBIASED_FN_INIT:
        _UNBIASED_FN_INIT = True
        try:
            import ctypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            fn = k32.QueryUnbiasedInterruptTime
            fn.argtypes = (ctypes.POINTER(ctypes.c_uint64),)
            fn.restype = ctypes.c_int
            _UNBIASED_FN = (ctypes.c_uint64, ctypes.byref, fn)
        except Exception:  # noqa: BLE001
            _UNBIASED_FN = None
    if _UNBIASED_FN is None:
        return None
    with contextlib.suppress(Exception):
        u64_type, byref, fn = _UNBIASED_FN
        value = u64_type(0)
        if fn(byref(value)):
            return value.value / 10_000_000.0
    return None


def _is_sleep_gap(mono_gap: float, unbiased_gap: float | None, wall_gap: float | None,
                  cpu_gap: float | None, helper_gap: float | None = None,
                  held: float | None = None, has_native: bool = False,
                  platform: str | None = None) -> bool:

    if mono_gap <= 0.0:
        return False
    if unbiased_gap is not None:

        return (mono_gap - unbiased_gap) >= _SLEEP_DRIFT_S
    if wall_gap is not None and (wall_gap - mono_gap) >= _WALL_SLEEP_DRIFT_S:

        return True
    plat = sys.platform if platform is None else platform
    if plat == "win32" and helper_gap is not None and not has_native:


        reference_span = mono_gap if held is None else max(mono_gap, held)
        if helper_gap >= _HELPER_SLEEP_MIN_S and helper_gap >= 0.75 * reference_span:
            cpu = 0.0 if cpu_gap is None else max(0.0, cpu_gap)
            if cpu < max(1.0, 0.1 * helper_gap):
                return True
    return False


class _WatchState:
    __slots__ = ("reported_for", "reported_at", "last_wake", "last_unbiased", "last_wall", "last_cpu")

    def __init__(self, now: float, unbiased: float | None, wall: float, cpu: float) -> None:
        self.reported_for: float | None = None
        self.reported_at: float = 0.0
        self.last_wake = now
        self.last_unbiased = unbiased
        self.last_wall = wall
        self.last_cpu = cpu



NATIVE = "QGIS's own code"
WORKER = "a worker thread"
STOPPED = "all threads stopped"
_UNNAMED = (NATIVE, WORKER, STOPPED)

_STARVED_S = 3.0
_WORKERS_NAMED = 2

STEP_NOTED_S = 1.0
_slow_step: tuple | None = None


def note_step(seconds: float, name: str) -> None:

    global _slow_step
    end = time.monotonic()
    _slow_step = (end - seconds, end, name)


def _step_in(since: float, until: float) -> str:

    step = _slow_step
    if step is None:
        return ""
    start, end, name = step
    inside = min(end, until) - max(start, since)
    return f"step {name}" if inside > 0 and inside >= 0.5 * (until - since) else ""


def _frame_names(frame, limit: int) -> list:
    names = []
    while frame is not None and len(names) < limit:
        code = frame.f_code
        names.append(f"{os.path.basename(code.co_filename)}:{code.co_name}")
        frame = frame.f_back
    return names


def worker_frames(main_ident: int | None) -> str:





    me = threading.get_ident()
    skipped = {me, main_ident} | {t.ident for t in threading.enumerate()
                                  if t.name in (HELPER_THREAD_NAME, stalls.SAMPLER_THREAD_NAME)}
    found = []
    frames = sys._current_frames()

    frames.pop(me, None)
    for ident, frame in frames.items():
        if ident in skipped or frame.f_code.co_name in stalls.WAITING_IN:
            continue
        found.append(" < ".join(_frame_names(frame, 2)))
        if len(found) >= _WORKERS_NAMED:
            break
    return " | ".join(found)


def _unnamed(main_ident: int | None, starved: bool) -> str:

    if not starved:
        return NATIVE
    try:
        workers = worker_frames(main_ident)
    except Exception:  # noqa: BLE001
        workers = ""
    return f"{WORKER}: {workers}" if workers else STOPPED


def _qt_class(widget) -> str:

    name = widget.metaObject().className()
    return name if isinstance(name, str) and name.startswith("Q") else "other"


def _around(wall_since: float) -> str:

    facts = []
    try:
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.utils import iface

        modal = QApplication.activeModalWidget()
        window = None if modal is not None else QApplication.activeWindow()
        if modal is not None:
            facts.append(f"dialog {_qt_class(modal)}")
        elif window is not None and iface is not None and window is not iface.mainWindow():
            facts.append(f"window {_qt_class(window)}")
        if iface is not None and iface.mapCanvas().isDrawing() is True:
            facts.append("map drawing")
    except Exception as exc:  # noqa: BLE001
        log(f"Freeze facts not read: {type(exc).__name__}")
    last = crash_note.last_step(wall_since)
    if last:
        facts.append(f"after {last}")
    return ", ".join(facts)


def main_thread_frames(ident: int | None, limit: int | None = None) -> str:





    if ident is None:
        return ""
    try:
        frame = sys._current_frames().get(ident)
    except Exception:  # noqa: BLE001
        return ""
    if limit is None:
        limit = tuning.threshold("watchdog_stall_frames", STALL_FRAMES, 1, 10)
    names = []
    while frame is not None and len(names) < limit:
        code = frame.f_code
        names.append(f"{os.path.basename(code.co_filename)}:{code.co_name}")
        if len(names) == 1 and limit > 1 and names[0] == "<snippet-owner>:__terralab_owned_call__":
            native = native_mark.active_call(ident)
            if native:
                names.append(f"native:{native}")
        frame = frame.f_back
    return " < ".join(names)


def _held_frames(where: str) -> str:



    return "" if "watchdog.py:tick" in where else where


class MainThreadWatchdog:








    def __init__(self, describe=None, on_blocked=None, on_tick=None, tick_s: float | None = None,
                 blocked_s: float | None = None, on_stall=None, on_thaw=None,
                 monotonic_clock=None, unbiased_clock=None, wall_clock=None, process_clock=None):
        self._describe = describe
        self._on_blocked = on_blocked

        self._on_stall = on_stall



        self._on_thaw = on_thaw


        self._reported_for: float | None = None
        self._reported_where = ""

        self._sleep_seen_for: float | None = None
        self._main_ident: int | None = None
        self._helper: threading.Thread | None = None
        self._helper_stop = threading.Event()
        self._monotonic = time.monotonic if monotonic_clock is None else monotonic_clock
        self._unbiased = _windows_unbiased_time if unbiased_clock is None else unbiased_clock
        self._wall = time.time if wall_clock is None else wall_clock
        self._cpu = time.process_time if process_clock is None else process_clock
        self._custom_clocks = any(c is not None for c in (monotonic_clock, unbiased_clock, wall_clock, process_clock))




        self._on_tick = on_tick



        self._tick_given = tick_s
        self._blocked_given = blocked_s
        self._timer = None
        self._last = self._monotonic()
        self._helper_woke = self._last
        self.held_in = ""
        self._starved_until = 0.0
        self._last_unbiased = self._unbiased()
        self._last_wall = self._wall()
        self._last_cpu = self._cpu()

        self.blocked_for: float = 0.0
        self.blocked_by: str = ""

        self.sleep_resumes: int = 0
        self.last_sleep_s: float = 0.0

    def _seconds(self, given, name: str) -> float:
        if given is not None:
            return float(given)
        try:
            return float(limits.current(name))
        except Exception:  # noqa: BLE001
            return float(getattr(limits, name))

    def tick_s(self) -> float:

        return self._seconds(self._tick_given, "WATCHDOG_TICK_S")

    def blocked_s(self) -> float:

        return self._seconds(self._blocked_given, "WATCHDOG_BLOCKED_S")


    def start(self) -> bool:

        if self._timer is not None:
            return True
        try:
            from qgis.PyQt.QtCore import QTimer

            timer = QTimer()
            timer.setInterval(int(self.tick_s() * 1000))
            timer.timeout.connect(self.tick)
            timer.start()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Main-thread watchdog not started: {exc}")
            return False
        self._timer = timer
        self._reset_baseline()
        self._helper_woke = self._last
        self._reported_for = None
        self._reported_where = ""
        self._sleep_seen_for = None
        if self._on_stall is not None:

            self._main_ident = threading.get_ident()

            self._helper_stop = threading.Event()
            self._helper = threading.Thread(target=self._watch, args=(self._helper_stop,),
                                            name=HELPER_THREAD_NAME, daemon=True)
            self._helper.start()
        return True

    def _reset_baseline(self, now: float | None = None, unbiased: float | None = None,
                        wall: float | None = None, cpu: float | None = None) -> None:
        self._last = self._monotonic() if now is None else float(now)
        self._last_unbiased = self._unbiased() if unbiased is None else unbiased
        self._last_wall = self._wall() if wall is None else wall
        self._last_cpu = self._cpu() if cpu is None else cpu

    @staticmethod
    def _stall_report_s() -> float:
        return tuning.ceiling("watchdog_stall_report_s", STALL_REPORT_S, 6.0)

    def _watch_step(self, state: _WatchState, stop: threading.Event) -> None:
        now = self._monotonic()
        unbiased = self._unbiased()
        wall = self._wall()
        cpu = self._cpu()
        helper_gap = now - state.last_wake
        unbiased_gap = (unbiased - state.last_unbiased
                        if unbiased is not None and state.last_unbiased is not None else None)
        wall_gap = wall - state.last_wall
        cpu_gap = max(0.0, cpu - state.last_cpu)
        state.last_wake = self._helper_woke = now
        if helper_gap >= _STARVED_S:
            self._starved_until = now
        state.last_unbiased = unbiased
        state.last_wall = wall
        state.last_cpu = cpu

        last = self._last
        last_unbiased = self._last_unbiased
        has_native = bool(native_mark.active_call(self._main_ident))
        if unbiased is not None and last_unbiased is not None:


            held = max(0.0, unbiased - last_unbiased)
        else:
            held = now - last
            if _is_sleep_gap(helper_gap, unbiased_gap, wall_gap, cpu_gap,
                             helper_gap=helper_gap, held=held, has_native=has_native):
                self._sleep_seen_for = last
                state.reported_for = None
                state.reported_at = 0.0
                return
            if self._sleep_seen_for == last:
                return
        if held < self._stall_report_s():
            return
        if state.reported_for == last and held - state.reported_at < tuning.ceiling(
                "watchdog_stall_repeat_s", STALL_REPEAT_S, 10.0):
            return
        state.reported_for, state.reported_at = last, held
        where = _held_frames(main_thread_frames(self._main_ident))
        if self._last != last or stop.is_set():
            return
        if not where:
            where = (self._reported_where if self._reported_for == last else "") or _unnamed(
                self._main_ident, helper_gap >= _STARVED_S)
        self._reported_where = where
        self._reported_for = last
        try:

            crash_note.freeze(held, sys._current_frames().get(self._main_ident))
            if self._last != last:
                crash_note.thaw()
            self._on_stall(held, where)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Stall report failed: {exc}")

    def _watch(self, stop: threading.Event) -> None:

        state = _WatchState(self._monotonic(), self._unbiased(), self._wall(), self._cpu())
        while not stop.wait(1.0):
            self._watch_step(state, stop)

    def stop(self) -> None:
        self._helper_stop.set()
        self._helper = None
        timer, self._timer = self._timer, None
        if timer is None:
            return
        try:
            timer.stop()
            timer.timeout.disconnect(self.tick)
            timer.deleteLater()
        except Exception:  # nosec B110
            pass


    def tick(self, now: float | None = None) -> float:






        synthetic = now is not None and not self._custom_clocks
        now = self._monotonic() if now is None else float(now)
        previous = self._last
        gap = now - previous
        prev_unbiased = self._last_unbiased
        prev_wall = self._last_wall
        prev_cpu = self._last_cpu
        unbiased_now = None if synthetic else self._unbiased()
        wall_now = prev_wall if synthetic else self._wall()
        cpu_now = prev_cpu if synthetic else self._cpu()
        self._last = now
        self._last_unbiased = unbiased_now
        self._last_wall = wall_now
        self._last_cpu = cpu_now

        crash_note.thaw()
        sleep_seen = self._sleep_seen_for is not None and self._sleep_seen_for == previous
        self._sleep_seen_for = None
        unbiased_gap = (unbiased_now - prev_unbiased
                        if unbiased_now is not None and prev_unbiased is not None else None)
        wall_gap = None if synthetic else (wall_now - prev_wall)
        cpu_gap = None if synthetic else max(0.0, cpu_now - prev_cpu)

        if unbiased_gap is not None:
            sleep_drift = gap - unbiased_gap
            if sleep_drift >= _SLEEP_DRIFT_S:
                self.sleep_resumes += 1
                self.last_sleep_s = max(0.0, sleep_drift)
                if unbiased_gap <= self.blocked_s():
                    self._reported_for = None
                    self._reported_where = ""
                    log(f"Watchdog reset after sleep_resume ({sleep_drift:.1f}s); ignored as OS suspend.")
                    self._run_tick_hooks(now)
                    return 0.0


                log(
                    f"Watchdog subtracted sleep_resume ({sleep_drift:.1f}s); "
                    f"reporting awake freeze ({unbiased_gap:.1f}s)."
                )
                gap = max(0.0, unbiased_gap)
        else:
            slept = sleep_seen or (not synthetic and _is_sleep_gap(gap, None, wall_gap, cpu_gap))
            if slept:
                self._reported_for = None
                self._reported_where = ""
                self.sleep_resumes += 1
                self.last_sleep_s = max(0.0, gap)
                log(f"Watchdog reset after sleep_resume ({gap:.1f}s); ignored as OS suspend.")
                self._run_tick_hooks(now)
                return 0.0

        reported = self._reported_for is not None and self._reported_for == previous
        held_in = self._reported_where if reported else ""
        if ((not held_in or held_in.startswith(_UNNAMED)) and self._on_stall is not None
                and self._helper is not None and gap >= self._stall_report_s()):


            try:
                native = native_mark.recent_call(self._main_ident, previous, now, self._stall_report_s())
                named = f"native:{native}" if native else _step_in(previous, now)
                if not named:
                    around = _around(prev_wall)
                    named = held_in or _unnamed(self._main_ident, now - self._helper_woke >= _STARVED_S
                                                or self._starved_until > previous)
                    if around:
                        named = f"{named} ({around})"
                held_in = named
                if not reported:
                    self._on_stall(gap, held_in)
                    reported = True
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Stall report failed: {exc}")
        elif held_in and self._starved_until > previous:

            step = _step_in(previous, now)
            held_in = f"{step} < {held_in}" if step else held_in
        if reported:

            self._reported_for = None
            self.held_in = held_in
            if self._on_thaw is not None:
                try:
                    self._on_thaw(gap)
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"Thaw report failed: {exc}")
        self._run_tick_hooks(now)
        if gap <= self.blocked_s():
            return gap
        try:
            who = str(self._describe() or "") if self._describe is not None else ""
        except Exception:  # noqa: BLE001
            who = ""
        self.blocked_for = max(self.blocked_for, gap)
        self.blocked_by = who or self.blocked_by


        log_warning(f"Main thread blocked for {gap:.1f}s"
                    + (f" in {held_in}" if held_in else "")
                    + (f" during {who}. QGIS answered nothing for that long; the next tool call of "
                       "this run is refused." if who
                       else " with no tool call in flight. QGIS answered nothing for that long; "
                            "nothing is refused."))
        if self._on_blocked is not None:
            try:
                self._on_blocked(gap, who)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Watchdog report failed: {exc}")
        return gap

    def _run_tick_hooks(self, now: float) -> None:
        timer = self._timer
        if timer is not None:


            try:
                interval = int(self.tick_s() * 1000)
                if timer.interval() != interval:
                    timer.setInterval(interval)
            except Exception:  # nosec B110
                pass
        if self._on_tick is not None:
            try:
                self._on_tick(now)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Watchdog tick failed: {exc}")


    def is_blocked(self) -> bool:
        return self.blocked_for > 0.0

    def clear(self) -> None:

        self.blocked_for = 0.0
        self.blocked_by = ""
        self._sleep_seen_for = None
        self._reset_baseline()
