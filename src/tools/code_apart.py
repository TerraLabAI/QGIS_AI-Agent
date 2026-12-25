# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import threading

from qgis.core import QgsFeedback
from qgis.PyQt.QtCore import QTimer

from ..core import background
from . import code_processing



_QUICK_S = 0.2
_POLL_MS = 50


class Work:


    def __init__(self, call, args=(), kwargs=None):
        self.call = (call, args, kwargs or {})
        self.stop = threading.Event()
        self.over = threading.Event()
        self.share = 0.0
        self.result = None
        self.raised: BaseException | None = None

    def cancel(self) -> None:
        self.stop.set()

    def run(self) -> None:
        (call, args, kwargs), self.call = self.call, None
        try:
            self.result = call(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.raised = exc.with_traceback(None)
        finally:
            self.over.set()

    def answer(self):

        raised, self.raised = self.raised, None
        if raised is not None:
            try:
                raise raised
            finally:
                raised = None
        result, self.result = self.result, None
        return result


def wait_for(work: Work, name: str, context) -> None:

    feedback = QgsFeedback()
    wait = code_processing.Wait(work, context.run_id, context.stop)
    timer = QTimer()
    timer.setInterval(_POLL_MS)

    def look() -> None:
        feedback.setProgress(100.0 * work.share)
        if work.over.is_set():
            wait.finished(True, {})

    def start() -> None:
        background.start_kept_thread(work.run, name="ai-agent-code-apart")
        if work.over.wait(_QUICK_S):
            wait.finished(True, {})
        else:
            timer.start()

    timer.timeout.connect(look)
    try:
        code_processing.wait_under_window(wait, name, feedback, start)
    finally:
        timer.stop()
