# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



















































from __future__ import annotations

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QObject
from qgis.PyQt.QtWidgets import QApplication

from .logger import log_warning
from .qt_compat import disconnect_quietly, enum_member, qgis_iface, qt_deleted

_CONNECTED = False
_DESIGNER_CONNECTED = False
_CLOSING_CONNECTED = False
_closing_windows: list = []

_closing_slots: dict[int, tuple] = {}


_closing_now_ids: set[int] = set()
_closing_now_ptrs: set[int] = set()


def _sip_ptr(obj) -> int:

    if qt_deleted(obj):
        return 0
    try:
        from qgis.PyQt import sip

        ptr = sip.unwrapinstance(obj)
        return int(ptr) if isinstance(ptr, int) else 0
    except (ImportError, AttributeError, TypeError, RuntimeError, ValueError):
        return 0


def _already_seen(window, seen_ids: set[int], seen_ptrs: set[int]) -> bool:
    if id(window) in seen_ids:
        return True
    ptr = _sip_ptr(window)
    return bool(ptr and ptr in seen_ptrs)


def _mark_seen(window, seen_ids: set[int], seen_ptrs: set[int]) -> int:
    seen_ids.add(id(window))
    ptr = _sip_ptr(window)
    if ptr:
        seen_ptrs.add(ptr)
    return ptr


def _on_window_destroyed(wid: int) -> None:
    _closing_slots.pop(wid, None)
    _closing_windows[:] = [w for w in _closing_windows if id(w) != wid]
    _prune_closing_windows()


def _detach_closing(window, *, touch_qt: bool = True, ptr: int = 0) -> None:
    wid = id(window)
    removed_ids = {wid}
    entry = _closing_slots.pop(wid, None)
    if entry is not None and entry[0] is not None and touch_qt and not qt_deleted(window):
        disconnect_quietly(window, "destroyed", entry[0])
    ptr = ptr or (entry[1] if entry is not None else 0) or (_sip_ptr(window) if touch_qt else 0)
    if ptr:
        for other in list(_closing_windows):
            other_id = id(other)
            if other_id == wid:
                continue
            other_entry = _closing_slots.get(other_id)
            other_ptr = (other_entry[1] if other_entry is not None else 0) or (
                _sip_ptr(other) if touch_qt else 0
            )
            if other_ptr == ptr:
                removed_ids.add(other_id)
                _closing_slots.pop(other_id, None)
                if other_entry is not None and other_entry[0] is not None and touch_qt and not qt_deleted(other):
                    disconnect_quietly(other, "destroyed", other_entry[0])
    _closing_windows[:] = [w for w in _closing_windows if id(w) not in removed_ids]


def _prune_closing_windows() -> None:
    live = []
    for window in _closing_windows:
        if qt_deleted(window):
            _closing_slots.pop(id(window), None)
            continue
        live.append(window)
    _closing_windows[:] = live


def _clear_closing_windows() -> None:
    for window in list(_closing_windows):
        _detach_closing(window, touch_qt=True)
    _closing_windows.clear()
    _closing_slots.clear()


def _designers() -> list:
    try:
        from qgis.utils import iface

        return list(iface.openLayoutDesigners()) if iface is not None else []
    except Exception:  # noqa: BLE001
        return []


def open_layouts() -> list[str]:

    names = []
    for designer in _designers():
        if qt_deleted(designer):
            continue
        try:

            layout = designer.masterLayout()
            if not qt_deleted(layout):
                names.append(str(layout.name()))
        except Exception:  # noqa: BLE001  # nosec B112
            continue
    return names


def _remember_closing(designer) -> None:

    if qt_deleted(designer):
        return
    try:
        window = designer.window()
        if qt_deleted(window):
            return
        _prune_closing_windows()
        if _already_seen(window, _closing_now_ids, _closing_now_ptrs):
            return
        wid = id(window)
        ptr = _sip_ptr(window)
        for existing in _closing_windows:
            if id(existing) == wid:
                return
            existing_ptr = _closing_slots.get(id(existing), (None, 0))[1] or _sip_ptr(existing)
            if ptr and existing_ptr == ptr:
                return
        slot = lambda *_args, target_id=wid: _on_window_destroyed(target_id)  # noqa: E731
        destroyed = getattr(window, "destroyed", None)
        if destroyed is not None and hasattr(destroyed, "connect"):
            try:
                destroyed.connect(slot)
            except (AttributeError, RuntimeError, TypeError):
                slot = None
        else:
            slot = None
        _closing_windows.append(window)
        if slot is not None or ptr:
            _closing_slots[wid] = (slot, ptr)
    except (AttributeError, RuntimeError, TypeError) as exc:
        log_warning(f"Closing layout designer unavailable: {exc}")


def close_designers(only: str | None = None) -> int:


    from .background import on_main_thread

    if not on_main_thread():
        return 0
    deferred_delete = enum_member(QEvent, "Type", "DeferredDelete")
    seen_ids: set[int] = set()
    seen_ptrs: set[int] = set()
    closed = 0
    for designer in _designers():
        if qt_deleted(designer):
            continue
        try:
            if only is not None and designer.masterLayout().name() != only:
                continue
            window = designer.window()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer not closed before the project was cleared: {exc}")
            continue
        if qt_deleted(window):
            try:
                designer.close()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Layout designer not closed before the project was cleared: {exc}")
            continue
        if _already_seen(window, seen_ids, seen_ptrs):
            continue
        ptr = _mark_seen(window, seen_ids, seen_ptrs)
        _detach_closing(window, touch_qt=True, ptr=ptr)
        wid = id(window)
        _closing_now_ids.add(wid)
        if ptr:
            _closing_now_ptrs.add(ptr)
        try:
            designer.close()



            if not qt_deleted(window):
                QCoreApplication.sendPostedEvents(window, deferred_delete)
            closed += 1
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer not closed before the project was cleared: {exc}")
        finally:
            _closing_now_ids.discard(wid)
            if ptr:
                _closing_now_ptrs.discard(ptr)




    pending = tuple(_closing_windows) if _CLOSING_CONNECTED else QApplication.topLevelWidgets()
    for window in pending:
        if id(window) in seen_ids or qt_deleted(window) or _already_seen(window, seen_ids, seen_ptrs):
            _detach_closing(window, touch_qt=False)
            continue
        ptr = _mark_seen(window, seen_ids, seen_ptrs)
        _detach_closing(window, touch_qt=True, ptr=ptr)
        try:
            if QObject.inherits(window, "QgsLayoutDesignerDialog") and not qt_deleted(window):
                QCoreApplication.sendPostedEvents(window, deferred_delete)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Closed layout designer not deleted before the project was cleared: {exc}")
    _prune_closing_windows()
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
    from .view3d_guard import open_views

    closed_3d = 0
    close_3d = getattr(iface, "closeMapCanvas3D", None)
    if close_3d is not None and open_views() != []:



        from .attribute_tables import held_widgets

        views = []
        for widget in held_widgets():
            if qt_deleted(widget):
                continue
            try:
                if QObject.inherits(widget, "Qgs3DMapCanvasWidget"):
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














    deferred_delete = enum_member(QEvent, "Type", "DeferredDelete")
    for _ in range(3):
        QCoreApplication.sendPostedEvents(None, deferred_delete)


def holds_3d() -> bool:

    try:
        from qgis.core import QgsLayoutItemRegistry

        from .view3d_guard import open_views

        if open_views():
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
            if iface is None or qt_deleted(layout):
                continue
            designer = iface.openLayoutDesigner(layout)
            if not qt_deleted(designer):
                opened += 1
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer not reopened: {exc}")
    return opened


def quiet_atlas(designer) -> bool:






    if qt_deleted(designer):
        return False
    try:
        from qgis.gui import QgsMapLayerComboBox
        from qgis.PyQt import sip
        from qgis.PyQt.QtWidgets import QComboBox

        window = designer.window()


        found = window.findChild(QComboBox, "mAtlasCoverageLayerComboBox") if not qt_deleted(window) else None
        if qt_deleted(found) or not QObject.inherits(found, "QgsMapLayerComboBox"):
            return False
        combo = found if isinstance(found, QgsMapLayerComboBox) else sip.cast(found, QgsMapLayerComboBox)
        master = designer.masterLayout()
        atlas = master.atlas() if not qt_deleted(master) and hasattr(master, "atlas") else None
        if combo.allowEmptyLayer() or (not qt_deleted(atlas) and atlas.enabled()):
            return False
        combo.setAllowEmptyLayer(True)
        return True
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer atlas combo left as it is: {exc}")
        return False


def install() -> None:


    global _CONNECTED, _DESIGNER_CONNECTED, _CLOSING_CONNECTED
    if not _CONNECTED:
        try:
            QgsProject.instance().aboutToBeCleared.connect(close_designers)
            _CONNECTED = True
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer guard not installed: {exc}")
    iface = qgis_iface()
    if not _CLOSING_CONNECTED and iface is not None:
        try:
            iface.layoutDesignerWillBeClosed.connect(_remember_closing)
            _CLOSING_CONNECTED = True
        except (AttributeError, RuntimeError, TypeError) as exc:
            log_warning(f"Layout designer close signal unavailable: {exc}")
    if not _DESIGNER_CONNECTED:
        try:
            if iface is not None:
                iface.layoutDesignerOpened.connect(quiet_atlas)
                _DESIGNER_CONNECTED = True
            for designer in _designers():
                quiet_atlas(designer)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer atlas guard not installed: {exc}")


def shutdown() -> None:

    global _CONNECTED, _DESIGNER_CONNECTED, _CLOSING_CONNECTED
    if _CONNECTED:
        try:
            QgsProject.instance().aboutToBeCleared.disconnect(close_designers)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout designer guard not disconnected: {exc}")
        _CONNECTED = False
    iface = qgis_iface()
    if _CLOSING_CONNECTED:
        if iface is not None:
            disconnect_quietly(iface, "layoutDesignerWillBeClosed", _remember_closing)
        _CLOSING_CONNECTED = False
        _clear_closing_windows()
    if _DESIGNER_CONNECTED:
        if iface is not None:
            disconnect_quietly(iface, "layoutDesignerOpened", quiet_atlas)
        _DESIGNER_CONNECTED = False
