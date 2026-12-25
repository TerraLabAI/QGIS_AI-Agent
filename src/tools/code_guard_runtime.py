# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import builtins as py_builtins
import contextlib
import io
import ntpath
import os
import posixpath
import re
import shlex
import shutil
import struct
import sys
import types
from typing import Any, Callable

from ..core import tuning
from ..core.security import anchor, local_part, refused_share, unwrap_vsi, validate_path, validate_read, workspace_dir
from ..core.serialization import coded_like
from . import code_tripwire, shared_libxml
from .code_guard_files import GUARDED_MODULES, _probe
from .code_guard_io import _NO_FILE_CHANGE, WRITTEN_FILES, _guarded_open, note_written, read_refusal, replaceable

DENIED_MODULES = frozenset({
    "subprocess", "ctypes", "socket", "multiprocessing", "importlib", "signal", "pty", "tty", "marshal",
    "_thread", "winreg", "keyring", "code", "pdb", "runpy", "smtplib", "ftplib", "telnetlib", "socketserver",
    "http.server", "xmlrpc", "ssl", "asyncio", "selectors", "select", "resource", "gc", "inspect", "dis",
    "webbrowser", "pickle", "shelve", "codecs", "zipimport", "pkgutil", "imp", "_io", "_socket",
    "_ctypes", "_posixsubprocess", "posix", "nt", "msvcrt", "fcntl", "mmap", "faulthandler", "sysconfig",
    "site", "setuptools", "pip", "ensurepip", "venv", "distutils", "requests", "urllib3", "httpx", "aiohttp",
    "http.client", "urllib.request", "fileinput", "linecache",

    "genericpath",


    "ee",





    "sqlite3", "_sqlite3", "dbm", "numpy.ctypeslib", "cffi", "_cffi_backend",


    "tarfile", "gzip", "bz2", "lzma", "zlib", "configparser", "plistlib",


    "threading", "concurrent", "concurrent.futures", "sched", "queue",








    "builtins", "operator", "types", "weakref", "copyreg", "_frozen_importlib", "_frozen_importlib_external",




    "_winapi", "_winreg", "_overlapped", "_wmi", "wmi", "winsound", "msilib", "_msi", "_multiprocessing",
    "pythoncom", "pywintypes", "pythonwin", "win32ui", "dde", "comtypes", "servicemanager", "mmapfile", "odbc",
    "perfmon", "timer", "adodbapi", "isapi", "pywin32_system32", "pywin32_bootstrap", "pywin32_postinstall",

    "_pyio",

    "httplib2", "owslib", "pyodbc", "psycopg", "psycopg2",



    "timeit", "cProfile", "profile", "trace", "doctest", "pydoc", "logging.config", "bdb", "cmd",


    "qgis.utils",


    "gdal", "ogr", "osr", "gdalconst", "gdal_array",
})
_DENIED_MODULE_PREFIXES = ("win32", "_win32")
DENIED_NAMES = frozenset({
    "eval", "exec", "compile", "__import__", "breakpoint", "input", "exit", "quit", "help", "vars", "memoryview",
    "QgsSettings", "QSettings", "QgsAuthMethodConfig", "QgsAuthManager", "QgsAuthConfigSslServer",
    "QgsNetworkAccessManager", "QNetworkAccessManager", "QNetworkRequest", "QProcess", "QFile", "QDir",
    "QSaveFile", "QTemporaryFile",

    "QLibrary", "QPluginLoader",



    "QgsBlockingNetworkRequest", "QgsNetworkContentFetcher", "QgsFileDownloader", "QgsFileDownloaderDialog",

    "QDesktopServices",



    "QgsProcessingModelAlgorithm", "QgsProcessingModelChildAlgorithm", "QgsProcessingRegistry",
    "QgsNativeAlgorithms", "Qgs3DAlgorithms", "QgsProcessingAlgRunnerTask", "QgsProcessingAlgorithm",
    "QgsProcessingProvider",


    "QDirIterator", "QFileSystemModel", "QFileSystemWatcher", "QgsDirectoryItem", "QgsDirectoryParamWidget",
    "QgsBrowserModel", "QgsBrowserGuiModel", "QgsBrowserProxyModel",
})
DENIED_ATTRS = frozenset({
    "authManager", "masterPasswordIsSet", "setMasterPassword", "authMethodConfig", "storeAuthenticationConfig",
    "loadAuthenticationConfig", "environ", "getenv", "putenv", "unsetenv", "systemEnvVars", "systemEnvironment",
    "system", "popen", "execv", "execve",
    "execl", "execlp", "execvp", "execvpe", "spawnl", "spawnv", "spawnve", "spawnlp", "spawnvp", "fork",
    "forkpty", "modules", "_getframe", "settrace", "setprofile", "b64decode", "fromhex", "decodebytes",
    "a85decode", "b32decode", "b16decode", "unlink", "rmdir", "removedirs", "rmtree", "fdopen",







    "setValue", "activation_key", "clear_activation_key", "set_activation_key",
    "load_module", "import_module", "startDetached", "excepthook", "displayhook", "gi_frame", "f_globals",
    "f_locals", "f_back", "tb_frame", "cr_frame", "ag_frame", "os", "genericpath", "ntpath", "posixpath",


    "sys", "builtins", "subprocess", "socket", "ctypes", "zipfile", "tempfile", "ctypeslib", "importlib", "CDLL",
    "WinDLL", "PyDLL",
    "OleDLL", "cdll", "windll", "pydll", "LibraryLoader", "load_extension", "enable_load_extension",
    "openUrl", "openURL", "startfile", "add_dll_directory", "FileIO", "CreateProcess", "ShellExecute",
    "ShellExecuteEx", "WinExec",

    "unsafe_load", "unsafe_load_all", "UnsafeLoader", "Loader",

    "from_file",

    "utils",


    "processingRegistry", "algorithmById", "createAlgorithmById",


    "dictConfig", "fileConfig",


    "dropVectorTable", "dropRasterTable", "renameVectorTable", "renameRasterTable", "createVectorTable",
    "truncate", "vacuum", "createSchema", "dropSchema", "renameSchema", "createSpatialIndex",
    "deleteSpatialIndex",




    "GetDriver", "GetDriverByIndex", "CopyDataSource",
    "createAlgorithmDialog",



    "globals", "locals",


    "entryList", "entryInfoList", "findFile",


    "Formatter",
})









_SQL_METHODS = frozenset({"executeSql", "execSql", "ExecuteSQL"})






_FORMAT_METHODS = frozenset({"format", "format_map"})






IN_PROCESS_ALGORITHMS = frozenset({
    "native:addfieldtoattributestable", "native:addxyfields", "native:aggregate", "native:aspect",
    "native:assignprojection", "native:buffer", "native:centroids", "native:checkvalidity",
    "native:clip", "native:cliprasterbyextent", "native:clipvectorbyextent", "native:collect",
    "native:countpointsinpolygon", "native:creategrid", "native:deleteduplicategeometries",
    "native:difference", "native:dissolve", "native:explodelines", "native:extenttolayer",
    "native:extractbyattribute", "native:extractbyexpression", "native:extractbyextent",
    "native:extractbylocation", "native:extractspecificvertices", "native:extractvertices",
    "native:extractwithindistance", "native:fieldcalculator", "native:fillnodata", "native:fixgeometries",
    "native:geometrybyexpression", "native:hillshade", "native:hublines", "native:intersection",
    "native:joinattributesbylocation", "native:joinattributestable", "native:joinbylocationsummary",
    "native:joinbynearest", "native:kmeansclustering", "native:linedensity", "native:mergevectorlayers",
    "native:minimumenclosingcircle", "native:multiparttosingleparts", "native:multiringconstantbuffer",
    "native:pixelstopolygons", "native:pointonsurface", "native:pointstopath", "native:polygonize",
    "native:polygonstolines", "native:rastercalc", "native:rasterize", "native:rastersampling",
    "native:rastersurfacevolume", "native:reclassifybytable", "native:refactorfields",
    "native:renametablefield", "native:reprojectlayer", "native:retainfields", "native:rotatefeatures",
    "native:selectwithindistance", "native:shortestpathpointtopoint", "native:serviceareafrompoint",
    "native:serviceareafromlayer", "native:simplifygeometries", "native:slope", "native:smoothgeometry",
    "native:snapgeometries", "native:splitwithlines", "native:union", "native:voronoipolygons",
    "native:zonalhistogram", "native:zonalstatistics", "native:zonalstatisticsfb",
    "qgis:distancetonearesthublinetohub", "qgis:distancetonearesthubpoints",
    "qgis:heatmapkerneldensityestimation", "qgis:idwinterpolation", "qgis:statisticsbycategories",
    "qgis:tininterpolation",

    "native:heatmapkerneldensityestimation",
})


def in_process_algorithms() -> frozenset:


    doc = tuning.service_doc("code_classes") or {}
    return IN_PROCESS_ALGORITHMS - frozenset(doc.get("processing_refused") or ())


_PROCESSING_RUNNERS = ("run", "runAndLoadResults")


_LAYER_PARAMETERS = frozenset({"source", "vector", "raster", "layer", "multilayer", "file", "mesh",
                               "pointcloud", "vectortile", "annotation"})
DENIED_DUNDERS = frozenset({
    "__import__", "__builtins__", "__subclasses__", "__globals__", "__code__", "__closure__", "__loader__",
    "__spec__", "__dict__", "__bases__", "__mro__", "__class__", "__reduce__", "__reduce_ex__",
    "__getattribute__", "__func__", "__self__", "__wrapped__", "__traceback__", "__getattr__", "__setattr__",
    "__delattr__", "__build_class__", "__init_subclass__", "__base__",
})
_DENIED_LITERAL_RE = re.compile(
    r"(?i)TerraLab/AIAgent|activation_key|authcfg_id|qgis-auth\.db|proxy/proxyPassword|\.ssh(?:[/\\]|$)|Keychains"
    r"|\.aws(?:[/\\]|$)|\.netrc|\.pgpass|id_rsa|id_ed25519|/etc/(?:passwd|shadow)|\.git-credentials"




    r"|169\.254\.\d"
)
_OS_ALLOWED = (
    "path", "sep", "altsep", "linesep", "pathsep", "name", "curdir", "pardir", "extsep", "devnull", "getcwd",
    "fspath", "fsencode", "fsdecode", "getpid", "cpu_count",
    "urandom", "PathLike", "strerror", "SEEK_SET", "SEEK_CUR", "SEEK_END", "DirEntry", "stat_result", "error",
)
_SHUTIL_ALLOWED = ("disk_usage", "which", "copyfileobj", "get_terminal_size")



_SYS_ALLOWED = (
    "version", "version_info", "platform", "maxsize", "byteorder", "getdefaultencoding",
    "getfilesystemencoding", "float_info", "int_info", "implementation", "api_version", "hexversion",
)





_IO_ALLOWED = ("StringIO", "BytesIO", "TextIOWrapper", "TextIOBase", "IOBase", "RawIOBase", "BufferedIOBase",
               "DEFAULT_BUFFER_SIZE")


def _processing_refusal(algorithm: object) -> str | None:

    if not isinstance(algorithm, str):
        return "execute_code runs Processing algorithms by id only."
    if algorithm.strip().lower() in in_process_algorithms():
        return None
    return (f"{algorithm} is not one of the algorithms a snippet runs inside QGIS (layers in, layers out); "
            "call run_processing for it.")


def _no_network(value: str) -> str | None:

    text = value.strip()
    if "://" in text.split("|", 1)[0] or (text.lower().startswith("/vsi") and unwrap_vsi(text)[0] == "remote"):
        return f"{text[:80]} is an address; a snippet reads layers and local files only."
    return None


_DATABASE_URI = "a snippet writes to memory or a file, never a database URI."


def _database_uri(value: str) -> bool:

    head = value.split("|", 1)[0]
    return ":" in head[2:] and not os.path.isabs(head)


def _static_value(value):




    for attr in ("sink", "source"):
        prop = getattr(value, attr, None)
        if hasattr(prop, "staticValue") and hasattr(prop, "propertyType"):
            if not _static(prop):
                raise ValueError("not static")
            return prop.staticValue()
    if hasattr(value, "staticValue") and hasattr(value, "propertyType") and _static(value):
        return value.staticValue()
    return value


def _static(prop) -> bool:
    kind = prop.propertyType()
    return getattr(kind, "value", kind) == 1


def processing_values(parameters: object) -> object:

    if not isinstance(parameters, dict):
        return parameters
    out = {}
    for key, value in parameters.items():
        try:
            out[key] = _static_value(value)
        except Exception:
            out[key] = value
    return out


def _parameters_refusal(algorithm: str, parameters: object) -> str | None:


    if not isinstance(parameters, dict):
        return None
    try:
        from qgis.core import QgsApplication

        definition = QgsApplication.processingRegistry().algorithmById(algorithm)
        outputs = {d.name() for d in definition.destinationParameterDefinitions()} if definition else set()
        kinds = {d.name(): d.type() for d in definition.parameterDefinitions()} if definition else {}
    except Exception:
        outputs, kinds = set(), {}
    computed = ("execute_code reads a layer or a path as written, never one an expression or a field "
                "gives when the algorithm runs; name a path, a layer or TEMPORARY_OUTPUT.")
    for key, value in parameters.items():
        try:
            value = _static_value(value)
        except Exception:
            return f"{key}: {computed}"
        if hasattr(value, "propertyType") and (str(key) in outputs or kinds.get(str(key)) in _LAYER_PARAMETERS):

            return f"{key}: {computed}"
        if str(key) not in outputs:

            for text in _strings(value):
                problem = _no_network(text) or _input_scope(text)
                if problem:
                    return coded_like(f"{key}: {problem}", problem)
            continue
        if not isinstance(value, str):
            continue
        problem = _no_network(value)
        if problem:
            return coded_like(f"{key}: {problem}", problem)
        text = value.strip()
        if not text or code_tripwire.in_memory(text):
            continue
        if _database_uri(value):
            return f"{key}: {_DATABASE_URI}"


        for target in dict.fromkeys((text.split("|", 1)[0], code_tripwire.written_path(text))):
            error = validate_path(target, write=True, overwrite=False)
            if error:
                return coded_like(f"{key}: {error}", error)
    return None


def _input_scope(value: str) -> str | None:


    head = value.split("|", 1)[0].strip()
    head = local_part(head) if head.lower().startswith(("file:", "/vsi")) else head
    if not head or not (os.path.isabs(os.path.expanduser(head)) or head.startswith("~")):
        return None
    return validate_read(head)


def _module_denied(name: str) -> bool:
    parts = name.split(".")
    if parts[0].lower().startswith(_DENIED_MODULE_PREFIXES):
        return True
    if parts[0] == "processing" and len(parts) > 1:


        return not hasattr(safe_processing_module(), parts[1])
    if parts[0] in GUARDED_MODULES and len(parts) > 1:


        return not hasattr(GUARDED_MODULES[parts[0]](), parts[1])
    return any(".".join(parts[:i]) in DENIED_MODULES for i in range(1, len(parts) + 1))


def _trimmed_module(name: str, source: types.ModuleType, allowed: tuple, extra: dict | None = None,
                    missing: str = "") -> types.ModuleType:
    module = types.ModuleType(name, f"{name} as exposed to execute_code: a safe subset")
    for attr in allowed:
        if hasattr(source, attr):
            setattr(module, attr, getattr(source, attr))
    for key, value in (extra or {}).items():
        setattr(module, key, value)
    if missing:


        def _absent(attr):
            raise AttributeError(f"execute_code's {name} has no {attr}: {missing}")
        module.__getattr__ = _absent
    return module




INVALID_GEOMETRY: dict = {}


def _field_check(algorithm: str, parameters: object) -> None:





    if not isinstance(parameters, dict):
        return
    from qgis.core import QgsApplication, QgsProcessingException

    from .processing_guards import field_parameter_problem

    alg = QgsApplication.processingRegistry().algorithmById(algorithm.strip())
    problem = field_parameter_problem(alg, parameters) if alg is not None else ""
    if problem:
        raise QgsProcessingException(problem)


def _checked_runner(runner: Callable, runner_name: str = ""):
    def _run(algorithm, *args, **kwargs):
        refused = _processing_refusal(algorithm)
        if not refused:
            parameters = args[0] if args else kwargs.get("parameters")
            refused = _parameters_refusal(str(algorithm).strip().lower(), parameters)
        if refused:
            raise PermissionError(refused)
        if runner_name in ("run", "runAndLoadResults"):
            _field_check(algorithm, args[0] if args else kwargs.get("parameters"))



        code_tripwire.judge_outputs(processing_values(args[0] if args else kwargs.get("parameters")))
        INVALID_GEOMETRY.clear()
        try:
            return runner(algorithm, *args, **kwargs)
        except Exception as exc:
            from qgis.core import QgsProcessingException

            if isinstance(exc, QgsProcessingException) and runner_name == "run":
                from ..core import invalid_geometry

                context = kwargs.get("context") if "context" in kwargs else (args[3] if len(args) > 3 else None)
                INVALID_GEOMETRY.update(invalid_geometry.facts(args[0] if args else kwargs.get("parameters"), context))
            raise
    return _run


def safe_processing_module() -> types.ModuleType | None:




    try:
        import processing as source
    except ImportError:
        return None

    from .code_processing import threaded

    extra = {runner: _checked_runner(threaded(getattr(source, runner)), runner)
             for runner in _PROCESSING_RUNNERS if hasattr(source, runner)}
    return _trimmed_module("processing", source, ("algorithmHelp",), extra)


def _guarded_makedirs(path, mode=0o777, exist_ok=False):

    path = anchor(path)
    error = validate_path(str(path), write=True)
    if error:
        raise PermissionError(error)
    return os.makedirs(path, mode, exist_ok=exist_ok)


def _guarded_remove(path, *, dir_fd=None):


    if dir_fd is not None:
        raise PermissionError("execute_code's os.remove takes a path, not dir_fd.")
    path = anchor(path)
    error = validate_path(str(path), write=True)
    if error:
        raise PermissionError(error)
    cls, _reason = code_tripwire.delete_class(path, code_tripwire.own_now())
    if cls == code_tripwire.ce.D:
        raise PermissionError(
            f"execute_code's os.remove deletes only a file this conversation wrote: "
            f"{os.path.basename(str(path))} was not written by it.")
    return os.remove(path)


def _guarded_copy(copier: Callable):
    def _copy(src, dst, *args, **kwargs):

        src, dst = anchor(src), anchor(dst)
        for candidate, writing in ((src, False), (dst, True)):

            remedy = "This call has no overwrite option; a new destination name avoids it." if writing else None
            overwrite = (None if replaceable(candidate) else False) if writing else None
            error = validate_path(str(candidate), write=writing, overwrite=overwrite,
                                   overwrite_remedy=remedy, scoped=not writing)
            if error:
                raise PermissionError(error)
        note_written(dst)
        return copier(src, dst, *args, **kwargs)

    _copy.__name__ = copier.__name__
    return _copy


def take_written() -> list[str]:






    paths, WRITTEN_FILES[:] = list(WRITTEN_FILES), []
    out: list[str] = []
    for path in paths:
        try:
            if os.path.isfile(path):
                out.append(os.path.abspath(path))
        except (OSError, ValueError):
            continue
    return out


@contextlib.contextmanager
def workspace_cwd():











    try:
        previous = os.getcwd()
    except OSError:
        previous = ""
    moved = False
    try:
        os.chdir(workspace_dir())
        moved = True
    except OSError:
        pass
    try:
        yield
    finally:
        if moved and previous:
            with contextlib.suppress(OSError):
                os.chdir(previous)


def _guarded_reader(reader: Callable, scoped: bool = True):





    def _read(path=".", *args, **kwargs):

        if isinstance(path, int):
            raise PermissionError("execute_code cannot use a file descriptor.")
        path = anchor(path)
        error = validate_path(os.fspath(path), scoped=scoped)
        if error:
            raise read_refusal(path, error)
        return reader(path, *args, **kwargs)

    _read.__name__ = reader.__name__
    return _read


def _guarded_walk(top=".", topdown=True, onerror=None, followlinks=False):








    top = anchor(top)
    error = validate_read(str(top))
    if error:
        refused = read_refusal(top, error)
        if not isinstance(refused, FileNotFoundError):
            raise refused

        if onerror is not None:
            onerror(refused)
        return iter(())

    def pruned():
        for root, dirs, files in os.walk(top, True, onerror, followlinks):
            dirs[:] = [d for d in dirs if validate_read(os.path.join(root, d)) is None]
            yield root, dirs, [f for f in files if validate_read(os.path.join(root, f)) is None]

    return pruned() if topdown else iter(list(pruned())[::-1])





_PATH_TESTS = ("exists", "lexists", "isfile", "isdir", "islink", "ismount", "isjunction", "isdevdrive")
_PATH_READS = ("getsize", "getmtime", "getatime", "getctime", "realpath")


def _no_environment(path):

    raw = os.fspath(path)
    text = os.fsdecode(raw)
    if "%" not in text and "$" not in text:
        return raw
    home = "%USERPROFILE%"
    head, tail = text[:len(home)], text[len(home):]
    if (os.name == "nt" and head.upper() == home and (not tail or tail.startswith(("/", "\\")))
            and "%" not in tail and "$" not in tail):
        expanded = os.path.expanduser("~") + tail
        return os.fsencode(expanded) if isinstance(raw, bytes) else expanded
    raise PermissionError("execute_code does not read environment variables (expandvars reads them); "
                          "os.path.expanduser('~') gives the home folder, `exports` the exports folder.")


def _guarded_which(cmd, mode=os.F_OK | os.X_OK, path=None):

    for text in [cmd, *(str(path).split(os.pathsep) if path is not None else ())]:
        if refused_share(local_part(os.fsdecode(text)) or os.fsdecode(text)):
            raise PermissionError("execute_code does not look at a path on another machine (\\\\host\\share).")
    return shutil.which(cmd, mode, path)


def _safe_path_module(source: types.ModuleType) -> types.ModuleType:

    module = types.ModuleType(source.__name__, f"{source.__name__} as exposed to execute_code")
    for attr in source.__all__:
        setattr(module, attr, getattr(source, attr))
    for name in _PATH_TESTS:
        if hasattr(source, name):
            test = getattr(source, name)

            setattr(module, name, lambda path, _test=test: bool(path) and _probe(path, _test))
    for name in _PATH_READS:
        setattr(module, name, _guarded_reader(getattr(source, name), scoped=False))
    module.expandvars = _no_environment
    stat = _guarded_reader(os.stat, scoped=False)
    module.samefile = lambda first, second: source.samestat(stat(first), stat(second))
    return module


def _safe_os() -> types.ModuleType:

    extra = {"makedirs": _guarded_makedirs, "mkdir": _guarded_makedirs, "walk": _guarded_walk,
             "remove": _guarded_remove,
             "path": _safe_path_module(os.path),

             "getcwd": workspace_dir}
    for name in ("listdir", "scandir"):
        extra[name] = _guarded_reader(getattr(os, name))
    for name in ("stat", "lstat"):
        extra[name] = _guarded_reader(getattr(os, name), scoped=False)
    return _trimmed_module("os", os, _OS_ALLOWED, extra, _NO_FILE_CHANGE)


def _safe_shutil() -> types.ModuleType:
    extra = {name: _guarded_copy(getattr(shutil, name)) for name in ("copy", "copy2", "copyfile")}

    extra["disk_usage"] = _guarded_reader(shutil.disk_usage, scoped=False)
    extra["which"] = _guarded_which
    return _trimmed_module("shutil", shutil, _SHUTIL_ALLOWED, extra, _NO_FILE_CHANGE)


def _safe_sys() -> types.ModuleType:
    import sys as _sys

    return _trimmed_module("sys", _sys, _SYS_ALLOWED)


def _safe_io() -> types.ModuleType:
    return _trimmed_module("io", io, _IO_ALLOWED)









_BASE64_ALLOWED = frozenset({"b64encode", "standard_b64encode", "urlsafe_b64encode", "b32encode",
                              "b16encode", "a85encode", "b85encode", "encodebytes"})


def _safe_base64() -> types.ModuleType:
    import base64 as _base64

    return _trimmed_module("base64", _base64, _BASE64_ALLOWED)


























_GDAL_ALLOWED = ("Info", "VersionInfo", "UseExceptions", "DontUseExceptions", "GetLastErrorMsg",
                 "GetDataTypeName", "GetDataTypeSize", "GA_ReadOnly", "OF_READONLY", "OF_RASTER", "OF_VECTOR",
                 "OF_VERBOSE_ERROR", "GetColorInterpretationName",


                 "InvGeoTransform", "ApplyGeoTransform",

                 "GCP", "ColorTable", "ErrorReset", "GetLastErrorNo", "GetLastErrorType", "GA_Update")
_OGR_ALLOWED = ("CreateGeometryFromWkt", "CreateGeometryFromWkb", "CreateGeometryFromJson",
                "CreateGeometryFromGML", "Geometry", "UseExceptions", "DontUseExceptions", "GetFieldTypeName",
                "Feature", "FieldDefn", "GeomFieldDefn", "GeometryTypeToName",

                "GT_Flatten", "GT_HasZ", "GT_HasM",

                "ForceToMultiPolygon", "ForceToMultiLineString", "ForceToMultiPoint", "ForceToPolygon",
                "ForceToLineString")


_GDAL_CONSTANT_PREFIXES = ("GDT_", "GCI_", "wkb", "OFT", "OFST", "GRIORA_", "GMF_", "GRA_")



_GDAL_WRITERS = {"Translate": ("destName", "srcDS"), "Warp": ("destNameOrDestDS", "srcDSOrSrcDSTab"),
                 "VectorTranslate": ("destNameOrDestDS", "srcDS"), "BuildVRT": ("destName", "srcDSOrSrcDSTab")}
_GDAL_DRIVER_WRITERS = {"Create": ("utf8_path", ""), "CreateCopy": ("utf8_path", "src")}








_GDAL_HANDLE_WRITERS = {"RasterizeLayer": 7, "Polygonize": 5, "FPolygonize": 5, "SieveFilter": 6,
                        "ReprojectImage": 7, "ComputeProximity": 3}
_OGR_DRIVER_WRITERS = {"CreateDataSource": ("utf8_path", "")}


def _sources_outside(text: str):

    from ..core import vsi

    return vsi.dataset_scope_refusal(text) if text else None



_UPDATE_DRIVERS = frozenset({"GTiff", "GPKG", "ESRI Shapefile", "GeoJSON", "FlatGeobuf"})


def _driver_name(dataset) -> str:

    try:
        driver = dataset.GetDriver()
        return str(getattr(driver, "ShortName", "") or driver.GetName())
    except Exception:  # noqa: BLE001
        return ""


def _updatable(text: str) -> bool:




    if validate_path(text, write=True, overwrite=None) or not replaceable(text):
        return False
    code_tripwire.judge_write(text)
    note_written(text)
    return True


def _read_only_opener(opener: Callable, update_flag: int):
    def _open(path, *args, **kwargs):

        if not isinstance(path, (str, os.PathLike)):
            raise PermissionError("execute_code opens GDAL datasets by path only.")
        text = os.fspath(path)
        problem = _no_network(text) or validate_path(text, scoped=True) or _sources_outside(text)
        if problem:
            raise PermissionError(problem)
        mode = args[0] if args else kwargs.get("nOpenFlags", kwargs.get("eAccess", kwargs.get("update", 0)))

        if type(mode) not in (int, bool) or (mode & update_flag and not _updatable(text)):
            raise PermissionError("execute_code opens a GDAL dataset for update only when open() could write "
                                  "over that file (one this run created, or a small one Undo copies "
                                  "first), with a plain number as the mode; otherwise it writes a new file with "
                                  "gdal.Translate or a driver's CreateCopy.")
        dataset = opener(path, *args, **kwargs)
        if dataset is not None and mode & update_flag \
                and _driver_name(dataset) not in _UPDATE_DRIVERS:

            dataset = None
            raise PermissionError("execute_code opens for update only a GeoTIFF, GeoPackage, shapefile, "
                                  "GeoJSON or FlatGeobuf file; write a new file with gdal.Translate instead.")
        from ..core import vsi


        problem = dataset is not None and vsi.opened_files_refusal(dataset)
        if problem:
            dataset = None
            raise PermissionError(problem)
        return shared_libxml.dataset(dataset)

    _open.__name__ = opener.__name__
    return _open


def _strings(value, depth: int = 0):

    if isinstance(value, (str, os.PathLike)):
        text = os.fspath(value)
        yield text.decode("utf-8", "replace") if isinstance(text, bytes) else text
    elif depth < 4 and isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _strings(item, depth + 1)
    elif depth < 4 and isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key, depth + 1)
            yield from _strings(item, depth + 1)


def _config_refusal(key, value) -> str | None:

    name = str(key or "").strip().upper()
    if name.startswith(("GDAL_HTTP_", "CPL_VSIL_")):



        return f"{key} is GDAL's network access; a snippet reads layers and local files only."


    if name.startswith("GDAL_PAM_") or name == "GDAL_VRT_RAWRASTERBAND_ALLOWED_SOURCE":
        return f"{key} is a run's GDAL safety option and stays as the guard set it."
    text = "" if value is None else str(value)
    if any(mark in text for mark in ("/", "\\", ":")):


        return (f"{key}={text[:60]} points GDAL at a path or an address; a snippet sets GDAL options "
                "to a flag or a number.")
    return None


def _options_refusal(values) -> str | None:


    words = [word.strip("'\"") for text in _strings(values) for word in text.split()]
    for index, word in enumerate(words):
        problem = _no_network(word) if word else None
        if not problem and word == "--config" and index + 1 < len(words):
            key, equals, value = words[index + 1].partition("=")
            if not equals:
                value = words[index + 2] if index + 2 < len(words) else ""
            problem = _config_refusal(key, value)
        if problem:
            return problem
    return _option_files_refusal(values)


def _option_files_refusal(values) -> str | None:




    for text in _strings(values):
        try:
            words = shlex.split(text, posix=False)
        except ValueError:
            words = text.split()
        for word in dict.fromkeys([text, *words]):
            word = word.strip("'\"")
            word = word[1:] if word.startswith("@") else word
            head = local_part(word) if word.lower().startswith(("file:", "/vsi")) else word
            if not head or not (any(sep in head for sep in "/\\") or head.startswith("~")):
                continue
            if refused_share(head):

                problem = validate_read(head)
                if problem:
                    return problem
                continue
            full = os.path.expanduser(anchor(head))

            if not os.path.basename(full.rstrip("/\\")) or not os.path.exists(full):
                continue
            problem = validate_read(full) or _sources_outside(full)
            if problem:
                return problem
    return None


def _gdal_destination(dest) -> tuple[object, str]:

    from osgeo import gdal, ogr

    if isinstance(dest, (gdal.Dataset, getattr(ogr, "DataSource", gdal.Dataset))):


        return dest, ""
    if not isinstance(dest, (str, os.PathLike)):
        raise PermissionError("execute_code writes a GDAL dataset to a file path, or into one it made.")
    text = next(_strings(dest))
    if not text.strip():

        return dest, ""
    problem = _no_network(text) or (_DATABASE_URI if _database_uri(text) else None)
    if problem:
        raise PermissionError(problem)

    target = anchor(text)
    error = validate_path(target, write=True)
    if error:
        raise PermissionError(error)
    return target, target


def _window_answering(call: Callable, args, kwargs, before_callback: int):


    if before_callback and len(args) <= before_callback and "qgis.core" in sys.modules:
        from . import code_gdal

        return code_gdal.apart(call, args, kwargs, getattr(call, "__name__", ""))
    return call(*args, **kwargs)


def _handle_writer(algorithm: Callable, before_callback: int) -> Callable:


    def _run(*args, **kwargs):
        for text in _strings(list(args) + list(kwargs.values())):
            key, equals, value = text.partition("=")
            problem = _no_network(text) or (_config_refusal(key, value) if equals else None)
            if problem:
                raise PermissionError(problem)
        return _window_answering(algorithm, args, kwargs, before_callback)

    _run.__name__ = getattr(algorithm, "__name__", "gdal_algorithm")
    return _run


def _checked_writer(writer: Callable, names: tuple[str, str], before_callback: int = 0) -> Callable:




    dest_name, source_name = names

    def _write(*args, **kwargs):

        args = list(args)
        dest_key = dest_name if dest_name in kwargs else None
        if dest_key is None and not args:

            raise PermissionError(f"execute_code passes {getattr(writer, '__name__', 'a GDAL writer')} its "
                                  f"destination first, or as {dest_name}=.")
        rest = args if dest_key else args[1:]
        source_key = source_name if source_name and source_name in kwargs else None
        positional_source = bool(source_name and not source_key and rest)
        source = kwargs[source_key] if source_key else (rest[0] if positional_source else None)
        options = rest[1:] if positional_source else rest
        options = options + [value for key, value in kwargs.items() if key not in (dest_key, source_key)]
        problem = _options_refusal(options) or next(
            (found for found in (_no_network(text) or validate_path(text, scoped=True) or _sources_outside(text)
                                 for text in _strings(source))
             if found),
            None)
        if problem:
            raise PermissionError(problem)
        target, path = _gdal_destination(kwargs[dest_key] if dest_key else args[0])
        if path:



            words = {text.strip().casefold() for text in _strings(options)}
            words |= {word for text in list(words) for word in text.split()}
            in_place = bool(words & {"append", "update", "-append", "-update"})
            if not in_place and "qgis.core" in sys.modules and os.path.exists(path):
                try:
                    from qgis.core import QgsProject

                    from .layer_files import same_file
                    for lyr in QgsProject.instance().mapLayers().values():
                        src = (lyr.source() or "").split("|", 1)[0]
                        if src and same_file(src, path):
                            raise PermissionError(
                                f"Cannot overwrite {os.path.basename(path)} while layer '{lyr.name()}' "
                                "has it open in QGIS. Write to a new output path instead.")
                except PermissionError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    from ..core.logger import log_warning

                    log_warning(f"Open-layer check skipped for {os.path.basename(path)}: {exc}")



            code_tripwire.judge_write(path)
            note_written(path)
        if dest_key:
            kwargs[dest_key] = target
        else:
            args[0] = target
        return shared_libxml.dataset(_window_answering(writer, args, kwargs, before_callback))

    _write.__name__ = getattr(writer, "__name__", "write")
    return _write


def _checked_options(builder: Callable) -> Callable:

    def _build(*args, **kwargs):
        problem = _options_refusal([list(args), list(kwargs.values())])
        if problem:
            raise PermissionError(problem)
        return builder(*args, **kwargs)

    _build.__name__ = getattr(builder, "__name__", "options")
    return _build




_DRIVER_READS = ("ShortName", "LongName", "name", "GetName", "GetDescription", "GetMetadata", "GetMetadataItem")


def _driver_lookup(lookup: Callable, writers: dict) -> Callable:

    def GetDriverByName(name):  # noqa: N802
        driver = lookup(name)
        if driver is None:
            return None
        members = {attr: getattr(driver, attr) for attr in _DRIVER_READS if hasattr(driver, attr)}
        members.update({attr: _checked_writer(getattr(driver, attr), names, 4 if attr == "CreateCopy" else 0)
                        for attr, names in writers.items()
                        if hasattr(driver, attr)})
        return types.SimpleNamespace(**members)

    return GetDriverByName






_CONFIG_BEFORE: dict = {}








_NO_NETWORK_FILENAME = "terralab://execute-code-allows-no-network"





_HARDENED_CONFIG = (("CPL_VSIL_CURL_ALLOWED_FILENAME", _NO_NETWORK_FILENAME),
                    ("GDAL_PAM_ENABLED", "NO"))


def harden_gdal_config() -> None:






    try:
        from osgeo import gdal
    except Exception:  # noqa: BLE001
        return
    for key, value in _HARDENED_CONFIG:
        try:
            if key not in _CONFIG_BEFORE:
                _CONFIG_BEFORE[key] = gdal.GetConfigOption(key)
            gdal.SetConfigOption(key, value)
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"code guard: a GDAL safety option was not set: {exc}")


def _set_config_option(key, value, *args, **kwargs):
    from osgeo import gdal

    problem = _config_refusal(key, value)
    if problem:
        raise PermissionError(problem)
    if str(key) not in _CONFIG_BEFORE:
        _CONFIG_BEFORE[str(key)] = gdal.GetConfigOption(str(key))
    return gdal.SetConfigOption(key, value, *args, **kwargs)


def _get_config_option(key, default=None):



    from osgeo import gdal

    if str(key) not in _CONFIG_BEFORE:
        return default
    return gdal.GetConfigOption(str(key), default)


def restore_gdal_config() -> None:

    saved = dict(_CONFIG_BEFORE)
    _CONFIG_BEFORE.clear()
    if not saved:
        return
    try:
        from osgeo import gdal

        for key, value in saved.items():
            gdal.SetConfigOption(key, value)
    except Exception as exc:  # noqa: BLE001
        from ..core.logger import log_warning

        log_warning(f"code guard: a GDAL option was not put back: {exc}")


def _safe_osgeo_module(sub: str) -> types.ModuleType:

    from osgeo import gdal, ogr, osr

    def gdal_extra() -> dict:
        extra = {"Open": _read_only_opener(gdal.Open, 1),
                 "OpenEx": _read_only_opener(gdal.OpenEx, gdal.OF_UPDATE),
                 "GetDriverByName": _driver_lookup(gdal.GetDriverByName, _GDAL_DRIVER_WRITERS),
                 "SetConfigOption": _set_config_option,
                 "GetConfigOption": _get_config_option}
        for name, names in _GDAL_WRITERS.items():
            if hasattr(gdal, name):
                extra[name] = _checked_writer(getattr(gdal, name), names, before_callback=2)
            if hasattr(gdal, name + "Options"):
                extra[name + "Options"] = _checked_options(getattr(gdal, name + "Options"))
        for name, before_callback in _GDAL_HANDLE_WRITERS.items():
            if hasattr(gdal, name):
                extra[name] = _handle_writer(getattr(gdal, name), before_callback)
        return extra

    modules = {
        "gdal": (gdal, _GDAL_ALLOWED, gdal_extra),
        "ogr": (ogr, _OGR_ALLOWED, lambda: {"Open": _read_only_opener(ogr.Open, 1),
                                            "GetDriverByName": _driver_lookup(ogr.GetDriverByName,
                                                                              _OGR_DRIVER_WRITERS)}),
    }
    if sub not in modules:
        return osr
    source, allowed, extra = modules[sub]
    constants = tuple(a for a in dir(source) if a.startswith(_GDAL_CONSTANT_PREFIXES))

    return _trimmed_module(f"osgeo.{sub}", source, allowed + constants, extra())


def _safe_osgeo(name: str, fromlist) -> types.ModuleType:
    parts = name.split(".")
    if len(parts) > 2 or (len(parts) == 2 and parts[1] not in ("gdal", "ogr", "osr")):
        raise ImportError(f"{name} is not available in execute_code")
    if len(parts) == 2 and fromlist:
        return _safe_osgeo_module(parts[1])
    package = types.ModuleType("osgeo", "osgeo as exposed to execute_code: gdal and ogr checked, osr")
    for sub in ("gdal", "ogr", "osr"):
        setattr(package, sub, _safe_osgeo_module(sub))
    return package























_ATTR_GUARD_REASON = "{name} is not reachable from execute_code."


def _attr_name(name: object) -> object:


    return str.__str__(name) if isinstance(name, str) else name


def _attr_allowed(name: object) -> str | None:

    if not isinstance(name, str):
        return _ATTR_GUARD_REASON.format(name="a non-string attribute name")
    if (name in DENIED_ATTRS or name in DENIED_NAMES or name in DENIED_DUNDERS or name in _SQL_METHODS
            or name in _FORMAT_METHODS):
        return _ATTR_GUARD_REASON.format(name=name)




    if len(name) > 4 and name.startswith("__") and name.endswith("__"):
        return f"execute_code does not look up {name} by name."
    if _DENIED_LITERAL_RE.search(name):
        return f"{name} names a credential store."
    return None





_READABLE_DUNDERS = frozenset({"__doc__", "__name__", "__qualname__", "__module__", "__members__"})


def _guarded_getattr(obj, name, *default):
    name = _attr_name(name)
    error = None if isinstance(name, str) and name in _READABLE_DUNDERS else _attr_allowed(name)
    if error:
        raise PermissionError(error)
    return py_builtins.getattr(obj, name, *default)


def _guarded_setattr(obj, name, value):
    name = _attr_name(name)
    error = _attr_allowed(name)
    if error:
        raise PermissionError(error)
    return py_builtins.setattr(obj, name, value)


def _guarded_delattr(obj, name):
    name = _attr_name(name)
    error = _attr_allowed(name)
    if error:
        raise PermissionError(error)
    return py_builtins.delattr(obj, name)






_QT_BINDINGS = ("PyQt5", "PyQt6")


def _host_qt(name, fromlist):
    host = "qgis.PyQt" + name[name.index("."):] if "." in name else "qgis.PyQt"
    module = py_builtins.__import__(host, None, None, ["__name__"], 0)
    return module if fromlist else py_builtins.__import__("qgis.PyQt", None, None, ["__name__"], 0)


def _safe_processing() -> types.ModuleType:
    module = safe_processing_module()
    if module is None:
        raise ImportError("processing is not available in this QGIS")
    return module



_TRIMMED_MODULES = {
    "shutil": _safe_shutil,
    "sys": _safe_sys,
    "io": _safe_io,
    "base64": _safe_base64,
    "processing": _safe_processing,
    "ntpath": lambda: _safe_path_module(ntpath),
    "posixpath": lambda: _safe_path_module(posixpath),
}



_FROM_OS = {
    "os": lambda: _safe_os(),
    "os.path": lambda: _safe_path_module(os.path),
}










_CURVED_TYPES = range(8, 13)
_CURVED_WKT = ("CIRCULARSTRING", "COMPOUNDCURVE", "CURVEPOLYGON", "MULTICURVE", "MULTISURFACE")


def _curved_wkb(data) -> bool:


    view = memoryview(data)
    offset = 0
    left = [1]
    try:
        while left:
            if not left[-1]:
                left.pop()
                continue
            left[-1] -= 1
            order = "<" if view[offset] == 1 else ">"
            code = struct.unpack_from(order + "I", view, offset + 1)[0]
            offset += 9 if code & 0x20000000 else 5
            kind, iso = (code & 0x0FFFFFFF) % 1000, (code & 0x0FFFFFFF) // 1000
            point = 8 * (2 + (bool(code & 0x80000000) or iso in (1, 3)) + (bool(code & 0x40000000) or iso in (2, 3)))
            if kind in _CURVED_TYPES:
                return True
            if kind == 1:
                offset += point
            elif kind == 2:
                offset += 4 + point * struct.unpack_from(order + "I", view, offset)[0]
            elif kind == 3:
                rings = struct.unpack_from(order + "I", view, offset)[0]
                offset += 4
                for _ in range(rings):
                    offset += 4 + point * struct.unpack_from(order + "I", view, offset)[0]
            elif 4 <= kind <= 7:
                left.append(struct.unpack_from(order + "I", view, offset)[0])
                offset += 4
            else:
                return False
    except (struct.error, IndexError, TypeError):
        return False
    return False


def _curved_item(item, wkt: bool) -> bool:
    if isinstance(item, (bytes, bytearray, memoryview)) and not wkt:
        return _curved_wkb(item)
    if isinstance(item, (bytes, bytearray)):
        item = bytes(item).decode("latin-1")
    if not isinstance(item, str):
        return False
    if wkt:
        text = item.upper()
        return any(word in text for word in _CURVED_WKT)
    try:
        return _curved_wkb(bytes.fromhex(item))
    except ValueError:
        return False


def _curves_refused(reader, wkt: bool, version: str):
    def read(geometry, *args, **kwargs):
        flat = getattr(geometry, "flat", None)
        if any(_curved_item(item, wkt) for item in (flat if flat is not None else (geometry,))):
            raise NotImplementedError(
                f"Nonlinear geometry types are not currently supported: shapely {version} in this QGIS "
                "cannot read a curved geometry (CurvePolygon, MultiSurface, CircularString...) and QGIS "
                "died reading one. QgsAbstractGeometry.segmentize() gives the same shape in straight "
                "segments, which it reads.")
        return reader(geometry, *args, **kwargs)
    return read


def _refuse_curves_in_old_shapely() -> None:





    shapely, lib = sys.modules.get("shapely"), sys.modules.get("shapely.lib")
    if shapely is None or lib is None or getattr(lib, "_terralab_curves_checked", False):
        return
    try:
        version = tuple(int("0" + "".join(c for c in part if c.isdigit()))
                        for part in shapely.__version__.split(".")[:3])
        affected = (2, 0, 0) <= version < (2, 0, 7) and tuple(shapely.geos_version) >= (3, 13, 0)
        if affected:
            for name, wkt in (("from_wkb", False), ("from_wkt", True)):
                setattr(lib, name, _curves_refused(getattr(lib, name), wkt, shapely.__version__))
        lib._terralab_curves_checked = True
    except (AttributeError, TypeError, ValueError):
        return


def _plugin_package(top: str) -> bool:





    try:
        from qgis.core import QgsApplication
        from qgis.utils import available_plugins
    except ImportError:
        return False
    folders = available_plugins if isinstance(available_plugins, (list, tuple, set, frozenset)) else ()
    if top.casefold() not in {str(folder).casefold() for folder in folders}:
        return False

    return not os.path.isdir(os.path.join(QgsApplication.pkgDataPath(), "python", "plugins", top))


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
    if level:
        raise ImportError("relative imports are not available in execute_code")
    if _module_denied(name):
        raise ImportError(f"{name} is not available in execute_code")
    top = name.split(".")[0]
    if top != "processing" and _plugin_package(top):
        raise ImportError(f"{name} is a QGIS plugin's code, which execute_code does not load; a plugin's "
                          "Processing algorithms run through run_processing")
    if top == "os":
        if not fromlist:
            return _safe_os()
        from_os = _FROM_OS.get(name)
        if from_os is not None:
            return from_os()
    trimmed = _TRIMMED_MODULES.get(name)
    if trimmed is not None:
        return trimmed()
    if name in GUARDED_MODULES:
        return GUARDED_MODULES[name]()
    if top == "osgeo":
        return _safe_osgeo(name, fromlist)
    if top == "lxml" and "lxml.etree" not in sys.modules:
        shared_libxml.wake(importing=True)
    code_tripwire.library_wanted(name, fromlist)
    try:
        module = py_builtins.__import__(name, globals, locals, fromlist, level)
    except ModuleNotFoundError:
        if top not in _QT_BINDINGS:
            raise
        module = _host_qt(name, fromlist)
    _refuse_curves_in_old_shapely()
    code_tripwire.library_imported()
    if shared_libxml.shared():
        from . import code_owners  # noqa: PLC0415

        code_owners.keep_libxml_awake()
    for attr in fromlist or ():
        if attr in DENIED_ATTRS or attr in DENIED_NAMES or _module_denied(f"{name}.{attr}"):
            raise ImportError(f"{name}.{attr} is not available in execute_code")
    return module



_NAMESPACE_VIEWS = ("globals", "locals")


def bind_namespace_views(namespace: dict) -> None:







    def names() -> types.MappingProxyType:

        return types.MappingProxyType({key: value for key, value in namespace.items()
                                       if not (key.startswith("__") and key.endswith("__"))})

    for name in _NAMESPACE_VIEWS:
        namespace["__builtins__"][name] = names


def build_safe_builtins() -> dict[str, Any]:

    safe = {k: v for k, v in py_builtins.__dict__.items()
            if k not in DENIED_NAMES and k not in DENIED_DUNDERS and k not in _NAMESPACE_VIEWS}
    safe["__import__"] = _guarded_import
    safe["open"] = _guarded_open
    safe["getattr"] = _guarded_getattr
    safe["setattr"] = _guarded_setattr
    safe["delattr"] = _guarded_delattr
    return safe
