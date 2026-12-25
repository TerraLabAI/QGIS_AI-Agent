# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













































from __future__ import annotations

import contextlib
import ntpath
import os
import sys
import tempfile
import threading
import weakref
from urllib.parse import unquote, unquote_plus

from ..core import code_effects as ce
from ..core import security
from ..core.host_platform import IS_WINDOWS, resolved
from .code_guard_io import note_written

_STATE_ATTR = "_terralab_code_tripwire"


class InQgisOnly(BaseException):
    pass



class NeedsPermission(BaseException):


    def __init__(self, cls: str, reason: str, server: bool = False, target: str = "", layer_edit: bool = False):
        super().__init__(reason)

        self.layer_edit = layer_edit
        self.cls = cls
        self.reason = reason

        self.server = server

        self.target = target


class Refused(BaseException):


    def __init__(self, reason: str, hint: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.hint = hint


class _State:


    def __init__(self) -> None:
        self.handler = None
        self.thread = 0
        self.installed = False


def _state() -> _State:
    state = getattr(sys, _STATE_ATTR, None)
    if state is None:
        state = _State()
        setattr(sys, _STATE_ATTR, state)
    return state


def install() -> bool:

    state = _state()
    if state.installed:
        return True

    def hook(event, args, _state=state):
        handler = _state.handler
        if handler is not None:
            handler(event, args)

    try:
        sys.addaudithook(hook)
    except Exception:  # noqa: BLE001
        return False
    state.installed = True
    return True


def _plugin_dirs() -> tuple[str, ...]:

    dirs = [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))]


    if "qgis.core" in sys.modules:
        try:
            from qgis.core import QgsApplication

            dirs.append(os.path.join(QgsApplication.qgisSettingsDirPath(), "python", "plugins"))
        except Exception:  # nosec B110
            pass
    out = []
    for folder in dirs:
        for spelling in (os.path.abspath(folder), os.path.realpath(folder)):
            out.append(os.path.normcase(spelling).rstrip(os.sep) + os.sep)
    return tuple(dict.fromkeys(out))


_PLUGINS_DIRS: list = []

_ACTING_FOR_SNIPPET = frozenset(
    {"code_guard_files.py", "code_guard_io.py", "code_guard_runtime.py", "code_library_calls.py", "code_tripwire.py"}
)


_WHOSE: dict = {}


def _whose(name: str) -> str:


    whose = _WHOSE.get(name)
    if whose is not None:
        return whose
    whose = ""
    if name in _SNIPPET_FILES:
        whose = "snippet"
    elif name.startswith(("<frozen importlib", "<frozen zipimport")):
        whose = "import"
    elif not name.startswith("<") and os.path.basename(name) not in _ACTING_FOR_SNIPPET:
        if not _PLUGINS_DIRS:
            _PLUGINS_DIRS.append(_plugin_dirs())
        if os.path.normcase(os.path.abspath(name)).startswith(_PLUGINS_DIRS[0]):
            whose = "plugin"
    if (name.startswith("<") or os.path.isabs(name)) and len(_WHOSE) < 4096:
        _WHOSE[name] = whose
    return whose


def _from_snippet(depth: int = 2) -> bool:







    try:
        frame = sys._getframe(depth)
    except ValueError:
        return False
    while frame is not None:
        whose = _whose(frame.f_code.co_filename)
        if whose == "snippet":
            return True
        if whose == "plugin":
            return False
        frame = frame.f_back
    return False



_SNIPPET_FILES = frozenset({"<snippet>"})


def _snippet_origin(depth: int = 2) -> str:






    try:
        frame = sys._getframe(depth)
    except ValueError:
        return ""
    importing = False
    while frame is not None:
        whose = _whose(frame.f_code.co_filename)
        if whose == "snippet":
            return "import" if importing else "snippet"
        if whose == "import":
            importing = True
        elif whose == "plugin":
            return ""
        frame = frame.f_back
    return ""


def _from_plugin(depth: int = 2) -> bool:

    try:
        frame = sys._getframe(depth)
    except ValueError:
        return False
    while frame is not None:
        whose = _whose(frame.f_code.co_filename)
        if whose == "snippet":
            return False
        if whose == "plugin":
            return True
        frame = frame.f_back
    return False


def _child_thread_origin(depth: int = 2) -> str:

    try:
        frame = sys._getframe(depth)
    except ValueError:
        return "snippet"
    importing = False
    while frame is not None:
        whose = _whose(frame.f_code.co_filename)
        if whose == "snippet":
            return "import" if importing else "snippet"
        if whose == "import":
            importing = True
        elif whose == "plugin":
            return ""
        frame = frame.f_back
    return "import" if importing else "snippet"


def _software_import(depth: int = 2) -> bool:






    try:
        frame = sys._getframe(depth)
    except ValueError:
        return False
    importing = False
    while frame is not None:
        name = frame.f_code.co_filename
        if name in _SNIPPET_FILES:
            return importing
        if name.startswith("<frozen importlib") or name.startswith("<frozen zipimport"):
            importing = True
        elif name.startswith("<frozen "):
            pass
        elif name.startswith("<"):


            caller = frame.f_back.f_code.co_filename if frame.f_back is not None else "<"
            if caller.startswith("<") or not _under_software(os.path.abspath(caller)):
                return False
        elif not _under_software(os.path.abspath(name)):
            return False
        frame = frame.f_back
    return False


def _cpu_probe(event: str, args: tuple) -> bool:



    if event != "subprocess.Popen" or len(args) < 2:
        return False
    return args[1] == "lscpu" or args[1] == ["lscpu"]


_SOFTWARE: dict = {"key": None, "roots": ()}


def _software_roots() -> tuple:






    key = tuple(sys.path)
    if _SOFTWARE["key"] == key:
        return _SOFTWARE["roots"]
    roots = [sys.prefix, sys.base_prefix, sys.exec_prefix] + [p for p in sys.path if p]
    if "qgis.core" in sys.modules:
        try:
            from qgis.core import QgsApplication

            roots += [QgsApplication.prefixPath(), QgsApplication.pkgDataPath()]
        except Exception:  # nosec B110
            pass
    if not _PLUGINS_DIRS:
        _PLUGINS_DIRS.append(_plugin_dirs())
    roots += list(_PLUGINS_DIRS[0])
    out = []
    for root in roots:
        if not isinstance(root, str) or not root.strip():
            continue
        full = os.path.abspath(root)
        if not os.path.isdir(full) or security.too_wide(full):
            continue
        out.extend((os.path.normpath(full), os.path.realpath(full)))
    _SOFTWARE.update(key=key, roots=tuple(dict.fromkeys(out)))
    return _SOFTWARE["roots"]


def _spellings(full: str) -> tuple:




    if security.refused_share(full):
        return (full,)
    return tuple(dict.fromkeys((full, resolved(full))))


def is_own(full: str, own) -> bool:



    return bool(own) and any(spelling in own for spelling in _spellings(full))


def _under_software(full: str) -> bool:
    spellings = _spellings(full)
    return any(security.path_is_under(spelling, root) for root in _software_roots() for spelling in spellings)






_DATA_EXTENSIONS = frozenset({
    ".tif", ".tiff", ".vrt", ".ovr", ".asc", ".xyz", ".img", ".nc", ".grd", ".dem", ".bil", ".hgt",
    ".tfw", ".tifw", ".wld", ".jgw", ".pgw", ".aux", ".msk",
    ".gpkg", ".sqlite", ".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".fgb",
    ".geojson", ".geojsonl", ".json", ".jsonl", ".kml", ".kmz", ".gpx", ".gml", ".xsd", ".xml",
    ".parquet", ".csv", ".tsv", ".txt", ".xlsx", ".ods", ".las", ".laz",
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf", ".qml", ".sld", ".md",
})





_SIDECAR_EXTENSIONS = frozenset({".qml", ".sld", ".qmd", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".shx", ".dbf",
                                 ".tfw", ".tifw", ".wld", ".jgw", ".pgw", ".aux", ".xml", ".ovr", ".msk"})
_DATASET_EXTENSIONS = tuple(sorted(_DATA_EXTENSIONS - _SIDECAR_EXTENSIONS)) + (
    ".jp2", ".ecw", ".gdb", ".dxf", ".tab", ".mbtiles")


def _beside_user_data(full: str, own) -> bool:



    folder, name = os.path.split(full)
    base, suffix = os.path.splitext(name)
    if suffix.lower() not in _SIDECAR_EXTENSIONS:
        return False
    if base.lower().endswith(".aux"):
        base = base[:-len(".aux")]

    for stem in {base, os.path.splitext(base)[0], name.split(".", 1)[0]}:
        for ext in _DATASET_EXTENSIONS:
            dataset = os.path.join(folder, stem + ext)
            if os.path.exists(dataset) and not is_own(dataset, own):
                return True
    return False


def _data_file(full: str, folder: bool) -> bool:


    if any(part.startswith(".") for part in full.replace("\\", "/").split("/") if part not in ("", ".", "..")):
        return False
    return folder or os.path.splitext(full)[1].lower() in _DATA_EXTENSIONS


def in_memory(text: str) -> bool:



    if text == "TEMPORARY_OUTPUT":
        return True
    if text.startswith("memory:"):
        return not any(sep in text for sep in "/\\")
    if text.startswith("/vsimem/"):
        return ".." not in text.replace("\\", "/").split("/")
    return False


def written_path(text: str) -> str:



    head, _, tail = text.partition("|")
    return text if any(sep in tail for sep in "/\\") else head


def file_class(path, creating: bool = True, own=(), folder: bool = False) -> tuple[str, str]:








    try:
        text = os.fspath(path)
    except TypeError:
        return ce.FW, "writes a file"
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    raw = str(text).strip()
    if not raw or in_memory(raw):
        return ce.P, ""
    head = raw.split("|", 1)[0].strip()
    if "|" in raw and written_path(raw) == raw:


        whole = _path_class(raw, creating, own, folder)
        before = _path_class(head, creating, own, folder) if head else whole
        return whole if ce.higher(whole[0], before[0]) == whole[0] else before
    return _path_class(head, creating, own, folder) if head else (ce.P, "")


def _path_class(text: str, creating: bool, own, folder: bool) -> tuple[str, str]:
    full = os.path.abspath(os.path.expanduser(text))
    shown = os.path.basename(full) or full


    spellings = _spellings(full)
    if any(security.path_is_under(spelling, root) for root in security.temp_roots() for spelling in spellings):
        return ce.P, ""
    if os.path.exists(full):
        if (own and any(spelling in own for spelling in spellings)) or full in CREATED:
            return ce.FP, f"replaces the file {shown} this conversation wrote"
        return ce.FW, f"replaces the file {shown}"
    if not creating or security.validate_path(full, write=True) is not None:
        return ce.FW, f"writes {full}"
    if not folder and _beside_user_data(full, own):
        return ce.FW, f"writes {shown} beside your data of the same name"

    roots = [root for root in [security.project_dir(), security._output_root] + list(security._allowed_roots)
             if root and not security.too_wide(root)]


    real = spellings[-1]
    if any(security.path_is_under(full, root) for root in roots if root) and any(
            security.path_is_under(real, security._resolved_root(root)) for root in roots if root):
        return ce.FP, f"writes the new file {shown}"
    if _data_file(full, folder) and not _under_software(full):
        return ce.FP, f"writes the new {'folder' if folder else 'file'} {shown}"
    return ce.FW, f"writes {full}"


def delete_class(path, own=()) -> tuple[str, str]:



    try:
        full = os.path.abspath(os.path.expanduser(os.fsdecode(path)))
    except (TypeError, ValueError):
        return ce.D, "deletes a file"
    shown = os.path.basename(full) or full
    spellings = _spellings(full)
    if any(security.path_is_under(spelling, root) for root in security.temp_roots() for spelling in spellings):
        return ce.P, ""
    if is_own(full, own) or full in CREATED:
        return ce.FP, f"deletes the file {shown} this conversation wrote"
    return ce.D, f"deletes {shown}"


def own_now() -> frozenset:

    arm = _current()
    return arm.own if arm is not None else frozenset()




CREATED: list[str] = []
MAX_CREATED = 200

CREATED_TABLES: list[str] = []

CREATED_KEY = "_created_files"


def _note_created(path) -> None:
    try:
        text = written_path(os.fsdecode(path).strip()).strip()
    except (TypeError, ValueError):
        return
    if text and len(CREATED) < MAX_CREATED:
        full = os.path.abspath(os.path.expanduser(text))
        if full not in CREATED:
            CREATED.append(full)


def take_created() -> list[str]:

    paths, CREATED[:] = list(CREATED), []
    out, CREATED_TABLES[:] = list(CREATED_TABLES), []
    for path in paths:
        try:
            if os.path.exists(path):
                out.extend(p for p in _spellings(path) if p not in out)
        except (OSError, ValueError):
            continue
    return out


def _remote(source) -> bool:
    text = str(source or "").strip()
    head = text.split("|", 1)[0]
    lowered = text.lower()

    return (("://" in head and not head.lower().startswith("file://")) or security.unwrap_vsi(head)[0] == "remote"
            or "url=http" in lowered or "url=ftp" in lowered)


def _source_file(source, provider: str = "") -> str:

    text = str(source or "").strip()
    try:
        from qgis.core import QgsProviderRegistry

        if provider:
            decoded = str(QgsProviderRegistry.instance().decodeUri(provider, text).get("path") or "")
            if decoded:
                text = decoded
    except Exception:  # nosec B110
        pass
    if text.startswith("{") and "}" in text:

        archive, _, member = text[1:].partition("}")
        text = archive + member
    parts = text.split("&")
    if "=" in parts[0] and not _names_file(parts[0]):


        text = next((unquote(part[4:]) for part in parts if part.lower().startswith("url=")), text)
    if text.lower().startswith("file:"):
        return security.local_part(text.split("|", 1)[0].split("?", 1)[0])
    if "://" in text.split("|", 1)[0]:
        return ""
    return security.local_part(_behind_driver(text.split("|", 1)[0]))


def _behind_driver(text: str) -> str:





    head, colon, rest = text.partition(":")
    if not colon or len(head) < 2 or not head.replace("_", "").isalnum():
        return text
    if rest.startswith('"'):
        return rest[1:].split('"', 1)[0]
    drive, tail = ntpath.splitdrive(rest)
    return drive + tail.split(":", 1)[0]


def _names_file(path: str) -> bool:






    whole = os.path.expanduser(path)
    if os.path.isabs(whole) or path.startswith("~"):
        return True
    if IS_WINDOWS and (ntpath.splitdrive(whole)[0] or whole[:1] in ("\\", "/")):
        return True
    return os.path.lexists(whole)


def _outside_scope(source, provider: str = "") -> str:

    path = _source_file(source, provider)
    if not path or not _names_file(path):
        return ""
    from ..core import vsi

    return security.validate_read(path) or vsi.dataset_scope_refusal(path) or ""


def _existing_folder(args) -> bool:

    path, _mode, dir_fd = (tuple(args) + (None, None, None))[:3]
    if path is None or isinstance(path, int) or dir_fd not in (None, -1):
        return False
    try:
        return os.path.lexists(os.path.abspath(os.path.expanduser(os.fsdecode(path))))
    except (TypeError, ValueError, OSError):
        return False


def _drop_orphans(before: set) -> None:









    loaded = sys.modules
    for name in [n for n in list(loaded) if "." in n and n not in before]:
        parts = name.split(".")
        if any(".".join(parts[:i]) not in loaded for i in range(1, len(parts))):
            loaded.pop(name, None)


_BYTECODE_EVENTS = frozenset({"open", "os.mkdir", "os.rename", "os.replace"})


def _bytecode_cache_write(event: str, args) -> bool:






    if event not in _BYTECODE_EVENTS or not args:
        return False
    try:
        frame = sys._getframe(1)
    except ValueError:
        return False
    here = __file__
    while frame is not None and frame.f_code.co_filename == here:
        frame = frame.f_back
    if frame is None or not frame.f_code.co_filename.startswith("<frozen importlib._bootstrap"):
        return False
    targets = [args[0]] + ([args[1]] if event in ("os.rename", "os.replace") and len(args) > 1 else [])
    for target in targets:
        try:
            text = os.fsdecode(target)
        except TypeError:
            return False
        real = os.path.realpath(text)
        if event == "os.mkdir":
            if os.path.basename(real) != "__pycache__":
                return False
            continue
        name = os.path.basename(real)
        if os.path.basename(os.path.dirname(real)) != "__pycache__" or not (
                name.endswith(".pyc") or ".pyc." in name):
            return False
    return True


class _Arm:
    def __init__(self, granted: str, own=(), server_ok=False, keep_project=None, keep_file=None,
                 keep_layer=None) -> None:
        self.granted = granted

        self.keep_layer = keep_layer

        self.keep_project = keep_project

        self.keep_file = keep_file

        self.in_qgis_only = ""

        self.first_name: str | None = None

        self.project_kept: dict = {}

        self.server_ok = server_ok

        self.own = frozenset(own or ())
        self.trip: BaseException | None = None
        self.patched: list = []
        self.sources: dict = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self.child_threads: set[int] = set()
        self.rendering: set = set()
        self.closed_tables: list = []
        self.resampled: set = set()
        self.last_expression = None
        self.reading_settings = 0

    @property
    def judging(self) -> bool:
        return bool(getattr(self._local, "judging", False))

    @judging.setter
    def judging(self, value: bool) -> None:
        self._local.judging = bool(value)

    def register_child_thread(self, tid: int) -> None:
        with self._lock:
            self.child_threads.add(tid)

    def unregister_child_thread(self, tid: int) -> None:
        with self._lock:
            self.child_threads.discard(tid)

    def clear_child_threads(self) -> None:
        with self._lock:
            self.child_threads.clear()

    def is_child_thread(self, tid: int | None = None) -> bool:
        if not self.child_threads:
            return False
        target = threading.get_ident() if tid is None else tid
        with self._lock:
            return target in self.child_threads

    def from_snippet(self, depth: int = 2) -> bool:
        if self.is_child_thread():
            return not _from_plugin(depth + 1)
        return _from_snippet(depth + 1)

    def origin(self, depth: int = 2) -> str:
        if self.is_child_thread():
            return _child_thread_origin(depth + 1)
        return _snippet_origin(depth + 1)

    def _record_trip(self, exc: BaseException) -> None:
        with self._lock:
            if self.trip is None:
                self.trip = exc

    def need(self, cls: str, reason: str, layer_edit: bool = False) -> None:
        if ce.RANK.get(cls, ce.RANK[ce.ASK]) <= ce.RANK.get(self.granted, 0):
            return
        exc = NeedsPermission(cls, reason, layer_edit=layer_edit)
        self._record_trip(exc)
        raise exc

    def need_server(self, reason: str, target: str = "") -> None:




        target = target or reason
        allowed = self.server_ok
        if allowed is True or (target and not isinstance(allowed, bool) and target in allowed):
            return
        exc = NeedsPermission(ce.D, reason, server=True, target=target)
        self._record_trip(exc)
        raise exc

    def no_share(self, path, verb: str) -> None:




        try:
            text = os.fsdecode(path)
        except TypeError:
            return
        if security.refused_share(security.local_part(text.split("|", 1)[0]) or text):
            self.refuse(f"{verb} another machine: {security.validate_path(text) or text}")

    def judge_file(self, path, creating: bool = True, folder: bool = False) -> None:

        self.no_share(path, "writes to")
        cls, reason = file_class(path, creating, self.own, folder)


        try:
            text = os.fsdecode(path)
        except TypeError:
            text = ""
        if (cls == ce.FW and reason.startswith("replaces the file ") and text
                and written_path(text) == text.split("|", 1)[0] and self.undo_keeps(path)):
            cls = ce.FP
        self.need(cls, reason)
        if not folder:
            _project_file_kept(self, path)


        if creating and cls != ce.P and "replaces" not in reason:
            _note_created(path)

    def undo_keeps(self, path) -> bool:



        if self.keep_file is None:
            return False
        judging, self.judging = self.judging, True
        try:
            return bool(self.keep_file(path))
        except InQgisOnly:
            self.in_qgis_only = self.in_qgis_only or os.path.basename(os.fsdecode(path))
            raise
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"code tripwire: no Undo copy before a write over a file: {exc}")
            return False
        finally:
            self.judging = judging

    def layer_kept(self, path, layer_id: str = "") -> bool:

        if self.keep_layer is None or not path:
            return False
        judging, self.judging = self.judging, True
        try:
            return bool(self.keep_layer(path, layer_id))
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"code tripwire: layer copy not checked: {exc}")
            return False
        finally:
            self.judging = judging

    def refuse(self, reason: str, hint: str = "") -> None:
        exc = Refused(reason, hint)
        self._record_trip(exc)
        raise exc

    def on_event(self, event: str, args) -> None:




        if self.judging:
            return
        self.judging = True
        try:
            self._on_event(event, args)
        finally:
            self.judging = False

    def _on_event(self, event: str, args) -> None:
        kind = _event_kind(event)
        if not kind:
            return
        if _bytecode_cache_write(event, args):

            return
        if event == "open":
            path, mode, flags = (tuple(args) + (None, None, None))[:3]
            if isinstance(path, int) or path is None:
                return
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND))
            if not writing:
                self.judge_read(path, "reads")
                return
            text = str(path)
            if not self.from_snippet(3):
                return
            self.judge_file(text)
        elif event in _DELETE_EVENTS:
            if self.from_snippet(3) and event == "os.remove" and args:
                self.need(*delete_class(args[0], self.own))
            elif self.from_snippet(3):
                self.need(ce.D, f"deletes {os.path.basename(str(args[0])) if args else 'a file'}")
            if args and self.from_snippet(3):
                _project_file_gone(self, args[0], "deletes")
        elif event in _COPY_EVENTS:
            if self.from_snippet(3):
                self.judge_file(args[1] if len(args) > 1 else "")
        elif event in _MOVE_EVENTS:
            if self.from_snippet(3):
                shown = os.path.basename(str(args[0])) if args else "a file"
                self.need(ce.FW, f"moves or changes {shown}")
                if event in ("os.rename", "shutil.move") and len(args) > 1:
                    _project_file_gone(self, args[0], "moves away")
                    _project_file_kept(self, args[1])
        elif event == "shutil.make_archive" or event in _MKDIR_EVENTS:



            if self.from_snippet(3) and not (event in _MKDIR_EVENTS and _existing_folder(args)):
                self.judge_file(args[0] if args else "", folder=event in _MKDIR_EVENTS)
        elif event in _LISTING_EVENTS:
            self.judge_read(args[0] if args else ".", "lists")
        elif event in _IMPORT_SETUP_EVENTS and _software_import(3):




            return
        elif kind == "network":
            if self.from_snippet(3):
                self.refuse("reaches the network; code reads layers and local files, and the fetch "
                            "tools (add_data, fetch_osm_data) carry the address card")
        elif kind == "process":
            if _cpu_probe(event, args) and _software_import(3):
                return
            if self.from_snippet(3):
                self.refuse(f"starts a program or loads native code ({event}), which code may not do")
        elif kind == "setting":



            if self.origin(3) == "snippet":
                self.refuse("changes a system setting, which code may not do")

    def judge_read(self, path, verb: str) -> None:

        try:
            text = os.fsdecode(path)
        except TypeError:
            return
        if not text or text.startswith("<") or in_memory(text):
            return
        full = os.path.abspath(os.path.expanduser(text))

        if self.origin(4) != "snippet":
            return


        if _under_software(full):
            return
        self.no_share(full, f"{verb} a path on")
        reason = security.validate_read(full)
        if reason:
            what = "a folder" if verb == "lists" else "a file"
            self.refuse(f"{verb} {what} outside the read scope: {reason}")

    def patch(self, traps=None) -> None:
        for base, name, judge, static in (_traps() if traps is None else traps):
            if base is None or not hasattr(base, name):
                continue


            owners = [base] if name == "__init__" or not isinstance(base, type) else _with_overrides(base, name)
            for owner in owners:
                self._patch_one(owner, name, judge, static)

    def _patch_one(self, owner, name, judge, static) -> None:
        own = name in owner.__dict__
        raw = owner.__dict__.get(name) if own else None

        original = next((c.__dict__[name] for c in getattr(owner, "__mro__", (owner,)) if name in c.__dict__), None)
        if original is None:
            return
        if static:
            original = getattr(owner, name)
        wrapper = _wrap(self, original, judge, static)


        wrapper.__code__ = wrapper.__code__.replace(co_name=f"{owner.__name__}.{name}")
        try:
            setattr(owner, name, staticmethod(wrapper) if static and isinstance(owner, type) else wrapper)
        except (AttributeError, TypeError):
            return
        self.patched.append((owner, name, own, raw))

    def patch_libraries(self) -> None:

        from . import code_library_calls

        done = {(id(owner), name) for owner, name, _own, _raw in self.patched}
        self.patch([trap for trap in code_library_calls.traps() if (id(trap[0]), trap[1]) not in done])

    def unpatch(self) -> None:
        while self.patched:
            owner, name, own, raw = self.patched.pop()
            try:
                if own:
                    setattr(owner, name, raw)
                else:
                    delattr(owner, name)
            except (AttributeError, TypeError):  # nosec B110
                from ..core.logger import log_warning

                log_warning(f"code tripwire: {owner.__name__}.{name} was not put back")


def _with_overrides(base, name: str) -> list:

    out, stack, seen = [base], list(base.__subclasses__()), {base}
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        if name in cls.__dict__:
            out.append(cls)
        stack.extend(cls.__subclasses__())
    return out



AS_WRITTEN = object()


def _set_file_name(arm, project, name="", *args, **kwargs):





    arm.no_share(name, "names a project on")
    if _open_project(project):
        if arm.first_name is None:
            arm.first_name = project.fileName()
        if name and _path_key(name) not in (_path_key(arm.first_name), _path_key(project.fileName())):
            _project_file_kept(arm, name)
    if name == "" and not args and not kwargs:
        return (project, None), {}
    return None


def _wrap(arm: _Arm, original, judge, static: bool):


    instead = getattr(judge, "instead", None)


    around = getattr(judge, "around", None)

    def call(args, kwargs):
        if static or not args or not hasattr(original, "__get__"):
            return original(*args, **kwargs)



        return original.__get__(args[0], type(args[0]))(*args[1:], **kwargs)

    def trapped(*args, **kwargs):
        if arm.from_snippet(2):

            replaced = judge(arm, *args, **kwargs)
            if replaced is not None:
                args, kwargs = replaced
            if instead is not None:


                done = (instead(lambda *a, **k: call(a, k), *args, **kwargs)
                        if getattr(instead, "takes_original", False) else instead(*args, **kwargs))
                if done is not AS_WRITTEN:
                    return done
            if around is not None:
                with around(*args, **kwargs):
                    return call(args, kwargs)
        return call(args, kwargs)

    trapped.__name__ = getattr(original, "__name__", "trapped")
    trapped.__doc__ = getattr(original, "__doc__", None)
    return trapped


_DELETE_EVENTS = frozenset({"os.remove", "os.rmdir", "shutil.rmtree", "os.truncate"})
_COPY_EVENTS = frozenset({"shutil.copyfile", "shutil.copytree"})
_MOVE_EVENTS = frozenset({"os.rename", "shutil.move", "os.link", "os.symlink", "os.chmod", "os.chown",
                          "os.utime"})
_MKDIR_EVENTS = frozenset({"os.mkdir"})

_LISTING_EVENTS = frozenset({"os.listdir", "os.scandir", "glob.glob", "glob.glob/2", "pathlib.Path.glob",
                             "pathlib.Path.rglob"})

_NETWORK_MODULES = frozenset({"socket", "urllib", "http", "ftplib", "smtplib", "webbrowser", "imaplib", "poplib",
                              "nntplib", "telnetlib"})
_PROCESS_MODULES = frozenset({"subprocess", "ctypes", "pty", "_posixsubprocess"})

_PROCESS_EVENTS = frozenset({"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile",
                             "os.kill", "os.add_dll_directory", "sys.addaudithook",
                             "sys.setprofile", "sys.settrace", "cpython.run_command", "cpython.run_file",
                             "cpython.run_module", "cpython.run_startup", "cpython.run_stdin"})
_SETTINGS_EVENTS = frozenset({"os.putenv", "os.unsetenv"})




_IMPORT_SETUP_EVENTS = frozenset({"os.add_dll_directory", "socket.gethostname", "ctypes.dlopen", "ctypes.dlsym",
                                  "ctypes.dlsym/handle"})
_FILE_EVENTS = (frozenset({"open", "shutil.make_archive"}) | _DELETE_EVENTS | _COPY_EVENTS | _MOVE_EVENTS
                | _MKDIR_EVENTS | _LISTING_EVENTS)


def _served_refusals() -> dict:

    try:
        from ..core import tuning
    except ImportError:
        return {}
    return tuning.service_doc("code_classes") or {}


def _event_kind(event: str) -> str:

    module = event.split(".", 1)[0]
    served = _served_refusals()
    if module in _NETWORK_MODULES or module in served.get("network_modules", ()):
        return "network"
    if module in _PROCESS_MODULES or module in served.get("process_modules", ()) or event in _PROCESS_EVENTS:
        return "process"
    if module == "winreg" or event in _SETTINGS_EVENTS:
        return "setting"
    return "file" if event in _FILE_EVENTS else ""


def _layer_name(layer) -> str:
    try:
        return layer.name()
    except Exception:  # noqa: BLE001
        return "a layer"


def _holds_memory(layer) -> bool:
    try:
        if layer.isModified():
            return True
    except Exception:  # nosec B110
        pass
    try:
        return layer.providerType() == "memory"
    except Exception:  # noqa: BLE001
        return False


def _file_of(layer) -> str:


    try:
        from qgis.core import QgsProviderRegistry

        path = QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()).get("path")
        return os.path.basename(str(path or "")) or _layer_name(layer)
    except Exception:  # noqa: BLE001
        return _layer_name(layer)




_KMZ = ("saves into the KMZ file {file}, which GDAL rebuilds empty on save, losing every feature in it")


def _refuse_kmz(arm, provider: str, source: str) -> None:
    path = str(source or "").split("|", 1)[0].strip().strip('"')
    if str(provider or "").lower() == "ogr" and path.lower().endswith(".kmz"):
        arm.refuse(_KMZ.format(file=os.path.basename(path)), hint="code_kmz_in_place")


def _saved_with(layer) -> list:


    try:
        from qgis.core import Qgis, QgsProject

        project = QgsProject.instance()
        if project.transactionMode() != Qgis.TransactionMode.BufferedGroups:
            return []
        return [other for other in project.mapLayers().values()
                if other is not layer and getattr(other, "isModified", lambda: False)()]
    except Exception:  # noqa: BLE001
        return []


def _server_commit(arm, layer, what: str = "saves the edit to") -> bool:
    from ..core.snapshot_paths import edits_outside_undo

    if not edits_outside_undo(layer):
        return False
    arm.need_server(f"{what} '{_layer_name(layer)}' on its server ({layer.providerType()})",
                    target=server_target(layer.providerType(), layer.source()))
    return True


def _commit(arm, layer, *args, **kwargs):
    others = _saved_with(layer)
    for other in others:
        _server_commit(arm, other)
    if layer.providerType() == "memory":
        return
    _refuse_kmz(arm, layer.providerType(), layer.source())
    if _server_commit(arm, layer):
        return
    buffer = layer.editBuffer()
    deletes = bool(buffer is not None and (buffer.deletedFeatureIds() or buffer.deletedAttributeIds()))
    if deletes:
        arm.need(ce.D, f"deletes features of '{_layer_name(layer)}' from {_file_of(layer)}")
    if _own_file(arm, layer):

        arm.need(ce.FP, f"saves the edit to '{_layer_name(layer)}' into {_file_of(layer)}, which it wrote")
        return
    from ..core.snapshot_paths import source_path

    if not others and arm.layer_kept(source_path(layer), layer.id()):
        return
    arm.need(ce.FW, f"saves the edit to '{_layer_name(layer)}' into {_file_of(layer)}", layer_edit=True)


@contextlib.contextmanager
def _undo_after_half_a_save(layer, *args, **kwargs):


    from qgis.core import QgsProject

    before = layer.dataProvider().fields().names()
    yield
    if (layer.isEditable() and QgsProject.instance().mapLayer(layer.id()) is None
            and layer.dataProvider().fields().names() != before):
        layer.undoStack().clear()


_commit.around = _undo_after_half_a_save


def _buffer_commit(arm, buffer, *args, **kwargs):

    from qgis.core import QgsProject

    mine = _address(buffer)
    for layer in QgsProject.instance().mapLayers().values():
        held = getattr(layer, "editBuffer", lambda: None)()
        if held is not None and _address(held) == mine:
            _commit(arm, layer)
            return


    arm.need_server("saves the edit buffer of a layer outside the project, whose data may be on a server",
                    target="buffer outside the project")


def _project_commit(arm, project, *args, **kwargs):


    layer = args[1] if len(args) > 1 else kwargs.get("vectorLayer")
    if layer is not None:
        _commit(arm, layer)
        return
    for other in _saved_with(None):
        _commit(arm, other)


def _group_commit(arm, group, *args, **kwargs):

    for layer in group.layers():
        if getattr(layer, "isModified", lambda: False)():
            _commit(arm, layer)


def _transaction_commit(arm, transaction, *args, **kwargs):


    connection = str(transaction.connectionString() or "")
    path = connection.split("|", 1)[0]
    if path and os.path.isfile(os.path.expanduser(path)):
        arm.judge_file(path)
        return
    arm.need_server("commits a database transaction", target=f"transaction:{_uri_key(connection)}")


def _subset(arm, owner, subset="", *args, **kwargs):


    from .pg_read import filter_needs_card

    provider = owner.providerType() if hasattr(owner, "providerType") else owner.name()
    source = owner.source() if hasattr(owner, "providerType") else owner.dataSourceUri()
    reason = filter_needs_card(provider, source, str(kwargs.get("subset", subset) or ""))
    if reason:
        name = _layer_name(owner) if hasattr(owner, "providerType") else provider
        arm.need_server(f"{reason} ('{name}')", target=f"filter:{_uri_key(source)}")


def _registry_style(what: str):

    def judge(arm, registry, *args, **kwargs):
        provider = args[0] if args else kwargs.get("providerKey", "")
        uri = args[1] if len(args) > 1 else kwargs.get("uri", "")
        _writes_source(arm, str(provider or ""), str(uri or ""), what)
    return judge


def _writes_source(arm, provider: str, uri: str, what: str) -> None:

    from ..core.snapshot_paths import names_connection, source_outside_undo

    key = str(provider or "").lower()
    path = ""
    try:
        from qgis.core import QgsProviderRegistry

        path = str(QgsProviderRegistry.instance().decodeUri(key, str(uri or "")).get("path") or "")
    except Exception:  # noqa: BLE001
        path = ""
    if names_connection(path or uri) or (not path and source_outside_undo(key, uri)):
        arm.need_server(f"{what} on a server ({key or 'database'})", target=f"{key}:{_uri_key(uri)}")
        return
    arm.judge_file(path or uri)


def server_target(provider: str, source: str) -> str:


    return f"{provider}:{_uri_key(source)}"


def _uri_key(uri) -> str:

    try:
        from qgis.core import QgsDataSourceUri

        parsed = QgsDataSourceUri(str(uri or ""))
        named = ":".join(part for part in (parsed.host(), parsed.database(), parsed.service(),
                                           parsed.schema(), parsed.table()) if part)
    except Exception:  # noqa: BLE001
        named = ""
    if named:
        return named
    import hashlib

    return hashlib.sha256(str(uri or "").encode("utf-8")).hexdigest()[:16]


def _writer_target(index: int, keyword: str):

    file_judge = _path_arg(index, keyword)

    def judge(arm, *args, **kwargs):
        from ..core.snapshot_paths import names_connection

        target = args[index] if len(args) > index and isinstance(args[index], str) else kwargs.get(keyword)
        if isinstance(target, str) and names_connection(target):
            arm.need_server("writes into a database", target=f"ogr:{_uri_key(target)}")
            return
        file_judge(arm, *args, **kwargs)
    return judge


def _written_apart(*args, **kwargs):
    from . import code_vector_write

    return code_vector_write.written_apart(*args, **kwargs)


def _exporter(uri_at: int, provider_at: int):

    def judge(arm, *args, **kwargs):
        uri = args[uri_at] if len(args) > uri_at else kwargs.get("uri", "")
        provider = (args[provider_at] if len(args) > provider_at
                    else kwargs.get("providerKey", kwargs.get("provider", "")))
        _writes_source(arm, str(provider or ""), str(uri or ""), "writes a table")
    return judge


def _saved_metadata(arm, *args, **kwargs):

    values = [a for a in args if isinstance(a, str)]
    provider = values[0] if values else kwargs.get("providerKey", "")
    uri = values[1] if len(values) > 1 else kwargs.get("uri", "")
    _writes_source(arm, provider, uri, "saves layer metadata")


def _into_layer_source(what: str):

    def judge(arm, layer, *args, **kwargs):
        if _server_commit(arm, layer, f"{what} of"):
            return
        arm.need(ce.FW, f"{what} into {_file_of(layer)}")
    return judge




_CONNECTION_READS = frozenset({
    "capabilities", "capabilities2", "checkCapability", "createVectorLayerExporterDestinationUri",
    "defaultGeometryColumnName", "defaultPrimaryKeyColumnName", "execSql", "executeSql", "fieldDomain",
    "fieldDomainNames", "fields", "geometryColumnCapabilities", "illegalFieldNames", "nativeTypes",
    "providerKey", "queryBuilder", "relatedTableTypes", "relationships", "schemas", "searchLayerMetadata",
    "spatialIndexExists", "sqlDictionary", "sqlLayerDefinitionCapabilities", "sqlOptions", "staticMetaObject",
    "supportedFieldDomainTypes", "supportedRelationshipCapabilities", "supportedRelationshipCardinalities",
    "supportedRelationshipStrengths", "table", "tableExists", "tableImportCapabilities", "tableUri", "tables",
})


def _connection_write(name: str):
    def judge(arm, connection, *args, **kwargs):
        try:
            provider, uri = connection.providerKey(), connection.uri()
        except Exception:  # noqa: BLE001
            provider, uri = "", ""
        _writes_source(arm, provider, uri, f"changes the database ({name})")
    return judge


def _connection_traps(core) -> list:
    cls = getattr(core, "QgsAbstractDatabaseProviderConnection", None)
    if cls is None:
        return []
    return [(cls, name, _connection_write(name), False) for name in sorted(cls.__dict__)
            if name[:1].islower() and name not in _CONNECTION_READS]


def _own_file(arm, layer) -> bool:
    if not arm.own:
        return False
    try:
        path = str(layer.source()).split("|", 1)[0].strip()
    except Exception:  # noqa: BLE001
        return False
    return bool(path) and any(spelling in arm.own for spelling in _spellings(os.path.abspath(path)))


def _provider_write(deletes: bool):
    def judge(arm, provider, *args, **kwargs):
        try:
            if provider.name() == "memory":
                return
            _refuse_kmz(arm, provider.name(), provider.dataSourceUri())
            from ..core.snapshot_paths import source_outside_undo

            server = source_outside_undo(provider.name(), provider.dataSourceUri())
        except Exception:  # noqa: BLE001
            server = False
        if server:
            arm.need_server(f"writes into its server ({provider.name()})",
                            target=server_target(provider.name(), provider.dataSourceUri()))
            return
        try:
            shown = os.path.basename(str(provider.dataSourceUri()).split("|", 1)[0])
        except Exception:  # noqa: BLE001
            shown = "its source"
        if deletes:
            arm.need(ce.D, f"deletes from {shown}")
        elif provider.name() == "ogr" and arm.layer_kept(str(provider.dataSourceUri()).split("|", 1)[0]):
            return
        arm.need(ce.FW, f"writes into {shown}", layer_edit=not deletes)
    return judge


def _layers_in(project, value) -> list:
    items = value if isinstance(value, (list, tuple, set)) else [value]
    out = []
    for item in items:
        layer = project.mapLayer(item) if isinstance(item, str) else item
        if layer is not None:
            out.append(layer)
    return out


def _open_project(project) -> bool:






    try:
        from qgis.core import QgsProject

        return project is QgsProject.instance()
    except Exception:  # noqa: BLE001
        return True


def _remove(arm, project, value=None, *args, **kwargs):
    if not _open_project(project):
        return
    for layer in _layers_in(project, value):
        if _holds_memory(layer):
            arm.need(ce.D, f"removes '{_layer_name(layer)}', whose data lives only in this project")


def _remove_all(arm, project, *args, **kwargs):
    if not _open_project(project):
        return
    arm.need(ce.D, "removes every layer of the project")


def _project_clear_safe(original, project, *args, **kwargs):

    if not _open_project(project):
        return AS_WRITTEN
    from ..core import designer_guard

    designer_guard.before_own_read()
    had_3d = designer_guard.holds_3d()
    result = original(project, *args, **kwargs)
    if had_3d:
        designer_guard.settle_deletes()
    return result


_project_clear_safe.takes_original = True
_remove_all.instead = _project_clear_safe


def _project_write(arm, project, *args, **kwargs):
    path = _written_path(args, kwargs) or project.fileName()
    if not path:
        arm.need(ce.FW, "saves the project")
    from ..core.layer_order import write_refusal


    refusal = write_refusal(project)
    if refusal:
        arm.refuse(f"writes the project: {refusal}", hint="layer_source_gone")
    try:
        from qgis.core import QgsApplication

        storage = QgsApplication.projectStorageRegistry().projectStorageFromUri(path)
    except Exception:  # noqa: BLE001
        storage = None
    if storage is not None:

        inside = str(storage.filePath(path) or "") if hasattr(storage, "filePath") else ""
        if not inside:
            arm.need_server(f"saves the project into a database ({storage.type()})", target=f"project:{_uri_key(path)}")
            return
        path = inside
    from .layer_files import saves_the_open_project

    if arm.keep_layer is not None and not saves_the_open_project(path):

        arm.need(ce.FW, "saves the project under another name")
    arm.judge_file(path)


def _users_project_file(arm, path) -> str:


    if arm.keep_project is None:
        return ""
    try:
        full = os.path.abspath(os.path.expanduser(os.fsdecode(path)))
    except (TypeError, ValueError):
        return ""
    if os.path.splitext(full)[1].lower() not in (".qgs", ".qgz") or not os.path.isfile(full):
        return ""
    return "" if is_own(full, arm.own) or full in CREATED else full


def _project_file_kept(arm, path) -> None:






    full = _users_project_file(arm, path)
    if not full or _path_key(full) in arm.project_kept:
        return
    open_file = ""
    if arm.keep_project is not _no_copy:
        try:
            from qgis.core import QgsProject

            open_file = QgsProject.instance().fileName() or ""
        except Exception:  # noqa: BLE001
            open_file = ""
    if open_file and _path_key(full) == _path_key(open_file):
        done = arm.keep_project(full)
        if done is not None:
            arm.project_kept[_path_key(full)] = done
            return
    arm.need_server(f"replaces the project file {os.path.basename(full)}, which Undo cannot put back")


def _no_copy(path) -> None:




    return




_UNDO_COPY_MAX_BYTES = 4 * 1024 * 1024


def _copy_in_qgis(path) -> bool:



    text = os.fsdecode(path)
    if os.path.splitext(text)[1].lower() in (".qgs", ".qgz") or security.validate_path(text, write=True) is not None:
        return False
    try:
        if os.path.getsize(text) > _UNDO_COPY_MAX_BYTES:
            return False
    except OSError:
        return False
    raise InQgisOnly(text)


def _project_file_gone(arm, path, verb: str) -> None:


    full = _users_project_file(arm, path)
    if full:
        arm.need_server(f"{verb} the project file {os.path.basename(full)}, which Undo cannot put back")


def _path_key(value: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(value))) if value else ""


def _written_path(args, kwargs) -> str:
    path = args[0] if args else kwargs.get("filename")
    return path if isinstance(path, str) else ""


def _project_copied(original, project, *args, **kwargs):








    if _open_project(project):
        save = original

        def original(*args, **kwargs):  # noqa: F811
            from ..core import qgz_hold

            written = save(*args, **kwargs)
            return not qgz_hold.end(failed=not written) and written

    path, current = _written_path(args, kwargs), project.fileName()
    arm = _current()
    done = arm.project_kept.pop(_path_key(path or current), None) if arm is not None else None
    if done is not None:

        written = original(project, *args, **kwargs)
        if written:
            done()
        return written
    if not _open_project(project):
        return AS_WRITTEN
    if not path:
        return original(project, *args, **kwargs)
    if not current:


        from ..core.snapshot_project import put_file_name

        written = original(project, *args, **kwargs)
        if not written:
            put_file_name(project, "")
        return written
    if _path_key(path) == _path_key(current):
        return original(project, *args, **kwargs)
    from ..core.snapshot_project import name_kept

    with name_kept(project):
        return original(project, *args, **kwargs)


_project_copied.takes_original = True
_project_write.instead = _project_copied


def _project_read(arm, project, *args, **kwargs):
    path = _written_path(args, kwargs) or project.fileName()
    arm.no_share(path, "reads a project on")
    if not _open_project(project):

        reason = _outside_scope(path) if path else ""
        if reason:
            arm.refuse(f"reads a project from outside the read scope: {reason}")
        return
    arm.need(ce.D, "replaces the open project")


def _project_read_back(original, project, *args, **kwargs):




    if not _open_project(project):
        return AS_WRITTEN
    from ..core import designer_guard

    designer_guard.before_own_read()
    had_3d = designer_guard.holds_3d()
    before, dirty = project.fileName(), project.isDirty()
    read = original(project, *args, **kwargs)
    if had_3d:
        designer_guard.settle_deletes()
    if not read:
        from ..core.snapshot_project import put_file_name

        put_file_name(project, before)
        project.setDirty(dirty)
    return read


_project_read_back.takes_original = True
_project_read.instead = _project_read_back


def _add_layers(arm, project, value=None, *args, **kwargs):
    for layer in _layers_in(project, value):
        try:
            source, provider = layer.source(), layer.providerType()
        except (AttributeError, RuntimeError, TypeError):
            continue
        if _remote(source):
            arm.refuse("adds a layer read from the network; add_data carries the address card")


        reason = _outside_scope(source, provider)
        if reason:
            arm.refuse(f"adds a layer from outside the read scope: {reason}")
        if type(layer).__name__ == "QgsVectorTileLayer":
            from ..core import vector_tile_scale

            vector_tile_scale.watch(layer)



_SOURCE_KEYWORDS = ("path", "uri", "dataSource", "source")


def _builds_layer(index: int, provider_at: int = 0, provider_keys: tuple = (), provider: str = ""):













    def judge(arm, *args, **kwargs):
        key = next((k for k in _SOURCE_KEYWORDS if k in kwargs), None)
        source = kwargs[key] if key else (args[index] if len(args) > index else "")




        if not isinstance(source, str) or not source:
            return None
        named = _provider_of(args, kwargs, provider_at, provider_keys, provider)
        for inner, inner_provider in [(source, named)] + _virtual_sources(source):
            if _remote(inner):
                arm.refuse("builds a layer read from the network; add_data carries the address card")
            arm.no_share(_source_file(inner, inner_provider), "builds a layer on")
            whole = _whole_source(inner, inner_provider)
            reason = _outside_scope(whole, inner_provider)
            if reason and _file_there(_source_file(whole, inner_provider)):
                arm.refuse(f"builds a layer on a file outside the read scope: {reason}")
        for query in _virtual_queries(source):
            _refuse_expression_text(arm, query)
        _uri_filter(arm, named, source)
        return _with_whole_source(source, index, key, args, kwargs, named)
    return judge


@contextlib.contextmanager
def _sql_layer_alone(*args, **kwargs):

    if "virtual" not in args and "virtual" not in kwargs.values():
        yield
        return
    from ..core.file_opens import building_sql_layer

    with building_sql_layer():
        yield


def _uri_filter(arm, provider, source: str) -> None:

    try:
        from qgis.core import QgsDataSourceUri

        sql = QgsDataSourceUri(source).sql()
    except Exception:  # noqa: BLE001
        return
    if sql:
        from .pg_read import filter_needs_card

        reason = filter_needs_card(str(provider or ""), source, sql)
        if reason:
            arm.need_server(f"builds a layer that {reason}", target=f"filter:{_uri_key(source)}")


def _tables_closed(judge):




    def closing(arm, *args, **kwargs):
        replaced = judge(arm, *args, **kwargs)
        if args:
            from ..core.attribute_tables import close_tables

            docked = close_tables(args[0])
            if docked:
                arm.closed_tables.append((args[0], docked))
        return replaced

    closing.__dict__.update(judge.__dict__)
    return closing


def _field_leaving(arm, *args, **kwargs):
    return None


@contextlib.contextmanager
def _fields_in_step(layer, *args, **kwargs):



    from ..core import memory_fields

    memory_fields.put_in_step(layer)
    yield


_field_leaving.around = _fields_in_step


def _zoomed_in_resampler(arm, raster_filter, *args, **kwargs):

    from qgis.PyQt import sip

    arm.resampled.add(sip.unwrapinstance(raster_filter))


def _join_added(arm, layer, join=None, *args, **kwargs):
    from qgis.core import QgsVectorLayerJoinInfo

    from .layer_lookup import cached_where_direct_kills

    join = join if join is not None else kwargs.get("joinInfo")
    if isinstance(join, QgsVectorLayerJoinInfo):
        cached_where_direct_kills(join)


def _expression_field_added(arm, layer, *args, **kwargs):
    from .layer_lookup import cache_joins_to

    _expression_text_arg(1, "exp", "expression")(arm, layer, *args, **kwargs)
    cache_joins_to(layer)


def _virtual_sources(source: str) -> list:




    out = []
    for part in source.partition("?")[2].split("&"):
        key, _, value = part.partition("=")
        provider, colon, rest = value.partition(":")
        if key.lower() != "layer" or not colon:
            continue


        end = rest.find(":", 2 if rest[1:2] == ":" else 0)
        out.append((unquote(rest if end < 0 else rest[:end]), unquote(provider)))
    return out


def _virtual_queries(source: str) -> list[str]:

    query_part = source.partition("?")[2]
    if not query_part:
        return []
    out: list[str] = []
    for part in query_part.split("&"):
        key, sep, value = part.partition("=")
        if sep and key.lower() == "query" and value:
            out.append(unquote_plus(value))
            decoded = unquote(value)
            if decoded != out[-1]:
                out.append(decoded)
    return out


def _file_there(path: str) -> bool:

    if not path or os.path.lexists(path):
        return bool(path)
    while True:
        parent = os.path.dirname(path)
        if not parent or parent == path:
            return False
        path = parent
        if os.path.lexists(path):
            return os.path.isfile(path)


def _provider_of(args, kwargs, at: int, keys: tuple, default: str) -> str:
    if at and len(args) > at and isinstance(args[at], str):
        return args[at]
    return next((str(kwargs[k]) for k in keys if k in kwargs), default)


def _whole_source(source: str, provider: str) -> str:







    if str(provider).lower() not in ("ogr", "gdal"):
        return source
    path, sep, rest = source.partition("|")
    if not path or ":" in path or os.path.isabs(path) or not os.path.exists(path):
        return source
    return os.path.abspath(path) + sep + rest


def _with_whole_source(source: str, index: int, key, args, kwargs, provider: str):
    whole = _whole_source(source, provider)
    if whole == source:
        return None
    if key:
        return args, {**kwargs, key: whole}
    return args[:index] + (whole,) + args[index + 1:], kwargs


def _add_by_uri(provider: str):
    def judge(arm, iface, uri=None, *args, **kwargs):
        if _remote(uri):
            arm.refuse("adds a layer read from the network; add_data carries the address card")
        key = args[1] if len(args) > 1 and isinstance(args[1], str) else str(kwargs.get("providerKey") or provider)
        whole = _whole_source(uri, key) if isinstance(uri, str) else uri
        reason = _outside_scope(whole, key)
        if reason:
            arm.refuse(f"adds a layer from outside the read scope: {reason}")
        return None if whole == uri else ((iface, whole) + args, kwargs)
    return judge


def _layer_read(arm, layer, *args, **kwargs):



    from ..core import layer_order
    from ._layers import SOURCE_GONE_NOTE

    for arg in list(args) + list(kwargs.values()):
        if isinstance(arg, str):
            _refuse_expression_text(arm, arg)
            continue
        if type(arg) is int:
            continue
        if hasattr(arg, "filterExpression"):
            try:
                filt = arg.filterExpression()
            except Exception:  # noqa: BLE001
                filt = None
            if filt is not None:
                _judge_expression_obj(arm, filt)
        if hasattr(arg, "orderBy"):
            try:
                order_by = arg.orderBy() if callable(arg.orderBy) else arg.orderBy
            except Exception:  # noqa: BLE001
                order_by = None
            if order_by is not None:
                _judge_order_by(arm, order_by)
        param_filter = getattr(arg, "filter", None)
        if isinstance(param_filter, str) and param_filter:
            _refuse_expression_text(arm, param_filter)
    if layer_order.source_gone(layer):
        raise RuntimeError(f"{layer.name()}: {SOURCE_GONE_NOTE}. Nothing was read by this call.")
    try:
        source, provider = layer.source(), layer.providerType()
    except (AttributeError, RuntimeError, TypeError):
        return
    _judge_source(arm, source, provider)



_MAX_RASTER_BLOCK_PIXELS = 64_000_000
_MAX_GDAL_READ_BYTES = 512 * 1024 * 1024


def _raster_block_read(arm, provider, *args, **kwargs):
    _provider_read(arm, provider, *args, **kwargs)
    width = args[2] if len(args) > 2 else kwargs.get("width")
    height = args[3] if len(args) > 3 else kwargs.get("height")
    if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
        if width * height > _MAX_RASTER_BLOCK_PIXELS:
            raise MemoryError(
                f"Requested raster block ({width}x{height} = {width * height:,} pixels) exceeds the "
                f"{_MAX_RASTER_BLOCK_PIXELS:,}-pixel safety cap. Read a smaller extent or lower resolution.")


def _provider_valid_read(arm, provider, *args, **kwargs):
    if provider is None or not provider.isValid():
        raise RuntimeError("This layer's data provider is invalid or lost its file. Nothing was read.")
    _provider_read(arm, provider, *args, **kwargs)


def _gdal_read_size(obj, args, kwargs) -> tuple[int, int, int, int]:

    try:
        def asked(index, *names):
            value = args[index] if len(args) > index else None
            return value if value is not None else next((kwargs[n] for n in names if kwargs.get(n)), None)


        at = 4 if len(args) > 4 and isinstance(args[4], int) else 5
        buf_x, buf_y = asked(at, "buf_xsize"), asked(at + 1, "buf_ysize")
        if not (buf_x and buf_y):
            buf_x = buf_y = None
        w = int(buf_x or asked(2, "win_xsize", "xsize") or getattr(obj, "RasterXSize", 0) or getattr(obj, "XSize", 0))
        h = int(buf_y or asked(3, "win_ysize", "ysize") or getattr(obj, "RasterYSize", 0) or getattr(obj, "YSize", 0))
        bands = int(getattr(obj, "RasterCount", 1) or 1)
        band_list = kwargs.get("band_list")
        if isinstance(band_list, (list, tuple)) and band_list:
            bands = len(band_list)
        from osgeo import gdal
        dtype = getattr(obj, "DataType", None)
        if dtype is None and hasattr(obj, "GetRasterBand") and bands > 0:
            b1 = obj.GetRasterBand(1)
            dtype = b1.DataType if b1 is not None else None
        bytes_per_px = (gdal.GetDataTypeSize(dtype) // 8 if dtype is not None else 0) or 4
        return w * h * bands * bytes_per_px, w, h, bands
    except Exception:  # noqa: BLE001
        return 0, 0, 0, 0


def _gdal_read_budget(arm, obj, *args, **kwargs):

    size, w, h, bands = _gdal_read_size(obj, args, kwargs)
    if size > _MAX_GDAL_READ_BYTES:
        raise MemoryError(
            f"GDAL read of {w}x{h}x{bands} (~{size // (1024 * 1024)} MB) exceeds the "
            f"{_MAX_GDAL_READ_BYTES // (1024 * 1024)} MB safety cap. Pass buf_xsize/buf_ysize "
            "or read in windows (xoff, yoff, win_xsize, win_ysize).")



_GDAL_APART_BYTES = 4 * 1024 * 1024


def _gdal_is_small(method: str, obj, args, kwargs) -> bool:
    if method.startswith("Read"):
        return _gdal_read_size(obj, args, kwargs)[0] < _GDAL_APART_BYTES
    if method == "WriteArray":
        array = args[0] if args else kwargs.get("array", kwargs.get("write_array"))
        return getattr(array, "nbytes", 0) < _GDAL_APART_BYTES
    return False


def _gdal_apart(method: str, before_callback: int | None):



    def instead(original, obj, *args, **kwargs):
        if ("qgis.core" not in sys.modules or len(args) > (before_callback or 0)
                or _gdal_is_small(method, obj, args, kwargs)):
            return original(obj, *args, **kwargs)
        from . import code_gdal

        return code_gdal.apart(original, (obj, *args), kwargs, method, progress=before_callback is not None)

    instead.takes_original = True

    def judge(arm, obj, *args, **kwargs):
        if method.startswith("Read"):
            _gdal_read_budget(arm, obj, *args, **kwargs)

    judge.instead = instead
    return judge



_GDAL_LONG_CALLS = {"ReadAsArray": 7, "ReadRaster": 7, "WriteArray": 3, "BuildOverviews": 2, "FlushCache": None}


def _provider_read(arm, provider, *args, **kwargs):
    try:
        source, name = provider.dataSourceUri(), provider.name()
    except (AttributeError, RuntimeError, TypeError):
        return
    _judge_source(arm, source, name)


def _judge_source(arm, source, provider: str) -> None:
    key = f"{provider}\n{source}"
    reason = arm.sources.get(key)
    if reason is None:
        reason = arm.sources[key] = _outside_scope(source, provider)
    if reason:
        arm.refuse(f"reads a layer from outside the read scope: {reason}")


def _path_arg(index: int, keyword: str):
    def judge(arm, *args, **kwargs):
        values = [a for a in args if isinstance(a, str)]
        target = args[index] if len(args) > index and isinstance(args[index], str) else (
            kwargs.get(keyword) if isinstance(kwargs.get(keyword), str) else (values[0] if values else ""))
        arm.judge_file(target)
        _written(target)
    return judge


def _page_export(arm, *args, **kwargs):

    _path_arg(1, "filePath")(arm, *args, **kwargs)
    target = args[1] if len(args) > 1 and isinstance(args[1], str) else kwargs.get("filePath")
    text = str(target or "").strip()
    if text:
        from .code_namespace import note_page

        note_page(os.path.abspath(os.path.expanduser(text)))


def _page_drawn_apart(method: str):

    def judge(arm, *args, **kwargs):
        return _page_export(arm, *args, **kwargs)

    def instead(*args, **kwargs):
        from . import code_layout_export

        return code_layout_export.drawn_apart(method, args, kwargs)

    judge.instead = instead
    return judge


def _svg_drawn_here(*args, **kwargs):
    from . import code_layout_export

    return code_layout_export.drawn_here(args, kwargs)


_page_export.instead = _svg_drawn_here


def _written(target) -> None:






    text = written_path(str(target or "").strip()).strip()
    if not text or in_memory(text) or text.startswith("/vsi") or "://" in text:
        return
    note_written(os.path.abspath(os.path.expanduser(text)))


def _deletes(reason: str):
    def judge(arm, *args, **kwargs):
        arm.need(ce.D, reason)
    return judge


def _page_removal(arm, layout, *args, **kwargs):



    item = args[0] if args else kwargs.get("item")
    page_class = getattr(sys.modules.get("qgis.core"), "QgsLayoutItemPage", None)
    if page_class is not None and isinstance(item, page_class):
        raise ValueError("removeLayoutItem was given a page (QgsLayoutItemPage, which layout.items() lists "
                         "with the other items): it would delete the page while the layout's page collection "
                         "still lists it, and QGIS would crash at the layout's next save, render or export. "
                         "Nothing was removed by this call. A page leaves through "
                         "layout.pageCollection().deletePage(page).")


def _leaving_group(layout, *args, **kwargs):
    from ..core.layout_repair import leaving_its_group

    return leaving_its_group(args[0] if args else kwargs.get("item"))


_page_removal.around = _leaving_group


def _item_added(arm, layout, *args, **kwargs):
    pass


@contextlib.contextmanager
def _joining_table(layout, *args, **kwargs):

    from ..core.layout_repair import join_frame

    yield
    join_frame(args[0] if args else kwargs.get("item"), resize=True)


_item_added.around = _joining_table


def _layouts_leave(arm, manager, *args, **kwargs):
    pass


def _designer_closed(manager, *args, **kwargs):


    from ..core.designer_guard import close_designers

    layout = args[0] if args else kwargs.get("layout")
    if layout is None:
        close_designers()
    elif hasattr(layout, "name"):
        close_designers(layout.name())
    return contextlib.nullcontext()


_layouts_leave.around = _designer_closed


def _refuses(reason: str, hint: str = ""):
    def judge(arm, *args, **kwargs):
        arm.refuse(reason, hint)
    return judge


def _raster_write(arm, writer, *args, **kwargs):
    try:
        target = writer.outputUrl()
    except Exception:  # noqa: BLE001
        target = ""
    arm.judge_file(target)
    _written(target)


_CREDENTIALS = ("reads a credential; credentials are not readable from code (a password field, QGIS's "
                "authentication database and its credential store)")

_CREDENTIALS_HINT = "code_credential_refused"

_FIELD_READS = ("text", "selectedText", "inputMethodQuery")
_FIELD_PROPERTIES = frozenset({"text", "selectedText", "echoMode"})


def _hides_text(widget) -> bool:

    try:
        from qgis.PyQt.QtWidgets import QLineEdit
    except ImportError:
        return False
    if not isinstance(widget, QLineEdit):
        return False
    if type(widget).__name__ == "QgsPasswordLineEdit" or any(
            c.__name__ == "QgsPasswordLineEdit" for c in type(widget).__mro__):
        return True
    try:
        return widget.echoMode() != QLineEdit.EchoMode.Normal
    except Exception:  # noqa: BLE001
        return True


def _field_read(arm, widget, *args, **kwargs):
    if _hides_text(widget):
        arm.refuse(_CREDENTIALS, _CREDENTIALS_HINT)


def _property_read(arm, obj, name=None, *args, **kwargs):
    key = bytes(name).decode("utf-8", "replace") if isinstance(name, (bytes, bytearray)) else str(name)
    if key in _FIELD_PROPERTIES and _hides_text(obj):
        arm.refuse(_CREDENTIALS, _CREDENTIALS_HINT)


def _meta_property_read(arm, prop, obj=None, *args, **kwargs):
    try:
        name = prop.name()
    except Exception:  # noqa: BLE001
        name = ""
    _property_read(arm, obj, name)


def _credential_classes() -> list:

    out = []
    for module_name in ("qgis.core", "qgis.gui"):
        module = sys.modules.get(module_name)
        if module is None:
            continue
        for name in dir(module):
            if name.startswith(("QgsAuth", "QgsCredential")):
                cls = getattr(module, name, None)
                if isinstance(cls, type):
                    out.append(cls)
    return out


def _credential_traps() -> list:






    refuse = _refuses(_CREDENTIALS, _CREDENTIALS_HINT)
    out = []
    for cls in _credential_classes():
        out.append((cls, "__init__", refuse, False))


        inherited = set()
        for base in cls.__mro__[1:]:
            if not base.__name__.startswith(("QgsAuth", "QgsCredential")):
                inherited.update(dir(base))
        for name in dir(cls):
            if name.startswith("_") or name in inherited:
                continue
            getattr(cls, name, None)
            raw = vars(cls).get(name)
            kind = type(raw).__name__
            if kind == "staticmethod":
                out.append((cls, name, refuse, True))
            elif kind in ("methoddescriptor", "method_descriptor"):
                out.append((cls, name, refuse, False))
    qt_core = sys.modules.get("qgis.PyQt.QtCore")
    qt_widgets = sys.modules.get("qgis.PyQt.QtWidgets")
    if qt_core is None or qt_widgets is None:
        return out
    QLineEdit, QObject, QMetaProperty = qt_widgets.QLineEdit, qt_core.QObject, qt_core.QMetaProperty  # noqa: N806
    out += [(QLineEdit, name, _field_read, False) for name in _FIELD_READS]
    out += [(QLineEdit, "setEchoMode", _field_read, False),
            (QObject, "property", _property_read, False),
            (QObject, "setProperty", _property_read, False),
            (QMetaProperty, "read", _meta_property_read, False),
            (QMetaProperty, "write", _meta_property_read, False)]
    return out


_NETWORK = "reaches the network; code reads layers and local files, and the fetch tools carry the address card"
_SETTING = "changes a QGIS setting shared by every project, which code may not do"


def _refuse_expression_text(arm: _Arm, text: object) -> None:
    hits = ce.dangerous_expression_functions(text)
    if hits:
        arm.refuse(
            f"uses a blocked QGIS expression function ({', '.join(hits)})",
            hint="expression_function_refused",
        )


def _judge_expression_obj(arm: _Arm, expr) -> None:
    if expr is None:
        return
    if isinstance(expr, str):
        _refuse_expression_text(arm, expr)
        return
    text = ""
    if hasattr(expr, "expression"):
        with contextlib.suppress(Exception):
            raw = expr.expression() if callable(expr.expression) else expr.expression
            if raw is not expr and raw is not None and not isinstance(raw, str) and hasattr(raw, "expression"):
                _judge_expression_obj(arm, raw)
                return
            if isinstance(raw, str):
                text = raw
                if (type(expr), text) == arm.last_expression:
                    return
    elif hasattr(expr, "expressionString"):
        with contextlib.suppress(Exception):
            raw = expr.expressionString()
            if isinstance(raw, str):
                text = raw
    hits = set(ce.dangerous_expression_functions(text))
    with contextlib.suppress(Exception):
        referenced = expr.referencedFunctions()
        if referenced:
            hits.update(str(fn).lower() for fn in referenced if str(fn).lower() in ce.DANGEROUS_EXPRESSION_FUNCTIONS)
    if hits:
        arm.refuse(
            f"uses a blocked QGIS expression function ({', '.join(sorted(hits))})",
            hint="expression_function_refused",
        )
    if text and type(expr).__module__.startswith("qgis."):
        arm.last_expression = type(expr), text


def _judge_order_by(arm: _Arm, value) -> None:
    if value is None:
        return
    if isinstance(value, str):
        _refuse_expression_text(arm, value)
        return
    if hasattr(value, "expression"):
        _judge_expression_obj(arm, value)
        return
    if hasattr(value, "list") and callable(value.list):
        try:
            items = value.list()
        except Exception:  # noqa: BLE001
            items = ()
        for item in items or ():
            _judge_order_by(arm, item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _judge_order_by(arm, item)


def _expression_init(arm: _Arm, expr, *args, **kwargs):

    if not args and not kwargs:
        return
    first = args[0] if args else kwargs.get("expr", kwargs.get("expression"))
    if first is not None:
        _judge_expression_obj(arm, first)


def _expression_eval(arm: _Arm, expr, *args, **kwargs):
    _judge_expression_obj(arm, expr)


def _judge_expression_node(arm: _Arm, node, expr=None) -> None:
    hits: set[str] = set()
    if node is not None:
        with contextlib.suppress(Exception):
            refs = node.referencedFunctions()
            if refs:
                hits.update(
                    str(fn).lower() for fn in refs
                    if str(fn).lower() in ce.DANGEROUS_EXPRESSION_FUNCTIONS
                )
        with contextlib.suppress(Exception):
            dumped = node.dump()
            if isinstance(dumped, str):
                hits.update(ce.dangerous_expression_functions(dumped))
    if hits:
        arm.refuse(
            f"uses a blocked QGIS expression function ({', '.join(sorted(hits))})",
            hint="expression_function_refused",
        )
    if expr is not None:
        _judge_expression_obj(arm, expr)


def _expression_node_eval(arm: _Arm, node, *args, **kwargs):
    expr = args[0] if args else kwargs.get("parent", kwargs.get("expression"))
    _judge_expression_node(arm, node, expr)


def _expression_fn_call(arm: _Arm, fn, *args, **kwargs):
    names: set[str] = set()
    try:
        name = fn.name()
        if name:
            names.add(str(name).lower())
    except Exception:  # noqa: BLE001
        arm.refuse(
            "calls an unreadable QGIS expression function directly",
            hint="expression_function_refused",
        )
    with contextlib.suppress(Exception):
        for alias in fn.aliases() or ():
            if alias:
                names.add(str(alias).lower())
    hits = sorted(names & ce.DANGEROUS_EXPRESSION_FUNCTIONS)
    if hits:
        arm.refuse(
            f"uses a blocked QGIS expression function ({', '.join(hits)})",
            hint="expression_function_refused",
        )


def _expression_text_arg(index: int, *keywords: str):
    def judge(arm: _Arm, *args, **kwargs):
        value = args[index] if len(args) > index else None
        if value is None:
            for key in keywords:
                if key in kwargs:
                    value = kwargs[key]
                    break
        if value is not None:
            _judge_expression_obj(arm, value)
    return judge


def _order_by_init(arm: _Arm, obj, *args, **kwargs):
    if not args and not kwargs:
        return
    first = args[0] if args else kwargs.get("expression", kwargs.get("clauses"))
    if first is not None:
        _judge_order_by(arm, first)


def _order_by_arg(index: int, *keywords: str):
    def judge(arm: _Arm, *args, **kwargs):
        value = args[index] if len(args) > index else None
        if value is None:
            for key in keywords:
                if key in kwargs:
                    value = kwargs[key]
                    break
        if value is not None:
            _judge_order_by(arm, value)
    return judge


def _aggregate_calc(arm: _Arm, calc, *args, **kwargs):
    expr = args[1] if len(args) > 1 else kwargs.get("fieldOrExpression")
    if expr is not None:
        _judge_expression_obj(arm, expr)
    if hasattr(calc, "filter") and callable(calc.filter):
        try:
            flt = calc.filter()
        except Exception:  # noqa: BLE001
            flt = None
        if flt:
            _refuse_expression_text(arm, flt)
    if hasattr(calc, "orderBy") and callable(calc.orderBy):
        try:
            ob = calc.orderBy()
        except Exception:  # noqa: BLE001
            ob = None
        if ob is not None:
            _judge_order_by(arm, ob)


def _aggregate_params(arm: _Arm, calc, *args, **kwargs):
    params = args[0] if args else kwargs.get("parameters")
    if params is None:
        return
    flt = getattr(params, "filter", None)
    if isinstance(flt, str) and flt:
        _refuse_expression_text(arm, flt)
    ob = getattr(params, "orderBy", None)
    if ob is not None:
        _judge_order_by(arm, ob() if callable(ob) else ob)


def _request_init(arm: _Arm, req, *args, **kwargs):
    if args:
        first = args[0]
        if isinstance(first, str) or hasattr(first, "expression"):
            _judge_expression_obj(arm, first)
    for key in ("expression", "expr"):
        if key in kwargs:
            _judge_expression_obj(arm, kwargs[key])


def _all_subclasses(cls) -> list:
    out: list = []
    if cls is None or not isinstance(cls, type):
        return out
    stack = list(cls.__subclasses__())
    seen = {cls}
    while stack:
        sub = stack.pop()
        if sub in seen:
            continue
        seen.add(sub)
        out.append(sub)
        stack.extend(sub.__subclasses__())
    return out


def _expression_traps() -> list:

    if "qgis.core" not in sys.modules:
        return []
    try:
        import qgis.core as core
    except ImportError:
        return []
    get = lambda name: getattr(core, name, None)  # noqa: E731
    expr_cls = get("QgsExpression")
    node_cls = get("QgsExpressionNode")
    fn_cls = get("QgsExpressionFunction")
    req_cls = get("QgsFeatureRequest")
    order_clause_cls = getattr(req_cls, "OrderByClause", None) if req_cls is not None else None
    order_by_cls = getattr(req_cls, "OrderBy", None) if req_cls is not None else None
    agg_cls = get("QgsAggregateCalculator")
    out = [
        (expr_cls, "__init__", _expression_init, False),
        (expr_cls, "evaluate", _expression_eval, False),
        (expr_cls, "prepare", _expression_eval, False),
        (expr_cls, "setExpression", _expression_text_arg(1, "expression", "expr"), False),
        (expr_cls, "replaceExpressionText", _expression_text_arg(0, "action", "text"), True),
        (expr_cls, "checkExpression", _expression_text_arg(0, "text", "expression"), True),
        (node_cls, "eval", _expression_node_eval, False),
        (node_cls, "prepare", _expression_node_eval, False),
        (fn_cls, "func", _expression_fn_call, False),
        (fn_cls, "run", _expression_fn_call, False),
        (req_cls, "__init__", _request_init, False),
        (req_cls, "setFilterExpression", _expression_text_arg(1, "expression"), False),
        (req_cls, "addOrderBy", _order_by_arg(1, "expression", "clause"), False),
        (req_cls, "setOrderBy", _order_by_arg(1, "orderBy"), False),
        (order_clause_cls, "__init__", _order_by_init, False),
        (order_by_cls, "__init__", _order_by_init, False),
        (get("QgsVectorLayer"), "selectByExpression", _expression_text_arg(1, "expression"), False),
        (get("QgsVectorLayer"), "setDisplayExpression",
         _expression_text_arg(1, "displayExpression", "expression"), False),
        (get("QgsMapLayer"), "setMapTipTemplate",
         _expression_text_arg(1, "displayExpression", "mapTipTemplate", "template"), False),
        (get("QgsLayoutItemLabel"), "setText", _expression_text_arg(1, "text"), False),
        (get("QgsDefaultValue"), "__init__", _expression_init, False),
        (get("QgsDefaultValue"), "setExpression", _expression_text_arg(1, "expression"), False),
        (get("QgsProperty"), "fromExpression", _expression_text_arg(0, "expression"), True),
        (get("QgsProperty"), "setExpressionString", _expression_text_arg(1, "expr", "expression"), False),
        (get("QgsVectorLayerUtils"), "getValues", _expression_text_arg(1, "expression"), True),
        (agg_cls, "calculate", _aggregate_calc, False),
        (agg_cls, "setFilter", _expression_text_arg(1, "filterExpression"), False),
        (agg_cls, "setParameters", _aggregate_params, False),
        (get("QgsVirtualLayerDefinition"), "setQuery", _expression_text_arg(1, "query"), False),
    ]

    for sub in _all_subclasses(node_cls):
        if hasattr(sub, "evalNode"):
            out.append((sub, "evalNode", _expression_node_eval, False))
    return out


def _thread_start(arm: _Arm, thread, *args, **kwargs):

    t_dict = getattr(thread, "__dict__", None)
    had_own = isinstance(t_dict, dict) and "run" in t_dict
    prev_own = t_dict.get("run") if had_own else None
    if had_own and getattr(prev_own, "_terralab_audited", False):
        return
    if not had_own and not callable(getattr(type(thread), "run", None)):
        return
    arm_ref = weakref.ref(arm)
    thread_ref = weakref.ref(thread)

    def audited_run(*run_args, **run_kwargs):
        tid = threading.get_ident()
        active_arm = arm_ref()
        if active_arm is not None:
            active_arm.register_child_thread(tid)
        target_thread = thread_ref()
        try:
            if had_own:
                return prev_own(*run_args, **run_kwargs)
            if target_thread is not None:
                return type(target_thread).run(target_thread, *run_args, **run_kwargs)
            return None
        finally:
            if active_arm is not None:
                active_arm.unregister_child_thread(tid)
            if target_thread is not None:
                try:
                    if had_own:
                        target_thread.run = prev_own
                    elif getattr(target_thread, "__dict__", {}).get("run") is audited_run:
                        del target_thread.run
                except (AttributeError, TypeError):
                    pass

    audited_run._terralab_audited = True
    try:
        thread.run = audited_run
    except (AttributeError, TypeError):
        pass


def _thread_traps() -> list:
    return [(threading.Thread, "start", _thread_start, False)]


def _traps():

    out = _thread_traps()
    try:
        import qgis.core as core
    except ImportError:
        return out
    try:
        import qgis.gui as gui
    except ImportError:
        gui = None
    get = lambda name: getattr(core, name, None)  # noqa: E731
    out.extend([
        (get("QgsVectorLayer"), "commitChanges", _commit, False),
        (get("QgsVectorLayerEditBuffer"), "commitChanges", _buffer_commit, False),
        (get("QgsProject"), "commitChanges", _project_commit, False),
        (get("QgsVectorLayerEditBufferGroup"), "commitChanges", _group_commit, False),
        (get("QgsVectorLayer"), "setSubsetString", _subset, False),
        (get("QgsDataProvider"), "setSubsetString", _subset, False),
        (get("QgsTransaction"), "commit", _transaction_commit, False),
        (get("QgsMapLayer"), "saveStyleToDatabase", _into_layer_source("saves a style"), False),
        (get("QgsMapLayer"), "saveStyleToDatabaseV2", _into_layer_source("saves a style"), False),
        (get("QgsMapLayer"), "deleteStyleFromDatabase", _into_layer_source("deletes a style"), False),
        (get("QgsMapLayer"), "saveDefaultMetadata", _into_layer_source("saves metadata"), False),
        (get("QgsProject"), "removeMapLayer", _remove, False),
        (get("QgsProject"), "removeMapLayers", _remove, False),
        (get("QgsProject"), "takeMapLayer", _remove, False),
        (get("QgsProject"), "removeAllMapLayers", _remove_all, False),
        (get("QgsProject"), "clear", _remove_all, False),
        (get("QgsProject"), "write", _project_write, False),
        (get("QgsProject"), "read", _project_read, False),

        (get("QgsProject"), "setInstance", lambda arm, *a, **k: arm.need(ce.D, "replaces the open project"), True),

        (get("QgsProject"), "setFileName", _set_file_name, False),
        (get("QgsProject"), "addMapLayer", _add_layers, False),
        (get("QgsProject"), "addMapLayers", _add_layers, False),
        (get("QgsMapLayer"), "saveNamedStyle", _path_arg(1, "uri"), False),
        (get("QgsMapLayer"), "saveSldStyle", _path_arg(1, "uri"), False),
        (get("QgsMapLayer"), "saveDefaultStyle", _deletes("replaces the layer's default style file"), False),
        (get("QgsLayoutExporter"), "exportToImage", _page_drawn_apart("exportToImage"), False),
        (get("QgsLayoutExporter"), "exportToPdf", _page_drawn_apart("exportToPdf"), False),
        (get("QgsLayoutExporter"), "exportToSvg", _page_export, False),
        (get("QgsLayout"), "removeLayoutItem", _page_removal, False),
        (get("QgsLayout"), "addLayoutItem", _item_added, False),
        (get("QgsLayoutManager"), "removeLayout", _layouts_leave, False),
        (get("QgsLayoutManager"), "clear", _layouts_leave, False),

        (get("QgsMapRendererJob"), "waitForFinished", _render_wait, False),
        (get("QgsCoordinateReferenceSystem"), "saveAsUserCrs", _refuses(_SETTING), False),
        (get("QgsExpressionContextUtils"), "setGlobalVariable", _refuses(_SETTING), True),
        (get("QgsExpressionContextUtils"), "setGlobalVariables", _refuses(_SETTING), True),
        (get("QgsExpressionContextUtils"), "removeGlobalVariable", _refuses(_SETTING), True),
    ])
    for name in ("addFeatures", "addFeature", "changeAttributeValues", "changeGeometryValues",
                 "changeFeatures", "addAttributes", "renameAttributes", "createSpatialIndex",
                 "createAttributeIndex"):
        out.append((get("QgsVectorDataProvider"), name, _provider_write(False), False))
    for name in ("deleteFeatures", "deleteAttributes", "truncate"):
        out.append((get("QgsVectorDataProvider"), name, _provider_write(True), False))
    out.extend(_child_write_traps())
    out.extend(_read_traps())
    out.extend(_expression_traps())
    out.extend(_credential_traps())
    out.extend(_crash_traps())
    if gui is not None:
        out.append((getattr(gui, "QgsMapCanvas", None), "saveAsImage", _path_arg(1, "fileName"), False))
        iface_type = getattr(gui, "QgisInterface", None)
        for name, provider in (("addVectorLayer", ""), ("addRasterLayer", "gdal"), ("addMeshLayer", ""),
                               ("addVectorTileLayer", ""), ("addPointCloudLayer", "")):
            out.append((iface_type, name, _add_by_uri(provider), False))
    return out


def _read_traps() -> list:

    if "qgis.core" not in sys.modules:
        return []
    try:
        import qgis.core as core
    except ImportError:
        return []
    get = lambda name: getattr(core, name, None)  # noqa: E731
    out = [(get("QgsVectorLayer"), name, _layer_read, False)
           for name in ("getFeatures", "getFeature", "uniqueValues", "aggregate", "minimumValue", "maximumValue")]
    out += [(get("QgsVectorDataProvider"), "getFeatures", _provider_valid_read, False)]
    out += [(get("QgsVectorDataProvider"), name, _provider_valid_read, False) for name in ("extent", "featureCount")]
    out += [(get("QgsRasterDataProvider"), "block", _raster_block_read, False)]
    out += [(get("QgsRasterDataProvider"), name, _provider_read, False) for name in ("identify", "sample")]
    return out


def _address(obj) -> int:
    from qgis.PyQt import sip

    try:
        return sip.unwrapinstance(obj)
    except (TypeError, RuntimeError):
        return id(obj)


def _render_start(arm, renderer, *args, **kwargs):
    arm.rendering.add(_address(renderer))


def _render_stop(arm, renderer, *args, **kwargs):
    arm.rendering.discard(_address(renderer))


def _renderer_read(arm, renderer, *args, **kwargs):
    return None


def _started_for(renderer, *args, **kwargs):




    feature = args[0] if args else kwargs.get("feature")
    context = args[1] if len(args) > 1 else kwargs.get("context")
    arm = _current()
    core = sys.modules.get("qgis.core")
    if (arm is None or core is None or _address(renderer) in arm.rendering
            or not isinstance(feature, core.QgsFeature) or not isinstance(context, core.QgsRenderContext)):
        return contextlib.nullcontext()
    return _rendering(renderer, feature, context)


@contextlib.contextmanager
def _rendering(renderer, feature, context):
    renderer.startRender(context, feature.fields())
    try:
        yield
    finally:
        renderer.stopRender(context)


_renderer_read.around = _started_for


def _stack_index(arm, stack, index=None, *args, **kwargs):




    if isinstance(index, bool) or not isinstance(index, int):
        return None
    size = stack.size()
    position = index + size if index < 0 else index
    if not 0 <= position < size:
        raise IndexError(f"{type(stack).__name__} index {index} out of range: it holds {size}")
    return (stack, position), {}


def _extent_read(arm, layer, *args, **kwargs):



    from ..core import layer_order
    from ._layers import SOURCE_GONE_NOTE

    if layer_order.source_gone(layer):
        raise RuntimeError(f"{layer.name()}: {SOURCE_GONE_NOTE}. Nothing was read by this call.")


def _built_without_map(position: int):












    def judge(arm, item, *args, **kwargs):
        if not args and not kwargs and (position or arm.reading_settings):
            return
        if position and len(args) <= position and "map" not in kwargs:
            return
        if (args[position] if len(args) > position else kwargs.get("map")) is None:
            raise TypeError(f"The map given to {type(item).__name__}() is None. It is built with the "
                            "QgsLayoutItemMap it belongs to, and a map already holds its own: map.grids(), "
                            "map.overviews(), map.atlasClippingSettings(), map.itemClippingSettings().")
    return judge


def _settings_read(arm, layout_map, *args, **kwargs):
    return None


@contextlib.contextmanager
def _reading_settings(*args, **kwargs):


    arm = _current()
    if arm is None:
        yield
        return
    arm.reading_settings += 1
    try:
        yield
    finally:
        arm.reading_settings -= 1


_settings_read.around = _reading_settings


def _render_wait(arm, job, *args, **kwargs):
    return None


def _render_waited(job, *args, **kwargs):
    from . import code_processing

    return code_processing.render_waited(job)


_render_wait.instead = _render_waited


def _layout_undone(arm, stack, *args, **kwargs):
    return None


@contextlib.contextmanager
def _rejoining_frames(*args, **kwargs):


    from qgis.core import QgsProject

    from ..core import layout_repair

    yield
    for layout in QgsProject.instance().layoutManager().printLayouts():
        layout_repair.join_frames(layout)


_layout_undone.around = _rejoining_frames


def _ramp_classified(arm, shader, *args, **kwargs):
    return None


def _flat_ramp_classified(shader, *args, **kwargs):
    from .flat_ramp import classify_flat

    return None if classify_flat(shader) else AS_WRITTEN


_ramp_classified.instead = _flat_ramp_classified


def _crash_traps() -> list:


    if "qgis.core" not in sys.modules:
        return []
    try:
        import qgis.core as core
    except ImportError:
        return []
    get = lambda name: getattr(core, name, None)  # noqa: E731
    renderer = get("QgsFeatureRenderer")
    out = [(get(name), "__getitem__", _stack_index, False)
           for name in ("QgsLayoutItemMapGridStack", "QgsLayoutItemMapOverviewStack")]
    out += [(renderer, "startRender", _render_start, False), (renderer, "stopRender", _render_stop, False)]
    out += [(renderer, name, _renderer_read, False)
            for name in ("symbolForFeature", "symbolsForFeature", "originalSymbolForFeature",
                         "originalSymbolsForFeature", "legendKeysForFeature", "willRenderFeature")]
    out += [(get("QgsVectorLayer"), name, _extent_read, False)
            for name in ("extent", "extent3D", "wgs84Extent", "featureCount", "allFeatureIds", "updateExtents",
                         "reload")]
    out += [(get(name), "__init__", _built_without_map(0), False)
            for name in ("QgsLayoutItemMapAtlasClippingSettings", "QgsLayoutItemMapItemClipPathSettings")]
    out += [(get(name), "__init__", _built_without_map(1), False)
            for name in ("QgsLayoutItemMapGrid", "QgsLayoutItemMapOverview")]
    out += [(get("QgsLayoutItemMap"), name, _settings_read, False)
            for name in ("atlasClippingSettings", "itemClippingSettings")]

    for module in ("QtWidgets", "QtGui"):
        stack = getattr(sys.modules.get(f"qgis.PyQt.{module}"), "QUndoStack", None)
        if stack is not None:
            out += [(stack, name, _layout_undone, False) for name in ("undo", "redo", "setIndex")]
            break
    out.append((get("QgsColorRampShader"), "classifyColorRamp", _ramp_classified, False))
    if "osgeo.gdal" in sys.modules:
        gdal_mod = sys.modules["osgeo.gdal"]
        for cls_name in ("Band", "Dataset"):
            cls = getattr(gdal_mod, cls_name, None)
            if cls is not None:
                for meth, before_callback in _GDAL_LONG_CALLS.items():
                    if hasattr(cls, meth):
                        out.append((cls, meth, _gdal_apart(meth, before_callback), False))
    from . import code_library_calls

    return out + code_library_calls.traps()


def library_wanted(name: str, fromlist) -> None:

    if _CURRENT and "qgis.core" in sys.modules and _state().thread == threading.get_ident():
        from . import code_library_calls

        if name.split(".")[0] in code_library_calls.LOADED_APART:
            code_library_calls.load_apart(name, fromlist)


def library_imported() -> None:

    if _CURRENT and "qgis.core" in sys.modules and _state().thread == threading.get_ident():
        _CURRENT[-1].patch_libraries()


def _temp_roots_read() -> None:









    try:
        tempfile.gettempdir()
        security.temp_roots()
    except Exception:  # nosec B110
        pass


def guard_child(granted: str = ce.D, own=(), server_ok=False) -> _Arm | None:













    state = _state()
    if not install():
        return None

    security.validate_read(os.getcwd())
    if not _PLUGINS_DIRS:
        _PLUGINS_DIRS.append(_plugin_dirs())
    _software_roots()
    _temp_roots_read()
    arm = _Arm(granted if granted in ce.RANK else ce.D, own, server_ok, _no_copy, _copy_in_qgis)
    state.thread = threading.get_ident()
    arm.patch(_thread_traps() + _read_traps() + _child_write_traps() + _expression_traps()
              + _credential_traps() + _crash_traps())
    state.handler = arm.on_event
    _CURRENT.append(arm)
    return arm


def _child_write_traps() -> list:




    if "qgis.core" not in sys.modules:
        return []
    import qgis.core as core

    get = lambda name: getattr(core, name, None)  # noqa: E731
    out = [(get("QgsVectorFileWriter"), name, _writer_target(index, "fileName"), True)
           for name, index in (("writeAsVectorFormat", 1), ("writeAsVectorFormatV2", 1),
                               ("writeAsVectorFormatV3", 1), ("create", 0))]
    out[2][2].instead = _written_apart
    out.append((get("QgsVectorLayerExporter"), "exportLayer", _exporter(1, 2), True))
    out.append((get("QgsVectorLayerExporter"), "__init__", _exporter(1, 2), False))
    out.append((get("QgsProviderRegistry"), "saveStyle", _registry_style("saves a style"), False))
    out.append((get("QgsProviderRegistry"), "deleteStyleById", _registry_style("deletes a style"), False))
    out.append((get("QgsProviderRegistry"), "saveLayerMetadata", _saved_metadata, False))
    out.extend(_connection_traps(core))
    out.append((get("QgsVectorFileWriter"), "deleteShapeFile", _deletes("deletes a shapefile"), True))
    out.append((get("QgsRasterFileWriter"), "writeRaster", _raster_write, False))

    try:
        import qgis.analysis as analysis
    except ImportError:
        analysis = None
    out.append((getattr(analysis, "QgsRasterCalculator", None), "__init__", _path_arg(2, "outputFile"), False))

    built = _builds_layer(1, 3, ("providerLib",), "ogr")
    built.around = _sql_layer_alone
    out.append((get("QgsVectorLayer"), "__init__", built, False))
    out.append((get("QgsRasterLayer"), "__init__", _builds_layer(1, 3, ("providerType",), "gdal"), False))
    for cls in ("QgsMeshLayer", "QgsVectorTileLayer", "QgsPointCloudLayer", "QgsTiledSceneLayer"):
        out.append((get(cls), "__init__", _builds_layer(1), False))
    out.append((get("QgsMapLayer"), "setDataSource", _tables_closed(_builds_layer(1, 3, ("provider",))), False))
    out.append((get("QgsRasterResampleFilter"), "setZoomedInResampler", _zoomed_in_resampler, False))
    out.append((get("QgsMapLayer"), "reload", _tables_closed(lambda arm, *args, **kwargs: None), False))

    for name in ("deleteAttribute", "deleteAttributes"):
        out.append((get("QgsVectorLayer"), name, _tables_closed(_field_leaving), False))
    for name in ("addAttribute", "renameAttribute", "removeExpressionField", "removeJoin", "updateFields"):
        out.append((get("QgsVectorLayer"), name, _tables_closed(lambda arm, *args, **kwargs: None), False))
    out.append((get("QgsVectorLayer"), "addJoin", _tables_closed(_join_added), False))
    out.append((get("QgsVectorLayer"), "addExpressionField", _tables_closed(_expression_field_added), False))
    out.append((get("QgsProviderRegistry"), "createProvider", _builds_layer(2, 1, ("providerKey",)), False))
    for cls in ("QgsNetworkAccessManager", "QgsBlockingNetworkRequest"):
        for name in ("get", "post", "put", "head", "deleteResource", "sendCustomRequest", "blockingGet",
                     "blockingPost"):
            out.append((get(cls), name, _refuses(_NETWORK), False))
    out.append((get("QgsNetworkContentFetcher"), "fetchContent", _refuses(_NETWORK), False))
    return out


def _judge_nested_expressions(arm: _Arm, value, depth: int = 0) -> None:

    if depth > 16 or value is None:
        return
    if isinstance(value, str):
        _refuse_expression_text(arm, value)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _judge_nested_expressions(arm, k, depth + 1)
            _judge_nested_expressions(arm, v, depth + 1)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _judge_nested_expressions(arm, item, depth + 1)
        return
    if hasattr(value, "expressionString") or hasattr(value, "expression"):
        _judge_expression_obj(arm, value)


def judge_outputs(parameters) -> None:

    arm = _current()
    if arm is None or not isinstance(parameters, dict):
        return
    for value in parameters.values():
        _judge_nested_expressions(arm, value)
        if not isinstance(value, str):
            continue
        if not ("/" in value or "\\" in value):
            continue
        target = written_path(value.strip())
        if os.path.splitext(target)[1] and not os.path.exists(target):
            arm.judge_file(value)
            _written(value)


def judge_write(path) -> None:





    arm = _current()
    if arm is not None:
        arm.judge_file(path)


def undo_keeps(path) -> bool:


    arm = _current()
    return arm is not None and arm.undo_keeps(path)


_CURRENT: list = []


def _current() -> _Arm | None:
    if not _CURRENT:
        return None
    arm = _CURRENT[-1]
    tid = threading.get_ident()
    if tid == _state().thread or arm.is_child_thread(tid):
        return arm
    return arm if _from_snippet(2) else None


class armed:  # noqa: N801







    def __init__(self, granted: str, own=(), server_ok=False, keep_project=None, keep_file=None,
                 keep_layer=None) -> None:
        self.arm = _Arm(granted, own, server_ok, keep_project, keep_file, keep_layer)
        self.modules: set = set()
        self._prev_handler = None
        self._prev_thread = 0

    def __enter__(self) -> _Arm:
        state = _state()
        install()


        if not _PLUGINS_DIRS:
            _PLUGINS_DIRS.append(_plugin_dirs())
        _software_roots()
        _temp_roots_read()
        self.modules = set(sys.modules)
        self._prev_handler = state.handler
        self._prev_thread = state.thread
        state.thread = threading.get_ident()
        try:
            self.arm.patch()
        except Exception:
            self.arm.unpatch()
            state.thread = self._prev_thread
            raise
        state.handler = self.arm.on_event
        _CURRENT.append(self.arm)
        return self.arm

    def __exit__(self, *exc) -> bool:
        state = _state()
        state.handler = self._prev_handler
        state.thread = self._prev_thread
        if _CURRENT and _CURRENT[-1] is self.arm:
            _CURRENT.pop()
        self.arm.unpatch()
        self.arm.clear_child_threads()
        _drop_orphans(self.modules)
        for done in self.arm.project_kept.values():
            try:
                done()
            except Exception as exc:  # noqa: BLE001
                from ..core.logger import log_warning

                log_warning(f"code tripwire: a project file's copy was not recorded: {exc}")
        self.arm.project_kept.clear()
        if self.arm.resampled:
            from .symbology_tools import resampled_early

            try:
                resampled_early(self.arm.resampled)
            except Exception as exc:  # noqa: BLE001
                from ..core.logger import log_warning

                log_warning(f"code tripwire: a raster's resampling was not moved: {exc}")
            self.arm.resampled.clear()
        if self.arm.closed_tables:
            from ..core.attribute_tables import reopen_tables

            for layer, docked in self.arm.closed_tables:
                try:
                    reopen_tables(layer, docked)
                except Exception as exc:  # noqa: BLE001
                    from ..core.logger import log_warning

                    log_warning(f"code tripwire: an attribute table was not reopened: {exc}")
            self.arm.closed_tables.clear()
        return False


class suspended:  # noqa: N801


    def __enter__(self):
        state = _state()
        self.handler = state.handler
        self.arm = _CURRENT.pop() if _CURRENT else None
        state.handler = None
        if self.arm is not None:
            self.arm.unpatch()
        return self

    def __exit__(self, *exc) -> bool:
        state = _state()
        if self.arm is not None:
            self.arm.patch()
            _CURRENT.append(self.arm)
        state.handler = self.handler
        return False
