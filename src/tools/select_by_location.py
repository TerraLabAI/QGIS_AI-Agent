# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

from qgis.core import (
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsGeometry,
    QgsMapLayer,
    QgsProcessingFeatureSourceDefinition,
    QgsProcessingUtils,
    QgsProject,
    QgsTask,
    QgsVectorLayer,
    QgsVectorLayerFeatureSource,
)
from qgis.PyQt.QtCore import pyqtSignal

ALGORITHM = "native:selectbylocation"
_INTERSECTS, _CONTAINS, _DISJOINT, _EQUALS, _TOUCHES, _OVERLAPS, _WITHIN, _CROSSES = range(8)


_TESTS = {
    _INTERSECTS: "intersects", _CONTAINS: "within", _EQUALS: "isEqual", _TOUCHES: "touches",
    _OVERLAPS: "overlaps", _WITHIN: "contains", _CROSSES: "crosses",
}


def _layer(value, context):
    if isinstance(value, QgsProcessingFeatureSourceDefinition):
        value = value.source.staticValue()
    if isinstance(value, QgsMapLayer):
        return value
    if isinstance(value, str) and value:
        return QgsProcessingUtils.mapLayerFromString(value, context)
    return None


def _in_project(layer) -> bool:
    return isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial() and \
        QgsProject.instance().mapLayer(layer.id()) is layer


def _predicates(value) -> list[int] | None:
    items = value if isinstance(value, (list, tuple)) else [value]
    try:
        found = sorted({int(item) for item in items})
    except (TypeError, ValueError):
        return None
    return found if found and all(p in range(8) for p in found) else None


def plan(parameters: dict, context) -> dict | None:


    target = _layer(parameters.get("INPUT"), context)
    overlay_value = parameters.get("INTERSECT")
    overlay = _layer(overlay_value, context)
    predicates = _predicates(parameters.get("PREDICATE", 0))
    try:
        method = int(parameters.get("METHOD", 0) or 0)
    except (TypeError, ValueError):
        return None
    if not (_in_project(target) and _in_project(overlay)) or predicates is None or method not in range(4):
        return None
    overlay_request = QgsFeatureRequest()
    overlay_request.setDestinationCrs(target.crs(), context.transformContext())
    selected_only = isinstance(overlay_value, QgsProcessingFeatureSourceDefinition) and \
        overlay_value.selectedFeaturesOnly
    if selected_only:
        overlay_request.setFilterFids(overlay.selectedFeatureIds())
    expression = getattr(overlay_value, "filterExpression", "") if isinstance(
        overlay_value, QgsProcessingFeatureSourceDefinition) else ""
    if expression:
        overlay_request.setFilterExpression(expression)
        overlay_request.setExpressionContext(
            QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(overlay)))
    return {
        "layer_id": target.id(),
        "target": QgsVectorLayerFeatureSource(target),
        "overlay": QgsVectorLayerFeatureSource(overlay),
        "overlay_count": len(overlay.selectedFeatureIds()) if selected_only else overlay.featureCount(),
        "overlay_request": overlay_request,

        "target_ids": set(target.selectedFeatureIds()) if method == 2 else None,
        "predicates": predicates,
        "method": method,
    }


def _behavior(method: int):
    names = ("SetSelection", "AddToSelection", "IntersectSelection", "RemoveFromSelection")
    try:
        from qgis.core import Qgis

        return getattr(Qgis.SelectBehavior, names[method])
    except AttributeError:
        return getattr(QgsVectorLayer, names[method])


class SelectTask(QgsTask):



    executed = pyqtSignal(bool, dict)

    def __init__(self, job: dict, feedback):
        super().__init__(f"Selecting by location in {job['layer_id']}", QgsTask.Flag.CanCancel)
        self._job = job
        self._feedback = feedback
        self._ids: set | None = None
        self.error = ""

    def _target_request(self, rect=None):
        request = QgsFeatureRequest()
        if rect is not None:
            request.setFilterRect(rect)
        ids = self._job["target_ids"]
        if ids is not None:
            request.setFilterFids(list(ids))
        return request

    def run(self) -> bool:
        job = self._job
        predicates = job["predicates"]
        disjoint = _DISJOINT in predicates
        tests = [_TESTS[p] for p in predicates if p != _DISJOINT]
        matched: set = set()
        touched: set = set()
        overlay_total = max(1, job["overlay_count"])
        try:
            for index, feature in enumerate(job["overlay"].getFeatures(job["overlay_request"])):
                if self.isCanceled():
                    return False
                geometry = feature.geometry()
                if geometry.isEmpty():
                    continue
                engine = QgsGeometry.createGeometryEngine(geometry.constGet())
                engine.prepareGeometry()
                request = self._target_request(geometry.boundingBox())
                request.setNoAttributes()
                for target in job["target"].getFeatures(request):
                    if self.isCanceled():
                        return False
                    fid = target.id()
                    if fid in matched and not disjoint:
                        continue
                    other = target.geometry().constGet()
                    if other is None:
                        continue
                    if disjoint and engine.intersects(other):
                        touched.add(fid)
                    if fid not in matched and any(getattr(engine, test)(other) for test in tests):
                        matched.add(fid)
                self.setProgress(min(99.0, 100.0 * (index + 1) / overlay_total))
            if disjoint:
                request = self._target_request()
                request.setNoAttributes()
                request.setFlags(QgsFeatureRequest.Flag.NoGeometry)
                matched |= {f.id() for f in job["target"].getFeatures(request) if f.id() not in touched}
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            return False
        self._ids = matched
        return True

    def finished(self, ok: bool) -> None:
        layer = QgsProject.instance().mapLayer(self._job["layer_id"])
        if not ok or self._ids is None or not isinstance(layer, QgsVectorLayer):
            if not self.isCanceled():
                if self.error:
                    self._feedback.reportError(self.error)
                self.executed.emit(False, {})
            return
        layer.selectByIds(list(self._ids), _behavior(self._job["method"]))
        self.executed.emit(True, {"OUTPUT": layer.id()})
