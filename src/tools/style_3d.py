# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

from qgis.core import (
    Qgis,
    QgsAnnotationLayer,
    QgsAnnotationPointTextItem,
    QgsCategorizedSymbolRenderer,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsGraduatedSymbolRenderer,
    QgsPalLayerSettings,
    QgsProject,
    QgsProperty,
    QgsPropertyCollection,
    QgsRenderContext,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
)
from qgis.PyQt.QtGui import QColor

from ..core.layer_release import remove_layers
from ..core.tool_registry import tool_error
from ._compat import enum_value


MAX_FLOATING = 500
LABELS_PROPERTY = "terralab/labels_3d_of"

FIDS_PROPERTY = "terralab/labels_3d_fids"


def _quoted(color: QColor) -> str:
    return QgsExpression.quotedString(color.name())


def _attribute(renderer, layer) -> str:

    text = renderer.classAttribute()
    return QgsExpression.quotedColumnRef(text) if layer.fields().indexOf(text) >= 0 else text


def _classes(renderer, layer) -> tuple[list, QColor | None, QColor | None, str]:


    if isinstance(renderer, QgsGraduatedSymbolRenderer):
        value = f"({_attribute(renderer, layer)})"
        ranges = [r for r in renderer.ranges() if r.renderState() and r.symbol() is not None]
        if not ranges:
            return [], None, None, "graduated, no class drawn"
        arms = []
        for index, item in enumerate(ranges):
            low = ">=" if index == 0 else ">"
            arms.append((f"{value} {low} {item.lowerValue()!r} AND {value} <= {item.upperValue()!r}",
                         item.symbol().color()))
        reads = f"graduated on {renderer.classAttribute()}, {len(ranges)} classes"
        return arms, None, ranges[0].symbol().color(), reads
    if isinstance(renderer, QgsCategorizedSymbolRenderer):
        value = f"({_attribute(renderer, layer)})"
        arms, fallback, first = [], None, None
        for item in renderer.categories():
            if not item.renderState() or item.symbol() is None:
                continue
            first = first or item.symbol().color()
            if item.value() is None or item.value() == "":
                fallback = item.symbol().color()
                continue
            arms.append((f"{value} = {QgsExpression.quotedValue(item.value())}", item.symbol().color()))
        if not arms:
            return [], None, first, "categorized, no category drawn"
        return arms, fallback, first, f"categorized on {renderer.classAttribute()}, {len(arms)} categories"
    if isinstance(renderer, QgsRuleBasedRenderer):
        arms, rest, first = [], None, None
        for rule in renderer.rootRule().descendants():
            if rule.children() or rule.symbol() is None or not rule.active():
                continue
            first = first or rule.symbol().color()

            if rule.isElse():
                rest = rest or rule.symbol().color()
                continue
            arms.append((f"({rule.filterExpression() or 'TRUE'})", rule.symbol().color()))
        if not arms:
            return [], None, first, "rule-based, no rule with a symbol"
        return arms, rest, first, f"rule-based, {len(arms)} rules"
    symbol = renderer.symbol() if isinstance(renderer, QgsSingleSymbolRenderer) else None
    if symbol is None:
        symbols = renderer.symbols(QgsRenderContext()) if renderer is not None else []
        symbol = symbols[0] if symbols else None
    return [], None, (QColor(symbol.color()) if symbol is not None else None), "one colour"


def _colour_cases(renderer, layer) -> tuple[str | None, QColor | None, str]:

    arms, rest, first, reads = _classes(renderer, layer)
    if not arms:
        return None, first, reads
    tail = f" ELSE {_quoted(rest)}" if rest is not None else ""
    return ("CASE " + " ".join(f"WHEN {test} THEN {_quoted(colour)}" for test, colour in arms) + tail + " END",
            first, reads)


def line_width_px(layer) -> float:


    from qgis.core import QgsLineSymbol, QgsUnitTypes

    millimetres = enum_value((Qgis, "RenderUnit.Millimeters"), (QgsUnitTypes, "RenderMillimeters"))
    renderer = layer.renderer()
    for symbol in renderer.symbols(QgsRenderContext()) if renderer is not None else []:
        if isinstance(symbol, QgsLineSymbol) and symbol.outputUnit() == millimetres:
            return max(1.0, round(symbol.width() * 96.0 / 25.4, 1))
    return 2.0


def _outline(renderer) -> tuple[QColor | None, float | None]:

    symbols = renderer.symbols(QgsRenderContext()) if renderer is not None else []
    for symbol in symbols:
        for index in range(symbol.symbolLayerCount()):
            part = symbol.symbolLayer(index)
            if hasattr(part, "strokeColor") and hasattr(part, "strokeWidth") and part.strokeStyle() != 0:
                return QColor(part.strokeColor()), float(part.strokeWidth())
    return None, None


def vector_renderer(layer):



    renderer = layer.renderer3D() if hasattr(layer, "renderer3D") else None
    if renderer is None or renderer.type() != "vector":
        return None
    from qgis._3d import QgsVectorLayer3DRenderer
    from qgis.PyQt import sip

    return sip.cast(renderer, QgsVectorLayer3DRenderer)




SYMBOL_CLASSES = {"point": "QgsPoint3DSymbol", "line": "QgsLine3DSymbol", "polygon": "QgsPolygon3DSymbol"}


def typed_symbol(symbol):

    import qgis._3d as q3d
    from qgis.PyQt import sip

    name = SYMBOL_CLASSES.get(symbol.type())
    return sip.cast(symbol, getattr(q3d, name)) if name else symbol


def polygon_symbol(layer):

    renderer = vector_renderer(layer)
    symbol = renderer.symbol() if renderer is not None else None
    return symbol if symbol is not None and symbol.type() == "polygon" else None


def kept_renderer(layer, kind: str | None = None) -> tuple:




    renderer = layer.renderer3D() if hasattr(layer, "renderer3D") else None
    if renderer is None:
        return None, []
    if renderer.type() == "vector":
        clone = vector_renderer(layer).clone()
        symbols = [clone.symbol()]
    elif renderer.type() == "rulebased":
        from qgis._3d import QgsRuleBased3DRenderer
        from qgis.PyQt import sip

        clone = sip.cast(renderer, QgsRuleBased3DRenderer).clone()
        symbols = [rule.symbol() for rule in clone.rootRule().descendants() if rule.symbol() is not None]
    else:
        return None, []
    kinds = {symbol.type() for symbol in symbols if symbol is not None}
    if len(kinds) != 1 or None in symbols or (kind is not None and kinds != {kind}) or (
            renderer.type() == "rulebased" and kinds == {"polygon"}):
        return None, []
    return clone, [typed_symbol(symbol) for symbol in symbols]


def material_access(symbol) -> tuple:


    return (getattr(symbol, "materialSettings", None) or symbol.material,
            getattr(symbol, "setMaterialSettings", None) or symbol.setMaterial)


def _with_colours(material, cases):






    from qgis._3d import QgsPhongMaterialSettings
    from qgis.core import QgsPropertyDefinition, QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    document = QDomDocument()
    element = document.createElement("material")
    material.writeXml(element, QgsReadWriteContext())
    held = element.firstChildElement("data-defined-properties")
    if held.isNull():
        return material
    colours = QgsPropertyCollection()
    colours.setProperty(0, QgsProperty.fromExpression(cases))
    colours.setProperty(1, QgsProperty.fromExpression(f"darker({cases}, 200)"))
    template = getattr(QgsPropertyDefinition, "StandardPropertyTemplate", QgsPropertyDefinition).ColorNoAlpha
    written = document.createElement("data-defined-properties")
    colours.writeXml(written, {0: QgsPropertyDefinition("diffuse", "Diffuse", template),
                               1: QgsPropertyDefinition("ambient", "Ambient", template)})
    element.replaceChild(written, held)
    painted = QgsPhongMaterialSettings()
    painted.readXml(element, QgsReadWriteContext())
    return painted


def _material_like(kept, colour: QColor, ambient: QColor):

    from qgis._3d import QgsPhongMaterialSettings

    material = QgsPhongMaterialSettings()
    for name in ("Specular", "Shininess", "Opacity"):
        if hasattr(kept, name[0].lower() + name[1:]) and hasattr(material, "set" + name):
            getattr(material, "set" + name)(getattr(kept, name[0].lower() + name[1:])())
    material.setDiffuse(colour)
    material.setAmbient(ambient)
    return material


def painted_renderer(symbol, layer) -> tuple:





    from qgis._3d import QgsRuleBased3DRenderer, QgsVectorLayer3DRenderer


    held = symbol
    symbol = typed_symbol(held)
    arms, rest, first, reads = _classes(layer.renderer(), layer)
    kept = material_access(symbol)[0]()

    def coloured(owned, colour):
        target, colour = typed_symbol(owned), QColor(colour)
        if target.type() == "line" and target.renderAsSimpleLines():

            from qgis._3d import QgsSimpleLineMaterialSettings

            material = QgsSimpleLineMaterialSettings()
            material.setAmbient(colour)
        else:
            material = _material_like(kept, colour, colour.darker(200))
        material_access(target)[1](material)
        return owned

    from ..core import tool_rules

    fallback_3d = str(tool_rules.section("cartography").get("default_3d_color") or "#a0a0a0")
    base = QColor(first) if first is not None else QColor(fallback_3d)
    facts = {"color_from": reads, "color": base.name()}
    if not arms:
        return QgsVectorLayer3DRenderer(coloured(held, base)), facts
    root = QgsRuleBased3DRenderer.Rule(None)
    for test, colour in arms:
        copy = coloured(symbol.clone(), colour)
        root.appendChild(QgsRuleBased3DRenderer.Rule(copy, test, QColor(colour).name()))
    if rest is not None:
        copy = coloured(symbol.clone(), rest)
        others = " OR ".join(f"({test})" for test, _ in arms)
        root.appendChild(QgsRuleBased3DRenderer.Rule(copy, f"NOT coalesce({others}, FALSE)", QColor(rest).name()))
    facts["rules"] = len(arms) + (rest is not None)
    return QgsRuleBased3DRenderer(root), facts


def paint(symbol, layer) -> dict:

    from qgis._3d import QgsAbstractMaterialSettings


    symbol = typed_symbol(symbol)
    renderer = layer.renderer()
    cases, first, reads = _colour_cases(renderer, layer)




    from ..core import tool_rules

    read_material, hand_material = material_access(symbol)
    fallback_3d = str(tool_rules.section("cartography").get("default_3d_color") or "#a0a0a0")
    base = QColor(first) if first is not None else QColor(fallback_3d)
    material = _material_like(read_material(), base, base.darker(200))
    facts = {"color_from": reads, "color": base.name()}


    if hasattr(material, "setDataDefinedProperties"):
        colours = QgsPropertyCollection(material.dataDefinedProperties())
        for key in (QgsAbstractMaterialSettings.Property.Diffuse, QgsAbstractMaterialSettings.Property.Ambient):
            colours.setProperty(key, QgsProperty())
        if cases:
            colours.setProperty(QgsAbstractMaterialSettings.Property.Diffuse, QgsProperty.fromExpression(cases))
            colours.setProperty(QgsAbstractMaterialSettings.Property.Ambient,
                                QgsProperty.fromExpression(f"darker({cases}, 200)"))
        material.setDataDefinedProperties(colours)
    elif cases:
        material = _with_colours(material, cases)
    hand_material(material)
    edge, width_mm = _outline(renderer)
    if edge is not None and hasattr(symbol, "setEdgesEnabled"):
        symbol.setEdgesEnabled(True)
        symbol.setEdgeColor(edge)

        symbol.setEdgeWidth(max(1.0, round(width_mm * 96.0 / 25.4, 1)))
        facts["edges"] = {"color": edge.name(), "width_px": symbol.edgeWidth()}
    return facts


def colour_from_2d(layer) -> dict | None:


    renderer, symbols = kept_renderer(layer)
    if renderer is None:
        return None
    if symbols[0].type() == "polygon":
        facts = paint(symbols[0], layer)
    else:
        renderer, facts = painted_renderer(symbols[0].clone(), layer)
    layer.setRenderer3D(renderer)
    layer.triggerRepaint()
    return facts


def _roof(layer):

    from qgis._3d import QgsPolygon3DSymbol
    from qgis.core import QgsAbstract3DSymbol
    from qgis.PyQt import sip

    symbol = polygon_symbol(layer)
    if symbol is None:
        return None
    symbol = sip.cast(symbol, QgsPolygon3DSymbol)

    collection = QgsPropertyCollection(symbol.dataDefinedProperties())
    height = QgsProperty(collection.property(QgsAbstract3DSymbol.Property.ExtrusionHeight))
    if height.isActive():
        text = height.expressionString() or QgsExpression.quotedColumnRef(height.field())
        return f"({text}) + {symbol.offset()!r}"
    return f"{symbol.extrusionHeight() + symbol.offset()!r}"


def float_height(layer, fids) -> float:


    roof_text = _roof(layer)
    top = 0.0
    if roof_text and fids:
        roof = QgsExpression(roof_text)
        context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        roof.prepare(context)
        for feature in layer.getFeatures(QgsFeatureRequest().setFilterFids(list(fids))):
            context.setFeature(feature)
            try:
                top = max(top, float(roof.evaluate(context)))
            except (TypeError, ValueError):
                pass
    return round(top + max(15.0, top * 0.08), 1)


def refloat_labels(layers) -> list:



    from qgis._3d import QgsAnnotationLayer3DRenderer
    from qgis.PyQt import sip

    moved = []
    project = QgsProject.instance()
    for notes in layers:
        if not isinstance(notes, QgsAnnotationLayer) or not notes.customProperty(LABELS_PROPERTY):
            continue
        source = project.mapLayer(str(notes.customProperty(LABELS_PROPERTY)))
        current = notes.renderer3D()
        if source is None or current is None:
            continue
        current = sip.cast(current, QgsAnnotationLayer3DRenderer)
        try:
            fids = [int(fid) for fid in str(notes.customProperty(FIDS_PROPERTY) or "").split(",") if fid]
        except ValueError:
            continue
        height = float_height(source, fids)
        if abs(height - current.zOffset()) < 0.05:
            continue
        floating = current.clone()
        floating.setZOffset(height)
        notes.setRenderer3D(floating)
        moved.append({"layer": notes.name(), "height_above_ground_m": height})
    return moved


def float_labels(layer) -> dict:

    try:
        from qgis._3d import QgsAnnotationLayer3DRenderer
    except ImportError:
        QgsAnnotationLayer3DRenderer = None
    if QgsAnnotationLayer3DRenderer is None:
        return tool_error("This QGIS draws no text in a 3D view: annotation texts in 3D arrived in QGIS 4.0.",
                          "UNSUPPORTED_QGIS_VERSION", hint="style3d_labels_2d_only")
    labeling = layer.labeling()
    if labeling is None or labeling.type() != "simple":
        return tool_error("in_3d reads one set of labels; this layer's labels are rule-based.", "INVALID_ARGS",
                          hint="style3d_labels_simple")
    settings = QgsPalLayerSettings(labeling.settings())
    text = settings.fieldName if settings.isExpression else QgsExpression.quotedColumnRef(settings.fieldName)
    label = QgsExpression(text)
    properties = QgsPropertyCollection(settings.dataDefinedProperties())
    show = QgsProperty(properties.property(QgsPalLayerSettings.Property.Show))
    shown = QgsExpression(show.expressionString()) if show.isActive() and show.expressionString() else None
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    for expression in (label, shown):
        if expression is not None:
            expression.prepare(context)
    points, fids = [], []


    request = QgsFeatureRequest()
    request.setExpressionContext(context)
    if shown is not None:
        request.setFilterExpression(show.expressionString())
    wanted = set(label.referencedColumns()) | (set(shown.referencedColumns()) if shown is not None else set())
    if QgsFeatureRequest.ALL_ATTRIBUTES not in wanted:
        request.setSubsetOfAttributes(sorted(wanted), layer.fields())
    for feature in layer.getFeatures(request):
        context.setFeature(feature)
        if shown is not None and not shown.evaluate(context):
            continue
        name = label.evaluate(context)
        if name is None or str(name) == "" or feature.geometry().isEmpty():
            continue
        points.append((str(name), feature.geometry().pointOnSurface().asPoint()))
        fids.append(feature.id())
        if len(points) > MAX_FLOATING:
            return tool_error(f"More than {MAX_FLOATING} labels would float in 3D.", "INVALID_ARGS",
                              hint="style3d_labels_show_filter")
    project = QgsProject.instance()
    name = f"{layer.name()} labels 3D"
    remove_layers([old.id() for old in project.mapLayers().values()
                   if isinstance(old, QgsAnnotationLayer) and old.customProperty(LABELS_PROPERTY) == layer.id()])
    notes = QgsAnnotationLayer(name, QgsAnnotationLayer.LayerOptions(project.transformContext()))
    notes.setCrs(layer.crs())
    notes.setCustomProperty(LABELS_PROPERTY, layer.id())
    notes.setCustomProperty(FIDS_PROPERTY, ",".join(str(fid) for fid in fids))
    text_format = settings.format()
    for words, point in points:
        item = QgsAnnotationPointTextItem(words, point)
        item.setFormat(text_format)
        notes.addItem(item)
    height = float_height(layer, fids)
    floating = QgsAnnotationLayer3DRenderer()
    floating.setAltitudeClamping(Qgis.AltitudeClamping.Relative)
    floating.setZOffset(height)



    floating.setShowCalloutLines(False)
    floating.setTextFormat(text_format)
    notes.setRenderer3D(floating)
    project.addMapLayer(notes)
    layer.setLabelsEnabled(False)
    layer.triggerRepaint()
    return {"layer": name, "labels": len(points), "height_above_ground_m": height,
            "layer_labels": "off: the annotation layer draws each name in 2D and in 3D"}
