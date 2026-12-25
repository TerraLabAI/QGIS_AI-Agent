# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import faulthandler
import json
import os
import sys
import time
import traceback


def _replace_retry(src: str, dst: str) -> None:

    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.03 * (2 ** attempt))


def _write(path: str, value: dict) -> None:
    temporary = path + ".partial"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=True, default=str)
        handle.flush()
        os.fsync(handle.fileno())
    _replace_retry(temporary, path)








_TOLERANCE_PX = 1.0

_MIN_VERTICES = 50_000


def _simplified_for_print(project, layout, dpi: int, folder: str) -> list:



    from qgis.core import (
        QgsDistanceArea,
        QgsFeature,
        QgsFeatureRequest,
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

        geom_only = QgsFeatureRequest().setSubsetOfAttributes([])
        total_vertices = 0
        for feature in layer.getFeatures(geom_only):
            geometry = feature.geometry()
            if geometry is not None and not geometry.isEmpty():
                total_vertices += _vertices(geometry)
                if total_vertices >= _MIN_VERTICES:
                    break
        if total_vertices < _MIN_VERTICES:
            continue
        provider_fields = layer.dataProvider().fields()
        layer_fields = layer.fields()
        same_schema = (
            layer_fields.count() == provider_fields.count()
            and all(layer_fields.at(i).name() == provider_fields.at(i).name()
                    for i in range(provider_fields.count()))
        )
        if same_schema:
            request = QgsFeatureRequest()
            indices = None
        else:
            indices = [layer_fields.indexOf(provider_fields.at(i).name())
                       for i in range(provider_fields.count())]
            request = QgsFeatureRequest().setSubsetOfAttributes([i for i in indices if i >= 0])
        target = os.path.join(folder, f"print-{len(done)}.gpkg")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = "features"
        if any(provider_fields.at(i).name().lower() == "fid" for i in range(provider_fields.count())):
            options.layerOptions = ["FID=gpkg_fid"]
        writer = QgsVectorFileWriter.create(target, provider_fields, layer.wkbType(), layer.crs(),
                                            project.transformContext(), options)
        if writer is None or _type_name(writer.hasError()) != "NoError":
            continue
        before = after = 0
        for feature in layer.getFeatures(request):
            geometry = feature.geometry()
            small = None
            if geometry is not None and not geometry.isEmpty():
                n_before = _vertices(geometry)
                before += n_before
                if n_before > 4:
                    small = geometry.simplify(tolerance)
                    if small is None or small.isEmpty():
                        small = geometry
                    after += _vertices(small)
                else:
                    small = geometry
                    after += n_before
            if same_schema:
                if small is not None:
                    feature.setGeometry(small)
                writer.addFeature(feature)
            else:
                out = QgsFeature(provider_fields)
                attrs = feature.attributes()
                out.setAttributes([attrs[i] if i >= 0 else None for i in indices])
                if small is not None:
                    out.setGeometry(small)
                writer.addFeature(out)
        del writer
        if before < _MIN_VERTICES or after > before * 0.8:
            try:
                os.remove(target)
            except OSError:
                pass
            continue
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
            if "enum" in value:
                value = type(getattr(export_settings, name))(value["enum"])
            elif "ints" in value:
                value = list(value["ints"])
            elif "qsize" in value:
                from qgis.PyQt.QtCore import QSize
                value = QSize(int(value["qsize"][0]), int(value["qsize"][1]))
            elif "margins" in value:
                from qgis.core import QgsMargins
                value = QgsMargins(*(float(x) for x in value["margins"]))
        setattr(export_settings, name, value)


def _read_flags() -> tuple:



    from qgis.core import Qgis, QgsProject

    kind = getattr(Qgis, "ProjectReadFlag", None)
    flags = None
    for name in ("TrustLayerMetadata", "DontLoad3DViews", "DontStoreOriginalStyles", "DontUpgradeAnnotations"):
        member = getattr(kind, name, None)
        if member is not None:
            flags = member if flags is None else flags | member
    if flags is None:
        return ()


    wrapper = getattr(Qgis, "ProjectReadFlags", None) or getattr(QgsProject, "ReadFlags", None)
    if wrapper is not None:
        try:
            flags = wrapper(flags)
        except (TypeError, ValueError):
            pass
    return (flags,)





_PANEL_SECTIONS = frozenset({"layer-tree-group", "layerorder", "legend", "visibility-presets",
                             "snapping-settings", "ProjectGpsSettings", "projectlayers"})


def _prune(path: str, keep: list | None, layout_name: str | None, stored: dict | None = None,
           unwritten: list | None = None) -> tuple:

















    import xml.etree.ElementTree as ET  # nosec B405

    tree = ET.parse(path)  # nosec B314
    root = tree.getroot()
    layouts = root.find("Layouts")
    other_layouts = [] if layouts is None else [
        element for element in layouts if layout_name is None or element.get("name") != layout_name]
    if layouts is not None and layout_name is not None and len(other_layouts) == len(layouts):
        other_layouts = []
    for element in other_layouts:
        layouts.remove(element)
    dropped = _unneeded_layers(root, keep) if keep else set()
    if dropped:
        layers = root.find("projectlayers")
        for element in list(layers.findall("maplayer")):
            if (element.findtext("id") or "").strip() in dropped:
                layers.remove(element)
        top_tree = root.find("layer-tree-group")
        for group in [top_tree, *top_tree.iter("layer-tree-group")]:
            for node in list(group.findall("layer-tree-layer")):
                if node.get("id") in dropped:
                    group.remove(node)
    moved = 0
    if unwritten and not dropped.issuperset(unwritten):
        raise LookupError("the page names a memory layer too large to write for it")
    for element in root.iterfind("projectlayers/maplayer") if stored else ():
        uri = stored.get((element.findtext("id") or "").strip())
        source, provider = element.find("datasource"), element.find("provider")
        if uri and source is not None and provider is not None and provider.text == "memory":
            source.text, provider.text = uri, "ogr"
            moved += 1
    if not dropped and not other_layouts and not moved:
        return 0, 0

    tree.write(path + ".pruned", encoding="utf-8", xml_declaration=True)
    _replace_retry(path + ".pruned", path)
    return len(dropped), len(other_layouts)


def _unneeded_layers(root, keep: list) -> set:

    import xml.etree.ElementTree as ET  # nosec B405
    from xml.sax.saxutils import escape, quoteattr  # nosec B406

    layers = root.find("projectlayers")
    top_tree = root.find("layer-tree-group")
    if layers is None or top_tree is None or any(node.get("embedded") for node in top_tree.iter()):
        return set()
    elements = {}
    for element in layers.findall("maplayer"):
        layer_id = (element.findtext("id") or "").strip()
        if layer_id:
            elements[layer_id] = element
    kept = {layer_id for layer_id in keep if layer_id in elements}
    needles = {}
    for layer_id, element in elements.items():
        if layer_id not in kept:
            name = element.findtext("layername") or ""
            needles[layer_id] = (layer_id, escape(name), quoteattr(name)[1:-1]) if name else (layer_id,)


    text = "".join(ET.tostring(child, encoding="unicode") for child in root if child.tag not in _PANEL_SECTIONS)
    text += "".join(ET.tostring(elements[layer_id], encoding="unicode") for layer_id in kept)
    while text and needles:
        named = [layer_id for layer_id, words in needles.items() if any(word in text for word in words)]
        for layer_id in named:
            del needles[layer_id]
        kept.update(named)
        text = "".join(ET.tostring(elements[layer_id], encoding="unicode") for layer_id in named)
    return set(needles)


def _export_atlas_in_worker(project, layout, fmt: str, path: str, dpi: int, atlas_job: dict,
                            started: float, read: float, simplified_at: float, pruned: tuple, simplified: list) -> dict:
    from qgis.core import QgsLayoutExporter

    atlas = layout.atlas()
    atlas.updateFeatures()
    message = ""
    if atlas_job.get("mode") == "one_pdf":
        export_settings = QgsLayoutExporter.PdfExportSettings()
        export_settings.dpi = dpi
        result, message = QgsLayoutExporter.exportToPdf(atlas, path, export_settings)
    else:
        os.makedirs(path, exist_ok=True)
        base = os.path.join(path, atlas_job.get("base_name") or "layout")
        if fmt == "pdf":
            export_settings = QgsLayoutExporter.PdfExportSettings()
            export_settings.dpi = dpi
            result, message = QgsLayoutExporter.exportToPdfs(atlas, base, export_settings)
        elif fmt == "svg":
            export_settings = QgsLayoutExporter.SvgExportSettings()
            export_settings.dpi = dpi
            result, message = QgsLayoutExporter.exportToSvg(atlas, base, export_settings)
        else:
            export_settings = QgsLayoutExporter.ImageExportSettings()
            export_settings.dpi = dpi
            result, message = QgsLayoutExporter.exportToImage(atlas, base, fmt, export_settings)
    return {"ok": True, "result": int(getattr(result, "value", result)), "error_text": str(message or ""),
            "simplified": simplified, "layers_left_out": pruned[0], "layouts_left_out": pruned[1],
            "read_s": round(read - started, 2),
            "simplify_s": round(simplified_at - read, 2), "export_s": round(time.monotonic() - simplified_at, 2)}


def _gdal_options(options: dict) -> None:


    if not options:
        return
    from osgeo import gdal

    for key, value in (options.get("global") or {}).items():
        gdal.SetConfigOption(key, value)
    per_path = getattr(gdal, "SetPathSpecificOption", None)
    if per_path is not None:
        for path, key, value in options.get("per_path") or []:
            per_path(path, key, value)


class _ReadClock:





    def __init__(self):
        self.at = time.monotonic()

        self.spans: list = []
        self.message = None

    def loading(self, message: str) -> None:
        self._next(str(message))

    def loaded(self, _done: int, _count: int) -> None:

        if self.message:
            self._next("")

    def _next(self, message) -> None:
        now = time.monotonic()
        self.spans.append((self.message, now - self.at))
        self.message, self.at = message, now

    def done(self, project) -> dict:
        self.spans.append((self.message, time.monotonic() - self.at))
        names = {}
        for layer in project.mapLayers().values():
            names.setdefault(layer.name(), layer.providerType())
        parts = {"before_layers_s": 0.0, "providers_s": {}, "between_layers_s": 0.0}
        for message, spent in self.spans:
            if message is None:
                parts["before_layers_s"] += spent
                continue
            if not message:
                parts["between_layers_s"] += spent
                continue

            known = [name for name in names if name and message.endswith(name)]
            key = (names[max(known, key=len)] if known else "") or "other"
            parts["providers_s"][key] = parts["providers_s"].get(key, 0.0) + spent
        parts["before_layers_s"] = round(parts["before_layers_s"], 2)
        parts["between_layers_s"] = round(parts["between_layers_s"], 2)
        parts["providers_s"] = {key: round(value, 2) for key, value in
                                sorted(parts["providers_s"].items(), key=lambda kv: -kv[1])}
        return parts


PHASE_SUFFIX = ".phase"


def _phase(status_path: str, name: str) -> None:


    try:
        with open(status_path + PHASE_SUFFIX, "w", encoding="utf-8") as handle:
            handle.write(name)
    except OSError:
        pass


def _note(text: str) -> None:

    try:
        print(text, file=sys.stderr)  # noqa: T201
    except (OSError, ValueError):
        pass


def _export(job: dict, held: dict, status_path: str = "") -> dict:
    started = time.monotonic()
    from qgis.core import QgsLayoutExporter, QgsProject, QgsSettings

    settings = QgsSettings()
    settings.setValue("qgis/enableMacros", "Never")
    for key, value in {**(job.get("settings") or {}), **held}.items():
        settings.setValue(key, value)
    try:
        _gdal_options(job.get("gdal") or {})
    except Exception as exc:  # noqa: BLE001
        _note(f"GDAL options not applied: {exc}")
    project = QgsProject.instance()
    if status_path:
        _phase(status_path, "read")

    try:
        pruned, layouts_pruned = _prune(job["project_path"], None if job.get("layout_xml") else job.get("keep_layers"),
                                        None if job.get("layout_xml") else job["layout_name"], job.get("stored"),
                                        job.get("unwritten"))
    except Exception as exc:  # noqa: BLE001
        if job.get("stored") or job.get("unwritten"):
            return {"ok": False, "error": f"the memory layers were not put in the project copy: {exc}"}
        pruned = layouts_pruned = 0
    prune_s = round(time.monotonic() - started, 2)
    try:
        clock = _ReadClock()
        project.loadingLayer.connect(clock.loading)
        project.layerLoaded.connect(clock.loaded)
    except Exception:  # noqa: BLE001
        clock = None
    read_flags = _read_flags()
    try:
        opened = project.read(job["project_path"], *read_flags)
    except TypeError:
        opened = project.read(job["project_path"])
    if not opened:
        return {"ok": False, "error": f"the project copy did not open: {project.error()}"}
    read = time.monotonic()
    read_parts = {"prune_s": prune_s}
    if clock is not None:
        try:
            read_parts.update(clock.done(project))
        except Exception as exc:  # noqa: BLE001
            _note(f"Project read not timed by part: {exc}")
    if job.get("layout_xml"):
        layout = _layout_from_file(project, job["layout_xml"])
    else:
        layout = project.layoutManager().layoutByName(job["layout_name"])
    if layout is None:
        return {"ok": False, "error": f"layout {job['layout_name']!r} is not in the project copy"}
    fmt, path, dpi = job["format"], job["output_path"], int(job["dpi"])
    simplified = []
    if status_path:
        _phase(status_path, "draw")
    if job.get("simplify_for_print", True) and not job.get("atlas"):
        simplified = _simplified_for_print(project, layout, dpi, os.path.dirname(job["project_path"]))
    simplified_at = time.monotonic()
    if job.get("atlas"):
        return {**_export_atlas_in_worker(
            project, layout, fmt, path, dpi, job["atlas"], started, read, simplified_at, (pruned, layouts_pruned),
            simplified),
            "read_parts_s": read_parts}
    exporter = QgsLayoutExporter(layout)
    if job.get("page_image"):

        from qgis.PyQt.QtCore import QSize

        index, width, height = (int(value) for value in job["page_image"])
        image = exporter.renderPageToImage(index, QSize(width, height), 0)
        saved = not image.isNull() and image.save(path, "PNG")
        return {"ok": bool(saved), "error": "" if saved else "the page did not draw", "simplified": simplified,
                "layers_left_out": pruned, "layouts_left_out": layouts_pruned, "read_parts_s": read_parts,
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
            "simplified": simplified, "layers_left_out": pruned, "layouts_left_out": layouts_pruned,
            "read_parts_s": read_parts,
            "read_s": round(read - started, 2),
            "simplify_s": round(simplified_at - read, 2), "export_s": round(time.monotonic() - simplified_at, 2)}


def _spare_job():


    line = sys.stdin.readline()
    if not line.strip():
        return None
    job_path, status_path, held = json.loads(line)
    os.chdir(os.path.dirname(job_path))
    return job_path, status_path, held or {}


def _forget_held(held: dict) -> None:





    if not held:
        return
    try:
        from qgis.core import QgsSettings

        settings = QgsSettings()
        for key in held:
            settings.remove(key)
        settings.sync()
    except Exception as exc:  # noqa: BLE001
        _note(f"held settings not removed: {exc}")


def main() -> int:
    try:
        faulthandler.enable()
    except Exception:  # nosec B110
        pass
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
            _phase(status_path, "qgis")
            report = _export(job, held, status_path)
            report["init_s"] = round(time.monotonic() - started - report.get("read_s", 0)
                                     - report.get("simplify_s", 0) - report.get("export_s", 0), 2)
            _write(status_path, report)
        finally:
            _forget_held(held)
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
