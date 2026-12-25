# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import os
import re
from typing import Any

from ..core import security, tuning
from ..core.host_platform import is_remote_target, resolved
from ..core.output_paths import OGR_DBNAME_PATTERN
from ..core.qgis_plugins import OUR_STATUS, OWN_WORK, QGIS_PROVIDERS
from ..core.tool_registry import spec



UNKNOWN_DANGER = "write"





_CORE_PROVIDERS = QGIS_PROVIDERS | OWN_WORK













_INERT_ALGORITHMS = OUR_STATUS





PAID_ALGORITHMS = frozenset({
    "terraedit:generate",
    "terraedit:vectorize",
    "terralab:segmentpoint",
    "terralab:segmentzone",
})




_OFF_MACHINE_PROVIDERS = ("ORS Tools:",)


def paid_algorithms() -> frozenset:


    return tuning.check_algs("paid_algorithms", PAID_ALGORITHMS)


def _off_machine_providers() -> tuple:


    return tuning.names("off_machine_providers", _OFF_MACHINE_PROVIDERS)


_SQL_MUTATION_RE = re.compile(r"(?is)^\s*(?:with\b.*?)?\b(?:delete|drop|truncate|update|alter|insert|replace|create)\b")
_MEMORY_SINKS = ("memory:", "ogr:", "postgres:", "TEMPORARY_OUTPUT")
_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")

_PROVIDER_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]+:")




_OGR_DBNAME_RE = re.compile(OGR_DBNAME_PATTERN)


def static_danger(name: str) -> str:

    declared = spec(name)
    return declared.danger if declared is not None else UNKNOWN_DANGER


def looks_like_disk_path(value: Any) -> bool:

    if not isinstance(value, str):
        return False
    text = value.strip()
    ogr_dbname = _OGR_DBNAME_RE.match(text)
    if ogr_dbname:
        text = ogr_dbname.group("path")
    elif not text or text in _MEMORY_SINKS or text.startswith(_MEMORY_SINKS):
        return False
    if text.startswith(("http://", "https://", "/vsicurl/", "ftp://")):
        return False
    has_dir = "/" in text or "\\" in text or bool(_DRIVE_RE.match(text)) or text.startswith("~")


    file_part = text.split("|", 1)[0]





    extension = os.path.splitext(file_part)[1]
    has_ext = len(extension) > 1 and extension[1:].replace("_", "").isalnum()
    return has_dir and has_ext


def processing_output_params(algorithm_id: str) -> set[str] | None:

    try:
        from qgis.core import QgsApplication

        alg = QgsApplication.processingRegistry().algorithmById(algorithm_id)
        if alg is None:
            return None
        return {
            d.name()
            for d in alg.parameterDefinitions()
            if getattr(d, "isDestination", lambda: False)()
        }
    except Exception:
        return None


def default_extensions(algorithm_id: str) -> dict:

    try:
        from qgis.core import QgsApplication

        alg = QgsApplication.processingRegistry().algorithmById(algorithm_id)
        if alg is None:
            return {}
        return {d.name(): str(d.defaultFileExtension() or "") for d in alg.parameterDefinitions()
                if getattr(d, "isDestination", lambda: False)() and hasattr(d, "defaultFileExtension")}
    except Exception:  # noqa: BLE001
        return {}


def written_files(value: Any, default_extension: str = "") -> list:







    if not isinstance(value, str):
        return [value]
    text = value.strip()
    if text[:4].lower() == "ogr:" and not _OGR_DBNAME_RE.match(text):
        text = text[4:]
    names = [text]
    if _PROVIDER_PREFIX_RE.match(text):
        return names
    file_part = text.split("|", 1)[0]
    has_dir = "/" in file_part or "\\" in file_part or text.startswith("~")
    if has_dir and not os.path.splitext(file_part)[1]:
        names.append(f"{file_part}.{default_extension or 'gpkg'}")
    return names


def _processing_replaces_file(args: dict, own_files: frozenset = frozenset()) -> bool:









    parameters = args.get("parameters") if isinstance(args, dict) else None
    if not isinstance(parameters, dict):
        return False
    algorithm_id = str(args.get("algorithm_id") or "")
    outputs = processing_output_params(algorithm_id)
    extensions = None
    for key, value in parameters.items():
        if outputs is not None:
            is_output = key in outputs
        else:
            upper = key.upper()
            is_output = "OUTPUT" in upper or "DEST" in upper
        if not is_output:
            continue
        candidate = value.get("path") if isinstance(value, dict) else value
        if extensions is None:
            extensions = default_extensions(algorithm_id)
        if any(looks_like_disk_path(name) and _target_taken(name, own_files)
               for name in written_files(candidate, extensions.get(key, ""))):
            return True
    return False


def _database_sink(value: Any) -> bool:






    candidate = value.get("sink") if isinstance(value, dict) else value
    if hasattr(candidate, "sink"):
        candidate = candidate.sink.staticValue()
    if not isinstance(candidate, str):
        return False
    text = candidate.strip()
    if (":" not in text or _DRIVE_RE.match(text) or _OGR_DBNAME_RE.match(text)
            or text.startswith(("memory:", "TEMPORARY_OUTPUT"))):
        return False
    prefix, uri = text.split(":", 1)
    if not prefix.isidentifier():
        return False
    try:
        from ..core.snapshot_paths import names_connection

        driver_connection = bool(names_connection(text) or (prefix == "ogr" and names_connection(uri)))
    except Exception:  # noqa: BLE001
        driver_connection = False
    if driver_connection:
        return True

    prefix = "postgres" if prefix == "postgis" else prefix
    try:
        from qgis.core import QgsProviderRegistry

        metadata = QgsProviderRegistry.instance().providerMetadata(prefix)
        return metadata is not None and not metadata.decodeUri(uri).get("path")
    except Exception:  # noqa: BLE001
        return False


def processing_writes_database(algorithm_id: str, parameters: Any) -> bool:



    params = parameters if isinstance(parameters, dict) else {}
    try:
        from qgis.core import QgsApplication

        alg = QgsApplication.processingRegistry().algorithmById(str(algorithm_id or ""))
    except Exception:  # noqa: BLE001
        alg = None
    if alg is not None:
        definitions = list(alg.parameterDefinitions())
        destinations = [d for d in definitions if getattr(d, "isDestination", lambda: False)()]
        for definition in definitions:
            if definition.type() == "providerconnection":
                return True
            if definition in destinations and _database_sink(params.get(definition.name())):
                return True
        gdal = str(alg.provider().id() if alg.provider() else "") == "gdal"
        if gdal and not destinations and not list(alg.outputDefinitions()):


            return True
        in_place = not destinations and not _project_only(alg)
        for definition in definitions:
            server = (_server_layer(params.get(definition.name()))
                      if definition.type() in ("vector", "source") else False)



            if server and (gdal or (definition.type() == "vector" and in_place)):
                return True
        return False
    return any(_database_sink(value) for value in params.values())


def _project_only(alg) -> bool:


    try:
        from qgis.core import Qgis

        return bool(alg.flags() & Qgis.ProcessingAlgorithmFlag.NotAvailableInStandaloneTool)
    except Exception:  # noqa: BLE001
        return False


def _server_layer(value: Any) -> bool:


    if not isinstance(value, str) or not value:
        return False
    try:
        from qgis.core import QgsProject

        from ..core.snapshot_paths import edits_outside_undo, names_connection

        project = QgsProject.instance()
        layer = project.mapLayer(value)
        layers = [layer] if layer is not None else project.mapLayersByName(value)
        if layers:
            return any(edits_outside_undo(lyr) for lyr in layers)

        return names_connection(value) and not value.lower().startswith(("http://", "https://"))
    except Exception:  # noqa: BLE001
        return False


def plugin_algorithm_danger(algorithm_id: str) -> str | None:






    algorithm_id = str(algorithm_id or "").strip()
    if not algorithm_id:
        return None
    if algorithm_id in paid_algorithms() or algorithm_id.startswith(_off_machine_providers()):
        return "destructive"
    if algorithm_id in _INERT_ALGORITHMS or ":" not in algorithm_id:
        return None
    provider = algorithm_id.split(":", 1)[0]
    if provider.lower() in _CORE_PROVIDERS:
        return None
    outputs = processing_output_params(algorithm_id)


    if outputs is None or outputs:
        return None
    return "destructive"


def _target_taken(path, own_files: frozenset = frozenset()) -> bool:








    if not isinstance(path, str) or not path.strip():
        return True
    try:


        file_part = os.path.expanduser(path.strip().split("|", 1)[0])


        if is_remote_target(file_part) or security.refused_share(file_part):
            return True
        if not os.path.exists(file_part):
            return False
        return not own_files or resolved(file_part) not in own_files
    except Exception:  # noqa: BLE001
        return True


def sql_mutates(args: dict) -> bool:

    return bool(_SQL_MUTATION_RE.search(str(args.get("query") or args.get("sql") or "")))


def _declared_level(declared, args: dict, own_files: frozenset) -> str | None:

    if declared.reads_when is not None and declared.reads_when(args):
        return "read"
    if declared.replaces_file_at:
        return "destructive" if _target_taken(args.get(declared.replaces_file_at), own_files) else "write"
    if declared.processing is not None:
        algorithm, parameter_sets = declared.processing(args)
        if plugin_algorithm_danger(algorithm) or any(
            _processing_replaces_file({"algorithm_id": algorithm, "parameters": parameters}, own_files)
            for parameters in parameter_sets
        ):
            return "destructive"
    if declared.destructive_when is not None and declared.destructive_when(args):
        return "destructive"
    return None


def effective_danger(name: str, args: dict | None = None, own_files: frozenset = frozenset()) -> str:































    args = args if isinstance(args, dict) else {}
    level = static_danger(name)
    declared = spec(name)
    if declared is not None and declared.action_danger is not None:
        return declared.action_danger.get(str(args.get("action") or ""), level)
    by_spec = _declared_level(declared, args, own_files) if declared is not None else None
    if by_spec is not None:
        return by_spec


    for arg in () if declared is None or declared.saves_open_project else declared.writes_at:
        value = args.get(arg)





        if isinstance(value, str):
            value = declared.written_name(value)



        if looks_like_disk_path(value) and _target_taken(value, own_files):
            return "destructive"
    return level
