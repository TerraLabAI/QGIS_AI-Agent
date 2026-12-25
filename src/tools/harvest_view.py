# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

import os
import time
import uuid

from qgis.core import (
    QgsDataSourceUri,
    QgsFeatureRequest,
    QgsProject,
    QgsRasterLayer,
    QgsTask,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP
from qgis.utils import iface

from ..core import background, canvas_glide, layer_egress, layer_order, limits, security
from ..core.attribute_tables import tables_closed
from ..core.follow import hold_view
from ..core.layer_release import PROCESSING_TASKS, readers_of, remove_layers, submit_registered, sweep_consumed_tasks
from ..core.logger import log, log_warning
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.postcondition import keep_band_range, read_ahead
from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from ..core.vsi import gtiff_thread_options, thread_options
from . import whole_file
from ._layers import file_gone_error, layer_not_found, resolve_layer, wfs_feature_cap
from .data_common import built_here, worker_options
from .layer_files import release_layers_at_path
from .layer_lookup import require_vector
from .processing_guards import HILLSHADE_PROPERTY, hillshade_of_hillshade
from .style_defaults import style_hillshade

_REMOTE_PREFIXES = ("/vsicurl/", "http://", "https://", "/vsis3/", "/vsiaz/", "/vsigs/")


def register_harvest_view_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="set_layer_filter",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Filter {layer_name}[: {filter}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "filter": {
                    "type": "string",
                },
            },
            "required": ["layer_name", "filter"],
        },
        handler=_set_layer_filter,
        background=whole_file.filter_apart,


        always_confirm=_filter_may_write,
    ))

    registry.register(Tool(
        name="zoom_to_selected",
        sets_view=True,
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Zoom to the selection[ of {layer_name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {
                    "type": "string",
                },
            },
        },
        handler=_zoom_to_selected,
    ))

    registry.register(Tool(
        name="open_attribute_table",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Open the attribute table[ of {layer_name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "filter_expression": {
                    "type": "string",
                },
            },
            "required": ["layer_name"],
        },
        handler=_open_attribute_table,
    ))

    registry.register(Tool(
        name="create_hillshade",
        derives_layers=True,
        danger="write",
        writes_at=("output_path",), file_extensions=(".tif", ".tiff"),
        label=QT_TRANSLATE_NOOP("AIAgent", "Create a hillshade[ from {layer_name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {
                    "type": "string",
                },
                "name": {
                    "type": "string",
                },
                "output_path": {
                    "type": "string",
                },
                "azimuth": {"type": "number", "minimum": 0, "maximum": 360},
                "altitude": {"type": "number", "minimum": 0, "maximum": 90},
                "z_factor": {
                    "type": "number",
                    "minimum": 1e-9,
                    "maximum": 1e9,
                },
                "band": {"type": "integer", "minimum": 1},
                "multidirectional": {
                    "type": "boolean",
                },
                "opacity": {"type": "number", "minimum": 0, "maximum": 1},
                "overwrite": {"type": "boolean"},
            },
        },
        handler=_create_hillshade,
    ))


def _feature_count(layer) -> int:






    if layer_order.source_gone(layer) or layer_order.is_remote_vector(layer):
        return -1
    count = layer.featureCount()
    if count is not None and count >= 0:
        return int(count)
    request = QgsFeatureRequest()
    request.setNoAttributes()
    request.setLimit(_COUNT_CAP)
    try:
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    except Exception:  # nosec B110
        pass
    deadline = time.monotonic() + 0.5
    counted = 0
    for counted, _ in enumerate(layer.getFeatures(request), start=1):
        if (counted & 255) == 0 and time.monotonic() > deadline:
            return -1
    return counted


_COUNT_CAP = 10_000


def _extent_dict(extent) -> dict:
    return {
        "xmin": extent.xMinimum(),
        "ymin": extent.yMinimum(),
        "xmax": extent.xMaximum(),
        "ymax": extent.yMaximum(),
    }


def _filter_may_write(args: dict) -> bool:
    from . import pg_read

    layer, error = require_vector(str(args.get("layer_name") or ""))
    return error is None and bool(pg_read.filter_needs_card(layer.providerType(), layer.source(),
                                                            str(args.get("filter") or "")))


def _set_layer_filter(args: dict) -> dict:

    if background.on_main_thread():
        return _filtered(args)
    rows: list = []
    out = whole_file.on_main(_filtered, args, rows)
    if rows:
        whole = whole_file.read(rows.pop(), shapes=False)
        if whole is not None:
            out["feature_count"] = whole["count"]
            _note_empty(out)
    return out


def _note_empty(out: dict) -> None:
    if out["filter"] and out["feature_count"] == 0:
        out["_note"] = "The filter matches no feature: the layer shows nothing until the filter changes."


def _filtered(args: dict, rows: list | None = None) -> dict:

    layer, error = require_vector(args["layer_name"])
    if error:
        return error
    expression = str(args.get("filter") or "").strip()
    if layer.isEditable():
        return tool_error(
            f"Layer {layer.name()!r} has an open edit session; QGIS refuses a filter change while editing.",
            "INVALID_ARGS",
            hint="filter_edit_session_open", layer=layer.name(),
        )
    if layer_order.source_gone(layer) or layer_order.file_gone(layer):
        return file_gone_error(layer)
    previous = layer.subsetString() or ""
    lifted = None
    if expression:
        layer, lifted = _lift_wfs_cap(layer)
        if layer is None:
            return layer_not_found(args["layer_name"])
    if not layer.setSubsetString(expression):
        if lifted is not None:
            layer.setSubsetString(previous)
        return tool_error(
            f"The provider rejected the filter {expression!r} on {layer.name()!r}.",
            "INVALID_ARGS",
            hint="filter_rejected", layer=layer.name(), filter=expression, provider=layer.providerType(),
        )
    layer.triggerRepaint()
    apart = whole_file.source(layer) if rows is not None else None
    if apart is not None:
        rows.append(apart)
    count = _feature_count(layer) if apart is None else -1
    cap = wfs_feature_cap(layer)
    out = {
        "layer_id": layer.id(),
        "layer_name": layer.name(),
        "filter": layer.subsetString() or "",
        "previous_filter": previous,
        "cleared": expression == "",
    }
    if count >= 0:
        out["feature_count"] = count if cap is None else min(count, cap)
    if cap is not None:
        if count >= 0:


            out["features_available"] = count


            layer_order.mark_truncated_count(layer, min(count, cap))
            if count > cap:
                out["truncated"] = True
        if lifted is not None:
            out["max_features"] = lifted
            out["warning"] = (f"The service holds {count:,} features under this filter and the layer loads "
                              f"{cap:,} of them, the first in the service's own order.")
            out.update(coded_fact(hint="filter_wfs_capped", features_available=count, loaded=cap))
    if count >= 0:
        _note_empty(out)
    return out


def _lift_wfs_cap(layer):

















    cap = wfs_feature_cap(layer)
    ceiling = int(limits.current("MAX_FEATURES_PER_CALL"))
    if cap is None or cap >= ceiling:
        return layer, None
    uri = QgsDataSourceUri(layer.source())
    uri.removeParam("maxNumFeatures")
    uri.setParam("maxNumFeatures", str(ceiling))
    layer_id = layer.id()
    copy = _read_again(layer, uri.uri(False))

    layer = QgsProject.instance().mapLayer(layer_id)
    if layer is None or copy is None or not _put_in_place(layer, copy):
        return layer, None
    return copy, ceiling


def _read_again(layer, source: str):








    from qgis.core import QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    project = QgsProject.instance()
    context = QgsReadWriteContext()
    context.setPathResolver(project.pathResolver())
    context.setTransformContext(project.transformContext())
    document = QDomDocument("qgis")
    element = document.createElement("maplayer")
    document.appendChild(element)
    layer_id = layer.id()
    if layer_order.blocks_write(layer) or not layer.writeLayerXml(element, document, context):
        return None
    written = element.firstChildElement("datasource")
    if written.isNull():
        return None
    address = document.createElement("datasource")
    address.appendChild(document.createTextNode(layer.encodedSource(source, context)))
    element.replaceChild(address, written)
    copy = QgsVectorLayer()
    try:
        read = copy.readLayerXml(element, context)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"set_layer_filter: {layer_id} not read again with its new cap: {exc}")
        return None
    if not read or not copy.isValid() or copy.id() != layer_id:
        return None
    return copy


def _put_in_place(old, new) -> bool:

















    from qgis.PyQt.QtXml import QDomDocument

    if readers_of(old):
        return False
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    layer_id = old.id()
    node = root.findLayer(layer_id)
    parent = node.parent() if node is not None else None
    index = parent.children().index(node) if parent is not None else -1
    node = node.clone() if parent is not None else None
    order = [layer.id() for layer in root.customLayerOrder()]
    themes = None
    if project.mapThemeCollection().mapThemes():
        themes = QDomDocument("qgis")
        themes.appendChild(themes.createElement("qgis"))
        project.mapThemeCollection().writeXml(themes)
    ties = _ties_of(project, old)
    try:
        active = iface.activeLayer() is old
    except Exception:  # noqa: BLE001
        active = False
    checked = layer_egress.checked(layer_id)
    with layer_order.read_back():
        if not remove_layers([old]):
            return False
        project.addMapLayer(new, False)
        if node is not None:
            node.resolveReferences(project)
            parent.insertChildNode(index, node)
    new.resolveReferences(project)
    root.setCustomLayerOrder([project.mapLayer(i) for i in order if project.mapLayer(i) is not None])
    if themes is not None:
        project.mapThemeCollection().readXml(themes)
    _tie_again(project, new, ties)
    if active:
        try:
            iface.setActiveLayer(new)
        except Exception:  # nosec B110
            pass
    if checked:
        layer_egress.note_run_layers([new])
    return True


def _ties_of(project, layer) -> dict:

    from qgis.core import QgsLayoutItemLegend, QgsLayoutItemMap

    layer_id = layer.id()
    ties = {"maps": [], "atlases": [], "legends": []}
    for layout in project.layoutManager().printLayouts():
        atlas = layout.atlas()
        if atlas.coverageLayer() is layer:
            ties["atlases"].append((atlas, atlas.enabled()))
        for item in layout.items():
            if isinstance(item, QgsLayoutItemMap):
                locked = [kept.id() for kept in item.layers()]
                overrides = item.layerStyleOverrides()
                if layer_id in locked or layer_id in overrides:
                    ties["maps"].append((item, locked, overrides))
            elif isinstance(item, QgsLayoutItemLegend):

                ties["legends"].append(item)
    ties["relations"] = [relation for relation in project.relationManager().relations().values()
                         if layer_id in (relation.referencingLayerId(), relation.referencedLayerId())]
    ties["joins"] = [(other, info) for other in project.mapLayers().values()
                     if isinstance(other, QgsVectorLayer) and other.id() != layer_id
                     for info in other.vectorJoins() if info.joinLayerId() == layer_id]
    snapping = project.snappingConfig().individualLayerSettings(layer)
    ties["snapping"] = [snapping] if snapping.valid() else []
    return ties


def _tie_again(project, layer, ties: dict) -> None:


    def map_item(entry):
        item, locked, overrides = entry
        item.setLayers([project.mapLayer(i) for i in locked if project.mapLayer(i) is not None])
        item.setLayerStyleOverrides(overrides)

    def atlas(entry):
        coverage, enabled = entry
        coverage.setCoverageLayer(layer)
        coverage.setEnabled(enabled)

    def legend(item):
        item.model().rootGroup().resolveReferences(project)

    def relation(entry):
        entry.setReferencingLayer(entry.referencingLayerId())
        entry.setReferencedLayer(entry.referencedLayerId())
        project.relationManager().addRelation(entry)

    def join(entry):
        other, info = entry
        if not any(kept.joinLayerId() == layer.id() for kept in other.vectorJoins()):
            info.setJoinLayer(layer)
            with tables_closed(other):
                other.addJoin(info)

    def snapping(settings):
        config = project.snappingConfig()
        config.setIndividualLayerSettings(layer, settings)
        project.setSnappingConfig(config)

    for kind, put_back in (("maps", map_item), ("atlases", atlas), ("legends", legend),
                           ("relations", relation), ("joins", join), ("snapping", snapping)):
        for entry in ties[kind]:
            try:
                put_back(entry)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"set_layer_filter: {kind} of {layer.name()!r} not put back: {exc}")


def _zoom_to_selected(args: dict) -> dict:
    name = args.get("layer_name")
    if name:
        layer, error = require_vector(name)
        if error:
            return error
    else:
        layer = iface.activeLayer()
        if layer is None:
            return tool_error("No active layer.", "INVALID_ARGS", hint="no_active_layer")
        if not isinstance(layer, QgsVectorLayer):
            return tool_error(
                f"The active layer {layer.name()!r} is not a vector layer.",
                "INVALID_ARGS",
                hint="active_layer_not_vector", layer=layer.name(),
            )
    selected = layer.selectedFeatureCount()
    if selected == 0:
        return tool_error(
            f"Layer {layer.name()!r} has no selected features.",
            "INVALID_ARGS",
            hint="no_selection", layer=layer.name(),
        )
    canvas = iface.mapCanvas()
    with canvas_glide.gliding(canvas):
        canvas.zoomToSelected(layer)
        canvas.refresh()
    reprojected = hold_view(canvas, prefer=layer.crs(), target=(layer.boundingBoxOfSelected(), layer.crs()))
    return {
        **({"project_crs_changed": reprojected} if reprojected else {}),
        "layer_id": layer.id(),
        "layer_name": layer.name(),
        "selected_count": selected,
        "extent": _extent_dict(canvas.extent()),
        "crs": canvas.mapSettings().destinationCrs().authid(),
        "scale": round(canvas.scale()),
    }


def _open_attribute_table(args: dict) -> dict:
    layer, error = require_vector(args["layer_name"])
    if error:
        return error
    expression = str(args.get("filter_expression") or "").strip()
    dialog = iface.showAttributeTable(layer, expression) if expression else iface.showAttributeTable(layer)
    if dialog is None:
        return tool_error(
            f"QGIS did not open the attribute table of {layer.name()!r}.",
            "ATTRIBUTE_TABLE_FAILED",
            hint="attribute_table_failed", layer=layer.name(),
        )
    count = _feature_count(layer)
    out = {
        "layer_id": layer.id(),
        "layer_name": layer.name(),
        "opened": True,
        "object": {"kind": "table", "name": layer.name(), "id": layer.id()},
        "selected_count": layer.selectedFeatureCount(),
        "window_title": dialog.windowTitle(),
    }
    if count >= 0:
        out["feature_count"] = count
    if expression:
        out["filter_expression"] = expression
    subset = layer.subsetString()
    if subset:
        out["layer_filter"] = subset
    return out


def _hillshade_built_here(path: str, name: str):




    def make():
        layer = QgsRasterLayer(path, name, "gdal", worker_options(QgsRasterLayer))
        if layer.isValid():
            keep_band_range(layer, read_ahead(layer))
        return layer

    return built_here(make)


class _HillshadeTask(QgsTask):


    def __init__(self, task_id: str, source: str, output_path: str, layer_name: str, options: dict):
        super().__init__(f"AI Agent hillshade: {layer_name}")
        self.task_id = task_id
        self.source = source
        self.output_path = output_path
        self.layer_name = layer_name
        self.options = options
        self.error = ""
        self.built = None
        self.dem_id = ""

        self.run_token = layer_order.current_run()

    def run(self) -> bool:
        try:
            from osgeo import gdal
        except ImportError as e:
            self.error = f"The osgeo module is not importable: {e}"
            return False

        over_http = self.source.startswith(_REMOTE_PREFIXES)
        try:
            with thread_options(gdal, **({"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR"} if over_http else {})):
                self.error = self._shade(gdal)
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        if not self.error and not self.isCanceled():
            self.built = _hillshade_built_here(self.output_path, self.layer_name)
        return not self.error

    def _shade(self, gdal) -> str:

        written = gdal.DEMProcessing(self.output_path, self.source, "hillshade",
                                     options=self._gdaldem_options(gdal))
        if written is None:
            return gdal.GetLastErrorMsg() or "GDAL DEMProcessing produced no output."
        written = None
        if os.path.exists(self.output_path):
            return ""
        return "GDAL reported success but the output file is missing."

    def _gdaldem_options(self, gdal):
        chosen = self.options

        def report(fraction, _message, _data):
            if self.isCanceled():
                return 0
            self.setProgress(min(99.0, float(fraction) * 100.0))
            return 1


        sun = {"multiDirectional": True} if chosen["multidirectional"] else {"azimuth": chosen["azimuth"]}
        return gdal.DEMProcessingOptions(
            format="GTiff",
            band=chosen["band"],
            zFactor=chosen["z_factor"],
            altitude=chosen["altitude"],
            computeEdges=True,
            creationOptions=["COMPRESS=DEFLATE", "TILED=YES", "BIGTIFF=IF_SAFER", *gtiff_thread_options(gdal)],
            callback=report,
            **sun,
        )

    def finished(self, result: bool):
        entry = PROCESSING_TASKS.get(self.task_id)
        if entry is None:
            return
        try:
            if entry.get("status") == "canceled" or self.isCanceled():
                entry["status"] = "canceled"
            elif result:
                with layer_order.adopted(self.run_token):
                    self._add_layer(entry)
            else:
                entry["status"] = "error"
                entry["error"] = self.error or "The hillshade task failed."
                if not self.error:
                    entry.update(coded_fact(hint="hillshade_failed"))
        except Exception as e:
            entry["status"] = "error"
            entry["error"] = f"Output handling failed: {e}"
        entry.pop("task", None)
        built, self.built = self.built, None
        if built is not None:
            built.release()

    def _add_layer(self, entry: dict):
        layer = background.take(self.built)
        if layer is None:
            layer = QgsRasterLayer(self.output_path, self.layer_name, "gdal")
        if not layer.isValid():
            entry["status"] = "error"
            entry["error"] = f"GDAL wrote {self.output_path} but QGIS cannot open it as a raster."
            return
        opacity = self.options["opacity"]
        style_hillshade(layer, opacity)

        layer.setCustomProperty(HILLSHADE_PROPERTY, self.dem_id or "dem")
        QgsProject.instance().addMapLayer(layer)
        entry["outputs"] = {
            "OUTPUT": {
                "path": self.output_path,
                "layer_name": layer.name(),
                "layer_id": layer.id(),
                "added_to_project": True,
                "style": f"single-band gray 0-255, opacity {opacity}",
            }
        }
        entry["status"] = "complete"
        entry["progress"] = 100
        log(f"Hillshade layer {layer.name()!r} added from {self.output_path}")


def _hillshade_source(args: dict):

    name = args.get("layer_name")
    if name:
        layer = resolve_layer(name)
        if layer is None:
            return None, layer_not_found(name)
    else:
        layer = iface.activeLayer()
        if layer is None:
            return None, tool_error("No active layer.", "INVALID_ARGS", hint="no_active_layer", variant="dem")
    if not isinstance(layer, QgsRasterLayer):
        return None, tool_error(
            f"Layer {layer.name()!r} is not a raster layer.",
            "INVALID_ARGS",
            hint="layer_not_raster_dem", layer=layer.name(),
        )
    if layer.providerType() != "gdal":
        return None, tool_error(
            f"Layer {layer.name()!r} uses the {layer.providerType()} provider; the hillshade needs a GDAL raster.",
            "INVALID_ARGS",
            hint="hillshade_provider", layer=layer.name(), provider=layer.providerType(),
        )
    return layer, None


def _number(args: dict, key: str, default: float, low: float, high: float):

    raw = args.get(key)
    if raw is None:
        return default, None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, tool_error(f"{key} must be a number.", "INVALID_ARGS",
                                hint="view_number_range", argument=key, low=low, high=high)
    if value < low or value > high:
        return None, tool_error(f"{key} must be between {low} and {high}, got {value}.", "INVALID_ARGS",
                                hint="view_number_range", argument=key, low=low, high=high)
    return value, None


def _release_path(path: str):












    if security.validate_path(path, write=True, overwrite=True):
        return




    release_layers_at_path(path, delete_existing=True)


def _create_hillshade(args: dict) -> dict:
    layer, error = _hillshade_source(args)
    if error:
        return error

    refused = hillshade_of_hillshade(layer, "create_hillshade")
    if refused:
        return refused
    values = {}
    for key, default, low, high in (
        ("azimuth", 315.0, 0.0, 360.0),
        ("altitude", 45.0, 0.0, 90.0),
        ("z_factor", 1.0, 1e-9, 1e9),
        ("opacity", 0.6, 0.0, 1.0),
    ):
        value, error = _number(args, key, default, low, high)
        if error:
            return error
        values[key] = value
    band = int(args.get("band") or 1)
    if band < 1 or band > max(1, layer.bandCount()):
        return tool_error(
            f"band must be between 1 and {layer.bandCount()} for {layer.name()!r}.",
            "INVALID_ARGS",
            hint="hillshade_band", layer=layer.name(), band=band, bands=layer.bandCount(),
        )
    values["band"] = band
    values["multidirectional"] = bool(args.get("multidirectional"))

    source = layer.dataProvider().dataSourceUri() or layer.source()
    name = str(args.get("name") or "").strip() or f"{layer.name()} Hillshade"
    output_path = str(args.get("output_path") or "").strip()
    if output_path:


        output_path = security.expand_path(output_path)
        if not output_path.lower().endswith((".tif", ".tiff")):
            output_path += ".tif"
        problem = security.validate_path(output_path, write=True,
                                         overwrite=bool(args.get("overwrite")))
        if problem:
            return tool_error(problem, "PERMISSION_DENIED", hint="output_path_refused",
                              output_path=output_path, overwrite=bool(args.get("overwrite")))
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        _release_path(output_path)
    else:
        safe = file_stem(name, "hillshade")
        output_path = os.path.join(create_managed_temp_dir("hillshade"), f"{safe}.tif")

    sweep_consumed_tasks()
    task_id = "hill-" + uuid.uuid4().hex[:12]
    task = _HillshadeTask(task_id, source, output_path, name, values)
    task.dem_id = layer.id()
    PROCESSING_TASKS[task_id] = {
        "status": "running",
        "progress": 0,
        "algorithm": "gdal hillshade (create_hillshade)",
        "started_at": time.strftime("%H:%M:%S"),
        "task": task,
        "source_layer": layer.name(),
        "output_path": output_path,
    }
    submit_registered(task_id, task)
    if PROCESSING_TASKS[task_id]["status"] == "error":
        return tool_error(PROCESSING_TASKS.pop(task_id)["error"], "EXECUTION_FAILED")
    return {
        "task_id": task_id,
        "status": "running",
        "source_layer": layer.name(),
        "source_layer_id": layer.id(),
        "layer_name": name,
        "output_path": output_path,
        "parameters": values,
        "note": "Running in the background.",
        **coded_fact(hint="hillshade_background", layer_name=name),
    }
