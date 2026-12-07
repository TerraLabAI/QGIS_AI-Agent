# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later















































from __future__ import annotations

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QCoreApplication, QEvent
from qgis.PyQt.QtWidgets import QApplication

from .logger import log_warning
from .qt_compat import disconnect_quietly, qgis_iface

_CONNECTED = False


def _designers() -> list:
    try:
        from qgis.utils import iface

        return list(iface.openLayoutDesigners()) if iface is not None else []
    except Exception:  # noqa: BLE001
        return []


def open_layouts() -> list[str]:

    names = []
    for designer in _designers():
        try:

            layout = designer.masterLayout()
            if layout is not None:
                names.append(str(layout.name()))
        except Exception:  # noqa: BLE001  # nosec B112
            continue
    return names


def close_designers() -> int:

    closed = 0
    for designer in _designers():
        try:
            window = designer.window()
            designer.close()



            if window is not None:
                QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
            closed += 1
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer not closed before the project was cleared: {exc}")


    from .qt_compat import qt_deleted

    for window in QApplication.topLevelWidgets():
        if qt_deleted(window):
            continue
        try:
            if window.metaObject().className() == "QgsLayoutDesignerDialog":
                QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Closed layout designer not deleted before the project was cleared: {exc}")
    return closed


def close_map_views() -> int:








    try:
        from qgis.utils import iface
    except Exception:  # noqa: BLE001
        return 0
    if iface is None:
        return 0
    closed = 0
    main = iface.mapCanvas()
    for canvas in list(iface.mapCanvases()):
        name = canvas.objectName()
        if canvas is not main and name:
            try:
                iface.closeMapCanvas(name)
                closed += 1
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Map view {name} not closed before the project read: {exc}")
    closed_3d = 0
    close_3d = getattr(iface, "closeMapCanvas3D", None)
    if close_3d is not None:



        from qgis.PyQt.QtCore import QObject

        from .attribute_tables import held_widgets
        from .qt_compat import qt_deleted

        views = []
        for widget in held_widgets():
            if qt_deleted(widget):
                continue
            try:
                meta = QObject.metaObject(widget)
                if meta is not None and meta.className() == "Qgs3DMapCanvasWidget":
                    views.append(widget)
            except (RuntimeError, TypeError, AttributeError):
                continue
        for view in views:
            if qt_deleted(view):
                continue
            try:
                parent = view.parentWidget()
                name = parent.windowTitle() if parent is not None and not qt_deleted(parent) else ""
                if not name:
                    continue
                close_3d(name)
                closed_3d += 1
            except Exception as exc:  # noqa: BLE001
                log_warning(f"3D view not closed before the project read: {exc}")
    if closed_3d:


        settle_deletes()
    return closed + closed_3d


def settle_deletes() -> None:














    for _ in range(3):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def holds_layouts() -> bool:

    try:
        return bool(QgsProject.instance().layoutManager().layouts())
    except Exception:  # noqa: BLE001
        return False


def holds_3d() -> bool:

    try:
        from qgis.core import QgsLayoutItemRegistry
        from qgis.utils import iface

        if iface is not None and getattr(iface, "mapCanvases3D", None) and iface.mapCanvases3D():
            return True
        three_d = getattr(QgsLayoutItemRegistry, "Layout3DMap", None)
        if three_d is None:
            return False
        return any(getattr(item, "type", lambda: None)() == three_d
                   for layout in QgsProject.instance().layoutManager().printLayouts() for item in layout.items())
    except Exception as exc:  # noqa: BLE001
        log_warning(f"3D teardown check failed: {exc}")
        return False


def before_own_read() -> None:







    close_map_views()
    if not _CONNECTED:
        close_designers()


def reopen(names) -> int:

    opened = 0
    try:
        from qgis.utils import iface

        manager = QgsProject.instance().layoutManager()
        for name in names or ():
            layout = manager.layoutByName(name)
            if layout is not None and iface is not None:
                iface.openLayoutDesigner(layout)
                opened += 1
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer not reopened: {exc}")
    return opened


def quiet_atlas(designer) -> bool:






    try:
        from qgis.gui import QgsMapLayerComboBox
        from qgis.PyQt import sip
        from qgis.PyQt.QtWidgets import QComboBox

        window = designer.window()


        found = window.findChild(QComboBox, "mAtlasCoverageLayerComboBox") if window else None
        if found is None or not found.inherits("QgsMapLayerComboBox"):
            return False
        combo = found if isinstance(found, QgsMapLayerComboBox) else sip.cast(found, QgsMapLayerComboBox)
        master = designer.masterLayout()
        atlas = master.atlas() if master is not None and hasattr(master, "atlas") else None
        if combo.allowEmptyLayer() or (atlas is not None and atlas.enabled()):
            return False
        combo.setAllowEmptyLayer(True)
        return True
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer atlas combo left as it is: {exc}")
        return False


_DESIGNER_CONNECTED = False


def install() -> None:


    global _CONNECTED, _DESIGNER_CONNECTED
    if not _CONNECTED:
        try:
            QgsProject.instance().aboutToBeCleared.connect(close_designers)
            _CONNECTED = True
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer guard not installed: {exc}")
    if not _DESIGNER_CONNECTED:
        iface = qgis_iface()
        try:
            if iface is not None:
                iface.layoutDesignerOpened.connect(quiet_atlas)
                _DESIGNER_CONNECTED = True
            for designer in _designers():
                quiet_atlas(designer)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer atlas guard not installed: {exc}")


def shutdown() -> None:

    global _CONNECTED, _DESIGNER_CONNECTED
    if _CONNECTED:
        try:
            QgsProject.instance().aboutToBeCleared.disconnect(close_designers)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer guard not disconnected: {exc}")
        _CONNECTED = False
    if _DESIGNER_CONNECTED:
        iface = qgis_iface()
        if iface is not None:
            disconnect_quietly(iface, "layoutDesignerOpened", quiet_atlas)
        _DESIGNER_CONNECTED = False
