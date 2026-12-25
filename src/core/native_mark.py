# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


















from __future__ import annotations

import mmap
import os
import struct
import threading
import time
import types

PREFIX = "native-calls-"
SLOTS = 8
_SLOT = 64
_NAME = 48
_HEAD = 8
SIZE = _HEAD + SLOTS * _SLOT
_RUNNING = 1
_NATIVE_MODULES = ("qgis.", "PyQt", "sip")

_map = None
_at = _HEAD
_last = b""
_order = 0
_slots: dict = {}
_last_thread = None
_started = None
_recent = None
_names: dict = {}
_of_instance: dict = {}
_write = struct.Struct("<B3xId").pack_into
_orders = struct.Struct(f"<{_HEAD}x" + f"4xI{_SLOT - 8}x" * SLOTS).unpack_from


_FREEZE_CALLS = frozenset({
    "QgsGeometry.buffer", "QgsGeometry.difference", "QgsGeometry.intersection", "QgsGeometry.intersects",
    "QgsGeometry.makeValid", "QgsGeometry.unaryUnion", "QgsLayoutExporter.exportToImage",
    "QgsLayoutExporter.exportToPdf", "QgsMapCanvas.refresh", "QgsMapCanvas.waitWhileRendering",
    "QgsProcessingAlgorithm.run", "QgsProject.addMapLayer", "QgsProject.addMapLayers",
    "QgsProject.clear", "QgsProject.read", "QgsProject.removeMapLayer", "QgsProject.removeMapLayers",
    "QgsProject.write", "QgsRasterDataProvider.bandStatistics", "QgsRasterDataProvider.block",
    "QgsRasterDataProvider.identify", "QgsRasterLayer", "QgsVectorDataProvider.addFeatures",
    "QgsVectorDataProvider.changeAttributeValues", "QgsVectorFileWriter.writeAsVectorFormatV3",
    "QgsVectorLayer", "QgsVectorLayer.addFeatures", "QgsVectorLayer.changeAttributeValues",
    "QgsVectorLayer.commitChanges", "QgsVectorLayer.extent", "QgsVectorLayer.featureCount",
    "QgsVectorLayer.getFeatures", "QgsVectorLayer.selectByExpression", "QgsVectorLayer.setSubsetString",
    "QgsVectorLayer.uniqueValues", "QgsVectorLayer.updateExtents",
})
_FREEZE_NAMES = {name.encode("ascii").ljust(_NAME, b"\0"): name for name in _FREEZE_CALLS}


def path_for(home: str, pid: int) -> str:
    return os.path.join(home, f"{PREFIX}{pid}")


def open_store(home: str) -> None:

    global _map, _order, _last
    close_store()
    try:


        fd = os.open(path_for(home, os.getpid()), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        try:
            if os.fstat(fd).st_size < SIZE:
                os.ftruncate(fd, SIZE)
            store = mmap.mmap(fd, SIZE)
        finally:
            os.close(fd)
        _order, _last = max(_orders(store)), b""
        _slots.clear()
        for at in range(_HEAD, SIZE - _SLOT + 1, _SLOT):
            store[at] = 0
        _map = store
    except (OSError, ValueError):
        _map = None


def close_store() -> None:
    global _map, _started, _recent
    _started, _recent = None, None
    store, _map = _map, None
    if store is not None:
        try:
            store.close()
        except (OSError, ValueError, BufferError):
            pass


def _name(owner, method) -> bytes:



    module = isinstance(owner, types.ModuleType)
    cls = owner if module or isinstance(owner, type) else type(owner)
    key = (cls, method)
    found = _names.get(key)
    if found is None:
        if module:
            prefix = cls.__name__
        else:
            prefix = next((c for c in cls.__mro__
                           if str(getattr(c, "__module__", "")).startswith(_NATIVE_MODULES)), cls).__qualname__
        text = f"{prefix}.{method}" if method else prefix
        found = text.encode("ascii", "replace")[:_NAME].ljust(_NAME, b"\0")
        if len(_names) < 4096:
            _names[key] = found
            if cls is not owner:
                _of_instance[key] = found
    return found


def _place(store, name: bytes) -> tuple:

    orders = _orders(store)
    at = _HEAD + orders.index(min(orders)) * _SLOT
    for old, (where, _timed) in list(_slots.items()):
        if where == at:
            del _slots[old]
    store[at] = 0
    store[at + 16:at + _SLOT] = name
    _slots[name] = placed = at, name in _FREEZE_NAMES
    return placed


def enter(owner, method) -> int:

    global _at, _last, _order, _last_thread, _started
    store = _map
    if store is None:
        return -1
    try:

        known = _names.get((owner, None)) if method is None else _of_instance.get((type(owner), method))
        name = known or _name(owner, method)
        at, timed = _slots.get(name) or _place(store, name)
        _order += 1
        _write(store, at, _RUNNING, _order, time.time())
        _at, _last, _last_thread = at, name, threading.get_ident()
        _started = time.monotonic() if timed else None
        return at
    except Exception:  # noqa: BLE001
        return -1


def active_call(ident: int) -> str:

    store = _map
    if store is None or _last_thread != ident:
        return ""
    try:
        if store[_at] != _RUNNING:
            return ""
        return _FREEZE_NAMES.get(_last, "")
    except (ValueError, IndexError):
        return ""


def recent_call(ident: int | None, since: float, until: float, threshold: float) -> str:

    recent = _recent
    if recent is not None:
        thread, start, end, label = recent
        if ident == thread and since <= start <= end <= until and end - start >= threshold:
            return label
    return ""


def leave(at: int) -> None:
    global _started, _recent
    store = _map
    if at >= 0 and store is not None:
        try:
            if (_started is not None and at == _at
                    and _last_thread == threading.get_ident() and store[at] == _RUNNING):
                start, _started = _started, None
                end = time.monotonic()
                if end - start >= 6.0:
                    _recent = (_last_thread, start, end, _FREEZE_NAMES.get(_last, ""))
            store[at] = 0
        except (ValueError, IndexError):
            pass


def read(home: str, pid: int) -> list:


    try:
        with open(path_for(home, pid), "rb") as handle:
            data = handle.read(SIZE)
    except OSError:
        return []
    if len(data) < SIZE:
        return []
    entries = []

    oldest = (data[0] + 1) % SLOTS
    orders = _orders(data)
    for slot in sorted(range(SLOTS), key=lambda slot: (orders[slot], (slot - oldest) % SLOTS)):
        at = _HEAD + slot * _SLOT
        name = data[at + 16:at + _SLOT].split(b"\0", 1)[0].decode("ascii", "replace")
        (when,) = struct.unpack_from("<d", data, at + 8)
        if name and when > 0:
            entries.append([round(when, 1), f"{'in call' if data[at] == _RUNNING else 'call'} {name}", 1])
    return entries
