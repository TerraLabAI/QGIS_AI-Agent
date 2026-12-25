# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import difflib
import json
from pathlib import Path
from urllib.parse import urlsplit

from qgis.core import (
    QgsLayerMetadata,
    QgsProject,
    QgsStyle,
    QgsSymbol,
    QgsVectorLayer,
)

from ..core import links, net, tuning
from ..core.background import run_on_main_thread
from ..core.licence import set_layer_attribution
from ..core.numbers import as_finite
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.settings import Settings
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from .style_defaults import FIELD_SAMPLE, graduated_choice
from .style_tools import _MODE_NAMES, _classified, _decide_classes, _readable_range_labels


_FETCH_TIMEOUT_S = 60
_TOTAL_TIMEOUT_FACTOR = 3



_MAX_BYTES = 40 * 1024 * 1024


def _default_ramps() -> list:
    from ..core import tool_rules

    ramps = tool_rules.section("cartography").get("default_ramps")
    return list(ramps) if isinstance(ramps, list) else []


def _slug(text: str) -> str:

    return file_stem(str(text or "").lower(), "statistic", cap=40)


def _decide(field: str, values: list, classes: int, asked: str) -> dict:






    from qgis.core import QgsApplication

    choice = {} if asked else graduated_choice(field, values[:FIELD_SAMPLE])
    mode = asked or choice.get("mode") or "quantile"
    method = QgsApplication.classificationMethodRegistry().method(_MODE_NAMES[mode])
    decided = _decide_classes(
        {"args": {"classification_mode": mode}, "auto": False, "breaks": None, "expression": "",
         "by_expression": False, "classes": classes, "methods": {_MODE_NAMES[mode]: method}},
        {"sample": values, "doubles": {"values": values, "min": min(values, default=0.0),
                                       "max": max(values, default=0.0)}})
    return {**decided, "mode": mode, "reason": choice.get("reason")}


def _apply_classes(layer, field: str, decided: dict, ramp_name: str):

    ramp = None
    for name in ([ramp_name] if ramp_name else []) + _default_ramps():
        ramp = QgsStyle.defaultStyle().colorRamp(name)
        if ramp is not None:
            break
    renderer = _classified(field, QgsSymbol.defaultSymbol(layer.geometryType()), ramp, decided["mode_name"],
                           decided["ranges"])
    if isinstance(renderer, dict):
        return renderer
    _readable_range_labels(renderer)
    layer.setRenderer(renderer)
    return [{"lower": r.lowerValue(), "upper": r.upperValue(), "label": r.label()} for r in renderer.ranges()]


def _numeric_domain_error(layer, field: str) -> dict | None:

    index = layer.fields().indexOf(field)
    try:
        if not layer.fields().at(index).isNumeric():
            numeric = [f.name() for f in layer.fields() if f.isNumeric()]
            message = f"{field!r} is not a numeric field, so it cannot be graduated."
            if numeric:
                return tool_error(message, "INVALID_ARGS", hint="statistics_numeric_fields",
                                  field_name=numeric[0], fields=numeric)
            return tool_error(message, "INVALID_ARGS", hint="statistics_no_numeric_column", fields=numeric)
    except Exception:  # nosec B110
        pass
    values = layer.uniqueValues(index, 2)
    real = [v for v in values if v is not None and str(v) != "NULL"]
    if not real:
        return tool_error(f"Every value of {field!r} is empty, so no class could be built.")
    return None


def _build(path: str, name: str, field: str, classes: int, decided: dict, ramp_name: str,
           credit: str, abstract: str, licence: str = "", source: str = "", source_url: str = "",
           lineage: str = "") -> dict:
    layer = QgsVectorLayer(path, name, "ogr")
    if not layer.isValid():
        return tool_error("The statistics layer could not be read as a vector layer.")
    if layer.fields().indexOf(field) < 0:
        names = [f.name() for f in layer.fields()]
        close = difflib.get_close_matches(field, names, n=3, cutoff=0.5)
        message = (f"The layer carries no field named {field!r}."
                   + (f" Did you mean {close[0]!r}?" if close else ""))
        if close:
            return {**tool_error(message, "INVALID_ARGS"), "fields": names}
        return tool_error(message, "INVALID_ARGS", hint="statistics_value_field_names", fields=names)
    if layer.featureCount() == 0:
        return tool_error("The statistics layer is empty, so nothing was added.")

    domain_error = _numeric_domain_error(layer, field)
    if domain_error:
        return domain_error
    ranges = _apply_classes(layer, field, decided, ramp_name)
    if isinstance(ranges, dict):
        return ranges
    if not ranges:
        return tool_error(f"No class could be built from {field!r}, so no map was drawn.",
                          hint="statistics_too_few_distinct", classes=classes)
    metadata = QgsLayerMetadata()
    metadata.setTitle(name)
    metadata.setAbstract(abstract)
    if lineage:
        metadata.addHistoryItem(lineage)


    if licence:
        metadata.setLicenses([licence])
    if source:
        metadata.setIdentifier(source)
    if source_url:
        try:
            from qgis.core import QgsAbstractMetadataBase

            link = QgsAbstractMetadataBase.Link()
            link.name = "source"
            link.type = "WWW:LINK"
            link.url = source_url
            metadata.setLinks([link])
        except Exception:  # noqa: BLE001  # nosec B110
            pass
    layer.setMetadata(metadata)
    set_layer_attribution(layer, credit)
    QgsProject.instance().addMapLayer(layer)
    return {"layer": layer.name(), "layer_id": layer.id(), "features": layer.featureCount(),
            "field": field, "classification": decided["mode"],
            **({"classification_reason": decided["reason"]} if decided["reason"] else {}),
            "classes": ranges, "crs": layer.crs().authid()}




_SERVED_FILE_PATH = "/eodata/file"


def _is_backend_url(url: str) -> bool:


    host = links.host_of(url).rstrip(".")
    if not host:
        return False
    return host == links.host_of(Settings().server_url).rstrip(".") or (
        host in links.open_data_hosts() and urlsplit(url).path == _SERVED_FILE_PATH)


def _map_statistic(args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    field = str(args.get("value_field") or "").strip()
    if not url or not field:
        return tool_error("map_statistic needs the url find_statistic returned and its value_field.",
                          "INVALID_ARGS")
    asked = str(args.get("classification") or "").strip().lower()
    if asked and asked not in _MODE_NAMES:
        return {**tool_error(f"{args.get('classification')!r} is not a classification.", "INVALID_ARGS"),
                "classification": sorted(_MODE_NAMES)}
    try:
        classes = max(2, min(int(args.get("classes") or 5), 12))
    except (TypeError, ValueError):
        return tool_error("classes must be a whole number between 2 and 12.", "INVALID_ARGS")
    name = str(args.get("name") or "").strip() or field.replace("_", " ").title()

    budget = tuning.limit("net", "download_timeout_s", _FETCH_TIMEOUT_S)
    most = tuning.ceiling("statistics_max_bytes", _MAX_BYTES, 5 * 1024 * 1024)
    response = net.fetch(url, timeout=budget, max_bytes=most,
                         total_timeout=budget * _TOTAL_TIMEOUT_FACTOR)
    body = response.body
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return tool_error("That address did not return GeoJSON.", hint="statistics_url_not_geojson")
    features = parsed.get("features") if isinstance(parsed, dict) else None
    if not features:
        return tool_error("That layer carries no features, so no map was drawn.")
    values = [number for number in (as_finite((feature.get("properties") or {}).get(field)) for feature in features
                                    if isinstance(feature, dict)) if number is not None]

    path = Path(create_managed_temp_dir("statistics")) / f"{_slug(name)}.geojson"
    path.write_bytes(body)



    joined_here = _is_backend_url(url)
    source_url = str(parsed.get("source_url") or "") if joined_here else ""

    stated = (features[0].get("properties") or {}) if joined_here else {}
    source, year, licence = (str(args.get(key) or stated.get(key) or "").strip()
                             for key in ("source", "year", "licence"))
    credit = ", ".join(part for part in (source, year, licence) if part)
    provenance = ("Values joined to the boundaries on their official code by the statistics service."
                  if joined_here else
                  "Loaded from an address given by the caller; the join was not performed or checked here.")

    abstract = f"{name}. Source: {source or 'not stated'}. Year: {year or 'not stated'}."
    built = run_on_main_thread(_build, str(path), name, field, classes, _decide(field, values, classes, asked),
                                str(args.get("color_ramp") or ""), credit, abstract,
                                licence, source, source_url, provenance)
    if isinstance(built, dict) and built.get("_error"):
        return built
    built["credit"] = credit
    built["join_verified"] = joined_here
    built["note"] = ("The source, the year and the licence are on the layer, and nobody reads layer "
                     "properties: the answer is where readers see them.")
    return built


def register_statistics_tools(registry: ToolRegistry):


    registry.register(Tool(
        name="map_statistic",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "value_field": {"type": "string"},
                "name": {"type": "string"},
                "classification": {"type": "string", "enum": sorted(_MODE_NAMES)},
                "classes": {"type": "integer", "minimum": 2, "maximum": 12},
                "color_ramp": {"type": "string"},
                "source": {"type": "string"},
                "year": {"type": "string"},
                "licence": {"type": "string"},
            },
            "required": ["url", "value_field"],
        },
        handler=_map_statistic,
        background=True,
    ))
