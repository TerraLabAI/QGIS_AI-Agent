# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import copy
import hashlib
import os
import shutil

from qgis.core import QgsMapLayer, QgsProject, QgsVectorLayer

from .logger import log_warning
from .qt_compat import qt_deleted
from .snapshot_project import copy_due, settle




_PROJECT_SIGNALS = (
    "dirtySet", "layersAdded", "layersWillBeRemoved", "readProject", "cleared",
    "fileNameChanged", "projectSaved", "homePathChanged", "crsChanged", "ellipsoidChanged",
    "transformContextChanged", "customVariablesChanged", "labelingEngineSettingsChanged",
    "snappingConfigChanged", "avoidIntersectionsLayersChanged", "avoidIntersectionsModeChanged",
    "topologicalEditingChanged", "metadataChanged", "mapThemeCollectionChanged", "projectColorsChanged",
    "backgroundColorChanged", "selectionColorChanged", "distanceUnitsChanged", "areaUnitsChanged",
    "transactionModeChanged", "elevationShadingRendererChanged", "readMapLayer",
)
_TREE_SIGNALS = (
    "addedChildren", "removedChildren", "visibilityChanged", "nameChanged", "customPropertyChanged",
    "expandedChanged", "layerOrderChanged", "hasCustomLayerOrderChanged", "customLayerOrderChanged",
)








_LAYER_SIGNALS = (
    "dataChanged", "styleChanged", "rendererChanged", "configChanged", "nameChanged", "crsChanged",
    "customPropertyChanged", "dependenciesChanged", "editingStarted", "editingStopped",
    "afterCommitChanges", "afterRollBack", "subsetStringChanged",
    "updatedFields", "opacityChanged", "blendModeChanged", "dataSourceChanged", "metadataChanged",
    "flagsChanged", "autoRefreshIntervalChanged", "mapTipTemplateChanged", "displayExpressionChanged",
    "readOnlyChanged", "repaintRequested", "legendChanged", "editFormConfigChanged",
)

_LAYER_PARTS = ("elevationProperties", "temporalProperties")
_MANAGER_SIGNALS = {
    "layoutManager": ("layoutAdded", "layoutRemoved", "layoutRenamed"),
    "bookmarkManager": ("bookmarkAdded", "bookmarkRemoved", "bookmarkChanged"),
    "mapThemeCollection": ("mapThemesChanged", "mapThemeChanged", "mapThemeRenamed"),
    "annotationManager": ("annotationAdded", "annotationRemoved", "annotationAboutToBeRemoved"),
    "relationManager": ("changed", "relationsLoaded"),
    "viewSettings": ("mapScalesChanged", "presetFullExtentChanged"),
    "timeSettings": ("temporalRangeChanged",),
    "displaySettings": ("bearingFormatChanged", "coordinateCrsChanged", "coordinateTypeChanged"),
}



COPY_PARTS = ("project.qgs", "project.qgd", "project_attachments.zip", "sections.xml")


LAYER_SECTIONS = "layer_sections.xml"

_count = 0




_watched: dict = {}

_connected: list = []


_last: tuple | None = None

_repaint: tuple | None = None


_stale_by = ""


def _bump(name: str = "") -> None:
    global _count, _last, _stale_by
    if _last is not None:
        _stale_by = name
    _count += 1
    _last = None


def _normalize_layer_ids(items) -> set[str]:

    ids: set[str] = set()
    for item in items or ():
        if isinstance(item, str):
            ids.add(item)
        else:
            try:
                ids.add(item.id())
            except (AttributeError, RuntimeError):
                continue
    return ids


def _release_watched_layers(layer_ids=None) -> None:

    target_ids = _normalize_layer_ids(layer_ids) if layer_ids is not None else None
    if target_ids is not None and not target_ids:
        return
    gone, released = set(), set()
    for key, obj in list(_watched.items()):
        if qt_deleted(obj):
            gone.add(key)
            continue
        if isinstance(obj, QgsMapLayer):
            try:
                lid = obj.id()
            except RuntimeError:
                gone.add(key)
                continue
            if target_ids is None or lid in target_ids:
                gone.add(key)
                released.add(key)
    if not gone:
        return
    for obj, sig_name, slot in _connected:
        if id(obj) in released:
            try:
                getattr(obj, sig_name).disconnect(slot)
            except (TypeError, RuntimeError):
                continue
    for key in gone:
        _watched.pop(key, None)
    _connected[:] = [entry for entry in _connected if id(entry[0]) in _watched]


def _bumper(obj, name: str):
    label = f"{type(obj).__name__}.{name}"

    def slot(*args) -> None:
        _bump(label)
        if name == "layersWillBeRemoved":
            if args:
                _release_watched_layers(args[0])
        elif name == "cleared":
            _release_watched_layers(None)
    return slot


def _repainted(key: int, label: str):
    def slot(*_args) -> None:
        global _repaint
        before = (key, _count, _last, _stale_by)
        _bump(label)
        _repaint = before
    return slot


def _selected(key: int):





    def slot(*_args) -> None:
        global _count, _last, _repaint, _stale_by
        if _repaint is not None and _repaint[0] == key and _repaint[1] + 1 == _count:
            _, _count, _last, _stale_by = _repaint
        _repaint = None
    return slot


_SILENT_REPAINT_CLASSES = ("QgsRasterLayer", "QgsVectorTileLayer", "QgsPointCloudLayer", "QgsMeshLayer")


def _is_silent_repaint_layer(obj) -> bool:

    import qgis.core as _qc

    for cls_name in _SILENT_REPAINT_CLASSES:
        cls = getattr(_qc, cls_name, None)
        if cls is not None and isinstance(obj, cls):
            return True
    return False


def _is_web_vector(obj) -> bool:

    if not isinstance(obj, QgsVectorLayer):
        return False
    try:
        from .layer_order import is_web_service

        return bool(is_web_service(obj))
    except Exception:  # noqa: BLE001
        return False


def _silent_state(project) -> tuple:











    rows = []
    ctx = None
    dom_cls = None
    for lid, layer in sorted(project.mapLayers().items()):
        try:
            vis = bool(layer.hasScaleBasedVisibility())
            scale = (vis, float(layer.minimumScale()) if vis else 0.0,
                     float(layer.maximumScale()) if vis else 0.0)
        except Exception:  # noqa: BLE001
            scale = (False, 0.0, 0.0)
        style_digest: object = None
        if _is_silent_repaint_layer(layer):
            try:
                if ctx is None:
                    from qgis.core import QgsReadWriteContext
                    from qgis.PyQt.QtXml import QDomDocument

                    ctx = QgsReadWriteContext()
                    dom_cls = QDomDocument
                doc = dom_cls()
                elem = doc.createElement("r")
                layer.writeSymbology(elem, doc, "", ctx)
                doc.appendChild(elem)
                stage = int(layer.resamplingStage()) if hasattr(layer, "resamplingStage") else 0
                sm = layer.styleManager() if hasattr(layer, "styleManager") else None
                cur_style = str(sm.currentStyle() or "") if sm is not None and hasattr(sm, "currentStyle") else ""
                mesh_ds = None
                if hasattr(layer, "staticScalarDatasetIndex") and hasattr(layer, "staticVectorDatasetIndex"):
                    s_idx = layer.staticScalarDatasetIndex()
                    v_idx = layer.staticVectorDatasetIndex()
                    mesh_ds = (int(s_idx.group()), int(s_idx.dataset()), int(v_idx.group()), int(v_idx.dataset()))
                style_digest = (
                    stage, cur_style, mesh_ds,
                    hashlib.blake2b(doc.toString(-1).encode("utf-8"), digest_size=16).digest(),
                )
            except Exception:  # noqa: BLE001
                style_digest = object()
        elif _is_web_vector(layer):
            try:
                style_digest = str(layer.subsetString() or "")
            except Exception:  # noqa: BLE001
                style_digest = object()
        rows.append((str(lid), scale, style_digest))
    return tuple(rows)


def _connect(obj, names) -> None:
    key = id(obj)
    if key in _watched:
        return
    _watched[key] = obj
    vector = isinstance(obj, QgsVectorLayer)
    silent_repaint = _is_silent_repaint_layer(obj)
    web_vector = _is_web_vector(obj)

    connect_names = (*names, "layerModified") if silent_repaint and "layerModified" not in names else names
    for name in connect_names:


        if name == "repaintRequested" and silent_repaint:
            continue


        if name == "dataChanged" and web_vector:
            continue

        signal = getattr(obj, name, None)
        if signal is not None:
            slot = (_repainted(key, f"{type(obj).__name__}.{name}") if vector and name == "repaintRequested"
                    else _bumper(obj, name))
            signal.connect(slot)
            _connected.append((obj, name, slot))
    selection = getattr(obj, "selectionChanged", None) if vector else None
    if selection is not None:
        slot = _selected(key)
        selection.connect(slot)
        _connected.append((obj, "selectionChanged", slot))


def watch(project=None) -> None:





    project = project or QgsProject.instance()
    layers = project.mapLayers()
    _drop_gone(layers)
    _connect(project, _PROJECT_SIGNALS)
    _connect(project.layerTreeRoot(), _TREE_SIGNALS)
    managers = {}
    for getter, names in _MANAGER_SIGNALS.items():
        manager = getattr(project, getter, None)
        if manager is not None:
            managers[getter] = manager()
            _connect(managers[getter], names)
    if managers.get("layoutManager") is not None:
        for layout in managers["layoutManager"].layouts():
            _connect(layout, ("changed", "nameChanged"))
    main_annotations = getattr(project, "mainAnnotationLayer", None)
    for layer in [*layers.values(), *([main_annotations()] if main_annotations else [])]:
        _connect(layer, _LAYER_SIGNALS)
        for part in _LAYER_PARTS:
            getter = getattr(layer, part, None)
            if getter is not None and getter() is not None:
                _connect(getter(), ("changed",))


def _drop_gone(layers: dict) -> None:



    held = {id(layer) for layer in layers.values()}
    main_annotations = getattr(QgsProject.instance(), "mainAnnotationLayer", None)
    if main_annotations is not None:
        held.add(id(main_annotations()))
    gone, released = set(), set()
    for key, obj in list(_watched.items()):
        if qt_deleted(obj):
            gone.add(key)
        elif isinstance(obj, QgsMapLayer) and key not in held:
            gone.add(key)
            released.add(key)
    for obj, name, slot in _connected:
        if id(obj) in released:
            try:
                getattr(obj, name).disconnect(slot)
            except (TypeError, RuntimeError):  # nosec B112
                continue
    for key in gone:
        del _watched[key]
    _connected[:] = [entry for entry in _connected if id(entry[0]) in _watched]


def stale_by() -> str:

    return "" if _last is not None and _last[0] == _count else _stale_by


def remember(folder: str, quiet: bool, own_paths: str, layer_ids, project_state,
             project=None) -> None:

    global _last, _stale_by
    _stale_by = ""

    parts = tuple(name for name in COPY_PARTS if copy_due(os.path.join(folder, name))
                  or os.path.isfile(os.path.join(folder, name)))
    silent = _silent_state(project) if project is not None else None
    _last = (_count, folder, bool(quiet), str(own_paths or ""), frozenset(layer_ids), copy.deepcopy(project_state),
             parts, silent)


def forget(folder: str | None = None) -> None:

    global _last, _stale_by
    if _last is not None and (folder is None or os.path.normcase(_last[1]) == os.path.normcase(folder)):
        _last = None
        _stale_by = "removed"


def reusable(project=None) -> tuple | None:








    global _last, _stale_by

    if _last is None or _last[0] != _count or not _last[2]:
        return None
    if project is not None and _last[7] is not None and _silent_state(project) != _last[7]:
        _last = None
        _stale_by = "silent_layer_state"
        return None
    return _last[1:7]


def remove_parts(folder: str) -> None:

    for name in (*COPY_PARTS, LAYER_SECTIONS):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:  # nosec B112
            continue


def copy_parts(source: str, target: str, parts) -> bool:


    try:
        for name in parts:
            src = os.path.join(source, name)
            dst = os.path.join(target, name)
            settle(src)
            shutil.copyfile(src, dst)
            if os.path.getsize(dst) != os.path.getsize(src):
                raise OSError(f"{name} copied short")
        return True
    except OSError as exc:
        log_warning(f"Snapshot copy not reused, written instead: {exc}")
        remove_parts(target)
        return False


def shutdown() -> None:

    global _last, _repaint, _stale_by
    for obj, name, slot in _connected:
        if qt_deleted(obj):
            continue
        try:
            getattr(obj, name).disconnect(slot)
        except Exception:  # nosec B112
            continue
    _connected.clear()
    _watched.clear()
    _last = None
    _repaint = None
    _stale_by = ""
