# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















































from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from . import link_vault
from .host_platform import retry_file_op
from .logger import log, log_warning
from .serialization import cut_string
from .settings import account_dir, account_tag
from .writeback import WriteBehind

MAX_LISTED = 60
MAX_KEPT_FILES = 200

RECENT_THREADS = 10
RECENT_PROMPTS = 20
RECENT_PROMPT_CHARS = 300
RECENT_PROMPTS_CHARS = 3000
MAX_THREAD_BYTES = 32 * 1024 * 1024


EARLIER_TURNS = 20
EARLIER_TURN_CHARS = 3900
EARLIER_TURNS_CHARS = 40000


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex}"


def _serialise(thread: dict) -> str:











    text = json.dumps(thread, ensure_ascii=False, default=str, separators=(",", ":"))
    size = len(text.encode("utf-8"))
    if size <= MAX_THREAD_BYTES:
        return text
    messages = list(thread.get("messages") or [])
    total = len(messages)

    target = int(MAX_THREAD_BYTES * 0.9)
    while messages and size > target:
        cut = max(1, int(len(messages) * (1.0 - target / float(size))))
        messages = messages[cut:]
        text = json.dumps(dict(thread, messages=messages,
                               dropped_messages=int(thread.get("dropped_messages") or 0) + total - len(messages)),
                          ensure_ascii=False, default=str, separators=(",", ":"))
        size = len(text.encode("utf-8"))
    log_warning(f"Conversation {thread.get('id')} is larger than the {MAX_THREAD_BYTES // (1024 * 1024)} MB "
                f"a stored chat may be: its {total - len(messages)} oldest messages were not written. "
                "They are still on screen until QGIS is closed.")
    return text


def _message_key(message: dict) -> tuple:


    run_id = message.get("run_id")
    if run_id:
        return (message.get("role"), run_id, "")
    return (message.get("role"), message.get("ts"), str(message.get("text"))[:200])


SIGNED_OUT = "signed-out"


def _writer_account(store_account: str) -> str:





    if store_account and store_account != SIGNED_OUT:
        return store_account
    if store_account != SIGNED_OUT:
        return ""
    try:
        from .settings import Settings

        key = Settings().activation_key
    except Exception:  # noqa: BLE001
        return ""
    return account_tag(key) if key else ""


def _adopt_signed_out_threads(folder: str) -> None:






    own = os.path.basename(os.path.dirname(folder))
    accounts = os.path.dirname(os.path.dirname(folder))
    source = os.path.join(accounts, SIGNED_OUT, "threads")
    try:
        names = [name for name in os.listdir(source) if name.endswith(".json")]
    except OSError:
        return
    if not names:
        return
    moved = 0
    for name in names:
        path, target = os.path.join(source, name), os.path.join(folder, name)
        if os.path.islink(path) or os.path.exists(target):
            continue
        data = ThreadStore._read(path)
        if data is None or data.get("account") != own:
            continue
        try:
            retry_file_op(os.replace, path, target)
            moved += 1
        except OSError:
            continue
    left = len(names) - moved
    if moved:
        log(f"{moved} chats saved while signed out moved to this account")
    if left:
        log(f"{left} chats saved while signed out stay unlisted: no saved account matches this one")


class ThreadStore:
    def __init__(self, base_dir: str | None = None, writer: WriteBehind | None = None,
                 on_index_ready=None):

        self._account = "" if base_dir else account_tag()
        self._dir = base_dir or os.path.join(account_dir(), "threads")
        try:
            os.makedirs(self._dir, exist_ok=True)
        except OSError as exc:
            log_warning(f"Thread store folder not writable: {exc}")
        self._writer = writer or WriteBehind(name="ai-agent-threads")



        self._seen: dict[str, tuple] = {}
        self._state_lock = threading.RLock()
        self._own_runs: set = set()
        self._dropped_runs: set = set()
        if self._writer.on_write is None:
            self._writer.on_write = self._record_seen


        self._cache: dict[str, dict] = {}
        self._index: dict[str, dict] = {}
        self._index_lock = threading.RLock()
        self._deleted: set[str] = set()
        self._closed = False
        self._index_ready = threading.Event()
        self._index_thread: threading.Thread | None = None


        self._on_index_ready = on_index_ready
        self._invoker = None
        if on_index_ready is not None:
            try:
                from .background import main_thread_invoker

                self._invoker = main_thread_invoker()
            except Exception:  # noqa: BLE001
                self._invoker = None
        self._start_index()


    def _record_seen(self, path: str, stamp: tuple) -> None:
        with self._state_lock:
            self._seen[path] = stamp

    def _path(self, thread_id: str) -> str:
        if (not isinstance(thread_id, str) or not thread_id or len(thread_id) > 160
                or not all(c.isascii() and (c.isalnum() or c in "-_") for c in thread_id)):
            raise ValueError("Invalid thread identifier")
        return os.path.join(self._dir, f"{thread_id}.json")

    def _save(self, thread: dict) -> None:

        thread_id = str(thread.get("id") or "")
        if not thread_id or thread_id in self._deleted or self._closed:
            return
        try:
            path = self._path(thread_id)
        except ValueError:
            return
        with self._state_lock:
            self._cache[thread_id] = thread
        self._index_row(thread)
        self._writer.schedule(path, lambda: self._file_text(path, thread))

    def _file_text(self, path: str, thread: dict) -> str:
        self._catch_up(path, thread)
        return _serialise(thread)

    def _catch_up(self, path: str, thread: dict) -> None:


        try:
            stat = os.stat(path)
        except OSError:
            return
        seen = (stat.st_mtime_ns, stat.st_size)
        with self._state_lock:
            if self._seen.get(path) == seen:
                return
            known = path in self._seen
            self._seen[path] = seen
        if not known:
            return
        data = self._read(path)
        if data is None or data["id"] != thread.get("id") or not self._belongs_to_account(data):
            return
        ours = {_message_key(m): m for m in thread["messages"]}
        added = False
        for theirs in data["messages"]:
            run_id = theirs.get("run_id")
            if run_id in self._dropped_runs:
                continue
            mine = ours.get(_message_key(theirs))
            if mine is None:
                thread["messages"].append(theirs)
                added = True
            elif run_id not in self._own_runs and mine != theirs:
                mine.clear()
                mine.update(theirs)
        if added and all(m.get("ts") for m in thread["messages"]):
            thread["messages"].sort(key=lambda m: str(m["ts"]))

    def flush(self, wait: bool = False) -> None:

        self._writer.flush(wait=wait)

    def close(self) -> None:
        self._closed = True
        self._on_index_ready = None
        self._writer.close()

    def load(self, thread_id: str) -> dict | None:
        try:
            path = self._path(thread_id)
        except ValueError:
            return None
        with self._state_lock:
            cached = self._cache.get(thread_id)
        if cached is not None:
            self._catch_up(path, cached)
            return cached
        if thread_id in self._deleted:
            return None
        try:
            path = self._path(thread_id)
        except ValueError:
            return None
        try:
            stat = os.stat(path)
        except OSError:
            return None
        data = self._read(path)
        if data is None:
            return None
        if data["id"] != thread_id or not self._belongs_to_account(data):
            return None
        with self._state_lock:
            self._seen[path] = (stat.st_mtime_ns, stat.st_size)
            self._cache[thread_id] = data
        return data

    def _belongs_to_account(self, data: dict) -> bool:
        owner = data.get("account")
        if not self._account:
            return True
        if self._account == SIGNED_OUT:
            return False
        return owner in (None, "", self._account)

    @staticmethod
    def _read(path: str) -> dict | None:
        try:
            if os.path.islink(path) or os.path.getsize(path) > MAX_THREAD_BYTES:
                return None
            with open(path, encoding="utf-8") as fh:
                raw = fh.read(MAX_THREAD_BYTES + 1)
            if len(raw) > MAX_THREAD_BYTES:
                return None
            data = json.loads(raw)
        except (OSError, ValueError, RecursionError, MemoryError):
            return None
        if (not isinstance(data, dict) or not isinstance(data.get("id"), str)
                or not data["id"] or not isinstance(data.get("messages"), list)):
            return None
        if (data["id"] + ".json" != os.path.basename(path) or len(data["id"]) > 160
                or not all(c.isascii() and (c.isalnum() or c in "-_") for c in data["id"])):
            return None
        data["messages"] = [msg for msg in data["messages"] if isinstance(msg, dict)]
        for key in ("title", "project_path", "updated_at", "created_at"):
            if not isinstance(data.get(key, ""), str):
                data[key] = ""
        return data

    def _files_newest_first(self) -> list[tuple[float, str]]:
        entries = []
        try:
            with os.scandir(self._dir) as listing:
                for entry in listing:
                    if not entry.name.endswith(".json"):
                        continue
                    try:
                        if entry.is_file(follow_symlinks=False):
                            entries.append((entry.stat(follow_symlinks=False).st_mtime, entry.path))
                    except OSError:
                        continue
        except OSError:
            return []
        entries.sort(reverse=True)
        return entries


    def _start_index(self) -> None:


        thread = threading.Thread(target=self._build_index, name="ai-agent-thread-index", daemon=True)
        self._index_thread = thread
        try:
            thread.start()
        except RuntimeError:
            self._index_thread = None
            self._build_index()

    def _build_index(self) -> None:
        rows: dict[str, dict] = {}
        try:
            if self._account and self._account != SIGNED_OUT:
                _adopt_signed_out_threads(self._dir)

            files = [] if self._account == SIGNED_OUT else self._files_newest_first()[:MAX_KEPT_FILES]
            for mtime, path in files:
                if self._closed:
                    break
                data = self._read(path)
                if data is None or not data.get("id") or not data.get("messages"):
                    continue
                if not self._belongs_to_account(data):
                    continue
                rows[data["id"]] = self._row_of(data, mtime)
        finally:

            with self._index_lock:
                for thread_id, row in rows.items():
                    if thread_id not in self._deleted:
                        self._index.setdefault(thread_id, row)
            self._index_ready.set()
            if self._on_index_ready is not None and self._invoker is not None and self._index_thread is not None:
                try:
                    self._invoker.invoke(lambda: self._on_index_ready() if self._on_index_ready else None)
                except Exception as exc:  # noqa: BLE001
                    log_warning(f"Thread index callback not delivered: {exc}")

    def _row_of(self, thread: dict, mtime: float) -> dict:
        return {
            "id": thread["id"],
            "title": thread.get("title") or self._fallback_title(thread),
            "project_path": thread.get("project_path") or "",
            "updated_at_iso": thread.get("updated_at") or thread.get("created_at") or "",
            "mtime": mtime,
            "_empty": not thread.get("messages"),
            "driven": bool(thread.get("driven")),
            "last_prompt": next((str(m.get("ts") or "") for m in reversed(thread.get("messages") or [])
                                 if isinstance(m, dict) and m.get("role") == "user"), ""),
        }

    def _index_row(self, thread: dict) -> None:
        with self._index_lock:
            self._index[thread["id"]] = self._row_of(thread, time.time())

    @property
    def account(self) -> str:

        return self._account


    def list_threads(self, limit: int = MAX_LISTED) -> list[dict]:







        with self._index_lock:
            snapshot = list(self._index.values())
        rows = sorted((row for row in snapshot if not row.get("_empty")),
                      key=lambda row: row["mtime"], reverse=True)
        return [{"id": row["id"], "title": row["title"], "project_path": row["project_path"],
                 "updated_at_iso": row["updated_at_iso"]} for row in rows[:limit]]

    def recent_prompts(self, exclude_thread_id: str = "", threads: int = RECENT_THREADS,
                       limit: int = RECENT_PROMPTS, each: int = RECENT_PROMPT_CHARS,
                       total: int = RECENT_PROMPTS_CHARS) -> list[str]:






        found: list[tuple[str, str]] = []
        opened = 0


        for row in self._person_rows():
            if opened >= threads:
                break
            if row["id"] == exclude_thread_id:
                continue
            thread = self.load(row["id"]) or {}
            if thread.get("driven"):
                continue
            opened += 1
            for msg in thread.get("messages", []):
                if isinstance(msg, dict) and msg.get("role") == "user" and str(msg.get("text") or "").strip():
                    found.append((str(msg.get("ts") or ""), " ".join(str(msg["text"]).split())))
        found.sort(key=lambda pair: pair[0], reverse=True)
        kept: list[str] = []
        used = 0
        for _ts, text in found[:limit]:
            text = text if len(text) <= each else text[:each] + "..."
            if used + len(text) > total:
                break
            kept.append(text)
            used += len(text)
        return kept

    def _person_rows(self) -> list[dict]:

        with self._index_lock:
            snapshot = list(self._index.values())
        rows = [r for r in snapshot if not r.get("_empty") and not r.get("driven")]
        return sorted(rows, key=lambda r: r["mtime"], reverse=True)[:MAX_KEPT_FILES]

    @staticmethod
    def _fallback_title(thread: dict) -> str:
        for msg in thread.get("messages", []):
            if msg.get("role") == "user" and msg.get("text"):
                text = " ".join(str(msg["text"]).split())
                return text[:60] + ("..." if len(text) > 60 else "")
        return "New chat"

    def create(self, title: str = "", project_path: str = "") -> dict:
        thread = {"id": new_id("t_"), "title": title, "project_path": project_path or "",
                  "created_at": now_iso(), "updated_at": now_iso(), "messages": []}
        account = _writer_account(self._account)
        if account:
            thread["account"] = account
        if _driven():
            thread["driven"] = True
        self._save(thread)
        self._writer.schedule_job(self._prune)
        return thread

    def messages(self, thread_id: str) -> list:
        thread = self.load(thread_id)
        return list(thread.get("messages", [])) if thread else []

    def append_message(self, thread_id: str, message: dict) -> None:
        thread = self.load(thread_id)
        if thread is None:
            try:
                path = self._path(thread_id)
            except ValueError:
                return
            if os.path.lexists(path) or thread_id in self._deleted or self._closed:
                return
            thread = {"id": thread_id, "title": "", "created_at": now_iso(), "messages": []}
            owner = _writer_account(self._account)
            if owner:
                thread["account"] = owner
        message = dict(message)
        message.setdefault("ts", now_iso())
        self._own_runs.add(message.get("run_id"))
        if message.get("role") == "user" and not thread.get("driven") and _driven():
            thread["driven"] = True
        thread["messages"].append(message)
        thread["updated_at"] = now_iso()
        self._save(thread)

    def update_agent_message(self, thread_id: str, run_id: str, patch: dict, create: bool = True) -> None:

        thread = self.load(thread_id)
        if thread is None:
            return
        self._own_runs.add(run_id)
        for msg in reversed(thread["messages"]):
            if msg.get("role") == "agent" and msg.get("run_id") == run_id:
                if all(key in msg and msg[key] == value for key, value in patch.items()):
                    return
                msg.update(patch)
                break
        else:
            if not create:
                return
            msg = {"role": "agent", "run_id": run_id, "text": "", "ts": now_iso(),
                   "tool_calls": [], "plan": [], "status": "running", "summary": "",
                   "usage": {}, "verification": None}
            msg.update(patch)
            thread["messages"].append(msg)
        thread["updated_at"] = now_iso()
        self._save(thread)

    def append_tool_call(self, thread_id: str, run_id: str, call: dict) -> None:
        thread = self.load(thread_id)
        if thread is None:
            return
        self._own_runs.add(run_id)
        for msg in reversed(thread["messages"]):
            if msg.get("role") == "agent" and msg.get("run_id") == run_id:
                calls = msg.setdefault("tool_calls", [])
                for existing in calls:
                    if existing.get("tool_call_id") == call.get("tool_call_id"):
                        existing.update(call)
                        break
                else:
                    calls.append(dict(call))
                self._save(thread)
                return
        self.update_agent_message(thread_id, run_id, {"tool_calls": [dict(call)]})

    def append_steer(self, thread_id: str, run_id: str, text: str) -> None:


        thread = self.load(thread_id)
        if thread is None or not str(text or "").strip():
            return
        for msg in reversed(thread["messages"]):
            if msg.get("role") == "agent" and msg.get("run_id") == run_id:
                msg.setdefault("steers", []).append(
                    {"text": str(text), "after": len(msg.get("tool_calls") or []), "ts": now_iso()})
                thread["updated_at"] = now_iso()
                self._save(thread)
                return

    def append_compaction(self, thread_id: str, run_id: str, kind: str) -> None:


        thread = self.load(thread_id)
        if thread is None:
            return
        for msg in reversed(thread["messages"]):
            if msg.get("role") == "agent" and msg.get("run_id") == run_id:
                after = len(msg.get("tool_calls") or [])
                folds = msg.setdefault("compactions", [])
                if folds and folds[-1].get("after") == after:
                    return
                folds.append({"after": after, "kind": str(kind or ""), "ts": now_iso()})
                thread["updated_at"] = now_iso()
                self._save(thread)
                return
        self.update_agent_message(thread_id, run_id, {"compactions": [
            {"after": 0, "kind": str(kind or ""), "ts": now_iso()}]})

    def drop_run(self, thread_id: str, run_id: str) -> None:


        thread = self.load(thread_id) if run_id else None
        if thread is None:
            return
        kept = [m for m in thread["messages"] if not (isinstance(m, dict) and m.get("run_id") == run_id)]
        if len(kept) == len(thread["messages"]):
            return
        self._dropped_runs.add(run_id)
        thread["messages"] = kept
        thread["updated_at"] = now_iso()
        self._save(thread)

    def earlier_turns(self, thread_id: str, skip: tuple = ()) -> list:




        messages = [m for m in self.messages(thread_id) if isinstance(m, dict)]
        answers = {m.get("run_id"): m for m in messages if m.get("role") == "agent"}

        link_vault.remember(thread_id, messages)
        turns: list = []
        used = 0
        for msg in reversed(messages):
            if len(turns) >= EARLIER_TURNS:
                break
            run_id = msg.get("run_id")
            if msg.get("role") != "user" or not run_id or run_id in skip or not str(msg.get("text") or "").strip():
                continue
            agent = answers.get(run_id) or {}

            user = cut_string(link_vault.hide_links(thread_id, str(msg["text"])), EARLIER_TURN_CHARS)
            answer = cut_string(str(agent.get("text") or ""), EARLIER_TURN_CHARS)
            if used + len(user) + len(answer) > EARLIER_TURNS_CHARS:
                break
            used += len(user) + len(answer)
            status = str(agent.get("status") or "")

            turns.append({"run_id": run_id, "user": user, "answer": answer,
                          "status": "interrupted" if status == "running" else status})
        turns.reverse()
        return turns

    def layer_roots(self, thread_id: str, project: str) -> list:


        thread = self.load(thread_id) if thread_id else None
        roots = thread.get("layer_roots") if thread else None
        if not isinstance(roots, list):
            return []
        kept_for = thread.get("layer_roots_project", thread.get("project_path") or "")
        return list(roots) if _same_project(kept_for, project) else []

    def set_layer_roots(self, thread_id: str, roots: list, project: str) -> None:
        thread = self.load(thread_id)
        if thread is None or (thread.get("layer_roots") == roots
                              and thread.get("layer_roots_project") == project):
            return
        thread["layer_roots"] = list(roots)
        thread["layer_roots_project"] = project or ""
        self._save(thread)

    def set_title(self, thread_id: str, title: str) -> None:
        thread = self.load(thread_id)
        if thread is None:
            return
        title = (title or "").strip()[:120]
        if thread.get("title") == title:
            return
        thread["title"] = title
        thread["updated_at"] = now_iso()
        self._save(thread)

    def delete(self, thread_id: str) -> None:
        try:
            path = self._path(thread_id)
        except ValueError:
            return
        with self._state_lock:
            self._cache.pop(thread_id, None)
        link_vault.forget(thread_id)
        with self._index_lock:
            self._deleted.add(thread_id)
            self._index.pop(thread_id, None)
        self._writer.delete(path)
        try:
            from . import telemetry
            from . import telemetry_events as ev
            telemetry.track(ev.THREAD_DELETED)
        except Exception:  # nosec B110
            pass

    def _prune(self) -> None:


        for _, path in self._files_newest_first()[MAX_KEPT_FILES:]:

            data = self._read(path)
            if data is None or not self._belongs_to_account(data):
                continue
            try:



                retry_file_op(os.remove, path)
            except OSError:
                continue


            with self._state_lock:
                self._cache.pop(os.path.splitext(os.path.basename(path))[0], None)


def _driven() -> bool:

    try:
        from .profile import driven_session

        return driven_session()
    except Exception:  # noqa: BLE001
        return False


def user_message_record(run_id: str, text: str, chips: list, attachments: list,
                        mode: str = "", approval: str = "") -> dict:


    record = {"role": "user", "run_id": run_id, "text": text, "ts": now_iso(),
              "chips": [c for c in chips if isinstance(c, dict)],
              "attachments": [{"name": a.get("name", ""), "path": a.get("path", "")}
                              for a in attachments if isinstance(a, dict)]}
    if mode:
        record["mode"] = mode
    if approval:
        record["approval"] = approval
    return record


def _same_project(a, b) -> bool:
    a, b = str(a or ""), str(b or "")
    return a == b or bool(a and b and os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b)))
