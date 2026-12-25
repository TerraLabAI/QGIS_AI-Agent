# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import contextlib
import os
import shutil
import threading

from .logger import log_warning
from .qt_compat import enum_member


def put_file_name(project, name) -> None:







    try:
        project.setFileName(name or None)
    except TypeError:
        project.setFileName(name or "")


@contextlib.contextmanager
def _signals_blocked(project):










    block = getattr(project, "blockSignals", None)
    previous = block(True) if callable(block) else False
    try:
        yield
    finally:
        if callable(block):
            block(bool(previous))


@contextlib.contextmanager
def name_kept(project, file_name: str | None = None, dirty: bool | None = None):










    from .project_identity import _kept_name

    file_name = project.fileName() if file_name is None else file_name
    dirty = project.isDirty() if dirty is None else dirty
    _kept_name.append(file_name)
    try:
        yield
    finally:
        _kept_name.pop()
        try:
            put_file_name(project, file_name)
            project.setDirty(dirty)
        except Exception:  # noqa: BLE001  # nosec B110
            pass


@contextlib.contextmanager
def _paths_absolute(project, on: bool = True):










    try:
        from qgis.core import Qgis

        from .qt_compat import enum_member

        absolute = enum_member(Qgis, "FilePathType", "Absolute")
        own = project.filePathStorage() if on else None
    except Exception:  # noqa: BLE001
        own = None
    if own is None:
        yield ""
        return
    project.setFilePathStorage(absolute)
    try:
        yield "absolute" if own == absolute else "relative"
    finally:
        project.setFilePathStorage(own)


_GRAB_TYPE = "terralab-snapshot-grab"
_grab_class = None


def _grab(held: list):


    global _grab_class
    if _grab_class is None:
        from qgis.core import Qgis, QgsAnnotationItem, QgsRectangle
        from qgis.PyQt.QtXml import QDomDocument

        class Grab(QgsAnnotationItem):
            def __init__(self, sink):
                super().__init__()
                self._sink = sink

            def type(self):
                return _GRAB_TYPE

            def boundingBox(self, *_args):
                return QgsRectangle()

            def flags(self):

                return enum_member(Qgis, "AnnotationItemFlag", "ScaleDependentBoundingBox", 0)

            def render(self, *_args):
                return None

            def writeXml(self, _element, document, _context):
                self._sink.append(QDomDocument(document))
                return True

            def readXml(self, *_args):
                return True

            def clone(self):
                return Grab([])

        _grab_class = Grab
    return _grab_class(held)


def project_document(project, path: str):













    from .host_platform import retry_file_op

    annotations = getattr(project, "mainAnnotationLayer", lambda: None)()
    if annotations is None or not path.lower().endswith(".qgs") or os.path.exists(path):
        return None
    backup = path + "~"
    held: list = []
    os.mkdir(path)
    blocked = annotations.blockSignals(True)
    item_id = ""
    try:
        item_id = annotations.addItem(_grab(held))
        project.write(path)
    finally:
        if item_id:
            annotations.removeItem(item_id)
        annotations.blockSignals(blocked)
        retry_file_op(os.rmdir, path)
    finished = os.path.isfile(backup)
    if finished:
        retry_file_op(os.remove, backup)
    if not finished or not held:
        return None
    doc = held.pop()
    items = doc.documentElement().firstChildElement("main-annotation-layer").firstChildElement("items")
    for node in _children(items):
        if node.toElement().attribute("id") == item_id:
            items.removeChild(node)
    if any(node.toElement().attribute("type") == _GRAB_TYPE for node in _children(items)):
        return None
    return doc


def write_document(doc, path: str) -> None:

    with open(path, "wb") as fh:
        fh.write(doc.toByteArray(2))




_ROOM_FOR_LATER = 512 * 1024 * 1024


def _text_unlocked(doc):



    from qgis.PyQt.QtCore import QByteArray, QIODevice, QTextStream

    text = QByteArray()
    stream = QTextStream(text, enum_member(QIODevice, "OpenModeFlag", "WriteOnly"))
    if hasattr(stream, "setCodec"):
        stream.setCodec("UTF-8")
    doc.save(stream, 2)
    stream.flush()
    del stream
    return text


def _empty_unlocked(doc) -> None:


    from qgis.PyQt.QtCore import QBuffer, QIODevice

    other = QBuffer()
    other.setData(b"<a/>")
    other.open(enum_member(QIODevice, "OpenModeFlag", "ReadOnly"))
    doc.setContent(other)


class _DueCopy:








    def __init__(self, held: list, path: str):
        self._held = held
        self._data = None
        self._lock = threading.Lock()
        self.path = path
        self.over = False
        self.refused = False

    def finish(self) -> None:
        error = ""
        with self._lock:
            if self.over:
                return
            try:
                self._write()
                self.over = True
                self.refused = False
            except Exception as exc:  # noqa: BLE001
                self.refused = True
                error = f"{type(exc).__name__}: {exc}"
        if error:
            log_warning(f"Snapshot copy not written yet: {error}")

    def _write(self) -> None:
        from .host_platform import remove_quietly, retry_file_op

        if self._data is None:
            self._data = _text_unlocked(self._held[0])
            _empty_unlocked(self._held.pop())
        part = self.path + ".part"
        try:
            with open(part, "wb") as fh:
                fh.write(self._data)
            retry_file_op(os.replace, part, self.path)
        except OSError:
            remove_quietly(part)
            raise
        self._data = None

    def drop(self) -> None:
        with self._lock:
            self.over = True
            self._data = None
            self._held.clear()


_due: dict[str, _DueCopy] = {}


def write_soon(held: list, path: str, now: bool = False) -> None:



    from .background import start_kept_thread

    copy = _DueCopy(held, path)
    _due[path] = copy
    if now or shutil.disk_usage(os.path.dirname(path)).free < _ROOM_FOR_LATER:
        copy.finish()
        if not copy.over:
            raise OSError("the disk refused the copy")
        return
    start_kept_thread(copy.finish, name="ai-agent-snapshot-copy")


def copy_due(path: str) -> bool:

    copy = _due.get(path)
    if copy is not None and copy.over:
        _due.pop(path, None)
        return False
    return copy is not None


def copy_coming(path: str) -> bool:

    return copy_due(path) and not _due[path].refused


def settle(path: str) -> None:


    copy = _due.get(path)
    if copy is not None:
        copy.finish()
        copy_due(path)


def drop_copy(path: str) -> None:

    copy = _due.pop(path, None)
    if copy is not None:
        copy.drop()


def settle_all() -> None:

    for path in list(_due):
        settle(path)


def _paths_back(project, own: str) -> None:

    if not own:
        return
    from qgis.core import Qgis

    project.setFilePathStorage(enum_member(Qgis, "FilePathType", "Absolute" if own == "absolute" else "Relative"))


def _enum_int(value) -> int:
    return int(getattr(value, "value", value))


def _core_sections(project) -> bytes:









    manager = project.relationManager()
    relations = dict(manager.relations() or {})
    polymorphic = dict(manager.polymorphicRelations() or {})
    if not relations and not polymorphic:
        return b""
    from qgis.core import Qgis
    from qgis.PyQt.QtXml import QDomDocument

    generated = _enum_int(enum_member(Qgis, "RelationshipType", "Generated"))
    doc = QDomDocument()
    root = doc.createElement("qgis")
    doc.appendChild(root)
    node = doc.createElement("relations")
    root.appendChild(node)
    for relation in relations.values():

        if _enum_int(relation.type()) != generated:
            relation.writeXml(node, doc)
    node = doc.createElement("polymorphicRelations")
    root.appendChild(node)
    for relation in polymorphic.values():
        relation.writeXml(node, doc)
    return bytes(doc.toByteArray())




_CORE_SECTIONS = ("relations", "polymorphicRelations")
SECTIONS_FILE = "sections.xml"


COPY_FILE = "project.qgs"


RESTORE_FILE = "restore.qgz"


def _children(element) -> list:
    nodes = element.childNodes()
    return [nodes.at(i) for i in range(nodes.count())]


def _dom(data: bytes):
    from qgis.PyQt.QtXml import QDomDocument

    doc = QDomDocument()
    doc.setContent(data)
    root = doc.documentElement()
    if root.isNull() or root.tagName() != "qgis":
        raise ValueError("not a project document")
    return doc


def _handler_sections(project):







    signal = getattr(project, "writeProject", None)
    if signal is None or not hasattr(signal, "emit"):
        return None
    from qgis.PyQt.QtXml import QDomDocument

    doc = QDomDocument()
    doc.appendChild(doc.createElement("qgis"))
    signal.emit(doc)
    return doc




LAYER_SECTIONS_FILE = "layer_sections.xml"


def _layer_handler_sections(project) -> bytes:








    signal = getattr(project, "writeMapLayer", None)
    if signal is None or not hasattr(signal, "emit"):
        return b""
    try:
        if project.receivers(signal) <= 0:
            return b""
    except Exception:  # nosec B110
        pass
    from qgis.PyQt.QtXml import QDomDocument

    doc = QDomDocument()
    root = doc.createElement("qgis")
    doc.appendChild(root)
    holder = doc.createElement("layerSections")
    root.appendChild(holder)
    kept = False
    for lid, layer in project.mapLayers().items():
        element = doc.createElement("maplayer")
        signal.emit(layer, element, doc)
        if element.hasChildNodes() or element.attributes().count():
            wrapper = doc.createElement("layer")
            wrapper.setAttribute("id", lid)
            wrapper.appendChild(element)
            holder.appendChild(wrapper)
            kept = True
    return bytes(doc.toByteArray()) if kept else b""


def _layer_sections_by_id(data: bytes) -> dict:

    found = {}
    for holder in _children(_dom(data).documentElement()):
        if holder.nodeName() != "layerSections":
            continue
        for node in _children(holder):
            wrapper = node.toElement()
            inner = wrapper.firstChildElement("maplayer") if not wrapper.isNull() else None
            if inner is not None and not inner.isNull() and wrapper.attribute("id"):
                found[wrapper.attribute("id")] = inner
    return found


def _put_layer_sections(doc, root, sections: dict) -> bool:

    added = False
    layers = root.firstChildElement("projectlayers")
    for node in ([] if layers.isNull() else _children(layers)):
        element = node.toElement()
        if element.isNull() or element.tagName() != "maplayer":
            continue
        captured = sections.get(element.firstChildElement("id").text())
        if captured is None:
            continue
        attributes = captured.attributes()
        for i in range(attributes.count()):
            attribute = attributes.item(i).toAttr()
            if not element.hasAttribute(attribute.name()):
                element.setAttribute(attribute.name(), attribute.value())
                added = True
        for child in _children(captured):
            element.appendChild(doc.importNode(child, True))
            added = True
    return added


def _merged_copy(project_path: str, target: str, captured: bytes | None, current,
                 layers: bytes | None = None) -> bool:









    import zipfile

    additions = []
    if captured:
        additions = [(node, True) for node in _children(_dom(captured).documentElement())
                     if node.nodeName() in _CORE_SECTIONS]
    if current is not None:
        additions += [(node, False) for node in _children(current.documentElement())
                      if node.nodeName() not in _CORE_SECTIONS]
    layer_sections = _layer_sections_by_id(layers) if layers else {}
    if not additions and not layer_sections:
        return False
    if not project_path.lower().endswith(".qgz"):
        return _merged_document(project_path, target, additions, layer_sections)
    with zipfile.ZipFile(project_path) as archive:
        members = archive.namelist()
        name = next((m for m in members if m.lower().endswith(".qgs")), "")
        if not name:
            raise ValueError("no project document in the snapshot")
        doc = _dom(archive.read(name))
        if not _merge_into(doc, additions, layer_sections):
            return False
        with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as out:
            for member in members:
                out.writestr(member, bytes(doc.toByteArray()) if member == name else archive.read(member))
    return True


def _merged_document(project_path: str, target: str, additions: list, layer_sections: dict) -> bool:



    import zipfile

    with open(project_path, "rb") as fh:
        doc = _dom(fh.read())
    if not _merge_into(doc, additions, layer_sections):
        return False
    stem = os.path.splitext(project_path)[0]
    name = os.path.basename(project_path)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as out:
        out.writestr(name, bytes(doc.toByteArray()))
        if os.path.isfile(stem + ".qgd"):
            out.write(stem + ".qgd", os.path.splitext(name)[0] + ".qgd")
        attachments = stem + "_attachments.zip"
        if os.path.isfile(attachments):
            with zipfile.ZipFile(attachments) as attached:
                for member in attached.namelist():
                    out.writestr(member, attached.read(member))
    return True


def _merge_into(doc, additions: list, layer_sections: dict) -> bool:

    root = doc.documentElement()
    present = {node.nodeName() for node in _children(root)}
    added = False
    for node, replace in additions:
        section = node.nodeName()
        if replace:
            for old in _children(root):
                if old.nodeName() == section:
                    root.removeChild(old)
        elif section in present:
            continue
        root.appendChild(doc.importNode(node, True))
        added = True
    if layer_sections and _put_layer_sections(doc, root, layer_sections):
        added = True
    return added
