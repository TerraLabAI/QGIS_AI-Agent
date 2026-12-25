# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import os

from qgis.core import (
    Qgis,
    QgsFeatureRequest,
    QgsProcessingFeatureSourceDefinition,
    QgsProcessingModelAlgorithm,
    QgsProject,
    QgsVectorLayer,
    QgsVectorLayerJoinInfo,
)

from ..core import layer_order
from ..core.qt_compat import qt_deleted
from ..core.snapshot_features import filtered_in_memory
from .guards import file_part
from .layer_lookup import expression_fields
from .processing_guards import _INDEXED_FILES, _READ_THROUGH_MAX_BYTES, file_layer

_SCOPE_READ_BY_THE_TASK = 40400

_READ = ("source", "multilayer")
_BY_NAME = ("vector", "raster", "mesh", "pointcloud", "layer", "maplayer")

_CLONED_FIELDS = 60

_COMPUTED_ROWS = 5_000


_FILTERED_ROWS = 20_000

_VALUES_SHOWN = ("ValueMap", "ValueRelation", "RelationReference")

_NEEDS_THE_PROJECT = ("layout", "layoutitem", "maptheme")


def lend(alg, parameters: dict, context) -> tuple[dict, QgsProject | None]:



    kinds = {definition.name(): definition.type() for definition in alg.parameterDefinitions()}
    read = {key: value for key, value in parameters.items() if kinds.get(key) in _READ}
    if Qgis.QGIS_VERSION_INT < _SCOPE_READ_BY_THE_TASK and not any(
            _reads_the_user_s_project(layer) for value in read.values() for layer in _layers_of(value)):
        return parameters, None
    lender = _Lender()
    definitions = {key: value for key, value in read.items()
                   if isinstance(value, QgsProcessingFeatureSourceDefinition)}


    lent = ({key: lender.copy_of(value.source.staticValue()) for key, value in definitions.items()}
            if definitions and _stands_alone(alg, kinds) else {})
    moved = bool(lent) and all(lent.values())
    out = dict(parameters)
    for key, value in read.items():
        if key in definitions:
            if moved:
                out[key] = _definition_on(value, lent[key].id())
        elif isinstance(value, (list, tuple)):
            out[key] = [lender.copy_of(one) or one for one in value]
        else:
            out[key] = lender.copy_of(value) or value
    if not lender.copies:
        return parameters, None
    if moved:
        context.setProject(lender.project)
        out = {key: _itself(value) if kinds.get(key) in _READ + _BY_NAME else value for key, value in out.items()}
    return out, lender.project


def take_back(project: QgsProject | None) -> None:


    if project is not None and not qt_deleted(project):
        project.removeAllMapLayers()


class _Lender:
    def __init__(self):
        mine = QgsProject.instance()

        self.project = QgsProject(None, Qgis.ProjectCapabilities())
        self.project.setCrs(mine.crs())
        self.project.setEllipsoid(mine.ellipsoid())
        self.project.setTransformContext(mine.transformContext())
        self.project.setDistanceUnits(mine.distanceUnits())
        self.project.setAreaUnits(mine.areaUnits())
        self.copies: dict[str, QgsVectorLayer] = {}

    def copy_of(self, value) -> QgsVectorLayer | None:

        layer = _itself(value)
        if isinstance(layer, str):
            opened = file_layer(layer)
            if opened is None:
                return None
            self.project.addMapLayer(opened, False)
            self.copies[opened.id()] = opened
            return opened
        return self._copied(layer) if isinstance(layer, QgsVectorLayer) else None

    def _copied(self, layer: QgsVectorLayer) -> QgsVectorLayer | None:
        if layer.id() in self.copies:
            return self.copies[layer.id()]

        if (not layer.isValid() or layer.isModified() or layer_order.is_remote_vector(layer)
                or layer_order.source_gone(layer)):
            return None
        written = Qgis.QGIS_VERSION_INT < _SCOPE_READ_BY_THE_TASK and _calculated(layer)
        copy = _written_out(layer) if written else _copy(layer)
        if copy is None or not copy.isValid():
            return None
        self.project.addMapLayer(copy, False)
        self.copies[layer.id()] = copy
        if written:
            return copy
        self._copy_joins(layer, copy)
        _copy_fields(layer, copy)
        copy.selectByIds(layer.selectedFeatureIds())
        return copy

    def _copy_joins(self, layer: QgsVectorLayer, copy: QgsVectorLayer) -> None:

        for given in layer.vectorJoins():
            join = QgsVectorLayerJoinInfo(given)
            copy.removeJoin(join.joinLayerId())
            joined = join.joinLayer() and self._copied(join.joinLayer())
            if joined:
                join.setJoinLayer(joined)
            copy.addJoin(join)


def _layers_of(value) -> list:
    if isinstance(value, QgsProcessingFeatureSourceDefinition):
        value = value.source.staticValue()
    return [one for one in map(_itself, value if isinstance(value, (list, tuple)) else (value,))
            if isinstance(one, QgsVectorLayer)]


def _calculated(layer: QgsVectorLayer) -> bool:

    return bool(expression_fields(layer.fields())) or any(
        join.joinLayer() is not None and expression_fields(join.joinLayer().fields()) for join in layer.vectorJoins())


def _reads_the_user_s_project(layer: QgsVectorLayer) -> bool:
    return _calculated(layer) or filtered_in_memory(layer) or any(
        join.joinLayer() is not None and filtered_in_memory(join.joinLayer()) for join in layer.vectorJoins())


def _written_out(layer: QgsVectorLayer) -> QgsVectorLayer | None:


    if not 0 <= layer.featureCount() <= _COMPUTED_ROWS:
        return None
    chosen = layer.selectedFeatureIds()
    copy = layer.materialize(QgsFeatureRequest())
    if copy is None:
        return None
    if chosen:

        order = [row.id() for row in layer.getFeatures(QgsFeatureRequest().setNoAttributes())]
        mine = [row.id() for row in copy.getFeatures(QgsFeatureRequest().setNoAttributes())]
        if len(order) != len(mine):
            return None
        kept = set(chosen)
        copy.selectByIds([new for old, new in zip(order, mine) if old in kept])
    for index in range(min(layer.fields().count(), copy.fields().count())):
        if layer.attributeAlias(index):
            copy.setFieldAlias(index, layer.attributeAlias(index))
    return copy


def _copy(layer: QgsVectorLayer) -> QgsVectorLayer | None:



    if layer.providerType() == "memory":

        if layer.fields().count() > _CLONED_FIELDS:
            return None
        copy = layer.clone()
        if filtered_in_memory(layer):
            if not copy.setSubsetString("") or copy.featureCount() > _FILTERED_ROWS:
                return None
            kept = set(layer.allFeatureIds())
            copy.dataProvider().deleteFeatures([row for row in copy.allFeatureIds() if row not in kept])
        return copy

    file = file_part(layer.source())
    if (not file.lower().endswith(_INDEXED_FILES) and os.path.isfile(file)
            and os.path.getsize(file) > _READ_THROUGH_MAX_BYTES):
        return None
    options = QgsVectorLayer.LayerOptions(layer.transformContext(), False)
    options.skipCrsValidation = True
    copy = QgsVectorLayer(layer.source(), layer.name(), layer.providerType(), options)
    if not copy.isValid():
        return None
    provider, mine = copy.dataProvider(), layer.dataProvider()
    if provider.encoding() != mine.encoding():
        copy.setProviderEncoding(mine.encoding())
    if copy.subsetString() != layer.subsetString():
        copy.setSubsetString(layer.subsetString())
    copy.setCrs(layer.crs())
    copy.setDisplayExpression(layer.displayExpression())
    return copy


def _copy_fields(layer: QgsVectorLayer, copy: QgsVectorLayer) -> None:

    if layer.providerType() == "memory":
        return
    for index, field in enumerate(layer.fields()):
        if layer.fields().fieldOrigin(index) == Qgis.FieldOrigin.Expression:
            copy.addExpressionField(layer.expressionField(index), field)
    for index in range(min(layer.fields().count(), copy.fields().count())):
        if layer.attributeAlias(index):
            copy.setFieldAlias(index, layer.attributeAlias(index))
        widget = layer.editorWidgetSetup(index)
        if widget.type() in _VALUES_SHOWN:
            copy.setEditorWidgetSetup(index, widget)


def _itself(value):

    if isinstance(value, (list, tuple)):
        return [_itself(one) for one in value]
    if not isinstance(value, str) or not value:
        return value
    project = QgsProject.instance()
    found = project.mapLayer(value)
    if found is None:
        named = project.mapLayersByName(value)
        found = named[0] if named else None
    if found is None:
        wanted = value.replace("\\", "/")
        found = next((one for one in project.mapLayers().values() if one.source().replace("\\", "/") == wanted), None)
    return value if found is None else found


def _stands_alone(alg, kinds: dict) -> bool:


    needs = getattr(Qgis.ProcessingAlgorithmFlag, "RequiresProject", None)
    if needs is not None and alg.flags() & needs:
        return False
    return not isinstance(alg, QgsProcessingModelAlgorithm) and not set(kinds.values()) & set(_NEEDS_THE_PROJECT)


def _definition_on(value: QgsProcessingFeatureSourceDefinition, layer_id: str) -> QgsProcessingFeatureSourceDefinition:
    lent = QgsProcessingFeatureSourceDefinition(value)
    source = lent.source
    source.setStaticValue(layer_id)
    lent.source = source
    return lent
