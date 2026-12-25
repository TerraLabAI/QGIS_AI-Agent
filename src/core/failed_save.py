# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

from qgis.core import QgsFeatureRequest, QgsProject, QgsVectorLayerUndoCommandDeleteFeature

from .layer_watch import LayerWatch
from .logger import log_warning


class _Watch(LayerWatch):
    SIGNALS = {"committedAttributesAdded": "saved", "committedAttributesDeleted": "saved",
               "editingStarted": "settled", "afterCommitChanges": "settled",
               "beforeRollBack": "giving_up"}

    def __init__(self):
        super().__init__()
        self._emptied: set[str] = set()

    def settled(self) -> None:
        self._emptied.discard(self.sender().id())

    def saved(self, layer_id, _fields) -> None:
        try:
            layer = QgsProject.instance().mapLayer(layer_id)
            if layer is not None:
                layer.undoStack().clear()
                self._emptied.add(layer_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Undo history kept after a field was saved: {type(exc).__name__}: {exc}")

    def giving_up(self) -> None:


        layer = self.sender()
        if layer.id() not in self._emptied:
            return
        self._emptied.discard(layer.id())
        try:
            layer.undoStack().setIndex(0)
            self._take_back(layer, layer.editBuffer())
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Refused edits not taken back: {type(exc).__name__}: {exc}")
        finally:
            layer.undoStack().clear()

    @staticmethod
    def _take_back(layer, pending) -> None:


        added, deleted = list(pending.addedFeatures()), list(pending.deletedFeatureIds())
        values, shapes = pending.changedAttributeValues(), pending.changedGeometries()
        touched = QgsFeatureRequest().setFilterFids(list({*values, *shapes}))
        kept = {row.id(): row for row in layer.dataProvider().getFeatures(touched)} if values or shapes else {}
        cells = [(row, field, kept[row].attribute(field)) for row in values if row in kept
                 for field in values[row] if field < len(kept[row].attributes())]
        moved = [(row, kept[row].geometry()) for row in shapes if row in kept]
        layer.blockSignals(True)
        try:
            for row in deleted:
                QgsVectorLayerUndoCommandDeleteFeature(pending, row).undo()
            layer.deleteFeatures(added)
            for cell in cells:
                layer.changeAttributeValue(*cell)
            for row, shape in moved:
                layer.changeGeometry(row, shape, True)
        finally:
            layer.blockSignals(False)
        for row in added:
            layer.featureDeleted.emit(row)
        if added:
            layer.featuresDeleted.emit(added)
        for row in deleted:
            layer.featureAdded.emit(row)
        for cell in cells:
            layer.attributeValueChanged.emit(*cell)
        for row, shape in moved:
            layer.geometryChanged.emit(row, shape)


_watch: _Watch | None = None


def install() -> None:
    global _watch
    if _watch is None:
        _watch = _Watch().start()


def shutdown() -> None:
    global _watch
    if _watch is not None:
        _watch.stop()
        _watch = None
