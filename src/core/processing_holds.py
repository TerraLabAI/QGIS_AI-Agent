# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import sys

from qgis.core import QgsApplication, QgsFeedback, QgsProcessingAlgRunnerTask, QgsProcessingContext, QgsTask
from qgis.PyQt.QtCore import QTimer

from .qt_compat import disconnect_quietly, enum_member

_HELD: dict = {}
_ENDED = ("Complete", "Terminated")
_INSTALLED: list = []


def _on_added(task_id) -> None:
    try:
        frame = sys._getframe(1)
        if isinstance(QgsApplication.taskManager().task(task_id), QgsProcessingAlgRunnerTask):
            names = frame.f_locals
            _HELD[task_id] = [names.get("self")] + [
                value for value in names.values() if isinstance(value, (QgsProcessingContext, QgsFeedback))]
    except Exception:  # noqa: BLE001
        return


def _on_status(task_id, status) -> None:
    if task_id in _HELD and QgsTask.TaskStatus(status) in [enum_member(QgsTask, "TaskStatus", end) for end in _ENDED]:

        QTimer.singleShot(0, lambda: _release(task_id))


def _release(task_id) -> None:
    _HELD.pop(task_id, None)
    if not _HELD and not _INSTALLED:
        disconnect_quietly(QgsApplication.taskManager(), "statusChanged", _on_status)


def install() -> None:
    if not _INSTALLED:
        manager = QgsApplication.taskManager()
        manager.taskAdded.connect(_on_added)
        manager.statusChanged.connect(_on_status)
        _INSTALLED.append(True)


def shutdown() -> None:

    if _INSTALLED:
        _INSTALLED.clear()
        manager = QgsApplication.taskManager()
        disconnect_quietly(manager, "taskAdded", _on_added)
        if not _HELD:
            disconnect_quietly(manager, "statusChanged", _on_status)
