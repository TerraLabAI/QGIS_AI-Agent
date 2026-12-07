# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






















from __future__ import annotations

import os
import queue
import tempfile
import threading
import time
from typing import Callable

from .host_platform import remove_quietly, retry_file_op
from .logger import log_warning
from .qt_compat import one_shot

DEFAULT_DELAY_MS = 150


def _qt_app():
    try:
        from qgis.PyQt.QtCore import QCoreApplication

        return QCoreApplication.instance()
    except Exception:  # noqa: BLE001
        return None


def write_atomic(path: str, text: str | list[str], written=None, sync: bool = True) -> None:















    fd, tmp = tempfile.mkstemp(prefix=".agent-", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:

        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as fh:
            if isinstance(text, str):
                fh.write(text)
            else:
                fh.writelines(text)
            fh.flush()
            if sync:
                os.fsync(fh.fileno())
        stat = os.stat(tmp) if written is not None else None
        retry_file_op(os.replace, tmp, path)
        if stat is not None:
            written(path, (stat.st_mtime_ns, stat.st_size))
    finally:

        remove_quietly(tmp)


_DRAIN_TIMEOUT_S = 2.0


class WriteBehind:


    def __init__(self, delay_ms: int = DEFAULT_DELAY_MS, name: str = "ai-agent-writeback"):


        self.on_write = None
        self._delay_ms = int(delay_ms)
        self._name = name
        self._pending: dict[str, Callable[[], str | None]] = {}
        self._jobs: list[Callable[[], None]] = []
        self._queue: queue.Queue = queue.Queue()


        self._queued_writes: dict[str, list] = {}
        self._thread: threading.Thread | None = None
        self._timer = None
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._closed = False


    def schedule(self, path: str, produce: Callable[[], str | None]) -> None:


        if self._closed:
            self._write_now(path, produce)
            return
        self._pending[path] = produce
        if not self._arm():
            self.flush()

    def schedule_job(self, job: Callable[[], None]) -> None:


        if self._closed:
            self._safe(job)
            return
        if job not in self._jobs:
            self._jobs.append(job)
        if not self._arm():
            self.flush()

    def _arm(self) -> bool:

        if self._timer is None:
            app = _qt_app()
            if app is None:
                return False
            try:
                timer = one_shot(None, self.flush, self._delay_ms)
            except Exception:  # noqa: BLE001
                return False
            self._timer = timer
        try:
            self._timer.start()
        except RuntimeError:

            self._timer = None
            return False
        return True


    def flush(self, wait: bool = False) -> None:


        pending, self._pending = self._pending, {}
        jobs, self._jobs = self._jobs, []
        if self._timer is not None:
            try:
                self._timer.stop()
            except RuntimeError:
                self._timer = None
        for path, produce in pending.items():
            try:
                text = produce()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"State file not serialised ({os.path.basename(path)}): {exc}")
                continue
            if text is None:
                continue
            self._submit(path, text)
        for job in jobs:
            self._submit_job(job)
        if wait:
            self._drain()

    def _submit(self, path: str, text: str) -> None:
        if not self._start_thread():
            self._safe(lambda: write_atomic(path, text, self.on_write), path)
            return
        with self._lock:
            item = self._queued_writes.get(path)
            if item is not None:
                item[1] = text
                return
            item = [path, text]
            self._queued_writes[path] = item
            self._queue.put(item)

    def _submit_job(self, job: Callable[[], None]) -> None:
        if not self._start_thread():
            self._safe(job)
            return
        with self._lock:


            self._queued_writes.clear()
            self._queue.put((None, job))

    def _write_now(self, path: str, produce: Callable[[], str | None]) -> None:
        try:
            text = produce()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"State file not serialised ({os.path.basename(path)}): {exc}")
            return
        if text is not None:
            self._write(path, text)

    @staticmethod
    def _safe(job: Callable[[], None], path: str = "") -> None:
        try:
            job()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"State file not written{' (' + os.path.basename(path) + ')' if path else ''}: {exc}")


    def _start_thread(self) -> bool:
        with self._lock:
            if self._thread is not None:
                return True
            if _qt_app() is None:
                return False
            thread = threading.Thread(target=self._loop, name=self._name, daemon=True)
            try:
                thread.start()
            except RuntimeError:
                return False
            self._thread = thread
            return True

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                with self._lock:
                    path, payload = item
                    if path is not None and self._queued_writes.get(path) is item:
                        self._queued_writes.pop(path)
                if path is None:
                    self._safe(payload)
                else:
                    self._write(path, payload)
            finally:
                self._queue.task_done()

    def _write(self, path: str, text: str) -> None:
        def run() -> None:
            with self._io_lock:
                write_atomic(path, text, self.on_write)

        self._safe(run, path)

    def _drain(self) -> bool:









        thread = self._thread
        if thread is None:
            return True
        deadline = time.monotonic() + _DRAIN_TIMEOUT_S


        done = self._queue.all_tasks_done
        with done:
            while self._queue.unfinished_tasks:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                done.wait(left)
        if self._queue.unfinished_tasks:
            log_warning("State files still being written at unload; QGIS is not kept waiting for them.")
            return False
        return True

    def close(self) -> None:

        if self._closed:
            return
        self.flush(wait=False)
        drained = self._drain()
        self._closed = True
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is not None:
            self._queue.put(None)
            if drained:
                thread.join(timeout=2.0)
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except RuntimeError:
                pass

    @property
    def pending(self) -> int:
        return len(self._pending) + len(self._jobs)

    def delete(self, path: str) -> None:

        self._pending.pop(path, None)

        def remove():
            try:
                retry_file_op(os.remove, path)
            except FileNotFoundError:
                pass

        if self._closed:
            self._safe(remove, path)
        else:
            self._submit_job(remove)
