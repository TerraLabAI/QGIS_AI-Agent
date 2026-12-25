# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import collections
import contextlib
import gc
import hashlib
import os
import sqlite3
import threading
import time
import zlib

from qgis.core import QgsProject, QgsVectorLayer

from . import background, file_opens, tuning
from .host_platform import IS_WINDOWS, release_pooled_handles, remove_quietly, retry_file_op
from .layer_order import is_web_service
from .logger import log, log_warning
from .net import current_cancel_check
from .qt_compat import enum_member, field_type
from .snapshot_files import sqlite_read_only_uri
from .snapshot_paths import layer_file_path


def _bytes_field_type():


    from qgis.core import Qgis

    if Qgis.QGIS_VERSION_INT >= 33800:
        from qgis.PyQt.QtCore import QMetaType

        return getattr(QMetaType, "Type", QMetaType).QByteArray
    return field_type("ByteArray")




MAX_MEMORY_FEATURES = 20_000
















MEMORY_COPY_LAYER = "features"
MEMORY_COPY_FID = "ai_agent_snapshot_fid"
MEMORY_COPY_WKB = "ai_agent_snapshot_wkb"
_COPY_BATCH = 5_000
_COPY_BATCH_BYTES = 8 * 1024 * 1024




MEMORY_COPY_FILE = "memory.gpkg"




_LAST_COPIES: dict[str, tuple[bytes, str, str, int]] = {}
_COPIES_LOCK = threading.Lock()

_GC_HOLDS: set = set()


def forget_copies(folder: str) -> None:





    root = os.path.join(os.path.normpath(str(folder or "")), "")
    if root == os.sep:
        return
    with _COPIES_LOCK:
        for lid in [lid for lid, known in _LAST_COPIES.items() if os.path.normpath(known[1]).startswith(root)]:
            del _LAST_COPIES[lid]
_GPKG_META = ("gpkg_contents", "gpkg_ogr_contents", "gpkg_data_columns", "gpkg_extensions",
              "gpkg_metadata_reference")

REASON_TOO_LARGE = "too_large"
REASON_COPY_FAILED = "copy_failed"







MAX_SIGNATURE_FEATURES = 8_000
MAX_SIGNATURE_TOTAL = 60_000





MAX_CAPTURE_SECONDS = 0.35


def signature_cap() -> int:
    return tuning.ceiling("snapshot_max_signature_features", MAX_SIGNATURE_FEATURES, 1_000)


def signature_total() -> int:
    return tuning.ceiling("snapshot_max_signature_total", MAX_SIGNATURE_TOTAL, 8_000)


def capture_seconds() -> float:
    return tuning.ceiling("snapshot_max_capture_seconds", MAX_CAPTURE_SECONDS, 0.1)


def _signature(feature) -> int:
    try:
        attrs = feature.attributes()
    except Exception:  # noqa: BLE001
        attrs = ()
    return zlib.crc32(repr(list(attrs)).encode("utf-8", "replace"))


def _no_geometry_request():
    try:
        from qgis.core import QgsFeatureRequest

        return QgsFeatureRequest().setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    except Exception:  # noqa: BLE001
        return None


class _StoredFieldsSource:











    def __init__(self, reader, stored: list):
        self._reader = reader
        self._stored = stored

    def getFeatures(self, request=None):  # noqa: N802
        from qgis.core import QgsFeatureRequest

        request = QgsFeatureRequest(request) if request is not None else QgsFeatureRequest()
        stored = self._stored
        if request.flags() & enum_member(QgsFeatureRequest, "Flag", "SubsetOfAttributes"):
            available = set(stored)
            stored = [i for i in request.subsetOfAttributes() if i in available]
        return self._reader.getFeatures(request.setSubsetOfAttributes(stored))


def expression_fields(fields) -> list:

    from qgis.core import Qgis, QgsFields

    expression = getattr(QgsFields, "OriginExpression", None)
    if expression is None:
        expression = Qgis.FieldOrigin.Expression
    return [i for i in range(fields.count()) if fields.fieldOrigin(i) == expression]


def stored_features(layer, reader=None):

    fields = layer.fields()
    virtual = set(expression_fields(fields))
    reader = layer if reader is None else reader
    if not virtual:
        return reader
    return _StoredFieldsSource(reader, [i for i in range(fields.count()) if i not in virtual])


def filtered_in_memory(layer) -> bool:



    return layer.providerType() == "memory" and bool(layer.subsetString())


def feature_source(layer):

    from qgis.core import QgsFeatureRequest

    source = file_opens.feature_source(layer)
    if filtered_in_memory(layer):


        source.getFeatures(QgsFeatureRequest().setNoAttributes().setLimit(1)).close()
    return source


def worker_source(layer):

    return stored_features(layer, feature_source(layer))


def _valid(layer) -> bool:
    try:
        return bool(layer.isValid())
    except Exception:  # noqa: BLE001
        return False


def _feature_count(layer) -> int:

    try:
        return int(layer.featureCount())
    except Exception:  # noqa: BLE001
        return -1


def _layer_name(layer, fallback: str) -> str:
    try:
        return str(layer.name() or fallback)
    except Exception:  # noqa: BLE001
        return fallback


def _copy_field_name(index: int) -> str:
    return f"a{index}"


def _copy_table(lid: str) -> str:

    return "m_" + hashlib.sha1(str(lid).encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:20]


def is_copy_table(name) -> bool:
    return (isinstance(name, str) and len(name) == 22 and name.startswith("m_")
            and all(c in "0123456789abcdef" for c in name[2:]))


class _CopyDigest:


    def __init__(self, fields):
        self._hash = hashlib.blake2b(digest_size=20)
        try:
            for i in range(fields.count()):
                field = fields.at(i)
                self._hash.update(repr((field.name(), field.typeName())).encode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            self._disable(exc)

    def _disable(self, exc):
        self._hash = None
        log_warning(f"Snapshot layer reuse disabled: {exc}")

    def add(self, feature, wkb):
        if self._hash is not None:
            try:
                self._hash.update(repr((feature.id(), feature.attributes())).encode("utf-8", "replace"))
                self._hash.update(wkb if wkb is not None else b"\0")
            except Exception as exc:  # noqa: BLE001
                self._disable(exc)

    def value(self):
        return self._hash.digest() if self._hash is not None else None


def _compact_copy(base: str, target: str, keep: dict[str, tuple[int, int]]) -> set[str]:








    source = sqlite3.connect(sqlite_read_only_uri(base), uri=True, timeout=5.0)
    try:
        source.execute("VACUUM INTO ?", (target,))
    finally:
        source.close()
    db = sqlite3.connect(target, timeout=5.0)
    try:
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        copies = {row[0] for row in db.execute("SELECT table_name FROM gpkg_contents") if is_copy_table(row[0])}
        whole = set()
        for table in copies.intersection(keep, present):
            count, width = keep[table]
            columns = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
            if MEMORY_COPY_WKB not in columns or any(_copy_field_name(i) not in columns for i in range(width)):
                continue
            if db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] == count:  # nosec B608
                whole.add(table)
        stale = copies - whole
        for table in stale:


            db.execute(f'DROP TABLE IF EXISTS "{table}"')  # nosec B608
            for meta in _GPKG_META:
                if meta in present:
                    db.execute(f"DELETE FROM {meta} WHERE lower(table_name) = lower(?)", (table,))  # nosec B608
            if "sqlite_sequence" in present:
                db.execute("DELETE FROM sqlite_sequence WHERE name = ?", (table,))
        db.commit()
        return whole
    finally:
        db.close()


def _materialised_ceiling():

    try:
        from . import limits

        return int(limits.current("MAX_FEATURES_MATERIALISED"))
    except Exception:  # noqa: BLE001
        return None


def _remove_copy(path: str) -> None:


    for suffix in ("", "-wal", "-shm", "-journal"):
        remove_quietly(path + suffix)


def _copy_batches(features):

    batch = []
    size = 0
    for feature in features:
        cost = feature.approximateMemoryUsage()
        if batch and (len(batch) == _COPY_BATCH or size + cost > _COPY_BATCH_BYTES):
            yield batch
            batch = []
            size = 0
        batch.append(feature)
        size += cost
    if batch:
        yield batch


def refill_from_copy(layer, path: str, table: str = MEMORY_COPY_LAYER, *, expected: int | None = None) -> int:









    with open_memory_copy(path, table) as source:
        return refill_features(layer, source, expected=expected)


@contextlib.contextmanager
def open_memory_copy(path: str, table: str):

    source = QgsVectorLayer(f"{path}|layername={table}", "snapshot copy", "ogr")
    if not source.isValid():
        raise OSError(f"copy not readable: {os.path.basename(path)}")
    try:
        yield source
    finally:
        release_pooled_handles(source)


def add_to_memory(provider, features) -> None:
    answer = provider.addFeatures(features)
    accepted = answer[0] if isinstance(answer, tuple) else answer
    if accepted is False:
        raise OSError("the memory provider refused the features")


def refill_features(layer, source, positions=None, *, expected: int | None = None) -> int:

    from qgis.core import QgsFields, QgsGeometry, QgsVariantUtils, QgsVectorLayerUtils

    provider = layer.dataProvider()
    fields = provider.fields()
    names = source.fields()
    if positions is None:
        positions = range(fields.count())
    index = [names.indexFromName(_copy_field_name(i)) for i in positions]
    if len(index) != fields.count() or any(j < 0 for j in index):
        raise OSError("copy is missing attribute columns")
    wkb = names.indexFromName(MEMORY_COPY_WKB)
    if wkb < 0:
        raise OSError("copy has no geometry column")



    selected = QgsFields()
    for j in index:
        if not selected.append(names.at(j)):
            raise OSError("copy has duplicate attribute columns")

    def restored():
        for feature in source.getFeatures():
            blob = feature.attribute(wkb)
            QgsVectorLayerUtils.matchAttributesToFields(feature, selected)
            feature.setFields(fields, False)
            if not QgsVariantUtils.isNull(blob):
                geometry = QgsGeometry()
                geometry.fromWkb(blob)
                if geometry.isNull():
                    raise OSError("the recovery copy contains an unreadable geometry")
                feature.setGeometry(geometry)
            yield feature

    if not empty_memory_layer(layer):
        raise OSError("the recovery destination must be an empty memory layer")
    count = source.featureCount()
    if count < 0 or (expected is not None and count != expected):
        raise OSError("the recovery copy has the wrong number of features")
    added = 0
    try:
        for batch in _copy_batches(restored()):
            added += len(batch)
            add_to_memory(provider, batch)
            del batch
        if added != count or held_features(layer) != added:
            raise OSError("the recovery copy was not restored in full")
    except Exception as exc:


        if added and not provider.truncate():
            raise OSError("could not roll back an incomplete memory layer") from exc
        raise
    finally:
        layer.updateExtents()
    return added


def _subset_of(layer) -> str:
    try:
        return str(layer.subsetString() or "")
    except Exception:  # noqa: BLE001
        return ""


@contextlib.contextmanager
def unfiltered_memory_provider(layer):








    provider = layer.dataProvider()
    subset = provider.subsetString()
    if not subset:
        yield provider
        return
    blocked = provider.blockSignals(True)
    try:
        if provider.setSubsetString("") is False:
            raise OSError("the memory provider refused to lift its filter")
        yield provider
    finally:
        try:
            if provider.setSubsetString(subset) is False:
                raise OSError("the memory provider refused to restore its filter")
        finally:
            provider.blockSignals(blocked)


def _unfiltered_source(layer):

    with unfiltered_memory_provider(layer) as provider:
        return provider.featureSource(), int(provider.featureCount()), provider.fields()


def held_features(layer) -> int:

    try:
        if not hasattr(layer, "subsetString") and not hasattr(layer.dataProvider(), "subsetString"):
            return _feature_count(layer)
        with unfiltered_memory_provider(layer) as provider:
            return int(provider.featureCount())
    except Exception:  # noqa: BLE001
        return -1


def empty_memory_layer(layer) -> bool:
    return (isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory"
            and not layer.isEditable() and held_features(layer) == 0)


class _FeaturePass:










    def __init__(self, project, folder: str = "", counts: dict | None = None):
        self.signatures: dict[str, dict] = {}
        self.memory_features: dict[str, list] = {}




        self.memory_files: dict[str, tuple[str, int]] = {}
        self.memory_planned: dict[str, str] = {}
        self.unbacked: dict[str, tuple[str, str]] = {}
        self._done = threading.Event()




        self._features_done = threading.Event()



        self._copies_done = threading.Event()
        self._plan: list = []
        self._files: list = []
        self._folder = folder
        self._short: list[str] = []
        budget = signature_total()
        for lid, layer in project.mapLayers().items():
            if not isinstance(layer, QgsVectorLayer):
                continue
            if not _valid(layer):



                continue



            if counts is not None and lid in counts:
                count = counts[lid]
            else:
                count = None if is_web_service(layer) else _feature_count(layer)
            if count is None or count < 0:
                continue
            is_memory = layer.providerType() == "memory"
            full = None
            if is_memory and _subset_of(layer):
                try:
                    full = _unfiltered_source(layer)
                except Exception as exc:  # noqa: BLE001
                    name = _layer_name(layer, lid)
                    log_warning(f"Snapshot cannot read every feature of memory layer {name}: {exc}")
                    self.unbacked[lid] = (name, REASON_COPY_FAILED)
                    is_memory = False
            held = full[1] if full is not None else count
            if is_memory and held > 0:
                self._plan_copy(lid, layer, held, folder, full)
            memory = is_memory and held <= tuning.ceiling("snapshot_max_memory_features",
                                                          MAX_MEMORY_FEATURES, 2_000)
            signed = count <= signature_cap() and count <= budget
            if not (memory or signed):
                continue
            try:
                source = worker_source(layer)
            except Exception:  # noqa: BLE001
                self._inline(lid, layer, signed, memory)
            else:
                self._plan.append((lid, source, signed, memory, count, full if memory else None))
            if signed:
                budget -= count

    def _plan_copy(self, lid: str, layer, count: int, folder: str, full=None) -> None:






        name = _layer_name(layer, lid)
        ceiling = _materialised_ceiling()
        if ceiling is not None and count > ceiling:
            self.unbacked[lid] = (name, REASON_TOO_LARGE)
            return
        if not folder:
            self.unbacked[lid] = (name, REASON_COPY_FAILED)
            return
        try:
            if full is not None:
                source, fields = full[0], full[2]
            else:
                source = worker_source(layer)
                fields = layer.fields()
            job = (lid, name, source, fields, count, _copy_table(lid))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot cannot copy memory layer {name}: {exc}")
            self.unbacked[lid] = (name, REASON_COPY_FAILED)
            return
        self._files.append(job)
        self.memory_planned[lid] = name

    def _write_copy(self, lid, name, source, fields, count, table, path, digest=None) -> None:

        from qgis.core import (
            QgsCoordinateReferenceSystem,
            QgsCoordinateTransformContext,
            QgsField,
            QgsFields,
            QgsVectorFileWriter,
            QgsWkbTypes,
        )

        written = 0
        error = ""
        writer = None
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            copy_fields = QgsFields()
            for i in range(fields.count()):
                field = QgsField(fields.at(i))
                field.setName(_copy_field_name(i))


                field.setLength(0)
                field.setPrecision(0)
                copy_fields.append(field)
            copy_fields.append(QgsField(MEMORY_COPY_WKB, _bytes_field_type()))
            options = QgsVectorFileWriter.SaveVectorOptions()
            options.driverName = "GPKG"
            options.layerName = table
            options.layerOptions = [f"FID={MEMORY_COPY_FID}", "SPATIAL_INDEX=NO"]
            existing = os.path.exists(path)
            options.actionOnExistingFile = enum_member(
                QgsVectorFileWriter, "ActionOnExistingFile",
                "CreateOrOverwriteLayer" if existing else "CreateOrOverwriteFile")

            def create():

                handle = file_opens.create_writer(
                    path, copy_fields, enum_member(QgsWkbTypes, "Type", "NoGeometry"),
                    QgsCoordinateReferenceSystem(), QgsCoordinateTransformContext(), options)
                ok = enum_member(QgsVectorFileWriter, "WriterError", "NoError")
                if handle is not None and handle.hasError() == ok:
                    return handle
                detail = handle.errorMessage() if handle is not None else ""
                del handle
                if IS_WINDOWS and existing:


                    with open(path, "r+b"):
                        pass
                raise OSError(detail or "no writer")


            writer = create() if threading.current_thread() is threading.main_thread() else retry_file_op(create)
            width = fields.count()
            for batch in _copy_batches(source.getFeatures()):
                for feature in batch:
                    wkb = feature.geometry().asWkb() if feature.hasGeometry() else None
                    if digest is not None:
                        digest.add(feature, wkb)
                    feature.resizeAttributes(width + 1)
                    if not feature.setAttribute(width, wkb):
                        raise OSError("could not store the geometry column")
                    feature.clearGeometry()
                if not writer.addFeatures(batch):
                    error = writer.errorMessage() or "features refused"
                    break
                written += len(batch)
                del batch



            if hasattr(writer, "finalize") and writer.finalize() is False and not error:
                error = writer.errorMessage() or "file not closed"
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        finally:


            del writer
        if not error and written != count:
            error = f"read {written} of {count} features"
        if error:


            log_warning(f"Snapshot copy of memory layer {name} failed: {error}")
            self.unbacked[lid] = (name, REASON_COPY_FAILED)
        else:
            self.memory_files[lid] = (path, count, table)
        self.memory_planned.pop(lid, None)

    def _write_copies(self, jobs: list) -> None:







        path = os.path.join(self._folder, MEMORY_COPY_FILE)
        with _COPIES_LOCK:
            previous = dict(_LAST_COPIES)
        digests: dict[str, bytes] = {}
        for lid, name, source, fields, count, table in jobs:
            known = previous.get(lid)

            if known is None or known[3] != count or known[2] != table:
                continue
            held = self.memory_features.get(lid)
            try:
                digest = _CopyDigest(fields)
                features = held if held is not None and len(held) == count else source.getFeatures()
                seen = 0
                for feature in features:
                    digest.add(feature, feature.geometry().asWkb() if feature.hasGeometry() else None)
                    seen += 1
                value = digest.value()
                if value is not None and seen == count:
                    digests[lid] = value
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Snapshot digest of memory layer {name} skipped: {exc}")
        carried = self._carry(jobs, digests, previous, path)
        for lid, name, source, fields, count, table in jobs:
            if lid in carried:
                self.memory_files[lid] = (path, count, table)
                self.memory_planned.pop(lid, None)
            else:
                digest = None if lid in digests else _CopyDigest(fields)
                self._write_copy(lid, name, source, fields, count, table, path, digest)
                if digest is not None and lid in self.memory_files:
                    value = digest.value()
                    if value is not None:
                        digests[lid] = value
        with _COPIES_LOCK:
            for lid, copy in list(self.memory_files.items()):
                if lid in digests and len(copy) > 2 and copy[0] == path:
                    _LAST_COPIES[lid] = (digests[lid], path, copy[2], copy[1])

    def _carry(self, jobs: list, digests: dict, previous: dict, path: str) -> set:







        same: dict[str, str] = {}
        for lid, _name, _source, _fields, count, table in jobs:
            known = previous.get(lid)
            if (known is not None and lid in digests and known[0] == digests[lid] and known[2] == table
                    and known[3] == count and os.path.isfile(known[1])):
                same[lid] = known[1]
        if not same:
            return set()
        base = collections.Counter(same.values()).most_common(1)[0][0]
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _remove_copy(path)
            keep = {table: (count, fields.count()) for lid, _, _, fields, count, table in jobs
                    if same.get(lid) == base}
            whole = _compact_copy(base, path, keep)
        except (OSError, sqlite3.Error) as exc:
            log_warning(f"Snapshot memory copies not carried over, every layer is written: {exc}")
            _remove_copy(path)
            return set()
        return {lid for lid, _, _, _, _, table in jobs if table in whole}

    def _inline(self, lid: str, layer, signed: bool, memory: bool) -> None:

        try:
            full = _unfiltered_source(layer) if memory and _subset_of(layer) else None
            if full is not None:
                features = list(full[0].getFeatures())
            elif memory:
                features = list(stored_features(layer).getFeatures())
            else:
                features = None
            if features is not None:
                self.memory_features[lid] = features
            if signed:
                source = (stored_features(layer).getFeatures(_no_geometry_request())
                          if full is not None or features is None else features)
                self.signatures[lid] = {f.id(): _signature(f) for f in source}
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot skipped the features of {layer.name()}: {exc}")

    def __len__(self) -> int:
        return len(self._plan) + len(self._files)

    def start(self, on_done=None) -> None:
        if not self._plan and not self._files:
            self._features_done.set()
            self._copies_done.set()
            self._done.set()
            if on_done is not None:
                on_done()
            return






        self._gc_hold = contextlib.ExitStack()
        self._gc_hold.enter_context(background.gc_paused())
        _GC_HOLDS.add(self)
        try:
            task = background.run_off_thread("AI Agent: snapshot signatures", self._work,
                                             lambda _result, error: self._finish(error, on_done))
        except Exception:  # noqa: BLE001
            task = None
        if task is None:
            self._release_gc()

            error = ""
            try:
                self._work()
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            self._finish(error, on_done)

    def _work(self):
        try:
            self._read_and_copy()
        finally:



            self._plan = []
            self._files = []

            self._features_done.set()
            self._copies_done.set()

    def _read_and_copy(self):
        request = _no_geometry_request()

        cancelled = current_cancel_check() or (lambda: False)
        for lid, source, signed, memory, count, full in self._plan:
            if cancelled():
                raise InterruptedError("Snapshot cancelled")
            if memory:
                reader, expected = (full[0], full[1]) if full is not None else (source, count)
                features = []
                for feature in reader.getFeatures():
                    features.append(feature)
                    if len(features) % 2000 == 0 and cancelled():
                        raise InterruptedError("Snapshot cancelled")
                if len(features) != expected:


                    self._short.append(lid)
                    continue
                self.memory_features[lid] = features
                if not signed:
                    continue
                if full is None:
                    self.signatures[lid] = {f.id(): _signature(f) for f in features}
                    continue
            out: dict = {}
            try:
                iterator = source.getFeatures(request) if request is not None else source.getFeatures()
                for feature in iterator:
                    out[feature.id()] = _signature(feature)
                    if len(out) % 2000 == 0 and cancelled():
                        raise InterruptedError("Snapshot cancelled")
                    if len(out) > signature_cap():
                        out = None
                        break
            except file_opens.FileSaved:
                continue
            if out is not None and len(out) == count:
                self.signatures[lid] = out
        self._features_done.set()

        files, self._files = self._files, []
        if files:
            self._write_copies(files)

    def _release_gc(self) -> None:

        hold, self._gc_hold = getattr(self, "_gc_hold", None), None
        _GC_HOLDS.discard(self)
        if hold is None:
            return
        hold.close()
        if gc.isenabled():
            gc.collect(1)

    def _finish(self, error: str, on_done) -> None:
        self._release_gc()
        if error:
            log_warning(f"Snapshot feature pass failed: {error}")

        for lid, name in list(self.memory_planned.items()):
            self.unbacked[lid] = (name, REASON_COPY_FAILED)
        self.memory_planned.clear()
        if self._short:
            layers = QgsProject.instance().mapLayers()
            for lid in self._short:
                layer = layers.get(lid)
                if layer is not None:
                    self._inline(lid, layer, True, True)
            self._short = []
        self._features_done.set()
        self._copies_done.set()
        self._done.set()
        if on_done is not None:
            on_done()

    def wait_copies(self, timeout: float) -> bool:

        return self._copies_done.wait(timeout)

    def wait_features(self, timeout: float = 2.0) -> bool:

        return self._features_done.wait(timeout)

    def wait(self, timeout: float = 2.0) -> bool:
        return self._done.wait(timeout)

    @property
    def done(self) -> bool:
        return self._done.is_set()


_JOBS = None


def _jobs():

    global _JOBS
    if _JOBS is None:
        from .writeback import WriteBehind

        _JOBS = WriteBehind(name="ai-agent-snapshots")
    return _JOBS


def shutdown() -> None:


    global _JOBS
    from .snapshot_project import settle_all

    settle_all()


    for feature_pass in list(_GC_HOLDS):
        feature_pass._release_gc()
    with _COPIES_LOCK:
        _LAST_COPIES.clear()
    jobs, _JOBS = _JOBS, None
    if jobs is not None:
        try:
            jobs.close()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot jobs not closed: {exc}")






REPARSE_SOURCE_BYTES = 256 * 1024
_REPARSED_SUFFIXES = (".geojson", ".json", ".kml", ".gml", ".csv")


def _reparses_per_pass(layer) -> bool:

    try:
        if layer.providerType() != "ogr":
            return False
        path = layer_file_path(layer) or ""
        if not path.lower().endswith(_REPARSED_SUFFIXES):
            return False
        return os.path.getsize(path) > REPARSE_SOURCE_BYTES
    except Exception:  # noqa: BLE001
        return False









_CONNECTION_WAIT_S = 0.1


def feature_signatures(layer, budget: int, deadline: float | None = None) -> dict | None:
















    if not isinstance(layer, QgsVectorLayer):
        return None
    try:
        count = int(layer.featureCount())
    except Exception:  # noqa: BLE001
        return None
    if count < 0 or count > signature_cap() or count > budget:
        return None
    if _reparses_per_pass(layer):
        return None
    try:
        reader = _SignatureReader(worker_source(layer), _no_geometry_request())
    except Exception:  # noqa: BLE001
        return None
    reader.start()

    def left() -> float | None:
        return None if deadline is None else max(0.0, deadline - time.monotonic())

    wait = _CONNECTION_WAIT_S if deadline is None else min(_CONNECTION_WAIT_S, left())
    if not reader.connected.wait(wait):
        reader.stop.set()
        log(f"Snapshot diff: {_layer_name(layer, 'a layer')} is being read by a running task, "
            "compared on its feature count and file only.")
        return None
    if not reader.done.wait(left()):
        reader.stop.set()
        return None
    return reader.out


class _SignatureReader:







    def __init__(self, source, request):
        self._source = source
        self._request = request
        self.connected = threading.Event()
        self.done = threading.Event()
        self.stop = threading.Event()
        self.out: dict | None = None

    def start(self) -> None:

        background.start_kept_thread(self.run, name="AI Agent snapshot signatures")

    def run(self) -> None:
        out: dict | None = {}
        try:
            request = self._request
            features = self._source.getFeatures(request) if request is not None else self._source.getFeatures()
            self.connected.set()
            for feature in features:
                if self.stop.is_set() or len(out) >= signature_cap():
                    out = None
                    break
                out[feature.id()] = _signature(feature)
        except Exception:  # noqa: BLE001
            out = None
        self.out = out
        self.connected.set()
        self.done.set()


def compare_signatures(before: dict, after: dict) -> dict:









    from collections import Counter

    left = {fid: sig for fid, sig in before.items() if after.get(fid) != sig}
    right = {fid: sig for fid, sig in after.items() if before.get(fid) != sig}
    spare = Counter(left.values()) & Counter(right.values())
    for side in (left, right):
        budget = Counter(spare)
        for fid in list(side):
            if budget[side[fid]] > 0:
                budget[side[fid]] -= 1
                del side[fid]
    changed = sum(1 for fid in right if fid in left)
    return {"added": len(right) - changed, "removed": len(left) - changed, "changed": changed}
