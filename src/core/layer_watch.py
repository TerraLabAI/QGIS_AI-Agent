# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject

from .qt_compat import disconnect_quietly


class LayerWatch(QObject):


    SIGNALS: dict[str, str] = {}

    def watches(self, layer) -> bool:
        return True

    def start(self) -> LayerWatch:
        project = QgsProject.instance()
        self._add(project.mapLayers().values())
        project.layersAdded.connect(self._add)
        return self

    def stop(self) -> None:
        project = QgsProject.instance()
        disconnect_quietly(project, "layersAdded", self._add)
        for layer in project.mapLayers().values():
            self._leave(layer)
        self.deleteLater()

    def _add(self, layers) -> None:
        for layer in layers:
            if isinstance(layer, QgsVectorLayer) and self.watches(layer):
                self._leave(layer)
                for signal, slot in self.SIGNALS.items():
                    getattr(layer, signal).connect(getattr(self, slot))

    def _leave(self, layer) -> None:
        for signal, slot in self.SIGNALS.items():
            disconnect_quietly(layer, signal, getattr(self, slot))
