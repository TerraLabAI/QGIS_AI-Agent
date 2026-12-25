# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import os

import qgis.utils
from qgis.core import (
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication

from . import ground, siblings, tuning, zone_of_interest



from .context_history import _history, _recent_log_problems, _recent_processing  # noqa: F401
from .context_layers import (
    MAX_CARD_FIELDS,
    UNREAD_EXTENT,
    _cap,
    context_extent,
    crs_units,
    duplicate_names,
    geometry_name,
    layer_extent_rect,
    layer_filter,
    layer_record,
    layout_summaries,
    project_measure,
    project_relations_count,
    rich_card,
    selected_count,
    transform_ops_key,
    view_area_km2,
    view_bbox_4326,
)
from .host_platform import is_remote_path
from .layer_order import positions as tree_positions
from .layer_rank import FLOOR_ORDER, fields_named_in, named_in, offset_from_view, rank_layers, view_of
from .layer_rank import detailed_ids as choose_detailed
from .logger import log_warning
from .project_identity import project_key
from .qt_compat import qgis_iface


def _ranking() -> tuple[tuple, frozenset | None]:


    rules = tuning.service_doc("context_rules") or {}
    order = tuple(rules.get("rank") or ()) or FLOOR_ORDER
    words = rules.get("generic_fields")
    return order, (frozenset(words) if isinstance(words, list) else None)


MAX_LAYERS = 200


MAX_CHIP_VALUE_CHARS = 600
MAX_DETAILED_LAYERS = 25
RICH_LAYER_COUNT = 8
MAX_MORE_LAYER_NAMES = 15




CHIP_KINDS = ("layer", "selection", "extent", "field", "layout", "file", "source", "plugin", "tool", "skill")
QMS_FOLDERS = ("quick_map_services",)


def tr(text: str) -> str:
    return QCoreApplication.translate("AIAgentContext", text)


def quickmapservices_started() -> bool:





    return any(name in getattr(qgis.utils, "plugins", {}) for name in QMS_FOLDERS)


def plugins_present() -> dict:


    return {"ai_edit": siblings.installed(siblings.AI_EDIT),
            "ai_segmentation": siblings.installed(siblings.AI_SEGMENTATION),
            "quickmapservices": quickmapservices_started()}



PROVIDERS_MAX = 40


def covered_providers() -> list:







    from qgis.core import QgsApplication

    from .served_state import get_qgis_plugins

    started = set(getattr(qgis.utils, "plugins", None) or {})
    wanted = {str(provider) for row in get_qgis_plugins()
              if started & {str(f) for f in (row.get("folders") or [row.get("folder")]) if f}
              for provider in row.get("providers") or ()}
    registry = QgsApplication.processingRegistry()
    out = []
    for provider_id in sorted(wanted):
        provider = registry.providerById(provider_id)
        if provider is not None and provider.isActive() and provider.algorithms():
            out.append(provider_id)
    return out[:PROVIDERS_MAX]


def ai_segmentation_panel() -> dict | None:








    _, plugin = siblings.find(siblings.AI_SEGMENTATION)
    reader = getattr(getattr(plugin, "mcp_api", None), "get_interactive_state", None)
    if not callable(reader):
        return None
    try:
        state = reader()
    except Exception:  # nosec B110
        return None
    if not isinstance(state, dict):
        return None
    out = {}
    if state.get("drawing") in ("zone", "example"):
        out["drawing"] = state["drawing"]
    if state.get("review_pending"):
        out["review_open"] = True
    if state.get("running"):
        out["running"] = True
    if state.get("zone_wkt"):
        out["zone_set"] = True
    return out or None


def project_zone(project) -> dict | None:


    held = zone_of_interest.read_zone(project)
    if held is None:
        return None
    layer = project.mapLayer(held.layer_id) if held.layer_id else None
    return {"layer_id": held.layer_id, "layer_name": layer.name() if layer is not None else "",
            "area_km2": round(held.area_km2(), 3), **({"label": held.label[:80]} if held.label else {})}


def clean_chips(chips) -> list[dict]:
    out = []
    for chip in chips or []:
        if not isinstance(chip, dict):
            continue
        kind = str(chip.get("kind") or "")
        if kind not in CHIP_KINDS:
            continue

        value = str(chip.get("label" if kind == "skill" else "value") or "")
        clean = {"kind": kind, "label": str(chip.get("label") or "")[:200],
                 "value": value[:MAX_CHIP_VALUE_CHARS]}
        if len(value) > MAX_CHIP_VALUE_CHARS:
            clean["value_chars"] = len(value)
        out.append(clean)
        if len(out) >= 20:
            break
    return out


MAX_LAYOUT_NAMES = 20


def _temporal_range(canvas) -> dict | None:

    try:
        if not canvas.mapSettings().isTemporal():
            return None
        span = canvas.temporalRange()
        begin, end = span.begin(), span.end()
        if not begin.isValid() or not end.isValid():
            return None
        return {"begin": begin.toString("yyyy-MM-dd HH:mm"), "end": end.toString("yyyy-MM-dd HH:mm")}
    except Exception:  # nosec B110
        return None




MAX_SUBFOLDERS = 20






_subfolders_seen: tuple = ("", 0, [])


def _project_subfolders(project_dir: str) -> list[str]:

    global _subfolders_seen
    if not project_dir or is_remote_path(project_dir):
        return []
    try:
        changed = os.stat(project_dir).st_mtime_ns
        if _subfolders_seen[:2] == (project_dir, changed):
            return list(_subfolders_seen[2])
        with os.scandir(project_dir) as entries:
            names = sorted((entry.name for entry in entries
                            if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)),
                           key=str.casefold)
    except OSError:
        return []
    _subfolders_seen = (project_dir, changed, names[:MAX_SUBFOLDERS])
    return list(_subfolders_seen[2])


def _layout_names(project) -> list[str] | None:



    try:
        cap = _cap("max_layout_names", MAX_LAYOUT_NAMES)
        return [layout.name() for layout in project.layoutManager().printLayouts()][:cap]
    except Exception:  # nosec B110
        return None


def _capped_layers(layers: list, places: dict, active_id) -> list:






    cap = _cap("max_layers", MAX_LAYERS)
    if len(layers) <= cap:
        return layers

    def rank(item):
        lid = item[0]
        place = places.get(lid)
        return (0 if lid == active_id else 1,
                place["index"] if place else 10 ** 9)
    return sorted(layers, key=rank)[:cap]


THREAD_PROPERTY = "ai_agent/thread"


MIN_RICH_LAYERS = 3
_NO_VIEW_KINDS = ("xyz", "wms")


def stamp_thread(layers, thread_id: str) -> None:





    if not thread_id:
        return
    for layer in layers or ():
        try:
            layer.setCustomProperty(THREAD_PROPERTY, thread_id)
        except Exception:  # nosec B112
            continue


def _made_here(layer, thread_id: str) -> bool:
    if not thread_id or layer is None:
        return False
    try:
        return str(layer.customProperty(THREAD_PROPERTY, "") or "") == thread_id
    except Exception:  # noqa: BLE001
        return False


def _field_names(layer) -> list[str]:
    if not isinstance(layer, QgsVectorLayer):
        return []
    try:
        return layer.fields().names()[:MAX_CARD_FIELDS * 2]
    except Exception:  # noqa: BLE001
        return []


def _chip_layer_ids(chips: list) -> set:
    return {str(chip.get("value") or "") for chip in chips or []
            if isinstance(chip, dict) and chip.get("kind") in ("layer", "selection")}


def _tree_selected_ids(iface) -> set:





    try:
        view = iface.layerTreeView() if iface is not None else None
        if view is None:
            return set()
        reader = getattr(view, "selectedLayersRecursive", None) or view.selectedLayers
        ids = {layer.id() for layer in reader() if layer is not None}
    except Exception:  # nosec B110
        return set()
    return ids if len(ids) > 1 else set()


def _place_against_view(record: dict, rect, extent_rect, canvas_box, canvas_crs, project,
                        ops_key: tuple | None = None) -> None:

    where = view_of(rect, extent_rect)
    if not where:
        return
    record["view"] = where
    if where != "out" or not canvas_box or canvas_crs is None:
        return
    try:
        box = view_bbox_4326(QgsRectangle(rect["xmin"], rect["ymin"], rect["xmax"], rect["ymax"]),
                             canvas_crs, project, ops_key)
    except Exception:  # noqa: BLE001
        box = None
    offset = offset_from_view(canvas_box, box)
    if offset is not None:
        record["view_km"], record["view_dir"] = offset


def _canvas_facts(iface, project, ops_key: tuple | None = None) -> tuple:






    canvas_block = {"extent": None, "crs": "", "units": "", "scale": None}
    canvas_scale = None
    canvas_crs = None
    extent_rect = None
    active = None
    active_name = None
    if iface is not None:
        try:
            canvas = iface.mapCanvas()
            canvas_crs = canvas.mapSettings().destinationCrs()
            extent = canvas.extent()
            extent_rect = {"xmin": extent.xMinimum(), "ymin": extent.yMinimum(),
                           "xmax": extent.xMaximum(), "ymax": extent.yMaximum()}
            canvas_block = {
                "extent": dict(extent_rect),
                "crs": canvas_crs.authid() or "",
                "units": crs_units(canvas_crs),
                "scale": round(float(canvas.scale()), 2),
            }




            canvas_scale = ground.canvas_metres_per_unit(canvas)
            if ground.distorted(canvas_scale):
                canvas_block["ground_metres_per_unit"] = round(canvas_scale, 4)
            area = view_area_km2(extent, canvas_crs, project)
            if area is not None:


                canvas_block["area_km2"] = area
            box = view_bbox_4326(extent, canvas_crs, project, ops_key)
            if box is not None:



                canvas_block["extent_4326"] = box
            active = iface.activeLayer()
            if active is not None:
                active_name = active.name()
        except Exception:  # nosec B110
            pass
    return canvas_block, canvas_scale, canvas_crs, extent_rect, active, active_name


def _layer_items(all_layers: list, nodes: dict, ambiguous: set, places: dict, tree_ids: set, canvas_crs, project,
                 thread_id: str, omit_selection=frozenset(), ops_key: tuple | None = None) -> list[dict]:






    items = []
    for lid, layer in all_layers:
        try:

            provider = layer.dataProvider() if isinstance(layer, QgsVectorLayer) else None
            record = layer_record(layer, nodes.get(lid), ambiguous, provider)
        except Exception as exc:
            name_attr = getattr(layer, "name", None)
            name = name_attr() if callable(name_attr) else lid
            record = {"name": name, "id": lid, "type": "other",
                      "geometry": None, "crs": "", "visible": True, "feature_count": None,
                      "source_kind": "other", "error": str(exc)[:120]}
            layer = None
        subset = layer_filter(layer) if layer is not None else ""
        if subset:


            record["filter"] = subset
        sel = selected_count(layer) if layer is not None and lid not in omit_selection else 0
        if sel:
            record["selected_count"] = sel


            record["selected_only"] = True
        if lid in tree_ids:
            record["tree_selected"] = True
        place = places.get(lid)
        if place is not None:
            record["draw_order"] = place["index"]
            if place["group"]:
                record["group"] = place["group"]
            if not place["group_visible"]:
                record["group_visible"] = False
        native_extent = UNREAD_EXTENT
        if layer is not None and canvas_crs is not None and canvas_crs.isValid():
            native_extent = context_extent(layer, provider)
        rect = layer_extent_rect(layer, canvas_crs, project, ops_key=ops_key, extent=native_extent)
        items.append({"id": lid, "layer": layer, "record": record, "extent": rect, "native_extent": native_extent,
                      "by_agent": _made_here(layer, thread_id)})
    return items


def _detail_choice(items: list, chips, tree_ids: set, text: str, active_id, extent_rect) -> tuple:







    chip_ids = _chip_layer_ids(chips) | tree_ids
    order, generic = _ranking()
    named = named_in(text, [str(it["record"].get("name") or "") for it in items]) if text else set()
    field_matches: dict[str, bool] = {}
    for index, it in enumerate(items):
        it["named"] = (index in named or it["id"] in chip_ids
                       or (bool(text) and generic is not None
                           and fields_named_in(text, _field_names(it["layer"]), generic, field_matches)))
    ranked = rank_layers(
        [{"id": it["id"], "visible": it["record"].get("visible"),
          "selected_count": it["record"].get("selected_count", 0), "extent": it["extent"],
          "named": it["named"], "by_agent": it["by_agent"]}
         for it in items],
        active_id,
        extent_rect,
        order,
    )
    order = [r["id"] for r in ranked]
    detailed = _cap("max_detailed_layers", MAX_DETAILED_LAYERS)
    detailed_ids = order[:detailed]
    rest_ids = order[detailed:]
    listed = set(detailed_ids)
    rich_ids = set(choose_detailed([r for r in ranked if r["id"] in listed], active_id,
                                   _cap("max_rich_layers", RICH_LAYER_COUNT),
                                   _cap("min_rich_layers", MIN_RICH_LAYERS)))
    return detailed_ids, rest_ids, rich_ids


def _detailed_records(detailed_ids: list, by_id: dict, rich_ids: set, active, canvas_crs, project,
                      extent_rect, canvas_box, ops_key: tuple | None = None) -> list[dict]:

    layers_out = []
    for lid in detailed_ids:
        it = by_id[lid]
        record = dict(it["record"])
        if lid in rich_ids and it["layer"] is not None:
            is_active = active is not None and lid == active.id()
            record.update(rich_card(it["layer"], project, is_active, ops_key, extent=it["native_extent"]))
        if it["by_agent"]:
            record["by_agent"] = True
        if record.get("source_kind") not in _NO_VIEW_KINDS:
            _place_against_view(record, it["extent"], extent_rect, canvas_box, canvas_crs, project, ops_key)
        layers_out.append(record)




    layers_out.sort(key=lambda record: record.get("draw_order") or 10 ** 9)
    return layers_out


def _add_machine(context: dict) -> None:




    try:
        from . import limits, machine

        note = machine.note()
        if note:
            context["machine"] = note




            caps = {}





            for name, key in (("MAX_FETCH_KM2", "max_fetch_km2"),
                              ("FETCH_OWN_OVERPASS_REGION_KM2", "osm_region_km2"),
                              ("MAX_FEATURES_PER_CALL", "max_features_per_call"),
                              ("MAX_RENDER_WIDTH_PX", "max_render_width_px"),
                              ("MAX_RENDER_HEIGHT_PX", "max_render_height_px"),
                              ("MAX_DOWNLOAD_BYTES", "max_download_bytes")):
                caps[key] = limits.current(name)
            if caps:
                context["limits"] = caps
    except Exception:  # nosec B110
        pass


def hold_selection(snapshot) -> frozenset:








    if not isinstance(snapshot, dict) or not snapshot.get("layer_id"):
        return frozenset()
    layer_id = str(snapshot["layer_id"])
    if snapshot.get("omit"):
        return frozenset({layer_id})
    ids = snapshot.get("ids")
    layer = QgsProject.instance().mapLayer(layer_id)
    if not isinstance(layer, QgsVectorLayer) or not isinstance(ids, list) or not ids:
        return frozenset()
    if layer.selectedFeatureCount() != len(ids) or sorted(layer.selectedFeatureIds()) != ids:
        try:
            layer.selectByIds(ids)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Selection not put back: {exc}")
    return frozenset()


def shown_selection(snapshot) -> dict | None:

    if not isinstance(snapshot, dict) or snapshot.get("omit") or not snapshot.get("count"):
        return None
    return {"layer": str(snapshot.get("layer_name") or ""), "count": int(snapshot["count"])}


def build_context(chips: list | None = None, text: str = "", thread_id: str = "",
                  omit_selection=frozenset()) -> dict:







    project = QgsProject.instance()
    iface = qgis_iface()
    project_crs = project.crs()
    root = project.layerTreeRoot()
    all_layers_full = list(project.mapLayers().items())

    ops_key = transform_ops_key(project)
    canvas_block, canvas_scale, canvas_crs, extent_rect, active, active_name = _canvas_facts(iface, project, ops_key)





    ambiguous = duplicate_names([layer for _lid, layer in all_layers_full])




    nodes = {}
    places = tree_positions(root, nodes_by_id=nodes)
    tree_ids = _tree_selected_ids(iface)


    all_layers = _capped_layers(all_layers_full, places,
                                active.id() if active is not None else None)
    items = _layer_items(all_layers, nodes, ambiguous, places, tree_ids, canvas_crs, project, thread_id,
                         omit_selection, ops_key)

    active_id = active.id() if active is not None else None
    detailed_ids, rest_ids, rich_ids = _detail_choice(items, chips, tree_ids, text, active_id, extent_rect)
    by_id = {it["id"]: it for it in items}
    layers_out = _detailed_records(detailed_ids, by_id, rich_ids, active, canvas_crs, project, extent_rect,
                                   canvas_block.get("extent_4326"), ops_key)

    layouts = _layout_names(project)
    project_path = project.fileName() or ""





    project_scale = canvas_scale if canvas_crs is not None and canvas_crs == project_crs else None
    key = project_key()
    context = {
        "project_crs": project_crs.authid() or "",
        "project_crs_units": crs_units(project_crs),

        **({"project_crs_ground_metres_per_unit": round(project_scale, 4)}
           if ground.distorted(project_scale) else {}),


        "project_file": os.path.basename(project_path) if project_path else "",

        "project_folder": os.path.dirname(project_path) if project_path else "",
        "project_subfolders": _project_subfolders(os.path.dirname(project_path)) if project_path else [],

        **({"project_key": key} if key else {}),
        "canvas": canvas_block,
        "layers": layers_out,
        "active_layer": active_name,
        "active_layer_id": active_id,
        "plugins": plugins_present(),
        "chips": clean_chips(chips),

        "layer_detail": "relevant",
    }
    providers = covered_providers()
    if providers:
        context["plugin_providers"] = providers
    panel = ai_segmentation_panel()
    if panel:
        context["ai_segmentation_panel"] = panel
    zone = project_zone(project)
    if zone:
        context["zone_of_interest"] = zone
    measure = project_measure(project)
    if measure:
        context["project_measure"] = measure
    if layouts or layouts is None:
        context["layouts"] = layouts
    summaries = layout_summaries(project, _cap("max_layout_names", MAX_LAYOUT_NAMES))
    if summaries:
        context["layout_summaries"] = summaries
    relations_count = project_relations_count(project)
    if relations_count:
        context["relations_count"] = relations_count
    active_subset = layer_filter(active) if active is not None else ""
    if active_subset:
        context["active_layer_filter"] = active_subset
    history = _recent_processing()
    if history:
        context["processing_history"] = history
    problems = _recent_log_problems()
    if problems:
        context["log_problems"] = problems
    temporal = _temporal_range(iface.mapCanvas()) if iface is not None else None
    if temporal:
        context["temporal"] = temporal
    if rest_ids:
        names = [str(by_id[lid]["record"].get("name") or lid)
                 for lid in rest_ids[:_cap("max_more_layer_names", MAX_MORE_LAYER_NAMES)]]
        context["more_layers"] = {"count": len(rest_ids), "names": names}
    if len(all_layers_full) > len(all_layers):
        context["layers_omitted"] = len(all_layers_full) - len(all_layers)
    _add_machine(context)
    return context


def layer_geometry_label(layer) -> str:


    try:
        if isinstance(layer, QgsVectorLayer):
            if layer.geometryType() == QgsWkbTypes.GeometryType.NullGeometry:
                return tr("Table")
            return geometry_name(layer) or tr("Table")
        if isinstance(layer, QgsRasterLayer):
            return tr("Raster")
    except Exception:  # nosec B110
        pass
    return ""


def mention_candidates() -> list[dict]:

    project = QgsProject.instance()
    out: list[dict] = []
    ordered: list = []
    depths, groups = {}, {}
    parent_info: dict = {}
    try:

        for node in project.layerTreeRoot().findLayers():
            layer = node.layer()
            if layer is not None:
                ordered.append(layer)
            parent = node.parent()
            if parent is None:
                depths[node.layerId()] = 0
                groups[node.layerId()] = ""
                continue
            pkey = id(parent)
            info = parent_info.get(pkey)
            if info is None:
                depth, cursor, names = 0, parent, []


                while cursor is not None and cursor.parent() is not None:
                    depth += 1
                    names.append(cursor.name())
                    cursor = cursor.parent()
                info = (depth, " / ".join(reversed(names)))
                parent_info[pkey] = info
            depths[node.layerId()], groups[node.layerId()] = info
    except Exception:  # nosec B110
        pass
    seen = {layer.id() for layer in ordered}
    ordered.extend(layer for layer in project.mapLayers().values() if layer.id() not in seen)
    for layer in ordered:
        out.append({"kind": "layer", "label": layer.name(), "value": layer.id(),
                    "detail": layer_geometry_label(layer), "depth": depths.get(layer.id(), 0),
                    "group": groups.get(layer.id(), "")})
    return out
