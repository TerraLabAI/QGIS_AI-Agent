# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import contextlib
import hashlib
import os
import time
import xml.etree.ElementTree as ET  # nosec B405

from qgis.core import QgsProviderRegistry

from .logger import log_warning
from .report_layouts import report_layouts
from .settings import account_dir

_SQLITE_EXTENSIONS = (".gpkg", ".sqlite", ".sqlite3", ".db")



_SNAPSHOTS = {"dir": ""}






_HELD: set[str] = set()


def hold_snapshot(path: str) -> None:

    if path:
        _HELD.add(os.path.normpath(str(path)))


def release_snapshot(path: str) -> None:
    _HELD.discard(os.path.normpath(str(path or "")))


def held_snapshots() -> set:
    return set(_HELD)


def snapshots_dir() -> str:
    path = os.path.join(account_dir(), "snapshots")
    if path != _SNAPSHOTS["dir"]:
        os.makedirs(path, exist_ok=True)
        _SNAPSHOTS["dir"] = path
    return path


def checkpoints_dir() -> str:

    path = os.path.join(account_dir(), "checkpoints")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        log_warning(f"Checkpoint folder not writable: {exc}")
    return path


def folder_bytes(path: str) -> int:

    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _folder_freshness(path: str) -> float:







    newest = 0.0
    try:
        newest = os.path.getmtime(path)
    except OSError:
        pass
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, name)))
            except OSError:
                continue
    return newest


def inside(root: str, path: str) -> bool:

    if not root or not path:
        return False
    try:
        root = os.path.realpath(root)
        target = os.path.realpath(path)
        return os.path.commonpath([root, target]) == root
    except (ValueError, OSError):
        return False


def _map_canvas():

    try:
        import qgis.utils

        return qgis.utils.iface.mapCanvas() if qgis.utils.iface is not None else None
    except Exception:  # noqa: BLE001
        return None


def _refresh_canvas() -> None:
    canvas = _map_canvas()
    if canvas is None:
        return
    try:
        canvas.refresh()
    except Exception:  # nosec B110
        pass


@contextlib.contextmanager
def _canvas_held():











    canvas = _map_canvas()
    rendering = True
    view = None
    if canvas is not None:
        try:
            view = (canvas.extent(), canvas.mapSettings().destinationCrs())
            rendering = bool(canvas.renderFlag())
            canvas.stopRendering()
            canvas.setRenderFlag(False)
        except Exception:  # noqa: BLE001
            canvas = None
    held_tree = None
    try:
        import qgis.utils

        tree = qgis.utils.iface.layerTreeView() if qgis.utils.iface is not None else None
        if tree is not None and tree.updatesEnabled():
            tree.setUpdatesEnabled(False)
            held_tree = tree
    except (AttributeError, RuntimeError):
        pass
    cursor_set = False
    try:
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QApplication

        from .qt_compat import enum_member

        if QApplication.instance() is not None:
            QApplication.setOverrideCursor(enum_member(Qt, "CursorShape", "WaitCursor"))
            cursor_set = True
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Restore runs without the wait cursor: {exc}")
    try:
        yield
    finally:
        if held_tree is not None:
            with contextlib.suppress(RuntimeError):
                held_tree.setUpdatesEnabled(True)
        if canvas is not None:
            _view_back(canvas, view)
            try:
                canvas.setRenderFlag(rendering)
            except Exception:  # nosec B110
                pass
        if cursor_set:
            try:
                from qgis.PyQt.QtWidgets import QApplication

                QApplication.restoreOverrideCursor()
            except Exception:  # nosec B110
                pass


def _view_back(canvas, view) -> None:

    if view is None:
        return
    extent, crs = view
    try:
        now = canvas.mapSettings().destinationCrs()
        if not crs.isValid() or not now.isValid() or now == crs:
            return
        from qgis.core import QgsCoordinateTransform, QgsProject

        canvas.setExtent(QgsCoordinateTransform(crs, now, QgsProject.instance()).transformBoundingBox(extent))
    except Exception:  # noqa: BLE001
        try:
            canvas.zoomToFullExtent()
        except Exception:  # nosec B110
            pass


def _stamp(path: str) -> tuple[int, ...] | None:






    try:
        st = os.stat(path)
    except OSError:
        return None
    stamp = (int(st.st_size), int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))))
    if os.path.splitext(path)[1].lower() not in _SQLITE_EXTENSIONS:
        return stamp
    try:
        wal = os.stat(path + "-wal")
        wal_stamp = (int(wal.st_size), int(getattr(wal, "st_mtime_ns", int(wal.st_mtime * 1e9))))
        if not wal.st_size:


            wal_stamp = (-1, -1)
    except OSError:
        wal_stamp = (-1, -1)
    return stamp + wal_stamp


def _file_hash(path: str) -> str | None:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def layer_file_path(layer) -> str | None:

    path = source_path(layer)
    return path if path and os.path.isfile(path) else None




DEFINITION_ONLY_PROVIDERS = frozenset({"wms", "xyz", "wcs", "arcgismapserver", "vectortile", "mbtilesvectortiles"})


def edits_outside_undo(layer) -> bool:


    if layer is None or layer_file_path(layer):
        return False
    try:
        provider = str(layer.providerType() or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return provider not in ("memory", "") and provider not in DEFINITION_ONLY_PROVIDERS


_CONNECTION_PREFIXES: tuple | None = None


def names_connection(text) -> bool:



    global _CONNECTION_PREFIXES
    head = str(text or "").strip().split("|", 1)[0].upper()
    scheme = head.split("://", 1)[0] if "://" in head else ""
    if scheme and scheme != "FILE" and not head.startswith("/VSI"):
        return True
    if not _CONNECTION_PREFIXES:
        try:
            from osgeo import ogr

            found = (ogr.GetDriver(i).GetMetadataItem("DMD_CONNECTION_PREFIX") for i in range(ogr.GetDriverCount()))
            _CONNECTION_PREFIXES = tuple(sorted({p.upper() for p in found if p}))
        except Exception:  # noqa: BLE001
            return False
    return bool(_CONNECTION_PREFIXES) and head.startswith(_CONNECTION_PREFIXES)


def source_outside_undo(provider: str, source: str) -> bool:


    key = str(provider or "").lower()
    if key in ("memory", "") or key in DEFINITION_ONLY_PROVIDERS:
        return False
    path = None
    if key not in ("wfs", "oapif", "postgres", "arcgisfeatureserver"):
        try:
            parts = QgsProviderRegistry.instance().decodeUri(key, str(source or ""))
            path = parts.get("path") if isinstance(parts, dict) else None
        except Exception:  # noqa: BLE001
            path = None
        path = path or str(source or "").split("|", 1)[0]

    return not (path and not path.startswith(("/vsi", "http://", "https://")) and os.path.exists(path))


def source_path(layer) -> str | None:






    provider = layer.providerType() or ""
    source = layer.source() or ""
    if provider in ("memory", "wms", "wfs", "oapif", "postgres", "arcgisfeatureserver"):
        return None
    path = None
    try:
        parts = QgsProviderRegistry.instance().decodeUri(provider, source)
        path = parts.get("path") if isinstance(parts, dict) else None
    except Exception:
        path = None
    if not path:
        path = source.split("|", 1)[0]
    if path.startswith(("/vsi", "http://", "https://")):
        return None
    return path


def _ordered_layers(project) -> list:



    layers = dict(project.mapLayers())
    order: list = []
    seen: set[str] = set()

    def push(layer_id: str) -> None:
        layer = layers.get(layer_id)
        if layer is not None and layer_id not in seen:
            seen.add(layer_id)
            order.append((layer_id, layer))

    try:
        from qgis.utils import iface
        active = iface.activeLayer() if iface is not None else None
        if active is not None:
            push(active.id())
    except Exception:  # nosec B110
        pass
    try:
        for node in project.layerTreeRoot().findLayers():
            if node.isVisible():
                push(node.layerId())
    except Exception:  # nosec B110
        pass
    for layer_id in layers:
        push(layer_id)
    return order




LAYOUT_DIGEST_SECONDS = 0.1




_XML_DIGESTS: dict[bytes, str] = {}


def _xml_digest(data: bytes, *, report: bool = False) -> str:


    key = hashlib.sha1(data, usedforsecurity=False).digest() + (b"r" if report else b"")
    known = _XML_DIGESTS.get(key)
    if known is not None:
        return known
    digest = hashlib.sha1(usedforsecurity=False)
    for element in ET.fromstring(data).iter():  # nosec B314
        if report:

            digest.update(f"{len(element)}:".encode("ascii"))
        digest.update(repr((element.tag, sorted(element.attrib.items()),
                            (element.text or "").strip())).encode("utf-8", "replace"))
    if len(_XML_DIGESTS) >= 256:
        _XML_DIGESTS.clear()
    _XML_DIGESTS[key] = found = digest.hexdigest()[:16]
    return found


def fill_bare_pages(project) -> None:






    from qgis.core import QgsFillSymbol, QgsPrintLayout, QgsReport

    def repair(layout):
        for page in layout.pageCollection().pages():
            if page.pageStyleSymbol() is None:
                page.setPageStyleSymbol(QgsFillSymbol.createSimple({"style": "no", "outline_style": "no"}))

    for master in project.layoutManager().layouts():
        if isinstance(master, QgsPrintLayout):
            repair(master)
        elif isinstance(master, QgsReport):
            for _, _, layout in report_layouts(master, include_disabled=True):
                repair(layout)


def _layout_marks(project) -> list:



    from qgis.core import QgsReadWriteContext, QgsReport
    from qgis.PyQt.QtXml import QDomDocument

    fill_bare_pages(project)
    marks: list = []
    deadline = time.monotonic() + LAYOUT_DIGEST_SECONDS
    for layout in sorted(project.layoutManager().layouts(), key=lambda item: str(item.name())):
        digest = ""
        if time.monotonic() < deadline:
            try:
                document = QDomDocument()


                report = isinstance(layout, QgsReport)
                write = layout.writeLayoutXml if report else layout.writeXml
                document.appendChild(write(document, QgsReadWriteContext()))
                digest = _xml_digest(bytes(document.toByteArray()), report=report)
            except Exception:  # nosec B110
                digest = ""
        marks.append([str(layout.name()), digest])
    return marks


def _project_state(project) -> dict:






    state: dict = {"crs": "", "tree": [], "layouts": []}
    try:
        state["crs"] = project.crs().authid() or ""
    except Exception:  # nosec B110
        pass
    try:
        root = project.layerTreeRoot()
        for node in getattr(root, "findLayers", lambda: [])():
            groups = []
            parent = node.parent()
            while parent is not None and parent is not root:
                groups.append(str(parent.name() or ""))
                parent = parent.parent()
            state["tree"].append([str(node.layerId()), "/".join(reversed(groups)), bool(node.isVisible())])
    except Exception:  # nosec B110
        pass
    try:
        state["layouts"] = _layout_marks(project)
    except Exception:  # nosec B110
        pass
    return state
