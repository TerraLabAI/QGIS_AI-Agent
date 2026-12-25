# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unicodedata
import urllib.parse

from qgis.core import QgsProject

from . import file_opens, tuning
from .host_platform import IS_WINDOWS, THIS_PROCESS, file_holders, remove_quietly, remove_tree, resolved, retry_file_op
from .logger import log, log_warning
from .security import MAX_PATH, fits_path, long_paths_ok
from .snapshot_paths import (
    _SQLITE_EXTENSIONS,
    _file_hash,
    _folder_freshness,
    _stamp,
    folder_bytes,
    held_snapshots,
    inside,
)


MAX_SQLITE_BACKUP_SECONDS = 60.0


MAX_INDEX_BYTES = 32 * 1024 * 1024





ORPHAN_GRACE_SECONDS = 24 * 60 * 60


UNREADABLE_KEEP_SECONDS = 7 * 24 * 60 * 60
_SHAPEFILE_SIDECARS = (".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".qpj")
_LAYER_ARG_KEYS = ("layer_name", "layer", "layer_id", "input", "INPUT", "target_layer",
                   "output_path", "path", "file_path")


def sqlite_read_only_uri(path: str) -> str:










    absolute = os.path.abspath(path).replace("\\", "/")
    if not absolute.startswith("/"):
        absolute = "/" + absolute
    return "file://" + urllib.parse.quote(absolute, safe="/:") + "?mode=ro"





_GROUP_SIDECARS = {".shp": _SHAPEFILE_SIDECARS, ".tab": (".dat", ".map", ".id", ".ind"), ".mif": (".mid",)}


def _name_key(name: str) -> str:
    return os.path.normcase(name)


class _Listing(dict):





    def __init__(self, entries, folder: str):
        super().__init__(entries)
        self._folder = folder
        self._folded = {unicodedata.normalize("NFC", name).casefold() for name in self}

    def get(self, key, default=None):
        if key in self:
            return self[key]
        if (IS_WINDOWS and "~" in key) or unicodedata.normalize("NFC", key).casefold() in self._folded:
            return os.path.isfile(os.path.join(self._folder, key))
        return default


def _entry_is_file(entry) -> bool:
    try:
        return entry.is_file()
    except OSError:
        return False


def _listing(folder: str) -> _Listing | None:

    try:
        with os.scandir(folder) as entries:
            return _Listing({_name_key(entry.name): _entry_is_file(entry) for entry in entries}, folder)
    except OSError:
        return None


def _sidecars(path: str, listing: dict | None = None) -> list[str]:


    stem, ext = os.path.splitext(path)
    if ext.lower() not in _GROUP_SIDECARS:
        return [path]
    out = [path]
    for extra in _GROUP_SIDECARS[ext.lower()]:
        for candidate in (stem + extra, stem + extra.upper()):
            if (listing.get(os.path.normcase(os.path.basename(candidate))) if listing is not None
                    else os.path.isfile(candidate)):
                out.append(candidate)
                break
    return out




_COPY_SUFFIX_ROOM = len("-journal") + 2


def _backup_copies(folder: str, sources: list) -> list:














    plain = [(src, os.path.join(folder, os.path.basename(src))) for src in sources]
    if long_paths_ok() or not plain:
        return plain
    longest = max(len(dst) for _src, dst in plain) + _COPY_SUFFIX_ROOM
    if longest < MAX_PATH:
        return plain
    stem = os.path.splitext(os.path.basename(sources[0]))[0]
    tag = hashlib.sha1(stem.encode("utf-8", "replace"),
                       usedforsecurity=False).hexdigest()[:8]
    widest = max(len(os.path.splitext(src)[1]) for src in sources)
    room = MAX_PATH - len(folder) - 1 - widest - len(tag) - 1 - _COPY_SUFFIX_ROOM
    short = (stem[:room] + "-" + tag) if room > 0 else tag
    return [(src, os.path.join(folder, short + os.path.splitext(src)[1])) for src in sources]


def _unchanged(path: str, record: dict) -> bool:


    stamp = record.get("stamp")
    if stamp:
        return _stamp(path) == tuple(stamp)
    digest = record.get("hash")
    return bool(digest) and _file_hash(path) == digest


def _copies_unchanged(copies) -> bool:

    try:
        for src, dst in copies:
            a, b = os.stat(src), os.stat(dst)
            if a.st_size != b.st_size or a.st_mtime_ns != b.st_mtime_ns:
                return False
    except OSError:
        return False
    return True



_COMPARE_LIMIT = 256 * 1024 * 1024


def _same_content(backup: str, target: str) -> bool:









    counters = ((24, 28), (40, 44), (92, 96)) if _is_sqlite_file(target) else ()
    try:
        size = os.path.getsize(backup)
        if size != os.path.getsize(target) or size > _COMPARE_LIMIT:
            return False
        if os.path.isfile(target + "-wal") and os.path.getsize(target + "-wal"):
            return False
        with open(backup, "rb") as a, open(target, "rb") as b:
            first = True
            while True:
                left, right = a.read(1 << 20), b.read(1 << 20)
                if first and counters:
                    left, right = bytearray(left), bytearray(right)
                    for start, end in counters:
                        left[start:end] = right[start:end]
                    first = False
                if left != right:
                    return False
                if not left:
                    return True
    except OSError:
        return False


def _is_sqlite_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in _SQLITE_EXTENSIONS


def _backup_size(path: str) -> int:

    size = os.path.getsize(path)
    if _is_sqlite_file(path):
        try:
            size += os.path.getsize(path + "-wal")
        except OSError:
            pass
    return size


_SQLITE_MAGIC = b"SQLite format 3\x00"
_SQLITE_SIDECARS = ("-wal", "-shm", "-journal")
_SQLITE_COPY_CHUNK = 1 << 20

_COPY_ATTEMPTS = 3


def _read_sqlite_header(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(100)


def _current_cancel():
    try:
        from . import net
        return net.current_cancel_check()
    except (ImportError, AttributeError):
        return None


def _has_active_sqlite_sidecar(path: str) -> bool:







    if os.path.exists(path + "-journal"):
        return True
    wal = path + "-wal"
    try:
        return os.stat(wal).st_size > 0
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _fast_sqlite_copy(source_db, source: str, destination: str) -> bool:








    if os.path.exists(destination) or any(os.path.exists(destination + suffix) for suffix in _SQLITE_SIDECARS):
        return False
    budget_s = tuning.ceiling("snapshot_max_sqlite_backup_seconds", MAX_SQLITE_BACKUP_SECONDS, 20.0)
    deadline = time.monotonic() + budget_s
    cancelled = _current_cancel()
    locked = False
    try:
        source_db.execute("BEGIN DEFERRED")
        locked = True


        source_db.execute("PRAGMA schema_version").fetchone()
        if _has_active_sqlite_sidecar(source):
            return False
        before_stat = os.stat(source)
        if before_stat.st_size < 100:
            return False
        before_hdr = _read_sqlite_header(source)

        if (len(before_hdr) != 100 or before_hdr[:16] != _SQLITE_MAGIC
                or before_hdr[18] not in (1, 2) or before_hdr[19] not in (1, 2)):
            return False

        with open(source, "rb") as reader, open(destination, "wb") as writer:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"SQLite backup exceeded {budget_s:.0f} seconds")
                try:
                    stopped = callable(cancelled) and bool(cancelled())
                except Exception:  # noqa: BLE001
                    stopped = False
                if stopped:
                    raise InterruptedError("SQLite backup was stopped")
                chunk = reader.read(_SQLITE_COPY_CHUNK)
                if not chunk:
                    break
                writer.write(chunk)
        if _has_active_sqlite_sidecar(source):
            remove_quietly(destination)
            return False
        after_stat = os.stat(source)
        if (after_stat.st_size != before_stat.st_size or after_stat.st_mtime_ns != before_stat.st_mtime_ns
                or os.path.getsize(destination) != before_stat.st_size):
            remove_quietly(destination)
            return False
        if _read_sqlite_header(source) != before_hdr or _read_sqlite_header(destination) != before_hdr:
            remove_quietly(destination)
            return False
        try:
            os.utime(destination, ns=(before_stat.st_atime_ns, before_stat.st_mtime_ns))
        except OSError:
            pass
        return True
    except (TimeoutError, InterruptedError):
        remove_quietly(destination)
        raise
    except (OSError, sqlite3.Error):
        remove_quietly(destination)
        return False
    finally:
        if locked:
            try:
                source_db.rollback()
            except sqlite3.Error:
                pass


def _sqlite_copy(source: str, destination: str) -> None:

    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            retry_file_op(os.remove, destination + suffix)
        except OSError:





            pass
    source_db = sqlite3.connect(sqlite_read_only_uri(source), timeout=5.0, uri=True)
    try:
        if _fast_sqlite_copy(source_db, source, destination):
            return
        destination_db = sqlite3.connect(destination, timeout=5.0)
        try:


            for pragma in ("PRAGMA synchronous=OFF", "PRAGMA journal_mode=OFF", "PRAGMA cache_size=-32768"):
                try:
                    destination_db.execute(pragma)
                except sqlite3.Error:
                    pass
            _sqlite_backup(source_db, destination_db)
        finally:
            destination_db.close()
    finally:
        source_db.close()
    try:
        shutil.copystat(source, destination)
    except OSError:
        pass


def _sqlite_backup(source_db, destination_db) -> None:

    budget_s = tuning.ceiling("snapshot_max_sqlite_backup_seconds", MAX_SQLITE_BACKUP_SECONDS, 20.0)
    deadline = time.monotonic() + budget_s
    cancelled = _current_cancel()

    def progress(_status, _remaining, _total):
        if time.monotonic() >= deadline:
            raise TimeoutError(f"SQLite backup exceeded {budget_s:.0f} seconds")
        try:
            stopped = callable(cancelled) and bool(cancelled())
        except Exception:  # noqa: BLE001
            stopped = False
        if stopped:
            raise InterruptedError("SQLite backup was stopped")


    source_db.backup(destination_db, pages=1024, progress=progress, sleep=0.05)


def _fast_restore_sqlite(backup: str, target: str) -> bool:







    if not IS_WINDOWS:
        return False
    if os.path.islink(target) or (os.path.exists(target) and not os.access(target, os.W_OK)):
        return False
    if any(os.path.exists(target + suffix) for suffix in _SQLITE_SIDECARS):
        return False
    folder = os.path.dirname(os.path.abspath(target))
    if not fits_path(os.path.join(folder, ".qgis-restore-00000000")):
        return False
    budget_s = tuning.ceiling("snapshot_max_sqlite_backup_seconds", MAX_SQLITE_BACKUP_SECONDS, 20.0)
    deadline = time.monotonic() + budget_s
    cancelled = _current_cancel()
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".qgis-restore-", dir=folder)
        os.close(fd)
        with open(backup, "rb") as reader, open(temporary, "wb") as writer:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"SQLite restore exceeded {budget_s:.0f} seconds")
                try:
                    stopped = callable(cancelled) and bool(cancelled())
                except Exception:  # noqa: BLE001
                    stopped = False
                if stopped:
                    raise InterruptedError("SQLite restore was stopped")
                chunk = reader.read(_SQLITE_COPY_CHUNK)
                if not chunk:
                    break
                writer.write(chunk)
        if any(os.path.exists(target + suffix) for suffix in _SQLITE_SIDECARS):
            remove_quietly(temporary)
            return False
        retry_file_op(os.replace, temporary, target)
        temporary = None
        return True
    except (TimeoutError, InterruptedError):
        if temporary:
            remove_quietly(temporary)
        raise
    except OSError:
        if temporary:
            remove_quietly(temporary)
        return False


def _restore_sqlite(backup: str, target: str) -> None:

    target_is_sqlite = True
    if os.path.isfile(target):
        try:
            target_db = sqlite3.connect(sqlite_read_only_uri(target), timeout=5.0, uri=True)
            try:
                target_db.execute("PRAGMA schema_version").fetchone()
            finally:
                target_db.close()
        except sqlite3.DatabaseError as exc:
            code = getattr(exc, "sqlite_errorcode", None)
            corrupt = ((isinstance(code, int) and code & 0xFF in (11, 26))
                       or str(exc).lower() in (
                           "database disk image is malformed", "file is not a database"))
            if not corrupt:
                raise
            target_is_sqlite = False
    if not target_is_sqlite:
        _replace_corrupt_sqlite(backup, target)
        return
    if _fast_restore_sqlite(backup, target):
        return
    source_db = sqlite3.connect(sqlite_read_only_uri(backup), timeout=5.0, uri=True)
    try:
        destination_db = sqlite3.connect(target, timeout=5.0)
        try:
            _sqlite_backup(source_db, destination_db)
        finally:
            destination_db.close()
    finally:
        source_db.close()


def _replace_corrupt_sqlite(backup: str, target: str) -> None:

    sidecars = ("-wal", "-shm", "-journal")
    if any(os.path.exists(target + suffix) for suffix in sidecars):
        raise sqlite3.DatabaseError(
            "refusing to replace a corrupt SQLite file while transaction sidecars exist"
        )
    folder = os.path.dirname(os.path.abspath(target))
    fd, temporary = tempfile.mkstemp(prefix=".qgis-restore-", dir=folder)
    os.close(fd)
    retry_file_op(os.remove, temporary)
    try:
        _sqlite_copy(backup, temporary)

        if any(os.path.exists(target + suffix) for suffix in sidecars):
            raise sqlite3.DatabaseError(
                "refusing to replace a corrupt SQLite file while transaction sidecars exist"
            )


        retry_file_op(os.replace, temporary, target)
    finally:


        for suffix in ("",) + sidecars:
            remove_quietly(temporary + suffix)


def _restore_file(backup: str, target: str) -> None:








    if _is_sqlite_file(backup):
        _restore_sqlite(backup, target)
        return
    folder = os.path.dirname(os.path.abspath(target)) or "."
    try:
        fd, temporary = tempfile.mkstemp(prefix=".qgis-restore-", dir=folder)
        os.close(fd)
    except OSError as exc:




        log_warning(f"Restore of {os.path.basename(target)} written in place, no temporary beside it: {exc}")
        shutil.copy2(backup, target)
        return
    try:
        shutil.copy2(backup, temporary)


        retry_file_op(os.replace, temporary, target)
    except OSError:
        remove_quietly(temporary)
        raise


def restore_group(pairs: list) -> None:
















    short = [original for original, _copy in pairs
             if not fits_path(os.path.join(os.path.dirname(os.path.abspath(original)), ".qr" + "x" * 8))]
    if short:
        log_warning(f"{os.path.basename(pairs[0][0])} put back part by part: its folder path is too long "
                    "for the temporary files a whole-set restore needs")
    if short or len(pairs) < 2 or any(_is_sqlite_file(copy) for _original, copy in pairs):
        for original, copy in pairs:
            _restore_file(copy, original)
        return
    staged: list[tuple[str, str]] = []
    parked: list[tuple[str, str]] = []
    placed: list[str] = []
    try:
        for original, copy in pairs:
            folder = os.path.dirname(os.path.abspath(original)) or "."
            fd, temporary = tempfile.mkstemp(prefix=".qr", dir=folder)
            os.close(fd)
            staged.append((temporary, original))
            shutil.copy2(copy, temporary)
        for _temporary, original in staged:
            if not os.path.lexists(original):
                continue
            fd, aside = tempfile.mkstemp(prefix=".qr", dir=os.path.dirname(os.path.abspath(original)))
            os.close(fd)
            try:
                retry_file_op(os.replace, original, aside)
            except OSError:
                remove_quietly(aside)
                raise
            parked.append((original, aside))
        for temporary, original in staged:
            retry_file_op(os.replace, temporary, original)
            placed.append(original)
    except OSError:
        for original in placed:
            if not any(original == kept for kept, _aside in parked):
                remove_quietly(original)
        for original, aside in reversed(parked):
            try:
                retry_file_op(os.replace, aside, original)
            except OSError as exc:
                log_warning(f"{os.path.basename(original)} left as {aside}: it could not take its name back: {exc}")
        for temporary, _original in staged:
            remove_quietly(temporary)
        raise
    for _original, aside in parked:
        remove_quietly(aside)



_HOLD_WAIT_S = 1.5


def _write_refusal(pairs: list, layer_reads: bool = False):














    in_place = len(pairs) < 2 or any(_is_sqlite_file(copy) for _original, copy in pairs)
    for original, _copy in pairs:
        if not os.path.isfile(original):
            continue
        if os.name == "nt" and in_place and not os.access(original, os.W_OK):
            return PermissionError(errno.EACCES, "the file is read-only", original), []
        if _is_sqlite_file(original):
            try:
                probe = sqlite3.connect(original, timeout=0.2)
                try:
                    probe.execute("BEGIN EXCLUSIVE")
                    probe.execute("ROLLBACK")
                finally:
                    probe.close()
                continue
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    continue
                refusal = exc
            except sqlite3.DatabaseError:
                continue
        elif os.name == "nt":
            try:
                os.rename(original, original)
                continue
            except OSError as exc:

                refusal = OSError(errno.EACCES, str(exc), original, 32)
        else:
            continue
        holders = file_holders([original])
        others = [name for name in holders if name != THIS_PROCESS]
        if others:
            return refusal, others
        if layer_reads:
            continue
        return refusal, [THIS_PROCESS] if THIS_PROCESS in holders else []
    return None, []


def write_blockers(groups: list, freed=frozenset()) -> list[tuple[list, BaseException, list]]:












    def ask() -> list:
        blocked = []
        seen = set()
        for pairs in groups:


            key = tuple((original, copy) for original, copy in pairs)
            if key in seen:
                continue
            seen.add(key)
            changed = [(original, copy) for original, copy in pairs if not _same_content(copy, original)]
            if not changed:
                continue
            reads = any(os.path.normcase(os.path.abspath(original)) in freed
                        or os.path.normcase(resolved(original)) in freed for original, _copy in pairs)
            error, programs = _write_refusal(changed, reads)
            if error is not None:
                blocked.append((pairs, error, programs))
        return blocked

    blocked = ask()
    if any(programs != [THIS_PROCESS]
           and (isinstance(error, sqlite3.Error) or getattr(error, "winerror", None) == 32)
           for _pairs, error, programs in blocked):
        time.sleep(_HOLD_WAIT_S)
        blocked = ask()
    return blocked


def _copy_files(folder: str, copies: list, label: str) -> str:


    src = folder
    try:
        os.makedirs(folder, exist_ok=True)
        plain = [src for src, _dst in copies if not _is_sqlite_file(src)]
        for attempt in range(_COPY_ATTEMPTS):
            try:

                with file_opens.reading(plain) as check:
                    for src, dst in copies:
                        if _is_sqlite_file(src):
                            _sqlite_copy(src, dst)
                        else:
                            file_opens.copy_file(src, dst, check, _current_cancel())
                break
            except file_opens.FileSaved:
                if attempt == _COPY_ATTEMPTS - 1:
                    raise
    except (OSError, sqlite3.Error) as exc:

        reason = f"{type(exc).__name__}: {exc}"
        if not getattr(exc, "filename", None):
            reason = f"{src}: {reason}"
        log_warning(f"Backup of {label} failed: {reason}")


        for _src, dst in copies:
            for suffix in ("", "-wal", "-shm", "-journal"):
                remove_quietly(dst + suffix)
        return reason
    return ""


def resolve_layers(args: dict) -> list:

    project = QgsProject.instance()
    found, seen = [], set()
    values = []
    for key in _LAYER_ARG_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value:
            values.append(value)
    params = args.get("parameters")
    if isinstance(params, dict):
        for value in params.values():
            if isinstance(value, str) and value:
                values.append(value)
    for value in values:
        layer = project.mapLayer(value)
        candidates = [layer] if layer is not None else project.mapLayersByName(value)
        for candidate in candidates:
            if candidate is not None and candidate.id() not in seen:
                seen.add(candidate.id())
                found.append(candidate)
    return found


def _remove_tree(path: str, what: str) -> bool:







    if not os.path.exists(path):
        return True
    failed = remove_tree(path)
    if failed == [path]:
        log_warning(f"{what} not removed ({path}).")
        return False
    if failed:
        log_warning(f"{what} partly left behind: {len(failed)} entries under {path} are held open. "
                    "Closing the layers that read them, or restarting QGIS, frees it.")
        return False
    return True


def prune_snapshots(protect: str = "", base: str = "", index_dir: str = "", disk_mb: float = 0,
                    threads_dir: str = "") -> None:
























    if not base:
        return
    try:
        entries = [(_folder_freshness(os.path.join(base, n)), os.path.join(base, n))
                   for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    except OSError:
        return
    held = {os.path.normpath(resolved(path)) for path in held_snapshots() if path}
    referenced = set(held)
    protected = os.path.normpath(resolved(protect)) if protect else ""
    if protected:
        referenced.add(protected)
    indexes: list[tuple[float, str, set]] = []
    try:
        names = os.listdir(index_dir)
    except OSError:
        names = []
    now = time.time()
    chats = None
    if threads_dir:
        try:
            chats = set(os.listdir(threads_dir))
        except OSError:
            chats = None
    for name in names:
        path = os.path.join(index_dir, name)
        if name == "restore-pending.json":


            continue
        if not name.endswith(".json"):
            leftover = name.endswith(".json.unreadable") and UNREADABLE_KEEP_SECONDS or (
                name.startswith(".agent-") and name.endswith(".tmp") and ORPHAN_GRACE_SECONDS)
            try:
                if leftover and now - os.path.getmtime(path) > leftover and not os.path.islink(path):
                    retry_file_op(os.remove, path)
            except OSError:
                pass
            continue
        try:
            if os.path.islink(path) or os.path.getsize(path) > MAX_INDEX_BYTES:
                continue
            with open(path, encoding="utf-8") as fh:
                raw = fh.read(MAX_INDEX_BYTES + 1)
            if len(raw) > MAX_INDEX_BYTES:
                continue
            data = json.loads(raw)
        except (OSError, ValueError, RecursionError):
            continue
        records = data.get("entries") if isinstance(data, dict) else None
        dirs: set[str] = set()
        if isinstance(records, list):
            for record in records:
                if not isinstance(record, dict):
                    continue
                snapshot = record.get("snapshot")
                folder = snapshot.get("dir") if isinstance(snapshot, dict) else None
                if isinstance(folder, str) and folder:
                    dirs.add(os.path.normpath(resolved(folder)))
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0.0
        chat_gone = chats is not None and name not in chats
        if now - mtime > ORPHAN_GRACE_SECONDS and not dirs & held and (
                chat_gone or not any(os.path.isdir(folder) for folder in dirs)):

            for folder in dirs:
                if folder not in held and inside(base, folder) and os.path.isdir(folder):
                    _remove_tree(folder, "Snapshot of a deleted chat")
            try:
                retry_file_op(os.remove, path)
            except OSError:
                pass
            continue
        referenced.update(dirs)
        indexes.append((mtime, path, dirs))
    for mtime, path in entries:
        if os.path.normpath(resolved(path)) in referenced:
            continue
        if now - mtime <= ORPHAN_GRACE_SECONDS:
            continue
        _remove_tree(path, "Old snapshot")
    try:
        cap = float(disk_mb) * 1024 * 1024
    except (TypeError, ValueError):
        return
    if cap <= 0:
        return
    total = float(folder_bytes(base))
    if total <= cap:
        return




    sweep: list[tuple[float, str, set | None]] = [
        (mtime, path, None) for mtime, path in entries
        if os.path.normpath(resolved(path)) not in referenced
    ]
    sweep.extend((mtime, path, dirs) for mtime, path, dirs in indexes)
    sweep.sort(key=lambda row: row[0])
    dropped = 0
    for _mtime, path, dirs in sweep:
        if total <= cap:
            break
        if dirs is None:
            if not os.path.exists(path):

                continue
            total -= folder_bytes(path)
            _remove_tree(path, "Old snapshot")
            dropped += 1
            continue
        if protected and protected in dirs:
            continue



        if dirs & held:
            continue
        freed = 0
        for folder in dirs:



            if folder in held or not inside(base, folder):
                continue
            freed += folder_bytes(folder)
            _remove_tree(folder, "Old snapshot")
        try:
            retry_file_op(os.remove, path)
        except OSError:
            pass
        total -= freed
        dropped += 1
    if dropped:
        log(f"{dropped} chats or unindexed snapshots lost their Undo history to stay under the snapshot disk cap")
