# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

import uuid

from qgis.core import QgsFeedback, QgsVectorFileWriter, QgsVectorFileWriterTask, QgsVectorLayer
from qgis.PyQt.QtCore import QCoreApplication

from ..core.layer_order import is_remote_vector, source_gone
from ..core.layer_release import PROCESSING_TASKS, let_go, on_proc_terminated, watch_removals
from ..core.qt_compat import enum_member
from ..core.snapshot_features import expression_fields, filtered_in_memory
from ..core.task_start import add_task
from . import code_clock, code_processing
from .code_tripwire import AS_WRITTEN

_FEW_ROWS = 1000


def tr(text: str) -> str:
    return QCoreApplication.translate("CodeVectorWrite", text)


def written_apart(*args, **kwargs):

    context = code_processing.call_context()
    if context is None or kwargs or len(args) != 4 or code_clock.clock_ran_out():
        return AS_WRITTEN
    layer, path, transforms, options = args
    if not isinstance(path, str) or not _task_reads(layer) or not _plain(options):
        return AS_WRITTEN
    if not transforms == layer.transformContext():  # noqa: SIM201
        return AS_WRITTEN
    rows = layer.selectedFeatureCount() if options.onlySelectedFeatures else layer.featureCount()
    if 0 <= rows < _FEW_ROWS:
        return AS_WRITTEN
    return _written_by_task(layer, path, options, context)


def _task_reads(layer) -> bool:
    return (isinstance(layer, QgsVectorLayer) and layer.isValid() and not is_remote_vector(layer)
            and not source_gone(layer) and not layer.vectorJoins() and not filtered_in_memory(layer)
            and not expression_fields(layer.fields()))


def _plain(options) -> bool:
    return (isinstance(options, QgsVectorFileWriter.SaveVectorOptions)
            and options.fieldValueConverter is None and options.feedback is None
            and getattr(options, "sourceDatabaseProviderConnection", None) is None
            and options.symbologyExport == type(options)().symbologyExport)


def _written_by_task(layer, path: str, options, context):
    task = QgsVectorFileWriterTask(layer, path, options)
    wait = code_processing.Wait(task, context.run_id, context.stop)
    feedback = QgsFeedback()
    said: list = []
    task.progressChanged.connect(feedback.setProgress)
    task.completed.connect(lambda name, table: (said.append((0, "", name, table)), wait.finished(True, {})))
    task.errorOccurred.connect(lambda code, text: (said.append((code, text, "", "")), wait.finished(False, {})))
    task.taskTerminated.connect(lambda: wait.finished(False, {}))

    key = "code-" + uuid.uuid4().hex[:12]
    entry = {"status": "running", "algorithm": "vector file write", "task": task, "parameters": {"INPUT": layer}}

    def start() -> None:
        PROCESSING_TASKS[key] = entry
        watch_removals()
        if add_task(task) == 0:
            wait.finished(False, {})

    def settle() -> None:
        PROCESSING_TASKS.pop(key, None)
        if wait.done:
            on_proc_terminated(key)
        let_go(entry)

    code_processing.wait_under_window(wait, tr("the layer export"), feedback, start, settle)
    code, text, name, table = said[0] if said else (
        enum_member(QgsVectorFileWriter, "WriterError", "Canceled"), "", "", "")
    return QgsVectorFileWriter.WriterError(int(getattr(code, "value", code))), text, name, table
