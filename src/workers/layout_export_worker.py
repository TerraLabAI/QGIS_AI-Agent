# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import json
import os
import sys
import time
import traceback


def _write(path: str, value: dict) -> None:
    temporary = path + ".partial"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=True, default=str)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)








_TOLERANCE_PX = 1.0

_MIN_VERTICES = 50_000


def _simplified_for_print(project, layout, dpi: int, folder: str) -> list:



    from qgis.core import (
        QgsDistanceArea,
        QgsFeature,
        QgsLayoutItemMap,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )

    scales: dict = {}
    for item in layout.items():
        if not isinstance(item, QgsLayoutItemMap):
            continue
        if item.keepLayerSet():
            layers = item.layers()
        elif item.followVisibilityPreset():
            layers = project.mapThemeCollection().mapThemeVisibleLayers(item.followVisibilityPresetName())
        else:
            layers = project.layerTreeRoot().checkedLayers()
        for layer in layers:
            if layer is not None:
                scales[layer.id()] = min(scales.get(layer.id(), float("inf")), item.scale())
    done = []
    for layer_id, scale in scales.items():
        layer = project.mapLayer(layer_id)
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not scale or scale == float("inf"):
            continue
        if _type_name(layer.geometryType()) not in ("Line", "LineGeometry", "Polygon", "PolygonGeometry"):
            continue
        ground_m = scale * 0.0254 / dpi * _TOLERANCE_PX
        tolerance = ground_m
        if layer.crs().isGeographic():


            middle = layer.extent().center()
            measure = QgsDistanceArea()
            measure.setSourceCrs(layer.crs(), project.transformContext())
            measure.setEllipsoid("WGS84")
            degree = measure.measureLine(middle, middle.__class__(middle.x() + 1.0, middle.y()))
            if not degree:
                continue
            tolerance = ground_m / degree
        provider_fields = layer.dataProvider().fields()
        names = [provider_fields.at(i).name() for i in range(provider_fields.count())]
        before = after = 0
        kept = []
        for feature in layer.getFeatures():
            geometry = feature.geometry()
            out = QgsFeature(provider_fields)
            out.setAttributes([feature[name] for name in names])
            if geometry is not None and not geometry.isEmpty():
                small = geometry.simplify(tolerance)
                if small is None or small.isEmpty():
                    small = geometry
                before += _vertices(geometry)
                after += _vertices(small)
                out.setGeometry(small)
            kept.append(out)
        if before < _MIN_VERTICES or after > before * 0.8:
            continue
        target = os.path.join(folder, f"print-{len(done)}.gpkg")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = "features"
        writer = QgsVectorFileWriter.create(target, provider_fields, layer.wkbType(), layer.crs(),
                                            project.transformContext(), options)
        if writer is None or _type_name(writer.hasError()) != "NoError":
            continue
        writer.addFeatures(kept)
        del writer
        layer.setDataSource(f"{target}|layername=features", layer.name(), "ogr")
        if not layer.isValid():
            continue
        done.append({"layer": layer.name(), "vertices_before": before, "vertices_after": after,
                     "tolerance_px": _TOLERANCE_PX})
    return done


def _type_name(value) -> str:

    name = getattr(value, "name", None)
    if isinstance(name, str):
        return name
    from qgis.core import QgsVectorFileWriter, QgsWkbTypes

    for holder in (QgsWkbTypes, QgsVectorFileWriter):
        for key in ("LineGeometry", "PolygonGeometry", "NoError"):
            if getattr(holder, key, object()) == value:
                return key
    return ""


def _vertices(geometry) -> int:
    try:
        return int(geometry.constGet().nCoordinates())
    except (AttributeError, RuntimeError):
        return 0


def _layout_from_file(project, path: str):


    from qgis.core import QgsPrintLayout, QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    document = QDomDocument()
    with open(path, encoding="utf-8") as handle:
        document.setContent(handle.read())
    layout = QgsPrintLayout(project)
    if not layout.readXml(document.documentElement(), document, QgsReadWriteContext()):
        return None
    return layout


def _apply(export_settings, changed) -> None:


    for name, value in (changed or {}).items():
        if isinstance(value, dict):
            value = type(getattr(export_settings, name))(value["enum"])
        setattr(export_settings, name, value)


def _read_flags() -> tuple:



    from qgis.core import Qgis

    kind = getattr(Qgis, "ProjectReadFlag", None)
    flags = None
    for name in ("TrustLayerMetadata", "DontLoad3DViews", "DontStoreOriginalStyles", "DontUpgradeAnnotations"):
        member = getattr(kind, name, None)
        if member is not None:
            flags = member if flags is None else flags | member
    return () if flags is None else (flags,)





_PANEL_SECTIONS = frozenset({"layer-tree-group", "layerorder", "legend", "visibility-presets",
                             "snapping-settings", "ProjectGpsSettings", "projectlayers"})


def _prune(path: str, keep: list) -> int:







    import xml.etree.ElementTree as ET  # nosec B405
    from xml.sax.saxutils import escape, quoteattr  # nosec B406

    tree = ET.parse(path)  # nosec B314
    root = tree.getroot()
    layers = root.find("projectlayers")
    top_tree = root.find("layer-tree-group")
    if layers is None or top_tree is None or any(node.get("embedded") for node in top_tree.iter()):
        return 0
    elements = {}
    for element in layers.findall("maplayer"):
        layer_id = (element.findtext("id") or "").strip()
        if layer_id:
            elements[layer_id] = element
    kept = {layer_id for layer_id in keep if layer_id in elements}
    elsewhere = "".join(ET.tostring(child, encoding="unicode") for child in root
                        if child.tag not in _PANEL_SECTIONS)
    text = elsewhere + "".join(ET.tostring(elements[layer_id], encoding="unicode") for layer_id in kept)
    while True:
        named = set()
        for layer_id, element in elements.items():
            if layer_id in kept:
                continue
            name = element.findtext("layername") or ""
            if layer_id in text or (name and (escape(name) in text or quoteattr(name)[1:-1] in text)):
                named.add(layer_id)
        if not named:
            break
        kept |= named
        text += "".join(ET.tostring(elements[layer_id], encoding="unicode") for layer_id in named)
    dropped = set(elements) - kept
    if not dropped:
        return 0
    for layer_id in dropped:
        layers.remove(elements[layer_id])
    for group in [top_tree, *top_tree.iter("layer-tree-group")]:
        for node in list(group.findall("layer-tree-layer")):
            if node.get("id") in dropped:
                group.remove(node)

    tree.write(path + ".pruned", encoding="utf-8", xml_declaration=True)
    os.replace(path + ".pruned", path)
    return len(dropped)


def _export(job: dict, held: dict) -> dict:
    started = time.monotonic()
    from qgis.core import QgsLayoutExporter, QgsProject, QgsSettings

    settings = QgsSettings()
    for key, value in {**(job.get("settings") or {}), **held}.items():
        settings.setValue(key, value)
    project = QgsProject.instance()

    pruned = 0
    if job.get("keep_layers") and not job.get("layout_xml"):
        try:
            pruned = _prune(job["project_path"], job["keep_layers"])
        except Exception:  # noqa: BLE001
            pruned = 0
    if not project.read(job["project_path"], *_read_flags()):
        return {"ok": False, "error": f"the project copy did not open: {project.error()}"}
    read = time.monotonic()
    if job.get("layout_xml"):
        layout = _layout_from_file(project, job["layout_xml"])
    else:
        layout = project.layoutManager().layoutByName(job["layout_name"])
    if layout is None:
        return {"ok": False, "error": f"layout {job['layout_name']!r} is not in the project copy"}
    fmt, path, dpi = job["format"], job["output_path"], int(job["dpi"])
    simplified = []
    if job.get("simplify_for_print", True):
        simplified = _simplified_for_print(project, layout, dpi, os.path.dirname(job["project_path"]))
    simplified_at = time.monotonic()
    exporter = QgsLayoutExporter(layout)
    if job.get("page_image"):

        from qgis.PyQt.QtCore import QSize

        index, width, height = (int(value) for value in job["page_image"])
        image = exporter.renderPageToImage(index, QSize(width, height), 0)
        saved = not image.isNull() and image.save(path, "PNG")
        return {"ok": bool(saved), "error": "" if saved else "the page did not draw", "simplified": simplified,
                "layers_left_out": pruned,
                "read_s": round(read - started, 2), "simplify_s": round(simplified_at - read, 2),
                "export_s": round(time.monotonic() - simplified_at, 2)}
    if fmt == "pdf":
        export_settings = QgsLayoutExporter.PdfExportSettings()
        export_settings.dpi = dpi
        for flag in ("appendGeoreference", "forceVectorOutput"):
            if job.get(flag) and hasattr(export_settings, flag):
                setattr(export_settings, flag, True)
        _apply(export_settings, job.get("export_settings"))
        result = exporter.exportToPdf(path, export_settings)
    elif fmt == "svg":
        export_settings = QgsLayoutExporter.SvgExportSettings()
        export_settings.dpi = dpi
        result = exporter.exportToSvg(path, export_settings)
    else:
        export_settings = QgsLayoutExporter.ImageExportSettings()
        export_settings.dpi = dpi
        _apply(export_settings, job.get("export_settings"))
        result = exporter.exportToImage(path, export_settings)
    message = exporter.errorMessage() if hasattr(exporter, "errorMessage") else ""
    return {"ok": True, "result": int(getattr(result, "value", result)), "error_text": str(message or ""),
            "simplified": simplified, "layers_left_out": pruned, "read_s": round(read - started, 2),
            "simplify_s": round(simplified_at - read, 2), "export_s": round(time.monotonic() - simplified_at, 2)}


def _spare_job():


    line = sys.stdin.readline()
    if not line.strip():
        return None
    job_path, status_path, held = json.loads(line)
    os.chdir(os.path.dirname(job_path))
    return job_path, status_path, held or {}


def main() -> int:
    spare = sys.argv[1:] == ["--spare"]
    status_path = "" if spare else sys.argv[2]
    try:
        if spare:
            held = {}
        else:
            job_path = sys.argv[1]


            held = json.loads(os.environ.pop("QGIS_AI_AGENT_LAYOUT_SETTINGS", "") or "{}")
        from qgis.core import QgsApplication

        started = time.monotonic()
        application = QgsApplication([], False)
        QgsApplication.initQgis()
        try:
            if spare:
                taken = _spare_job()
                if taken is None:
                    return 0
                job_path, status_path, held = taken
                started = time.monotonic()
            with open(job_path, encoding="utf-8") as handle:
                job = json.load(handle)
            report = _export(job, held)
            report["init_s"] = round(time.monotonic() - started - report.get("read_s", 0)
                                     - report.get("simplify_s", 0) - report.get("export_s", 0), 2)
            _write(status_path, report)
        finally:
            try:
                QgsApplication.exitQgis()
            except Exception:  # nosec B110
                pass
            del application
    except Exception as exc:  # noqa: BLE001
        if status_path:
            _write(status_path, {"ok": False, "error": str(exc), "trace": traceback.format_exc()[-1500:]})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
