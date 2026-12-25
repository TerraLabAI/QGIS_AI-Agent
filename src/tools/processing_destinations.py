# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import contextlib
import os
import re

from qgis.core import Qgis, QgsApplication, QgsProcessingOutputLayerDefinition, QgsProject

from ..core import security, tool_rules
from ..core.host_platform import resolved
from ..core.layer_release import remove_layers
from ..core.logger import log_warning
from ..core.output_paths import gpkg_sink_uri, gpkg_table_target
from ..core.processing_inputs import parameter_sources
from ..core.qt_compat import enum_member
from ..core.tool_registry import tool_error
from ._layers import resolve_layer
from .layer_files import same_file, source_file
from .processing_decisions import _LAYER_ERROR_RE


def _fid_blocks_geopackage(layer_ids) -> bool:










    from qgis.core import QgsProject, QgsVectorLayer

    for layer_id in layer_ids or ():
        layer = QgsProject.instance().mapLayer(layer_id)
        if not isinstance(layer, QgsVectorLayer):
            continue
        index = layer.fields().lookupField("fid")
        if index < 0:
            continue
        try:
            keys = set(layer.dataProvider().pkAttributeIndexes() or [])
        except Exception:  # noqa: BLE001
            keys = set()
        if index not in keys:
            return True
    return False


def fid_keyed_destinations(alg, plans, run_parameters: dict, layer_ids) -> list:








    try:
        provider = alg.provider().id() if alg.provider() is not None else ""
    except Exception:  # noqa: BLE001
        provider = ""
    if provider not in ("native", "qgis") or not _fid_blocks_geopackage(layer_ids):
        return []
    sinks = {d.name() for d in alg.parameterDefinitions() if d.type() == "sink"}
    taken = {field.name().casefold() for layer_id in layer_ids or ()
             for layer in [QgsProject.instance().mapLayer(layer_id)] if layer is not None and hasattr(layer, "fields")
             for field in layer.fields()}
    key = next(name for name in ("fid_gpkg", *(f"fid_gpkg_{n}" for n in range(2, 100)), "fid_gpkg_x")
               if name not in taken)
    notes = []
    for kind, name, payload in plans:
        if name not in sinks:
            continue
        if kind == "file" and payload.lower().endswith(".gpkg"):
            uri = gpkg_sink_uri(payload, os.path.splitext(os.path.basename(payload))[0])
        elif kind == "table":
            uri = payload[2]
        else:
            continue
        if uri is None:
            continue
        definition = QgsProcessingOutputLayerDefinition(uri)
        definition.createOptions = {"layerOptions": [f"FID={key}"]}
        run_parameters[name] = definition
        notes.append(f"{name}: an input's fid field is not a GeoPackage feature id, so the GeoPackage "
                     f"keys its rows on {key} and keeps fid as written")
    return notes


def _any_table_without_geometry(layer_ids) -> bool:

    from qgis.core import QgsProject, QgsVectorLayer

    for layer_id in layer_ids or ():
        layer = QgsProject.instance().mapLayer(layer_id)
        if isinstance(layer, QgsVectorLayer):
            try:
                if not layer.isSpatial():
                    return True
            except Exception:  # noqa: BLE001  # nosec B112
                continue
    return False

def _temporary_suffix(definition, layer_ids=()) -> str:






    for method, choices in (("supportedOutputVectorLayerExtensions", ("gpkg", "fgb", "geojson", "sqlite")),
                            ("supportedOutputRasterLayerExtensions", ("tif", "tiff"))):
        supported_method = getattr(definition, method, None)
        if not callable(supported_method):
            continue
        try:
            supported = {str(ext).lower().lstrip(".") for ext in supported_method()}
        except Exception as exc:  # noqa: BLE001
            log_warning(f"_temporary_suffix: {method} failed: {exc}")
            continue
        for ext in choices:
            if ext in supported:
                if ext == "gpkg" and _fid_blocks_geopackage(layer_ids):
                    return _fid_safe_suffix(definition, layer_ids)
                return "." + ext
    try:
        extension = str(definition.defaultFileExtension() or "").lstrip(".")
    except Exception:  # noqa: BLE001
        return ""
    return "." + extension if extension and re.fullmatch(r"[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*", extension) else ""


def _fid_safe_suffix(definition, layer_ids=()) -> str:






    try:
        supported = {str(ext).lower().lstrip(".")
                     for ext in definition.supportedOutputVectorLayerExtensions()}
    except Exception:  # noqa: BLE001
        return ".gpkg"
    order = ("sqlite", "geojson", "fgb") if _any_table_without_geometry(layer_ids) else ("fgb", "geojson", "sqlite")
    for ext in order:
        if ext in supported:
            return "." + ext
    return ".gpkg"


def _destination_names(alg) -> set:

    try:
        return {d.name() for d in alg.parameterDefinitions()
                if getattr(d, "isDestination", lambda: False)()}
    except Exception:  # noqa: BLE001
        return set()


_FILE_EXTENSION_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{1,7}$")


def _reads_as_destination(value) -> bool:

    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    return (text == "TEMPORARY_OUTPUT" or text.startswith(("memory:", "ogr:", "~")) or "/" in text
            or "\\" in text or gpkg_table_target(text) is not None or bool(_FILE_EXTENSION_RE.search(text)))


def _output_names(alg, parameters, label: str) -> tuple:




















    if not isinstance(parameters, dict):
        return parameters, [], None
    try:
        definitions = [(d.name(), bool(getattr(d, "isDestination", lambda: False)()))
                       for d in alg.parameterDefinitions()]
    except Exception:  # noqa: BLE001
        return parameters, [], None
    outputs = [name for name, destination in definitions if destination]
    if not outputs:
        return parameters, [], None
    names = [name for name, _destination in definitions]
    listed = ", ".join(outputs)
    fixed, renamed, unknown = dict(parameters), [], []
    for key in parameters:
        if key in names:
            continue
        same = [name for name in names if name.casefold() == str(key).casefold()]
        if not same:
            unknown.append(key)
            continue
        if not any(name in outputs for name in same):
            continue
        if len(same) > 1 or same[0] in parameters:
            said = (f"'{key}' matches {' and '.join(same)} of {label} without case" if len(same) > 1
                    else f"'{key}' and '{same[0]}' both give the output {same[0]} of {label}")
            return parameters, [], tool_error(f"{said}; nothing was run.", "INVALID_ARGS",
                                              hint="processing_output_one_name", outputs=outputs)
        fixed[same[0]] = fixed.pop(key)
        renamed.append(f"{key} read as the output {same[0]}")
    stray = [key for key in unknown if _reads_as_destination(parameters[key])]
    if not stray or all(name in fixed for name in outputs):
        return fixed, renamed, None
    inputs = [name for name in names if name not in outputs]
    taken = [key for key in stray if _names_a_kept_file(parameters[key], fixed, inputs)]
    missing = _missing_inputs(alg, fixed)
    if not taken and not missing:
        return parameters, [], tool_error(
            f"{label} has no parameter named {', '.join(stray)}, so its output would have gone to a "
            f"temporary file instead of the path given; nothing was run. Output names: {listed}.",
            "INVALID_ARGS", hint="processing_output_exact_name")
    said = f"{label} has no parameter named {', '.join(stray)}"
    if missing:
        said += (f", and its input {missing[0]} is not given" if len(missing) == 1
                 else f", and its inputs {', '.join(missing)} are not given")
    said += "; nothing was run."
    if taken:
        said += (f" The value of {', '.join(taken)} is a file that already exists or one of the call's inputs, "
                 f"so it is not read as where to write.")
    if inputs:
        said += f" Input names: {', '.join(inputs)}."

    new_file = len(taken) < len(stray)
    variant = "_".join(([] if not missing else ["missing"]) + ([] if not new_file else ["new_file"]))
    facts = {**({"missing": missing} if missing else {}), **({"outputs": outputs} if new_file else {})}
    return parameters, [], tool_error(said, "INVALID_ARGS", hint="processing_input_names",
                                      **({"variant": variant} if variant else {}), **facts)


_LAYER_LIST_TYPES = frozenset({"multilayer", "dxflayers"})
_LAYER_INPUT_TYPES = _LAYER_LIST_TYPES | {"source", "vector", "raster", "layer", "mesh", "pointcloud", "annotation"}


def _definitions(alg):
    try:
        return list(alg.parameterDefinitions()) if alg is not None else []
    except Exception:  # noqa: BLE001
        return []


def _type_of(definition) -> str:
    try:
        return str(definition.type() or "").casefold()
    except Exception:  # noqa: BLE001
        return ""


def multiple_layer_type(definition) -> str:
    try:
        layer_type = definition.layerType()
    except (AttributeError, RuntimeError, TypeError):
        return ""
    return getattr(layer_type, "name", "").removeprefix("Type").lower()


def _layer_input_type(definition) -> str:
    kind = _type_of(definition)
    if kind not in _LAYER_INPUT_TYPES or getattr(definition, "isDestination", lambda: False)():
        return ""

    if kind == "multilayer" and multiple_layer_type(definition) == "file":
        return ""
    return kind


def layer_input_types(alg) -> dict[str, str]:

    inputs = {}
    for definition in _definitions(alg):
        kind = _layer_input_type(definition)
        if kind:
            inputs[definition.name()] = kind
    return inputs


def input_kinds(alg) -> dict[str, str]:

    return {definition.name(): "layer input" if _layer_input_type(definition) else _type_of(definition)
            for definition in _definitions(alg)}


def _required_input(param) -> bool:
    if _is_optional(param):
        return False


    try:
        return not param.checkValueIsAcceptable(None)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return getattr(param, "defaultValue", lambda: None)() is None


def _missing_inputs(alg, parameters, layers_only: bool = False) -> list:







    missing = []
    for definition in _definitions(alg):
        name = _required_input_name(definition, layers_only)
        value = (parameters or {}).get(name) if name else True
        if value is None or (isinstance(value, (str, list, tuple)) and not value):
            missing.append(name)
    return missing


def _required_input_name(definition, layers_only: bool) -> str:

    name = ""
    try:
        required = (hasattr(definition, "flags") and not getattr(definition, "isDestination", lambda: False)()
                    and _required_input(definition)
                    and (not layers_only or _layer_input_type(definition)))
        name = definition.name() if required else ""
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Processing parameter not checked for a missing value: {exc}")
    return name


def _names_a_kept_file(value, parameters: dict, inputs) -> bool:

    def path_of(text):
        table = gpkg_table_target(text)
        return os.path.expanduser((table[0] if table else text.split("|", 1)[0]).strip())

    path = path_of(str(value))
    if not path:
        return False
    if not security.refused_share(path) and os.path.exists(path):
        return True
    for key in inputs:
        given = parameters.get(key)
        for item in (given if isinstance(given, (list, tuple)) else [given]):
            if isinstance(item, str) and item.strip() and same_file(path_of(item), path):
                return True
    return False


def _input_file_paths(parameters: dict, destination_names: set) -> set:







    paths = set()
    for item in parameter_sources({k: v for k, v in (parameters or {}).items() if k not in destination_names}):
        if not isinstance(item, str) or not item:
            continue
        candidate = gpkg_table_target(item)

        candidate = candidate[0] if candidate else source_file(re.sub(r"^(?:delimitedtext|ogr|gdal)://", "", item))
        try:
            if (candidate and not candidate.lstrip().startswith(("\\\\", "//"))
                    and os.path.isfile(candidate)):
                paths.add(candidate)
        except (OSError, ValueError):
            continue
    return paths


def _release_table_layers(path: str, table: str, skip_ids=None) -> list:


    removed = []
    skip_ids = set(skip_ids or ())
    project = QgsProject.instance()
    wanted = f"layername={table}".lower()
    for layer_id, layer in list(project.mapLayers().items()):
        if layer_id in skip_ids:
            continue
        parts = (layer.source() or "").split("|")
        if not parts[0] or not os.path.exists(path) or not same_file(parts[0], path):
            continue
        if any(p.strip().lower() == wanted for p in parts[1:]):
            removed += remove_layers([layer_id])
    return removed


def modified_destination_layers(path: str, table: str | None = None, skip_ids=None) -> list[str]:







    modified: list[str] = []
    skip_ids = set(skip_ids or ())
    wanted = f"layername={table}".casefold() if table else ""
    for layer_id, layer in QgsProject.instance().mapLayers().items():
        if layer_id in skip_ids:
            continue
        parts = str(layer.source() or "").split("|")
        if not parts[0] or not same_file(parts[0], path):
            continue
        if wanted and not any(part.strip().casefold() == wanted for part in parts[1:]):
            continue
        try:
            dirty = bool(layer.isModified())
        except Exception:  # noqa: BLE001
            dirty = False
        if dirty:
            modified.append(str(layer.name() or layer_id))
    return modified


def _has_proj_db(folder: str) -> bool:

    try:
        return bool(folder) and os.path.isfile(os.path.join(folder, "proj.db"))
    except (OSError, ValueError):
        return False


def _layout_minor(folder: str) -> int | None:

    import sqlite3

    try:
        uri = "file:" + os.path.join(folder, "proj.db").replace("\\", "/") + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("SELECT value FROM metadata "
                             "WHERE key = 'DATABASE.LAYOUT.VERSION.MINOR'").fetchone()
        return int(row[0]) if row else None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return None


def _ensure_proj_env() -> None:
























    try:
        from osgeo import osr
        searched = list(osr.GetPROJSearchPaths())
        paths = [p for p in searched if _has_proj_db(p)]
    except Exception:  # nosec B110
        searched, paths = [], []


    layouts = [(_layout_minor(p), p) for p in paths]
    known = [pair for pair in layouts if pair[0] is not None]
    own_minor, own = max(known, key=lambda pair: pair[0]) if known else (None, paths[0] if paths else "")
    for var in ("PROJ_DATA", "PROJ_LIB"):
        folder = os.environ.get(var, "")
        if not _has_proj_db(folder):
            continue
        minor = _layout_minor(folder)
        if own_minor is None or minor is None or minor >= own_minor:
            return
        log_warning(f"{var}={folder} holds a proj.db with layout minor {minor}; this QGIS's PROJ "
                    f"reads {own} (layout minor {own_minor}). GDAL steps use {own}.")
        os.environ["PROJ_LIB"] = own
        os.environ["PROJ_DATA"] = own
        try:
            osr.SetPROJSearchPaths([own] + [p for p in searched if p not in (own, folder)])
        except Exception as exc:  # noqa: BLE001
            log_warning(f"GDAL's PROJ search path not set: {exc}")
        return
    if own:
        os.environ["PROJ_LIB"] = own


def _optional_providers() -> dict:

    return tool_rules.section("destinations").get("optional_providers") or {}


def _provider_hint(algorithm_id: str) -> dict:












    text = str(algorithm_id or "").strip()
    registry = QgsApplication.processingRegistry()
    try:
        counts: dict = {}
        every_id: list = []
        for alg in registry.algorithms():
            every_id.append(alg.id())
            counts[alg.id().split(":", 1)[0]] = counts.get(alg.id().split(":", 1)[0], 0) + 1
        registered = {p.id() for p in registry.providers()}
    except Exception:  # noqa: BLE001
        return {}
    providers = sorted(counts, key=lambda prefix: (-counts[prefix], prefix))
    if ":" not in text:
        return {"hint": "algorithm_id_no_provider", "providers": providers}
    prefix, name = text.split(":", 1)
    if prefix in registered and not counts.get(prefix):
        return {"hint": "algorithm_provider_empty", "prefix": prefix,
                "product": _optional_providers().get(prefix, prefix), "providers": providers}
    if prefix not in registered:
        product = _optional_providers().get(prefix)
        if product:
            return {"hint": "algorithm_provider_optional", "prefix": prefix, "product": product,
                    "providers": providers}
        return {"hint": "algorithm_provider_unknown", "prefix": prefix, "providers": providers}









    elsewhere = sorted({other for other in every_id
                        if other.split(":", 1)[-1].casefold() == name.casefold() and other != text})
    if elsewhere:
        return {"hint": "algorithm_name_elsewhere", "algorithm": text, "closest_algorithms": elsewhere}
    import difflib
    pool = [a for a in every_id if a.startswith(prefix + ":")]
    close = difflib.get_close_matches(text, pool, n=3, cutoff=0.6) or \
        difflib.get_close_matches(name, [p.split(":", 1)[1] for p in pool], n=3, cutoff=0.6)
    if close:
        close = [c if ":" in c else f"{prefix}:{c}" for c in close]
        return {"hint": "algorithm_close_ids", "prefix": prefix, "closest_algorithms": close}
    return {}


def written_path_for(path: str) -> str:






    if not path:
        return ""
    if os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    folder = os.path.dirname(stem)
    if not folder or not os.path.isdir(folder):
        return ""
    siblings = tool_rules.names("destinations", "sibling_extensions")
    for candidate_ext in siblings:
        if candidate_ext == ext.lower():
            continue
        candidate = stem + candidate_ext
        if os.path.isfile(candidate):
            return candidate
    base = os.path.basename(stem).casefold()
    try:
        entries = os.listdir(folder)
    except OSError:
        return ""
    for entry in entries:
        entry_stem, entry_ext = os.path.splitext(entry)
        if entry_stem.casefold() == base and entry_ext.lower() in siblings:
            return os.path.join(folder, entry)
    return ""


def _named_files(alg, parameters: dict):

    try:
        definitions = alg.parameterDefinitions()
    except Exception:  # noqa: BLE001
        return
    for definition in definitions:
        if not getattr(definition, "isDestination", lambda: False)():
            continue
        value = parameters.get(definition.name())
        if not isinstance(value, str) or value in ("", "memory:", "TEMPORARY_OUTPUT"):
            continue
        target = gpkg_table_target(value)
        path = target[0] if target else value.split("|", 1)[0]
        if os.path.isabs(path):
            yield definition.name(), path, bool(target)


def destination_report(alg, parameters: dict) -> tuple:






    missing: list = []
    written: dict = {}
    for name, path, table in _named_files(alg, parameters):


        real = path if (table and os.path.exists(path)) else ("" if table else written_path_for(path))
        if real:
            written[name] = real
        else:


            missing.append(f"{name} ({path})")
    return missing, written


def files_written(alg, parameters: dict) -> dict:

    given = {name: value.sink.staticValue() if isinstance(value, QgsProcessingOutputLayerDefinition) else value
             for name, value in parameters.items()}
    return {file_key(path): path for _name, path, _table in _named_files(alg, given)
            if not security.refused_share(path)}


def file_key(path: str) -> str:

    return os.path.normcase(resolved(path))


def _missing_destinations(alg, parameters: dict) -> list:

    return destination_report(alg, parameters)[0]


_LAYER_DESTINATION_TYPES = frozenset({
    "sink",
    "vectorDestination",
    "rasterDestination",
    "meshDestination",
    "pointCloudDestination",
    "vectorTileDestination",
})


def output_evidence_problem(alg, parameters: dict, outputs: dict) -> str:










    if not isinstance(outputs, dict):
        return "Processing returned no output map."
    try:
        definitions = alg.parameterDefinitions()
    except Exception:  # noqa: BLE001
        return ""
    for definition in definitions:
        if not getattr(definition, "isDestination", lambda: False)():
            continue
        try:
            kind = str(definition.type())
        except Exception as exc:  # noqa: BLE001
            log_warning(f"destination check: a definition's type() failed: {exc}")
            continue
        if kind not in _LAYER_DESTINATION_TYPES:
            continue
        name = definition.name()
        summary = outputs.get(name)
        if isinstance(summary, dict) and summary.get("readable") is True:
            continue
        value = parameters.get(name)
        if value in (None, "") and summary in (None, "") and _is_optional(definition):



            continue
        target = gpkg_table_target(value) if isinstance(value, str) else None
        if target:
            where = f"{target[0]} table {target[1]}"
        elif isinstance(value, str):
            where = value
        else:
            where = str(value or name)
        detail = ""
        if isinstance(summary, dict):
            detail = str(summary.get("unreadable") or summary.get("warning") or "")
        suffix = f" ({detail})" if detail else ""
        return f"{name} is not a readable {kind} at {where}{suffix}."
    return ""


def _inputs_as_layers(alg, parameters: dict, message: str) -> dict | None:












    if not _LAYER_ERROR_RE.search(message or ""):
        return None
    try:
        inputs = layer_input_types(alg)
    except Exception:  # noqa: BLE001
        return None
    out = dict(parameters)
    changed = False
    for key, value in parameters.items():
        if key not in inputs or inputs[key] in _LAYER_LIST_TYPES or not isinstance(value, str):
            continue
        layer = resolve_layer(value)
        if layer is None:
            continue
        out[key] = layer
        changed = True
    return out if changed else None


def _parameter_flag(param, name: str) -> bool:

    flag = enum_member(Qgis, "ProcessingParameterFlag", name, None)
    if flag is None:
        flag = enum_member(type(param), "Flag", name, None)
    if flag is None:
        flag = enum_member(type(param), "Flag", "Flag" + name, None)
    if flag is None:
        flag = getattr(param, "Flag" + name, None)
    if flag is None:
        return False
    try:
        return bool(param.flags() & flag)
    except (TypeError, ValueError, AttributeError):
        return False


def _is_optional(param) -> bool:
    return _parameter_flag(param, "Optional")
