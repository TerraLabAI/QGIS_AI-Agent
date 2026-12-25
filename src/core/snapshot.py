# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






















from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
import weakref
import zipfile

from qgis.core import QgsProject, QgsVectorLayer

from . import background, designer_guard, net, snapshot_watch, tuning
from .context_layers import count_is_cheap, count_is_stored, on_network_share, reads_whole_file
from .host_platform import (
    THIS_PROCESS,
    file_error_kind,
    in_synced_folder,
    is_transient_refusal,
    release_pooled_handles,
    remove_quietly,
    resolved,
    retry_file_op,
)
from .layer_order import is_web_service, read_back, write_refusal
from .logger import log, log_warning
from .numbers import as_float, as_int
from .settings import account_dir
from .snapshot_features import (
    MAX_CAPTURE_SECONDS,
    MAX_SIGNATURE_TOTAL,
    REASON_COPY_FAILED,
    _FeaturePass,
    _jobs,
    add_to_memory,
    capture_seconds,
    compare_signatures,
    empty_memory_layer,
    feature_signatures,
    forget_copies,
    held_features,
    is_copy_table,
    refill_from_copy,
    shutdown,
    signature_total,
)
from .snapshot_files import (
    MAX_INDEX_BYTES,
    ORPHAN_GRACE_SECONDS,
    _backup_copies,
    _backup_size,
    _copies_unchanged,
    _copy_files,
    _is_sqlite_file,
    _listing,
    _name_key,
    _remove_tree,
    _same_content,
    _sidecars,
    _unchanged,
    prune_snapshots,
    resolve_layers,
    restore_group,
    sqlite_read_only_uri,
    write_blockers,
)
from .snapshot_paths import (
    DEFINITION_ONLY_PROVIDERS,
    _canvas_held,
    _ordered_layers,
    _project_state,
    _refresh_canvas,
    _stamp,
    checkpoints_dir,
    folder_bytes,
    hold_snapshot,
    inside,
    layer_file_path,
    release_snapshot,
    snapshots_dir,
    source_path,
)
from .snapshot_project import (
    COPY_FILE,
    LAYER_SECTIONS_FILE,
    RESTORE_FILE,
    SECTIONS_FILE,
    _core_sections,
    _handler_sections,
    _layer_handler_sections,
    _merged_copy,
    _paths_absolute,
    _paths_back,
    _signals_blocked,
    copy_coming,
    drop_copy,
    name_kept,
    project_document,
    put_file_name,
    settle,
    write_soon,
)
from .snapshot_report import (
    changed_layer_items,
    describe_diff,
    diff_changed,
)
from .snapshot_style import _style_digest, held_style



__all__ = [
    "changed_layer_items",
    "checkpoints_dir",
    "compare_signatures",
    "describe_diff",
    "diff_changed",
    "feature_signatures",
    "folder_bytes",
    "held_features",
    "hold_snapshot",
    "INLINE_BACKUP_BYTES",
    "inside",
    "is_copy_table",
    "layer_file_path",
    "LAYER_SECTIONS_FILE",
    "MAX_CAPTURE_SECONDS",
    "MAX_DIFF_SECONDS",
    "MAX_HASH_FILE_BYTES",
    "MAX_INDEX_BYTES",
    "MAX_SIGNATURE_TOTAL",
    "ORPHAN_GRACE_SECONDS",
    "prune_snapshots",
    "prune_soon",
    "REASON_MEMORY_LOST",
    "REASON_UNSAVED_EDITS",
    "RESTORE_COPY_WAIT_S",
    "refill_from_copy",
    "release_snapshot",
    "remember_style",
    "resolve_layers",
    "COPY_FILE",
    "RESTORE_FILE",
    "RunSnapshot",
    "SECTIONS_FILE",
    "shutdown",
    "snapshots_dir",
    "style_memory_dir",
    "style_xml",
    "unsaved_edit_layers",
    "STYLE_MEMORY_HOURS",
    "STYLE_MEMORY_LAYERS",
]



MAX_HASH_FILE_BYTES = 200 * 1024 * 1024



INLINE_BACKUP_BYTES = 4 * 1024 * 1024




MAX_DIFF_SECONDS = 0.2



REASON_MEMORY_LOST = "memory_lost"



REASON_UNSAVED_EDITS = "unsaved_edits"


RESTORE_COPY_WAIT_S = 60.0


def _is_project_file(path: str) -> bool:

    return os.path.splitext(str(path or ""))[1].lower() in (".qgs", ".qgz")


def unsaved_edit_layers(project=None) -> list:

    project = project or QgsProject.instance()
    held = []
    for layer in list(project.mapLayers().values()):
        try:
            if isinstance(layer, QgsVectorLayer) and layer.isEditable() and layer.isModified():
                held.append(layer)
        except RuntimeError:
            continue
    return held













STYLE_MEMORY_LAYERS = 8
STYLE_MEMORY_HOURS = 24

_style_memory: dict = {}


def style_memory_dir() -> str:


    path = os.path.join(account_dir(), "style_undo")
    os.makedirs(path, exist_ok=True)
    return path


def style_xml(layer) -> str:









    try:
        from qgis.PyQt.QtXml import QDomDocument

        document = QDomDocument()
        layer.exportNamedStyle(document)
        text = document.toString(2)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Style not kept: {exc}")
        return ""
    return text if text and text.strip() else ""


def remember_style(layer, xml: str) -> str:

    if not xml:
        return ""
    try:
        layer_id, name = str(layer.id()), str(layer.name())
    except Exception:  # noqa: BLE001
        return ""
    try:
        tag = hashlib.sha1(layer_id.encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:16]
        path = os.path.join(style_memory_dir(), f"{tag}.qml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(xml)
    except OSError as exc:
        log_warning(f"Previous style of {name!r} not kept: {exc}")
        return ""
    _style_memory.pop(layer_id, None)
    _style_memory[layer_id] = {"path": path, "layer_name": name, "at": time.time()}
    _prune_style_memory()
    return path


def _prune_style_memory() -> None:





    while len(_style_memory) > STYLE_MEMORY_LAYERS:
        entry = _style_memory.pop(next(iter(_style_memory)))
        with contextlib.suppress(OSError):
            os.remove(entry["path"])
    try:
        folder = style_memory_dir()
    except OSError:
        return
    _prune_style_files(folder, {entry["path"] for entry in _style_memory.values()})


def _prune_style_files(folder: str, kept=()) -> None:





    cutoff = time.time() - STYLE_MEMORY_HOURS * 3600
    try:
        stale = [os.path.join(folder, name) for name in os.listdir(folder) if name.endswith(".qml")]
    except OSError:
        return
    for path in stale:
        if path in kept:
            continue
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:  # nosec B112
            continue


_TRANSFORM_PROMPT = "app/projections/promptWhenMultipleTransformsExist"


@contextlib.contextmanager
def _no_transform_prompt():








    from qgis.core import QgsSettings
    settings = QgsSettings()
    value = settings.value(_TRANSFORM_PROMPT)
    settings.setValue(_TRANSFORM_PROMPT, False)
    try:
        yield
    finally:

        settings.remove(_TRANSFORM_PROMPT)
        if str(settings.value(_TRANSFORM_PROMPT)).lower() != str(value).lower():
            settings.setValue(_TRANSFORM_PROMPT, value)


def _stop_canvas_renders() -> None:

    try:
        from qgis.utils import iface
        for canvas in (iface.mapCanvases() if iface is not None else []):
            canvas.stopRendering()
    except Exception:  # nosec B110
        pass


def _layout_digests(rows) -> dict[str, str]:

    return {str(row[0]): str(row[1] or "") for row in rows or []
            if isinstance(row, (list, tuple)) and len(row) == 2}




_LEAVING: set[str] = set()


def _unreadable_copy(path: str) -> str:






    try:
        if not os.path.isfile(path):
            return "the copy is missing"
        if os.path.splitext(path)[1].lower() == ".qgz":
            with zipfile.ZipFile(path) as archive:
                if not any(name.lower().endswith(".qgs") and archive.getinfo(name).file_size > 0
                           for name in archive.namelist()):
                    return "the copy holds no project"
        elif os.path.getsize(path) == 0:
            return "the copy is empty"
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        return f"unreadable: {exc}"
    return ""


def _folder_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path or "")))


def _remove_soon(path: str, what: str) -> bool:











    key = _folder_key(path)
    _LEAVING.add(key)

    def remove() -> None:
        try:
            if not os.path.exists(path):
                return
            gone = os.path.join(os.path.dirname(path), f".gone-{uuid.uuid4().hex[:12]}")
            try:
                os.rename(path, gone)
            except OSError:
                gone = path
            _remove_tree(gone, what)
        finally:
            _LEAVING.discard(key)

    _jobs().schedule_job(remove)
    return True


def prune_soon(protect: str = "") -> None:







    try:
        base = snapshots_dir()
        index_dir = checkpoints_dir()
        threads_dir = os.path.join(account_dir(), "threads")
        style_dir = style_memory_dir()
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Snapshot prune not scheduled: {exc}")
        return
    try:
        from . import limits

        disk_mb = float(limits.current("CHECKPOINT_DISK_MB"))
    except Exception:  # noqa: BLE001
        disk_mb = 0.0

    kept = {entry["path"] for entry in _style_memory.values()}
    _jobs().schedule_job(lambda: prune_snapshots(protect=protect, base=base, index_dir=index_dir,
                                                 disk_mb=disk_mb, threads_dir=threads_dir))
    _jobs().schedule_job(lambda: _prune_style_files(style_dir, kept))


def _backup_folder(snapshot_dir: str, lid: str) -> str:


    tag = hashlib.sha1(lid.encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:8]
    short = re.sub(r"[^\w.-]", "_", lid[:31])
    return os.path.join(snapshot_dir, "backup", f"{short}_{tag}")




_OWN_SAVERS: weakref.WeakSet = weakref.WeakSet()


def keep_ours_across(path: str):



    try:
        key = RunSnapshot._path_key(path)
        now = [int(x) for x in _stamp(path)]
    except (OSError, TypeError, ValueError):
        return None
    owners = [snap for snap in list(_OWN_SAVERS) if snap.own_save
              and RunSnapshot._path_key(snap.own_save["path"]) == key and snap.own_save.get("written") == now]
    if not owners:
        return None

    def moved() -> None:
        try:
            stamp = [int(x) for x in _stamp(path)]
        except (OSError, TypeError, ValueError) as exc:
            log_warning(f"Project file's stamp not read after the plugin's save: {exc}")
            return
        for snap in owners:
            snap.own_save["written"] = stamp

    return moved



def _temp_folder_back() -> None:

    from qgis.PyQt.QtCore import QDir

    path = QDir.tempPath() or next((os.environ[k] for k in ("TMPDIR", "TMP", "TEMP") if os.environ.get(k)), "")
    if path and not os.path.isdir(path):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as exc:
            log_warning(f"QGIS's temp folder not made again before a restore ({path}): {exc}")

def _project_states_match(before: dict, after: dict) -> bool:






    if not isinstance(before, dict) or not isinstance(after, dict):
        return before == after
    if before.keys() != after.keys():
        return False
    for key, val in before.items():
        if key == "layouts":
            marks_then, marks_now = _layout_digests(val), _layout_digests(after[key])
            if marks_then.keys() != marks_now.keys():
                return False
            for name, d_then in marks_then.items():
                d_now = marks_now[name]
                if d_then and d_then != d_now:
                    return False
        elif val != after[key]:
            return False
    return True


class _FileWatch:





    def __init__(self, copies: list):
        self._paths = [src for src, _dst in copies]
        self._held: list = []
        self._first = None
        if all(_is_sqlite_file(path) for path in self._paths):
            try:
                for path in self._paths:

                    self._held.append(sqlite3.connect(sqlite_read_only_uri(path), timeout=0.0, uri=True,
                                                      check_same_thread=False))
                self._first = self._commits()
            except sqlite3.Error:
                self.close()
        if not self._held:
            self._first = self._stamps()

    def _stamps(self) -> list:
        return [_stamp(path) for path in self._paths]

    def _commits(self) -> list:
        return [db.execute("PRAGMA data_version").fetchone()[0] for db in self._held]

    def moved(self) -> bool:
        try:
            return (self._commits() if self._held else self._stamps()) != self._first
        except sqlite3.Error:
            return True

    def close(self) -> None:
        held, self._held = self._held, []
        for db in held:
            db.close()


class _LateCopies:


    def __init__(self, jobs: list):
        self._jobs = jobs

        self._watches = [_FileWatch(copies) for _folder, copies, _label in jobs]
        self._reasons = ["stopped"] * len(jobs)
        self.over = threading.Event()
        self.then: list = []
        self.task = None

    def names(self) -> list[str]:
        return [label for _folder, _copies, label in self._jobs]

    def copy(self, stop, progress: list) -> None:

        for number, (folder, copies, label) in enumerate(self._jobs):
            if stop():
                return
            watch = self._watches[number]
            reason = _copy_files(folder, copies, label)
            if not reason and watch.moved():
                reason = "the file changed while it was copied"
                for _src, dst in copies:
                    remove_quietly(dst)
            watch.close()
            self._reasons[number] = reason
            progress[0] += 1

    def close(self) -> None:

        for watch in self._watches:
            watch.close()

    def refused(self) -> list:

        return [(copies, label, reason) for (_folder, copies, label), reason in zip(self._jobs, self._reasons)
                if reason]


class RunSnapshot:
    copy_kind = "none"
    copy_reason = ""
    capture_ms = None

    @property
    def project_path(self) -> str:


        settle(self._copy_path)
        return self._copy_path

    @property
    def has_copy(self) -> bool:

        return copy_coming(self._copy_path) or os.path.isfile(self._copy_path)

    def copy_on_disk(self) -> bool:

        return os.path.isfile(self.project_path)

    @project_path.setter
    def project_path(self, path: str) -> None:
        self._copy_path = path

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.captured = False
        self.captured_at = 0.0
        self.dir = os.path.join(snapshots_dir(), "".join(c for c in run_id if c.isalnum() or c in "-_")[:64])
        if _folder_key(self.dir) in _LEAVING:
            self.dir = f"{self.dir}-{uuid.uuid4().hex[:6]}"



        self.project_path = os.path.join(self.dir, COPY_FILE)
        self.original_file = ""


        self.original_stamp: tuple | None = None
        self.was_dirty = False
        self.layers: dict[str, dict] = {}



        self.layer_ids: set[str] = set()

        self.project_state: dict = {"crs": "", "tree": []}
        self.last_diff: dict | None = None
        self.backups: dict[str, list[tuple[str, str]]] = {}


        self.path_backups: dict[str, list[tuple[str, str]]] = {}




        self.unbacked: dict[str, str] = {}
        self.file_backups: dict[str, dict] = {}


        self.own_save: dict | None = None


        self.pending_copies: list[tuple] = []




        self.pending_sweep: list[tuple] = []
        self._swept: list = []



        self._copy_lock = threading.Lock()

        self._copies_taken: set[str] = set()

        self._late: _LateCopies | None = None

        self.copy_progress: list = [0, 0]
        self._not_copyable: set[str] = set()


        self._settled_source: dict[str, str] = {}

        self._real_paths: dict[str, str] = {}
        self.memory_features: dict[str, list] = {}


        self.memory_files: dict[str, tuple[str, int]] = {}



        self.unbacked_reasons: dict[str, str] = {}

        self.feature_signatures: dict[str, dict] = {}
        self._pass: _FeaturePass | None = None





        self._ready_callbacks: list = []



        self.quiet = False



        self.own_paths = ""


    def to_record(self) -> dict:






        if background.on_main_thread():
            self.adopt_copies()


        making = {str(path) for path, record in self.file_backups.items()
                  if self._late is not None and self._being_copied(record.get("copies") or [])}
        return {
            "run_id": self.run_id,
            "dir": self.dir,
            "captured": self.captured,
            "captured_at": self.captured_at,
            "quiet": self.quiet,
            "own_paths": self.own_paths,
            "original_file": self.original_file,
            "original_stamp": list(self.original_stamp) if self.original_stamp else None,
            "own_save": self.own_save,
            "was_dirty": self.was_dirty,
            "layers": self.layers,
            "layer_ids": sorted(self.layer_ids),
            "project_state": self.project_state,
            "backups": {str(lid): [[str(src), str(dst)] for src, dst in copies]
                        for lid, copies in self.backups.items()},
            "unbacked": {**self.unbacked, **{"file:" + path: os.path.basename(path) for path in making}},
            "unbacked_reasons": {**self.unbacked_reasons,
                                 **{"file:" + path: REASON_COPY_FAILED for path in making}},
            "file_backups": {str(path): {
                "copies": [[str(src), str(dst)] for src, dst in (record.get("copies") or [])],
                "stamp": list(record.get("stamp")) if record.get("stamp") else None,
                "hash": record.get("hash")}
                for path, record in self.file_backups.items() if str(path) not in making},

            "memory_files": {str(lid): [str(copy[0]), int(copy[1]), *[str(table) for table in copy[2:3]]]
                             for lid, copy in dict(self.memory_files).items()},
        }

    @classmethod
    def from_record(cls, record) -> RunSnapshot | None:








        if not isinstance(record, dict):
            return None
        run_id = record.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return None
        folder = record.get("dir")
        if not isinstance(folder, str) or not inside(snapshots_dir(), folder):
            return None
        snap = cls(run_id)
        snap.dir = resolved(folder)
        settle(os.path.join(folder, COPY_FILE))

        snap.project_path = next((path for path in (os.path.join(snap.dir, name) for name in (COPY_FILE, "project.qgz"))
                                  if os.path.isfile(path)), os.path.join(snap.dir, COPY_FILE))
        snap.captured = bool(record.get("captured"))
        snap.quiet = bool(record.get("quiet"))
        snap.own_paths = record.get("own_paths") if record.get("own_paths") in ("absolute", "relative") else ""
        snap.captured_at = as_float(record.get("captured_at") or 0.0, 0.0)
        original = record.get("original_file")
        snap.original_file = original if isinstance(original, str) else ""
        try:
            stamp = record.get("original_stamp")
            snap.original_stamp = tuple(int(x) for x in stamp) if isinstance(stamp, (list, tuple)) else None
        except (TypeError, ValueError):
            snap.original_stamp = None
        own = record.get("own_save")
        snap.own_save = own if isinstance(own, dict) and isinstance(own.get("path"), str) and isinstance(
            own.get("copy"), str) and isinstance(own.get("written"), list) else None
        if snap.own_save is not None:
            _OWN_SAVERS.add(snap)
        snap.was_dirty = bool(record.get("was_dirty"))
        layers = record.get("layers")
        if isinstance(layers, dict):
            snap.layers = {}
            for lid, rec in layers.items():
                if not isinstance(rec, dict):
                    continue
                layer = dict(rec)


                stamp = layer.get("stamp")
                try:
                    layer["stamp"] = (tuple(int(x) for x in stamp)
                                      if isinstance(stamp, (list, tuple)) else None)
                except (TypeError, ValueError):
                    layer["stamp"] = None
                snap.layers[str(lid)] = layer
        ids = record.get("layer_ids")
        if isinstance(ids, (list, tuple, set, frozenset)):
            snap.layer_ids = {str(lid) for lid in ids}
        state = record.get("project_state")
        if isinstance(state, dict):
            snap.project_state = state
        backups = record.get("backups")
        if isinstance(backups, dict):
            for lid, copies in backups.items():
                if not isinstance(copies, list):
                    continue
                kept = [(pair[0], pair[1]) for pair in copies
                        if isinstance(pair, (list, tuple)) and len(pair) == 2
                        and isinstance(pair[0], str) and isinstance(pair[1], str)
                        and inside(snap.dir, pair[1])]
                if kept:
                    snap.backups[str(lid)] = kept
        for key in ("unbacked", "unbacked_reasons"):
            values = record.get(key)
            if not isinstance(values, dict):
                continue
            target = getattr(snap, key)
            for lid, value in values.items():
                if isinstance(value, str):
                    target[str(lid)] = value
        files = record.get("file_backups")
        if isinstance(files, dict):
            for path, entry in files.items():
                if not isinstance(path, str) or not isinstance(entry, dict):
                    continue
                copies = [(pair[0], pair[1]) for pair in (entry.get("copies") or [])
                          if isinstance(pair, (list, tuple)) and len(pair) == 2
                          and isinstance(pair[0], str) and isinstance(pair[1], str)
                          and inside(snap.dir, pair[1])]
                stamp = entry.get("stamp")
                snap.file_backups[path] = {
                    "copies": copies,
                    "stamp": tuple(stamp) if isinstance(stamp, (list, tuple)) else None,
                    "hash": entry.get("hash")}
        memory = record.get("memory_files")
        if isinstance(memory, dict):
            for lid, pair in memory.items():
                if not isinstance(pair, (list, tuple)) or len(pair) not in (2, 3):
                    continue
                path, count, table = pair[0], pair[1], tuple(pair[2:3])
                if not isinstance(path, str) or not inside(snap.dir, path):
                    continue


                if table and not is_copy_table(table[0]):
                    continue
                count = as_int(count or 0)
                if count is None:
                    continue
                snap.memory_files[str(lid)] = (path, count, *table)


        for lid, rec in snap.layers.items():
            if not isinstance(rec, dict) or rec.get("provider") != "memory":
                continue
            count = as_int(rec.get("feature_count") or 0, 0)
            if count > 0 and lid not in snap.memory_files and lid not in snap.unbacked:
                snap.unbacked[lid] = str(rec.get("name") or lid)
                snap.unbacked_reasons[lid] = REASON_MEMORY_LOST
        return snap


    def _adopt_pass(self) -> None:

        feature_pass = self._pass
        if feature_pass is None:
            return
        self.feature_signatures = feature_pass.signatures
        self.memory_features = feature_pass.memory_features
        self.memory_files = feature_pass.memory_files
        self._note_uncopied(feature_pass)
        callbacks, self._ready_callbacks = self._ready_callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Snapshot features-ready callback failed: {exc}")

    def holds_file(self, path: str) -> bool:

        path = resolved(str(path))
        record = self.file_backups.get(path)
        return record is not None and f"file:{path}" not in self.unbacked and not self._being_copied(record["copies"])

    def holds_layer_file(self, path: str) -> bool:

        copies = self.path_backups.get(resolved(str(path)))
        return copies is not None and not self._being_copied(copies)

    def _being_copied(self, copies) -> bool:

        return any(dst in self._copies_taken for _src, dst in copies)

    def uncopied(self) -> set:


        feature_pass = getattr(self, "_pass", None)
        return set(self.unbacked) | set(getattr(feature_pass, "unbacked", None) or ())

    def holds_layers(self, layer_ids, wait_s: float = 10.0) -> bool:






        ids = {str(lid) for lid in layer_ids}
        planned = set(dict(getattr(getattr(self, "_pass", None), "memory_planned", None) or {}))
        if ids & planned and self._copies_still_writing(wait_s):
            return False
        return not ids & self.uncopied()

    def _note_uncopied(self, feature_pass) -> None:

        for lid, (name, reason) in list(feature_pass.unbacked.items()):
            self.unbacked[lid] = name
            self.unbacked_reasons[lid] = reason

    def wait_for_features(self, timeout: float = 2.0) -> bool:

        feature_pass = self._pass
        if feature_pass is None:
            return True
        if feature_pass.done:
            self._adopt_pass()
            return True
        ok = feature_pass.wait_features(timeout)
        if ok:



            self.feature_signatures = feature_pass.signatures
            self.memory_features = feature_pass.memory_features
        return ok

    def on_features_ready(self, callback) -> None:







        feature_pass = self._pass
        if feature_pass is None or feature_pass.done:
            callback()
            return
        self._ready_callbacks.append(callback)

    def _record(self, layer, with_hash: bool, with_style: bool = True, count: bool = True,
                stamps: dict | None = None) -> dict:








        path = source_path(layer)
        stamp = stamps.get(path) if path and with_hash and stamps is not None else None
        if with_hash and path and stamp is None and not os.path.isfile(path):
            path = None
        record = {
            "id": layer.id(), "name": layer.name(), "source": layer.source() or "",
            "provider": layer.providerType() or "", "path": path,
            "crs": layer.crs().authid() or "",
            "feature_count": None, "hash": None, "size": None, "stamp": None,
            "style": _style_digest(layer) if with_style else None, "subset": "",
            "style_mark": held_style(layer),
        }
        if isinstance(layer, QgsVectorLayer):
            try:



                if not is_web_service(layer) and (
                        count_is_cheap(layer) or count and (not reads_whole_file(layer)
                                                            or on_network_share(layer) and count_is_stored(layer))):
                    n = layer.featureCount()
                    record["feature_count"] = int(n) if n is not None and n >= 0 else None
            except Exception:  # nosec B110
                pass
            try:
                record["subset"] = str(layer.subsetString() or "")
            except Exception:  # nosec B110
                pass
        if path and with_hash:
            if stamp is None:
                stamp = _stamp(path)
                if stamps is not None and stamp is not None:
                    stamps[path] = stamp
            record["stamp"] = stamp
            record["size"] = stamp[0] if stamp else None
        return record

    def _write_copy(self, project, whole: bool = False) -> bool:

        ok = False



        self.quiet = False
        try:
            sections = _core_sections(project)
            with open(os.path.join(self.dir, SECTIONS_FILE), "wb") as fh:
                fh.write(sections)
            self.quiet = True
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot relations not kept apart, the copy is written with the project's signals: {exc}")
        with _signals_blocked(project) if self.quiet else contextlib.nullcontext():
            try:
                with name_kept(project, self.original_file, self.was_dirty), \
                        _paths_absolute(project, self.quiet) as own:
                    ok = self.quiet and self._taken_copy(project, whole)
                    if not ok:
                        ok = bool(project.write(self.project_path))
                self.own_paths = own
                if not ok:


                    log_warning(f"Snapshot write failed: {project.error() or 'QGIS gave no reason'}")
            except Exception as exc:
                log_warning(f"Snapshot write failed: {exc}")
        if self.quiet:
            self._save_layer_sections(project)
        return ok

    def _save_layer_sections(self, project) -> None:


        try:
            layer_sections = _layer_handler_sections(project)
            target = os.path.join(self.dir, LAYER_SECTIONS_FILE)
            if layer_sections:
                with open(target, "wb") as fh:
                    fh.write(layer_sections)
            elif os.path.exists(target):
                os.remove(target)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot per-layer plugin sections not kept: {exc}")

    def _taken_copy(self, project, whole: bool) -> bool:


        try:
            doc = project_document(project, self.project_path)
            if doc is not None:
                held = [doc]
                del doc
                write_soon(held, self._copy_path, now=whole)
                return True
            log_warning("Snapshot copy not taken from the document, saved by QGIS instead.")
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot copy not taken from the document, saved by QGIS instead: {exc}")
        drop_copy(self._copy_path)
        with contextlib.suppress(OSError):
            if os.path.isdir(self.project_path):
                os.rmdir(self.project_path)
            elif os.path.isfile(self.project_path):
                os.remove(self.project_path)
        return False

    def capture(self, layer_ids=None, reuse: bool = False, remember: bool = True, whole: bool = False) -> bool:















        if self.captured:
            return True
        scope = None if layer_ids is None else {str(lid) for lid in layer_ids}
        project = QgsProject.instance()
        refusal = write_refusal(project)
        if refusal:

            log_warning(f"Snapshot not taken: {refusal}.")
            self.copy_kind = "failed"
            return False
        started = time.monotonic()
        try:
            os.makedirs(self.dir, exist_ok=True)
        except OSError as exc:
            log_warning(f"Snapshot folder not writable: {exc}")
            self.copy_kind = "failed"
            return False



        hold_snapshot(self.dir)
        self.original_file = project.fileName() or ""
        self.was_dirty = project.isDirty()



        source = snapshot_watch.reusable(project) if reuse else None

        self.copy_reason = "" if source is not None or not reuse else snapshot_watch.stale_by() or "not reusable"
        snapshot_watch.watch(project)
        reused = source is not None and snapshot_watch.copy_parts(source[0], self.dir, source[5])
        if reused:
            _, self.quiet, self.own_paths, source_ids, source_state, _parts = source


            if self.quiet:
                self._save_layer_sections(project)
            ok = True
        else:
            if source is not None:
                self.copy_reason = "copy failed"
            ok = self._write_copy(project, whole)
        self.layers = {}
        self.layer_ids = set(project.mapLayers().keys())
        self.memory_features = {}
        self.feature_signatures = {}

        self.original_stamp = _stamp(self.original_file) if self.original_file else None



        budget_s = capture_seconds()
        deadline = time.monotonic() + budget_s
        light = 0
        stamps = {}
        for lid, layer in _ordered_layers(project):





            full = time.monotonic() <= deadline if scope is None else lid in scope
            try:
                self.layers[lid] = self._record(layer, with_hash=full, with_style=full, count=full, stamps=stamps)
                self.layers[lid]["light"] = not full
            except Exception as exc:
                log_warning(f"Snapshot skipped layer {lid}: {exc}")
                continue
            if not full:
                light += 1
        if light and scope is None:
            log(f"Snapshot over {budget_s:.1f} s: {light} layers recorded without their style.")

        for layer in unsaved_edit_layers(project):
            key = "edits:" + layer.id()
            self.unbacked[key] = str(layer.name() or layer.id())
            self.unbacked_reasons[key] = REASON_UNSAVED_EDITS
        self.project_state = _project_state(project)
        if reused and (self.layer_ids != source_ids or not _project_states_match(source_state, self.project_state)):


            log_warning(f"Snapshot copy of {os.path.basename(source[0])} differs from the project, written instead.")
            snapshot_watch.forget(source[0])
            snapshot_watch.remove_parts(self.dir)
            reused = False
            self.copy_reason = "differs"
            ok = self._write_copy(project, whole)
        if ok and remember:
            snapshot_watch.remember(self.dir, self.quiet, self.own_paths, self.layer_ids, self.project_state,
                                    project=project)
        self._pass = _FeaturePass(project, os.path.join(self.dir, "memory"),
                                  {lid: record.get("feature_count") for lid, record in self.layers.items()})


        self.memory_files = self._pass.memory_files

        self._note_uncopied(self._pass)
        self._pass.start(self._adopt_pass)
        self.captured = ok
        self.captured_at = time.time()

        self.copy_kind = "reused" if reused else "written" if ok else "failed"
        self.capture_ms = int((time.monotonic() - started) * 1000)
        log(f"Snapshot {'captured' if ok else 'FAILED'} for run {self.run_id[:8]} in "
            f"{time.monotonic() - started:.2f} s ({len(self.layers)} layers, {len(self.layers) - light} in full"
            f"{', copy reused' if reused else ''})")
        prune_soon(protect=self.dir)
        return ok

    def record_layers(self, layer_ids) -> int:


        project = QgsProject.instance()
        done = 0
        stamps = {}
        for lid in layer_ids or ():
            record = self.layers.get(str(lid))
            layer = project.mapLayer(str(lid))
            if record is None or not record.get("light") or layer is None:
                continue
            try:
                self.layers[str(lid)] = {**self._record(layer, with_hash=True, stamps=stamps), "light": False}
                done += 1
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Snapshot could not record layer {lid}: {exc}")
        return done


    def backup_layer_files(self, layer) -> bool:








        lid = layer.id()
        if lid in self.backups:
            return True
        name = ""
        try:
            name = str(layer.name() or "")
        except Exception:  # noqa: BLE001  # nosec B110
            pass
        path = layer_file_path(layer)
        if not path:
            try:
                memory = layer.providerType() == "memory"
            except Exception:  # noqa: BLE001
                memory = False
            if memory:



                return lid not in self.unbacked
            try:
                definition_only = str(layer.providerType() or "").lower() in DEFINITION_ONLY_PROVIDERS
            except Exception:  # noqa: BLE001
                definition_only = False
            if definition_only:


                return True

            self.unbacked[lid] = name
            return False
        canonical = resolved(path)
        known = self.path_backups.get(canonical)
        if known is None and canonical in self.file_backups:


            known = self.path_backups[canonical] = self.file_backups[canonical]["copies"]
        if known is not None:

            self.backups[lid] = known
            self.unbacked.pop(lid, None)
            return True
        try:
            if _backup_size(path) > MAX_HASH_FILE_BYTES:
                self.unbacked[lid] = name
                return False
        except OSError:
            self.unbacked[lid] = name
            return False




        folder = _backup_folder(self.dir, lid)
        copies = _backup_copies(folder, _sidecars(path))
        self.backups[lid] = copies
        self.path_backups[canonical] = copies
        self._plan_copies(folder, copies, name or os.path.basename(path),
                          on_share=canonical[:2] in ("\\\\", "//", "\\/", "/\\"))

        self.unbacked.pop(lid, None)
        return True

    def backup_targets(self, args: dict) -> int:
        count = 0
        for layer in resolve_layers(args if isinstance(args, dict) else {}):
            if self.backup_layer_files(layer):
                count += 1
        return count

    def backup_files(self, paths) -> int:

        count = 0
        for raw in paths or []:


            path = resolved(str(raw))
            if path in self.file_backups or not os.path.isfile(path):
                continue
            if path in self.path_backups:



                self.file_backups[path] = {"copies": self.path_backups[path], "stamp": None, "hash": None}
                count += 1
                continue



            try:
                if _backup_size(path) > MAX_HASH_FILE_BYTES:
                    self.unbacked["file:" + path] = os.path.basename(path)
                    continue
            except OSError:
                self.unbacked["file:" + path] = os.path.basename(path)
                continue


            number = max(getattr(self, "_file_backup_number", 0), len(self.file_backups))
            while os.path.lexists(os.path.join(self.dir, "files", f"{number:03d}")):
                number += 1
            self._file_backup_number = number + 1
            folder = os.path.join(self.dir, "files", f"{number:03d}")
            copies = _backup_copies(folder, _sidecars(path))
            self.file_backups[path] = {"copies": copies, "stamp": _stamp(path), "hash": None}
            self._plan_copies(folder, copies, os.path.basename(path))
            count += 1
        return count


    def _plan_copies(self, folder: str, copies: list, label: str, on_share: bool = False) -> None:






        if (on_share or self._copy_lock.locked()
                or any(src[:2] in ("\\\\", "//", "\\/", "/\\") for src, _dst in copies)):
            self.pending_copies.append((folder, copies, label))
            return
        total = 0
        for src, _dst in copies:
            try:
                total += _backup_size(src)
            except OSError:
                continue
        if total <= INLINE_BACKUP_BYTES:
            reason = _copy_files(folder, copies, label)
            if reason:
                raise OSError(self._copy_failed(copies, label, reason))
            return
        self.pending_copies.append((folder, copies, label))

    def _copy_failed(self, copies: list, label: str, reason: str) -> str:






        for table in (self.backups, self.path_backups):
            for key in [key for key, value in table.items() if value is copies]:
                del table[key]
        for key in [key for key, record in self.file_backups.items() if record.get("copies") is copies]:
            del self.file_backups[key]
        return f"Could not back up {label}: {reason}"

    def has_pending_copies(self) -> bool:
        return bool(self.pending_copies or self.pending_sweep)

    def take_pending_copies(self) -> tuple[list, list]:








        sweep, jobs = self.pending_sweep, self.pending_copies
        self.pending_sweep, self.pending_copies = [], []
        self._copies_taken.update(dst for _folder, copies, _label in jobs for _src, dst in copies)
        return sweep, jobs

    def forget_unmade(self, taken: tuple) -> None:



        for _folder, copies, label in taken[1]:
            dsts = [dst for _src, dst in copies]
            if any(dst in self._copies_taken for dst in dsts):
                self._copies_taken.difference_update(dsts)
                self._copy_failed(copies, label, "stopped")

    def run_pending_copies(self, taken: tuple | None = None) -> int:











        stop = net.current_cancel_check() or (lambda: False)
        with self._copy_lock:
            sweep, jobs = taken if taken is not None else self.take_pending_copies()
            try:
                self.copy_progress = [0, len(sweep) + len(jobs)]
                if sweep:
                    self._swept.append(self._sweep(sweep, stop))
                    if background.on_main_thread():
                        self.adopt_copies()
                done, refusals = 0, []
                for folder, copies, label in jobs:
                    if stop():
                        self._copy_failed(copies, label, "stopped")
                        continue
                    reason = _copy_files(folder, copies, label)
                    self.copy_progress[0] += 1
                    if reason:
                        refusals.append(self._copy_failed(copies, label, reason))
                    else:
                        done += 1
            finally:
                self._copies_taken.difference_update(
                    dst for _folder, copies, _label in jobs for _src, dst in copies)
        if refusals:
            raise OSError("; ".join(refusals))
        return done

    def _copy_apart(self, over=None) -> None:









        _sweep, jobs = self.take_pending_copies()
        if not jobs:
            return
        self.copy_progress = [0, len(jobs)]
        self._late = late = _LateCopies(jobs)
        if over is not None:
            late.then.append(over)

        def work() -> None:
            stop = net.current_cancel_check() or (lambda: False)
            try:
                with self._copy_lock:
                    late.copy(stop, self.copy_progress)
            finally:
                late.over.set()

        def done(_result, _error: str) -> None:
            late.over.set()
            late.close()
            for copies, label, reason in late.refused():
                path = next((p for p, kept in self.file_backups.items() if kept.get("copies") is copies), None)
                log_warning(self._copy_failed(copies, label, reason))
                if path is not None:
                    self.unbacked["file:" + path] = os.path.basename(path)
                    self.unbacked_reasons["file:" + path] = REASON_COPY_FAILED
            self._copies_taken.difference_update(dst for _folder, copies, _label in jobs for _src, dst in copies)
            self._late = None
            for then in late.then:
                try:
                    then()
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"After-run copies: {type(exc).__name__}: {exc}")

        late.task = background.run_off_thread("AI Agent: files kept for Redo", work, done)
        if late.task is None:
            work()
            done(None, "")

    def when_copied(self, then=None) -> bool:


        if self._late is None:
            return False
        if then is not None:
            self._late.then.append(then)
        return True

    def copying_now(self) -> list[str]:

        return self._late.names() if self._late is not None else []

    def wait_copied(self) -> None:

        stop = net.current_cancel_check() or (lambda: False)
        late = self._late
        while late is not None and not late.over.wait(background.STOP_POLL_S):
            if stop():
                raise InterruptedError("stopped while waiting for the previous run's copies")

    def backup_project_files(self) -> int:


















        listed = {lid for lid, _name, _path in self.pending_sweep}
        for layer in list(QgsProject.instance().mapLayers().values()):
            try:
                lid = layer.id()
                if lid in self.backups or lid in listed:
                    continue
                source = layer.source()
                if lid in self._not_copyable:
                    if self._settled_source.get(lid) == source:
                        continue
                    self._not_copyable.discard(lid)
                self._settled_source[lid] = source
                path = source_path(layer)
                if not path:
                    continue
                name = str(layer.name() or "")
            except Exception:  # noqa: BLE001  # nosec B112
                continue
            self.pending_sweep.append((lid, name, path))
            listed.add(lid)
        return len(listed)

    def _sweep(self, items: list, stop=None) -> list:








        out: list = []


        earlier = {row[1] for rows in self._swept for row in rows if row[0] in ("copied", "shared")}
        made: dict = {row[3][0]: row[3][1] for rows in self._swept for row in rows if row[0] == "copied"}



        per_folder: dict[str, int] = {}
        seen_paths: set[str] = set()
        for item_lid, _name, item_path in items:
            if item_lid in earlier or item_path in seen_paths:
                continue
            seen_paths.add(item_path)
            parent_key = _name_key(os.path.dirname(item_path) or ".")
            per_folder[parent_key] = per_folder.get(parent_key, 0) + 1
        listings: dict[str, dict | None] = {}
        resolved_paths: dict[str, str] = {}
        for lid, name, path in items:
            if stop is not None and stop():
                break
            self.copy_progress[0] += 1
            if lid in earlier:
                continue
            try:
                canonical = resolved_paths.get(path)
                if canonical is not None:
                    if canonical in made or canonical in self.path_backups or canonical in self.file_backups:
                        out.append(("shared", lid, name, canonical))
                        continue
                parent = os.path.dirname(path) or "."
                parent_key = _name_key(parent)
                if parent_key not in listings:
                    listings[parent_key] = _listing(parent) if per_folder.get(parent_key, 0) > 1 else None
                names = listings[parent_key]
                exists = (bool(names.get(_name_key(os.path.basename(path))))
                          if names is not None else os.path.isfile(path))
                if not exists:
                    continue
                if canonical is None:
                    canonical = resolved(path)
                    resolved_paths[path] = canonical
                if canonical in made or canonical in self.path_backups or canonical in self.file_backups:
                    out.append(("shared", lid, name, canonical))
                    continue
                try:
                    too_large = _backup_size(path) > MAX_HASH_FILE_BYTES
                except OSError:
                    too_large = True
                if too_large:
                    out.append(("unbacked", lid, name, None))
                    continue
                folder = _backup_folder(self.dir, lid)
                copies = _backup_copies(folder, _sidecars(path, names))
                reason = _copy_files(folder, copies, name or os.path.basename(path))
            except Exception as exc:  # noqa: BLE001
                out.append(("failed", lid, name, f"{type(exc).__name__}: {exc}"))
                continue
            if reason:
                out.append(("failed", lid, name, reason))
                continue
            made[canonical] = copies
            out.append(("copied", lid, name, (canonical, copies)))
        return out

    def adopt_copies(self) -> None:






        while self._swept:
            for kind, lid, name, value in self._swept.pop(0):
                if lid in self.backups:
                    continue
                if kind == "copied":
                    canonical, copies = value
                    copies = self.path_backups.setdefault(canonical, copies)
                    self.backups[lid] = copies
                    self.unbacked.pop(lid, None)
                elif kind == "shared":
                    known = self.path_backups.get(value)
                    if known is None and value in self.file_backups:
                        known = self.path_backups[value] = self.file_backups[value]["copies"]
                    if known is None:
                        continue
                    self.backups[lid] = known
                    self.unbacked.pop(lid, None)
                elif kind == "unbacked":



                    self.unbacked[lid] = name
                    self._not_copyable.add(lid)
                else:
                    self._not_copied(lid, name or lid, str(value))

    def real_path(self, path: str) -> str:






        real = self._real_paths.get(path)
        if real is None:
            real = self._real_paths[path] = resolved(path)
        return real

    def copied_files(self) -> set[str]:

        return {*self.file_backups,
                *(self.real_path(src) for copies in self.backups.values() for src, _dst in copies)}

    def _not_copied(self, lid: str, name: str, reason: str) -> None:
        self.backups.pop(lid, None)
        self._not_copyable.add(lid)
        self.unbacked[lid] = name
        self.unbacked_reasons[lid] = f"its file could not be copied ({reason})"


    def diff(self) -> dict:
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        started = time.monotonic()
        after: dict[str, dict] = {}
        diff_s = tuning.ceiling("snapshot_max_diff_seconds", MAX_DIFF_SECONDS, 0.05)
        deadline = started + diff_s
        before = self.layers
        new_memory = []
        stamps = {}
        for lid, layer in project.mapLayers().items():
            try:
                if lid not in before:


                    after[lid] = {"name": layer.name()}
                    if layer.providerType() == "memory":
                        new_memory.append(lid)
                    continue
                full = not before[lid].get("light")
                after[lid] = self._record(layer, with_hash=full, with_style=full, count=full, stamps=stamps)
            except Exception:  # nosec B112
                continue



        known = self.layer_ids or set(before)
        added = [{"name": r["name"], "id": lid} for lid, r in after.items() if lid not in known]
        removed = [{"name": (before.get(lid) or {}).get("name") or lid, "id": lid}
                   for lid in known if lid not in after]
        counts, crs_changes, files_changed, style_changes, renames = [], [], [], [], []
        changed: set[str] = {x["id"] for x in added} | {x["id"] for x in removed}
        layers_now = project.mapLayers()
        for lid in before.keys() & after.keys():
            b, a = before[lid], after[lid]
            counted = b["feature_count"] is not None and a["feature_count"] is not None
            entry = None
            if counted and b["feature_count"] != a["feature_count"]:
                entry = {"name": a["name"], "id": lid, "before": b["feature_count"],
                         "after": a["feature_count"], "delta": a["feature_count"] - b["feature_count"]}
            over_budget = time.monotonic() > deadline
            signed = self.feature_signatures.get(lid)
            if signed is not None and counted and not over_budget:


                now = feature_signatures(layers_now.get(lid), signature_total(), deadline)
                if now is not None:
                    fine = compare_signatures(signed, now)
                    if entry is None and fine["changed"]:
                        entry = {"name": a["name"], "id": lid, "before": b["feature_count"],
                                 "after": a["feature_count"], "delta": 0}
                    if entry is not None:
                        entry.update(fine)
            if entry is not None:
                counts.append(entry)
                changed.add(lid)
            if b["crs"] != a["crs"]:
                crs_changes.append({"name": a["name"], "id": lid, "before": b["crs"], "after": a["crs"]})
                changed.add(lid)
            if b.get("stamp") and b.get("path") and a.get("stamp") and a["stamp"] != b["stamp"]:
                files_changed.append({"name": a["name"], "id": lid, "path": b["path"]})
                changed.add(lid)
            if b.get("style") and a.get("style") and b["style"] != a["style"]:
                style_changes.append({"name": a["name"], "id": lid})
                changed.add(lid)



            if b.get("name") != a.get("name"):
                renames.append({"name": a["name"], "id": lid, "before": b.get("name")})
                changed.add(lid)
        current = _project_state(project)
        orphans = []
        if new_memory:

            listed = {row[0] for row in current["tree"]}
            for lid in new_memory:
                if lid in listed:
                    continue
                try:
                    if root.findLayer(lid) is None:
                        orphans.append({"name": after[lid]["name"], "id": lid})
                except Exception:  # nosec B112
                    continue
        visibility_changes, project_changes = self._project_diff(current, after)
        for entry in visibility_changes:
            changed.add(entry["id"])
        spent = time.monotonic() - started
        if spent > diff_s:
            log_warning(f"Snapshot diff took {spent:.1f} s: the layers after the budget were "
                        "compared on their counts only.")
        result = {
            "layers_added": added,
            "layers_removed": removed,
            "feature_count_changes": counts,
            "crs_changes": crs_changes,
            "files_changed": files_changed,


            "files_replaced": [path for path, kept in self.file_backups.items()
                               if kept.get("stamp") and not _is_project_file(path)
                               and _stamp(path) != tuple(kept["stamp"])],
            "style_changes": style_changes,
            "name_changes": renames,
            "visibility_changes": visibility_changes,
            "project_changes": project_changes,
            "orphan_temporary_layers": orphans,
            "changed_layers": len(changed),
            "snapshot_available": self.captured,
        }
        self.last_diff = result
        return result

    def _project_diff(self, now: dict, after: dict) -> tuple[list, list]:



        then = self.project_state or {}
        visibility: list = []
        project: list = []
        if then.get("crs") and now.get("crs") and then["crs"] != now["crs"]:
            project.append({"what": "crs", "before": then["crs"], "after": now["crs"]})
        before_tree = {row[0]: row for row in then.get("tree") or []}
        after_tree = {row[0]: row for row in now.get("tree") or []}
        common = [lid for lid in after_tree if lid in before_tree]
        for lid in common:
            if before_tree[lid][2] != after_tree[lid][2]:
                name = (after.get(lid) or {}).get("name") or lid
                visibility.append({"name": name, "id": lid, "visible": bool(after_tree[lid][2])})
        order_then = [lid for lid in before_tree if lid in after_tree]
        if order_then != common or any(before_tree[lid][1] != after_tree[lid][1] for lid in common):
            project.append({"what": "layer_tree"})

        if "layouts" in then and "layouts" in now:
            marks_then, marks_now = _layout_digests(then["layouts"]), _layout_digests(now["layouts"])
            added = [name for name in marks_now if name not in marks_then]
            removed = [name for name in marks_then if name not in marks_now]
            changed = [name for name, digest in marks_now.items()
                       if digest and marks_then.get(name) and marks_then[name] != digest]
            if added or removed or changed:
                project.append({"what": "layouts", "added": added, "removed": removed, "changed": changed})
        return visibility, project


    def restore(self, file_name: str | None = None, extra_copies=(), own_saves=()) -> dict:

























        if not self.captured or not os.path.isfile(self.project_path):
            return {"ok": False, "project_read": False, "message": "No snapshot to restore."}
        self.adopt_copies()
        with _canvas_held():
            writing = self._copies_still_writing(RESTORE_COPY_WAIT_S)
            if writing:
                named = ", ".join(writing[:3]) + (f" and {len(writing) - 3} more" if len(writing) > 3 else "")
                log_warning(f"Restore of run {self.run_id[:8]} refused: still copying {named}")
                return {"ok": False, "refused": True, "project_read": False, "still_saving": writing,
                        "message": f"Still saving {named}; it finishes within seconds."}
            from . import crash_recovery


            with crash_recovery.restoring():
                result = self._restore_now(file_name, extra_copies, own_saves)
        _refresh_canvas()
        return result

    def _copies_still_writing(self, timeout: float) -> list:






        feature_pass = self._pass
        if feature_pass is None or feature_pass.done:
            return []
        if not feature_pass.wait_copies(timeout):
            names = list(dict(feature_pass.memory_planned).values())
            return [str(name) for name in names] or ["a temporary layer"]
        self.wait_for_features(0.0)
        return []

    @staticmethod
    def _path_key(path: str) -> str:

        return os.path.normcase(resolved(path))

    def keep_before_own_save(self, path: str):









        if not self.captured or not os.path.isfile(path):
            return None
        if self.own_save is not None:
            own = self.own_save
            if not self.own_save_unchanged(path):
                return None

            def moved() -> None:
                try:
                    own["written"] = [int(x) for x in _stamp(path)]
                except (OSError, TypeError, ValueError) as exc:
                    log_warning(f"Project file's stamp not read after the plugin's save: {exc}")

            return moved
        copy = os.path.join(self.dir, "own_save", os.path.basename(path))
        try:
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            retry_file_op(lambda: shutil.copy2(path, copy))
        except OSError as exc:
            log_warning(f"Project file not copied before the plugin's save: {exc}")
            return None

        def written() -> None:
            try:
                self.own_save = {"path": path, "copy": copy, "written": [int(x) for x in _stamp(path)]}
                _OWN_SAVERS.add(self)
            except (OSError, TypeError, ValueError) as exc:
                log_warning(f"Project file's stamp not read after the plugin's save: {exc}")

        return written

    def own_save_unchanged(self, path: str) -> bool:



        own = self.own_save
        if own is None:
            return True
        try:
            return (self._path_key(own["path"]) == self._path_key(path)
                    and own.get("written") == [int(x) for x in _stamp(path)])
        except (OSError, TypeError, ValueError):
            return False

    def _undo_own_save(self, kept: str, later=()) -> bool:






        saves = [own for own in (self.own_save, *later) if own]
        if not saves or not kept:
            return False
        first = saves[0]
        try:
            if self._path_key(kept) != self._path_key(first["path"]) or not os.path.isfile(first["copy"]):
                return False
            now = [int(x) for x in _stamp(first["path"])]
            if not any(own.get("written") == now and self._path_key(own["path"]) == self._path_key(kept)
                       for own in saves):
                return False
            restore_group([(first["path"], first["copy"])])
            return True
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Project file not put back as before the plugin's save: {exc}")
            return False

    def _same_as_saved(self, file_name: str) -> bool:

        if self.was_dirty or not file_name or not self.original_file or not self.original_stamp:
            return False
        if self._path_key(file_name) != self._path_key(self.original_file):
            return False
        return _stamp(self.original_file) == tuple(self.original_stamp)

    def data_groups(self, extra_copies=()) -> list:





        groups, seen = [], set()
        sources = [*(record.get("copies") or [] for record in self.file_backups.values()), *self.backups.values(),
                   *([pair] for pair in (extra_copies or ()))]
        for copies in sources:
            pairs = [(src, dst) for src, dst in copies or [] if not _is_project_file(src)]
            if not pairs or self._path_key(pairs[0][0]) in seen:
                continue
            seen.add(self._path_key(pairs[0][0]))
            groups.append(pairs)
        return groups

    def keep_files_restored_by(self, other: RunSnapshot, extra_copies=()) -> int:







        paths = []
        for pairs in other.data_groups(extra_copies):
            if any(os.path.isfile(src) and not _same_content(dst, src) for src, dst in pairs):
                paths.append(pairs[0][0])
        if not paths:
            return 0
        count = self.backup_files(paths)
        self.run_pending_copies()
        return count

    def _groups_to_put_back(self, extra_copies=()) -> list[list]:






        groups: list[list] = []
        for path, record in self.file_backups.items():
            if _is_project_file(path):

                continue
            copies = record["copies"]
            if os.path.isfile(path) and _unchanged(path, record) and (
                    len(copies) < 2 or _copies_unchanged(copies)):
                continue
            groups.append(list(copies))
        for lid, copies in self.backups.items():
            record = self.layers.get(lid) or {}
            path = record.get("path")
            same_path = bool(path and copies and self._path_key(copies[0][0]) == self._path_key(path))
            if same_path and os.path.isfile(path) and _unchanged(path, record) and (
                    len(copies) < 2 or _copies_unchanged(copies)):
                continue
            groups.append(list(copies))


        by_stem: dict[str, list] = {}
        for src, dst in extra_copies or ():
            by_stem.setdefault(os.path.splitext(self._path_key(src))[0], []).append((src, dst))
        groups.extend(by_stem.values())
        return groups

    def _restore_now(self, file_name: str | None = None, extra_copies=(), own_saves=()) -> dict:
        project = QgsProject.instance()

        source = self._source_to_read(project)

        unreadable = _unreadable_copy(source)
        if unreadable and source != self.project_path and not _unreadable_copy(self.project_path):
            log_warning(f"Snapshot merged copy not readable ({unreadable}), the copy is read as it is")
            source, unreadable = self.project_path, ""
        if unreadable:
            log_warning(f"Restore of run {self.run_id[:8]} refused before any change: {unreadable}")
            return {"ok": False, "project_read": False, "unreadable_copy": True, "layers": 0,
                    "files_restored": [], "files_put_back": [],
                    "file_restore_errors": [], "memory_layers_refilled": 0, "memory_layers_incomplete": [],
                    "message": f"The snapshot's project copy could not be read ({unreadable}); nothing was changed."}
        blocked = self.files_blocked_now(extra_copies)
        if blocked:
            return blocked
        for layer in list(project.mapLayers().values()):
            try:
                if isinstance(layer, QgsVectorLayer) and layer.isEditable():
                    layer.rollBack()
            except Exception:  # nosec B110
                pass
        kept = self.original_file if file_name is None else file_name

        saved = self._same_as_saved(kept)




        restoring = {self._path_key(src) for record in self.file_backups.values() for src, _dst in record["copies"]}
        restoring.update(self._path_key(src) for copies in self.backups.values() for src, _dst in copies)
        restoring.update(self._path_key(src) for src, _dst in (extra_copies or ()))


        _stop_canvas_renders()
        if restoring:
            for layer in list(project.mapLayers().values()):
                file_part = (layer.source() or "").split("|", 1)[0]
                if file_part and self._path_key(file_part) in restoring:
                    release_pooled_handles(layer, rasters=True)


        designers = designer_guard.open_layouts()
        layout_3d = designer_guard.holds_3d()
        designer_guard.before_own_read()
        project.clear()
        if layout_3d:


            designer_guard.settle_deletes()
        files_restored = []


        files_put_back = []
        file_restore_errors = []
        groups = self._groups_to_put_back(extra_copies)
        names = None
        tried: set[str] = set()
        todo = []
        for group in groups:


            pairs = [(src, dst) for src, dst in group if src not in tried and not _is_project_file(src)]
            if pairs:
                tried.update(src for src, _dst in pairs)
                todo.append(pairs)



        for last in (False, True):
            held = []
            for pairs in todo:
                try:
                    same = [_same_content(dst, src) for src, dst in pairs]



                    changed = [pair for pair, unchanged in zip(pairs, same) if not unchanged]
                    if changed:
                        restore_group(changed)
                except (OSError, sqlite3.Error) as exc:
                    if not last and is_transient_refusal(exc):
                        held.append(pairs)
                        continue
                    main = pairs[0][0]
                    if names is None:
                        names = self._file_layer_names()
                    layer = names.get(self._path_key(main)) or os.path.basename(main)
                    log_warning(f"Could not restore {layer} ({len(pairs)} file(s), left as they were): {exc}")
                    kind, code = file_error_kind(exc, main)
                    file_restore_errors.extend({"path": src, "layer": layer, "error": str(exc), "kind": kind,
                                                "os_error": code, "synced": in_synced_folder(src)}
                                               for src, _dst in pairs)
                    continue
                for (src, _dst), unchanged in zip(pairs, same):
                    if not unchanged:
                        files_put_back.append(src)
                    files_restored.append(src)
            if not held:
                break
            log(f"Restore: {len(held)} file group(s) held by another program, tried again")
            todo = held
        project_ok = False
        try:


            for _attempt in range(2):
                _temp_folder_back()
                with read_back(), _no_transform_prompt():
                    project_ok = bool(project.read(source))
                if project_ok:
                    break
                log_warning(f"Snapshot read failed: {project.error() or 'QGIS gave no reason'}")
        except Exception as exc:
            log_warning(f"Snapshot read failed: {exc}")
        finally:
            if source != self.project_path:
                try:
                    os.remove(source)
                except OSError as exc:
                    log_warning(f"Restore copy not removed ({source}): {exc}")
        if project_ok:
            designer_guard.reopen(designers)
        try:
            if project_ok:
                _paths_back(project, self.own_paths)

                if self._undo_own_save(kept, own_saves):
                    saved = self._same_as_saved(kept)


            put_file_name(project, kept if project_ok else "")

            project.setDirty(not (project_ok and saved))
        except Exception:  # nosec B110
            pass
        refilled = 0
        refill_errors: list[str] = []
        handled: set[str] = set()
        for lid, features in self.memory_features.items():
            layer = project.mapLayer(lid)
            if empty_memory_layer(layer):
                handled.add(lid)
                try:


                    add_to_memory(layer.dataProvider(), features)
                    layer.updateExtents()
                    layer.triggerRepaint()
                    got = held_features(layer)
                    if got < len(features):
                        refill_errors.append(f"{layer.name()} ({max(got, 0)}/{len(features)})")
                    else:
                        refilled += 1
                except Exception as exc:
                    log_warning(f"Could not refill memory layer {layer.name()}: {exc}")
                    refill_errors.append(str(layer.name()))
        refilled += self._refill_from_copies(project, refill_errors, handled)
        self._restore_subsets(project, refill_errors)
        self._name_unrefilled(project, refill_errors, handled)
        ok = project_ok and not file_restore_errors and not refill_errors
        if project_ok:
            self._restamp()
        if ok and self.quiet:
            snapshot_watch.watch(project)
            snapshot_watch.remember(self.dir, self.quiet, self.own_paths, self.layer_ids, self.project_state,
                                    project=project)
        log(f"Snapshot restored for run {self.run_id[:8]}: project={'ok' if project_ok else 'failed'}, "
            f"files={len(files_restored)}, file errors={len(file_restore_errors)}, "
            f"memory layers refilled={refilled}, memory layers incomplete={len(refill_errors)}")
        if not project_ok and file_restore_errors:
            message = (f"The snapshot project and {len(file_restore_errors)} file(s) "
                       "could not be restored.")
        elif not project_ok:
            message = "The snapshot project could not be read."
        else:

            problems = []
            if file_restore_errors:

                layers = list(dict.fromkeys(str(e.get("layer") or os.path.basename(e["path"]))
                                            for e in file_restore_errors))
                named = ", ".join(layers[:3])
                if len(layers) > 3:
                    named += f" and {len(layers) - 3} more"
                problems.append(f"the files of {named} could not be put back and were left as they were")
            if refill_errors:
                named = ", ".join(refill_errors[:3])
                if len(refill_errors) > 3:
                    named += f" and {len(refill_errors) - 3} more"
                problems.append(f"{named} did not take all their features back")
            message = ("Project restored, but " + "; ".join(problems) + ".") if problems else "Project restored."
        layer_count = len(project.mapLayers()) if project_ok else 0
        return {"ok": ok, "project_read": project_ok, "files_restored": files_restored,
                "files_put_back": files_put_back, "layers": layer_count,
                "file_restore_errors": file_restore_errors,
                "memory_layers_refilled": refilled,
                "memory_layers_incomplete": refill_errors, "message": message}

    def _file_layer_names(self) -> dict[str, str]:

        return {self._path_key(record["path"]): str(record.get("name") or "")
                for record in self.layers.values() if isinstance(record, dict) and record.get("path")}

    def files_blocked_now(self, extra_copies=()) -> dict | None:





        groups = self._groups_to_put_back(extra_copies)
        if not groups:
            return None

        layers = QgsProject.instance().mapLayers().values()
        read = {path for path in (source_path(layer) for layer in layers if layer is not None) if path}
        freed = frozenset(os.path.normcase(os.path.abspath(path)) for path in read)
        blockers = write_blockers(groups, freed)
        if blockers:



            def stem(path: str) -> str:
                return os.path.splitext(os.path.basename(path))[0].casefold()

            refused = {stem(original) for pairs, _error, _programs in blockers for original, _copy in pairs}
            also = {self._path_key(path) for path in read if stem(path) in refused or "~" in stem(path)}
            if also - freed:
                blockers = write_blockers([pairs for pairs, _error, _programs in blockers], freed | also)
        if not blockers:
            return None
        names = self._file_layer_names()
        files = []
        for pairs, exc, programs in blockers:
            main = pairs[0][0]
            kind, code = file_error_kind(exc, main)
            files.append({"path": main, "layer": names.get(self._path_key(main)) or os.path.basename(main),
                          "error": str(exc), "kind": kind, "os_error": code, "synced": in_synced_folder(main),
                          "programs": programs})
        said = []
        for item in files[:3]:
            if item["programs"] == [THIS_PROCESS]:
                said.append(f"QGIS itself still holds the file of {item['layer']}")
            elif item["programs"]:
                said.append(f"{item['layer']} is open in {', '.join(item['programs'][:2])}")
            elif item["kind"] == "read_only":
                said.append(f"the file of {item['layer']} is read-only")
            else:
                said.append(f"{item['layer']} is in use by another program")
        more = f" and {len(files) - 3} more" if len(files) > 3 else ""
        log_warning(f"Restore of run {self.run_id[:8]} refused before any change: "
                    + "; ".join(f"{item['layer']} ({item['kind']})" for item in files))
        return {"ok": False, "refused": True, "project_read": False, "files_blocked": files, "layers": 0,
                "files_restored": [], "files_put_back": [], "file_restore_errors": [],
                "memory_layers_refilled": 0, "memory_layers_incomplete": [],
                "message": f"Nothing was changed: {'; '.join(said)}{more}. Going back writes that file, "
                           "so it has to be free first; then the same step goes back whole."}

    def _restamp(self) -> None:

















        for lid, record in self.layers.items():
            path = record.get("path") if isinstance(record, dict) else None
            if path and record.get("stamp"):
                stamp = _stamp(path)
                if stamp != tuple(record.get("stamp") or ()):
                    self.feature_signatures.pop(lid, None)
                record["stamp"] = stamp
                record["size"] = stamp[0] if stamp else None
        for path, record in self.file_backups.items():
            if record.get("stamp"):
                record["stamp"] = _stamp(path)
        project = QgsProject.instance()
        if isinstance(self.project_state, dict) and "layouts" in self.project_state:
            self.project_state["layouts"] = _project_state(project).get("layouts", [])



        for lid, record in self.layers.items():
            layer = project.mapLayer(lid) if isinstance(record, dict) and record.get("style") else None
            if layer is not None:
                record["style"] = _style_digest(layer) or record["style"]

    def file_groups(self) -> dict[str, list[tuple[str, str]]]:





        pending = {dst for _folder, copies, _label in self.pending_copies for _src, dst in copies}
        pending |= self._copies_taken
        groups: dict[str, list[tuple[str, str]]] = {}
        sources = [*self.backups.values(), *(record.get("copies") or [] for record in self.file_backups.values())]
        for copies in sources:
            pairs = [(src, dst) for src, dst in copies or []]
            if not pairs or any(dst in pending or not os.path.isfile(dst) for _src, dst in pairs):
                continue
            groups.setdefault(self._path_key(pairs[0][0]), pairs)
        return groups

    def _link_unchanged_group(self, pairs: list, other_hash=None) -> bool:






        path = resolved(str(pairs[0][0]))
        if path in self.file_backups or not os.path.isfile(path):
            return False
        if not all(os.path.isfile(dst) for _src, dst in pairs):
            return False
        number = max(getattr(self, "_file_backup_number", 0), len(self.file_backups))
        while os.path.lexists(os.path.join(self.dir, "files", f"{number:03d}")):
            number += 1
        self._file_backup_number = number + 1
        folder = os.path.join(self.dir, "files", f"{number:03d}")
        copies = _backup_copies(folder, [src for src, _dst in pairs])
        try:
            os.makedirs(folder, exist_ok=True)
            for (_src, other_dst), (_s, dst) in zip(pairs, copies):
                os.link(other_dst, dst)
        except OSError:
            _remove_tree(folder, "Snapshot backup link")
            return False
        self.file_backups[path] = {"copies": copies, "stamp": _stamp(path), "hash": other_hash}
        return True

    def keep_files_of(self, other: RunSnapshot, over=None) -> int:









        changed_keys = {self._path_key(g[0][0]) for g in other._groups_to_put_back() if g}
        linked = 0
        paths_to_copy = []
        for key, pairs in other.file_groups().items():
            if not pairs or os.path.splitext(pairs[0][0])[1].lower() in (".qgs", ".qgz"):
                continue
            if key not in changed_keys:
                real = resolved(str(pairs[0][0]))
                other_hash = (other.file_backups.get(real) or {}).get("hash")
                if self._link_unchanged_group(pairs, other_hash=other_hash):
                    linked += 1
                    continue
            paths_to_copy.append(pairs[0][0])
        if not paths_to_copy:
            return linked
        try:
            count = self.backup_files(paths_to_copy)
        except OSError as exc:
            log_warning(f"After-run copy of the run's files failed: {exc}")
            count = 0
        self._copy_apart(over)
        return linked + count

    def _source_to_read(self, project) -> str:









        if not self.quiet:
            return self.project_path
        target = os.path.join(self.dir, RESTORE_FILE)
        try:
            captured = None
            path = os.path.join(self.dir, SECTIONS_FILE)
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    captured = fh.read()
            layers = None
            path = os.path.join(self.dir, LAYER_SECTIONS_FILE)
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    layers = fh.read()
            if _merged_copy(self.project_path, target, captured, _handler_sections(project), layers):
                return target
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot sections not put back, the copy is read as it is: {exc}")
        return self.project_path

    def _name_unrefilled(self, project, refill_errors: list, handled: set) -> None:






        for lid, record in self.layers.items():
            if lid in handled or not isinstance(record, dict) or record.get("provider") != "memory":
                continue

            copy = self.memory_files.get(lid)
            expected = max(record.get("feature_count") or 0, len(self.memory_features.get(lid, ())),
                           copy[1] if copy else 0)
            if expected <= 0:
                continue
            layer = project.mapLayer(lid)
            if not (isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory"):
                refill_errors.append(str(record.get("name") or lid))
                continue
            got = held_features(layer)
            if got < expected:
                actual = str(got) if got >= 0 else "?"
                refill_errors.append(f"{layer.name()} ({actual}/{expected})")

    def _restore_subsets(self, project, refill_errors: list) -> None:





        for lid, record in self.layers.items():
            if not isinstance(record, dict) or record.get("provider") != "memory":
                continue
            subset = record.get("subset") or ""
            if not subset:
                continue
            layer = project.mapLayer(lid)
            if not (isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory"):
                continue
            try:
                if layer.subsetString() == subset:
                    continue
                accepted = layer.setSubsetString(subset)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Could not set the filter of memory layer {layer.name()} again: {exc}")
                accepted = False
            if accepted is False:
                log_warning(f"QGIS refused the filter of memory layer {layer.name()}: {subset}")
                refill_errors.append(f"{layer.name()} (filter not restored)")

    def _refill_from_copies(self, project, refill_errors: list, handled: set) -> int:








        feature_pass = self._pass
        pending = dict(getattr(feature_pass, "memory_planned", None) or {})
        uncopied = {lid: name for lid, (name, _reason)
                    in (getattr(feature_pass, "unbacked", None) or {}).items()}
        refilled = 0
        for lid in dict.fromkeys(list(self.memory_files) + list(pending) + list(uncopied)):
            layer = project.mapLayer(lid)
            if not empty_memory_layer(layer):
                continue
            handled.add(lid)
            name = str(layer.name())
            copy = self.memory_files.get(lid)
            if copy is None:
                refill_errors.append(f"{name} (no copy)" if lid in uncopied else f"{name} (copy not finished)")
                continue
            path, count = copy[0], copy[1]
            try:
                refill_from_copy(layer, path, *copy[2:3], expected=count)
                layer.triggerRepaint()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Could not refill memory layer {name}: {exc}")
                refill_errors.append(name)
                continue
            refilled += 1
        return refilled

    def discard(self) -> bool:









        if self._late is not None:

            _LEAVING.add(_folder_key(self.dir))
            self._late.then.append(self.discard)
            background.cancel(self._late.task)
            return False
        forget_copies(self.dir)
        drop_copy(self._copy_path)
        snapshot_watch.forget(self.dir)
        release_snapshot(self.dir)
        feature_pass = self._pass
        if feature_pass is not None and not feature_pass.done:


            _LEAVING.add(_folder_key(self.dir))

            def remove_now() -> None:
                forget_copies(self.dir)
                _remove_soon(self.dir, "Snapshot")

            self._ready_callbacks.append(remove_now)
            return False
        return _remove_soon(self.dir, "Snapshot")
