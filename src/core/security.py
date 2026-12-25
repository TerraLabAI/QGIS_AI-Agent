# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





























from __future__ import annotations

import contextlib
import functools
import ntpath
import os
import re
import stat
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import zipfile
import zlib

from .host_platform import IS_WINDOWS, expand_leading_env, resolved
from .policy import AGENT_CACHE_DIR, AGENT_EXPORT_DIR, AGENT_HOME, AGENT_ROOT, AGENT_TMP_DIR
from .security_urls import remember_user_hosts, vouched_hosts_for
from .serialization import CodedText

_HOME = os.path.normpath(os.path.expanduser("~"))
_PLUGIN_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
PLUGIN_RESOURCES = os.path.join(_PLUGIN_DIR, "resources")


_DENY_READ_DIRS = [
    os.path.join(_HOME, ".ssh"), os.path.join(_HOME, ".aws"), os.path.join(_HOME, ".gnupg"),
    os.path.join(_HOME, ".kube"), os.path.join(_HOME, ".docker"), os.path.join(_HOME, ".config"),
    os.path.join(_HOME, ".azure"), os.path.join(_HOME, ".gcloud"),
    "/etc", "/private/etc", "/root", "/proc", "/sys", "/dev", "/private/var/db", "/var/db",
]

_LIBRARY = os.path.join(_HOME, "Library")
_LIBRARY_ALLOWED = [os.path.join(_LIBRARY, "CloudStorage"), os.path.join(_LIBRARY, "Mobile Documents")]

_DENY_WRITE_DIRS = [
    "/usr", "/bin", "/sbin", "/System", "/Library", "/opt", "/var", "/private/var", "/boot", "/Applications",
    _PLUGIN_DIR,
]
_WRITE_ALLOWED_UNDER_DENIED = ["/var/folders", "/private/var/folders", "/var/tmp", "/private/var/tmp",
                               "/private/tmp", "/tmp"]  # nosec B108






_WINDOWS_SYSTEM = [os.environ.get(k, "") for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)",
                                                   "ProgramData")]


def _windows_credential_dirs() -> list[str]:
    roaming = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    system_root = os.environ.get("SYSTEMROOT", "")
    out = []
    if roaming:
        out += [os.path.join(roaming, "Microsoft", sub)
                for sub in ("Credentials", "Crypto", "Protect", "SystemCertificates", "Vault")]
        out += [os.path.join(roaming, "Mozilla", "Firefox", "Profiles"),
                os.path.join(roaming, "Thunderbird", "Profiles")]
    if local:
        out += [os.path.join(local, "Microsoft", sub) for sub in ("Credentials", "Vault")]
        out += [os.path.join(local, "Google", "Chrome", "User Data"),
                os.path.join(local, "Chromium", "User Data"),
                os.path.join(local, "Microsoft", "Edge", "User Data"),
                os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data")]
    if system_root:
        out.append(os.path.join(system_root, "System32", "config"))
    return [os.path.normpath(d) for d in out]


def _windows_write_denied_dirs() -> list[str]:



    if not IS_WINDOWS:
        return []
    out = [os.path.join(_HOME, "AppData"), os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", "")]
    for documents in _windows_documents_folders():
        out += [os.path.join(documents, "WindowsPowerShell"), os.path.join(documents, "PowerShell")]
    return [os.path.normpath(d) for d in out if d]


def _windows_documents_folders() -> list[str]:







    out = [os.path.join(_HOME, "Documents")]
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            value, _kind = winreg.QueryValueEx(key, "Personal")
        if isinstance(value, str) and value.strip():
            out.append(os.path.expandvars(value.strip()))
    except (ImportError, OSError):
        pass
    return out


def _install_dirs() -> list[str]:






    import sys

    out = [sys.prefix, sys.base_prefix, sys.exec_prefix]
    for prefix in (sys.base_prefix, sys.prefix):
        parent = os.path.dirname(os.path.normpath(prefix))
        if os.path.basename(parent).lower() == "apps":
            out.append(os.path.dirname(parent))
    try:
        from qgis.core import QgsApplication

        prefix_path = QgsApplication.prefixPath()
        if isinstance(prefix_path, str):
            out.append(prefix_path)
    except Exception:  # nosec B110
        pass
    return list(dict.fromkeys(os.path.normpath(d) for d in out if d and len(os.path.normpath(d)) > 3))


_WINDOWS_CREDENTIAL_DIRS = _windows_credential_dirs()
_WINDOWS_WRITE_DENIED = _windows_write_denied_dirs()
_INSTALL_DIRS: list[str] = []





_AGENT_WORK_DIRS = list(dict.fromkeys(
    [AGENT_TMP_DIR, AGENT_EXPORT_DIR, AGENT_CACHE_DIR]
    + [os.path.join(AGENT_ROOT, name) for name in ("tmp", "exports", "cache")]))








_AGENT_DIR_NAME = os.path.basename(os.path.normpath(AGENT_ROOT)).replace("-", "_").lower()


def _is_agent_dir_name(part: str) -> bool:

    return bool(_AGENT_DIR_NAME) and part.replace("-", "_").lower() == _AGENT_DIR_NAME


def _in_agent_spelling(path: str) -> str:


    root = os.path.normpath(AGENT_ROOT)
    parent, real_name = os.path.dirname(root), os.path.basename(root)
    if not path_is_under(path, parent) or _norm(path) == _norm(parent):
        return ""
    first, _, rest = path[len(parent.rstrip(os.sep)) + 1:].partition(os.sep)
    if first == real_name or not _is_agent_dir_name(first):
        return ""
    return os.path.join(parent, real_name, rest)


_SECRET_NAME_RE = re.compile(
    r"(?i)^(?:\.env(?:\..*)?|id_(?:rsa|dsa|ecdsa|ed25519)(?:\..*)?|known_hosts|authorized_keys|passwd|shadow"
    r"|\.pgpass|\.netrc|_netrc|\.git-credentials|qgis-auth\.db|.*\.(?:pem|key|p12|pfx|jks|kdbx|ppk|ovpn|gpg|asc"
    r"|tfstate|keychain|keychain-db)|credentials?(?:\..*)?|secrets?(?:\..*)?"
    r"|.*(?:credential|secret|password|token).*\.(?:json|ya?ml|txt|ini|cfg|conf|toml|env|xml|properties)"

    r"|login data(?: for account)?|web data|cookies|local state|key[34]\.db|logins\.json|cookies\.sqlite)$"
)

_allowed_roots: list[str] = []
_output_root = ""


def expand_path(path: str) -> str:





    try:
        return os.path.normpath(os.path.abspath(expand_leading_env(os.path.expanduser(path or ""))))
    except Exception:
        return path


def _is_case_insensitive() -> bool:
    try:
        return os.path.exists(__file__.upper()) and os.path.exists(__file__.lower())
    except Exception:
        return IS_WINDOWS


_FOLD_CASE = IS_WINDOWS or _is_case_insensitive()


@functools.lru_cache(maxsize=65536)
def _norm(path: str) -> str:


    text = os.path.normpath(path)
    return text.lower() if _FOLD_CASE else text


def path_is_under(path: str, root: str) -> bool:
    if not root:
        return False
    p, r = _norm(path), _norm(root)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def qgis_profile_dir() -> str:


    if "qgis.core" not in sys.modules:
        return ""
    try:
        from qgis.core import QgsApplication

        return os.path.normpath(QgsApplication.qgisSettingsDirPath() or "")
    except Exception:
        return ""


def _svg_folders() -> list[str]:



    if "qgis.core" not in sys.modules:
        return []
    try:
        from qgis.core import QgsApplication

        folders = [os.path.normpath(p) for p in QgsApplication.svgPaths() if p]
    except Exception:
        return []
    profile = qgis_profile_dir()
    return [f for f in folders if not too_wide(f) and not (profile and path_is_under(profile, f))]


def _state_dirs() -> list[str]:
    try:
        from .policy import state_dir

        return [state_dir()]
    except Exception:
        return []


@functools.lru_cache(maxsize=1)
def temp_roots() -> list[str]:



    roots = [tempfile.gettempdir()] + _AGENT_WORK_DIRS
    return list(dict.fromkeys(os.path.realpath(r) for r in roots if r))








_PROJECT_FILE = [""]


def project_dir() -> str:



    if "qgis.core" not in sys.modules:
        return ""
    from .background import on_main_thread

    if on_main_thread():
        try:
            from qgis.core import QgsProject

            _PROJECT_FILE[0] = QgsProject.instance().fileName() or ""
        except Exception:
            return ""
    name = _PROJECT_FILE[0]




    return os.path.dirname(os.path.abspath(name)) if name else ""




_workspace_override = [""]


def set_workspace(path: str) -> None:
    _workspace_override[0] = str(path or "")


def workspace_dir() -> str:








    if _workspace_override[0]:
        return _workspace_override[0]
    folder = project_dir()
    if folder:
        return folder
    try:
        os.makedirs(AGENT_EXPORT_DIR, exist_ok=True)
    except OSError:
        pass
    return AGENT_EXPORT_DIR


def anchor(path) -> str:

    text = os.fspath(path) if isinstance(path, os.PathLike) else str(path)
    if text.lower().startswith(("/vsi", "http://", "https://")):
        return text
    expanded = os.path.expanduser(text)
    drive, rest = os.path.splitdrive(expanded)
    if drive or os.path.isabs(expanded) or rest.startswith(("/", "\\")):
        return text
    return os.path.join(workspace_dir(), expanded) if expanded not in ("", ".") else workspace_dir()


def allow_attached_paths(paths) -> None:








    for path in paths or []:
        share = _is_remote_share(str(path))
        full = ntpath.normpath(str(path)) if share else expand_path(str(path))
        if full not in _attached_files:
            _attached_files.append(full)
        folder = ntpath.dirname(full) if share else os.path.dirname(os.path.realpath(str(path)))
        if share:
            _name_share(full)
        if not folder or folder in _allowed_roots:
            continue
        reason = _read_denied(folder, _explicit_roots())
        if reason and "hidden" not in reason:


            continue
        if share and ntpath.splitdrive(folder)[1].strip("\\/") == "":
            continue
        _allowed_roots.append(folder)
        if share:
            _name_share(folder)


def attached_file_named(name: str) -> str:






    text = str(name or "").strip()
    if not text or "/" in text or "\\" in text:
        return ""
    wanted = _norm(text)
    for path in reversed(_attached_files):
        with contextlib.suppress(Exception):
            if _norm(os.path.basename(path)) == wanted and os.path.isfile(path):
                return path
    return ""


def set_output_folder(path: str | None) -> None:

    global _output_root
    _output_root = os.path.realpath(expand_path(path)) if path else ""


def _explicit_roots() -> list[str]:











    out = list(temp_roots())
    for root in (project_dir(), tempfile.gettempdir()):
        if root:
            out.append(os.path.normpath(root))
            real = _resolved_root(root)
            if real:
                out.append(real)
    if _output_root:
        out.append(_output_root)
    out.extend(_allowed_roots)
    out.extend(_export_roots())
    for folder, write in _folder_grants.items():
        if write and not _is_remote_share(folder):
            out.append(folder)
            real = _resolved_root(folder)
            if real:
                out.append(real)
    return list(dict.fromkeys(out))


_EXPORT_ROOTS: list = []


def _export_roots() -> list[str]:







    if _EXPORT_ROOTS or "qgis.core" not in sys.modules:
        return list(_EXPORT_ROOTS)
    try:
        from . import output_paths

        folders = output_paths.export_candidates() + output_paths.legacy_folders()
    except Exception:  # nosec B110
        return []
    roots = []
    for folder in folders:
        roots.append(os.path.normpath(folder))
        real = _resolved_root(folder)
        if (real and os.path.normcase(os.path.basename(real)) == os.path.normcase(os.path.basename(folder))
                and _hidden_component(real, []) is None and _read_denied(real, []) is None):
            roots.append(real)
    _EXPORT_ROOTS[:] = list(dict.fromkeys(roots))
    return list(_EXPORT_ROOTS)








_user_paths: list[str] = []
_attached_files: list[str] = []
_USER_PATHS_MAX = 256
_own_paths: set[str] = set()
_OWN_PATHS_MAX = 4096


_roots_override: list = [None]
_LAYER_ROOTS: dict = {"key": None, "at": 0.0, "roots": []}
_LAYER_ROOTS_TTL_S = 5.0
_FOLDERS: dict[str, bool] = {}
_FOLDERS_MAX = 8192
_RESOLVED: dict[str, str] = {}
_RESOLVED_MAX = 4096



_WARMING: dict = {}
_WARM_POOL = None
_WARM_WORKERS = 8
_WARM_LOCK = threading.Lock()
_WARM_GENERATION = [0]




_thread_roots: list[str] = []
_THREAD_ROOTS_MAX = 512
_thread_roots_keep: list = [None]
_thread_roots_project: list = [None]


def set_read_roots(roots) -> None:

    _roots_override[0] = [str(r) for r in roots or () if r]


def write_roots() -> dict:

    return {"project_dir": project_dir(), "output_root": _output_root,
            "allowed": list(_allowed_roots) + _export_roots(),
            "grants": [[folder, write] for folder, write in _folder_grants.items()],
            "shares": _shares_in_use() + list(_named_shares)}


def set_write_roots(roots) -> None:





    if not isinstance(roots, dict):
        return
    _shares_override[0] = [str(root) for root in roots.get("shares") or [] if root]
    set_output_folder(roots.get("output_root") or None)
    _folder_grants.clear()
    for item in roots.get("grants") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2 and item[0]:
            _folder_grants[str(item[0])] = bool(item[1])
    for root in list(roots.get("allowed") or []) + [roots.get("project_dir") or ""]:
        if not root:
            continue


        for folder in dict.fromkeys((os.path.abspath(str(root)), os.path.realpath(str(root)))):
            if folder not in _allowed_roots:
                _allowed_roots.append(folder)


def note_own_paths(paths) -> None:

    for path in paths or ():
        try:
            text = os.fspath(path)
        except TypeError:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        if len(_own_paths) >= _OWN_PATHS_MAX:
            _own_paths.clear()
        full = expand_path(text.split("|", 1)[0])
        _own_paths.update({_norm(full), _norm(os.path.realpath(full))})


def _layer_folders() -> list[str]:






    try:
        current = _read_layer_folders()
    except Exception:  # noqa: BLE001
        current = list(_LAYER_ROOTS["roots"])
    return list(dict.fromkeys(current + _thread_roots))


def _keep_thread_roots(roots: list[str]) -> None:

    known = set(_thread_roots)
    new = [root for root in roots if root not in known]
    if not new:
        return
    _thread_roots.extend(new)
    del _thread_roots[:-_THREAD_ROOTS_MAX]
    _store_thread_roots()


def forget_thread_roots() -> None:




    if _thread_roots_project[0] == "":
        _thread_roots.clear()
        _store_thread_roots()
    _thread_roots.clear()
    _thread_roots_project[0] = None
    _thread_roots_keep[0] = None
    _LAYER_ROOTS.update(key=None, roots=[])


def thread_roots_saved_as(project: str, keep_layer_roots) -> None:

    if _thread_roots_keep[0] is None:
        return
    _thread_roots_project[0] = project
    _thread_roots_keep[0] = keep_layer_roots
    _store_thread_roots()


def _store_thread_roots() -> None:
    keep = _thread_roots_keep[0]
    if keep is None:
        return
    try:
        keep(list(_thread_roots))
    except Exception as exc:  # noqa: BLE001
        from .logger import log_warning

        log_warning(f"read scope: the conversation's layer folders were not stored: {exc}")


def _read_layer_folders() -> list[str]:
    from qgis.core import QgsProject, QgsProviderRegistry

    from .background import on_main_thread

    if not on_main_thread():
        return list(_LAYER_ROOTS["roots"])
    project = QgsProject.instance()
    key = (id(project), project.fileName(), project.count())
    now = time.monotonic()
    if _LAYER_ROOTS["key"] == key and now - _LAYER_ROOTS["at"] < _LAYER_ROOTS_TTL_S:
        return list(_LAYER_ROOTS["roots"])
    registry = QgsProviderRegistry.instance()
    paths: list[str] = []
    for layer in project.mapLayers().values():
        try:
            if not layer.isValid():


                continue
            path = str(registry.decodeUri(layer.providerType(), layer.source()).get("path") or "")
        except (AttributeError, RuntimeError, TypeError):
            continue
        path = local_part(path)
        if path:
            paths.append(expand_path(path))
    _settle_layer_paths(paths)
    roots: list[str] = []




    own_names = {os.path.basename(own) for own in _own_paths}
    warm_roots([full for full in paths
                if os.path.basename(_norm(full)) in own_names and _norm(full) not in _own_paths])
    own_deadline = time.monotonic() + _SETTLE_BUDGET_S
    for full in paths:
        roots.append(full)


        norm = _norm(full)
        if norm in _own_paths:
            own = True
        elif os.path.basename(norm) in own_names:
            real_own = _resolved_root(full, deadline=own_deadline, fail_closed_on_timeout=True)


            own = (not real_own) or (_norm(real_own) in _own_paths)
        else:
            own = False
        if not own and not _is_folder(full):
            roots.append(os.path.dirname(full))
    roots = list(dict.fromkeys(roots))
    _LAYER_ROOTS.update(key=key, at=now, roots=roots)
    _keep_thread_roots(roots)
    return list(roots)


def _resolve_into_cache(root: str, key: str, generation: int | None = None) -> str:
    real = resolved(root)
    with _WARM_LOCK:
        if generation is None or generation == _WARM_GENERATION[0]:
            if len(_RESOLVED) >= _RESOLVED_MAX:
                _RESOLVED.clear()
            _RESOLVED[key] = real
            if generation is not None:
                _WARMING.pop(key, None)
    return real


def _warm_submit(generation: int, key: str | None, job, *args):





    global _WARM_POOL
    with _WARM_LOCK:
        if generation != _WARM_GENERATION[0]:
            return None
        if key is not None and (key in _WARMING or key in _RESOLVED):
            from concurrent.futures import Future

            pending = _WARMING.get(key)
            if pending is None:
                pending = Future()
                pending.set_result(_RESOLVED[key])
            return pending
        if _WARM_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _WARM_POOL = ThreadPoolExecutor(max_workers=_WARM_WORKERS, thread_name_prefix="ai-agent-root-warm")
        try:
            pending = _WARM_POOL.submit(job, *args)
        except RuntimeError:
            return None
        if key is not None:
            _WARMING[key] = pending
        return pending


def warm_roots(roots, generation: int | None = None) -> None:









    with _WARM_LOCK:
        if generation is None:
            generation = _WARM_GENERATION[0]
    for root in roots or ():
        if not root:
            continue
        key = os.path.normcase(os.path.normpath(root))
        with _WARM_LOCK:
            if key in _RESOLVED or key in _WARMING:
                continue
        if _warm_submit(generation, key, _resolve_into_cache, root, key, generation) is None:
            return


def _warm_layer_path(full: str, generation: int) -> None:


    try:
        with _WARM_LOCK:
            known = _FOLDERS.get(full)
        if known is None:
            is_folder = os.path.isdir(full)
            with _WARM_LOCK:
                if generation != _WARM_GENERATION[0]:
                    return
                if len(_FOLDERS) >= _FOLDERS_MAX:
                    _FOLDERS.clear()
                _FOLDERS[full] = is_folder
                known = is_folder
        if known is not None:
            warm_roots([full if known else os.path.dirname(full)], generation)
    finally:
        with _WARM_LOCK:
            if generation == _WARM_GENERATION[0]:
                _WARMING.pop(("isdir", full), None)


def _probe_layer_paths(paths, generation: int) -> list:


    jobs = []
    for full in dict.fromkeys(paths):
        with _WARM_LOCK:
            job = _WARMING.get(("isdir", full))
        if job is None:
            job = _warm_submit(generation, ("isdir", full), _warm_layer_path, full, generation)
        if job is None:
            break
        jobs.append(job)
    return jobs





_SETTLE_BUDGET_S = 1.5


def _settle_layer_paths(paths: list[str]) -> None:










    with _WARM_LOCK:
        generation = _WARM_GENERATION[0]
        missing = [full for full in paths if full not in _FOLDERS]
    if not missing:
        return
    deadline = time.monotonic() + _SETTLE_BUDGET_S
    for job in _probe_layer_paths(missing, generation):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        with contextlib.suppress(Exception):
            job.result(timeout=remaining)


def warm_layer_roots(layers) -> None:


    try:
        from qgis.core import QgsProviderRegistry

        registry = QgsProviderRegistry.instance()
        paths = []
        for layer in layers or ():
            try:
                path = local_part(str(registry.decodeUri(layer.providerType(), layer.source()).get("path") or ""))
            except (AttributeError, RuntimeError, TypeError):
                continue
            if path:
                paths.append(expand_path(path))
        with _WARM_LOCK:
            generation = _WARM_GENERATION[0]
        _probe_layer_paths(paths, generation)
    except Exception as exc:  # noqa: BLE001
        from .logger import log_warning

        log_warning(f"Layer folders not resolved ahead: {exc}")


def forget_resolved_roots() -> None:


    global _WARM_POOL
    with _WARM_LOCK:
        _WARM_GENERATION[0] += 1
        pool, _WARM_POOL = _WARM_POOL, None
        _WARMING.clear()
        _RESOLVED.clear()
        _FOLDERS.clear()
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def _resolved_root(root: str, deadline: float | None = None,
                   fail_closed_on_timeout: bool = False) -> str:











    key = os.path.normcase(os.path.normpath(root))
    with _WARM_LOCK:
        cached = _RESOLVED.get(key)
        pending = None if cached is not None else _WARMING.get(key)
    if cached is not None:
        return cached
    if pending is not None:
        from concurrent.futures import TimeoutError as FutureTimeout
        timeout = _SETTLE_BUDGET_S if deadline is None else max(0.0, deadline - time.monotonic())
        if timeout <= 0.0:
            return "" if fail_closed_on_timeout else os.path.normpath(root)
        try:
            return pending.result(timeout=timeout)
        except FutureTimeout:


            return "" if fail_closed_on_timeout else os.path.normpath(root)
        except Exception:  # noqa: BLE001
            return _resolve_into_cache(root, key)
    return _resolve_into_cache(root, key)


def _is_folder(path: str) -> bool:


    with _WARM_LOCK:
        known = _FOLDERS.get(path)
        still_warming = known is None and ("isdir", path) in _WARMING
    if known is not None:
        return known
    if still_warming:


        return True
    result = os.path.isdir(path)
    with _WARM_LOCK:
        if len(_FOLDERS) >= _FOLDERS_MAX:
            _FOLDERS.clear()
        _FOLDERS[path] = result
    return result


def local_part(path: str) -> str:

    text = (path or "").strip()
    if text.lower().startswith("file://"):
        try:
            from qgis.PyQt.QtCore import QUrl

            text = QUrl(text).toLocalFile() or text
        except Exception:  # noqa: BLE001
            text = urllib.parse.unquote(text[7:])
    if text.lower().startswith("/vsi"):
        kind, inner = unwrap_vsi(text)
        if kind != "local":
            return ""
        text = inner.split("|", 1)[0]
    if "://" in text or not text:
        return ""
    return text


def read_roots() -> list[str]:

    if _roots_override[0] is not None:
        return list(_roots_override[0])

    roots = list(temp_roots()) + [project_dir(), tempfile.gettempdir(), _output_root]
    roots += _layer_folders() + [PLUGIN_RESOURCES] + list(_attached_files)
    try:
        from .output_paths import exports_folder, legacy_folders

        roots.append(exports_folder(make=False))
        roots += [folder for folder in legacy_folders() if os.path.isdir(folder)]
    except Exception:  # nosec B110
        pass
    profile = qgis_profile_dir()
    if profile:
        roots.append(os.path.join(profile, "python", "plugins"))
    roots += _svg_folders()



    roots = [root for root in roots if root and not too_wide(root)] + list(_user_paths) + list(_folder_grants)




    folders = {_norm(root) for root in roots}
    with _WARM_LOCK:
        covered = {
            root for root in roots
            if (_FOLDERS.get(root) is False and _norm(os.path.dirname(root)) in folders)
            or ("isdir", root) in _WARMING
        }


    covered |= {root for root in roots if _is_remote_share(root) and (_in_named_share(root) or root in _folder_grants)}
    warm_roots([root for root in roots if root not in covered])
    resolve_deadline = time.monotonic() + _SETTLE_BUDGET_S
    out: list[str] = []
    for root in roots:
        if not root:
            continue
        out.append(os.path.normpath(root))
        if root in covered:
            continue
        real = _resolved_root(root, deadline=resolve_deadline)
        if real:
            out.append(real)
    out.extend(sorted(_own_paths))
    return list(dict.fromkeys(out))


def too_wide(root: str) -> bool:

    try:
        full = os.path.normpath(os.path.abspath(root))
    except (TypeError, ValueError):
        return True
    if os.path.dirname(full) == full or refused_share(full):
        return True
    return any(path_is_under(home, full) for home in dict.fromkeys((_HOME, _resolved_root(_HOME) or _HOME)))


def _sidecar_of_attached(path: str) -> bool:

    folder, stem = _norm(os.path.dirname(path)), _norm(os.path.splitext(os.path.basename(path))[0])
    for attached in _attached_files:
        if (_norm(os.path.dirname(attached)) == folder
                and _norm(os.path.splitext(os.path.basename(attached))[0]) == stem):
            return True
    return False


def _scope_problem(expanded: str, real: str, shown: str = "") -> str | None:


    named = shown or expanded
    candidates = list(dict.fromkeys((expanded, real)))
    if any(_norm(c) in _own_paths for c in candidates) or any(_sidecar_of_attached(c) for c in candidates):
        return None
    roots = read_roots()


    if any(path_is_under(real, root) for root in roots):
        return None


    on_share = _is_remote_share(expanded)
    if not on_share and os.path.lexists(expanded) and any(
            path_is_under(_in_agent_spelling(c), work) for c in candidates for work in _AGENT_WORK_DIRS):


        return None
    if not on_share and not os.path.lexists(expanded) and not any(ch in os.path.basename(expanded) for ch in "*?["):



        drive, rest = os.path.splitdrive(expanded)
        parts = rest.replace("\\", "/").split("/")
        typo = next((part for part in parts if _is_agent_dir_name(part)
                     and part != os.path.basename(os.path.normpath(AGENT_ROOT))), "")
        if typo:
            return CodedText(f"No such file or folder: {named}.", "agent_folder_misspelled", path=named,
                             agent_folder=os.path.basename(os.path.normpath(AGENT_ROOT)), typo=typo)
        return f"No such file or folder: {named}."
    return CodedText(f"{named} is outside the project, its layers' folders and the files the user gave; the "
                     "agent does not read or list other folders of this computer.",
                     "read_outside_scope", path=named)


def _hidden_component(path: str, roots: list[str]) -> str | None:




    if any(path_is_under(path, root) for root in roots if root and not too_wide(root)):
        return None
    drive, rest = os.path.splitdrive(path)
    for part in rest.replace("\\", "/").split("/"):
        if part.startswith(".") and part not in (".", "..") and not _is_agent_dir_name(part):
            return part
    return None


def _is_style_undo_file(path: str) -> bool:








    folder, name = os.path.split(path)
    if not name.lower().endswith(".qml") or os.path.basename(folder) != "style_undo":
        return False
    accounts = os.path.dirname(os.path.dirname(folder))
    return any(_norm(accounts) == _norm(os.path.join(state, "accounts")) for state in _state_dirs())




_NOT_LOCAL_ATTRIBUTES = 0x1000 | 0x40000 | 0x400000
_ASCII_GRID_HEADER = (b"ncols", b"nrows", b"xllcorner", b"xllcenter", b"yllcorner", b"yllcenter", b"cellsize")


def _ascii_grid(path: str) -> bool:




    if not path.lower().endswith(".asc"):
        return False
    member = ""
    try:
        if not os.path.lexists(path):

            path, member = _zip_member(path)
            if not member:
                return False
        info = os.stat(path)


        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & _NOT_LOCAL_ATTRIBUTES:
            return False
        if member:
            with zipfile.ZipFile(path) as archive, archive.open(member) as fh:
                head = fh.read(64)
        else:
            with open(path, "rb") as fh:
                head = fh.read(64)
    except (OSError, KeyError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
        return False
    return head.lstrip().lower().startswith(_ASCII_GRID_HEADER)


def _zip_member(path: str) -> tuple[str, str]:

    text = path.replace("\\", "/")
    at = text.lower().find(".zip/")
    return (path[:at + 4], text[at + 5:].lstrip("/")) if at > 0 else ("", "")


def _not_there_yet(path: str) -> bool:


    if os.path.lexists(path):
        return False
    parent = os.path.dirname(path)
    while parent and not os.path.lexists(parent) and os.path.dirname(parent) != parent:
        parent = os.path.dirname(parent)
    return os.path.isdir(parent)


def _read_denied(path: str, roots: list[str], new: bool = False) -> str | None:


    if path_is_under(path, PLUGIN_RESOURCES):
        return None
    name = os.path.basename(path)
    if (_SECRET_NAME_RE.match(name) and not _ascii_grid(path)
            and not (new and name.lower().endswith(".asc") and _not_there_yet(path))):
        return f"'{name}' looks like a credential file; the agent never reads it."
    for root in _DENY_READ_DIRS + _WINDOWS_CREDENTIAL_DIRS:
        if path_is_under(path, root):
            return f"{root} holds credentials or system state; the agent never reads it."
    profile = qgis_profile_dir()






    in_plugins = (bool(profile) and path_is_under(path, os.path.join(profile, "python", "plugins"))
                  or any(path_is_under(path, folder) for folder in _svg_folders()))
    if (path_is_under(path, _LIBRARY) and not in_plugins
            and not any(path_is_under(path, ok) for ok in _LIBRARY_ALLOWED)):
        return "~/Library holds keychains and app state; the agent never reads it."
    if (profile and path_is_under(path, profile) and not in_plugins
            and not any(path_is_under(path, root) for root in roots if root and not too_wide(root))):
        return "The QGIS profile folder holds the auth database and settings; the agent never touches it."
    for state in _state_dirs():
        if path_is_under(path, state):
            return "The agent's own state folder is off limits to tools."




    if (any(path_is_under(path, root) for root in (AGENT_HOME, AGENT_ROOT))
            and not any(path_is_under(path, d) for d in _AGENT_WORK_DIRS)):
        return "The agent's own state folder is off limits to tools."
    hidden = _hidden_component(path, roots)
    if hidden:
        return f"'{hidden}' is a hidden folder or file; the agent stays out of hidden paths."
    return None


def _write_root_ok(candidates, roots: list[str]) -> bool:




    candidates = list(candidates)
    real = candidates[-1] if candidates else ""
    for path in candidates:


        if path != real and not (path[1:2] == ":" and _is_remote_share(real)
                                 and _is_remote_share(_resolved_root(path[:3]))):
            continue
        if any(path_is_under(path, root) for root in roots):
            return True
        if _is_remote_share(path) and (_in_own_share_folder(path) or _in_granted_share(path, write=True)):
            return True
    return False







_VSI_REMOTE = ("/vsicurl/", "/vsicurl_streaming/", "/vsis3/", "/vsis3_streaming/", "/vsigs/", "/vsigs_streaming/",
               "/vsiaz/", "/vsiaz_streaming/", "/vsiadls/", "/vsioss/", "/vsioss_streaming/", "/vsiswift/",
               "/vsiswift_streaming/", "/vsihdfs/", "/vsiwebhdfs/")


_VSI_ARCHIVE = ("/vsizip/", "/vsitar/", "/vsigzip/", "/vsi7z/", "/vsirar/", "/vsicrypt/")
_VSI_MEMORY = ("/vsimem/",)
_VSI_REFUSED = ("/vsistdin/", "/vsistdout/", "/vsistdin?", "/vsistdout?")


_VSI_ANY_RE = re.compile(r"(?i)^/vsi[a-z0-9_]+[/?]")
_VSI_WRAPPERS = ("/vsipmtiles/",)


def unwrap_vsi(path: str) -> tuple[str, str]:







    text = (path or "").strip()
    for _ in range(8):
        lowered = text.lower()
        if lowered.startswith(_VSI_REFUSED):
            return "refused", text
        if lowered.startswith(_VSI_REMOTE):
            return "remote", text.split("/", 2)[-1]
        if lowered.startswith(("/vsicurl?", "/vsicurl_streaming?")):
            query = urllib.parse.parse_qs(text.split("?", 1)[1])
            return "remote", (query.get("url") or [""])[0]
        if lowered.startswith(_VSI_MEMORY):


            if ".." in re.split(r"[\\/]", text):
                return "unknown", text
            return "memory", text
        if lowered.startswith("/vsisubfile/"):

            remainder = text[len("/vsisubfile/"):]
            text = remainder.split(",", 1)[1] if "," in remainder else remainder
            continue
        matched = next((prefix for prefix in _VSI_ARCHIVE + _VSI_WRAPPERS if lowered.startswith(prefix)), None)
        if matched is None:
            return ("unknown" if _VSI_ANY_RE.match(text) else "local"), text
        text = text[len(matched):]
        if text.startswith("{") and "}" in text:

            archive, _, member = text[1:].partition("}")
            text = archive + member
    return "local", text


def _is_remote_share(path: str) -> bool:



    text = path.strip()
    head = text[:2].replace("/", "\\")
    if head != "\\\\" or len(text) < 3:
        return False
    if text[:2] == "//" and not IS_WINDOWS:
        return False


    return IS_WINDOWS or text[2] not in "\\/"


def _in_own_share_folder(path: str) -> bool:












    if "qgis.core" not in sys.modules:
        return False
    from . import output_paths

    for kind in output_paths._QT_LOCATION:
        folder = output_paths.standard_folder(kind)
        if _is_remote_share(folder) and path_is_under(path, folder):
            return True
    return False


def refused_share(path: str) -> bool:









    return (isinstance(path, str) and _is_remote_share(path) and not _in_own_share_folder(path)
            and not _in_used_share(path) and not _in_named_share(path) and not _in_granted_share(path))




_shares_override: list = [None]




_named_shares: list[str] = []



_offered_shares: list[str] = []
_offered_files: list[str] = []


def note_model_text(text: str, typed: str = "") -> None:


    own = {_share_root(path) for path in typed_paths(typed, probe=False) if _is_remote_share(path)}
    _offered_shares[:] = [root for root in _offered_shares if root not in own]
    for path in typed_paths(text, probe=False):
        root = _share_root(path) if _is_remote_share(path) else ""
        if root and root not in own and root not in _offered_shares:
            _offered_shares.append(root)

    mine = {_norm(path) for path in typed_paths(typed) if not _is_remote_share(path)}
    for path in typed_paths(text):
        if not _is_remote_share(path) and _norm(path) not in mine and _norm(path) not in _offered_files:
            _offered_files.append(_norm(path))
    del _offered_shares[:-_USER_PATHS_MAX]
    del _offered_files[:-_USER_PATHS_MAX]


def _share_root(path: str) -> str:

    return ntpath.splitdrive(_share_text(path))[0]


def _share_text(path: str) -> str:


    text = ntpath.normcase(ntpath.normpath(path))
    for prefix in ("\\\\?\\unc\\", "\\\\.\\unc\\"):
        if text.startswith(prefix):
            return ntpath.normpath("\\\\" + text[len(prefix):])
    return text


def _name_share(path: str) -> None:
    text = _share_text(path)
    drive = ntpath.splitdrive(text)[0]
    if text in _named_shares or len([part for part in drive.split("\\") if part]) < 2:
        return
    if len(_named_shares) >= _USER_PATHS_MAX:
        del _named_shares[:2]
    _named_shares.append(text)


def _in_named_share(path: str) -> bool:




    text = _share_text(path)
    return any(text == root or text.startswith(root.rstrip("\\") + "\\") for root in _named_shares)


def _shares_in_use() -> list[str]:

    if _shares_override[0] is not None:
        return list(_shares_override[0])
    if "qgis.core" not in sys.modules:
        return []
    return [root for root in [project_dir()] + _layer_folders() if root and _is_remote_share(root)]


def _in_used_share(path: str) -> bool:








    return any(path_is_under(path, root) for root in _shares_in_use())



MAX_PATH = 260
_long_paths_state: bool | None = None


def long_paths_ok() -> bool:








    global _long_paths_state
    if _long_paths_state is None:
        if not IS_WINDOWS:
            _long_paths_state = True
        else:
            try:
                import ctypes

                _long_paths_state = bool(ctypes.windll.ntdll.RtlAreLongPathsEnabled())
            except Exception:  # nosec B110
                _long_paths_state = False
    return _long_paths_state


def fits_path(path: str, margin: int = 0) -> bool:






    return len(path) + margin < MAX_PATH or long_paths_ok()


def windows_path_problem(path: str, shown: str | None = None) -> str | None:







    named = path if shown is None else shown
    drive, tail = ntpath.splitdrive(path)
    if drive and not tail.startswith(("/", "\\")):
        return CodedText(f"{named} is a drive-relative Windows path.", "windows_path_drive_relative", path=named)
    for part in re.split(r"[\\/]", tail):
        if not part or part in (".", ".."):
            continue
        bad = next((c for c in part if ord(c) < 32 or c in '<>:"|?*'), None)
        if bad is not None:
            where = f" in {part!r}" if shown is None else " once its variables are expanded"
            return (f"The Windows path {named} holds {bad!r}{where}, and Windows allows no {bad!r} "
                    "in a file or folder name.")
        if part != part.rstrip(" ."):
            return "Windows path components must not end with a space or a dot."
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]", stem):
            return CodedText("The Windows path names a reserved device.", "windows_reserved_device",
                             name=part if shown is None else named)
    return None


def validate_read(path: str) -> str | None:







    return validate_path(path, scoped=True)


def _behind_gdal_driver(path: str) -> str | None:





    name, colon, rest = path.partition(":")
    if not colon or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,15}", name):
        return None
    try:
        from osgeo import gdal
    except ImportError:
        return None
    driver = gdal.GetDriverByName(name)
    if driver is None or driver.GetMetadataItem("DMD_CONNECTION_PREFIX"):
        return None
    if rest.startswith('"'):
        inner = rest[1:].split('"', 1)[0]
    else:
        drive, tail = ntpath.splitdrive(rest)
        inner = drive + tail.split(":", 1)[0]

    return inner if re.match(r"([A-Za-z]:)?[\\/]", inner) else None


def validate_path(path: str, write: bool = False, overwrite: bool | None = None,
                   overwrite_remedy: str | None = None, scoped: bool = False) -> str | None:











    if not isinstance(path, str) or not path.strip():
        return "The path is empty."
    if "\x00" in path:
        return "The path contains a null byte."
    if path.startswith(("http://", "https://")):
        return None
    if path.lower().startswith("/vsi"):
        kind, inner = unwrap_vsi(path)
        if kind == "refused":
            return "The agent does not read from or write to the standard streams."
        if kind == "unknown":
            return CodedText("The agent does not open this GDAL virtual path.", "gdal_virtual_path_refused", path=path)
        if kind in ("remote", "memory"):
            return None

        path = inner.split("|", 1)[0] or inner
    else:
        inner = _behind_gdal_driver(path)
        if inner is not None:


            path, overwrite = inner, None if overwrite is False else overwrite
    if refused_share(path):








        return CodedText("A path on another machine (\\\\host\\share) is not written or read by the agent.",
                         "network_share_refused")
    expanded = expand_path(path)

    shown = expanded if os.path.expandvars(path or "") == (path or "") else path


    if refused_share(expanded):
        return CodedText("The expanded path is a network share.", "network_share_refused")
    lead = expand_leading_env(path)
    if os.path.expandvars(lead) != lead:


        return CodedText(f"{path} names an environment variable, which the agent does not expand. "
                         "Write the folder out in full.", "path_variable", path=path)
    if IS_WINDOWS:
        reason = windows_path_problem(path) or windows_path_problem(expanded, shown=path)
        if reason:
            return reason
        if write:
            from .output_paths import posix_root_problem

            reason = posix_root_problem(path)
            if reason:
                return reason



        if write and len(expanded) >= MAX_PATH and not long_paths_ok():
            return CodedText(f"The path is {len(expanded)} characters and Windows stops this process at "
                             f"{MAX_PATH}.", "windows_path_too_long", length=len(expanded), limit=MAX_PATH)
    try:


        real = expanded if _is_remote_share(expanded) else os.path.realpath(expanded)
    except Exception:
        real = expanded
    if not write and all(_is_style_undo_file(c) for c in (expanded, real)):
        return None
    roots = _explicit_roots()
    for candidate in dict.fromkeys((expanded, real)):
        reason = _read_denied(candidate, roots, new=write)
        if reason:
            return reason
    if not write:
        return _scope_problem(expanded, real, shown) if scoped else None



    profile = qgis_profile_dir()
    plugins = [os.path.join(profile, "python", "plugins")] if profile else []
    for candidate in dict.fromkeys((expanded, real)):
        if not _INSTALL_DIRS:
            _INSTALL_DIRS.extend(_install_dirs())
        for root in (_DENY_WRITE_DIRS + [d for d in _WINDOWS_SYSTEM if d] + _WINDOWS_WRITE_DENIED + _INSTALL_DIRS
                     + plugins):





            allowed = [] if root == _PLUGIN_DIR or root in plugins else _WRITE_ALLOWED_UNDER_DENIED + [
                r for r in roots if r and not too_wide(r)]
            if path_is_under(candidate, root) and not any(path_is_under(candidate, ok) for ok in allowed):




                return CodedText(f"{shown} is under {root}, a system or application folder.",
                                 "write_system_folder", path=shown, root=root)
    if not _write_root_ok(dict.fromkeys((expanded, real)), roots):
        return CodedText(f"{shown} is outside the folders the agent writes to. A folder the user names in the chat "
                         "gets a card that lets them allow writing there.", "write_scope", path=shown)
    if overwrite is False and os.path.isfile(real):
        if not overwrite_remedy:
            return CodedText(f"{shown} already exists.", "file_exists", path=shown)
        return f"{shown} already exists. {overwrite_remedy}"
    return None


def safe_open(path: str, mode: str = "r", *args, **kwargs):
    writing = any(flag in mode for flag in "wax+")
    error = validate_path(path, write=writing, overwrite=False if writing else None)
    if error:
        raise PermissionError(error)


    if "b" not in mode and len(args) < 2:
        kwargs.setdefault("encoding", "utf-8")
    return open(expand_path(path), mode, *args, **kwargs)


def safe_read_text(path: str, encoding: str = "utf-8", max_chars: int = 200_000) -> str:
    error = validate_read(path)
    if error:
        raise PermissionError(error)
    with open(expand_path(path), encoding=encoding, errors="replace") as handle:
        return handle.read(max(0, min(int(max_chars), 200_000)))


def remember_user_text(text: str, offered: bool = False) -> None:












    if offered:
        return
    remember_user_hosts(text)
    for path in typed_paths(text):
        if _is_remote_share(path) or _names_folder(path) or _norm(path) in _offered_files:
            continue
        if len(_user_paths) >= _USER_PATHS_MAX:
            del _user_paths[:2]
        for spelling in dict.fromkeys((path, os.path.realpath(path))):
            if spelling not in _user_paths:
                _user_paths.append(spelling)
        _allow_typed_file_folder(path)


def _allow_typed_file_folder(path: str) -> None:


    folder = os.path.dirname(path)
    if (folder and folder not in _allowed_roots and not too_wide(folder) and os.path.isfile(path)
            and not _read_denied(folder, [])):
        _allowed_roots.append(folder)





_folder_grants: dict[str, bool] = {}
_SHARE_FILE_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _grant_spelling(path: str) -> str:
    text = str(path or "").strip()
    return ntpath.normpath(text) if _is_remote_share(text) else expand_path(text)


def _in_share(path: str, root: str) -> bool:
    text, folder = _share_text(path), _share_text(root)
    return text == folder or text.startswith(folder.rstrip("\\") + "\\")


def _in_granted_share(path: str, write: bool = False) -> bool:

    return any(_in_share(path, root) for root, can_write in _folder_grants.items()
               if _is_remote_share(root) and (can_write or not write))


def _names_folder(path: str) -> bool:

    try:
        return os.path.isdir(path)
    except (OSError, ValueError):
        return False


def _share_folder(path: str) -> str:


    text = ntpath.normpath(path)
    if _SHARE_FILE_RE.search(ntpath.basename(text)):
        text = ntpath.dirname(text).rstrip("\\")
    return text if len([part for part in ntpath.splitdrive(text)[0].split("\\") if part]) >= 2 else ""


_grants_listener = None


def on_grants_changed(listener) -> None:

    global _grants_listener
    _grants_listener = listener


def _grants_changed() -> None:
    if _grants_listener is not None:
        _grants_listener()


def folder_grants() -> list[tuple[str, bool]]:

    return list(_folder_grants.items())


def set_folder_grants(grants) -> None:


    _folder_grants.clear()
    for item in grants or ():
        try:
            folder, write = item
        except (TypeError, ValueError):
            continue
        folder = _grant_spelling(str(folder))


        if folder and not _device_spelling(folder):
            _folder_grants[folder] = bool(write) and (_is_remote_share(folder) or not too_wide(folder)
                                                      or bool(re.fullmatch(r"[A-Za-z]:[\\/]?", folder)))


def _may_write_in(folder: str) -> bool:


    if _is_remote_share(folder) or not too_wide(folder):
        return True
    real = _resolved_root(folder)
    return bool(real) and _norm(real) != _norm(folder) and (_is_remote_share(real) or not too_wide(real))


def _device_spelling(path: str) -> bool:


    text = str(path or "").strip().replace("/", "\\")
    return text[:4] in ("\\\\?\\", "\\\\.\\") and text[4:8].upper() != "UNC\\"


def grant_folder(path: str, write: bool, quiet: bool = False) -> str:

    folder = _grant_spelling(path)
    if not folder or _device_spelling(folder) or (not _is_remote_share(folder) and _read_denied(folder, [])):
        return ""

    _folder_grants[folder] = bool(write) and _may_write_in(folder)
    if not quiet:
        _grants_changed()
    return folder


def revoke_folder(path: str, quiet: bool = False) -> None:

    folder = _grant_spelling(path)
    share = _is_remote_share(folder)
    _folder_grants.pop(folder, None)

    def under(entry: str) -> bool:
        if share or _is_remote_share(entry):
            return share and _is_remote_share(entry) and _in_share(entry, folder)
        return path_is_under(entry, folder) or path_is_under(entry, _resolved_root(folder) or folder)

    for store in (_user_paths, _attached_files, _allowed_roots, _named_shares):
        store[:] = [entry for entry in store if not under(entry)]
    kept = [entry for entry in _thread_roots if not under(entry)]
    if len(kept) != len(_thread_roots):
        _thread_roots[:] = kept
        _LAYER_ROOTS["key"] = None
        _store_thread_roots()
    if not quiet:
        _grants_changed()


def pending_folders(text: str, offered: bool = False) -> list[str]:








    paths = typed_paths(text)
    shares = [path for path in paths if _is_remote_share(path)]
    out: list[str] = []
    roots = None
    for path in paths:
        if _is_remote_share(path):
            if offered or any(path != other and path.startswith(other + " ") for other in shares):
                continue
            folder = _share_folder(path)
            if (not folder or _share_root(folder) in _offered_shares or _in_granted_share(folder)
                    or _in_used_share(folder) or _in_named_share(folder)):
                continue
        else:
            if not _names_folder(path):
                continue
            folder = _grant_spelling(path)
            if roots is None:
                roots = [r for r in read_roots() if r not in _user_paths]
            if any(path_is_under(folder, root) for root in roots):
                continue
            if _read_denied(folder, []):
                continue
        if folder not in out:
            out.append(folder)
    return out





_PATH_START_RE = re.compile(r"(file:///?|~[\\/]|[A-Za-z]:[\\/]|\\\\(?=[^\\\s])|/(?=[^\s/]))")
_PATH_OPENERS = "\"'([<`"
_PATH_END_CHARS = ".,;:!?)]}>\"'`"


def _wide_punctuation(ch: str) -> bool:

    return ord(ch) > 127 and unicodedata.category(ch).startswith("P")


def _path_cuts(rest: str) -> list[int]:




    cuts = [i for i, ch in enumerate(rest) if ch.isspace() or ch in ",;" or _wide_punctuation(ch)]
    return [*cuts, len(rest)]


def _trimmed(candidate: str) -> str:
    end = len(candidate)
    while end and (candidate[end - 1] in _PATH_END_CHARS or _wide_punctuation(candidate[end - 1])):
        end -= 1
    return candidate[:end]


def _inside_folder_name(share: str, longer: str) -> bool:


    if len(longer) <= len(share) or not longer.startswith(share) or longer[len(share)] == "\\":
        return False
    slash = longer.find("\\", len(share))
    if slash < 0:
        return False
    start = _PATH_START_RE.search(longer, len(share))
    return start is None or start.start() > slash


def typed_paths(text: str, probe: bool = True) -> list[str]:








    found: list[str] = []
    for match in _PATH_START_RE.finditer(text or ""):
        start = match.start(1)
        opener = text[start - 1] if start else ""
        if opener and not (opener.isspace() or opener in _PATH_OPENERS or _wide_punctuation(opener)):
            continue
        rest = text[start:].split("\n", 1)[0]
        closer = {'"': '"', "'": "'", "`": "`", "<": ">", "(": ")", "[": "]"}.get(opener)
        quoted = bool(closer and closer in rest)
        if quoted:

            rest = rest[:rest.index(closer)]
        cuts = _path_cuts(rest)
        head = local_part(_trimmed(rest[:cuts[0]])) if rest.lower().startswith("file:") else ""
        if _is_remote_share(head):


            whole = local_part(rest)
            rest = ntpath.normpath(whole if _is_remote_share(whole) else head)
            cuts = _path_cuts(rest)
        if _is_remote_share(rest):


            shares = [_trimmed(rest)] if quoted else [_trimmed(rest[:cut]) for cut in cuts[:12]]
            for share in shares:


                if not _is_remote_share(share) or any(_inside_folder_name(share, longer) for longer in shares):
                    continue
                full = ntpath.normpath(share)
                if full not in found:
                    found.append(full)
            continue
        chosen = ""
        for cut in cuts[:24][::-1] if probe else ():
            candidate = _trimmed(rest[:cut])
            local = local_part(candidate) if candidate.lower().startswith("file:") else candidate
            if local and not local.replace("/", "\\").startswith("\\\\") and os.path.exists(expand_path(local)):
                chosen = local
                break
        if not chosen:
            first = _trimmed(rest[:cuts[0]])
            chosen = local_part(first) if first.lower().startswith("file:") else first
        if chosen:
            full = expand_path(chosen)
            if full not in found:
                found.append(full)
    return found


def vouched_for_thread(thread_id, layer_roots=(), keep_layer_roots=None, project=None) -> None:












    other = vouched_hosts_for(thread_id)
    if other or project != _thread_roots_project[0]:
        _thread_roots.clear()
        _thread_roots.extend(str(root) for root in list(layer_roots or ())[-_THREAD_ROOTS_MAX:]
                             if isinstance(root, str) and root)
        _LAYER_ROOTS["key"] = None
    _thread_roots_project[0] = project
    _thread_roots_keep[0] = keep_layer_roots if thread_id else None
    if thread_id:
        _layer_folders()

