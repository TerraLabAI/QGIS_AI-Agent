# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import contextlib
import time

from qgis.core import QgsApplication, QgsTask
from qgis.PyQt.QtCore import QThreadPool

from .qt_compat import enum_member


_START_S = 0.05


def add_task(task) -> int:

    manager = QgsApplication.taskManager()
    queued = manager.addTask(task)
    if queued:
        _seen_started(manager, task)
    return queued


def _seen_started(manager, task) -> None:
    waiting = enum_member(QgsTask, "TaskStatus", "Queued")

    pool = manager.threadPool() if hasattr(manager, "threadPool") else QThreadPool.globalInstance()
    end = time.monotonic() + _START_S
    with contextlib.suppress(RuntimeError, AttributeError, TypeError):
        while task.status() == waiting and time.monotonic() < end:
            if pool.activeThreadCount() >= pool.maxThreadCount():
                return
            time.sleep(0)


def start_after(first, task, submit) -> None:


    waiting = enum_member(QgsTask, "TaskStatus", "Queued")
    settled = []

    def settle(completed: bool) -> None:
        if settled:
            return
        settled.append(completed)
        if not completed:
            task.cancel()
        elif task.status() == waiting:
            submit()

    first.taskCompleted.connect(lambda: settle(True))
    first.taskTerminated.connect(lambda: settle(False))
    if first.status() == enum_member(QgsTask, "TaskStatus", "Complete"):
        settle(True)
    elif first.status() == enum_member(QgsTask, "TaskStatus", "Terminated"):
        settle(False)
