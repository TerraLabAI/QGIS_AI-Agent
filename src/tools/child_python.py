# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

import json
import os
import re
import shutil
import signal
import site
import sys
import threading

from ..core.host_platform import IS_WINDOWS
from ..core.logger import log_warning
from ..core.policy import AGENT_HOME


class SpareChild:


    def __init__(self, name: str):
        self.name = name
        self.lock = threading.Lock()
        self.held: list = []
        self.generation = object()
        self._starting = False

    def start(self, create, discard, *, generation=None, background=True) -> None:
        with self.lock:
            if self.held or self._starting or (generation is not None and generation is not self.generation):
                return
            ticket = self.generation
            self._starting = True

        def launch():
            child = None
            try:
                child = create(ticket)
            finally:
                with self.lock:
                    if self.generation is ticket:
                        self._starting = False
                        if child is not None:
                            self.held.append(child)
                            child = None

                if child is not None:
                    discard(child[0], child[1])

        if not background:
            launch()
            return
        try:
            threading.Thread(target=launch, name=self.name, daemon=True).start()
        except (RuntimeError, OSError) as exc:
            with self.lock:
                if self.generation is ticket:
                    self._starting = False
            log_warning(f"{self.name} did not start: {exc}")

    def take(self, *, generation=None, shutdown=False):
        with self.lock:
            if shutdown:
                self.generation = object()
                self._starting = False
            elif generation is not None and generation is not self.generation:
                return None
            return self.held.pop() if self.held else None


def read_json(path: str) -> dict:

    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _tail(path: str, limit: int = 1_500) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - limit))
            return " ".join(handle.read().decode("utf-8", "replace").split())[-limit:]
    except OSError:
        return ""




_WINDOWS_EXITS = {
    0xC0000005: "access violation",
    0xC0000409: "fail-fast: abort() in native code, or a stack buffer overrun",
    0xC0000374: "heap corruption",
    0xC00000FD: "stack overflow",
    0xC0000017: "out of memory",
    0xC000001D: "illegal instruction",
    0xC0000135: "a DLL was not found",
    0xC0000139: "a DLL lacks a function another one needs",
    0xC000007B: "a DLL built for another architecture",
    0xC0000142: "a DLL failed to initialise",
    0xC000013A: "stopped by Ctrl+C or a closed console",
    0xC0000420: "assertion failure",
    0xE06D7363: "uncaught C++ exception",
}


def exit_name(code) -> str:

    if not isinstance(code, int) or 0 <= code < 0xC0000000:
        return ""
    if code < 0:
        try:
            return signal.Signals(-code).name
        except ValueError:
            return f"signal {-code}"
    name = _WINDOWS_EXITS.get(code & 0xFFFFFFFF)
    return f"0x{code & 0xFFFFFFFF:08X}" + (f" {name}" if name else "")


def ended_without_result(code, log_path: str, limit: int) -> str:

    name = exit_name(code)
    tail = _tail(log_path, limit)
    return ("The separate QGIS ended without a result" + (f" (exit code {name})" if name else "")
            + (f": {tail}" if tail else "."))


def usable_python(path: str) -> bool:







    if not path or not os.path.isfile(path):
        return False
    parts = os.path.abspath(path).lower().replace("\\", "/").split("/")
    return "windowsapps" not in parts


def _qgis_python() -> str:

    from qgis.core import QgsApplication

    versioned = f"python{sys.version_info.major}.{sys.version_info.minor}"
    app_dir = QgsApplication.applicationDirPath()
    candidates = [
        sys.executable,
        os.path.join(app_dir, versioned),
        os.path.join(app_dir, "python3"),
        os.path.join(app_dir, "python.exe"),



        os.path.join(sys.prefix, "python.exe"),
        os.path.join(sys.exec_prefix, "python.exe"),
    ]
    for candidate in candidates:
        if usable_python(candidate) and os.path.basename(candidate).lower().startswith("python"):
            return candidate
    for name in (versioned, "python3", "python"):
        found = shutil.which(name)
        if usable_python(found):
            return found
    return ""







_QT_PLATFORM = "windows" if IS_WINDOWS else "offscreen"


def _python_home(python_executable: str, frameworks: str) -> str:








    name = os.path.basename(python_executable)
    version = (name[len("python"):] if name.startswith("python3.")
               else f"{sys.version_info.major}.{sys.version_info.minor}")
    for home in (frameworks, sys.base_prefix, sys.prefix):
        if home and os.path.isdir(os.path.join(home, "lib", f"python{version}", "encodings")):
            return home
    return ""


def _qgis_package_parent() -> list:

    try:
        import qgis

        return [os.path.dirname(os.path.dirname(os.path.abspath(qgis.__file__)))]
    except Exception:  # noqa: BLE001
        return []


def _module_paths() -> list:

    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32EnumProcessModulesEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                                ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
        k32.GetModuleFileNameW.argtypes = (ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD)
        handles = (ctypes.c_void_p * 4096)()
        needed = wintypes.DWORD()
        if not k32.K32EnumProcessModulesEx(k32.GetCurrentProcess(), handles, ctypes.sizeof(handles),
                                           ctypes.byref(needed), 3):
            return []
        name = ctypes.create_unicode_buffer(1024)
        paths = []
        for handle in handles[:min(needed.value // ctypes.sizeof(ctypes.c_void_p), len(handles))]:
            length = k32.GetModuleFileNameW(handle, name, 1024)
            if length:
                paths.append(name.value[:length])
        return paths
    except Exception:  # noqa: BLE001
        return []


_DLL_PATHS: dict = {}


def _dll_search_path(path_value: str) -> str:













    if path_value in _DLL_PATHS:
        return _DLL_PATHS[path_value]
    modules = _module_paths()
    if not modules:
        return path_value
    system = os.path.normcase(os.path.abspath(os.environ.get("SYSTEMROOT") or r"C:\Windows"))

    def under_system(folder: str) -> bool:
        return folder == system or folder.startswith(system + os.sep)

    entries = [entry.strip().strip('"') for entry in path_value.split(os.pathsep)]
    folders = [os.path.normcase(os.path.abspath(entry)) if entry and not entry.startswith(("\\\\", "//"))
               else "" for entry in entries]
    loaded_from = {os.path.normcase(os.path.dirname(os.path.abspath(module))) for module in modules}
    own = {folder for folder in folders if folder in loaded_from and not under_system(folder)}
    names = {os.path.basename(module).lower() for module in modules
             if os.path.normcase(os.path.dirname(os.path.abspath(module))) in own
             or under_system(os.path.normcase(os.path.dirname(os.path.abspath(module))))}
    for folder in own:
        try:
            names.update(entry.lower() for entry in os.listdir(folder))
        except OSError:
            pass
    names = {name for name in names if name.endswith(".dll")}
    kept: list = []
    for _entry, folder in zip(entries, folders):
        if not folder or folder in kept:
            continue
        if folder not in own and not under_system(folder):
            try:
                if any(name.lower() in names for name in os.listdir(folder)):
                    continue
            except OSError:
                continue
        kept.append(folder)
    _DLL_PATHS[path_value] = answer = os.pathsep.join(kept)
    return answer


def _windows_child(environment: dict) -> None:

    environment["PATH"] = _dll_search_path(environment.get("PATH", ""))
    if not environment.get("QGIS_PREFIX_PATH"):


        try:
            from qgis.core import QgsApplication

            prefix = QgsApplication.prefixPath()
        except Exception:  # noqa: BLE001
            prefix = ""
        if isinstance(prefix, str) and prefix:
            environment["QGIS_PREFIX_PATH"] = prefix


def _binary_first(entries: list) -> list:






    roots = {}
    for name in ("qgis", "PyQt5", "PyQt6", "osgeo", "numpy"):
        file = getattr(sys.modules.get(name), "__file__", None)
        if isinstance(file, str) and file:
            roots[name] = os.path.normcase(os.path.dirname(os.path.dirname(os.path.abspath(file))))
    shadows = [entry for entry in entries
               if any(os.path.normcase(os.path.abspath(entry)) != root and os.path.isdir(os.path.join(entry, name))
                      for name, root in roots.items())]
    return [entry for entry in entries if entry not in shadows] + shadows





_ALLOWED_ENV_EXACT = frozenset({
    "PATH", "PATHEXT", "HOME", "USER", "USERNAME", "LOGNAME", "SHELL", "TERM", "TZ",
    "TMPDIR", "TMP", "TEMP",
    "LANG", "LANGUAGE",
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "OS",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PUBLIC",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
    "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432", "NUMBER_OF_PROCESSORS",
    "COMPUTERNAME", "USERDOMAIN", "ALLUSERSPROFILE",
    "ONEDRIVE", "ONEDRIVECOMMERCIAL", "ONEDRIVECONSUMER",
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
    "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "XDG_DATA_DIRS", "XDG_CONFIG_DIRS",
    "FONTCONFIG_FILE", "FONTCONFIG_PATH",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "PYTHONPATH", "PYTHONHOME", "PYTHONIOENCODING", "PYTHONUTF8",
    "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED", "PYTHONWARNINGS",
    "VIRTUAL_ENV", "CONDA_PREFIX",
    "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
    "MPLCONFIGDIR", "MPLBACKEND",
    "OSGEO4W_ROOT", "GISBASE", "GISRC", "PDAL_DRIVER_PATH", "VSI_CACHE", "VSI_CACHE_SIZE",
    "AI_AGENT_STATE_DIR", "AI_AGENT_CACHE_DIR", "AI_AGENT_MACHINE",
    "AI_AGENT_MACHINE_PRESSURE", "AI_AGENT_LINK_KBPS",
})
_ALLOWED_ENV_PREFIXES = (
    "QGIS_", "QT_", "GDAL_", "OGR_", "PROJ_", "GEOS_", "CPL_",
    "LC_", "GRASS_", "SAGA_", "OTB_", "MESA_", "LIBGL_", "GALLIUM_",
)
_SECRET_ENV_RE = re.compile(
    r"(?:SECRET|TOKEN|PASS(?:WORD|WD)?|KEY|CREDENTIAL|AUTH|USERPWD|BEARER|COOKIE|HEADER|"
    r"PROXY|NETRC|"
    r"DSN|DATABASE_URL|PGPASS|PRIVATE|SESSION|SIGNING|AWS|AZURE|GOOGLE)",
    re.IGNORECASE,
)


def _minimal_environment(source=None) -> dict[str, str]:

    raw = os.environ if source is None else source
    env: dict[str, str] = {}
    for key, value in raw.items():
        upper = key.upper()
        if upper in _ALLOWED_ENV_EXACT or (
            upper.startswith(_ALLOWED_ENV_PREFIXES) and not _SECRET_ENV_RE.search(upper)
        ):
            env[key] = value
    return env


def _child_environment(python_executable: str, work_dir: str) -> dict[str, str]:
    env = _minimal_environment()
    env.update({
        "QT_QPA_PLATFORM": _QT_PLATFORM,
        "QGIS_CUSTOM_CONFIG_PATH": os.path.join(work_dir, "qgis-profile"),
        "QGIS_AI_AGENT_HOME": os.path.join(work_dir, "agent-home"),
        "TMPDIR": work_dir,
        "TMP": work_dir,
        "TEMP": work_dir,



        "PYTHONIOENCODING": "utf-8",
    })
    marker = f"{os.sep}Contents{os.sep}MacOS{os.sep}"
    if marker in python_executable:
        contents = python_executable.split(marker, 1)[0] + f"{os.sep}Contents"
        frameworks = os.path.join(contents, "Frameworks")
        qgis_resources = os.path.join(contents, "Resources", "qgis")
        env.update({
            "PYTHONNOUSERSITE": "1",
            "DYLD_FRAMEWORK_PATH": frameworks,
            "PROJ_DATA": os.path.join(qgis_resources, "proj"),
            "PYTHONPATH": os.pathsep.join(
                [os.path.join(qgis_resources, "python", "plugins")] + _qgis_package_parent()),
        })
        home = _python_home(python_executable, frameworks)
        if home:
            env["PYTHONHOME"] = home
        else:
            env.pop("PYTHONHOME", None)
    elif IS_WINDOWS:



        existing = env.get("PYTHONPATH", "")
        parts = _qgis_package_parent() + ([existing] if existing else [])
        if parts:
            env["PYTHONPATH"] = os.pathsep.join(parts)
        _windows_child(env)
    return env


_PYTHON: list[str] = []


def python_for_child() -> str:





    if _PYTHON:
        return _PYTHON[0]
    candidates: list[str] = []
    if os.path.basename(sys.executable or "").lower().startswith("python"):
        candidates.append(sys.executable)
    versioned = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for base in (sys.prefix, sys.exec_prefix):
        candidates.extend((
            os.path.join(base, "python.exe"),
            os.path.join(base, "bin", versioned),
            os.path.join(base, "bin", "python3"),
        ))
    try:
        from qgis.core import QgsApplication

        app_dir = QgsApplication.applicationDirPath()
    except Exception:  # noqa: BLE001
        app_dir = ""
    if app_dir:
        candidates.extend((
            os.path.join(app_dir, versioned),
            os.path.join(app_dir, "python3"),
            os.path.join(app_dir, "python.exe"),
        ))
    for name in (versioned, "python3", "python"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    answer = next((path for path in candidates if usable_python(path)), "")
    _PYTHON.append(answer)
    return answer


def start_refused(exc: OSError) -> str:






    _PYTHON[:] = [""]
    log_warning(f"This computer refused to start QGIS's Python, separate processes are off: {exc}")
    return f"This computer refused to start the Python interpreter shipped with QGIS ({exc})."


def _is_user_site(entry: str) -> bool:








    target = os.path.normcase(os.path.abspath(entry))
    roots: list[str] = []
    try:
        user_site = site.getusersitepackages()
    except Exception:  # noqa: BLE001
        user_site = ""
    if isinstance(user_site, str) and user_site:
        roots.append(user_site)
    user_base = getattr(site, "USER_BASE", None)
    if isinstance(user_base, str) and user_base:
        roots.append(user_base)
    for root in roots:
        root = os.path.normcase(os.path.abspath(root))
        if target == root or target.startswith(root + os.sep):
            return True
    return False


def environment(python: str, work_dir: str) -> dict:

    if "qgis" in python.lower():
        environment = _child_environment(python, work_dir)
    else:
        environment = _minimal_environment()
        environment["QT_QPA_PLATFORM"] = _QT_PLATFORM
        if IS_WINDOWS:
            _windows_child(environment)
    environment["QGIS_CUSTOM_CONFIG_PATH"] = os.path.join(work_dir, "qgis-profile")
    environment["QGIS_AI_AGENT_HOME"] = AGENT_HOME
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"


    environment["PYTHONIOENCODING"] = "utf-8"
    environment.pop("PYTHONSTARTUP", None)




    inherited = [entry for entry in sys.path if isinstance(entry, str) and entry and os.path.exists(entry)]
    application = _binary_first([entry for entry in inherited if not _is_user_site(entry)])
    user_site = [entry for entry in inherited if _is_user_site(entry)]
    existing = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = os.pathsep.join(
        application + user_site + ([existing] if existing else []))
    return environment
