# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



























from __future__ import annotations

import contextlib
import json
import os
import time
import uuid

from qgis.core import QgsProject

from . import limits
from .crash_note import pid_alive
from .host_platform import remove_quietly, resolved, retry_file_op
from .logger import log_warning
from .numbers import as_float, as_int
from .project_identity import open_project_file, writing_copy
from .snapshot import (
    MAX_HASH_FILE_BYTES,
    MAX_INDEX_BYTES,
    REASON_MEMORY_LOST,
    RunSnapshot,
    checkpoints_dir,
    diff_changed,
    folder_bytes,
    hold_snapshot,
    release_snapshot,
    snapshots_dir,
)
from .snapshot_features import _jobs
from .snapshot_style import cached_style_digest
from .writeback import write_atomic


PROMPT_CHARS = 120



IN_MEMORY_SNAPSHOTS = 2


def _opening(text: str) -> str:

    words = str(text or "").split()
    if not words:
        return ""
    opening = " ".join(words)
    if len(opening) <= PROMPT_CHARS:
        return opening
    return opening[:PROMPT_CHARS].rstrip() + "\u2026"


def _count(value) -> int:

    return as_int(value or 0, 0)







_SESSION_PROPERTY = "terralabCheckpointProject"


def _memory_project(renew: bool = False) -> str:

    try:
        project = QgsProject.instance()
        value = project.property(_SESSION_PROPERTY)
        if renew or not value:
            value = uuid.uuid4().hex
            project.setProperty(_SESSION_PROPERTY, value)
        return str(value or "")
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Project id not read: {exc}")
        return ""





_RESOLVED: dict[str, tuple[str, float]] = {}
_RESOLVED_FOR_S = 5.0


def _resolved(path: str) -> str:







    now = time.monotonic()
    known = _RESOLVED.get(path)
    if known is not None and now - known[1] < _RESOLVED_FOR_S:
        return known[0]
    if len(_RESOLVED) >= 256:
        _RESOLVED.clear()
    value = os.path.normcase(resolved(path))
    _RESOLVED[path] = (value, now)
    return value


def _same_file(a: str, b: str) -> bool:

    if not a or not b:
        return False
    return _resolved(a) == _resolved(b)


def _in_snapshots(path: str) -> bool:






    try:
        root = os.path.normcase(os.path.realpath(snapshots_dir()))
        target = os.path.normcase(os.path.realpath(path))
    except OSError:
        return True
    if os.path.splitdrive(root)[0] != os.path.splitdrive(target)[0]:
        return False
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:
        return False


KIND_BEFORE = "before"
KIND_AFTER = "after"
KIND_EDITS = "edits"



NOT_BACKED_TOO_LARGE = "too_large"
NOT_BACKED_NOT_A_FILE = "not_a_file"
NOT_BACKED_COPY_FAILED = "copy_failed"
NOT_BACKED_UNKNOWN = "unknown"


NOT_BACKED_MEMORY_LOST = REASON_MEMORY_LOST


NOT_BACKED_NO_BACKUP = "no_backup"
NOT_BACKED_NEW_FILE = "new_file"
NOT_BACKED_OTHER_PROJECT = "other_project"
NOT_BACKED_OLD_PROJECT_FILE = "old_project_file"


NOT_PUT_BACK = "not_put_back"


def _clean_log(value) -> list:

    from .journal import MAX_FIELDS, MAX_ITEMS, MAX_TEXT

    cap = max(1, int(limits.current("CHECKPOINT_LOG_CALLS")))
    calls = []
    for call in value[:cap] if isinstance(value, list) else []:
        if not isinstance(call, dict):
            continue
        layers = []
        for item in (call.get("layers") if isinstance(call.get("layers"), list) else [])[:MAX_ITEMS]:
            if not isinstance(item, dict):
                continue
            clean = {key: str(item.get(key) or "")[:MAX_TEXT] for key in ("id", "name", "what", "provider")}
            clean["path"] = str(item.get("path") or "")
            for key in ("before", "after"):
                if isinstance(item.get(key), int) and not isinstance(item.get(key), bool):
                    clean[key] = item[key]
            if isinstance(item.get("fields"), list):
                clean["fields"] = [str(name)[:MAX_TEXT] for name in item["fields"][:MAX_FIELDS]]
            for key in ("file_changed", "backup"):
                if key in item:
                    clean[key] = bool(item[key])
            layers.append(clean)
        files = [{"path": str(item["path"]), "existed": bool(item.get("existed")), "backup": bool(item.get("backup"))}
                 for item in (call.get("files") if isinstance(call.get("files"), list) else [])[:MAX_ITEMS]
                 if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]]
        calls.append({"tool": str(call.get("tool") or "")[:MAX_TEXT], "ok": bool(call.get("ok", True)),
                      "at": _count(call.get("at")), "project_file": str(call.get("project_file") or ""),
                      "layers": layers, "files": files})
    return calls




_SESSION_TOOLS = frozenset({"qgis_edit_begin", "qgis_edit_rollback", "qgis_edit_restore_aids"})


def _layer_put_back(snapshot, item: dict, same_project: bool, tool: str = "") -> tuple[bool, str]:

    if not same_project:
        return False, NOT_BACKED_OTHER_PROJECT
    if tool in _SESSION_TOOLS and item.get("what") == "changed":
        return True, ""
    what, lid = item.get("what"), str(item.get("id") or "")
    if item.get("provider") == "memory":
        reason = (getattr(snapshot, "unbacked_reasons", None) or {}).get(lid) if what != "added" else ""
        return (False, reason) if reason else (True, "")
    if what in ("added", "removed"):
        return True, ""
    if item.get("path"):
        if not item.get("file_changed") or item.get("backup"):
            return True, ""
        reason = _unbacked_reason((getattr(snapshot, "layers", None) or {}).get(lid), lid) \
            if lid in (getattr(snapshot, "unbacked", None) or {}) else NOT_BACKED_NO_BACKUP
        return False, NOT_BACKED_NO_BACKUP if reason == NOT_BACKED_UNKNOWN else reason
    if what in ("features", "fields"):
        return False, NOT_BACKED_NOT_A_FILE
    return True, ""


def _log_rows(before) -> list[dict]:

    snapshot = before.snapshot
    captured_in = str(getattr(snapshot, "original_file", "") or "")
    files = [name for name in [*(before.project_files or []), before.project_file, captured_in] if name]

    kept = before.file_to_keep() or captured_in
    rows: list[dict] = []
    for call in before.log:
        called_in = call.get("project_file") or ""
        same = (not called_in and not captured_in) or any(_same_file(called_in, name) for name in files)
        for item in call.get("layers") or []:
            restored, reason = _layer_put_back(snapshot, item, same, str(call.get("tool") or ""))
            row = {"tool": call.get("tool", ""), "what": item.get("what", ""), "layer": item.get("name", ""),
                   "restored": restored, "reason": reason}
            row.update({key: item[key] for key in ("before", "after", "fields") if key in item})
            rows.append(row)
        for item in call.get("files") or []:
            path = str(item.get("path") or "")
            if not same:
                restored, reason = False, NOT_BACKED_OTHER_PROJECT
            elif any(_same_file(path, name) for name in files):


                restored, reason = (True, "") if _same_file(path, kept) else (False, NOT_BACKED_OLD_PROJECT_FILE)
            elif item.get("backup"):
                restored, reason = True, ""
            else:
                restored, reason = False, NOT_BACKED_NO_BACKUP if item.get("existed") else NOT_BACKED_NEW_FILE
            rows.append({"tool": call.get("tool", ""), "what": "file", "file": item.get("path", ""),
                         "restored": restored, "reason": reason})
    return rows


def _unbacked_reason(record, layer_id: str) -> str:








    if str(layer_id).startswith("copy:"):
        return NOT_BACKED_COPY_FAILED
    if not isinstance(record, dict):
        return NOT_BACKED_UNKNOWN
    path = str(record.get("path") or "")
    if not path:
        return NOT_BACKED_NOT_A_FILE
    size = record.get("size")
    if size is None:

        try:
            size = os.path.getsize(path)
        except OSError:
            return NOT_BACKED_UNKNOWN
    try:
        too_large = int(size) > MAX_HASH_FILE_BYTES
    except (TypeError, ValueError):
        return NOT_BACKED_UNKNOWN
    return NOT_BACKED_TOO_LARGE if too_large else NOT_BACKED_UNKNOWN


_SAME_KEYS = ("name", "source", "crs", "feature_count", "style", "subset", "stamp")


def _same_state(older, newer) -> bool:








    a, b = getattr(older, "snapshot", None), getattr(newer, "snapshot", None)
    if a is None or b is None or not getattr(a, "captured", False) or not getattr(b, "captured", False):
        return False
    if (a.layer_ids or set(a.layers)) != (b.layer_ids or set(b.layers)) or set(a.layers) != set(b.layers):
        return False
    if (a.project_state or {}) != (b.project_state or {}):
        return False
    for lid, record in a.layers.items():
        other = b.layers.get(lid) or {}
        if not isinstance(record, dict):
            return False




        light = bool(record.get("light") or other.get("light"))
        if light:




            mark = record.get("style_mark")
            if not (mark and mark == other.get("style_mark")) and (
                    record.get("style") is None or record.get("style") != other.get("style")):
                return False
        for key in _SAME_KEYS:
            if light and key in ("stamp", "style"):
                continue
            left, right = record.get(key), other.get(key)
            if key == "stamp":
                left, right = tuple(left or ()), tuple(right or ())
            if left != right:
                return False
    return True


def _run_changes(before, after) -> list[dict]:











    a, b = getattr(before, "snapshot", None), getattr(after, "snapshot", None)
    if a is None or b is None:
        return []
    then = getattr(a, "layers", None) or {}
    now = getattr(b, "layers", None) or {}
    known_then = set(getattr(a, "layer_ids", None) or then)
    known_now = set(getattr(b, "layer_ids", None) or now)
    items: dict[str, dict] = {}

    def item(lid: str, name: str) -> dict:
        return items.setdefault(lid, {"layer": name, "layer_id": lid, "what": [], "delta": None})

    for lid in [*now, *[lid for lid in known_now if lid not in now]]:
        if lid not in known_then:
            item(lid, str((now.get(lid) or {}).get("name") or lid))["what"] = ["added"]
    for lid in [*then, *[lid for lid in known_then if lid not in then]]:
        if lid not in known_now:
            item(lid, str((then.get(lid) or {}).get("name") or lid))["what"] = ["removed"]
    for lid in then.keys() & now.keys():
        old, new = then[lid] or {}, now[lid] or {}
        if not isinstance(old, dict) or not isinstance(new, dict):
            continue
        aspects = []
        if isinstance(old.get("feature_count"), int) and isinstance(new.get("feature_count"), int) \
                and old["feature_count"] != new["feature_count"]:
            aspects.append("features")
        full = not (old.get("light") or new.get("light"))
        if full and old.get("style") and new.get("style") and old["style"] != new["style"]:
            aspects.append("style")
        if old.get("name") != new.get("name"):
            aspects.append("renamed")
        if aspects:
            entry = item(lid, str(new.get("name") or lid))
            entry["what"] = aspects
            if "features" in aspects:
                entry["delta"] = new["feature_count"] - old["feature_count"]


    for call in getattr(before, "log", None) or []:
        for logged in call.get("layers") or []:
            lid, what = str(logged.get("id") or ""), logged.get("what")
            if not lid or lid in items and items[lid]["what"] in (["added"], ["removed"]):
                continue
            if what in ("added", "removed"):
                if lid not in known_then and what == "added" or lid not in known_now and what == "removed":
                    item(lid, str(logged.get("name") or lid))["what"] = [what]
                continue
            entry = item(lid, str((now.get(lid) or {}).get("name") or logged.get("name") or lid))
            if what == "features" and "features" not in entry["what"]:
                old_n, new_n = logged.get("before"), logged.get("after")
                if isinstance(old_n, int) and isinstance(new_n, int) and old_n != new_n:
                    entry["what"].append("features")
                    entry["delta"] = (entry["delta"] or 0) + new_n - old_n
                elif "data" not in entry["what"]:
                    entry["what"].append("data")
            elif logged.get("file_changed") and "data" not in entry["what"] and "features" not in entry["what"]:
                entry["what"].append("data")
            elif not entry["what"]:


                entry["what"].append("changed")
    rows = [entry for entry in items.values() if entry["what"]]
    state_then = getattr(a, "project_state", None) or {}
    state_now = getattr(b, "project_state", None) or {}
    if state_then.get("crs") and state_now.get("crs") and state_then["crs"] != state_now["crs"]:
        rows.append({"layer": "", "what": ["crs"], "delta": None})
    if "layouts" in state_then and "layouts" in state_now and state_then["layouts"] != state_now["layouts"]:
        rows.append({"layer": "", "what": ["layouts"], "delta": None})
    return rows


def _light_styles(snapshot) -> None:








    for lid, record in (getattr(snapshot, "layers", None) or {}).items():
        if isinstance(record, dict) and record.get("light") and record.get("style") is None:
            record["style"] = cached_style_digest(lid)


def _mark_gaps(entries: list, kept_ids: set) -> None:

    for before, entry in zip(entries, entries[1:]):
        if entry.id in kept_ids and before.id not in kept_ids:
            entry.gap_before = True


class Checkpoint:
    __slots__ = ("id", "kind", "run_id", "run_index", "thread_id", "snapshot",
                 "changed_layers", "layers", "created_at", "prompt",
                 "project_file", "project_files", "project_generation", "project_memory", "log", "twin",
                 "twin_of", "gap_before")

    def __init__(self, kind: str, run_id: str, run_index: int, thread_id: str,
                 snapshot: RunSnapshot, changed_layers: int = 0, layers: list | None = None,
                 prompt: str = ""):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.run_id = run_id
        self.run_index = int(run_index)
        self.thread_id = thread_id
        self.snapshot = snapshot
        self.changed_layers = int(changed_layers or 0)
        self.layers = list(layers or [])


        self.prompt = _opening(prompt)
        self.created_at = time.time()
        self.project_file = str(getattr(snapshot, "original_file", "") or "")
        self.project_files = [self.project_file] if self.project_file else []
        self.project_generation = 0
        self.project_memory = ""
        self.log: list = []



        self.twin = False


        self.twin_of = ""


        self.gap_before = False

    @property
    def available(self) -> bool:

        snapshot = self.snapshot
        return bool(snapshot is not None and snapshot.captured and snapshot.has_copy)

    @property
    def not_restored(self) -> list:









        snapshot = self.snapshot
        names = getattr(snapshot, "unbacked", None) if snapshot is not None else None
        if not names:
            return []

        touched = {str(item.get("id") or "") for call in self.log or () for item in call.get("layers") or ()}
        if self.kind == KIND_BEFORE and self.log:
            names = {lid: name for lid, name in names.items()
                     if lid in touched or str(lid).startswith("copy:")}
        records = getattr(snapshot, "layers", None) or {}


        reasons = getattr(snapshot, "unbacked_reasons", None) or {}
        items = [{"name": str(name), "reason": reasons.get(lid) or _unbacked_reason(records.get(lid), lid)}
                 for lid, name in names.items() if name]
        return sorted(items, key=lambda item: item["name"])

    def file_to_keep(self) -> str | None:








        open_file = open_project_file()
        if open_file and any(_same_file(name, open_file) for name in (self.project_files or [self.project_file])):
            return open_file
        return None

    @property
    def project_name(self) -> str:

        return os.path.splitext(os.path.basename(self.project_file))[0] if self.project_file else ""

    def describe(self, current: bool, start: bool = False, other_project: bool = False) -> dict:





        unbacked = self.not_restored
        return {"id": self.id, "kind": self.kind, "run_id": self.run_id, "run_index": self.run_index,
                "changed_layers": self.changed_layers, "layers": list(self.layers),
                "prompt": self.prompt,
                "available": self.available, "current": bool(current),



                "created_at": float(self.created_at or 0.0), "start": bool(start),
                "data_restored": not unbacked, "not_backed_up": unbacked,
                "project": self.project_name, "other_project": bool(other_project)}

    def to_record(self) -> dict:

        return {"id": self.id, "kind": self.kind, "run_id": self.run_id,
                "run_index": self.run_index, "changed_layers": self.changed_layers,
                "layers": list(self.layers), "prompt": self.prompt,
                "created_at": self.created_at, "project_file": self.project_file,
                "project_files": list(self.project_files), "project_memory": self.project_memory,
                "log": self.log, "twin": bool(self.twin), "twin_of": self.twin_of,
                "gap_before": bool(self.gap_before),
                "snapshot": self.snapshot.to_record() if self.snapshot is not None else None}

    @classmethod
    def from_record(cls, record, thread_id: str) -> Checkpoint | None:

        if not isinstance(record, dict):
            return None
        kind = record.get("kind")
        if kind not in (KIND_BEFORE, KIND_AFTER, KIND_EDITS):
            return None
        checkpoint_id = record.get("id")
        if not isinstance(checkpoint_id, str) or not checkpoint_id:
            return None
        snapshot = RunSnapshot.from_record(record.get("snapshot"))
        if snapshot is None:
            return None
        run_id = record.get("run_id")
        layers = record.get("layers")
        if not isinstance(layers, list):
            layers = []
        entry = cls(kind, run_id if isinstance(run_id, str) else "", _count(record.get("run_index")),
                    thread_id, snapshot, _count(record.get("changed_layers")), layers, "")
        entry.id = checkpoint_id
        prompt = record.get("prompt")

        entry.prompt = prompt if isinstance(prompt, str) else ""
        entry.created_at = as_float(record.get("created_at") or 0.0, 0.0)
        project_file = record.get("project_file")
        entry.project_file = project_file if isinstance(project_file, str) else ""
        files = record.get("project_files")
        entry.project_files = ([name for name in files if isinstance(name, str)]
                               if isinstance(files, list)
                               else ([entry.project_file] if entry.project_file else []))



        entry.project_generation = None
        memory = record.get("project_memory")
        entry.project_memory = memory if isinstance(memory, str) else ""
        entry.log = _clean_log(record.get("log"))
        entry.twin = record.get("twin") is True
        twin_of = record.get("twin_of")
        entry.twin_of = twin_of if isinstance(twin_of, str) else ""
        entry.gap_before = record.get("gap_before") is True
        return entry


def _drop_copied_features(snapshot: RunSnapshot) -> None:

    features = snapshot.memory_features
    for lid in [lid for lid in features if lid in snapshot.memory_files]:
        features.pop(lid, None)


class CheckpointHistory:


    def __init__(self, folder: str = ""):
        self._entries: dict[str, list[Checkpoint]] = {}
        self._current: dict[str, str] = {}
        self._run_index: dict[str, int] = {}



        self._folder = folder
        self._loaded: set[str] = set()



        self._unread: set[str] = set()


        self._folders: dict[str, str] = {}


        self._undone_runs: dict[str, list[str]] = {}


        self._generation = 0







        self._lineage: list[str] = []
        self._remember(open_project_file())
        self._restore_running = False
        self._restore_noted = False
        self._trims_after_restore: dict[str, str] = {}
        self._held_in_memory: list[RunSnapshot] = []


    def _index_path(self, thread_id: str) -> str:

        if (not isinstance(thread_id, str) or not thread_id or len(thread_id) > 160
                or not all(c.isascii() and (c.isalnum() or c in "-_") for c in thread_id)):
            return ""
        try:
            folder = self._folders.setdefault(thread_id, self._folder or checkpoints_dir())
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Checkpoint folder not read: {exc}")
            return ""
        return os.path.join(folder, thread_id + ".json")

    def _ensure(self, thread_id: str) -> None:

        if thread_id in self._loaded:
            return
        self._loaded.add(thread_id)
        path = self._index_path(thread_id)
        if not path:
            return
        try:
            if os.path.islink(path):
                log_warning(f"Checkpoint history not read ({path}): it is a symlink")
                return
            if not os.path.isfile(path):
                if os.path.lexists(path):
                    log_warning(f"Checkpoint history not read ({path}): it is not a regular file")
                return
            size = os.path.getsize(path)
            if size > MAX_INDEX_BYTES:
                log_warning(f"Checkpoint history not read ({path}): {size} bytes is past the "
                            f"{MAX_INDEX_BYTES}-byte cap, so it is left as it is")
                self._unread.add(thread_id)
                return
            with open(path, encoding="utf-8") as fh:
                raw = fh.read(MAX_INDEX_BYTES + 1)
            if len(raw) > MAX_INDEX_BYTES:
                log_warning(f"Checkpoint history not read ({path}): past the "
                            f"{MAX_INDEX_BYTES}-byte cap, so it is left as it is")
                self._unread.add(thread_id)
                return
            data = json.loads(raw)
        except OSError as exc:


            log_warning(f"Checkpoint history not read ({path}), it will be read again: {exc}")
            self._loaded.discard(thread_id)
            self._unread.add(thread_id)
            return
        except (ValueError, RecursionError) as exc:
            log_warning(f"Checkpoint history not read ({path}): {exc}")
            self._unread.add(thread_id)
            return
        records = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(records, list):
            log_warning(f"Checkpoint history not read ({path}): it holds no entries list")
            self._unread.add(thread_id)
            return
        self._unread.discard(thread_id)
        read_entries = []



        memory = _memory_project()
        for record in records:
            entry = Checkpoint.from_record(record, thread_id)
            if entry is None or not entry.available:
                continue
            if memory and entry.project_memory == memory:
                entry.project_generation = self._generation
            read_entries.append(entry)
        existing = self._entries.get(thread_id, [])
        if existing:
            known = {entry.id for entry in existing}
            entries = [entry for entry in read_entries if entry.id not in known] + existing
        else:
            entries = read_entries
        self._entries[thread_id] = entries
        if entries and thread_id not in self._current:
            stored = data.get("current")
            if any(entry.id == stored for entry in entries):
                self._current[thread_id] = stored
            elif stored != "":

                self._current[thread_id] = entries[-1].id
        undone = data.get("undone_runs")
        if isinstance(undone, list):
            known_runs = self._undone_runs.setdefault(thread_id, [])
            known_runs.extend(r for r in undone if isinstance(r, str) and r and r not in known_runs)
        run_index = _count(data.get("run_index"))
        for entry in entries:
            run_index = max(run_index, _count(entry.run_index))
        self._run_index[thread_id] = max(run_index, self._run_index.get(thread_id, 0))
        if entries and entries[0].snapshot is not None:
            try:
                hold_snapshot(entries[0].snapshot.dir)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Checkpoint hold failed: {exc}")


        self._adopt(open_project_file())

    def _save(self, thread_id: str) -> None:











        path = self._index_path(thread_id)
        if not path:
            return
        entries = self._entries.get(thread_id, [])
        if not entries:
            try:
                if os.path.exists(path):
                    retry_file_op(os.remove, path)
            except OSError as exc:
                log_warning(f"Checkpoint history not removed ({path}): {exc}")
            return
        if thread_id in self._unread:
            if thread_id not in self._loaded:

                self._ensure(thread_id)
                entries = self._entries.get(thread_id, [])
            if thread_id in self._unread and os.path.lexists(path):
                if thread_id not in self._loaded:
                    log_warning(f"Checkpoint history not written ({path}): the file there could not be read yet")
                    return
                aside = path + ".unreadable"
                try:
                    retry_file_op(os.replace, path, aside)
                except OSError as exc:
                    log_warning(f"Checkpoint history not written ({path}): the file there could not be read "
                                f"and was not set aside: {exc}")
                    return
                log_warning(f"Checkpoint history {path} could not be read: it is kept as {aside}")
            self._unread.discard(thread_id)
        record = {"version": 1, "thread_id": thread_id,
                  "current": self._current.get(thread_id, ""),
                  "run_index": self._run_index.get(thread_id, 0),
                  "undone_runs": self._undone_runs.get(thread_id, [])[-200:],
                  "entries": [entry.to_record() for entry in entries]}
        dropped: list[Checkpoint] = []
        kept = None
        try:
            text = json.dumps(record, ensure_ascii=False, default=str)
            size = len(text.encode("utf-8"))
            if size > MAX_INDEX_BYTES:
                kept = list(entries)
                protected = self._protected_ids(thread_id)



                records = {id(entry): record_ for entry, record_ in zip(kept, record["entries"])}
                weight = {key: len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")) + 2
                          for key, value in records.items()}
                while size > MAX_INDEX_BYTES:
                    while size > MAX_INDEX_BYTES:
                        oldest = next((i for i, entry in enumerate(kept) if entry.id not in protected), None)
                        if oldest is None:
                            break
                        entry = kept.pop(oldest)
                        dropped.append(entry)
                        size -= weight[id(entry)]
                    record["entries"] = [records[id(entry)] for entry in kept]
                    text = json.dumps(record, ensure_ascii=False, default=str)
                    size = len(text.encode("utf-8"))
                    if oldest is None:
                        break
                if dropped:

                    _mark_gaps(entries, {entry.id for entry in kept})
                    for entry in kept:
                        records[id(entry)]["gap_before"] = bool(entry.gap_before)
                    text = json.dumps(record, ensure_ascii=False, default=str)
                    size = len(text.encode("utf-8"))
                if size > MAX_INDEX_BYTES:
                    log_warning(f"Checkpoint history not written ({path}): past {MAX_INDEX_BYTES} "
                                "bytes with only its protected entries left")
                    return
                if dropped:
                    log_warning(f"Checkpoint history for {thread_id} dropped {len(dropped)} oldest entries "
                                "to stay under the index size cap")


            write_atomic(path, text, sync=False)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Checkpoint history not written ({path}): {exc}")
            return
        if kept is not None:
            self._entries[thread_id] = kept
        for stale in dropped:
            if stale.snapshot is None:
                continue
            try:
                release_snapshot(stale.snapshot.dir)
                stale.snapshot.discard()
            except Exception as e:  # nosec B110
                log_warning(f"Checkpoint snapshot discard failed: {e}")

    def _protected_ids(self, thread_id: str, keep_id: str = "") -> set[str]:








        entries = self._entries.get(thread_id, [])
        if not entries:
            return set()
        protected = {entries[0].id}
        if keep_id:
            protected.add(keep_id)
        current = self._current.get(thread_id)
        if current:
            protected.add(current)
        anchor = next((e for e in entries if e.id == keep_id), None)
        if anchor is None and current:
            anchor = next((e for e in entries if e.id == current), None)
        if anchor is not None and anchor.run_id:
            protected.update(e.id for e in entries if e.run_id == anchor.run_id)
        return protected

    def _trim(self, thread_id: str, keep_id: str, sizes: dict) -> None:









        entries = self._entries.get(thread_id, [])
        if not entries:
            return
        cap = max(2, int(limits.current("CHECKPOINTS_PER_CHAT")))
        budget = float(limits.current("CHECKPOINT_CHAT_MB")) * 1024 * 1024
        protected = self._protected_ids(thread_id, keep_id)


        kept_ids: set[str] = {e.id for e in entries if e.id in protected}
        bytes_kept = 0.0
        for entry in entries:
            if entry.id in kept_ids:
                bytes_kept += sizes.get(entry.snapshot.dir, 0) if entry.snapshot is not None else 0
        for entry in reversed(entries):
            if entry.id in protected:
                continue
            size = sizes.get(entry.snapshot.dir, 0) if entry.snapshot is not None else 0
            if len(kept_ids) >= cap or bytes_kept + size > budget:
                continue
            kept_ids.add(entry.id)
            bytes_kept += size
        if len(kept_ids) == len(entries):
            return
        kept = [entry for entry in entries if entry.id in kept_ids]
        _mark_gaps(entries, kept_ids)
        for entry in entries:
            if entry.id in kept_ids or entry.snapshot is None:
                continue
            try:
                release_snapshot(entry.snapshot.dir)
                entry.snapshot.discard()
            except Exception as e:  # nosec B110
                log_warning(f"Checkpoint snapshot discard failed: {e}")
        self._entries[thread_id] = kept

    def _trim_soon(self, thread_id: str, keep_id: str) -> None:










        entries = self._entries.get(thread_id) or []
        folders = [e.snapshot.dir for e in entries if e.snapshot is not None and e.snapshot.dir]
        invoker = None
        try:
            from qgis.PyQt.QtCore import QCoreApplication

            if QCoreApplication.instance() is not None:
                from .background import main_thread_invoker

                invoker = main_thread_invoker()
        except Exception:  # noqa: BLE001
            invoker = None
        if invoker is None:
            self._trim_measured(thread_id, keep_id, {folder: folder_bytes(folder) for folder in folders})
            return

        def weigh() -> None:
            sizes = {folder: folder_bytes(folder) for folder in folders}
            invoker.invoke(lambda: self._trim_measured(thread_id, keep_id, sizes))

        _jobs().schedule_job(weigh)

    def _trim_measured(self, thread_id: str, keep_id: str, sizes: dict) -> None:

        entries = self._entries.get(thread_id)
        if not entries or not any(e.id == keep_id for e in entries):
            return
        if self._restore_running:


            self._trims_after_restore[thread_id] = keep_id
            return
        count = len(entries)
        try:
            self._trim(thread_id, keep_id, sizes)
            if len(self._entries.get(thread_id, [])) != count:
                self._save(thread_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Checkpoint retention failed: {exc}")


    def next_run_index(self, thread_id: str) -> int:
        self._ensure(thread_id)
        self._run_index[thread_id] = self._run_index.get(thread_id, 0) + 1
        return self._run_index[thread_id]

    def project_replaced(self) -> None:

        self._generation += 1
        self._lineage = []
        _memory_project(renew=True)

    def _remember(self, path: str) -> None:





        if not path or any(_same_file(path, known) for known in self._lineage) or _in_snapshots(path):
            return
        self._lineage.append(path)

    def _known_files(self, open_file: str) -> list[str]:

        known = [name for name in self._lineage if name]
        if open_file and not any(_same_file(open_file, name) for name in known) and not _in_snapshots(open_file):
            known.append(open_file)
        return known

    def _adopt(self, open_file: str) -> None:













        if not open_file or _in_snapshots(open_file):
            return
        known = self._known_files(open_file)
        changed: set[str] = set()
        for thread_id, entries in self._entries.items():
            for entry in entries:
                if entry.project_generation == self._generation:
                    continue
                files = entry.project_files or ([entry.project_file] if entry.project_file else [])
                matched = next((i for i, other in enumerate(known)
                                if any(_same_file(name, other) for name in files)), None)
                if matched is None:
                    continue
                entry.project_generation = self._generation
                missing = [name for name in known[matched + 1:] if not any(_same_file(name, have) for have in files)]
                if missing:
                    entry.project_files = [*files, *missing]


                    entry.project_file = (open_file if any(_same_file(open_file, name) for name in entry.project_files)
                                          else missing[-1])
                    changed.add(thread_id)
        for thread_id in changed:
            self._save(thread_id)

    def project_opened(self) -> None:






        open_file = open_project_file()
        if open_file and _in_snapshots(open_file):
            return
        self._lineage = []
        self._remember(open_file)
        self._adopt(open_file)

    def project_restored(self) -> None:








        open_file = open_project_file()
        if open_file and any(_same_file(open_file, name) for name in self._lineage):
            return
        self._lineage = []
        self._remember(open_file)
        self._adopt(open_file)

    def project_saved(self) -> None:







        path = open_project_file()
        if not path or _in_snapshots(path) or writing_copy():
            return





        lineage = list(self._lineage)
        self._remember(path)
        changed: set[str] = set()
        for thread_id, entries in self._entries.items():
            for entry in entries:
                if entry.project_generation != self._generation:
                    continue
                files = [name for name in (entry.project_files or [entry.project_file]) if name]
                if not (any(_same_file(name, known) for name in files for known in lineage)
                        or (not files and not lineage)):
                    continue
                if not any(_same_file(name, path) for name in files):
                    entry.project_files.append(path)
                    changed.add(thread_id)
                if entry.project_file != path:
                    entry.project_file = path
                    changed.add(thread_id)
        for thread_id in changed:
            self._save(thread_id)

    def add(self, thread_id: str, kind: str, run_id: str, run_index: int, snapshot: RunSnapshot,
            changed_layers: int = 0, layers: list | None = None, prompt: str = "",
            fork: bool = True) -> Checkpoint:




















        self._ensure(thread_id)
        entries = self._entries.setdefault(thread_id, [])
        current = self.current_index(thread_id)
        if fork and current is not None and current < len(entries) - 1:
            undone = self._undone_runs.setdefault(thread_id, [])
            for stale in entries[current + 1:]:
                if stale.kind == KIND_AFTER and stale.run_id and stale.run_id not in undone:
                    undone.append(stale.run_id)
                if stale.snapshot is not None:
                    try:
                        release_snapshot(stale.snapshot.dir)
                        stale.snapshot.discard()
                    except Exception as e:  # nosec B110
                        log_warning(f"Checkpoint snapshot discard failed: {e}")
            del entries[current + 1:]
        entry = Checkpoint(kind, run_id, run_index, thread_id, snapshot, changed_layers, layers, prompt)
        entry.project_generation = self._generation
        entry.project_memory = _memory_project()
        behind = entries[current] if current is not None and current < len(entries) else (
            entries[-1] if entries else None)
        if kind == KIND_BEFORE:
            try:
                _light_styles(snapshot)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Checkpoint styles not read: {exc}")
        if kind == KIND_BEFORE and behind is not None:
            try:
                entry.twin = _same_state(behind, entry)
                entry.twin_of = behind.id if entry.twin else ""
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Checkpoint state comparison failed: {exc}")
        if not entries:



            try:
                hold_snapshot(snapshot.dir)
            except Exception as e:  # nosec B110
                log_warning(f"Checkpoint hold failed: {e}")
        if fork or current is None or current >= len(entries) - 1:
            entries.append(entry)
        else:
            entries.insert(current + 1, entry)
        self._current[thread_id] = entry.id
        self._save(thread_id)
        self._trim_soon(thread_id, entry.id)
        if snapshot is not None:
            snapshot.on_features_ready(lambda: self._save(thread_id))
            self._hold_in_memory(snapshot)
        return entry

    def _hold_in_memory(self, snapshot: RunSnapshot) -> None:





        held = [s for s in self._held_in_memory if s is not snapshot] + [snapshot]
        self._held_in_memory = held[-IN_MEMORY_SNAPSHOTS:]
        for older in held[:-IN_MEMORY_SNAPSHOTS]:
            older.on_features_ready(lambda s=older: _drop_copied_features(s))

    def mark_current(self, entry: Checkpoint) -> None:







        self._ensure(entry.thread_id)
        self._current[entry.thread_id] = entry.id
        self._save(entry.thread_id)
        for thread_id in [tid for tid in self._entries if tid != entry.thread_id]:
            here = self.current(thread_id)
            if here is None or here.snapshot is None or not self.belongs_here(here):
                continue
            try:
                left = not here.available or diff_changed(here.snapshot.diff())
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Checkpoint marker of another chat not compared: {exc}")
                left = True
            if left:
                self._current.pop(thread_id, None)
                self._save(thread_id)

    def attach_log(self, thread_id: str, run_id: str, log: list) -> None:

        self._ensure(thread_id)
        entry = next((e for e in reversed(self._entries.get(thread_id, []))
                      if e.run_id == run_id and e.kind == KIND_BEFORE), None)
        if entry is None or not log:
            return
        entry.log = _clean_log(log)
        self._save(thread_id)


    def files_copied(self, thread_id: str, snapshot: RunSnapshot) -> None:


        entry = next((e for e in self._entries.get(thread_id, []) if e.snapshot is snapshot), None)
        if entry is not None:
            self._save(thread_id)
            self._trim_soon(thread_id, self._current.get(thread_id) or entry.id)

    def own_saves_after(self, thread_id: str, entry: Checkpoint) -> list[dict]:


        self._ensure(thread_id)
        entries = self._entries.get(thread_id, [])
        target = next((i for i, e in enumerate(entries) if e.id == entry.id), None)
        if target is None:
            return []
        return [own for own in (getattr(e.snapshot, "own_save", None) for e in entries[target + 1:]) if own]

    def before_own_save(self, thread_id: str, run_id: str, path: str):


        self._ensure(thread_id)
        entry = next((e for e in self._entries.get(thread_id, [])
                      if e.kind == "before" and e.run_id == run_id and e.snapshot is not None), None)
        if entry is None or not hasattr(entry.snapshot, "keep_before_own_save"):
            return None
        written = entry.snapshot.keep_before_own_save(path)
        if written is None:
            return None

        def done() -> None:
            written()
            self._save(thread_id)

        return done

    def file_versions(self, thread_id: str, entry: Checkpoint) -> list[tuple[str, str]]:














        self._ensure(thread_id)
        entries = self._entries.get(thread_id, [])
        target = next((i for i, e in enumerate(entries) if e.id == entry.id), None)
        if target is None:
            return []

        def groups(e: Checkpoint) -> dict:
            snapshot = e.snapshot
            if snapshot is None or not hasattr(snapshot, "file_groups"):
                return {}
            try:
                return snapshot.file_groups()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Checkpoint copies not read: {exc}")
                return {}

        held = [groups(e) for e in entries]
        own = held[target]
        pairs: list[tuple[str, str]] = []
        for key in dict.fromkeys(k for g in held for k in g):
            if key in own or os.path.splitext(key)[1].lower() in (".qgs", ".qgz"):
                continue
            later = next((i for i in range(target + 1, len(entries)) if key in held[i]), None)
            if later is not None and entries[later].kind == KIND_BEFORE:
                pairs.extend(held[later][key])
                continue
            earlier = next((i for i in range(target - 1, -1, -1) if key in held[i]), None)
            if earlier is not None and entries[earlier].kind == KIND_AFTER:
                pairs.extend(held[earlier][key])
        return pairs

    def entries(self, thread_id: str) -> list[Checkpoint]:
        self._ensure(thread_id)
        return list(self._entries.get(thread_id, []))

    def _pending_path(self) -> str:
        return os.path.join(self._folder or checkpoints_dir(), "restore-pending.json")

    def restore_begins(self, entry: Checkpoint) -> None:




        project = open_project_file()
        self._restore_running = True
        if not project or _in_snapshots(project):
            return
        try:
            write_atomic(self._pending_path(), json.dumps({
                "checkpoint": entry.id, "thread": entry.thread_id, "project": _resolved(project),
                "started": time.time(), "pid": os.getpid()}))
            self._restore_noted = True
        except OSError as exc:
            log_warning(f"Restore not noted on disk: {exc}")

    @contextlib.contextmanager
    def restoring_whole(self):


        before, self._restore_running = self._restore_running, True
        try:
            yield
        finally:
            self._restore_running = before
            if not before:
                self._trim_after_restore()

    def _trim_after_restore(self) -> None:
        pending, self._trims_after_restore = self._trims_after_restore, {}
        for thread_id, keep_id in pending.items():
            self._trim_soon(thread_id, keep_id)

    @property
    def restore_running(self) -> bool:

        return self._restore_running

    def restore_ended(self) -> None:
        self._restore_running = False
        self._trim_after_restore()
        if self._restore_noted:
            self._restore_noted = False
            remove_quietly(self._pending_path())

    def interrupted_restore(self) -> Checkpoint | None:


        if self._restore_running:
            return None
        path = self._pending_path()
        try:
            with open(path, encoding="utf-8") as handle:
                note = json.load(handle)
        except (OSError, ValueError):
            return None
        project = open_project_file()
        if not isinstance(note, dict) or not project or not _same_file(str(note.get("project") or ""), project):
            return None
        if pid_alive(as_int(note.get("pid"), 0)):
            return None
        self._ensure(str(note.get("thread") or ""))
        entry = self.find(str(note.get("checkpoint") or ""))
        if entry is None or not entry.available:
            remove_quietly(path)
            return None
        return entry

    def find(self, checkpoint_id: str) -> Checkpoint | None:
        for entries in self._entries.values():
            for entry in entries:
                if entry.id == checkpoint_id:
                    return entry
        return None

    def belongs_here(self, entry: Checkpoint) -> bool:









        if entry.project_generation == self._generation:
            return True
        open_file = open_project_file()
        files = entry.project_files or [entry.project_file]
        if any(_same_file(name, other) for name in files for other in self._known_files(open_file)):
            self._adopt(open_file)
            return True
        return False

    def current(self, thread_id: str) -> Checkpoint | None:
        self._ensure(thread_id)
        wanted = self._current.get(thread_id)
        return next((e for e in self._entries.get(thread_id, []) if e.id == wanted), None)

    def current_index(self, thread_id: str) -> int | None:
        self._ensure(thread_id)
        wanted = self._current.get(thread_id)
        for i, entry in enumerate(self._entries.get(thread_id, [])):
            if entry.id == wanted:
                return i
        return None

    def twins(self, thread_id: str) -> set[str]:

        self._ensure(thread_id)
        entries = self._entries.get(thread_id, [])
        return {entries[i].id for i in range(1, len(entries))
                if entries[i].twin and entries[i].twin_of == entries[i - 1].id and entries[i].kind == KIND_BEFORE}

    def same_state(self, thread_id: str, entry: Checkpoint) -> bool:


        index = self.current_index(thread_id)
        entries = self._entries.get(thread_id, [])
        target = next((i for i, e in enumerate(entries) if e.id == entry.id), None)
        if index is None or target is None:
            return False
        low, high = min(index, target), max(index, target)
        twins = self.twins(thread_id)
        return all(entries[i].id in twins for i in range(low + 1, high + 1))

    def gap_between(self, thread_id: str, entry: Checkpoint) -> bool:

        entries = self._entries.get(thread_id, [])
        index = self.current_index(thread_id)
        if index is None:
            index = len(entries) - 1
        target = next((i for i, e in enumerate(entries) if e.id == entry.id), None)
        if target is None:
            return False
        low, high = min(index, target), max(index, target)
        return any(entries[i].gap_before for i in range(low + 1, high + 1))

    def previous(self, thread_id: str, same: frozenset = frozenset()) -> Checkpoint | None:






        self._ensure(thread_id)
        index = self.current_index(thread_id)
        entries = self._entries.get(thread_id, [])
        if index is None:
            index = len(entries)
        twins = self.twins(thread_id) | set(same)
        while 0 < index < len(entries) and entries[index].id in twins:
            index -= 1
        for entry in reversed(entries[:index]):
            if entry.available and entry.id not in twins:
                return entry
        return None

    def next(self, thread_id: str) -> Checkpoint | None:

        self._ensure(thread_id)
        index = self.current_index(thread_id)
        if index is None:
            return None
        twins = self.twins(thread_id)
        for entry in self._entries.get(thread_id, [])[index + 1:]:
            if entry.available and entry.id not in twins:
                return entry
        return None

    def first(self, thread_id: str) -> Checkpoint | None:

        self._ensure(thread_id)
        for entry in self._entries.get(thread_id, []):
            if entry.available:
                return entry
        return None

    def steps_between(self, thread_id: str, entry: Checkpoint) -> int:

        self._ensure(thread_id)
        index = self.current_index(thread_id)
        entries = self._entries.get(thread_id, [])
        target = next((i for i, e in enumerate(entries) if e.id == entry.id), None)
        if index is None or target is None:
            return 0
        return index - target

    def start_reachable(self, thread_id: str) -> bool:







        self._ensure(thread_id)
        entries = self._entries.get(thread_id, [])
        return bool(entries and entries[0].available)

    def undone_requests(self, thread_id: str, limit: int = 5) -> list[str]:


        current = self.current_index(thread_id)
        if current is None:
            return []
        entries = self._entries.get(thread_id, [])
        asked = [entry.prompt or f"request {entry.run_index}" for entry in entries[current + 1:]
                 if entry.kind == KIND_AFTER]
        return asked[:limit]

    def undone_runs(self, thread_id: str) -> list[str]:

        self._ensure(thread_id)
        return list(self._undone_runs.get(thread_id, []))

    def describe(self, thread_id: str) -> list[dict]:

        self._ensure(thread_id)
        current_id = self._current.get(thread_id)
        entries = self._entries.get(thread_id, [])


        logs = {entry.run_id: _log_rows(entry) for entry in entries
                if entry.kind == KIND_BEFORE and entry.run_id and entry.log}


        befores = {entry.run_id: entry for entry in entries if entry.kind == KIND_BEFORE and entry.run_id}
        changes = {}
        for entry in entries:
            if entry.kind == KIND_AFTER and entry.run_id in befores:
                try:
                    changes[entry.run_id] = _run_changes(befores[entry.run_id], entry)
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"Run changes not read: {exc}")
        twins = self.twins(thread_id)
        rows = []
        for i, entry in enumerate(entries):
            row = entry.describe(entry.id == current_id, start=(i == 0),
                                 other_project=not self.belongs_here(entry))
            row["same_as_previous"] = entry.id in twins
            log = logs.get(entry.run_id) if entry.kind != KIND_EDITS else None
            if log:
                row["log"] = log
            if entry.kind != KIND_EDITS and entry.run_id in changes:
                row["changes"] = changes[entry.run_id]
            if log and entry.kind == KIND_BEFORE:
                named = {item["name"] for item in row["not_backed_up"]}
                for item in log:
                    name = item.get("layer") or os.path.basename(str(item.get("file") or ""))
                    if item.get("restored") or not name or name in named:
                        continue
                    named.add(name)
                    row["not_backed_up"].append({"name": name, "reason": item.get("reason") or NOT_BACKED_UNKNOWN})
                row["not_backed_up"].sort(key=lambda item: item["name"])
                row["data_restored"] = not row["not_backed_up"]
            rows.append(row)
        return rows

    def clear(self, thread_id: str) -> None:
        self._ensure(thread_id)
        for entry in self._entries.get(thread_id, []):
            if entry.snapshot is not None:
                release_snapshot(entry.snapshot.dir)
        self._entries.pop(thread_id, None)
        self._current.pop(thread_id, None)
        self._run_index.pop(thread_id, None)
        self._save(thread_id)
        self._loaded.discard(thread_id)
