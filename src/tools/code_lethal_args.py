# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

from math import isfinite



_NEVER_NONE = {
    ("__init__", 0): (
        "QgsAnnotationLineItem QgsAnnotationPolygonItem QgsCachedFeatureIterator QgsCachedFeatureWriterIterator "
        "QgsEmbeddedSymbolRenderer QgsExpressionNodeCondition QgsFieldItem QgsGeometryRubberBand "
        "QgsGeometrySnapper QgsHillshadeRendererWidget QgsLayerTreeLayer QgsLayoutAtlas "
        "QgsLayoutItemAttributeTable QgsLayoutItemHtml QgsLayoutItemLegend QgsLayoutItemMarker "
        "QgsLayoutItemPicture QgsLayoutItemPolygon QgsLayoutItemPolyline QgsLayoutItemScaleBar "
        "QgsLayoutItemTextTable QgsMapToolExtent QgsMeshVectorTraceAnimationGenerator QgsNetworkReplyContent "
        "QgsPointCloudLayerExporter QgsPolyhedralSurface QgsPrintLayout QgsProcessingToolboxModelProviderNode "
        "QgsProjectDirtyBlocker QgsRelationshipItem QgsRubberBand QgsRuleBased3DRenderer QgsRuleBasedLabeling "
        "QgsRuleBasedRenderer QgsSingleSymbolRenderer QgsSnapToGridCanvasItem QgsVectorLayerFeatureCounter "
        "QgsVectorLayerFeatureSource QgsVectorLayerSelectedFeatureSource QgsVectorLayerUndoCommandAddAttribute "
        "QgsVectorLayerUndoCommandChangeAttribute QgsVectorLayerUndoCommandChangeGeometry "
        "QgsVectorLayerUndoCommandDeleteAttribute QgsVectorLayerUndoPassthroughCommandAddAttribute "
        "QgsVectorLayerUndoPassthroughCommandAddFeatures QgsVectorLayerUndoPassthroughCommandChangeAttribute "
        "QgsVectorLayerUndoPassthroughCommandChangeAttributes QgsVectorLayerUndoPassthroughCommandChangeGeometry "
        "QgsVectorLayerUndoPassthroughCommandDeleteAttribute QgsVertexIterator"),
    ("__init__", 1): "QgsEffectPainter QgsExpressionNodeUnaryOperator",
    ("accept", 0): (
        "QgsAbstractVectorLayerLabeling QgsFeatureRenderer QgsFormAnnotation QgsHtmlAnnotation QgsLayout "
        "QgsLayoutItemMap QgsLayoutItemMarker QgsLayoutItemPage QgsLayoutItemPolygon QgsLayoutItemPolyline "
        "QgsLayoutItemScaleBar QgsLayoutItemShape QgsMapLayer QgsMeshLayerSimpleLabeling "
        "QgsRasterLayerSimpleLabeling QgsSvgAnnotation QgsTextAnnotation"),
    ("addChildNode", 0): "QgsLayerTreeGroup",
    ("addClass", 0): "QgsGraduatedSymbolRenderer",
    ("addDatasets", 0): "QgsMeshLayer",
    ("addFeatureV2", 0): "QgsTrackedVectorLayerTools",
    ("addFieldFormatter", 0): "QgsFieldFormatterRegistry",
    ("addLayer", 0): "QgsTransactionGroup",
    ("addLayoutItem", 0): "QgsLayout",
    ("addMethod", 0): "QgsClassificationMethodRegistry",
    ("addPage", 0): "QgsLayoutPageCollection",
    ("addParameterType", 0): "QgsProcessingRegistry",
    ("addProvider", 0): (
        "QgsDataItemProviderRegistry QgsHistoryProviderRegistry QgsLayerTreeEmbeddedWidgetRegistry "
        "QgsSourceSelectProviderRegistry"),
    ("addRenderer", 0): "Qgs3DRendererRegistry",
    ("addSettingsEntryGroup", 0): "QgsSettingsRegistry",
    ("addSourceModel", 0): "QgsCombinedStyleModel",
    ("addStyle", 0): "QgsCombinedStyleModel",
    ("addTool", 0): "QgsAdvancedDigitizingToolsRegistry",
    ("addVisibleExtentForLayer", 0): "QgsLayerTreeFilterSettings",
    ("addWrapper", 0): "QgsSettingsEditorWidgetRegistry",
    ("algorithmConfigurationWidget", 0): "QgsProcessingGuiRegistry",
    ("alignmentFlag", 0): (
        "QgsCheckBoxFieldFormatter QgsDateTimeFieldFormatter QgsEnumerationFieldFormatter "
        "QgsFallbackFieldFormatter QgsKeyValueFieldFormatter QgsListFieldFormatter QgsRangeFieldFormatter "
        "QgsRelationReferenceFieldFormatter QgsValueMapFieldFormatter QgsValueRelationFieldFormatter"),
    ("append", 0): "QgsCircularString QgsLineString",
    ("appendChild", 0): "QgsMeshDatasetGroupTreeItem QgsReportSectionFieldGroup QgsReportSectionLayout",
    ("appendEffect", 0): "QgsEffectStack",
    ("appendStatement", 0): "QgsEsriArcadeBlockStatement QgsVbScriptBlockStatement",
    ("applyDefaultRendererSettings", 0): "QgsLayoutItemScaleBar",
    ("applyEditV2", 0): "QgsAnnotationMarkerItem",
    ("applyLayerNodeProperties", 0): "QgsMapLayerLegendUtils",
    ("applyScaleFixForQPictureDpi", 0): "QgsPainting",
    ("bandStatistics", 4): "QgsHueSaturationFilter",
    ("calculateTemporalRangeForProject", 0): "QgsTemporalUtils",
    ("calculateZRangeForProject", 0): "QgsElevationUtils",
    ("canEnableElevationForLayer", 0): "QgsElevationUtils",
    ("checkUserTrust", 0): "QgsProjectUtils",
    ("cleanCoverage", 1): "QgsGeometry",
    ("closePanel", 0): "QgsPanelWidgetStack",
    ("colorRampPreviewIcon", 0): "QgsSymbolLayerUtils",
    ("combinedVisibleExtentForLayer", 0): "QgsLayerTreeFilterSettings",
    ("compareTo", 0): "QgsAbstractGeometry QgsNurbsCurve",
    ("configureResultLayerTreeLayer", 0): "QgsProcessingGuiUtils QgsProcessingResultsHandler",
    ("configureTerrainFromProject", 0): "Qgs3DTerrainRegistry",
    ("convertFromRenderer", 0): (
        "Qgs25DRenderer QgsGraduatedSymbolRenderer QgsHeatmapRenderer QgsInvertedPolygonRenderer "
        "QgsNullSymbolRenderer QgsPointClusterRenderer QgsPointDisplacementRenderer"),
    ("copyBaseProperties", 0): "QgsCategorized3DRenderer QgsVectorLayer3DRenderer",
    ("copyBaseSettings", 0): (
        "QgsClassificationPointCloud3DSymbol QgsColorRampPointCloud3DSymbol QgsRgbPointCloud3DSymbol "
        "QgsSingleColorPointCloud3DSymbol"),
    ("copyCommonProperties", 0): "QgsSymbol QgsSymbolLayer",
    ("copyNonDefinitionPropertiesFromModel", 0): "QgsProcessingModelChildAlgorithm",
    ("copyTemplateSymbolProperties", 0): "QgsHashedLineSymbolLayer QgsMarkerLineSymbolLayer",
    ("copyTo", 0): "QgsMapLayerServerProperties",
    ("create", 0): (
        "QgsLayoutItemAttributeTable QgsLayoutItemHtml QgsLayoutItemLegend QgsLayoutItemMarker "
        "QgsLayoutItemPicture QgsLayoutItemPolygon QgsLayoutItemPolyline QgsLayoutItemScaleBar "
        "QgsLayoutItemTextTable"),
    ("createCache", 0): (
        "QgsEnumerationFieldFormatter QgsRelationReferenceFieldFormatter QgsValueRelationFieldFormatter"),
    ("createFromLabel", 0): "QgsLayoutItemHtml",
    ("createItems", 0): "QgsModelGraphicsScene",
    ("createLegendNodes", 0): "QgsFeatureRenderer QgsPointCloudExtentRenderer",
    ("createTopologicalMesh", 0): "QgsTopologicalMesh",
    ("defaultLabelingForLayer", 0): "QgsRasterLayerSimpleLabeling",
    ("defaultRenderer", 0): "QgsPointCloudRendererRegistry",
    ("defaultSettingsForLayer", 0): "QgsAbstractVectorLayerLabeling QgsMeshLayerSimpleLabeling",
    ("destroyItemGroup", 0): "QgsLayout",
    ("dijkstra", 0): "QgsGraphAnalyzer",
    ("draw", 0): "QgsLayoutEffect",
    ("draw", 1): "QgsLayerTreeModelLegendNode",
    ("drawMarker", 0): "QgsSimpleMarkerSymbolLayer",
    ("enableElevationForLayer", 0): "QgsElevationUtils",
    ("equals", 0): "QgsFlatTerrainProvider QgsMeshTerrainProvider QgsRasterDemTerrainProvider",
    ("estimateMaxSymbolBleed", 0): "QgsSymbolLayerUtils",
    ("fieldEditabilityDependsOnFeature", 0): "QgsVectorLayerUtils",
    ("fieldIsEditable", 0): "QgsVectorLayerUtils",
    ("fieldIsReadOnly", 0): "QgsVectorLayerUtils",
    ("fieldOrExpressionFromExpression", 0): "QgsSymbolLayerUtils",
    ("fieldToolTipExtended", 1): "QgsFieldModel",
    ("filterFeatures", 0): "QgsFeatureExpressionFilterProvider",
    ("filteredBandsForTemporalRange", 0): "QgsRasterLayerTemporalProperties",
    ("formatAreaForProject", 0): "QgsMeasureUtils",
    ("formatDistanceForProject", 0): "QgsMeasureUtils",
    ("formatHelpMapAsHtml", 1): "QgsProcessingUtils",
    ("fromJoinedLayer", 0): "QgsVirtualLayerDefinitionUtils",
    ("getFeatureDisplayString", 0): "QgsVectorLayerUtils",
    ("hasLegendNodeOrder", 0): "QgsMapLayerLegendUtils",
    ("hasLegendNodeUserLabel", 0): "QgsMapLayerLegendUtils",
    ("hidePath", 0): "QgsBrowserModel",
    ("histogram", 7): "QgsHueSaturationFilter",
    ("indexOfParentLayerTreeNode", 0): "QgsLayerTreeModel",
    ("indexOfParentTreeNode", 0): "QgsProcessingToolboxModel",
    ("insertChild", 1): "QgsReportSectionFieldGroup QgsReportSectionLayout",
    ("insertChildNode", 1): "QgsLayerTreeGroup",
    ("insertLayer", 1): "QgsLayerTreeGroup",
    ("insertPage", 0): "QgsLayoutPageCollection",
    ("installSceneEventFilter", 0): "QgsLayoutItem",
    ("isCompatibleWithSymbol", 0): "QgsSymbolLayer",
    ("isOpenStreetMapLayer", 0): "QgsMapLayerUtils",
    ("isSupportedOutputValue", 1): "Qgs3DAlgorithms QgsPdalAlgorithms QgsProcessingModelProvider",
    ("isSymbolLayerEnabled", 0): "QgsRenderContext",
    ("isValid", 0): "QgsVertexId",
    ("itemIsAClippingSource", 0): "QgsLayoutUtils",
    ("joinedFeatureOf", 0): "QgsVectorLayerJoinBuffer",
    ("layerMatchesFilters", 0): "QgsMapLayerProxyModel",
    ("layerName", 0): "QgsDxfExport",
    ("layoutAccept", 0): "QgsPrintLayout",
    ("legendNode2index", 0): "QgsLayerTreeModel",
    ("legendNodeColorRampSettings", 0): "QgsMapLayerLegendUtils",
    ("legendNodeColumnBreak", 0): "QgsMapLayerLegendUtils",
    ("legendNodeCustomSymbol", 0): "QgsMapLayerLegendUtils",
    ("legendNodeData", 0): "QgsLayerTreeModel",
    ("legendNodeFlags", 0): "QgsLayerTreeModel",
    ("legendNodeIndex", 2): "QgsLayerTreeModel",
    ("legendNodeOrder", 0): "QgsMapLayerLegendUtils",
    ("legendNodePatchShape", 0): "QgsMapLayerLegendUtils",
    ("legendNodeRowCount", 0): "QgsLayerTreeModel",
    ("legendNodeSymbolSize", 0): "QgsMapLayerLegendUtils",
    ("legendNodeUserLabel", 0): "QgsMapLayerLegendUtils",
    ("legendParent", 0): "QgsLayerTreeModel",
    ("legendRootIndex", 2): "QgsLayerTreeModel",
    ("makeFeatureCompatible", 1): "QgsVectorLayerUtils",
    ("makeFeaturesCompatible", 1): "QgsVectorLayerUtils",
    ("nodeAddedChildren", 0): "QgsLayerTreeModel",
    ("nodeVisibilityChanged", 0): "QgsLayerTreeGroup",
    ("nodeWillRemoveChildren", 0): "QgsLayerTreeModel",
    ("openPanel", 0): "QgsPanelWidget",
    ("parameterAsExtentCrs", 0): "QgsProcessingParameters",
    ("parameterAsGeometryCrs", 0): "QgsProcessingParameters",
    ("parameterAsPointCrs", 0): "QgsProcessingParameters",
    ("processingModelAlgorithmScope", 0): "QgsExpressionContextUtils",
    ("pushItem", 0): "QgsMessageBar",
    ("read", 0): "QgsCodeEditor",
    ("readFromLayer", 0): (
        "QgsLayerMetadata QgsMapLayerStyle QgsTextBackgroundSettings QgsTextBufferSettings QgsTextFormat "
        "QgsTextShadowSettings"),
    ("readSettingsFromProject", 0): "QgsLabelingEngineSettings",
    ("readXml", 0): "QgsWeakRelation",
    ("readXml", 1): "QgsLayerTreeNode",
    ("refineRuleScales", 0): "QgsRuleBasedRenderer",
    ("regenerateGroupIds", 0): "QgsLayerTreeUtils",
    ("registerDataDefinedButton", 0): "QgsLabelSettingsWidgetBase",
    ("registerFilter", 0): "QgsLocator",
    ("registerFunction", 0): "QgsExpression",
    ("registerGeometryCheck", 0): "QgsGeometryCheckRegistry",
    ("registerLayerMetadataProvider", 0): "QgsLayerMetadataProviderRegistry",
    ("registerProfileSource", 0): "QgsProfileSourceRegistry",
    ("registerProjectStorage", 0): "QgsProjectStorageGuiRegistry QgsProjectStorageRegistry",
    ("registerTranslatableObjects", 0): "QgsProject",
    ("registerTranslations", 0): "QgsProjectMetadata",
    ("removeFieldFormatter", 0): "QgsFieldFormatterRegistry",
    ("removeInvalidLayers", 0): "QgsLayerTreeUtils",
    ("removeLayoutItem", 0): "QgsLayout",
    ("removeLayoutItemType", 0): "QgsLayoutItemRegistry",
    ("removeLayoutMultiFrameType", 0): "QgsLayoutItemRegistry",
    ("removeParameterType", 0): "QgsProcessingRegistry",
    ("removeSceneEventFilter", 0): "QgsLayoutItem",
    ("removeSourceModel", 0): "QgsCombinedStyleModel",
    ("renderBlock", 0): (
        "QgsPointCloudAttributeByRampRenderer QgsPointCloudClassifiedRenderer QgsPointCloudRgbRenderer"),
    ("renderFeatureWithSymbol", 1): "QgsFeatureRenderer",
    ("renderPage", 0): "QgsLayoutExporter",
    ("renderPoint", 1): "QgsMarkerSymbol",
    ("renderRegion", 0): "QgsLayoutExporter",
    ("renderSymbol", 1): "QgsHashedLineSymbolLayer QgsMarkerLineSymbolLayer",
    ("rendererFrameRate", 0): "QgsSymbolLayerUtils",
    ("renderersList", 0): "QgsRendererRegistry",
    ("replaceChildrenOfEmbeddedGroups", 0): "QgsLayerTreeUtils",
    ("representValue", 0): (
        "QgsCheckBoxFieldFormatter QgsDateTimeFieldFormatter QgsFallbackFieldFormatter QgsRangeFieldFormatter "
        "QgsValueMapFieldFormatter"),
    ("requiredAttributes", 0): "QgsDualView",
    ("rotatePainterAroundPoint", 0): "QgsPainting",
    ("saveEdits", 0): "QgsTrackedVectorLayerTools",
    ("saveToLayer", 0): "QgsLayerMetadata",
    ("setAlternateFillSymbol", 0): "QgsLayoutItemScaleBar",
    ("setBearingFormat", 0): "QgsLocalDefaultSettings",
    ("setClassificationMethod", 0): "QgsGraduatedSymbolRenderer",
    ("setContext", 0): "QgsVariableEditorWidget",
    ("setCurrentLayout", 0): "QgsLayoutView",
    ("setDataDefinedProperties", 0): "QgsHeatmapRenderer",
    ("setDefaultPropertiesFromLayer", 0): "QgsLine3DSymbol QgsPoint3DSymbol QgsPolygon3DSymbol",
    ("setDefaultsFromDataProviderTemporalCapabilities", 0): "QgsMeshLayerTemporalProperties",
    ("setDivisionLineSymbol", 0): "QgsLayoutItemScaleBar",
    ("setEffect", 0): "QgsEffectPainter",
    ("setEventDispatcher", 0): "QgsGeometryValidator",
    ("setFillSymbol", 0): "QgsLayoutItemScaleBar QgsTiledSceneTextureRenderer QgsTiledSceneWireframeRenderer",
    ("setGeographicCoordinateFormat", 0): "QgsLocalDefaultSettings",
    ("setHorizontalRuler", 0): "QgsLayoutView",
    ("setLayer", 0): "QgsFieldConditionalFormatWidget QgsLayerTreeEmbeddedConfigWidget",
    ("setLayerFilterExpressionsFromLayerTree", 0): "QgsLayerTreeFilterSettings",
    ("setLayerTreeModel", 0): "QgsLayerTreeViewBase",
    ("setLayout", 0): "QgsLayoutItemPropertiesDialog",
    ("setLegendNodeColumnBreak", 0): "QgsMapLayerLegendUtils",
    ("setLegendNodeOrder", 0): "QgsMapLayerLegendUtils",
    ("setLegendNodePatchShape", 0): "QgsMapLayerLegendUtils",
    ("setLegendNodeSymbolSize", 0): "QgsMapLayerLegendUtils",
    ("setLineSymbol", 0): "QgsLayoutItemScaleBar QgsTiledSceneWireframeRenderer",
    ("setMainPanel", 0): "QgsPanelWidgetStack",
    ("setMaterialSettings", 0): "QgsLine3DSymbol QgsMesh3DSymbol QgsPolygon3DSymbol",
    ("setModel", 0): "QgsFeatureListView QgsModelDesignerDialog",
    ("setModelScene", 0): "QgsModelGraphicsView",
    ("setNumericFormat", 0): "QgsLayoutItemScaleBar",
    ("setPageStyleSymbol", 0): "QgsLayoutItemPage",
    ("setPreviewSymbol", 0): "QgsLegendPatchShapeButton",
    ("setProjectStyle", 0): "QgsProjectStyleSettings",
    ("setRasterLayer", 0): "QgsRasterAttributeTableWidget",
    ("setRenderContext", 0): "QgsTracer",
    ("setRootGroup", 0): "QgsLayerTreeModel",
    ("setSubSymbol", 0): "QgsVectorFieldSymbolLayer",
    ("setSubdivisionLineSymbol", 0): "QgsLayoutItemScaleBar",
    ("setSymbol", 0): (
        "QgsAnnotationMarkerItem QgsLayoutItemPolygon QgsLayoutItemPolyline QgsMeshTerrainSettings "
        "QgsRendererCategory"),
    ("setTerrainSettings", 0): "Qgs3DMapSettings",
    ("setVerticalRuler", 0): "QgsLayoutView",
    ("setWidthMapUnitScale", 0): "QgsHashedLineSymbolLayer",
    ("shortestTree", 0): "QgsGraphAnalyzer",
    ("showPanel", 0): "QgsPanelWidgetStack",
    ("significantZValuesForProject", 0): "QgsElevationUtils",
    ("sortValue", 0): "QgsValueMapFieldFormatter",
    ("splitGeometry", 0): "QgsGeometry",
    ("startEditing", 0): "QgsTrackedVectorLayerTools",
    ("staticWillUseLayer", 0): "QgsPalLabeling",
    ("stopEditing", 0): "QgsTrackedVectorLayerTools",
    ("symbolLayerPreviewPicture", 0): "QgsSymbolLayerUtils",
    ("symbolProperties", 0): "QgsSymbolLayerUtils",
    ("takeChild", 0): (
        "QgsProcessingToolboxModelFavoriteNode QgsProcessingToolboxModelParameterGroupNode "
        "QgsProcessingToolboxModelRecentNode"),
    ("targetedFeatureOf", 0): "QgsVectorLayerJoinBuffer",
    ("testProviderIteratorThreadSafety", 0): "QgsTestUtils",
    ("toSymbolLayerPointers", 0): "QgsSymbolLayerUtils",
    ("transferResults", 0): "QgsRenderedItemResults",
    ("transform", 0): "QgsMapToPixel",
    ("transformedVertex", 0): "QgsMeshTransformVerticesByExpression",
    ("transientEditResultsV2", 0): "QgsAnnotationMarkerItem",
    ("unregisterLayerMetadataProvider", 0): "QgsLayerMetadataProviderRegistry",
    ("unregisterProjectStorage", 0): "QgsProjectStorageGuiRegistry QgsProjectStorageRegistry",
    ("updateCategorySymbol", 1): "QgsCategorizedSymbolRenderer",
    ("updateClasses", 0): "QgsGraduatedSymbolRenderer",
    ("updateColorRamp", 0): "QgsCategorizedSymbolRenderer",
    ("updateExpandedStateFromNode", 0): "QgsLayerTreeViewBase",
    ("updateFromSymbolAndProperty", 0): "QgsDataDefinedSizeLegend",
    ("updateModelParameter", 0): "QgsProcessingModelAlgorithm",
    ("updateSymbols", 0): "QgsCategorized3DRenderer QgsCategorizedSymbolRenderer",
    ("usedTemporalRangesForProject", 0): "QgsTemporalUtils",
    ("writeOldLegend", 1): "QgsLayerTreeUtils",
    ("writeSettingsToProject", 0): "QgsLabelingEngineSettings",
    ("writeSld", 2): "QgsRasterLayer",
}



_NEEDS_A_SYMBOL = {
    "QgsSingleSymbolRenderer": (0,), "QgsRuleBasedRenderer": (0,), "QgsEmbeddedSymbolRenderer": (0,),
    "QgsRendererCategory": (1,), "QgsRendererRange": (1, 2)}



NEEDS_A_RING = frozenset((
    "addTopologicalPoint", "adjacentVertices", "angleAtVertex", "coerceToType", "contains", "convertToCurves",
    "deleteVertex", "densifyByCount", "densifyByDistance", "distanceToVertex", "insertVertex", "moveVertex",
    "orthogonalize", "roundWaves", "roundWavesRandomized", "sqrDistToVertexAt", "squareWaves",
    "squareWavesRandomized", "chamfer", "fillet", "toggleCircularAtVertex", "triangularWaves",
    "triangularWavesRandomized", "vertexAt", "vertexIdFromVertexNr"))



_NEEDS_A_PART = frozenset((
    "convertToCurves", "densifyByCount", "densifyByDistance", "roundWaves", "roundWavesRandomized", "squareWaves",
    "squareWavesRandomized", "triangularWaves", "triangularWavesRandomized"))


def _by_method() -> dict:
    table: dict = {}
    for (method, position), names in _NEVER_NONE.items():
        table.setdefault(method, []).append((position, frozenset(names.split())))
    return table


_LETHAL = _by_method()


def _mro_names(owner) -> set:
    kind = owner if isinstance(owner, type) else type(owner)
    return {base.__name__ for base in kind.__mro__}


def refuse(owner, name: str, args: tuple, kwargs: dict | None = None) -> None:

    if name is None:
        _refuse_built(owner, args)
        return
    lethal = _LETHAL.get(name)
    if lethal is not None and None in [arg if arg is None else 0 for arg in args]:
        names = _mro_names(owner)
        for position, classes in lethal:
            if position < len(args) and args[position] is None and not classes.isdisjoint(names):
                raise TypeError(f"{name}() was given None for argument {position + 1}. QGIS does not check it "
                                "and would crash: pass a real object, or skip this one when there is none.")
    if name in NEEDS_A_RING:
        _refuse_ringless(owner, name, args)
    for kind, check in _VALUES.get(name, ()):
        if kind in _mro_names(owner):
            check(owner, name, args, kwargs or {})


def _refuse_built(built, args: tuple) -> None:
    kind = getattr(built, "__name__", "")
    for position in _NEEDS_A_SYMBOL.get(kind, ()):
        if position < len(args) and args[position] is None:
            raise TypeError(f"{kind}() was given None as its symbol, which crashes QGIS at the next draw or save. "
                            "QgsSymbol.defaultSymbol() answers None for a table or a layer of mixed geometry, and "
                            "a style answers None for a symbol name it does not have.")
    for position, classes in _LETHAL.get("__init__", ()):
        if position < len(args) and args[position] is None and kind in classes:
            raise TypeError(f"{kind}() was given None for argument {position + 1}. QGIS does not check it and would "
                            "crash: a layer, layout or map looked up by a name it does not have answers None.")


def _refuse_ringless(owner, name: str, args: tuple) -> None:
    from qgis.core import QgsCurvePolygon, QgsGeometry, QgsGeometryCollection, QgsPointXY

    if not isinstance(owner, QgsGeometry) or owner.isNull():
        return

    if name == "contains" and not (len(args) == 2 or (args and isinstance(args[0], QgsPointXY))):
        return
    shape = owner.constGet()
    if (isinstance(shape, QgsCurvePolygon) and shape.exteriorRing() is None
            or name in _NEEDS_A_PART and isinstance(shape, QgsGeometryCollection) and not shape.numGeometries()):
        raise ValueError(f"{name}() was called on an empty geometry ({owner.asWkt()}), which crashes QGIS. "
                         "Skip geometries whose isEmpty() is True first.")






_FINEST_ANGLE = 1e-5
_MOST_POINTS = 20_000_000
_MOST_ROUNDS = 10


def _given(args: tuple, kwargs: dict, position: int, key: str):
    return args[position] if position < len(args) else kwargs.get(key)


def _symbol_set(owner, name, args, kwargs) -> None:
    if any(value is None for value in (*args, *kwargs.values())):
        raise TypeError(f"{type(owner).__name__}.{name}() was given None, which crashes QGIS at the next draw or "
                        "save. A style answers None for a symbol name it does not have.")


def _source_symbol(owner, name, args, kwargs) -> None:
    if owner.sourceSymbol() is None:
        raise ValueError(f"{name}() copies the renderer's source symbol, and this one has none, which crashes QGIS: "
                         "call setSourceSymbol(symbol) first, or add a QgsRendererRange with its own symbol.")


def _classes(owner, name, args, kwargs) -> None:
    if args and isinstance(args[0], (list, tuple)) and not args[0]:
        raise ValueError("classes() was given no value to classify, which crashes QGIS: the field may be empty.")
    count = args[-1] if args else None
    if len(args) > 1 and isinstance(args[0], (list, tuple, int, float)) and isinstance(count, int) and count < 1:
        raise ValueError(f"classes() was asked for {count} classes, which crashes QGIS: ask for 1 or more.")


def _finite_distance(owner, name, args, kwargs) -> None:
    distance = _given(args, kwargs, 0, "distance")
    try:
        finite = isfinite(distance)
    except (TypeError, OverflowError):
        return
    if not finite:
        raise ValueError(f"{name}() was given a distance of {distance}, which crashes QGIS 3.28: skip the rows with "
                         "no distance first.")


def _expression_field(owner, name, args, kwargs) -> None:
    from qgis.core import QgsFields

    from ..core.qt_compat import enum_member

    index, fields = _given(args, kwargs, 0, "index"), owner.fields()
    if isinstance(index, int) and not (
            0 <= index < fields.count()
            and fields.fieldOrigin(index) == enum_member(QgsFields, "FieldOrigin", "OriginExpression")):
        raise ValueError(f"removeExpressionField() was given {index}, which is no expression (virtual) field of the "
                         "layer and crashes QGIS. A stored field is deleted with deleteAttribute() in an edit session.")


def _breaks(owner, name, args, kwargs) -> None:
    count = _given(args, kwargs, 2, "classes")
    if isinstance(count, int) and count < 1:
        raise ValueError(f"{name}() was asked for {count} classes, which crashes QGIS: ask for 1 or more.")


def _band(owner, name, args, kwargs) -> None:
    band = _given(args, kwargs, 0, "bandNo")
    if isinstance(band, int) and band < 1:
        raise ValueError(f"{name}() was given band {band}, which crashes QGIS: raster bands count from 1.")


def _relation(owner, name, args, kwargs) -> None:
    if not owner.isValid():
        raise ValueError(f"{name}() was called on a relation that is not valid, which crashes QGIS. "
                         "relationManager().relation(id) answers one for an id the project does not have.")


def _count(owner, name, args, kwargs) -> None:
    if args and isinstance(args[0], int) and args[0] < 0:
        raise ValueError(f"{name}() was given {args[0]}, which crashes QGIS: a feature has 0 attributes or more.")


def _index_in(size, what: str):
    def check(owner, name, args, kwargs) -> None:
        if args and isinstance(args[0], int) and not 0 <= args[0] < size(owner):
            raise IndexError(f"{name}() was given index {args[0]}, which crashes QGIS: it has {size(owner)} {what}.")
    return check


def _criterion(owner, name, args, kwargs) -> None:
    graph, criterion = _given(args, kwargs, 0, "source"), _given(args, kwargs, 2, "criterionNum")
    if graph is None or not isinstance(criterion, int) or not graph.edgeCount():
        return
    costs = len(graph.edge(0).strategies())
    if not 0 <= criterion < costs:
        raise IndexError(f"{name}() was given cost number {criterion}, which can crash QGIS: the graph's edges have "
                         f"{costs}, counted from 0. Each strategy added to the director makes one.")


def _cell(owner, name, args, kwargs) -> None:
    if len(args) < 2 or not (isinstance(args[0], int) and isinstance(args[1], int)):
        return
    if name in ("setValue", "setColor") and len(args) < 3:
        return
    if not (0 <= args[0] < owner.height() and 0 <= args[1] < owner.width()):
        raise IndexError(f"{name}() was given row {args[0]}, column {args[1]} of a block of {owner.height()} rows and "
                         f"{owner.width()} columns: QGIS would write outside it and crash.")


def _coverage(owner, name, args, kwargs) -> None:
    from qgis.core import QgsGeometryCollection

    if not owner.isNull() and not isinstance(owner.constGet(), QgsGeometryCollection):
        raise ValueError(f"{name}() works on a collection of polygons and crashes QGIS on a single one: "
                         "collect them first with QgsGeometry.collectGeometry([...]).")


def _precision(owner, name, args, kwargs) -> None:
    value = args[0] if args else kwargs.get("precision", kwargs.get("tolerance"))

    if isinstance(value, (int, float)) and (value != value or name != "poleOfInaccessibility" and value <= 0):
        raise ValueError(f"{name}() was given {value} and would never end: give a number above 0.")
    by_angle = "toleranceType" not in kwargs and len(args) < 2
    if name != "poleOfInaccessibility" and by_angle and isinstance(value, (int, float)) and value < _FINEST_ANGLE:
        raise ValueError(f"{name}() reads {value} as an angle in radians and would write billions of points: the "
                         "default is 0.0175. For a distance, pass QgsAbstractGeometry.MaximumDifference too.")


def _spacing(owner, name, args, kwargs) -> None:

    step = args[0] if args else kwargs.get("distance", kwargs.get("wavelength", kwargs.get("minimumWavelength")))
    if isinstance(step, (int, float)) and step > 0 and owner.length() / step > _MOST_POINTS:
        raise ValueError(f"{name}() was given a step of {step} for a line {owner.length():g} long, which would write "
                         f"over {_MOST_POINTS:,} points and fill the memory. The step is in the layer's own units.")


def _dashes(owner, name, args, kwargs) -> None:
    pattern = _given(args, kwargs, 0, "pattern")
    if isinstance(pattern, (list, tuple)) and pattern and not sum(pattern) > 0:
        raise ValueError(f"{name}() was given a pattern of no length and would never end: give lengths above 0.")


def _smoothing(owner, name, args, kwargs) -> None:
    rounds = _given(args, kwargs, 0, "iterations")
    if isinstance(rounds, int) and rounds > _MOST_ROUNDS:
        raise ValueError(f"smooth() doubles the points at each of its iterations: {rounds} would fill the memory. "
                         "1 to 5 is usual, 10 the most.")


def _text_on_line(owner, name, args, kwargs) -> None:

    from qgis.core import Qgis, QgsGeometry
    from qgis.PyQt.QtGui import QPolygonF

    line, offset = _given(args, kwargs, 0, "line"), _given(args, kwargs, 5, "offsetFromLine")
    if not offset or not isinstance(line, QPolygonF):
        return
    moved = QgsGeometry.fromQPolygonF(line).offsetCurve(offset, 8, Qgis.JoinStyle.Round, 5)
    if moved.isEmpty():
        raise ValueError(f"{name}() would crash QGIS: the line is too short to be drawn {offset} away from itself. "
                         "Use a smaller offsetFromLine or a longer line.")


def _ringless_shape(owner, name, args, kwargs) -> None:
    if owner.exteriorRing() is None:
        raise ValueError(f"{name}() was called on a polygon with no exterior ring, which crashes QGIS. "
                         "Skip shapes whose isEmpty() is True first.")



_VALUES = {
    "setSymbol": tuple((kind, _symbol_set)
                       for kind in ("QgsRendererCategory", "QgsRendererRange", "QgsSingleSymbolRenderer")),
    "updateRangeSymbol": (("QgsGraduatedSymbolRenderer", _symbol_set),),
    "addClassLowerUpper": (("QgsGraduatedSymbolRenderer", _source_symbol),),

    "deleteClass": (("QgsGraduatedSymbolRenderer", _index_in(lambda owner: len(owner.ranges()), "classes")),),
    "removeExpressionField": (("QgsVectorLayer", _expression_field),),
    "buffer": (("QgsGeometry", _finite_distance),),
    "calcEqualIntervalBreaks": (("QgsGraduatedSymbolRenderer", _breaks),),
    "classes": (("QgsClassificationMethod", _classes),),
    "setUserNoDataValue": (("QgsRasterDataProvider", _band),),
    "setNoData": (("QgsRasterNuller", _band),),
    "setOutputNoDataValue": (("QgsRasterNuller", _band),),
    "getRelatedFeatures": (("QgsRelation", _relation),),
    "getReferencedFeature": (("QgsRelation", _relation),),
    "initAttributes": (("QgsFeature", _count),),
    "resizeAttributes": (("QgsFeature", _count),),
    "padAttributes": (("QgsFeature", _count),),
    "style": tuple((kind, _index_in(lambda owner: len(owner.styles()), "styles"))
                   for kind in ("QgsVectorTileBasicRenderer", "QgsVectorTileBasicLabeling")),
    "cost": (("QgsGraphEdge", _index_in(lambda owner: len(owner.strategies()), "costs")),),
    "dijkstra": (("QgsGraphAnalyzer", _criterion),),
    "shortestTree": (("QgsGraphAnalyzer", _criterion),),
    "removeFrame": (("QgsLayoutMultiFrame", _index_in(lambda owner: owner.frameCount(), "frames")),),
    "setValue": (("QgsRasterBlock", _cell),),
    "setColor": (("QgsRasterBlock", _cell),),
    "setIsNoData": (("QgsRasterBlock", _cell),),
    "setIsData": (("QgsRasterBlock", _cell),),
    "unionCoverage": (("QgsGeometry", _coverage),),
    "simplifyCoverageVW": (("QgsGeometry", _coverage),),
    "poleOfInaccessibility": (("QgsGeometry", _precision),),
    "convertToStraightSegment": (("QgsGeometry", _precision),),
    "segmentize": (("QgsAbstractGeometry", _precision),),
    "curveToLine": (("QgsCurve", _precision),),
    "applyDashPattern": (("QgsGeometry", _dashes),),
    "smooth": (("QgsGeometry", _smoothing),),
    "drawTextOnLine": (("QgsTextRenderer", _text_on_line),),
    "vertices": (("QgsCurvePolygon", _ringless_shape),),
    "vertexCount": (("QgsCurvePolygon", _ringless_shape),),
    "vertexAt": (("QgsCurvePolygon", _ringless_shape),),
}
_VALUES["setStyle"] = _VALUES["style"]
for _name in ("densifyByDistance", "roundWaves", "roundWavesRandomized", "squareWaves", "squareWavesRandomized",
              "triangularWaves", "triangularWavesRandomized"):
    _VALUES[_name] = (("QgsGeometry", _spacing),)

CHECKED = frozenset(_LETHAL) | NEEDS_A_RING | frozenset(_VALUES)

CHECKED_BARE = NEEDS_A_RING | {"unionCoverage", "vertices", "vertexCount"}
