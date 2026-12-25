# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






































from __future__ import annotations

import builtins
import contextlib
import hashlib
import io
import json
import os
import pickle  # nosec B403
import re
import subprocess  # nosec B404
import tempfile
import threading
import time
import types
from collections import OrderedDict, deque

from ..core import background, limits, net, security, tuning
from ..core import code_effects as ce
from ..core.background import run_on_main_thread
from ..core.crash_note import shape_stack
from ..core.host_platform import IS_WINDOWS, remove_tree
from ..core.layer_order import WEB_SERVICE_PROVIDERS, source_gone
from ..core.logger import log_warning
from ..core.policy import create_managed_temp_dir
from ..core.serialization import cut_string
from ..core.tool_registry import tool_error
from . import code_analysis, code_guard_io, code_guard_runtime, code_hints, code_namespace, code_runtime, code_tripwire
from .child_python import SpareChild, _tail, exit_name, python_for_child, read_json, start_refused
from .child_python import environment as _environment

_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_WORKER = os.path.join(_PLUGIN_ROOT, "src", "workers", "isolated_code_worker.py")



MAX_OUTPUT = 12_000
MAX_RESULT_CHARS = 1_000_000
MAX_LAYERS = 100
POLL_S = 0.05
STOP_GRACE_S = 0.5



NAMES_MAX_BYTES = 256 * 1024 * 1024

VECTOR_PROVIDERS = frozenset({"ogr", "delimitedtext", "spatialite", "gpx"})







RASTER_PROVIDERS = frozenset({"gdal"})

_REMOTE_MARKERS = ("/vsicurl", "/vsis3", "/vsigs", "/vsiaz", "/vsiadls", "/vsioss", "/vsiswift", "/vsihdfs",
                   "/vsiwebhdfs", "http://", "https://", "ftp://")




_IN_QGIS: OrderedDict[str, None] = OrderedDict()






_CHILD_UNAVAILABLE = [False]
_QGIS_CHILD_UNAVAILABLE = [False]



_CLOSES_PROJECT = frozenset({"QgsProject.clear", "QgsProject.read", "QgsProject.removeAllMapLayers"})





_COPY_FAILED: set[str] = set()











SPARE_IDLE_S = 86_400.0
_CHILD = SpareChild("ai-agent-code-spare")

_SPARE, _SPARE_LOCK = _CHILD.held, _CHILD.lock
_SPARE_OFF = [False]


def _fingerprint(code: str) -> str:
    return hashlib.sha1(code.encode("utf-8")).hexdigest()  # nosec B324


def _ineligible(layer) -> str:

    from qgis.core import QgsRasterLayer, QgsVectorLayer

    if not layer.isValid():
        return "is not valid"
    if source_gone(layer):
        return "lost its file"
    if isinstance(layer, QgsVectorLayer):
        if layer.providerType() not in VECTOR_PROVIDERS:
            return "is not a local file layer"
    elif isinstance(layer, QgsRasterLayer):
        if layer.providerType() not in RASTER_PROVIDERS:
            return "is not a local file layer"
    else:
        return "is not a local file layer"
    source = str(layer.source() or "")
    lowered = source.lower()
    if "authcfg" in lowered:
        return "uses a saved login"
    if any(marker in lowered for marker in tuning.names("remote_markers", _REMOTE_MARKERS)):
        return "is read over the network"
    if isinstance(layer, QgsVectorLayer) and layer.isModified():
        return "has unsaved edits"


    if isinstance(layer, QgsVectorLayer) and layer.auxiliaryLayer() is not None:
        return "has auxiliary storage"
    return ""


def _layer_xml(layer) -> str:








    from qgis.core import QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    document = QDomDocument()
    element = document.createElement("maplayer")
    document.appendChild(element)
    written = layer.writeLayerXml(element, document, QgsReadWriteContext())
    text = document.toString()
    if written is False or not text:
        raise ValueError("QGIS wrote no layer definition")
    return text







_OUTSIDE_FUNCTION_GROUPS = frozenset({"Aggregates", "Map Layers", "Rasters", "Sensors"})
_OUTSIDE_FUNCTIONS = frozenset({
    "get_feature", "get_feature_by_id", "is_selected", "num_selected", "represent_value", "represent_attributes",
    "display_expression", "maptip", "is_attribute_valid", "is_feature_valid", "sqlite_fetch_and_increment",
    "eval", "eval_template", "env", "is_layer_visible", "project_color", "project_color_object",
    "item_variables", "map_credits",
})





_LAYER_VARIABLES = frozenset({
    "layer", "layer_id", "layer_name", "layer_crs", "layer_crs_ellipsoid", "feature", "id", "geometry",
    "row_number",
})


_OUTSIDE_NAMES: tuple | None = None


def _outside_functions() -> frozenset[str]:

    global _OUTSIDE_NAMES
    functions = tuning.names("outside_functions", _OUTSIDE_FUNCTIONS)
    groups = tuning.names("outside_function_groups", _OUTSIDE_FUNCTION_GROUPS)
    if _OUTSIDE_NAMES is None or _OUTSIDE_NAMES[0] != (functions, groups):
        from qgis.core import QgsExpression

        names = set(functions)
        for function in QgsExpression.Functions():
            if groups.intersection(function.groups()):
                names.add(function.name())
                names.update(function.aliases())
        _OUTSIDE_NAMES = ((functions, groups), frozenset(names))
    return _OUTSIDE_NAMES[1]


def _python_function(name: str) -> bool:








    from qgis.core import QgsExpression, QgsExpressionFunction

    index = QgsExpression.functionIndex(name)
    functions = QgsExpression.Functions()
    if not 0 <= index < len(functions):
        return False
    return type(functions[index]).__module__ != QgsExpressionFunction.__module__


def _outside_reference(layer) -> str:












    from qgis.core import Qgis, QgsExpression, QgsFields, QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        return ""
    origin = getattr(QgsFields, "OriginExpression", None)
    if origin is None:
        origin = Qgis.FieldOrigin.Expression
    fields = layer.fields()
    for index in range(fields.count()):
        if fields.fieldOrigin(index) != origin:
            continue
        expression = QgsExpression(layer.expressionField(index) or "")
        name = fields.at(index).name()
        for function in sorted(expression.referencedFunctions()):
            if function in _outside_functions() or function.startswith("overlay_"):
                return f"has an expression field {name!r} that calls {function}()"
            if _python_function(function):
                return f"has an expression field {name!r} that calls {function}(), a function defined in Python"
        for variable in sorted(expression.referencedVariables()):
            if variable not in _LAYER_VARIABLES:
                what = f"@{variable}" if variable else "a variable whose name is computed"
                return f"has an expression field {name!r} that reads {what}"
    return ""


def _joined_layer_ids(layer) -> list[str]:

    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        return []
    ids: list[str] = []
    for info in layer.vectorJoins() or ():
        partner = info.joinLayer()
        identifier = partner.id() if partner is not None else info.joinLayerId()
        if identifier and identifier not in ids:
            ids.append(identifier)
    return ids






_COMMON_ATTRIBUTES = frozenset(
    name
    for kind in (str, bytes, list, dict, set, tuple, io.TextIOWrapper, io.BufferedReader,
                 io.BufferedWriter, io.StringIO, io.BytesIO)
    for name in dir(kind)
)










_READ_ONLY_CLASSES = (
    "QgsFeatureRequest", "QgsDistanceArea", "QgsExpression", "QgsExpressionContext", "QgsGeometry", "QgsFeature",
    "QgsFields", "QgsField", "QgsRectangle", "QgsPointXY", "QgsCoordinateTransform", "QgsCoordinateReferenceSystem",
    "QgsSpatialIndex",
)




_READ_ONLY_KEEP = frozenset({"setName", "setMetadata", "setEditorWidgetSetup", "setDefaultValueDefinition",
                             "setReadOnly"})



_TRAP_METHODS: frozenset[str] | None = None


_FREE_CLASSES: frozenset[str] = frozenset()


def _project_changing_methods() -> frozenset[str]:














    global _TRAP_METHODS, _FREE_CLASSES
    if _TRAP_METHODS is not None:
        return _TRAP_METHODS
    import qgis.core as core

    bases = [base for base in (getattr(core, name, None) for name in code_analysis.TRAP_BASES)
             if isinstance(base, type)]
    read_only: set[str] = set()
    for class_name in _READ_ONLY_CLASSES:
        value = getattr(core, class_name, None)
        if isinstance(value, type):
            read_only.update(dir(value))
    read_only -= _READ_ONLY_KEEP
    names: set[str] = set()
    free: set[str] = set()
    if bases:
        for key, value in vars(core).items():
            if not isinstance(value, type):
                continue
            if not any(issubclass(value, base) for base in bases):
                if key.startswith("Qgs"):
                    free.add(key)
                continue
            names.update(name for name in dir(value)
                         if name not in code_analysis.TRAP_KEEP
                         and name not in _COMMON_ATTRIBUTES
                         and name not in read_only
                         and code_analysis.TRAP_RE.match(name))
    _FREE_CLASSES = frozenset(free)
    _TRAP_METHODS = frozenset(names)
    return _TRAP_METHODS


def plan(code: str, *, eligibility_only: bool = False) -> dict:















    analysis = code_analysis.analyze(code)
    reason = analysis.live_reason(changing=_project_changing_methods(), free_classes=_FREE_CLASSES)
    if reason:
        return {"reason": reason}
    if not analysis.needs_qgis:
        if eligibility_only:
            return {"reason": "", "needs_qgis": False}
        return {"reason": "", "needs_qgis": False, "layers": [], "project": {}, "workspace": security.workspace_dir(),
                "read_roots": security.read_roots(), "write_roots": security.write_roots()}


    from qgis.core import QgsMapLayer, QgsProject, QgsRasterLayer, QgsUnitTypes, QgsVectorLayer  # noqa: F401

    project = QgsProject.instance()
    dynamic = analysis.lists_layers

    written = analysis.helper_layer_names
    helper_names = {code_namespace.loose_name(name) for name in written}



    layers = project.mapLayers()
    over_limit = {"reason": f"reaches more than {MAX_LAYERS} layers"}
    if dynamic and len(layers) > MAX_LAYERS:
        return over_limit
    known = set()
    pending = deque()
    for layer_id, layer in layers.items():
        if dynamic and not written:
            pending.append(layer)
            continue
        name = layer.name()
        loose = code_namespace.loose_name(name) if written else None
        if written:
            known.add(loose)
        if dynamic or (name and name in code) or layer_id in code or loose in helper_names:
            pending.append(layer)
            if len(pending) > MAX_LAYERS:
                return over_limit
    missing = sorted(name for name in written
                     if code_namespace.loose_name(name) not in known and name not in layers)
    if missing:
        return {"reason": f"layer({missing[0]!r}) names no layer of this project"}
    partners: set[str] = set()
    seen: set[str] = set()
    reached = []
    while pending:
        layer = pending.popleft()
        layer_id = layer.id()
        if layer_id in seen:
            continue
        if len(seen) >= MAX_LAYERS:
            return over_limit
        seen.add(layer_id)
        why = (("could not be rebuilt in a separate process earlier this session" if layer_id in _COPY_FAILED
                else "") or _ineligible(layer) or _outside_reference(layer))
        if why:


            origin = "joined " if layer_id in partners else ""
            return {"reason": f"{origin}layer {layer.name()!r} {why}"}
        reached.append(layer)
        for partner_id in _joined_layer_ids(layer):
            partner = layers.get(partner_id)
            if partner is None or partner_id in seen or partner_id in partners:
                continue
            partners.add(partner_id)
            pending.append(partner)
    if not hasattr(QgsMapLayer, "setId") and any(layer.id() in code for layer in reached):
        return {"reason": "names a layer id this QGIS cannot give a copied layer"}
    if eligibility_only:
        return {"reason": "", "needs_qgis": True}
    chosen: list[dict] = []
    for layer in reached:
        is_vector = isinstance(layer, QgsVectorLayer)
        try:
            xml = _layer_xml(layer)
        except Exception as exc:  # noqa: BLE001
            return {"reason": f"layer {layer.name()!r} cannot be described: {exc}"}
        crs = layer.crs()
        chosen.append({
            "id": layer.id(),
            "name": layer.name(),
            "kind": "vector" if is_vector else "raster",
            "provider": layer.providerType(),
            "source": layer.source(),
            "subset": layer.subsetString() if is_vector else "",
            "crs_wkt": crs.toWkt() if crs.isValid() else "",
            "xml": xml,
        })






    held_back, layer_names = [], []
    if not dynamic and analysis.helper_computed:
        held_back = [{"id": layer.id(), "name": layer.name()} for layer in layers.values()
                     if layer.id() not in seen]
        if held_back:
            layer_names = [layer.name() for layer in code_namespace.ordered_layers(project)]
    project_crs = project.crs()
    return {
        "reason": "",
        "needs_qgis": True,
        "workspace": security.workspace_dir(),
        "read_roots": security.read_roots(),
        "write_roots": security.write_roots(),
        "layers": chosen,
        "held_back": held_back,
        "layer_names": layer_names,
        "project": {
            "crs_wkt": project_crs.toWkt() if project_crs.isValid() else "",
            "ellipsoid": project.ellipsoid(),

            "distance_units": QgsUnitTypes.encodeUnit(project.distanceUnits()),
            "area_units": QgsUnitTypes.encodeUnit(project.areaUnits()),
            "file_name": project.fileName(),
            "home_path": project.homePath(),
        },
    }


def isolation_enabled() -> bool:







    return tuning.flag("execute_code", "isolated_enabled", True)


def runs_isolated(args: dict) -> bool:

    code = str(args.get("code") or "")
    if not code or not isolation_enabled():
        return False
    if _fingerprint(code) in _IN_QGIS or _CHILD_UNAVAILABLE[0]:
        return False
    if not python_for_child():
        return False
    try:
        planned = plan(code, eligibility_only=True)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"execute_code isolation check failed: {exc}")
        return False
    if planned.get("reason"):
        return False

    return not (planned.get("needs_qgis") and _QGIS_CHILD_UNAVAILABLE[0])


def _stop(process) -> None:

    process.terminate()
    try:
        process.wait(timeout=STOP_GRACE_S)
        return
    except subprocess.TimeoutExpired:
        process.kill()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired as exc:
        log_warning(f"execute_code child did not exit after kill: {exc}")


def _read_text(path: str, limit: int) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""





_WINDOWS_FAULTS = {0xC0000005: "access violation", 0xC000008E: "float divide by zero",
                   0xC0000091: "float overflow", 0xC0000094: "int divide by zero",
                   0xC0000095: "integer overflow", 0xC0000006: "page error",
                   0xC00000FD: "stack overflow"}
_FRAME = re.compile(r'^\s*File "([^"]*)", line (\d+) in (\S+)', re.MULTILINE)
_LIBRARY_ROOT = re.compile(r"site-packages|dist-packages|lib|python\d+(\.\d+)?", re.IGNORECASE)






_EXECUTOR_KEYS = frozenset({"needs_permission", "isolated", code_tripwire.CREATED_KEY})
_FACT_TYPES = (int, float, bool)


def _fact(value):

    if isinstance(value, str):
        return str.__str__(value)
    return value if type(value) in _FACT_TYPES else None


def plain_facts(facts) -> dict:


    out: dict = {}
    if type(facts) is not dict:
        return out
    for fact, value in list(facts.items()):
        value = _fact(value)
        if isinstance(fact, str) and not fact.startswith("_") and fact not in _EXECUTOR_KEYS and value is not None:
            out[str.__str__(fact)] = value
    return out


def raised_hint(exc_type: str) -> dict:




    builtin = getattr(builtins, exc_type, None)
    kind = exc_type if isinstance(builtin, type) and issubclass(builtin, BaseException) else "other"
    return {"hint": "code_raised", "variant": kind}


def _crashed_in(log_path: str, exit_code: int) -> tuple:






    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 65_536))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return "", "", 0
    head, _, dump = shape_stack(text, len(text) + 1).partition("\n")
    kind, _, fault = head.partition(": ")
    if kind == "Windows fatal exception":
        code = exit_code & 0xFFFFFFFF
        if fault.strip() != _WINDOWS_FAULTS.get(code, f"code 0x{code:08x}"):
            return "", "", 0
    elif kind != "Fatal Python error":
        return "", "", 0
    blocks = [block for block in re.split(r"\n\s*\n", dump)
              if block.lstrip().startswith(("Thread ", "Current thread "))]
    current = [block for block in blocks if block.lstrip().startswith("Current thread ")]
    frames = _FRAME.findall((current or blocks or [""])[-1])
    inner = next(((path, line, func) for path, line, func in frames
                  if not path.startswith("<frozen") and path != "<snippet-owner>"), None)
    snippet_line = next((int(line) for path, line, _func in frames if path == "<snippet>"), 0)
    if inner is None:
        return fault.strip(), "", snippet_line
    parts = re.split(r"[\\/]+", inner[0])
    cut = max((at for at, part in enumerate(parts) if _LIBRARY_ROOT.fullmatch(part)), default=-1)
    where = "/".join(parts[cut + 1:]) if cut >= 0 else parts[-1]
    return fault.strip(), f"{where}:{inner[1]} {inner[2]}", snippet_line


class _TooBig(Exception):
    pass


class _Measured:


    def __init__(self, handle, room: int):
        self._handle, self._room = handle, room
        self.size = 0
        self.digest = hashlib.sha1()  # nosec B324

    def write(self, data) -> int:
        self.size += len(data)
        if self.size > self._room:
            raise _TooBig
        self.digest.update(data)
        return self._handle.write(data)





_DATA_GLOBALS = frozenset({
    ("builtins", "complex"), ("builtins", "set"), ("builtins", "frozenset"), ("builtins", "bytearray"),
    ("collections", "OrderedDict"),
    ("datetime", "date"), ("datetime", "datetime"), ("datetime", "time"), ("datetime", "timedelta"),
    ("datetime", "timezone"),
    ("numpy", "ndarray"), ("numpy", "dtype"),
    ("numpy.core.multiarray", "_reconstruct"), ("numpy.core.multiarray", "scalar"),
    ("numpy._core.multiarray", "_reconstruct"), ("numpy._core.multiarray", "scalar"),
})


class _PlainData(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) in _DATA_GLOBALS:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"{module}.{name} is not plain data")


def _module(name: str):

    importer = code_guard_runtime.build_safe_builtins()["__import__"]
    parent, _, leaf = name.rpartition(".")
    return getattr(importer(parent, None, None, (leaf,), 0), leaf) if parent else importer(name)


def _send_names(kept: dict, folder: str) -> tuple[list, dict, list]:

    files: list[dict] = []
    modules: dict[str, str] = {}
    left_out: list[str] = []
    room = NAMES_MAX_BYTES
    for index, (name, value) in enumerate(sorted(kept.items())):
        if isinstance(value, types.ModuleType):
            modules[name] = value.__name__
            continue
        path = os.path.join(folder, f"in{index}.pkl")
        try:
            with open(path, "wb") as handle:
                sink = _Measured(handle, room)
                pickle.Pickler(sink, protocol=4).dump(value)
        except Exception:  # noqa: BLE001
            left_out.append(name)
            continue
        room -= sink.size
        files.append({"name": name, "file": os.path.basename(path), "sha1": sink.digest.hexdigest()})
    return files, modules, left_out


def _names_back(status: dict, folder: str) -> dict:

    values: dict = {}
    not_kept = [str(name) for name in status.get("not_kept") or []]
    for entry in status.get("names") or []:
        name = str(entry.get("name") or "")
        try:
            with open(os.path.join(folder, os.path.basename(str(entry.get("file") or ""))), "rb") as handle:
                values[name] = _PlainData(handle).load()  # nosec B301
        except Exception:  # noqa: BLE001
            not_kept.append(name)
    for name, module in (status.get("modules") or {}).items():
        try:
            values[str(name)] = _module(str(module))
        except Exception:  # noqa: BLE001
            not_kept.append(str(name))
    deleted = [str(name) for name in status.get("deleted") or []]
    lost = {str(name): str(kind) for name, kind in (status.get("lost") or {}).items()}
    lost.update({name: lost.get(name, "") for name in not_kept})


    return {"values": values, "drop": deleted + list(lost), "not_kept": not_kept, "lost": lost}


def _store_names(chat: str, values: dict, drop: list, lost: dict | None = None) -> None:

    names = dict(values)

    held = {name for name, kind in (lost or {}).items() if kind == "QgsProject"}
    if held:
        from qgis.core import QgsProject

        names.update(dict.fromkeys(held, QgsProject.instance()))
    code_runtime.keep(chat, names, set(), lost={k: v for k, v in (lost or {}).items() if k not in held},
                      removed=drop)


def _put_names(out: dict, status: dict, folder: str) -> None:
    names = _names_back(status, folder)
    out["_names"] = names
    if names["not_kept"]:

        out["not_kept"] = names["not_kept"]


def _cap(text: str) -> str:
    return cut_string(text, MAX_OUTPUT)


def _put_capped(out: dict, key: str, text: str, true_len=None) -> None:
    out[key] = _cap(text)
    length = true_len or len(text)
    if length > MAX_OUTPUT:
        out[f"{key}_chars"] = length


def _spare_key(python: str) -> str:


    environment = _environment(python, "<work>")
    return hashlib.sha256(json.dumps([python, sorted(environment.items())]).encode("utf-8")).hexdigest()


def _spawn(python: str, work_dir: str, args: list, stdin) -> subprocess.Popen:
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} \
        if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    with open(os.path.join(work_dir, "worker.log"), "wb") as log_handle:
        return subprocess.Popen(  # nosec B603
            [python, "-s", _WORKER, *args],
            cwd=work_dir,
            env=_environment(python, work_dir),
            stdin=stdin,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **kwargs,
        )


def _start_spare(python: str, *, generation=None, background=False) -> None:
    def create(ticket):
        if _SPARE_OFF[0] or _QGIS_CHILD_UNAVAILABLE[0] or not isolation_enabled():
            return None
        interpreter = python or python_for_child()
        if not interpreter or ticket is not _CHILD.generation:
            return None
        key = _spare_key(interpreter)
        work_dir = create_managed_temp_dir("execute-code")
        try:
            process = _spawn(interpreter, work_dir, ["--spare"], subprocess.PIPE)
        except OSError as exc:
            log_warning(f"execute_code spare not started: {exc}")
            remove_tree(work_dir)
            return None
        return process, work_dir, key, time.monotonic()

    _CHILD.start(create, _drop, generation=generation, background=background)


def _start_spare_soon(python: str, generation=None) -> None:
    _start_spare(python, generation=generation, background=True)


def start_spare_ahead() -> None:

    _start_spare_soon("")


def _drop(process, work_dir: str) -> None:

    with contextlib.suppress(OSError):
        process.stdin.close()
    if process.poll() is None:
        _stop(process)
    remove_tree(work_dir)


def _take_spare(python: str, generation=None):

    spare = _CHILD.take(generation=generation)
    if spare is None:
        return None
    process, work_dir, key, started = spare
    if process.poll() is not None:

        _SPARE_OFF[0] = True
        _drop(process, work_dir)
        return None
    idle_s = tuning.threshold("code_spare_idle_s", SPARE_IDLE_S, 0.0, SPARE_IDLE_S)
    if time.monotonic() - started > idle_s or key != _spare_key(python):
        _drop(process, work_dir)
        return None
    return process, work_dir


def shutdown() -> None:

    spare = _CHILD.take(shutdown=True)
    if spare is not None:
        _drop(spare[0], spare[1])


def run_child(code: str, planned: dict, python: str, cancel_check, timeout_s: float,
              poll_s: float = POLL_S) -> dict:








    needs_qgis = bool(planned.get("needs_qgis"))
    generation = _CHILD.generation
    spare = _take_spare(python, generation) if needs_qgis else None
    work_dir = spare[1] if spare else create_managed_temp_dir("execute-code")
    names_dir = os.path.join(work_dir, "names")
    job_path = os.path.join(work_dir, "job.json")
    status_path = os.path.join(work_dir, "status.json")
    stdout_path = os.path.join(work_dir, "stdout.txt")
    log_path = os.path.join(work_dir, "worker.log")
    started = time.monotonic()
    try:
        os.makedirs(names_dir, exist_ok=True)
        name_files, modules, left_out = _send_names(planned.get("kept") or {}, names_dir)
        if left_out:
            return {"_fallback": "kept_names", "detail": ", ".join(left_out)}
        job = {
            "code": code,
            "plugin_root": _PLUGIN_ROOT,
            "needs_qgis": needs_qgis,
            "stdout_path": stdout_path,
            "layers": planned.get("layers") or [],
            "held_back": planned.get("held_back") or [],
            "layer_names": planned.get("layer_names") or [],
            "project": planned.get("project") or {},
            "workspace": planned.get("workspace") or "",
            "read_roots": planned["read_roots"] if "read_roots" in planned else security.read_roots(),
            "write_roots": planned.get("write_roots") or {},

            "granted": planned.get("granted") or ce.D,

            "server_ok": (planned.get("server_ok") if isinstance(planned.get("server_ok"), (bool, list))
                          else list(planned.get("server_ok") or ())),

            "own_files": list(planned.get("own_files") or ()),


            "temp_dir": tempfile.gettempdir(),
            "max_output_chars": code_guard_io.MAX_OUTPUT_CHARS,
            "max_result_chars": MAX_RESULT_CHARS,
            "names_dir": names_dir,
            "names": name_files,
            "modules": modules,
            "max_names_bytes": NAMES_MAX_BYTES,
        }
        with open(job_path, "w", encoding="utf-8") as handle:
            json.dump(job, handle, ensure_ascii=False)
        process = None
        if spare:
            process = spare[0]
            try:
                process.stdin.write(f"{job_path}\t{status_path}\n".encode())
                process.stdin.close()
            except OSError:
                with contextlib.suppress(OSError):
                    process.stdin.close()
                _stop(process)
                process = None
            spare = None
        if process is None:
            try:
                process = _spawn(python, work_dir, [job_path, status_path], subprocess.DEVNULL)
            except OSError as exc:
                return {"_fallback": "setup", "detail": start_refused(exc)}
        if needs_qgis:
            _start_spare_soon(python, generation)
        try:
            while process.poll() is None:
                if cancel_check is not None and cancel_check():
                    _stop(process)
                    return {
                        **tool_error("execute_code was stopped.", "CANCELLED"),
                        "executed": False,
                        "stdout": _cap(_read_text(stdout_path, code_guard_io.MAX_OUTPUT_CHARS)),
                        "isolated": True,
                    }
                if time.monotonic() - started > timeout_s:
                    _stop(process)
                    return tool_error(
                        f"execute_code stopped after {int(timeout_s)} s.", "EXEC_TIMEOUT",
                        hint="exec_timeout", executed=False,
                        stdout=_cap(_read_text(stdout_path, code_guard_io.MAX_OUTPUT_CHARS)),
                        timeout_s=int(timeout_s), isolated=True,
                    )
                time.sleep(poll_s)
        finally:
            if process.poll() is None:
                _stop(process)
        status = read_json(status_path)
        _CHILD_CREATED.paths = [str(p) for p in (status.get("created") or []) if isinstance(p, str)]



        security.note_own_paths([entry.get("path") for entry in (status.get("files") or [])
                                 if isinstance(entry, dict) and isinstance(entry.get("path"), str)
                                 and security.validate_path(entry["path"], write=True) is None])
        stdout = _read_text(stdout_path, code_guard_io.MAX_OUTPUT_CHARS)
        dropped = status.get("stdout_dropped")
        if dropped:
            stdout += (f"\n\n[TRUNCATED: {int(dropped):,} more characters were printed, showing the first "
                       f"{code_guard_io.MAX_OUTPUT_CHARS:,}]")
        phase = str(status.get("phase") or "")
        if phase == "done" and status.get("names_failed"):

            return {"_fallback": "kept_names", "detail": str(status.get("names_failed"))}
        if phase == "done" and status.get("layer_copy_failed"):


            return {"_fallback": "layer_copy", "detail": str(status.get("layer_copy_failed")),
                    "layer_id": str(status.get("layer_id") or ""), "stdout": _cap(stdout)}
        if phase == "done" and status.get("needs_qgis"):
            line = status.get("needs_qgis_line")
            return {"_fallback": "needs_qgis", "detail": str(status.get("needs_qgis")),
                    "line": line if isinstance(line, int) else 0, "quiet": status.get("needs_qgis_quiet") is True,
                    "stdout": _cap(stdout)}
        if phase == "done" and status.get("needs_layer") is not None:
            return {"_fallback": "needs_layer", "detail": str(status.get("needs_layer")),
                    "files": [str(entry.get("path")) for entry in (status.get("files") or [])
                              if isinstance(entry, dict) and entry.get("path")],
                    "stdout": _cap(stdout)}
        if phase == "done" and (status.get("needs_permission") or status.get("refused")):
            out = _tripped(status, stdout)
            _put_names(out, status, names_dir)
            return out
        if phase == "done" and status.get("ok"):
            out = {"executed": True, "isolated": True}
            _put_capped(out, "stdout", stdout)
            if status.get("result_set"):
                images = status.get("images")
                if isinstance(images, dict):
                    out.update({k: v for k, v in images.items()
                                if k in code_namespace.IMAGE_KEYS and isinstance(v, str)})
                text = str(status.get("result") or "null")
                parsed = len(text) <= MAX_OUTPUT
                if parsed:
                    try:
                        out["result"] = json.loads(text)
                    except ValueError:
                        parsed = False
                if not parsed:

                    _put_capped(out, "result", text, status.get("result_chars"))
                out["result_type"] = str(status.get("result_type") or "")
            else:
                out["result_set"] = False



            made = [str(entry.get("path")) for entry in (status.get("files") or [])
                    if isinstance(entry, dict) and entry.get("path")]
            if made:
                out["files_written"] = made

            shown = [path for path in (status.get("show_files") or [])
                     if isinstance(path, str) and security.validate_read(path) is None and os.path.isfile(path)]
            if shown:
                out["files"] = [{"path": path} for path in shown]
            _put_names(out, status, names_dir)
            return out
        if phase == "done":
            exc_type = str(status.get("type") or "Error")
            message = str(status.get("message") or "")


            written = [str(entry.get("path")) for entry in (status.get("files") or [])
                       if isinstance(entry, dict) and entry.get("path")]
            out = {
                **tool_error(f"execute_code raised {exc_type}: {message}", "EXEC_RUNTIME_ERROR"),
                "executed": False,
                "stdout": _cap(stdout),
                "traceback": _cap(str(status.get("traceback") or "")),
                "_exc_type": exc_type,
                "_exc_message": message,
                "_exc_name": str(status.get("name") or ""),
                "isolated": True,
                "execution_state": "partial" if written else "unknown",
            }

            coded = status.get("coded")
            if isinstance(coded, dict) and coded.get("hint"):
                out.setdefault("hint", str(coded["hint"]))

                for fact, value in plain_facts(coded.get("facts")).items():
                    out.setdefault(fact, value)
            if "hint" not in out:
                out.update(raised_hint(exc_type))
            if written:
                out["files_written"] = written

            _put_names(out, status, names_dir)
            return out
        if phase == "running":
            fault, frame, line = _crashed_in(log_path, process.returncode)
            fault = fault or exit_name(process.returncode)
            where = f" ({fault})" if fault else ""
            if frame.startswith("<snippet>"):
                where += f" at snippet line {line}"
            elif frame:
                where += f" inside {frame}" + (f", called from snippet line {line}" if line else "")
            return tool_error(
                f"The separate Python process running this snippet ended with exit code "
                f"{process.returncode}{where} before it finished. QGIS itself was not affected.",
                "EXEC_CRASHED", hint="exec_crashed", executed=False, stdout=_cap(stdout),
                exit_code=process.returncode, isolated=True,
                **({"crashed_in": frame} if frame else {}),
                **({"snippet_line": line} if line else {}),
            )
        detail = str(status.get("setup_error") or _tail(log_path, 800)
                     or f"exit code {exit_name(process.returncode) or process.returncode}")
        if os.path.exists(stdout_path):






            return tool_error(
                f"The snippet ran in a separate Python process, but its answer could not be "
                f"read back: {detail}",
                "EXEC_RUNTIME_ERROR", hint="exec_answer_unreadable", executed=False,
                stdout=_cap(stdout), isolated=True,
            )
        return {"_fallback": "setup", "detail": detail}
    finally:
        if spare is not None:
            _drop(spare[0], work_dir)
        else:
            remove_tree(work_dir)


def _tripped(status: dict, stdout: str) -> dict:






    written = [str(entry.get("path")) for entry in (status.get("files") or [])
               if isinstance(entry, dict) and entry.get("path")]
    need = status.get("needs_permission")
    if need:
        out = tool_error(
            f"The snippet {need.get('reason') or 'went past its class'}, which needs the user's "
            "permission. Nothing after that call ran.",
            "NEEDS_PERMISSION", hint="exec_needs_permission", executed=False, isolated=True,
            needs_permission={"class": str(need.get("class") or ce.D), "reason": str(need.get("reason") or ""),
                              "server": bool(need.get("server")),
                              "target": str(need.get("target") or "")},
            stdout=_cap(stdout),
        )
    else:
        out = tool_error(
            f"execute_code stopped: the snippet {status.get('refused')}. Nothing after that call ran.",
            "PERMISSION_DENIED", hint="snippet_call_refused", executed=False, isolated=True,
            stdout=_cap(stdout), refused=str(status.get("refused") or ""),
        )
    if written:
        out["files_written"] = written
        out["execution_state"] = "partial"
    return out



_PREREAD_TOO_SLOW: set[str] = set()


def _written_strings(code: str) -> set[str] | None:

    strings = code_analysis.analyze(code).strings
    return None if strings is None else {text.casefold() for text in strings}


def _web_service_layers(code: str) -> list:







    from qgis.core import QgsProject, QgsVectorLayer

    written = _written_strings(code)
    return [layer for layer in QgsProject.instance().mapLayers().values()
            if isinstance(layer, QgsVectorLayer) and layer.isValid()
            and layer.id() not in _PREREAD_TOO_SLOW
            and str(layer.providerType() or "").lower() in WEB_SERVICE_PROVIDERS
            and _named(layer, code, written)]


def _named(layer, code: str, written: set[str] | None) -> bool:
    name = layer.name()
    if layer.id() in code:
        return True
    if not name:
        return False
    return name in code if written is None else name.casefold() in written


def too_large_web_layer(code: str) -> str:

    from qgis.core import QgsProject

    written = _written_strings(code)
    for layer_id in sorted(_PREREAD_TOO_SLOW):
        layer = QgsProject.instance().mapLayer(layer_id)
        if layer is not None and _named(layer, code, written):
            return layer.name()
    return ""


def runs_in_task(args: dict) -> bool:

    return runs_isolated(args) or reads_web_services(args)


def reads_web_services(args: dict) -> bool:

    try:
        return bool(_web_service_layers(str(args.get("code") or "")))
    except Exception as exc:  # noqa: BLE001
        log_warning(f"execute_code web service check failed: {exc}")
        return False


def _web_service_sources(code: str) -> list:
    from .layer_lookup import safe_feature_source

    out = []
    for layer in _web_service_layers(code):
        src, err = safe_feature_source(layer)
        if not err and src is not None:
            out.append((layer.name(), layer.id(), src))
    return out


def _read_web_services(code: str, cancel_check) -> dict | None:









    from qgis.core import QgsFeatureRequest, QgsFeedback

    try:
        sources = run_on_main_thread(_web_service_sources, code, timeout=30)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"execute_code web service pre-read skipped: {exc}")
        return None

    deadline = time.monotonic() + limits.current("WEB_SERVICE_PREREAD_SECONDS")
    for name, layer_id, source in sources:
        request, feedback = QgsFeatureRequest(), background.prime(QgsFeedback())
        if hasattr(request, "setFeedback"):
            request.setFeedback(feedback)
        over, failure = threading.Event(), []

        def reader(source=source, request=request, feedback=feedback, over=over, failure=failure):
            try:
                features = source.getFeatures(request)
                try:
                    for _feature in features:
                        if feedback.isCanceled():
                            break
                finally:
                    features.close()
            except Exception as exc:  # noqa: BLE001
                failure.append(exc)
            finally:
                over.set()

        background.start_kept_thread(reader, name="execute_code web service read")
        while not over.wait(POLL_S):
            if callable(cancel_check) and cancel_check():
                feedback.cancel()
                return tool_error(f"Stopped while the layer {name!r} was read from its service. "
                                  f"Nothing was changed.", "CANCELLED")
            if time.monotonic() > deadline:
                feedback.cancel()
                _PREREAD_TOO_SLOW.add(layer_id)
                log_warning(f"execute_code stopped reading {name!r} ahead of the snippet after "
                            f"{limits.current('WEB_SERVICE_PREREAD_SECONDS'):.0f} s; it is not read ahead again")
                return None
        if failure:
            log_warning(f"execute_code could not read {name!r} ahead of the snippet: {failure[0]}")
    return None


def _plan_with_names(code: str, chat: str) -> dict:

    planned = plan(code)
    if not planned.get("reason"):
        planned["kept"] = code_runtime.kept(chat, only=code_analysis.analyze(code).names_read)
    return planned



_CHILD_CREATED = threading.local()


def run(args: dict, run_in_qgis, api_help) -> dict:







    _CHILD_CREATED.paths = []
    out = _run(args, run_in_qgis, api_help)
    created = list(getattr(_CHILD_CREATED, "paths", None) or [])
    _CHILD_CREATED.paths = []
    if created and isinstance(out, dict):
        out[code_tripwire.CREATED_KEY] = list(dict.fromkeys(created + list(out.get(code_tripwire.CREATED_KEY) or [])))
    return out


def _run(args: dict, run_in_qgis, api_help) -> dict:
    code = str(args.get("code") or "")
    if not isolation_enabled():

        return _in_qgis(args, run_in_qgis)
    cancel_check = net.current_cancel_check()
    chat = code_runtime.current().chat
    try:
        planned = run_on_main_thread(_plan_with_names, code, chat, timeout=30)
    except Exception as exc:  # noqa: BLE001
        planned = {"reason": f"the isolation plan failed: {exc}"}
    if planned.get("reason"):
        return _in_qgis(args, run_in_qgis)

    planned["granted"] = code_runtime.current().granted
    planned["server_ok"] = code_runtime.current().server_ok
    planned["own_files"] = sorted(code_runtime.current().own_files)





    timeout_s = min(limits.current("EXECUTE_CODE_MAX_SECONDS"), float(code_runtime.current().timeout_s))
    try:
        outcome = run_child(code, planned, python_for_child(), cancel_check, timeout_s)
    except Exception as exc:  # noqa: BLE001
        outcome = {"_fallback": "setup", "detail": f"{type(exc).__name__}: {exc}"}
    fallback = outcome.pop("_fallback", "")
    names = outcome.pop("_names", None)
    if names and (names["values"] or names["drop"]):
        try:
            run_on_main_thread(_store_names, chat, names["values"], names["drop"], names["lost"], timeout=10)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"execute_code could not keep the names of its separate process: {exc}")
    if fallback == "kept_names":

        return _in_qgis(args, run_in_qgis)
    if fallback == "layer_copy":




        failed = str(outcome.get("layer_id") or "")
        planned_ids = [str(entry.get("id") or "") for entry in planned.get("layers") or []]
        _COPY_FAILED.update([failed] if failed else planned_ids)
        _COPY_FAILED.discard("")
        return _in_qgis(args, run_in_qgis)
    if fallback == "needs_layer":




        _IN_QGIS[_fingerprint(code)] = None
        while len(_IN_QGIS) > 256:
            _IN_QGIS.popitem(last=False)
        if planned.get("granted") == ce.R and not outcome.get("files"):
            return _in_qgis(args, run_in_qgis)
        return tool_error(
            f"execute_code stopped at layer({outcome.get('detail')!r}): the snippet ran in a separate "
            f"Python process that holds a copy of the layers its text names, and that project layer "
            f"is not one of them. The lines before it ran (a file they wrote is written) and the "
            f"project was not changed. The same code sent again runs inside QGIS.",
            "EXEC_RUNTIME_ERROR", executed=False, isolated=True, stdout=outcome.get("stdout", ""),
            **({"files_written": outcome["files"], "execution_state": "partial"} if outcome.get("files")
               else {"execution_state": "unknown"}),
        )
    if fallback == "needs_qgis":


        _IN_QGIS[_fingerprint(code)] = None
        while len(_IN_QGIS) > 256:
            _IN_QGIS.popitem(last=False)
        trapped = str(outcome.get("detail") or "a project-changing call")
        if trapped not in _CLOSES_PROJECT and (
                outcome.get("quiet") or code_analysis.analyze(code).quiet_before(int(outcome.get("line") or 0))):




            return _in_qgis(args, run_in_qgis)





        what = "needs QGIS" if trapped.startswith("a write over ") else "changes the project"
        return tool_error(
            f"execute_code stopped at {trapped}, which {what}: the snippet ran "
            f"in a separate Python process up to that call and stopped there, so the lines "
            f"before it ran (a file they wrote is written) and the project was not changed.",
            "EXEC_RUNTIME_ERROR", hint="exec_stopped_at_project_change", executed=False, isolated=True,
            stdout=outcome.get("stdout", ""), stopped_at=str(trapped),
        )
    if fallback == "setup":
        detail = outcome.get("detail") or "no detail"
        if planned.get("needs_qgis"):

            _QGIS_CHILD_UNAVAILABLE[0] = True
            scope = "for QGIS snippets"
        else:
            _CHILD_UNAVAILABLE[0] = True
            scope = "for every snippet"
        log_warning(f"execute_code cannot start its separate process {scope}, it runs inside QGIS "
                    f"from now on: {detail}")
        return _in_qgis(args, run_in_qgis)
    exc_type = outcome.pop("_exc_type", "")
    exc_message = outcome.pop("_exc_message", "")
    exc_name = outcome.pop("_exc_name", "")


    help_text = code_runtime.dropped_help(chat, exc_name) if exc_name else ""
    if not help_text and exc_type in ("AttributeError", "NameError", "TypeError"):
        try:
            exc = {"AttributeError": AttributeError, "NameError": NameError, "TypeError": TypeError}[exc_type](
                exc_message)
            help_text = run_on_main_thread(api_help, exc, timeout=10)
        except Exception:  # noqa: BLE001
            help_text = ""
    if not help_text:



        try:
            help_text = code_hints.code_help(exc_type, exc_message)
        except Exception:  # noqa: BLE001
            help_text = ""
    if help_text:
        outcome["api"] = help_text
    return outcome


def _in_qgis(args: dict, run_in_qgis) -> dict:






    stopped = _read_web_services(str(args.get("code") or ""), net.current_cancel_check())
    if stopped is not None:
        return stopped
    return run_on_main_thread(_in_context, code_runtime.current(), run_in_qgis, args,
                              timeout=limits.current("EXECUTE_CODE_MAX_SECONDS") + 60)


def _in_context(context, run_in_qgis, args: dict) -> dict:
    with code_runtime.calling(context):


        ready = getattr(context, "before_in_qgis", None)
        if callable(ready):
            ready()
        return run_in_qgis(args)
