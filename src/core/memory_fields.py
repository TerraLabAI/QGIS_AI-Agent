# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

from qgis.core import QgsFeatureRequest, QgsProject, QgsVectorLayer

from .layer_watch import LayerWatch
from .logger import log_warning
from .qt_compat import enum_member


MOST_VALUES = 50_000


def first_wrong(layer) -> int:

    if not isinstance(layer, QgsVectorLayer) or layer.providerType() != "memory" or not layer.isValid():
        return -1
    fields = layer.dataProvider().fields()
    return next((at for at in range(fields.count()) if fields.fieldOriginIndex(at) != at), -1)


def put_in_step(layer, most: int | None = None, update: bool = True) -> bool:



    start = first_wrong(layer)
    if start < 0:
        return True
    provider = layer.dataProvider()
    fields = [provider.fields().at(at) for at in range(start, provider.fields().count())]
    if most is not None and provider.featureCount() * len(fields) > most:
        return False
    if not all(provider.supportedType(field) for field in fields):
        return False
    request = QgsFeatureRequest().setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    values = {row.id(): dict(enumerate(row.attributes()[start:], start)) for row in provider.getFeatures(request)}
    provider.deleteAttributes(list(range(start, start + len(fields))))
    provider.addAttributes(fields)
    provider.changeAttributeValues(values)
    if update:
        layer.updateFields()
    return True


class _Watch(LayerWatch):



    SIGNALS = {"beforeEditingStarted": "before_editing", "committedAttributesDeleted": "deleted"}

    def watches(self, layer) -> bool:
        return layer.providerType() == "memory"

    def before_editing(self) -> None:
        self._repair(self.sender(), True)

    def deleted(self, layer_id, _attributes) -> None:

        self._repair(QgsProject.instance().mapLayer(layer_id), False)

    @staticmethod
    def _repair(layer, update: bool) -> None:
        try:
            if not put_in_step(layer, MOST_VALUES, update):
                log_warning("Scratch layer fields not renumbered after one was deleted (too large, or an odd type): "
                            "save it to a file before deleting another field.")
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Scratch layer fields not renumbered: {type(exc).__name__}: {exc}")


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
