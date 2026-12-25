# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import functools
import os
import re
import sys
import time

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"





_FILE_OP_PAUSES_S = (0.05, 0.1, 0.2, 0.3, 0.5, 0.85)





_TRANSIENT_WINERRORS = frozenset((5, 32, 33, 145, 1224))


def is_remote_or_device(path: str) -> bool:




    return str(path or "").lstrip()[:2].replace("/", "\\") == "\\\\"


@functools.lru_cache(maxsize=1)
def _drive_type():

    import ctypes

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
    query.argtypes = [ctypes.c_wchar_p]
    query.restype = ctypes.c_uint
    return query


def is_mapped_drive(path: str) -> bool:






    if sys.platform != "win32":
        return False
    root = os.path.splitdrive(path)[0]
    if not root or root.startswith(("\\\\", "//")):
        return False
    try:
        return _drive_type()(root + "\\") == 4
    except Exception:
        return False


def is_remote_path(path: str) -> bool:

    return is_remote_or_device(path) or is_mapped_drive(path)


def is_remote_target(path: str) -> bool:

    return is_remote_or_device(path) or is_remote_path(os.path.abspath(path))


def _is_transient(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    return getattr(exc, "winerror", None) in _TRANSIENT_WINERRORS


def is_transient_refusal(exc: BaseException) -> bool:



    return IS_WINDOWS and getattr(exc, "winerror", None) in (32, 33, 1224)


def file_error_kind(exc: BaseException, path: str = "") -> tuple[str, int | None]:






    import errno
    import sqlite3

    winerror = getattr(exc, "winerror", None)
    code = winerror if isinstance(winerror, int) else getattr(exc, "errno", None)
    code = code if isinstance(code, int) else None
    if isinstance(exc, TimeoutError):
        return "timeout", code
    if isinstance(exc, InterruptedError):
        return "stopped", code
    if isinstance(exc, sqlite3.Error):
        text = str(exc).lower()

        if "locked" in text or "busy" in text:
            return "sqlite_locked", None

        return str(getattr(exc, "sqlite_errorname", "") or "sqlite_error").lower(), None
    if winerror in (32, 33):
        return "held_open", code
    if winerror == 1224:
        return "mapped_open", code
    if isinstance(exc, PermissionError) or winerror == 5:
        try:
            read_only = bool(path) and os.path.exists(path) and not os.access(path, os.W_OK)
        except (OSError, ValueError):
            read_only = False
        return ("read_only" if read_only else "access_denied"), code
    if isinstance(exc, FileNotFoundError):
        return "not_found", code
    if getattr(exc, "errno", None) == errno.ENOSPC:
        return "disk_full", code
    if getattr(exc, "errno", None) == errno.EROFS:
        return "read_only", code
    if winerror == 3 or getattr(exc, "errno", None) == errno.ENAMETOOLONG:
        return "path_too_long", code
    return type(exc).__name__.lower()[:32], code



THIS_PROCESS = "this QGIS"


def file_holders(paths) -> list[str]:






    if not IS_WINDOWS:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class _Process(ctypes.Structure):
            _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME)]

        class _Info(ctypes.Structure):
            _fields_ = [("process", _Process), ("app", wintypes.WCHAR * 256), ("service", wintypes.WCHAR * 64),
                        ("kind", ctypes.c_int), ("status", wintypes.ULONG), ("session", wintypes.DWORD),
                        ("restartable", wintypes.BOOL)]

        rm = ctypes.WinDLL("rstrtmgr", use_last_error=True)
        rm.RmStartSession.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.LPWSTR]
        rm.RmRegisterResources.argtypes = [wintypes.DWORD, wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR),
                                           wintypes.UINT, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p]
        rm.RmGetList.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT),
                                 ctypes.POINTER(_Info), ctypes.POINTER(wintypes.DWORD)]
        rm.RmEndSession.argtypes = [wintypes.DWORD]
        for call in (rm.RmStartSession, rm.RmRegisterResources, rm.RmGetList, rm.RmEndSession):
            call.restype = wintypes.DWORD
        files = [os.path.abspath(str(path)) for path in ([paths] if isinstance(paths, str) else paths) if path]
        session = wintypes.DWORD(0)
        if not files or rm.RmStartSession(ctypes.byref(session), 0, ctypes.create_unicode_buffer(33)):
            return []
        try:
            if rm.RmRegisterResources(session, len(files), (wintypes.LPCWSTR * len(files))(*files), 0, None, 0, None):
                return []
            needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
            code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            if code != 234 or not needed.value:
                return []
            infos = (_Info * needed.value)()
            count = wintypes.UINT(needed.value)
            if rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons)):
                return []
            names = [THIS_PROCESS if info.process.pid == os.getpid() else (info.app or f"process {info.process.pid}")
                     for info in infos[:count.value]]
            return list(dict.fromkeys(names))
        finally:
            rm.RmEndSession(session)
    except Exception:  # nosec B110
        return []



_SYNCED_FOLDERS = ("onedrive", "dropbox", "google drive", "googledrive", "my drive", "mon drive", "meu drive",
                   "mi unidad", "meine ablage", "il mio drive", "mój dysk", "icloud drive", "iclouddrive",
                   "com~apple~clouddocs")


def in_synced_folder(path: str) -> bool:

    parts = str(path or "").replace("\\", "/").lower().split("/")
    return any(part == name or part.startswith(name + " -") or part.startswith(name + "-")
               for part in parts for name in _SYNCED_FOLDERS)


def retry_file_op(op, *args):





    if not IS_WINDOWS:
        return op(*args)
    for pause in _FILE_OP_PAUSES_S:
        try:
            return op(*args)
        except OSError as exc:
            if not _is_transient(exc):
                raise
            time.sleep(pause)
    return op(*args)


_LEADING_WINDOWS_VAR = re.compile(r"^%([A-Za-z_][A-Za-z0-9_()]*)%(?=[\\/]|$)")
_ABSOLUTE_FOLDER_RE = re.compile(r"^(?:[A-Za-z]:(?:[\\/]|$)|\\\\[^\\/])")


def expand_leading_env(text: str) -> str:







    if not (IS_WINDOWS and isinstance(text, str)):
        return text
    match = _LEADING_WINDOWS_VAR.match(text)
    if match is None:
        return text
    value = os.environ.get(match.group(1), "")
    if re.match(r"^[\\/][^\\/]", value):
        value = os.environ.get("SYSTEMDRIVE", "C:") + value
    if not _ABSOLUTE_FOLDER_RE.match(value) or "://" in value:
        return text
    return value + text[match.end():]


def _home_patterns(home: str) -> tuple:


    if len(home) <= 3 or home == "~":
        return ()
    from urllib.parse import quote

    forward = home.replace("\\", "/")
    doubled = home.replace("\\", "\\\\")
    encoded = quote(forward, safe="/:")




    parts = [p for p in re.split(r"[\\/]+", home) if p]
    lead = r"[\\/]" if home[0] in "\\/" else ""
    pattern = lead + r"[\\/]+".join(
        "(?:" + "|".join(re.escape(v) for v in sorted({p, quote(p, safe=":")}, key=len, reverse=True)) + ")"
        for p in parts
    )

    hide = re.compile(r"(?i)(?<![\w.~-])(?:" + pattern + r")(?=[/\\\s\"'|,;)\]]|$)")
    name = os.path.basename(forward.rstrip("/"))

    needles = tuple({name.lower(), quote(name).lower()})
    return hide, needles, forward, doubled, encoded


_HOME = _home_patterns(os.path.expanduser("~"))


_TILDE_RE = re.compile(r"~(?=[/\\])")
_SLASH_PREFIX_RE = re.compile(r"(?i)(?:/vsi[a-z0-9_]+/|file:/{1,3})$")
_DRIVER_PREFIX_RE = re.compile(r"(?:^|[^\w])[A-Za-z][A-Za-z0-9_]+:$")


def hide_home(text: str) -> str:





    if not _HOME or not text:
        return text
    lowered = text.lower()
    if not any(needle in lowered for needle in _HOME[1]):
        return text
    return _HOME[0].sub("~", text)


def restore_home(text: str) -> str:







    if not _HOME or "~" not in text:
        return text
    if text == "~":
        return _HOME[2]

    def put_back(match):
        before = text[max(0, match.start() - 16):match.start()]
        prev = before[-1:]
        if prev == "/" and _SLASH_PREFIX_RE.search(before):
            return _HOME[4] if "file:" in before.lower() else _HOME[2]
        if prev == ":" and _DRIVER_PREFIX_RE.search(before):
            return _HOME[2]
        if prev and (prev.isalnum() or prev in "_~.-:%/"):
            return "~"
        return _HOME[3] if text.startswith("\\\\", match.end()) else _HOME[2]
    return _TILDE_RE.sub(put_back, text)


def qgis_version() -> str:

    try:
        from qgis.core import Qgis

        return str(Qgis.QGIS_VERSION).split("-")[0]
    except Exception:  # nosec B110  # noqa: BLE001
        return ""


_PLUGIN_VERSION: list[str] = []
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))



PLUGIN_FOLDERS = ("AI_Agent", "QGIS_AI-Agent-Team", "QGIS_AI-Agent", "QGIS_AI_Agent", "qgis_ai_agent")


def is_own_folder(folder: str) -> bool:

    return bool(folder) and (folder in PLUGIN_FOLDERS or folder == os.path.basename(PLUGIN_ROOT))


def plugin_version() -> str:



    if not _PLUGIN_VERSION:
        version = ""
        try:
            with open(os.path.join(PLUGIN_ROOT, "metadata.txt"), encoding="utf-8") as handle:
                for line in handle:
                    if line.strip().lower().startswith("version="):
                        version = line.split("=", 1)[1].strip()
                        break
        except OSError:
            pass
        _PLUGIN_VERSION.append(version or "unknown")
    return _PLUGIN_VERSION[0]


def resolved(path: str) -> str:








    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return os.path.abspath(path)



CLOSED_WITH_A_LAYER: list = []


def release_pooled_handles(layer, rasters: bool = False) -> None:












    if not IS_WINDOWS:
        return
    for close in CLOSED_WITH_A_LAYER:
        close()
    try:
        if layer.providerType() not in (("ogr", "gdal") if rasters else ("ogr",)):
            return
        provider = layer.dataProvider()
        if provider is not None:
            provider.reloadData()
    except Exception:  # nosec B110
        pass


def remove_quietly(path: str) -> bool:

    try:
        retry_file_op(os.remove, path)
    except FileNotFoundError:
        pass
    except OSError:
        return not os.path.lexists(path)
    return True


def remove_tree(path: str) -> list:






    import shutil
    import stat

    failed = []

    def attempt(func, target):


        if failed:
            func(target)
        else:
            retry_file_op(func, target)

    def on_error(func, target, _exc):
        if func not in (os.remove, os.unlink, os.rmdir):
            failed.append(target)
            return
        try:
            if not os.lstat(target).st_mode & stat.S_IWRITE:
                os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        try:
            attempt(func, target)
        except FileNotFoundError:
            pass
        except OSError:
            failed.append(target)

    if not os.path.lexists(path):
        return failed
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=on_error)
            else:
                shutil.rmtree(path, onerror=on_error)
        else:
            retry_file_op(os.remove, path)
    except FileNotFoundError:
        pass
    except OSError:
        failed.append(path)
    return failed


def _windows_memory_counters():

    try:
        import ctypes
        import ctypes.wintypes as wintypes

        class _Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)



        get_handle = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
        get_handle.restype = wintypes.HANDLE


        query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        query.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
        query.restype = wintypes.BOOL

        if not query(get_handle(), ctypes.byref(counters), counters.cb):
            return None
        return counters
    except Exception:
        return None


def working_set_mb() -> float | None:

    counters = _windows_memory_counters() if IS_WINDOWS else None
    return round(counters.WorkingSetSize / (1024 * 1024), 1) if counters is not None else None


def peak_memory_mb() -> float | None:





    if IS_WINDOWS:
        counters = _windows_memory_counters()
        return round(counters.PeakWorkingSetSize / (1024 * 1024), 1) if counters is not None else None

    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        rss = rss / (1024 * 1024) if IS_MACOS else rss / 1024
        return round(rss, 1)
    except Exception:
        return None



_REDUCED_MOTION = [-10.0, False]
_REDUCED_MOTION_TTL_S = 2.0


def _read_reduced_motion() -> bool:
    try:
        import ctypes

        if IS_WINDOWS:
            import ctypes.wintypes as wintypes



            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
            user32.SystemParametersInfoW.restype = wintypes.BOOL
            animated = wintypes.BOOL(1)
            spi_getclientareaanimation = 0x1042
            if not user32.SystemParametersInfoW(spi_getclientareaanimation, 0, ctypes.byref(animated), 0):
                return False
            return not animated.value
        if IS_MACOS:
            import ctypes.util

            cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
            cf.CFStringCreateWithCString.restype = ctypes.c_void_p
            cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
            cf.CFPreferencesGetAppBooleanValue.restype = ctypes.c_ubyte
            cf.CFPreferencesGetAppBooleanValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                           ctypes.POINTER(ctypes.c_ubyte)]
            cf.CFRelease.argtypes = [ctypes.c_void_p]
            utf8 = 0x08000100
            key = cf.CFStringCreateWithCString(None, b"reduceMotion", utf8)
            domain = cf.CFStringCreateWithCString(None, b"com.apple.universalaccess", utf8)
            try:
                found = ctypes.c_ubyte(0)
                value = cf.CFPreferencesGetAppBooleanValue(key, domain, ctypes.byref(found))
                return bool(found.value and value)
            finally:
                cf.CFRelease(key)
                cf.CFRelease(domain)
    except Exception:
        return False
    return False


def prefers_reduced_motion() -> bool:


    now = time.monotonic()
    if now - _REDUCED_MOTION[0] > _REDUCED_MOTION_TTL_S:
        _REDUCED_MOTION[:] = [now, _read_reduced_motion()]
    return _REDUCED_MOTION[1]


_OS_INFO = None


def os_info() -> tuple:







    global _OS_INFO
    if _OS_INFO is not None:
        return _OS_INFO
    system = release = machine = ""
    try:
        if IS_WINDOWS:
            system = "Windows"
            ver = sys.getwindowsversion()



            major, minor, build = (tuple(getattr(ver, "platform_version", ()) or ())
                                   or (ver.major, ver.minor, ver.build))[:3]
            if major == 10 and build >= 22000:
                release = "11"
            elif major == 10:
                release = "10"
            else:
                release = f"{major}.{minor}"

            machine = (os.environ.get("PROCESSOR_ARCHITEW6432")
                       or os.environ.get("PROCESSOR_ARCHITECTURE") or "")
        else:
            import platform
            system, release, machine = platform.system(), platform.release(), platform.machine()
    except Exception:  # nosec B110
        system = system or ("Darwin" if IS_MACOS else sys.platform)
    _OS_INFO = (system, release, machine)
    return _OS_INFO


def os_label() -> str:

    system, release, _machine = os_info()
    return f"{system} {release}".strip()


def contact_versions() -> dict:



    system, release, _machine = os_info()
    if system == "Darwin":
        import platform

        release = platform.mac_ver()[0] or release
        system = "macOS"
    found = report_versions("plugin_version", "qgis_version")
    readable = f"{system} {release}".strip()
    return {**found, "os": readable} if readable else found


def report_versions(*keys: str) -> dict:


    system, release, machine = os_info()
    python = ".".join(str(part) for part in sys.version_info[:3])
    found = {"plugin_version": plugin_version(), "qgis_version": qgis_version(), "os": system,
             "os_version": release, "arch": machine, "python_version": python}
    return {key: value for key, value in found.items() if value and (not keys or key in keys)}
