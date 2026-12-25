# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import sys

from qgis.core import Qgis, QgsApplication

from ..core.policy import MAX_LIST_CHARS
from ..core.qgis_plugins import algorithm_refusal
from ..core.tool_registry import tool_error
from .processing_decisions import main_thread_facts
from .processing_destinations import _is_optional, _parameter_flag, _provider_hint, _required_input, multiple_layer_type


_algorithms: dict = {"rows": [], "ids": ()}


def _list_algorithms(args: dict) -> dict:
    registry = QgsApplication.processingRegistry()
    algs = registry.algorithms()
    ids = tuple(a.id() for a in algs)
    if ids != _algorithms["ids"]:
        _algorithms["rows"] = [(a.id(), a.displayName(), a.group()) for a in algs]
        _algorithms["ids"] = ids


    rows = [row for row in _algorithms["rows"] if not algorithm_refusal(row[0], resolve=False)]

    search = (args.get("search") or "").strip().casefold()
    limit = max(int(args.get("limit", 0) or 0), 0)

    results = []
    matched = 0
    size = 0
    over_budget = False
    for alg_id, name, group in rows:
        if search and search not in alg_id.casefold() and search not in name.casefold():
            continue
        matched += 1
        if over_budget or (limit and len(results) >= limit):
            continue
        entry = {"id": alg_id, "name": name, "group": group}


        size += len(alg_id) + len(name) + len(group) + 40
        if results and size > MAX_LIST_CHARS:
            over_budget = True
            continue
        results.append(entry)

    out = {
        "total": len(rows),
        "matched": matched,
        "count": len(results),
        "algorithms": results,
    }
    if matched > len(results):
        out["omitted"] = matched - len(results)
    return out


def call_parameters(alg) -> tuple[list[str], list[str]]:

    required, outputs, optional = [], [], []
    for param in alg.parameterDefinitions():
        if param.isDestination():
            (optional if _is_optional(param) else outputs).append(param.name())
        elif _required_input(param):
            required.append(param.name())
    return required, outputs or optional


def _help_parameters(alg) -> list:
    definitions = [p for p in alg.parameterDefinitions() if not _parameter_flag(p, "Hidden")]
    names = {p.name() for p in definitions}
    return [_parameter_help(p, names) for p in definitions]


def _parameter_help(param, names=None) -> dict:








    answer = {
        "name": param.name(),
        "description": param.description(),
        "type": param.type(),

        "required": not _is_optional(param),
        "default": param.defaultValue(),
    }
    if param.isDestination():


        answer["destination"] = True
    kind = answer["type"]
    if getattr(param, "allowMultiple", lambda: False)():
        answer["multiple"] = True
    if kind == "multilayer":
        layer_type = multiple_layer_type(param)
        if layer_type:
            answer["layer_type"] = layer_type
        minimum = getattr(param, "minimumNumberInputs", lambda: 0)()
        if minimum > 0:
            answer["minimum_inputs"] = minimum
    if kind in {"number", "distance", "duration", "area", "volume", "field"}:
        value_type = getattr(getattr(param, "dataType", lambda: None)(), "name", "")
        if value_type and value_type != "Any":
            answer["value_type"] = value_type.lower()
        for bound in ("minimum", "maximum"):
            value = getattr(param, bound, lambda: None)()
            if isinstance(value, (int, float)) and abs(value) < sys.float_info.max:
                answer[bound] = int(value) if value == int(value) else value
    if kind in {"source", "vector"}:
        types = getattr(param, "dataTypes", lambda: [])()
        source_type = getattr(Qgis, "ProcessingSourceType", None)
        if source_type and types:
            try:
                answer["accepts"] = [source_type(t).name for t in types]
            except (TypeError, ValueError, AttributeError):
                answer["accepts"] = [str(t) for t in types]
    parents = getattr(param, "dependsOnOtherParameters", lambda: [])()
    if parents and (names is None or names.issuperset(parents)):
        answer["depends_on"] = parents
    if kind == "enum":
        try:
            choices = list(param.options())
        except (AttributeError, TypeError, RuntimeError):
            choices = []
        try:
            static = bool(param.usesStaticStrings())
        except (AttributeError, TypeError, RuntimeError):
            static = False
        if choices:


            answer["options"] = [
                {"value": str(label) if static else index, "label": str(label)}
                for index, label in enumerate(choices)
            ]
    return answer


def _get_algorithm_help(args: dict) -> dict:
    algorithm_id = args["algorithm_id"]
    alg = QgsApplication.processingRegistry().algorithmById(algorithm_id)
    read_as = ""
    if not alg:
        hint = _provider_hint(algorithm_id)
        elsewhere = hint.get("closest_algorithms") or []
        if hint.get("hint") == "algorithm_name_elsewhere" and len(elsewhere) == 1:



            alg = QgsApplication.processingRegistry().algorithmById(elsewhere[0])
            read_as = elsewhere[0]
        if not alg:

            return tool_error(f"Algorithm not found: {algorithm_id}", "INVALID_ARGS", **hint)
    refused = algorithm_refusal(alg)
    if refused:
        return tool_error(refused, "PERMISSION_DENIED", hint="algorithm_not_on_list")

    required, outputs = call_parameters(alg)
    params = _help_parameters(alg)

    out = {
        "id": alg.id(),
        "name": alg.displayName(),
        "description": alg.shortDescription() or alg.shortHelpString(),
        "parameters": params,
    }
    declared = {o.name(): o.type() for o in alg.outputDefinitions()}
    if declared:
        out["outputs"] = declared
    if read_as:
        out["note"] = f"{algorithm_id} is not in this QGIS; this is {read_as}, the algorithm of that name here."



    example = {p["name"]: f"<{p['type']}>" for p in params if p["name"] in required}
    example.update(dict.fromkeys(outputs, "TEMPORARY_OUTPUT"))
    out["required"] = required
    arguments: dict = {"algorithm_id": alg.id(), "parameters": example}
    if any(p["name"] in outputs and p["type"] not in {"fileDestination", "folderDestination"} for p in params):
        arguments["output_name"] = "<the layer name for the user>"
    out["example_call"] = {"tool": "run_processing", "arguments": arguments}

    out.update(main_thread_facts(alg))
    return out

