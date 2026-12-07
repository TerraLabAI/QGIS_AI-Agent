# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

from itertools import chain, islice

from qgis.core import (
    QgsCoordinateTransform,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsGeometry,
    QgsMapLayer,
    QgsProcessingFeatureSourceDefinition,
    QgsProcessingUtils,
    QgsProject,
    QgsSpatialIndex,
    QgsTask,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import pyqtSignal

from ..core.qt_compat import enum_member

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
    from ..core import layer_order
    if (not target.isValid() or layer_order.source_gone(target)
            or not overlay.isValid() or layer_order.source_gone(overlay)):
        return None
    overlay_request = QgsFeatureRequest()
    overlay_request.setDestinationCrs(target.crs(), context.transformContext())
    selected_only = isinstance(overlay_value, QgsProcessingFeatureSourceDefinition) and \
        overlay_value.selectedFeaturesOnly
    selected_ids = set(overlay.selectedFeatureIds()) if selected_only else None
    source_def = overlay_value if isinstance(overlay_value, QgsProcessingFeatureSourceDefinition) else None
    expression = getattr(source_def, "filterExpression", "")
    limit = source_def.featureLimit if source_def is not None else -1


    worker_ids = selected_ids if expression else None
    if worker_ids is None:
        if selected_ids is not None:
            overlay_request.setFilterFids(selected_ids)
        overlay_request.setLimit(limit)
    if expression:
        overlay_request.setFilterExpression(expression)
        overlay_request.setExpressionContext(
            QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(overlay)))
    else:
        overlay_request.setNoAttributes()
    overlay_count = (len(selected_ids) if selected_ids is not None
                     else (-1 if layer_order.is_remote_vector(overlay) else overlay.featureCount()))
    if limit >= 0 and overlay_count >= 0:
        overlay_count = min(overlay_count, limit)
    overlay_extent = None
    if not selected_only and not expression and not layer_order.is_remote_vector(overlay):
        try:
            raw_ext = overlay.extent()
            if raw_ext is not None and not raw_ext.isEmpty() and raw_ext.isFinite():
                if overlay.crs() != target.crs():
                    xform = QgsCoordinateTransform(overlay.crs(), target.crs(), context.transformContext())
                    raw_ext = xform.transformBoundingBox(raw_ext)
                if raw_ext is not None and not raw_ext.isEmpty() and raw_ext.isFinite():
                    overlay_extent = raw_ext
        except Exception:  # noqa: BLE001
            overlay_extent = None
    from .layer_lookup import safe_feature_source
    target_src, target_err = safe_feature_source(target)
    overlay_src, overlay_err = safe_feature_source(overlay)
    if target_err or overlay_err:
        return None
    return {
        "layer_id": target.id(),
        "target": target_src,
        "overlay": overlay_src,
        "overlay_count": overlay_count,
        "overlay_extent": overlay_extent,
        "overlay_request": overlay_request,
        "overlay_ids": worker_ids,
        "overlay_limit": limit if worker_ids is not None else -1,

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
        from ..core.qt_compat import enum_member
        super().__init__(f"Selecting by location in {job['layer_id']}", enum_member(QgsTask, "Flag", "CanCancel"))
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



    _INDEX_MAX_FEATURES = 100_000

    def _build_target_index(self) -> QgsSpatialIndex | None:

        job = self._job
        request = self._target_request(job.get("overlay_extent"))
        request.setNoAttributes()
        flag = enum_member(QgsSpatialIndex, "Flag", "FlagStoreFeatureGeometries")
        index = QgsSpatialIndex(flag)
        count = 0
        for target in job["target"].getFeatures(request):
            if count & 1023 == 0 and self.isCanceled():
                return None
            if not target.hasGeometry():
                continue
            count += 1
            if count > self._INDEX_MAX_FEATURES:
                return None
            index.addFeature(target)
        return index

    def _match_overlay_indexed(self, geometry, index: QgsSpatialIndex, tests: list[str],
                               disjoint: bool, matched: set, touched: set) -> bool:
        cand_ids = index.intersects(geometry.boundingBox())
        if not cand_ids:
            return True
        if not disjoint:
            cand_ids = [fid for fid in cand_ids if fid not in matched]
            if not cand_ids:
                return True
        engine = QgsGeometry.createGeometryEngine(geometry.constGet())
        engine.prepareGeometry()
        test_fns = [getattr(engine, test) for test in tests]
        for fid in cand_ids:
            if self.isCanceled():
                return False
            other_geom = index.geometry(fid)
            if other_geom is None or other_geom.isEmpty():
                continue
            other = other_geom.constGet()
            if other is None:
                continue
            if disjoint and fid not in touched and engine.intersects(other):
                touched.add(fid)
            if fid not in matched and any(fn(other) for fn in test_fns):
                matched.add(fid)
        return True

    def _match_overlay_stream(self, geometry, tests: list[str],
                              disjoint: bool, matched: set, touched: set) -> bool:
        engine = QgsGeometry.createGeometryEngine(geometry.constGet())
        engine.prepareGeometry()
        test_fns = [getattr(engine, test) for test in tests]
        request = self._target_request(geometry.boundingBox())
        request.setNoAttributes()
        for target in self._job["target"].getFeatures(request):
            if self.isCanceled():
                return False
            fid = target.id()
            if fid in matched and not disjoint:
                continue
            other_geom = target.geometry()
            other = other_geom.constGet()
            if other is None:
                continue
            if disjoint and fid not in touched and engine.intersects(other):
                touched.add(fid)
            if fid not in matched and any(fn(other) for fn in test_fns):
                matched.add(fid)
        return True

    def _overlay_features(self):
        job = self._job
        ids = job["overlay_ids"]
        for feature in job["overlay"].getFeatures(job["overlay_request"]):
            if self.isCanceled():
                return
            if ids is None or feature.id() in ids:
                yield feature

    def run(self) -> bool:
        job = self._job
        predicates = job["predicates"]
        disjoint = _DISJOINT in predicates
        tests = [_TESTS[p] for p in predicates if p != _DISJOINT]
        matched: set = set()
        touched: set = set()
        overlay_total = max(1, job["overlay_count"])
        try:
            overlay_iter = self._overlay_features()
            if job["overlay_limit"] >= 0:
                overlay_iter = islice(overlay_iter, job["overlay_limit"])


            head: list[QgsGeometry] = []
            for feature in overlay_iter:
                if self.isCanceled():
                    return False
                geom = feature.geometry()
                if not geom.isEmpty():
                    head.append(geom)
                    if len(head) == 2:
                        break
            target_index = self._build_target_index() if len(head) >= 2 else None
            if self.isCanceled():
                return False

            for index, geometry in enumerate(chain(head, (feature.geometry() for feature in overlay_iter))):
                if self.isCanceled():
                    return False
                if geometry.isEmpty():
                    continue
                if target_index is not None:
                    ok = self._match_overlay_indexed(geometry, target_index, tests, disjoint, matched, touched)
                else:
                    ok = self._match_overlay_stream(geometry, tests, disjoint, matched, touched)
                if not ok:
                    return False
                self.setProgress(min(99.0, 100.0 * (index + 1) / overlay_total))
            if disjoint:
                request = self._target_request()
                request.setFlags(request.flags() | enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
                request.setNoAttributes()
                for feature in job["target"].getFeatures(request):
                    if self.isCanceled():
                        return False
                    fid = feature.id()
                    if fid not in touched:
                        matched.add(fid)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            return False
        self._ids = matched
        return True

    def finished(self, ok: bool) -> None:
        if self.isCanceled():
            return
        layer = QgsProject.instance().mapLayer(self._job["layer_id"])
        if not ok or self._ids is None or not isinstance(layer, QgsVectorLayer):
            if self.error:
                self._feedback.reportError(self.error)
            self.executed.emit(False, {})
            return
        layer.selectByIds(list(self._ids), _behavior(self._job["method"]))
        self.executed.emit(True, {"OUTPUT": layer.id()})
