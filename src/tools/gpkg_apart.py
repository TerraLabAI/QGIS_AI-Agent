# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import os
import threading
import uuid

from qgis.core import QgsProject, QgsVectorFileWriter, QgsVectorFileWriterTask, QgsVectorLayer

from ..core import net, policy
from ..core.background import (
    MainThreadBusy,
    heartbeat,
    run_cleanup_on_main_thread,
    run_on_main_thread,
    still_awaited,
)
from ..core.host_platform import remove_tree
from ..core.layer_order import is_remote_vector, source_gone
from ..core.layer_release import PROCESSING_TASKS, let_go, watch_removals
from ..core.snapshot_features import expression_fields, filtered_in_memory
from ..core.task_start import add_task


_FEW_ROWS = 2000
_LOOK_EVERY_S = 0.1

_STOP_GRACE_S = 30.0


def writes_apart(layer) -> bool:



    return (isinstance(layer, QgsVectorLayer) and layer.isValid() and not layer.isEditable()
            and not is_remote_vector(layer) and not source_gone(layer) and not layer.vectorJoins()
            and not filtered_in_memory(layer) and not expression_fields(layer.fields())
            and not 0 <= layer.featureCount() < _FEW_ROWS)


class Watched:


    def __init__(self, layer):
        self._id, self._source, self._count = layer.id(), layer.source(), layer.featureCount()
        self._edited = False
        layer.editingStarted.connect(self._mark)

    def _mark(self) -> None:
        self._edited = True

    def same(self) -> bool:
        layer = QgsProject.instance().mapLayer(self._id)
        return (layer is not None and not self._edited and layer.source() == self._source
                and layer.featureCount() == self._count)


def write(layer_id: str, gpkg_path: str, table: str) -> str:

    from .persist_tools import _place_new_gpkg

    folder = policy.create_managed_temp_dir("gpkgsave")
    try:
        stage = os.path.join(folder, "layer.gpkg")
        why = _staged(layer_id, stage, table)
        if why or _place_new_gpkg(stage, gpkg_path):
            return why
        return _copied(stage, gpkg_path, table)
    finally:
        remove_tree(folder)


def _staged(layer_id: str, stage: str, table: str) -> str:
    over = threading.Event()
    said: list[str] = []
    key = "gpkg-" + uuid.uuid4().hex[:12]
    entry: dict = {"status": "running", "algorithm": "layer save", "parameters": {}}

    def settle(why: str) -> None:
        if over.is_set():
            return
        said.append(why)
        PROCESSING_TASKS.pop(key, None)
        let_go(entry)
        over.set()

    def start() -> str:
        layer = QgsProject.instance().mapLayer(layer_id)
        if layer is None:
            return "the layer left the project"
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = table
        options.fileEncoding = "UTF-8"
        task = QgsVectorFileWriterTask(layer, stage, options)
        task.completed.connect(lambda *_: settle(""))
        task.errorOccurred.connect(lambda _code, text: settle(text or "the write stopped"))
        task.taskTerminated.connect(lambda: settle("the write was stopped"))
        if not still_awaited(changes_project=False):
            return "the call was stopped"

        entry.update(task=task, parameters={"INPUT": layer})
        PROCESSING_TASKS[key] = entry
        watch_removals()
        if add_task(task) == 0:
            settle("QGIS did not start the write")
        return ""

    def cancel() -> None:
        task = entry.get("task")
        if task is not None:
            task.cancel()

    why = run_on_main_thread(start, timeout=60)
    if why:
        return why
    stopped = net.current_cancel_check()
    while not over.wait(_LOOK_EVERY_S):
        heartbeat()
        if stopped is not None and stopped():
            try:
                run_cleanup_on_main_thread(cancel)
            except MainThreadBusy:
                pass
            over.wait(_STOP_GRACE_S)
            raise InterruptedError("The layer save was stopped")
    return said[0]


def _copied(stage: str, gpkg_path: str, table: str) -> str:
    from osgeo import gdal

    from .persist_tools import _COPY_GROUP, _written_count

    gdal.UseExceptions()
    there = _written_count(gpkg_path, table) >= 0
    try:
        options = gdal.VectorTranslateOptions(accessMode="overwrite" if there else "update", layers=[table],
                                              options=["-gt", str(_COPY_GROUP)])
        copied = gdal.VectorTranslate(gpkg_path, stage, options=options)
        if copied is None:
            return "GDAL wrote nothing"
        copied = None
    except RuntimeError as exc:
        return str(exc)[:300]
    wrote, wanted = _written_count(gpkg_path, table), _written_count(stage, table)
    return "" if wrote == wanted else f"the table holds {max(wrote, 0)} of {wanted} features"
