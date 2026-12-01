# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







































from __future__ import annotations

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QCoreApplication, QEvent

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
    close_3d = getattr(iface, "closeMapCanvas3D", None)
    if close_3d is not None:
        from .attribute_tables import held_widgets




        views = [widget for widget in held_widgets()
                 if widget.metaObject().className() == "Qgs3DMapCanvasWidget" and widget.parentWidget()]
        for view in views:
            name = view.parentWidget().windowTitle()
            if not name:
                continue
            try:
                close_3d(name)


                QCoreApplication.sendPostedEvents(view, QEvent.Type.DeferredDelete)
                closed += 1
            except Exception as exc:  # noqa: BLE001
                log_warning(f"3D view {name} not closed before the project read: {exc}")
    return closed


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


def install() -> None:


    global _CONNECTED
    if _CONNECTED:
        return
    try:
        QgsProject.instance().aboutToBeCleared.connect(close_designers)
        _CONNECTED = True
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer guard not installed: {exc}")
    iface = qgis_iface()
    try:
        if iface is not None:
            iface.layoutDesignerOpened.connect(quiet_atlas)
        for designer in _designers():
            quiet_atlas(designer)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer atlas guard not installed: {exc}")


def shutdown() -> None:

    global _CONNECTED
    if not _CONNECTED:
        return
    try:
        QgsProject.instance().aboutToBeCleared.disconnect(close_designers)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer guard not disconnected: {exc}")
    iface = qgis_iface()
    if iface is not None:
        disconnect_quietly(iface, "layoutDesignerOpened", quiet_atlas)
    _CONNECTED = False
