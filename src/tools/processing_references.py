# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import contextlib
import os
import re
import sqlite3

from qgis.core import QgsExpression, QgsProject, QgsProviderRegistry, QgsVectorLayer

from ..core.output_paths import gpkg_table_target
from ..core.processing_inputs import parameter_sources
from ..core.snapshot_files import sqlite_read_only_uri
from ._layers import resolve_layer
from .processing_destinations import input_kinds


_LOOKED_UP = frozenset({"extent", "crs", "point", "interpolationdata", "idw_interpolation_data", "tininputlayers",
                        "alignrasterlayers", "dxflayers", "vectortilewriterlayers"})


_LAYER_FUNCTION = (r"\b(aggregate|get_feature\w*|layer_property|overlay_\w+|raster_\w+|num_selected|is_selected"
                   r"|load_layer)\s*\((?!\s*(?:\)|load_layer\b|@feature\b))")
_FUNCTION_RE = re.compile(_LAYER_FUNCTION, re.IGNORECASE)
_FIRST_ARGUMENT_RE = re.compile(_LAYER_FUNCTION + r"\s*'((?:[^'\\]|''|\\.)*)'", re.IGNORECASE | re.DOTALL)
_TEXT_RE = re.compile(r"'((?:[^'\\]|''|\\.)*)'", re.DOTALL)
_BAND_RE = re.compile(r"\"([^\"]+)@\d+\"|([\w.]+)@\d+")
_SQL_RE = re.compile(r"--[^\n]*|/\*.*?\*/|'((?:[^']|'')*)'|\"((?:[^\"]|\"\")*)\"|`([^`]*)`|\[([^\]]*)\]|(\w+)|([(),;])",
                     re.DOTALL)
_CLAUSES = frozenset({"select", "where", "group", "order", "having", "limit", "union", "except", "intersect", "window"})


def tables(query: str) -> set:


    found, defined = set(), set()

    depth: list[list] = [[False, ""]]
    expect, last, before_as, listed = False, "", "", False
    for match in _SQL_RE.finditer(query):
        text, double, tick, bracket, word, mark = match.groups()
        if mark == "(":
            if before_as:
                defined.add(before_as.casefold())
            expect = expect and not listed
            depth.append([expect, last])
            last = before_as = ""
        elif mark == ")":
            last = depth.pop()[1] if len(depth) > 1 else ""
            expect, before_as = False, ""
        elif mark:
            expect, last, before_as = mark == "," and depth[-1][0], "", ""
        elif word and word.casefold() in ("from", "join") and last.casefold() != "distinct":
            depth[-1][0] = expect = True
            last = before_as = ""
        elif word and word.casefold() == "in":
            expect = listed = True
            last = before_as = ""
            continue
        elif word and word.casefold() in _CLAUSES:
            depth[-1][0] = expect = False
            last = before_as = ""
        elif word and word.casefold() == "as":
            before_as, last = last, ""
        elif word and before_as and word.casefold() in ("not", "materialized"):
            continue
        else:
            name = next((part for part in (word, tick, bracket) if part is not None), None)
            if name is None and double is not None:
                name = double.replace('""', '"')
            if name is None and text is not None:
                name = text.replace("''", "'")
            if name is None:
                continue
            if expect:
                found.add(name)
            expect, last, before_as = False, name, ""
        listed = False
    return {name for name in found if name.casefold() not in defined}


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, dict)):
        for one in (value.values() if isinstance(value, dict) else value):
            yield from _strings(one)


def _in_expression(text: str) -> tuple[list, list]:


    if not _FUNCTION_RE.search(text):
        return [], []
    expression = QgsExpression(text)
    if not expression.hasParserError() and expression.rootNode() is not None:
        text = expression.rootNode().dump()
    calls = [(function.casefold(), _unquoted(argument)) for function, argument in _FIRST_ARGUMENT_RE.findall(text)]
    names = [argument for function, argument in calls if function != "load_layer"]
    if len(calls) < len(_FUNCTION_RE.findall(text)):
        names += map(_unquoted, _TEXT_RE.findall(text))
    return names, [argument for function, argument in calls if function == "load_layer"]


def _unquoted(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text.replace("''", "'"))


def named(name: str) -> list:

    project = QgsProject.instance()
    layer = project.mapLayer(name)
    if layer is not None:
        return [layer]
    return [one for one in project.mapLayers().values() if one.name().casefold() == name.casefold()]


def in_text(alg, algorithm_id: str, parameters: dict, skip, leaves=None) -> tuple[list, set]:





    kinds, wanted, queried = input_kinds(alg), [], []
    files = set()
    algorithm = (alg.id() if alg is not None else str(algorithm_id or "")).casefold()
    given = parameters.get("INPUT_DATASOURCES") or []
    numbered = {f"input{number}" for number in range(1, 1 + (len(given) if isinstance(given, (list, tuple)) else 1))}
    for key, value in parameters.items():
        if key in skip:
            continue
        for text in _strings(value):
            if kinds.get(key) in _LOOKED_UP:
                wanted.append(text)
            if algorithm.endswith(":executesql") and key == "INPUT_QUERY":
                queried += [table for table in tables(text) if table.casefold() not in numbered]
            elif "rastercalc" in algorithm:
                wanted += [quoted or plain for quoted, plain in _BAND_RE.findall(text)]
            names, loaded = _in_expression(text)
            wanted += names
            files.update(loaded)
    return _meant(wanted, leaves) + _meant(queried, leaves, any_case=True), files


def _meant(names, leaves, any_case: bool = False) -> list:

    groups = [named(name) for name in dict.fromkeys(names)]
    if not any_case:
        groups = [[layer for layer in group if name in (layer.name(), layer.id())] or group
                  for name, group in zip(dict.fromkeys(names), groups)]
    if leaves is not None:
        groups = [[layer for layer in group if not leaves(layer)] or group for group in groups]
    return [layer for group in groups for layer in group]


def files_of(layer) -> list:


    path = str(QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()).get("path") or "")
    if not path.lower().endswith(".vrt") or not os.path.isfile(path):
        return [path]
    from osgeo import gdal

    try:
        mosaic = gdal.Open(path)
        return [path, *(mosaic.GetFileList() or [])] if mosaic is not None else [path]
    except RuntimeError:
        return [path]


def table_read(source: str):

    named_table = gpkg_table_target(source)
    if named_table is not None:
        return named_table
    path, _bar, rest = source.partition("|")
    if not path.lower().endswith(".gpkg") or not os.path.isfile(path):
        return None
    number = re.search(r"layerid=(\d+)", rest)
    try:
        with contextlib.closing(sqlite3.connect(sqlite_read_only_uri(path), uri=True, timeout=0.5)) as database:
            row = database.execute("SELECT table_name FROM gpkg_contents WHERE data_type IN ('features', 'attributes')"
                                   " ORDER BY data_type = 'attributes', rowid LIMIT 1 OFFSET ?",
                                   (int(number[1]) if number else 0,)).fetchone()
    except sqlite3.Error:
        return None
    return (path, row[0]) if row else None


def _steps(alg):

    for child in alg.childAlgorithms().values() if hasattr(alg, "childAlgorithms") else ():
        step = child.algorithm()
        if step is None or not child.isActive():
            continue
        given = {}
        for key, sources in child.parameterSources().items():
            values = [one.expression() or one.expressionText() or one.staticValue() for one in sources]
            given[key] = values[0] if len(values) == 1 else values
        yield step, given


def layers_read(alg, algorithm_id: str, parameters: dict, skip, leaves=None) -> tuple[list, set]:

    kinds = input_kinds(alg)
    project = QgsProject.instance()
    in_texts, files = in_text(alg, algorithm_id, parameters, skip, leaves)
    layers = {layer.id(): layer for layer in in_texts}
    for step, given in _steps(alg):
        written = {definition.name() for definition in step.parameterDefinitions() if definition.isDestination()}
        inside, loaded = layers_read(step, step.id(), given, written, leaves)
        layers.update({layer.id(): layer for layer in inside})
        files.update(loaded)
        files.update(item for item in parameter_sources({k: v for k, v in given.items() if k not in written})
                     if isinstance(item, str))
    for key, value in parameters.items():
        if key in skip:
            continue
        by_name = kinds.get(key) == "layer input" or key == "INTERPOLATION_DATA"
        for item in parameter_sources({key: value}):
            if not isinstance(item, str) or not item:
                continue
            found = [project.mapLayer(item)]
            if by_name and found == [None]:
                found = project.mapLayersByName(item)


                if not found and not any(mark in item for mark in ("|", "/", "\\")):
                    found = [resolve_layer(item)]
            layers.update({layer.id(): layer for layer in found if layer is not None})
    waiting = list(layers.values())
    while waiting:
        layer = waiting.pop()
        for index in range(layer.fields().count() if isinstance(layer, QgsVectorLayer) else 0):
            names, loaded = _in_expression(layer.expressionField(index) or "")
            files.update(loaded)
            waiting += [one for one in _meant(names, leaves) if one.id() not in layers]
            layers.update({one.id(): one for one in waiting})
    return list(layers.values()), files
