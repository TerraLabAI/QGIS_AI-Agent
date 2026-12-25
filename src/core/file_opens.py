# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import contextlib
import os
import shutil
import threading
import time

from qgis.core import QgsFeature, QgsVectorFileWriter, QgsVectorLayer, QgsVectorLayerFeatureSource
from qgis.PyQt.QtCore import QTimer

from . import background, host_platform
from .layer_watch import LayerWatch
from .logger import log_warning
from .snapshot_paths import source_path




_MAIN_WAIT_S = 0.5
_WORKER_WAIT_S = 2.0

_BLOCK_WAIT_S = 10.0
_SAVE_WAIT_S = 30.0
_BLOCK = 1 << 18

_ONE_FILE = (".csv", ".tsv", ".geojson", ".json")
_SQLITE_PROVIDERS = ("spatialite",)
_SQLITE_STORAGE = ("gpkg", "sqlite")


class _Turns:


    def __init__(self):
        self._change = threading.Condition()
        self._opening = 0
        self._builders: list[int] = []

    def _wait(self, ready, seconds: float) -> None:
        until = time.monotonic() + seconds
        while not ready():
            left = until - time.monotonic()
            if left <= 0 or not self._change.wait(left):
                return

    @contextlib.contextmanager
    def opening(self):
        me = threading.get_ident()
        with self._change:
            self._wait(lambda: all(builder == me for builder in self._builders), _WORKER_WAIT_S)
            self._opening += 1
        try:
            yield
        finally:
            with self._change:
                self._opening -= 1
                self._change.notify_all()

    @contextlib.contextmanager
    def building(self):
        me = threading.get_ident()
        with self._change:
            self._builders.append(me)
            self._wait(lambda: not self._opening, _MAIN_WAIT_S)
        try:
            yield
        finally:
            with self._change:
                self._builders.remove(me)
                self._change.notify_all()


_TURNS = _Turns()


_READ_UNDER: dict[str, list] = {}


def building_sql_layer():

    return _TURNS.building()


def create_writer(*args):

    with _TURNS.opening():
        return QgsVectorFileWriter.create(*args)


def create_geopackage(path: str):

    from osgeo import ogr

    with _TURNS.opening():
        return ogr.GetDriverByName("GPKG").CreateDataSource(path)


class FileSaved(OSError):


    def __init__(self):
        super().__init__("its layer was saved while the file was read; it can be read again now")


class _Reader:
    def __init__(self, names: set, shut=None):
        self.names = names
        self.shut = shut
        self.saved = False

    def check(self) -> None:
        if self.saved:
            raise FileSaved


class _Readers:


    def __init__(self):
        self._change = threading.Condition()
        self._open: list[_Reader] = []
        self._saving: set = set()
        self._budget_s = 0.0

    def join(self, paths, shut=None) -> _Reader:

        reader = _Reader({_dataset(path) for path in paths}, shut)
        with self._change:
            if not self._change.wait_for(lambda: not reader.names & self._saving, _SAVE_WAIT_S):
                raise FileSaved
            self._open.append(reader)
        return reader

    def leave(self, reader: _Reader) -> None:
        with self._change:
            if reader in self._open:
                self._open.remove(reader)
                self._change.notify_all()

    def close(self, path: str) -> None:


        name = _dataset(path)
        with self._change:
            if not self._saving:
                self._budget_s = _BLOCK_WAIT_S
                QTimer.singleShot(0, self.reopen)
            self._saving.add(name)
            readers = [reader for reader in self._open if name in reader.names]
            for reader in readers:
                reader.saved = True
        until = time.monotonic() + self._budget_s
        for reader in readers:
            if reader.shut is not None:
                reader.shut(max(0.0, until - time.monotonic()))
        with self._change:
            if not self._change.wait_for(lambda: not any(name in one.names for one in self._open),
                                         max(0.0, until - time.monotonic())):
                log_warning("A file being read stays open while its layer is saved")
        self._budget_s = max(0.0, until - time.monotonic())

    def reopen(self) -> None:
        with self._change:
            self._saving.clear()
            self._change.notify_all()


def _dataset(path: str) -> str:

    name = os.path.normcase(host_platform.resolved(path))
    stem, extension = os.path.splitext(name)
    return name if extension in _ONE_FILE else stem


_READERS = _Readers()


@contextlib.contextmanager
def reading(paths):


    if background.on_main_thread():
        yield lambda: None
        return
    reader = _READERS.join(paths)
    try:
        yield reader.check
    finally:
        _READERS.leave(reader)


def copy_file(source: str, destination: str, check, cancelled=None) -> None:

    with open(source, "rb") as reader, open(destination, "wb") as writer:
        for block in iter(lambda: reader.read(_BLOCK), b""):
            check()
            if cancelled is not None and cancelled():
                raise InterruptedError("stopped")
            writer.write(block)
    shutil.copystat(source, destination)
    check()


class _TakesTurns(QgsVectorLayerFeatureSource):


    def getFeatures(self, request=None):  # noqa: N802
        with _TURNS.opening():
            return super().getFeatures() if request is None else super().getFeatures(request)


class _OpenRows:



    def __init__(self):
        self.turn = threading.Lock()
        self.features = self.reader = None

    def end(self) -> None:
        if self.features is not None:
            self.features.close()
        if self.reader is not None:
            _READERS.leave(self.reader)

    def shut(self, seconds: float) -> None:
        if self.turn.acquire(timeout=seconds):
            try:
                self.end()
            finally:
                self.turn.release()


class _Rows:



    def __init__(self, path: str, start):
        self._start = start
        self._open = rows = _OpenRows()
        rows.reader = _READERS.join([path], rows.shut)
        with rows.turn:
            try:
                rows.reader.check()
                rows.features = start()
            except BaseException:
                rows.end()
                raise

    def __iter__(self):
        return self

    def __next__(self):
        feature = QgsFeature()
        if self.nextFeature(feature):
            return feature
        raise StopIteration

    def nextFeature(self, feature) -> bool:  # noqa: N802
        rows = self._open
        with rows.turn:
            if rows.reader.saved:
                rows.features = None
                raise FileSaved
            if rows.features is None:
                return False
            if rows.features.nextFeature(feature):
                return True
            rows.end()
            rows.features = None
            return False

    def close(self) -> None:
        rows = self._open
        with rows.turn:
            rows.end()
            rows.features = None

    __del__ = close


class _Csv(QgsVectorLayerFeatureSource):


    def __init__(self, layer):
        super().__init__(layer)
        self._path = layer.source().partition("|")[0]

    def getFeatures(self, request=None):  # noqa: N802
        def start():
            read = QgsVectorLayerFeatureSource.getFeatures
            return read(self) if request is None else read(self, request)
        return start() if background.on_main_thread() else _Rows(self._path, start)


class _SecondName(_Csv):


    def __init__(self, twin):
        super().__init__(twin)
        name = twin.source()
        held = _READ_UNDER.setdefault(name, [0, None])
        held[0] += 1
        held[1] = held[1] or QgsVectorLayerFeatureSource(twin)
        self._read = background.hand_over(name, drop=_ended)


def _ended(name: str) -> None:
    held = _READ_UNDER[name]
    held[0] -= 1
    try:
        _close(name)
    finally:
        if not held[0]:
            del _READ_UNDER[name]


def _close(name: str) -> None:

    layer = _layer(name)
    if layer.isValid():
        layer.dataProvider().reloadData()
    background.delete_here(layer)


def let_go(*_) -> None:


    if not _READ_UNDER or not background.on_main_thread():
        return
    try:
        for name in tuple(_READ_UNDER):
            _close(name)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"A CSV read stays open: {type(exc).__name__}: {exc}")


def _second_name(source: str) -> str:

    path, bar, rest = source.partition("|")
    folder, name = os.path.split(path)
    if not folder or not name or path.startswith("/vsi") or "://" in path or host_platform.is_remote_path(path):
        return ""
    return f"{folder.rstrip('/')}/./{name}{bar}{rest}"


def _layer(name: str):

    options = QgsVectorLayer.LayerOptions()
    options.loadDefaultStyle = False
    options.forceReadOnly = True
    options.skipCrsValidation = True
    return QgsVectorLayer(name, "csv", "ogr", options)


def _twin(layer):


    name = "" if layer.isModified() else _second_name(layer.source())
    twin = _layer(name) if name else None
    if twin is None or not twin.isValid():
        return None
    twin.setCrs(layer.crs())
    twin.setProviderEncoding(layer.dataProvider().encoding())

    twin.dataProvider().reloadData()

    return twin if twin.fields().names() == layer.fields().names() else None


def feature_source(layer):

    _READERS.reopen()
    provider, storage = layer.providerType(), str(layer.storageType() or "").lower()
    if provider in _SQLITE_PROVIDERS or (provider == "ogr" and storage in _SQLITE_STORAGE):
        return _TakesTurns(layer)
    if provider == "ogr" and storage == "csv":
        twin = _twin(layer)
        if twin is not None:
            source = _SecondName(twin)
            background.delete_here(twin)
            return source
        return _Csv(layer)
    return QgsVectorLayerFeatureSource(layer)


class _BeforeSave(LayerWatch):
    SIGNALS = {"beforeCommitChanges": "closes"}

    def closes(self, *_) -> None:
        layer = self.sender()
        path = source_path(layer) if isinstance(layer, QgsVectorLayer) else None
        if path:
            _READERS.close(path)
        let_go()


_watch: _BeforeSave | None = None


def install() -> None:
    global _watch
    if _watch is None:
        host_platform.CLOSED_WITH_A_LAYER.append(let_go)
        _watch = _BeforeSave().start()


def shutdown() -> None:
    global _watch
    if _watch is not None:
        host_platform.CLOSED_WITH_A_LAYER.remove(let_go)
        _watch.stop()
        _watch = None
    _READERS.reopen()
