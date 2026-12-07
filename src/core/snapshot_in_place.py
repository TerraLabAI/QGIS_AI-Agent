# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


























from __future__ import annotations

import hashlib
import os
import time
import zipfile

from qgis.core import QgsProject, QgsVectorLayer

from . import designer_guard
from .host_platform import release_pooled_handles
from .layer_order import read_back, write_refusal
from .logger import log, log_warning
from .snapshot_features import held_features, refill_from_copy, stored_features
from .snapshot_files import _same_content, restore_group
from .snapshot_paths import _canvas_held, _refresh_canvas, layer_file_path
from .snapshot_project import (
    LAYER_SECTIONS_FILE,
    SECTIONS_FILE,
    _core_sections,
    _dom,
    _layer_sections_by_id,
    _paths_absolute,
    _put_layer_sections,
    _signals_blocked,
    project_document,
    put_file_name,
)


_VOLATILE_ROOT_ATTRIBUTES = ("saveDateTime", "saveUser", "saveUserFull")
_FOLLOWED_GPS_ATTRIBUTES = ("destinationLayer", "destinationLayerName", "destinationLayerSource",
                            "destinationLayerProvider")
_MADE = "terralab/in_place_read"
_NO_ACTION = "{00000000-0000-0000-0000-000000000000}"


_LAYER_SECTIONS = ("projectlayers", "layer-tree-group", "layerorder", "snapping-settings",
                   "visibility-presets", "legend")
_NOW_FILE = "in_place_now.qgs"

_LAYOUTS = "Layouts"


def _document(path: str):
    if path.lower().endswith(".qgz"):
        with zipfile.ZipFile(path) as archive:
            name = next((m for m in archive.namelist() if m.lower().endswith(".qgs")), "")
            if not name:
                raise ValueError("no project document in the snapshot")
            data = archive.read(name)
    else:
        with open(path, "rb") as fh:
            data = fh.read()
    return _dom(data)


def _write_now(project, folder: str, absolute: bool):

    refusal = write_refusal(project)
    if refusal:
        raise OSError(refusal)
    path = os.path.join(folder, _NOW_FILE)
    file_name, dirty = project.fileName(), project.isDirty()
    doc = None
    with _signals_blocked(project):
        try:
            with _paths_absolute(project, absolute):
                try:
                    doc = project_document(project, path)
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"In-place roll back: document not taken, saved by QGIS instead: {exc}")
                ok = doc is not None or bool(project.write(path))
        finally:
            put_file_name(project, file_name)
            project.setDirty(dirty)
    try:
        if not ok:
            raise OSError(project.error() or "QGIS gave no reason")


        return _normalised(_dom(bytes(doc.toByteArray(-1))) if doc is not None else _document(path))
    finally:
        for leftover in (path, os.path.splitext(path)[0] + ".qgd"):
            try:
                if os.path.exists(leftover):
                    os.remove(leftover)
            except OSError as exc:
                log_warning(f"In-place roll back left {os.path.basename(leftover)}: {exc}")


def _text(element) -> str:
    from qgis.PyQt.QtXml import QDomDocument

    holder = QDomDocument()
    holder.appendChild(holder.importNode(element, True))
    return holder.toString(-1)


def _layer_elements(doc) -> dict:

    found = {}
    holder = doc.documentElement().firstChildElement("projectlayers")
    element = holder.firstChildElement("maplayer")
    while not element.isNull():
        found[element.firstChildElement("id").text()] = element
        element = element.nextSiblingElement("maplayer")
    return found


def _elements(doc, tag: str) -> list:






    nodes = doc.elementsByTagName(tag)
    return [nodes.at(i).toElement() for i in range(nodes.count())]


def _rest(doc, leave_out=()) -> str:





    root = doc.documentElement()
    held = []
    for name in leave_out:
        section = root.firstChildElement(name)
        while not section.isNull():
            following = section.nextSiblingElement(name)
            held.append((section, section.nextSibling()))
            root.removeChild(section)
            section = following
    try:
        return doc.toString(-1)
    finally:
        for section, after in reversed(held):
            if after.isNull():
                root.appendChild(section)
            else:
                root.insertBefore(section, after)


def _normalised(doc):







    root = doc.documentElement()
    for name in _VOLATILE_ROOT_ATTRIBUTES:
        root.removeAttribute(name)
    gps = root.firstChildElement("ProjectGpsSettings")
    if not gps.isNull() and gps.attribute("destinationFollowsActiveLayer") == "1":
        for name in _FOLLOWED_GPS_ATTRIBUTES:
            gps.removeAttribute(name)
    settings = root.firstChildElement("snapping-settings").firstChildElement("individual-layer-settings")
    if not settings.isNull():
        children = []
        child = settings.firstChildElement()
        while not child.isNull():
            children.append(child)
            child = child.nextSiblingElement()
        for child in sorted(children, key=lambda element: element.attribute("id")):
            settings.appendChild(child)
    for element in _elements(doc, "defaultAction"):
        if element.attribute("value") == _NO_ACTION:
            element.parentNode().removeChild(element)
    return doc


def _tree_places(doc) -> dict:

    places: dict = {}

    def walk(group, path):
        index = 0
        child = group.firstChildElement()
        while not child.isNull():
            tag = child.tagName()
            if tag == "layer-tree-layer":
                places[child.attribute("id")] = (path, index, child)
                index += 1
            elif tag == "layer-tree-group":
                walk(child, path + [child.attribute("name")])
                index += 1
            child = child.nextSiblingElement()

    root = doc.documentElement().firstChildElement("layer-tree-group")
    if not root.isNull():
        walk(root, [])
    return places


def _group_at(root, path: list):
    from qgis.core import QgsLayerTreeGroup

    group = root
    for name in path:
        group = next((node for node in group.children()
                      if isinstance(node, QgsLayerTreeGroup) and node.name() == name), None)
        if group is None:
            return None
    return group


def _memory_same(snapshot, layer) -> bool:

    record = snapshot.layers.get(layer.id()) or {}
    captured = snapshot.memory_features.get(layer.id())
    if captured is None:
        return record.get("feature_count") == 0 and held_features(layer) == 0
    if layer.subsetString() or held_features(layer) != len(captured):
        return False
    return _values_digest(stored_features(layer).getFeatures()) == _values_digest(captured)


def _values_digest(features) -> bytes:

    digest = hashlib.blake2b(digest_size=20)
    for feature in features:
        digest.update(repr(list(feature.attributes())).encode("utf-8", "replace"))
        digest.update(bytes(feature.geometry().asWkb()) if feature.hasGeometry() else b"\0")
    return digest.digest()


def _needs_whole_read(element) -> bool:




    return (element.attribute("embedded") == "1"
            or element.firstChildElement("auxiliaryLayer").hasAttribute("key"))


def _captured_sections(snapshot) -> bytes:
    path = os.path.join(snapshot.dir, SECTIONS_FILE)
    if not os.path.isfile(path):
        return b""
    with open(path, "rb") as fh:
        return fh.read()


def _source_document(snapshot):

    doc = _document(snapshot.project_path)
    path = os.path.join(snapshot.dir, LAYER_SECTIONS_FILE)
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            sections = _layer_sections_by_id(fh.read())
        if sections:
            _put_layer_sections(doc, doc.documentElement(), sections)
    return doc


def _read_layers(project, snapshot, back: list, source) -> list:

    elements = _layer_elements(source)
    file_name = project.fileName()
    failed = []
    with _signals_blocked(project):
        project.setFileName(snapshot.project_path)
    try:
        with read_back():
            for lid in back:
                layer = None
                try:
                    if project.readLayer(elements[lid]):
                        layer = project.mapLayer(lid)
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"In-place roll back could not read layer {lid}: {exc}")
                if layer is None or not layer.isValid():
                    failed.append(lid)
    finally:
        with _signals_blocked(project):
            put_file_name(project, file_name)
    return failed


def _put_nodes(project, back: list, places: dict) -> bool:







    from qgis.core import QgsLayerTreeLayer, QgsReadWriteContext

    root = project.layerTreeRoot()
    context = QgsReadWriteContext()
    context.setPathResolver(project.pathResolver())
    made = [node for node in root.findLayers() if node.layerId() in set(back)]
    for node in made:
        node.setCustomProperty(_MADE, True)
    try:

        for lid in sorted((lid for lid in back if lid in places), key=lambda lid: _order(places, lid)):
            path, index, element = places[lid]
            group = _group_at(root, path)
            if group is None:
                return False
            node = QgsLayerTreeLayer.readXml(element, context)
            if node is None:
                return False
            node.resolveReferences(project)
            group.insertChildNode(_position(group, index), node)
    finally:
        for node in made:
            node.parent().removeChildNode(node)
    return True


def _position(group, index: int) -> int:

    seen = 0
    for position, child in enumerate(group.children()):
        if child.customProperty(_MADE):
            continue
        if seen == index:
            return position
        seen += 1
    return len(group.children())


def _order(places: dict, lid: str) -> tuple:
    path, index, _element = places[lid]
    return (len(path), tuple(path), index)


def _refill(snapshot, project, back: list) -> list:

    short = []
    for lid in back:
        layer = project.mapLayer(lid)
        if not (isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory"):
            continue
        record = snapshot.layers.get(lid) or {}
        captured = snapshot.memory_features.get(lid)
        copy = snapshot.memory_files.get(lid)
        if captured is not None:
            expected = len(captured)
            if captured:
                layer.dataProvider().addFeatures(captured)
        elif copy is not None:
            expected = int(copy[1])
            refill_from_copy(layer, copy[0], *copy[2:3])
        else:
            expected = int(record.get("feature_count") or 0)
        layer.updateExtents()
        if held_features(layer) < expected:
            short.append(str(layer.name()))
            continue
        subset = record.get("subset") or ""
        if subset and layer.setSubsetString(subset) is False:
            short.append(str(layer.name()))
    return short


def _tree_back(project, doc) -> bool:







    from qgis.core import QgsLayerTree, QgsReadWriteContext

    root_el = doc.documentElement()
    tree_el = root_el.firstChildElement("layer-tree-group")
    if tree_el.isNull():
        return False
    for el in _elements(doc, "layer-tree-group") + _elements(doc, "layer-tree-layer"):
        if el.attribute("embedded") == "1":
            return False
    context = QgsReadWriteContext()
    context.setPathResolver(project.pathResolver())
    parsed = QgsLayerTree.readXml(tree_el, context)
    if parsed is None:
        return False
    parsed.resolveReferences(project)
    parsed_ids = {node.layerId() for node in parsed.findLayers()}
    if not set(project.mapLayers().keys()).issubset(parsed_ids):
        return False
    root = project.layerTreeRoot()
    old_children = list(root.children())
    new_children = [child.clone() for child in parsed.children()]
    for child in new_children:
        root.addChildNode(child)
    for child in old_children:
        root.removeChildNode(child)
    for key in list(root.customProperties()):
        if key not in parsed.customProperties():
            root.removeCustomProperty(key)
    for key in parsed.customProperties():
        root.setCustomProperty(key, parsed.customProperty(key))
    return True


def _project_settings_back(project, source, back: list) -> None:

    if not back:
        return
    from qgis.core import QgsSnappingConfig

    root = source.documentElement()
    if not root.firstChildElement("snapping-settings").isNull():
        config = QgsSnappingConfig(project)
        config.readProject(source)


        listed = set()
        item = root.firstChildElement("snapping-settings").firstChildElement(
            "individual-layer-settings").firstChildElement("layer-setting")
        while not item.isNull():
            listed.add(item.attribute("id"))
            item = item.nextSiblingElement("layer-setting")
        extra = [layer for layer in config.individualLayerSettings() if layer.id() not in listed]
        if extra:
            config.removeLayers(extra)
        project.setSnappingConfig(config)
    if not root.firstChildElement("visibility-presets").isNull():
        project.mapThemeCollection().readXml(source)
    else:
        themes = project.mapThemeCollection()
        for name in list(themes.mapThemes()):
            themes.removeMapTheme(name)
    tree = root.firstChildElement("layer-tree-group")
    order = tree.firstChildElement("custom-order")
    if not order.isNull():
        project.layerTreeRoot().setHasCustomLayerOrder(order.attribute("enabled") == "1")
        layers = []
        item = order.firstChildElement("item")
        while not item.isNull():
            layer = project.mapLayer(item.text())
            if layer is not None:
                layers.append(layer)
            item = item.nextSiblingElement("item")
        project.layerTreeRoot().setCustomLayerOrder(layers)


def put_back_in_place(snapshot) -> dict | None:





    _last["refusal"] = ""
    if not snapshot.captured or not os.path.isfile(snapshot.project_path):
        return _refuse("the restore point has no copy", "no_copy")
    if not snapshot.quiet:
        return _refuse("the copy was written the old way, signals and all", "not_quiet")
    project = QgsProject.instance()
    started = time.monotonic()
    try:
        return _put_back(snapshot, project, started)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"In-place roll back gave way to a whole restore: {exc}")
        _last["refusal"] = "exception:" + type(exc).__name__[:40]
        return None


def _put_back(snapshot, project, started: float) -> dict | None:



    if any(isinstance(layer, QgsVectorLayer) and layer.isEditable() and layer.isModified()
           for layer in project.mapLayers().values()):
        return _refuse("an edit session is open", "edit_session")
    captured_sections = _captured_sections(snapshot)
    if _core_sections(project) != captured_sections:
        return _refuse("the relations changed", "relations_changed")
    then = _normalised(_document(snapshot.project_path))
    now = _write_now(project, snapshot.dir, bool(snapshot.own_paths))
    layouts_back = _section(then, _LAYOUTS) != _section(now, _LAYOUTS)
    kept_apart = _LAYER_SECTIONS + (_LAYOUTS,)
    if _rest(then, kept_apart) != _rest(now, kept_apart):
        return _refuse("a project setting changed", "setting:" + _differing_section(then, now, kept_apart))
    if layouts_back and designer_guard.holds_3d():

        return _refuse("a layout to put back holds a 3D map", "layouts_3d")
    then_layers, now_layers = _layer_elements(then), _layer_elements(now)
    added = [lid for lid in now_layers if lid not in then_layers]
    changed = {lid for lid in then_layers
               if lid in now_layers and _text(then_layers[lid]) != _text(now_layers[lid])}
    groups = snapshot._groups_to_put_back()
    if groups:
        keys = {snapshot._path_key(src) for group in groups for src, _dst in group}
        for lid, layer in project.mapLayers().items():
            path = layer_file_path(layer)
            if lid in then_layers and path and snapshot._path_key(path) in keys:
                changed.add(lid)
    snapshot.wait_for_features(2.0)
    for lid, layer in project.mapLayers().items():
        if (lid in then_layers and lid not in changed and isinstance(layer, QgsVectorLayer)
                and layer.providerType() == "memory" and not _memory_same(snapshot, layer)):
            changed.add(lid)
    back = [lid for lid in then_layers if lid not in now_layers or lid in changed]
    if not added and not back and not groups and not layouts_back:
        if _rest(then) != _rest(now):
            diff_tag = _differing_section(then, now)
            if diff_tag not in ("layer-tree-group", "layerorder", "visibility-presets", "snapping-settings"):
                return _refuse("the layer tree or a layer setting of the project changed",
                               "tree:" + diff_tag)
            tree_changed = (_section(then, "layer-tree-group") != _section(now, "layer-tree-group")
                            or _section(then, "layerorder") != _section(now, "layerorder"))
            with _canvas_held():
                if tree_changed and not _tree_back(project, then):
                    return _refuse("the layer tree could not be put back in place", "tree:layer-tree-group")
                _project_settings_back(project, then, ["*"])
            _refresh_canvas()
            proof = _as_copied(_write_now(project, snapshot.dir, bool(snapshot.own_paths)), then, back)
            copied, written = _rest(then), _rest(proof)
            if written != copied:
                return _refuse("the project still differs after the layer tree came back: "
                               + _first_difference(copied, written), "proof:" + _differing_section(then, proof))
            project.setDirty(not snapshot._same_as_saved(project.fileName()))
            log(f"Roll back of run {snapshot.run_id[:8]} in place: layer tree restored "
                f"({time.monotonic() - started:.2f} s, no layer read)")
            return _outcome(0, 0, [], [], "Project restored.")
        log(f"Roll back of run {snapshot.run_id[:8]}: nothing differs from the restore point "
            f"({time.monotonic() - started:.2f} s, no layer read)")
        project.setDirty(not snapshot._same_as_saved(project.fileName()))
        return _outcome(0, 0, [], [], "Nothing to put back.")
    if any(_needs_whole_read(then_layers[lid]) for lid in back):
        return _refuse("a layer is embedded or has auxiliary storage", "embedded_or_auxiliary")
    if captured_sections and any(lid.encode("utf-8") in captured_sections for lid in back):
        return _refuse("a layer to read back is in a relation", "layer_in_relation")
    feature_pass = getattr(snapshot, "_pass", None)

    def _still_writing() -> bool:
        planned_now = set(getattr(feature_pass, "memory_planned", None) or {})
        pass_files = getattr(feature_pass, "memory_files", None) or {}
        pass_feats = getattr(feature_pass, "memory_features", None) or {}
        return any(
            lid in planned_now
            and lid not in snapshot.memory_features and lid not in pass_feats
            and lid not in snapshot.memory_files and lid not in pass_files
            for lid in back
        )

    if feature_pass is not None:
        if _still_writing():



            deadline = time.monotonic() + 10.0
            while _still_writing() and time.monotonic() < deadline:
                if feature_pass.wait_copies(min(0.05, max(0.0, deadline - time.monotonic()))):
                    break




        snapshot.wait_for_features(0.0)
        pass_feats = getattr(feature_pass, "memory_features", None)
        if isinstance(pass_feats, dict) and snapshot.memory_features is not pass_feats:
            snapshot.memory_features.update(dict(pass_feats))
        pass_files = getattr(feature_pass, "memory_files", None)
        if isinstance(pass_files, dict) and snapshot.memory_files is not pass_files:
            snapshot.memory_files.update(dict(pass_files))
    if _still_writing():
        return _refuse("a memory layer's copy is still being written", "memory_copy_writing")


    for lid in back:
        record = snapshot.layers.get(lid) or {}
        if (record.get("provider") == "memory" and int(record.get("feature_count") or 0) > 0
                and lid not in snapshot.memory_features and lid not in snapshot.memory_files):
            return _refuse("a memory layer's copy is unavailable", "memory_copy_missing")

    leaving = [lid for lid in added + sorted(changed) if project.mapLayer(lid) is not None]


    if groups and snapshot.files_blocked_now(
            strict=True, freed_layers=[project.mapLayer(lid) for lid in leaving]) is not None:
        return _refuse("a file to put back cannot be written now", "files_blocked")

    group_keys = {snapshot._path_key(src) for group in groups for src, _dst in group}
    files_put_back: list = []
    with _canvas_held():
        if groups:
            try:
                from qgis.utils import iface
                for canvas in (iface.mapCanvases() if iface is not None else []):
                    canvas.stopRendering()
            except Exception:  # noqa: BLE001  # nosec B110
                pass
        for lid in leaving:
            layer = project.mapLayer(lid)
            if isinstance(layer, QgsVectorLayer) and layer.isEditable() and not layer.isModified():
                layer.rollBack()
            lpath = layer_file_path(layer) if group_keys and layer is not None else None
            release_pooled_handles(
                layer,
                rasters=bool(lpath and snapshot._path_key(lpath) in group_keys),
            )
        if leaving:
            project.removeMapLayers(leaving)
        for group in groups:
            pairs = [(src, dst) for src, dst in group
                     if not src.lower().endswith((".qgs", ".qgz")) and not _same_content(dst, src)]
            if pairs:
                restore_group(pairs)
                files_put_back.extend(src for src, _dst in pairs)
        source = _source_document(snapshot)
        failed = _read_layers(project, snapshot, back, source)
        if failed:
            return _refuse(f"{len(failed)} layer(s) could not be read back", "layer_read_failed")
        if not _put_nodes(project, back, _tree_places(source)):
            if not _tree_back(project, source):
                return _refuse("a layer tree group is gone", "group_gone")
        short = _refill(snapshot, project, back)
        if short:
            return _refuse("memory features did not all come back: " + ", ".join(short[:3]), "memory_short")
        _project_settings_back(project, source, back)
        if layouts_back:
            _layouts_back(project, source)
    _refresh_canvas()
    if groups or files_put_back:
        snapshot._restamp()


    proof = _as_copied(_write_now(project, snapshot.dir, bool(snapshot.own_paths)), then, back)
    copied, written = _rest(then), _rest(proof)
    if written != copied and _differing_section(then, proof) in (
            "layer-tree-group", "layerorder", "visibility-presets", "snapping-settings"):


        with _canvas_held():
            if _tree_back(project, source):
                _project_settings_back(project, source, back or ["*"])
        _refresh_canvas()
        proof = _as_copied(_write_now(project, snapshot.dir, bool(snapshot.own_paths)), then, back)
        copied, written = _rest(then), _rest(proof)
    if written != copied:
        return _refuse("the project still differs after the layers came back: "
                       + _first_difference(copied, written), "proof:" + _differing_section(then, proof))
    if snapshot._groups_to_put_back() or _core_sections(project) != captured_sections:
        return _refuse("a file or a relation still differs", "file_or_relation_differs")
    for lid in back:
        layer = project.mapLayer(lid)
        if (lid in snapshot.memory_features and isinstance(layer, QgsVectorLayer)
                and not layer.subsetString() and not _memory_same(snapshot, layer)):
            return _refuse(f"memory layer {layer.name()} differs after its refill", "memory_differs")
    project.setDirty(not snapshot._same_as_saved(project.fileName()))
    if snapshot.quiet:
        from . import snapshot_watch
        snapshot_watch.watch(project)
        snapshot_watch.remember(snapshot.dir, snapshot.quiet, snapshot.own_paths, snapshot.layer_ids,
                                snapshot.project_state, project=project)
    log(f"Roll back of run {snapshot.run_id[:8]} in place: {len(added)} layer(s) removed, {len(back)} read back, "
        f"{len(files_put_back)} file(s) put back, {time.monotonic() - started:.2f} s")
    return _outcome(len(added), len(back), files_put_back, back, "Project restored.")


def _section(doc, tag: str) -> str:
    element = doc.documentElement().firstChildElement(tag)
    return "" if element.isNull() else _text(element)


def _layouts_back(project, source) -> None:








    names = designer_guard.open_layouts()
    designer_guard.close_designers()
    project.layoutManager().readXml(source.documentElement(), source)
    designer_guard.reopen(names)


def _as_copied(proof, then, back: list):








    copied, written = _layer_elements(then), _layer_elements(proof)
    memory = set()
    for lid in back:
        if (lid in copied and lid in written
                and copied[lid].firstChildElement("provider").text() == "memory"):
            old = written[lid].firstChildElement("datasource")
            if not old.isNull():
                written[lid].replaceChild(proof.importNode(copied[lid].firstChildElement("datasource"), True), old)
                memory.add(lid)
    if memory:
        sources = {element.attribute("id"): element.attribute("source")
                   for element in _elements(then, "layer-tree-layer") if element.attribute("id") in memory}
        for element in _elements(proof, "layer-tree-layer"):
            lid = element.attribute("id")
            if lid in sources:
                element.setAttribute("source", sources[lid])
    return proof


def _first_difference(a: str, b: str) -> str:

    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return f"copy ...{a[max(0, at - 80):at + 80]!r} / now ...{b[max(0, at - 80):at + 80]!r}"




_last = {"refusal": ""}


def last_refusal() -> str:
    return _last["refusal"]


def _differing_section(a, b, leave_out=()) -> str:




    def sections(doc):
        out: dict = {}
        child = doc.documentElement().firstChildElement()
        while not child.isNull():
            tag = child.tagName()
            if tag not in leave_out and tag != "projectlayers":
                out.setdefault(tag, []).append(_text(child))
            child = child.nextSiblingElement()
        return out

    try:
        first, second = sections(a), sections(b)
        for tag in list(first) + [t for t in second if t not in first]:
            if first.get(tag) != second.get(tag):
                return tag[:40]
    except Exception:  # noqa: BLE001
        return "unknown"
    return "projectlayers" if "projectlayers" not in leave_out else "root"


def _refuse(why: str, code: str) -> None:
    _last["refusal"] = code[:60]
    log(f"In-place roll back not possible ({why}): the whole project is read back")
    return


def _outcome(removed: int, read: int, files: list, back: list, message: str) -> dict:
    project = QgsProject.instance()
    return {"ok": True, "project_read": True, "in_place": True, "layers_removed": removed,
            "layers_read_back": read, "files_restored": list(files), "files_put_back": list(files),
            "layers": len(project.mapLayers()), "file_restore_errors": [],
            "memory_layers_refilled": 0, "memory_layers_incomplete": [], "message": message}
