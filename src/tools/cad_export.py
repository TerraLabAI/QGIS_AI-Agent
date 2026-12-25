# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




















from __future__ import annotations

import codecs
import os
import re

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDxfExport,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRenderer,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsGraduatedSymbolRenderer,
    QgsMapSettings,
    QgsProject,
    QgsRectangle,
    QgsRenderContext,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QBuffer, QIODevice

from ..core import limits
from ..core.context_layers import crs_units
from ..core.layer_order import source_gone
from ..core.qt_compat import enum_member
from ..core.tool_registry import tool_error
from ._compat import enum_value
from ._layers import resolve_layer, source_gone_error
from .layer_files import discard_staged_write, publish_staged_write, release_layers_at_path, staging_path



CODE_PAGES = {
    "cp1252": "ANSI_1252", "cp1250": "ANSI_1250", "cp1251": "ANSI_1251", "cp1253": "ANSI_1253",
    "cp1254": "ANSI_1254", "cp1255": "ANSI_1255", "cp1256": "ANSI_1256", "cp1257": "ANSI_1257",
    "cp1258": "ANSI_1258", "cp874": "ANSI_874", "cp932": "ANSI_932", "gbk": "ANSI_936",
    "cp949": "ANSI_949", "cp950": "ANSI_950",
}


_SUPERSETS = {"euc_kr": "cp949", "shift_jis": "cp932", "gb2312": "gbk", "big5": "cp950",
              "iso8859-1": "cp1252", "tis-620": "cp874"}


AUTO_ORDER = ("cp1252", "cp1250", "cp1251", "cp1253", "cp1254", "cp1255", "cp1256", "cp1257",
              "cp1258", "cp874", "cp932", "cp949", "gbk", "cp950")
_CODEPAGE_LINE = re.compile(rb"(\$DWGCODEPAGE\r?\n[ \t]*3\r?\n)[^\r\n]*")
_DEFAULT_SCALE = 1000.0
_MIN_SCALE = 10.0


def _escape_unicode(error):

    return "".join(f"\\U+{ord(char):04X}" for char in error.object[error.start:error.end]), error.end


codecs.register_error("ai_agent_dxf_unicode", _escape_unicode)


def code_page(name: str) -> str | None:

    text = str(name or "").strip().lower()
    match = re.fullmatch(r"ansi[_-]?(\d+)", text)
    if match:
        text = "cp" + match.group(1)
    try:
        codec = codecs.lookup(text).name
    except LookupError:
        return None
    codec = _SUPERSETS.get(codec, codec)
    return codec if codec in CODE_PAGES else None


def _symbology_scale() -> float:

    try:
        from qgis.utils import iface

        scale = float(iface.mapCanvas().scale()) if iface is not None else 0.0
    except Exception:  # noqa: BLE001
        scale = 0.0


    return scale if scale >= _MIN_SCALE else _DEFAULT_SCALE


def _outline_renderer(layer):

    color, width = "0,0,0,255", "0.26"
    try:
        symbols = layer.renderer().symbols(QgsRenderContext()) if layer.renderer() else []
        first = symbols[0].symbolLayer(0) if symbols and symbols[0].symbolLayerCount() else None
        if first is not None and hasattr(first, "strokeColor"):
            stroke = first.strokeColor()
            color = f"{stroke.red()},{stroke.green()},{stroke.blue()},255"
            width = str(first.strokeWidth() or 0.26)
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
        {"style": "no", "outline_color": color, "outline_width": width, "outline_style": "solid"}))


def _not_drawn(layer, request: QgsFeatureRequest) -> int:


    if layer.renderer() is None:
        return 0
    renderer = layer.renderer().clone()
    context = QgsRenderContext()
    context.setExpressionContext(QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer)))
    renderer.startRender(context, layer.fields())
    try:
        read = QgsFeatureRequest(request)
        read.setSubsetOfAttributes(renderer.usedAttributes(context), layer.fields())
        if not renderer.filterNeedsGeometry():
            read.setFlags(read.flags() | enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
        missing = 0
        for feature in layer.getFeatures(read):
            context.expressionContext().setFeature(feature)
            missing += not renderer.willRenderFeature(feature, context)
        return missing
    finally:
        renderer.stopRender(context)


def _every_class_on(renderer):

    clone = renderer.clone()
    if isinstance(clone, QgsCategorizedSymbolRenderer):
        for index in range(len(clone.categories())):
            clone.updateCategoryRenderState(index, True)
    elif isinstance(clone, QgsGraduatedSymbolRenderer):
        for index in range(len(clone.ranges())):
            clone.updateRangeRenderState(index, True)
    elif isinstance(clone, QgsRuleBasedRenderer):
        for rule in clone.rootRule().descendants():
            rule.setActive(True)
    return clone


def _drawing_every_feature(layer, source, copy, request: QgsFeatureRequest):




    left_out = _not_drawn(source, request)
    if not left_out:
        return source, copy, {}
    if copy is None:
        copy = layer.materialize(request)
        copy.setName(layer.name())
        if layer.labeling() is not None:
            copy.setLabeling(layer.labeling().clone())
        copy.setLabelsEnabled(layer.labelsEnabled())
        source = copy
    copy.setRenderer(_every_class_on(source.renderer()))
    note = {"features_not_drawn_by_style": left_out,
            "style_note": f"The layer's style draws {left_out} of these features with no symbol (a hidden class), and "
                          "QGIS's DXF writer leaves such features out, so the drawing used the style with every class "
                          "switched on. The layer's own style is unchanged."}
    if _not_drawn(copy, QgsFeatureRequest()):
        copy.setRenderer(QgsFeatureRenderer.defaultRenderer(QgsWkbTypes.geometryType(layer.wkbType())))
        note["style_note"] = (f"The layer's style draws {left_out} of these features with no symbol, and QGIS's DXF "
                              "writer leaves such features out, so every feature was drawn with one default symbol: "
                              "the drawing does not carry the style's classes. The layer's own style is unchanged.")
    return source, copy, note


def _export_source(layer, selected_only: bool, polygons_as_lines: bool):

    is_polygon = QgsWkbTypes.geometryType(layer.wkbType()) == enum_member(
        QgsWkbTypes, "GeometryType", "PolygonGeometry")
    lines = polygons_as_lines and is_polygon
    request = QgsFeatureRequest()
    if selected_only:
        request.setFilterFids(layer.selectedFeatureIds())
    if not selected_only and not lines:
        return _drawing_every_feature(layer, layer, None, request)
    copy = layer.materialize(request)
    copy.setName(layer.name())
    if layer.labeling() is not None:
        copy.setLabeling(layer.labeling().clone())
    copy.setLabelsEnabled(layer.labelsEnabled())
    if lines:
        copy.setRenderer(_outline_renderer(layer))
    elif layer.renderer() is not None:
        copy.setRenderer(layer.renderer().clone())
    return _drawing_every_feature(layer, copy, copy, QgsFeatureRequest())


def _readback(path: str) -> dict:




    try:
        from osgeo import ogr

        dataset = ogr.Open(path, 0)
    except Exception:  # noqa: BLE001
        return {}
    if dataset is None:
        return {}
    entities = texts = hatches = 0
    cad_layers: set[str] = set()
    samples: list[str] = []
    extent = None
    try:
        table = dataset.GetLayer(0)


        try:
            west, east, south, north = table.GetExtent(True)
            extent = [round(west, 3), round(south, 3), round(east, 3), round(north, 3)]
        except Exception:  # noqa: BLE001
            extent = None
        definition = table.GetLayerDefn()
        sub_idx = definition.GetFieldIndex("SubClasses")
        text_idx = definition.GetFieldIndex("Text")
        layer_idx = definition.GetFieldIndex("Layer")
        table.SetIgnoredFields(["OGR_GEOMETRY"])
        for feature in table:
            entities += 1
            sub = str(feature.GetField(sub_idx) or "") if sub_idx >= 0 else ""
            text = feature.GetField(text_idx) if text_idx >= 0 else None
            if "Hatch" in sub:
                hatches += 1
            elif "Text" in sub and text:
                texts += 1
                if len(samples) < 3:
                    samples.append(str(text)[:60])
            if layer_idx >= 0:
                cad_layer = feature.GetField(layer_idx)
                if cad_layer:
                    cad_layers.add(str(cad_layer))
    finally:
        dataset = None  # noqa: F841
    found = {"extent_in_file": extent} if extent else {}
    return {**found, "entities": entities, "labels_in_file": texts, "label_samples": samples, "hatches": hatches,
            "cad_layers": sorted(cad_layers)[:20], "cad_layer_count": len(cad_layers)}


def export_dxf(layer, path: str, args: dict) -> dict:


    asked = str(args.get("encoding") or "").strip()
    codec = code_page(asked) if asked else None
    if asked and codec is None:
        return tool_error(
            f"'{asked}' is not a DXF code page.", "INVALID_ARGS", hint="cad_encoding_unknown")
    if source_gone(layer):
        return source_gone_error(layer)
    selected_only = bool(args.get("selected_only", False))
    count = layer.selectedFeatureCount() if selected_only else layer.featureCount()
    if selected_only and count == 0:
        return tool_error(f"Nothing is selected in '{layer.name()}'.", "INVALID_ARGS",
                          hint="cad_nothing_selected")
    ceiling = int(limits.current("SYNC_FEATURE_LOOP_MAX"))
    if count > ceiling:
        return tool_error(
            f"'{layer.name()}' has {count} features to draw; a DXF export runs on QGIS's main thread and is "
            f"capped at {ceiling} here.", "INVALID_ARGS", hint="cad_over_ceiling")
    field = str(args.get("cad_layer_field") or "").strip()
    field_index = -1
    if field:
        field_index = layer.fields().lookupField(field)
        if field_index < 0:
            return tool_error(f"'{layer.name()}' has no field '{field}'.", "INVALID_ARGS",
                              f"Fields: {', '.join(layer.fields().names()[:30])}.")

    crs = QgsCoordinateReferenceSystem(args["crs"]) if args.get("crs") else layer.crs()
    if not crs.isValid():
        return tool_error(f"Invalid CRS: {args.get('crs') or layer.crs().authid()}", "INVALID_ARGS",
                          hint="cad_drawing_crs")
    polygons_as_lines = bool(args.get("polygons_as_lines", False))


    extras = []
    for name in args.get("extra_layers") or []:
        other = resolve_layer(str(name))
        if not isinstance(other, QgsVectorLayer):
            return tool_error(f"'{name}' is not a vector layer of this project.", "INVALID_ARGS",
                              hint="cad_extra_layer_missing", layer=str(name))
        if source_gone(other):
            return source_gone_error(other)
        if other.id() != layer.id() and all(other.id() != seen.id() for seen in extras):
            extras.append(other)
    count += sum(other.featureCount() for other in extras)
    if count > ceiling:
        return tool_error(
            f"These layers have {count} features to draw; a DXF export runs on QGIS's main thread and is "
            f"capped at {ceiling} here.", "INVALID_ARGS", hint="cad_over_ceiling")
    source, copy, style_note = _export_source(layer, selected_only, polygons_as_lines)
    drawn = [QgsDxfExport.DxfLayer(source, field_index)]
    copies = [copy]
    for other in extras:
        extra_source, extra_copy, _note = _export_source(other, False, polygons_as_lines)
        drawn.append(QgsDxfExport.DxfLayer(extra_source, other.fields().lookupField(field) if field else -1))
        copies.append(extra_copy)
    if extras:
        del extra_source, extra_copy

    dxf = QgsDxfExport()
    settings = QgsMapSettings()
    settings.setTransformContext(QgsProject.instance().transformContext())
    dxf.setMapSettings(settings)
    dxf.addLayers(drawn)
    scale = _symbology_scale()
    dxf.setSymbologyScale(scale)
    dxf.setSymbologyExport(enum_value((Qgis, "FeatureSymbologyExport.PerFeature"), (QgsDxfExport, "FeatureSymbology")))
    dxf.setDestinationCrs(crs)
    dxf.setForce2d(False)


    bounds = QgsRectangle()
    for part in drawn:
        part_extent = part.layer().extent()
        if part.layer().crs() != crs and crs.isValid():
            part_extent = QgsCoordinateTransform(part.layer().crs(), crs, QgsProject.instance()).transformBoundingBox(
                part_extent)
        bounds.combineExtentWith(part_extent)
    if not bounds.isNull() and (bounds.width() == 0 or bounds.height() == 0):
        bounds.grow(1.0)
        dxf.setExtent(bounds)
    buffer = QBuffer()
    buffer.open(enum_member(QIODevice, "OpenModeFlag", "WriteOnly"))
    result = dxf.writeToFile(buffer, "UTF-8")
    buffer.close()
    del copy, copies, drawn
    if result != enum_member(QgsDxfExport, "ExportResult", "Success"):
        return tool_error(f"QGIS's DXF writer refused the export ({result}).", "EXECUTION_FAILED",
                          hint="cad_writer_refused")
    try:
        text = bytes(buffer.data()).decode("utf-8")
    except UnicodeDecodeError as exc:
        return tool_error(f"QGIS wrote a DXF that is not UTF-8 ({exc}).", "EXECUTION_FAILED",
                          hint="cad_not_utf8")


    letters = "".join(sorted({char for char in text if ord(char) > 127}))


    chosen = codec or min(AUTO_ORDER, key=lambda page: sum(not _fits(char, page) for char in letters))
    missing = [char for char in letters if not _fits(char, chosen)]
    escaped = sum(text.count(char) for char in missing)
    body = text.encode(chosen, errors="ai_agent_dxf_unicode")
    body, found = _CODEPAGE_LINE.subn(lambda m: m.group(1) + CODE_PAGES[chosen].encode("ascii"), body, count=1)

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    released = release_layers_at_path(path, skip_ids={layer.id()})
    staging = staging_path(path)
    try:
        with open(staging, "wb") as handle:
            handle.write(body)
    except OSError as exc:
        discard_staged_write(staging)
        return tool_error(f"Could not write {path}: {exc}", "EXECUTION_FAILED",
                          hint="cad_write_failed")
    publish_error = publish_staged_write(staging, path)
    if publish_error:
        discard_staged_write(staging)
        return tool_error(f"The DXF was written but could not be put in place at {path}: {publish_error}",
                          "EXECUTION_FAILED", hint="cad_publish_failed")

    out = {"exported": path, "format": "DXF", "feature_count": count, "selected_only": selected_only,
           "crs": crs.authid() or crs.description(), "units": crs_units(crs),
           "encoding": chosen, "code_page": CODE_PAGES[chosen],
           "encoding_chosen": "asked" if codec else "first code page holding every string",
           "symbology_scale": round(scale), "polygons_as_lines": polygons_as_lines,
           "has_z": QgsWkbTypes.hasZ(layer.wkbType()), "labels_enabled": bool(layer.labelsEnabled()),
           "bytes": len(body)}
    if extras:
        out["layers_in_drawing"] = [layer.name()] + [other.name() for other in extras]
    if not found:
        out["warning"] = "The DXF header had no code page line, so readers will assume their own."
    if escaped:
        out["escaped_characters"] = escaped
        out["note"] = (f"{escaped} characters are not in {chosen}; they are written as AutoCAD \\U+ escapes, "
                       f"which AutoCAD and GDAL read back as the character.")
    out.update(style_note)
    if field:
        out["cad_layer_field"] = layer.fields().at(field_index).name()
    if crs.isGeographic():
        out["warning"] = f"The drawing is in {crs.authid()}, degrees: CAD reads the numbers as drawing units."
        out["warning_next_hint"] = "cad_degrees_use_projected"
    out.update(_readback(path))
    if not out.get("labels_in_file") and not layer.labelsEnabled():
        out["labels_note"] = "The layer has no labels switched on, so the drawing carries no text."
        out["labels_note_next_hint"] = "cad_labels_off"
    if released:
        out["replaced_layers"] = released
    return out


def _fits(text: str, page: str) -> bool:
    try:
        text.encode(page)
    except UnicodeEncodeError:
        return False
    return True
