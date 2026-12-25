# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import concurrent.futures
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from qgis.core import QgsCoordinateReferenceSystem, QgsDistanceArea, QgsPointXY, QgsProject

from ..core import canvas_glide, geodata_rules, net, tool_rules, tuning
from ..core.background import run_on_main_thread
from ..core.logger import log_warning
from ..core.settings import Settings
from ..core.tool_registry import coded_fact, tool_error
from .data_common import (
    _CACHE_CATALOG_S,
    _CACHE_GEOCODE_S,
    _GEOCODE_TIMEOUT,
    _MAX_DOWNLOAD_SIZE,
    _MAX_ROUTE_WAYPOINTS,
    _OWN_GEOCODE_TIMEOUT,
    _ROUTE_TIMEOUT,
    _TOTAL_TIMEOUT_FACTOR,
    _canvas_viewbox_4326,
    _fold,
    _http_get,
    _is_number,
    _layer_from_geojson_str,
    _osrm_base,
    _project_crs_transform,
    _service,
    _text,
    _viewbox_bounds,
    _viewbox_centre,
)










_DEFAULT_GEOCODE_PROVIDER = "photon"




_COMPILED: dict = {}


def _compiled(key: str, build):

    doc = tuning.service_doc("geodata_rules")
    if _COMPILED.get("doc") is not doc:
        _COMPILED.clear()
        _COMPILED["doc"] = doc
    if key not in _COMPILED:
        _COMPILED[key] = build(geodata_rules.rule("geocode", *key.split(".")))
    return _COMPILED[key]


def _phrase_regex(phrases) -> re.Pattern:
    ordered = sorted(phrases, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(r"\s+".join(re.escape(w) for w in p.split()) for p in ordered) + r")\b",
                      re.IGNORECASE)


def _without_generic_place_words(query: str) -> str:

    filler = _compiled("generic_place_words", _phrase_regex)
    leading = _compiled("leading_words", lambda words: re.compile(
        r"^(?:" + "|".join(re.escape(w) for w in words) + r")\s+", re.IGNORECASE))
    parts = [part.strip() for part in query.split(",")]
    head = filler.sub(" ", parts[0])
    head = re.sub(r"\s{2,}", " ", head).strip(" -,")
    head = leading.sub("", head)
    if not head:
        return query
    return ", ".join([head] + [part for part in parts[1:] if part])




_RULES: list = [None, None]


def _rules() -> dict:

    doc = tuning.service_doc("geocode_rules")
    if doc is None:
        return {}
    if _RULES[0] is not doc:
        _RULES[:] = [doc, {"country_words": dict(doc.get("country_words") or {})}]
    return _RULES[1]


def _country_list(country_codes: str) -> list:

    return [code.strip().lower() for code in (country_codes or "").split(",") if code.strip()]


def _join_url(base: str, path: str) -> str:
    return base.rstrip("/") + path


def _label_from(*parts) -> str:






    seen: set = set()
    ordered = []
    for part in parts:
        text = _text(part)
        if text and text not in seen:
            seen.add(text)
            ordered.append(text)
    return ", ".join(ordered)


def _bbox_from_corners(south, north, west, east) -> list | None:

    try:
        return [float(south), float(north), float(west), float(east)]
    except (TypeError, ValueError):
        return None


def _feature_point(feature: dict) -> tuple | None:

    geometry = feature.get("geometry") if isinstance(feature, dict) else None
    coords = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None
    if not (_is_number(coords[0]) and _is_number(coords[1])):
        return None
    return float(coords[0]), float(coords[1])


def _properties(feature: dict) -> dict:
    props = feature.get("properties")
    return props if isinstance(props, dict) else {}


def _geojson_features(payload) -> list:
    features = payload.get("features") if isinstance(payload, dict) else None
    return [f for f in features if isinstance(f, dict)] if isinstance(features, list) else []


def _nominatim_forward_url(base, query, limit, country_codes, viewbox) -> str:
    params: dict = {"q": query, "format": "json", "limit": limit, "addressdetails": 1}
    if viewbox:
        params["viewbox"] = viewbox
        params["bounded"] = 0
    if country_codes:
        params["countrycodes"] = country_codes
    return _join_url(base, "/search") + "?" + urllib.parse.urlencode(params)


def _nominatim_reverse_url(base, lat, lon) -> str:
    params = urllib.parse.urlencode({"lat": lat, "lon": lon, "format": "json", "addressdetails": 1})
    return _join_url(base, "/reverse") + "?" + params


def _parse_nominatim_forward(payload, verbose: bool) -> list | None:
    if not isinstance(payload, list):
        return None
    hits = []
    for r in payload:
        if not (isinstance(r, dict) and _is_number(r.get("lat")) and _is_number(r.get("lon"))):
            continue
        hit = {
            "display_name": r.get("display_name"),
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "type": r.get("type"),
            "class": r.get("class"),
        }
        if verbose:

            hit["boundingbox"] = r.get("boundingbox")
            hit["osm_id"] = r.get("osm_id")
            hit["osm_type"] = r.get("osm_type")
            hit["score"] = r.get("importance")
        hits.append(hit)
    return hits


def _parse_nominatim_reverse(payload) -> dict | None:
    if not isinstance(payload, dict) or "error" in payload:
        return None
    if not (_is_number(payload.get("lat")) and _is_number(payload.get("lon"))):
        return None
    return {
        "display_name": payload.get("display_name"),
        "lat": float(payload["lat"]),
        "lon": float(payload["lon"]),
        "address": payload.get("address", {}),
        "osm_id": payload.get("osm_id"),
    }


def _photon_query(query: str) -> str:


    parts = str(query or "").split(",")
    if len(parts) > 1:
        full = (_rules().get("country_words") or {}).get(parts[-1].strip().lower())
        if full:
            parts[-1] = " " + full
    return ",".join(parts)


def _latin_script(text: str) -> bool:

    return all(unicodedata.name(ch, "").startswith("LATIN") for ch in text if ch.isalpha())


def _photon_forward_url(base, query, limit, country_codes, viewbox, layers=(), extra=()) -> str:
    params: dict = {"q": _photon_query(query), "limit": limit}
    if not (layers or extra) and _latin_script(query):



        params["lang"] = "en"
    if viewbox:






        centre = _viewbox_centre(viewbox)
        if centre:
            params["lon"], params["lat"] = f"{centre[0]:.6f}", f"{centre[1]:.6f}"
            params["zoom"] = 10


    pairs = list(params.items()) + [("layer", layer) for layer in layers] + list(extra)
    return _join_url(base, "/api") + "?" + urllib.parse.urlencode(pairs)


def _photon_reverse_url(base, lat, lon) -> str:
    return _join_url(base, "/reverse") + "?" + urllib.parse.urlencode({"lat": lat, "lon": lon, "limit": 1})


def _photon_label(props: dict) -> str:
    street = " ".join(p for p in (_text(props.get("housenumber")), _text(props.get("street"))) if p)
    return _label_from(props.get("name"), street, props.get("postcode"), props.get("city"),
                       props.get("state"), props.get("country"))


def _photon_hit(feature: dict, verbose: bool) -> dict | None:
    point = _feature_point(feature)
    if not point:
        return None
    props = _properties(feature)
    hit = {
        "display_name": _photon_label(props) or None,
        "lat": point[1],
        "lon": point[0],
        "type": props.get("type") or props.get("osm_value"),
        "class": props.get("osm_key"),
    }
    if props.get("countrycode"):
        hit["country_code"] = str(props["countrycode"]).lower()
    if verbose:
        extent = props.get("extent")
        if isinstance(extent, list) and len(extent) == 4:

            hit["boundingbox"] = _bbox_from_corners(extent[3], extent[1], extent[0], extent[2])
        hit["osm_id"] = props.get("osm_id")

        hit["osm_type"] = props.get("osm_type")
        hit["score"] = None



    hit["osm_value"] = props.get("osm_value")
    return hit


def _parse_photon_forward(payload, verbose: bool) -> list | None:
    if not isinstance(payload, dict):
        return None
    return [hit for hit in (_photon_hit(f, verbose) for f in _geojson_features(payload)) if hit]


def _parse_photon_reverse(payload) -> dict | None:
    features = _geojson_features(payload) if isinstance(payload, dict) else []
    if not features:
        return None
    hit = _photon_hit(features[0], False)
    if not hit:
        return None
    props = _properties(features[0])
    return {
        "display_name": hit["display_name"],
        "lat": hit["lat"],
        "lon": hit["lon"],
        "address": {k: v for k, v in props.items() if k not in ("extent", "osm_id", "osm_type")},
        "osm_id": props.get("osm_id"),
    }





def _arrondissement_patterns(rows: dict) -> tuple:
    cities = "|".join(re.escape(c) for c in rows["cities"])
    word = re.escape(rows["word"])
    linkers = "".join(re.escape(w) + r"\s+|" for w in rows["linkers"]).rstrip("|")
    any_ord = "|".join(re.escape(o) for o in sorted(rows["ordinals"], key=len, reverse=True))
    official = "|".join(re.escape(o) for o in sorted(rows["official_ordinals"], key=len, reverse=True))
    named = re.compile(rf"^\s*(\d{{1,2}})\s*(?:{any_ord})?\s+{word}\s+(?:{linkers})?({cities})\s*$", re.IGNORECASE)
    spelled = re.compile(rf"^\s*({cities})\s+(\d{{1,2}})\s*(?:{official})?\s+{word}\s*$", re.IGNORECASE)
    return named, spelled, rows


def _arrondissement_key(text: str):






    named, official, _rows = _compiled("arrondissement", _arrondissement_patterns)
    value = str(text or "").split(",")[0]
    match = named.match(value)
    if match:
        return match.group(2).lower(), int(match.group(1))
    match = official.match(value)
    if match:
        return match.group(1).lower(), int(match.group(2))
    return None


def _ban_query(query: str) -> str:

    parts = [part.strip() for part in str(query or "").split(",")]
    countries = geodata_rules.rule("geocode", "ban_country_words")
    while len(parts) > 1 and parts[-1].lower().strip(". ") in countries:
        parts.pop()
    trimmed = ", ".join(part for part in parts if part)
    key = _arrondissement_key(trimmed) if len(parts) == 1 else None
    if key:
        city, number = key
        rows = _compiled("arrondissement", _arrondissement_patterns)[2]
        trimmed = geodata_rules.fill(rows["form"], city=city.capitalize(), number=number,
                                     ordinal=rows["first_ordinal"] if number == 1 else rows["other_ordinal"])
    return trimmed or str(query or "").strip()


def _ban_forward_url(base, query, limit, country_codes, viewbox) -> str:
    params: dict = {"q": _ban_query(query), "limit": limit, "autocomplete": 0}
    centre = _viewbox_centre(viewbox)
    if centre:

        params["lon"], params["lat"] = f"{centre[0]:.6f}", f"{centre[1]:.6f}"
    return _join_url(base, "/search/") + "?" + urllib.parse.urlencode(params)


def _ban_reverse_url(base, lat, lon) -> str:
    return _join_url(base, "/reverse/") + "?" + urllib.parse.urlencode({"lat": lat, "lon": lon, "limit": 1})


def _ban_hit(feature: dict, verbose: bool) -> dict | None:
    point = _feature_point(feature)
    if not point:
        return None
    props = _properties(feature)
    hit = {
        "display_name": props.get("label"),
        "lat": point[1],
        "lon": point[0],
        "type": props.get("type"),
        "class": "address",
    }
    if verbose:
        hit["id"] = props.get("id")
        hit["score"] = props.get("score")
    return hit


def _parse_ban_forward(payload, verbose: bool) -> list | None:
    if not isinstance(payload, dict):
        return None
    return [hit for hit in (_ban_hit(f, verbose) for f in _geojson_features(payload)) if hit]


def _parse_ban_reverse(payload) -> dict | None:
    features = _geojson_features(payload) if isinstance(payload, dict) else []
    if not features:
        return None
    hit = _ban_hit(features[0], False)
    if not hit:
        return None
    props = _properties(features[0])
    return {
        "display_name": hit["display_name"],
        "lat": hit["lat"],
        "lon": hit["lon"],
        "address": {k: v for k, v in props.items() if k not in ("x", "y", "score", "distance", "_type")},
        "osm_id": None,
    }


def _cartociudad_forward_url(base, query, limit, country_codes, viewbox) -> str:


    return _join_url(base, "/candidates") + "?" + urllib.parse.urlencode({"q": query, "limit": limit})


def _cartociudad_reverse_url(base, lat, lon) -> str:
    return _join_url(base, "/reverseGeocode") + "?" + urllib.parse.urlencode({"lat": lat, "lon": lon})


def _cartociudad_point(r) -> tuple | None:






    if not (isinstance(r, dict) and _is_number(r.get("lat")) and _is_number(r.get("lng"))):
        return None
    lat, lon = float(r["lat"]), float(r["lng"])
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (lat == 0.0 and lon == 0.0):
        return None
    return lat, lon


def _cartociudad_located(base: str, payload):







    rows = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
    unplaced = [i for i, r in enumerate(rows) if isinstance(r, dict) and not _cartociudad_point(r)
                and _text(r.get("id")) and _text(r.get("type"))]
    if not unplaced:
        return payload
    cancel = net.current_cancel_check()

    def find(row: dict):
        net.set_cancel_check(cancel)
        try:
            url = _join_url(base, "/find") + "?" + urllib.parse.urlencode({"id": row["id"], "type": row["type"]})
            return _geocode_fetch(url)
        finally:
            net.set_cancel_check(None)

    located, failures = list(rows), []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(unplaced), 6),
                                               thread_name_prefix="geocode-find") as pool:
        asked = {i: pool.submit(find, rows[i]) for i in unplaced}
        for i, future in asked.items():
            try:
                point = _cartociudad_point(future.result())
            except (urllib.error.URLError, OSError, ValueError) as exc:
                log_warning(f"CartoCiudad /find failed for {rows[i].get('type')} {rows[i].get('id')}: {exc}")
                failures.append(exc)
                continue
            if point:
                located[i] = dict(rows[i], lat=point[0], lng=point[1])
    if failures and not any(_cartociudad_point(r) for r in located):
        raise failures[0]
    return located


def _cartociudad_label(r: dict) -> str:
    address = _text(r.get("address"))
    via = _text(r.get("tip_via"))
    if address and via and address.upper().startswith(via.upper()):


        street = address
    else:
        street = " ".join(p for p in (via, address, _text(r.get("portalNumber"))) if p)
    town = _text(r.get("poblacion")) or _text(r.get("muni"))
    return _label_from(street, r.get("postalCode"), town, r.get("province"))


def _cartociudad_hit(r, verbose: bool) -> dict | None:
    point = _cartociudad_point(r)
    if not point:
        return None
    hit = {
        "display_name": _cartociudad_label(r) or None,
        "lat": point[0],
        "lon": point[1],
        "type": r.get("type"),
        "class": "address",
    }
    if verbose:
        hit["id"] = r.get("id")
        hit["score"] = None
    return hit


def _parse_cartociudad_forward(payload, verbose: bool) -> list | None:
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return None
    return [hit for hit in (_cartociudad_hit(r, verbose) for r in payload) if hit]




_CARTOCIUDAD_ADDRESS_KEYS = (
    "type", "tip_via", "address", "portalNumber",
    "postalCode", "poblacion", "muni", "province", "comunidadAutonoma",
    "refCatastral",
)


def _parse_cartociudad_reverse(payload) -> dict | None:
    if isinstance(payload, list):
        payload = payload[0] if payload else None
    hit = _cartociudad_hit(payload, False)
    if not hit:
        return None
    return {
        "display_name": hit["display_name"],
        "lat": hit["lat"],
        "lon": hit["lon"],
        "address": {key: payload[key] for key in _CARTOCIUDAD_ADDRESS_KEYS if _text(payload.get(key))},
        "osm_id": None,
    }


def _pelias_forward_url(base, query, limit, country_codes, viewbox) -> str:
    params: dict = {"text": query, "size": limit}
    bounds = _viewbox_bounds(viewbox)
    if bounds:
        west, south, east, north = bounds
        params["boundary.rect.min_lon"] = f"{west:.6f}"
        params["boundary.rect.min_lat"] = f"{south:.6f}"
        params["boundary.rect.max_lon"] = f"{east:.6f}"
        params["boundary.rect.max_lat"] = f"{north:.6f}"
    countries = _country_list(country_codes)
    if countries:
        params["boundary.country"] = ",".join(countries).upper()
    return _join_url(base, "/search") + "?" + urllib.parse.urlencode(params)


def _pelias_reverse_url(base, lat, lon) -> str:
    params: dict = {"point.lat": lat, "point.lon": lon, "size": 1}
    return _join_url(base, "/reverse") + "?" + urllib.parse.urlencode(params)


def _pelias_hit(feature: dict, verbose: bool) -> dict | None:
    point = _feature_point(feature)
    if not point:
        return None
    props = _properties(feature)
    hit = {
        "display_name": props.get("label"),
        "lat": point[1],
        "lon": point[0],
        "type": props.get("layer"),
        "class": props.get("source"),
    }
    if verbose:
        bbox = feature.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            hit["boundingbox"] = _bbox_from_corners(bbox[1], bbox[3], bbox[0], bbox[2])
        hit["id"] = props.get("gid")
        hit["score"] = props.get("confidence")
    return hit


def _parse_pelias_forward(payload, verbose: bool) -> list | None:
    if not isinstance(payload, dict):
        return None
    return [hit for hit in (_pelias_hit(f, verbose) for f in _geojson_features(payload)) if hit]


def _parse_pelias_reverse(payload) -> dict | None:
    features = _geojson_features(payload) if isinstance(payload, dict) else []
    if not features:
        return None
    hit = _pelias_hit(features[0], False)
    if not hit:
        return None
    return {
        "display_name": hit["display_name"],
        "lat": hit["lat"],
        "lon": hit["lon"],
        "address": _properties(features[0]),
        "osm_id": None,
    }




_GEOCODE_PROVIDERS = {
    "nominatim": {
        "name": "OpenStreetMap Nominatim",
        "credit_from": "osm",
        "service": "nominatim",
        "forward_url": _nominatim_forward_url,
        "reverse_url": _nominatim_reverse_url,
        "parse_forward": _parse_nominatim_forward,
        "parse_reverse": _parse_nominatim_reverse,
    },
    "photon": {
        "name": "Photon (TerraLab, OpenStreetMap)",
        "credit_from": "osm",
        "service": "photon",
        "forward_url": _photon_forward_url,
        "reverse_url": _photon_reverse_url,
        "parse_forward": _parse_photon_forward,
        "parse_reverse": _parse_photon_reverse,
    },
    "ban": {
        "name": "Base Adresse Nationale (France)",
        "licence": "Licence Ouverte / Etalab 2.0", "attribution": "Base Adresse Nationale",
        "service": "ban",
        "forward_url": _ban_forward_url,
        "reverse_url": _ban_reverse_url,
        "parse_forward": _parse_ban_forward,
        "parse_reverse": _parse_ban_reverse,
    },
    "cartociudad": {
        "name": "CartoCiudad (IGN Spain)",
        "licence": "CC BY 4.0", "attribution": "CartoCiudad, Instituto Geográfico Nacional de España",
        "service": "cartociudad",
        "forward_url": _cartociudad_forward_url,
        "reverse_url": _cartociudad_reverse_url,
        "locate": _cartociudad_located,
        "parse_forward": _parse_cartociudad_forward,
        "parse_reverse": _parse_cartociudad_reverse,
    },



    "pelias": {
        "name": "Pelias",
        "forward_url": _pelias_forward_url,
        "reverse_url": _pelias_reverse_url,
        "parse_forward": _parse_pelias_forward,
        "parse_reverse": _parse_pelias_reverse,
    },
}

_GEOCODE_PROVIDER_IDS = tuple(_GEOCODE_PROVIDERS)


class _NoEndpoint(ValueError):


    def __init__(self, provider_name: str):
        super().__init__(f"{provider_name} has no public endpoint.")
        self.provider_name = provider_name


def _provider_refusal(error: ValueError) -> dict:

    if isinstance(error, _NoEndpoint):
        return tool_error(str(error), "INVALID_ARGS", hint="geocode_endpoint_missing",
                          provider=error.provider_name)
    return tool_error(str(error), "INVALID_ARGS")


def _resolve_geocode_provider(args: dict) -> tuple:







    provider_id = _text(args.get("provider")).lower() or _DEFAULT_GEOCODE_PROVIDER
    provider = _GEOCODE_PROVIDERS.get(provider_id)
    if provider is None:
        raise ValueError(f"Unknown geocoding provider '{provider_id}'. "
                         f"Providers: {', '.join(_GEOCODE_PROVIDER_IDS)}.")

    base = _text(args.get("endpoint")) or (_service(provider["service"]) if provider.get("service") else "")
    if not base and provider_id != _DEFAULT_GEOCODE_PROVIDER:


        fallback = _GEOCODE_PROVIDERS[_DEFAULT_GEOCODE_PROVIDER]
        args["_provider_note"] = (f"{provider['name']} has no public endpoint (it answers only at an endpoint "
                                  f"you pass); {fallback['name']} answered instead.")
        provider_id, provider = _DEFAULT_GEOCODE_PROVIDER, fallback
        base = _service(provider["service"]) if provider.get("service") else ""
    if not base:
        raise _NoEndpoint(provider["name"])
    return provider_id, provider, base














_BACKEND_GEO_TIMEOUT = 25


def _fallback_provider(answer: dict) -> str:





    name = str((answer or {}).get("provider") or "").strip()
    return name[:40] if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name) else "terralab_fallback"


def _provider_credit(provider: dict) -> dict:

    if provider.get("credit_from") == "osm":
        return {key: geodata_rules.rule("osm", key) for key in ("licence", "attribution")}
    return {key: provider[key] for key in ("licence", "attribution") if provider.get(key)}


def _fallback_attribution(answer: dict) -> str:
    notice = " ".join(str((answer or {}).get("attribution") or "").split())
    return notice[:300] or "credit the data source of the fallback geocoder."


def _backend_geo_url(path: str) -> str:


    parts = urllib.parse.urlsplit(Settings().server_url)
    scheme = "http" if parts.scheme == "ws" else "https"
    return f"{scheme}://{parts.netloc}{path}"


def _backend_geo(path: str, params: dict, cache_ttl: float = 0.0,
                timeout: float = _BACKEND_GEO_TIMEOUT) -> dict | None:










    key = Settings().activation_key
    if not key:
        return None
    try:
        url = f"{_backend_geo_url(path)}?{urllib.parse.urlencode(params, doseq=True)}"
        request = urllib.request.Request(url, headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {key}"})
        raw = net.fetch(request, timeout=timeout, max_bytes=_MAX_DOWNLOAD_SIZE,
                        total_timeout=timeout * _TOTAL_TIMEOUT_FACTOR,
                        cache_ttl=cache_ttl).body
        answer = json.loads(raw)
        return answer if isinstance(answer, dict) and not answer.get("error") else None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log_warning(f"backend geo fallback failed: {exc}")
        return None


def _is_own_geocode(url: str) -> bool:





    try:
        own = urllib.parse.urlsplit(tuning.service_url("photon", "")).hostname or ""
        here = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return False
    return bool(own) and here.lower() == own.lower()


def _geocode_fetch(url: str):











    budget = tuning.limit("net", "geocode_timeout_s", _GEOCODE_TIMEOUT)
    if _is_own_geocode(url):
        budget = min(budget, tuning.limit("net", "own_geocode_timeout_s", _OWN_GEOCODE_TIMEOUT))
    data = _http_get(url, timeout=budget, cache_ttl=_CACHE_GEOCODE_S)
    if not data.strip():
        return None
    return json.loads(data)







_BACKEND_GEOCODE_BATCH_MAX = 50


_BATCH_PHOTON_MAX = 30
_BATCH_PHOTON_QUERY_CHARS = 3500

_SILENT_CHUNKS_MAX = 6


_OWN_HOST_FAILURES_MAX = 3
_NOT_LOOKED_UP = "not looked up: the geocoding service did not answer"


def _chunk_addresses(addresses: list[str]) -> list[list[str]]:
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for addr in addresses:
        piece = len(urllib.parse.quote_plus(addr)) + 3
        if cur and (len(cur) >= _BATCH_PHOTON_MAX or cur_len + piece > _BATCH_PHOTON_QUERY_CHARS):
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(addr)
        cur_len += piece
    if cur:
        chunks.append(cur)
    return chunks


def _geocode_batch_photon(addresses: list[str]) -> list[dict | None] | None:



    if not addresses:
        return []
    base = _service("photon").rstrip("/")
    query = urllib.parse.urlencode([("q", addr) for addr in addresses])
    try:
        payload = _geocode_fetch(f"{base}/batch?{query}")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list) or len(results) != len(addresses):
        return None
    out: list[dict | None] = []
    for item in results:
        features = item.get("features") if isinstance(item, dict) else None
        out.append(_photon_hit(features[0], False) if features else None)
    return out


def _geocode_chunks(chunks: list[list[str]], is_canceled, keep) -> list[list[str]] | None:


    cancel = net.current_cancel_check()

    def _fetch_chunk(chunk: list[str]):
        net.set_cancel_check(cancel)
        try:
            return _geocode_batch_photon(chunk)
        finally:
            net.set_cancel_check(None)

    unanswered: list[list[str]] = []
    silent = 0
    canceled = False
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(chunks)))
    try:
        futures = [pool.submit(_fetch_chunk, chunk) for chunk in chunks]
        for number, (chunk, future) in enumerate(zip(chunks, futures), 1):
            res = None if is_canceled() else future.result()
            if is_canceled():
                canceled = True
                return None
            if res is not None:
                silent = 0
                keep(chunk, res)
                continue
            unanswered.append(chunk)
            silent += 1
            if silent == _SILENT_CHUNKS_MAX:
                unanswered += chunks[number:]
                break
    finally:
        pool.shutdown(wait=not canceled, cancel_futures=True)
    return unanswered


def _geocode_addresses_batch(
    addresses: list[str], relaxed_fn, is_canceled, on_progress,
) -> tuple[list[dict], int] | None:






    if not addresses:
        return [], 0

    def _ask(todo_chunks: list[list[str]], keep) -> list[list[str]] | None:
        left: list[list[str]] | None = todo_chunks
        for _attempt in range(2):
            if left:
                left = _geocode_chunks(left, is_canceled, keep)
        return left

    chunks = _chunk_addresses(addresses)
    first = _geocode_batch_photon(chunks[0])
    if first is None:
        return None
    hits: dict[str, tuple[dict, str | None]] = {}
    done = 0

    def _keep(chunk: list[str], res: list[dict | None]) -> None:
        nonlocal done
        hits.update((addr, (hit, None)) for addr, hit in zip(chunk, res) if hit)
        done += len(chunk)
        on_progress(done, len(hits))

    _keep(chunks[0], first)
    unanswered = _ask(chunks[1:], _keep)
    if unanswered is None:
        return None
    rest = _geocode_addresses_fallback(
        [addr for chunk in unanswered for addr in chunk], relaxed_fn, is_canceled,
        lambda number, found: on_progress(done + number, len(hits) + found))
    if rest is None:
        return None
    one_by_one = {row["address"]: row for row in rest[0]}

    unmatched = [(addr, relaxed_fn(addr)) for addr in addresses if addr not in hits and addr not in one_by_one]
    max_rounds = max((len(cands) for _, cands in unmatched), default=0)
    unasked: set[str] = set()
    for round_idx in range(min(max_rounds, 4)):
        if is_canceled():
            return None
        todo = [(addr, cands[round_idx]) for addr, cands in unmatched if addr not in hits and round_idx < len(cands)]
        if not todo:
            break
        rel_queries = list(dict.fromkeys(q for _, q in todo))
        rel_hits: dict[str, dict] = {}
        unanswered = _ask(
            _chunk_addresses(rel_queries),
            lambda chunk, res, found=rel_hits: found.update((q, hit) for q, hit in zip(chunk, res) if hit))
        if unanswered is None:
            return None
        silent = {q for chunk in unanswered for q in chunk}
        for addr, q in todo:
            if q in rel_hits:
                hits[addr] = (rel_hits[q], q)
            elif q in silent:
                unasked.add(addr)
        on_progress(len(addresses), len(hits))
        if len(silent) == len(rel_queries):
            break
    rows: list[dict] = []
    skipped = rest[1]
    for addr in addresses:
        found = hits.get(addr)
        if found:
            hit, matched_as = found
            row = {"address": addr, "lat": hit["lat"], "lon": hit["lon"], "display_name": hit.get("display_name")}
            if matched_as:
                row["matched_as"] = matched_as
            rows.append(row)
        elif addr in unasked:
            skipped += 1
            rows.append({"address": addr, "error": _NOT_LOOKED_UP})
        else:
            rows.append(one_by_one.get(addr) or {"address": addr, "error": "not found"})
    return rows, skipped


def _geocode_addresses_fallback(
    addresses: list[str], relaxed_fn, is_canceled, on_progress,
) -> tuple[list[dict], int] | None:

    own_failures, matched_count, skipped = 0, 0, 0
    results: list[dict] = []
    through_backend: list[float] = []

    def backend_has_room() -> bool:
        minute_ago = time.monotonic() - 60
        through_backend[:] = [left for left in through_backend if left > minute_ago]
        return len(through_backend) < _BACKEND_GEOCODE_BATCH_MAX

    def ask(query: str):
        nonlocal own_failures
        own_host = own_failures < _OWN_HOST_FAILURES_MAX
        backend = backend_has_room()
        hit, own_failed, answered = _geocode_one_address(query, own_host, backend)
        if own_host:
            own_failures = own_failures + 1 if own_failed else 0
        if backend and (own_failed or not own_host):
            through_backend.append(time.monotonic())
        return hit, answered

    def nobody_left() -> bool:
        return own_failures >= _OWN_HOST_FAILURES_MAX and not backend_has_room()

    for number, address in enumerate(addresses, 1):
        if is_canceled():
            return None
        if nobody_left():
            skipped += 1
            reason = (
                "not geocoded: the geocoding service was unreachable and the fallback is "
                f"limited to {_BACKEND_GEOCODE_BATCH_MAX} addresses a minute"
            )
            results.append({"address": address, "error": reason})
            continue
        try:
            hit, answered = ask(address)
            matched_as = None
            if answered and not hit:
                for relaxed in relaxed_fn(address):
                    if is_canceled():
                        return None
                    if nobody_left():
                        answered = False
                        break
                    hit, relaxed_answered = ask(relaxed)
                    answered = answered and relaxed_answered
                    if hit:
                        matched_as = relaxed
                        break
            if hit:
                matched_count += 1
                row = {"address": address, "lat": hit["lat"], "lon": hit["lon"],
                       "display_name": hit.get("display_name")}
                if matched_as:
                    row["matched_as"] = matched_as
                results.append(row)
            elif answered:
                results.append({"address": address, "error": "not found"})
            else:
                skipped += 1
                results.append({"address": address, "error": _NOT_LOOKED_UP})
        except Exception as exc:
            results.append({"address": address, "error": str(exc)})
        on_progress(number, matched_count)
    return results, skipped


def _geocode_one_address(address: str, own_host: bool = True, backend: bool = True) -> tuple:








    own_failed = False
    if own_host:
        try:
            url = _photon_forward_url(_service("photon"), address, 1, None, None)
            payload = _geocode_fetch(url)
            features = payload.get("features") if isinstance(payload, dict) else None
            return (_photon_hit(features[0], False) if features else None), False, True
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log_warning(f"geocode host failed on a batch, falling back to the backend: {exc}")
            own_failed = True
    if not backend:
        return None, own_failed, False
    answer = _backend_geo("/geo/geocode", {"q": address, "limit": 1}, cache_ttl=_CACHE_GEOCODE_S)
    hits = (answer or {}).get("results") or []
    return (dict(hits[0]) if hits else None), own_failed, answer is not None




_FIND_TIMEOUT = 15


def _ranked_on_server(query: str, limit: int, country_codes: str, verbose: bool, viewbox) -> list | None:


    params = {"q": query, "limit": limit}
    if country_codes:
        params["country_codes"] = country_codes
    if verbose:
        params["verbose"] = 1
    if viewbox:
        params["viewbox"] = viewbox
    answer = _backend_geo("/geo/find", params, cache_ttl=_CACHE_GEOCODE_S, timeout=_FIND_TIMEOUT)
    hits = (answer or {}).get("results")
    return [dict(hit) for hit in hits if isinstance(hit, dict)] if isinstance(hits, list) else None


def _geocode(args: dict) -> dict:



    query = _without_generic_place_words(str(args.get("query") or "").strip())
    if not query:
        return tool_error("The place to look up is empty.", "INVALID_ARGS", hint="geocode_query_empty")



    try:
        limit = max(1, min(int(args.get("limit") or 5), 10))
    except (TypeError, ValueError):
        return tool_error(f"limit must be a whole number from 1 to 10, got {args.get('limit')!r}.",
                          "INVALID_ARGS", hint="geocode_limit")
    country_codes = (args.get("country_codes") or "").strip()

    try:
        provider_id, provider, base = _resolve_geocode_provider(args)
    except ValueError as e:
        return _provider_refusal(e)



    try:
        viewbox = run_on_main_thread(_canvas_viewbox_4326)
    except Exception:  # nosec B110
        viewbox = None

    url = provider["forward_url"](base, query, limit, country_codes, viewbox)

    def ask(address: str):

        found = _geocode_fetch(address)
        return provider["locate"](base, found) if "locate" in provider and found is not None else found




    ranked = None
    if provider_id == "photon" and _is_own_geocode(base):
        ranked = _ranked_on_server(str(args.get("query") or "").strip(), limit, country_codes,
                                   bool(args.get("verbose", False)), viewbox)

    fell_back = False
    if ranked is not None:
        failure, results = None, ranked
    else:
        try:
            payload = ask(url)
        except urllib.error.HTTPError as e:




            payload = None
            if e.code == 400 and viewbox:
                try:
                    payload = ask(provider["forward_url"](base, query, limit, country_codes, None))
                except (urllib.error.URLError, OSError, ValueError):


                    payload = None
            if payload is None:
                failure = tool_error(f"Geocoding request failed: {e}")
                fell_back = True
            else:
                failure = None
        except (urllib.error.URLError, OSError) as e:
            broken = net.describe_failure(e)
            failure = (tool_error(f"Geocoding request failed: {broken}", net.NETWORK_ERROR) if broken
                       else tool_error(f"Geocoding request failed: {e}"))
            payload, fell_back = None, True
        except ValueError:
            failure = tool_error("The geocoding answer was unreadable.", hint="geocode_unreadable")
            payload, fell_back = None, True
        else:
            failure = None

        results = provider["parse_forward"](payload, bool(args.get("verbose", False))) if payload is not None else []
        if results is None:
            failure = tool_error(f"Geocoding service error: {str(payload)[:200]}")
            results, fell_back = [], True



    wanted = set(_country_list(args.get("country_codes") or ""))
    if wanted and results:
        results = [hit for hit in results if not hit.get("country_code") or hit["country_code"] in wanted] or results

    if fell_back:



        answer = _backend_geo("/geo/geocode", {"q": query, "limit": limit, "country": country_codes},
                              cache_ttl=_CACHE_GEOCODE_S)
        hits = (answer or {}).get("results") or []
        if not hits:
            return failure
        results, provider_id = hits, _fallback_provider(answer)
    output = results[:limit]
    if not output:
        return {"results": [], "count": 0, "provider": provider_id,
                "message": f"No results found for '{query}'"}

    verbose = bool(args.get("verbose", False))
    for hit in output:
        if not verbose:
            hit.pop("osm_value", None)


    project_crs = None
    try:
        transformed = run_on_main_thread(
            _project_crs_transform, [(r["lon"], r["lat"]) for r in output]
        )
        if transformed:
            authid, coords = transformed
            project_crs = authid
            for r, (x, y) in zip(output, coords):
                r["x_project_crs"] = x
                r["y_project_crs"] = y
                if verbose:
                    r["project_crs"] = authid
    except Exception:  # nosec B110
        pass

    out = {"results": output, "count": len(output), "provider": provider_id}
    if args.get("_provider_note"):
        out["provider_note"] = args["_provider_note"]
    if fell_back:
        out["note"] = ("The geocoder you asked for did not answer, so this came from the fallback "
                       f"geocoder. Attribution: {_fallback_attribution(answer)}")
    elif provider_id == "photon" and not re.search(r"\d", query) and not any(
            set(re.findall(r"\w+", _fold(query.split(",")[0])))
            <= set(re.findall(r"\w+", _fold(str(hit.get("display_name") or "").split(",")[0])))
            for hit in output):




        out["approximate"] = True
        out["note"] = f"No result carries the name {query.split(',')[0].strip()!r} as written."
        out["note_hint"] = "geocode_approximate"
        out["note_name"] = query.split(",")[0].strip()



    coded = [str(hit.get("country_code") or "") for hit in output if hit.get("country_code")]
    if wanted and coded and not any(code in wanted for code in coded):

        out["warning"] = f"No result lies in {', '.join(sorted(wanted)).upper()}."
        out["warning_hint"] = "geocode_none_in_country"
        out["warning_countries"] = ", ".join(sorted(wanted)).upper()
    if project_crs:

        out["project_crs"] = project_crs
    layer_name = str(args.get("layer_name") or "").strip()
    if layer_name:
        try:
            out["layer"] = run_on_main_thread(_add_geocode_layer, layer_name, query, output[0])

            if fell_back:
                out["layer"]["attribution"] = _fallback_attribution(answer)
            else:
                out["layer"].update(_provider_credit(provider))
        except Exception as e:  # noqa: BLE001
            out["layer_error"] = f"Could not add the point layer: {e}"
    return out


def _geocode_zoom_extent(hit: dict, canvas_crs):

    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsRectangle

    bounds = hit.get("boundingbox")
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        return None
    try:
        south, north, west, east = (float(value) for value in bounds)
    except (TypeError, ValueError):
        return None
    if not (west < east and south < north):
        return None

    if (east - west) < 0.002 and (north - south) < 0.002:
        return None
    rect = QgsRectangle(west, south, east, north)
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    if canvas_crs is not None and canvas_crs.isValid() and canvas_crs != wgs84:
        try:
            rect = QgsCoordinateTransform(wgs84, canvas_crs, QgsProject.instance()).transformBoundingBox(rect)
        except Exception:  # noqa: BLE001
            return None
    if rect.isNull() or rect.isEmpty():
        return None
    rect.scale(1.15)
    return rect


def _add_geocode_layer(name: str, query: str, hit: dict) -> dict:

    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer

    layer = QgsVectorLayer(
        "Point?crs=EPSG:4326&field=name:string(200)&field=display_name:string(500)&field=lat:double&field=lon:double",
        name, "memory",
    )
    feature = QgsFeature(layer.fields())
    feature.setAttributes([query, hit.get("display_name"), hit["lat"], hit["lon"]])
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(hit["lon"], hit["lat"])))
    layer.dataProvider().addFeatures([feature])
    layer.updateExtents()
    QgsProject.instance().addMapLayer(layer)
    try:
        from qgis.utils import iface
        canvas = iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()
        area = _geocode_zoom_extent(hit, canvas_crs)
        with canvas_glide.gliding(canvas):
            if area is not None:
                canvas.setExtent(area)
            else:
                canvas.setExtent(canvas.mapSettings().layerExtentToOutputExtent(layer, layer.extent()).buffered(0))
                canvas.zoomScale(5000)
            canvas.refresh()
    except Exception:  # nosec B110
        pass
    return {"layer_id": layer.id(), "layer_name": name, "feature_count": 1, "crs": "EPSG:4326",
            "added_to_project": True}


def _reverse_geocode(args: dict) -> dict:
    lat = args["lat"]
    lon = args["lon"]

    try:
        provider_id, provider, base = _resolve_geocode_provider(args)
    except ValueError as e:
        return _provider_refusal(e)

    url = provider["reverse_url"](base, lat, lon)

    try:
        payload = _geocode_fetch(url)
    except (urllib.error.URLError, OSError) as e:
        payload, failure = None, tool_error(f"Reverse geocoding failed: {e}")
    except ValueError:
        payload = None
        failure = tool_error("Reverse geocoding gave an unreadable answer.", hint="geocode_unreadable")
    else:
        failure = None

    out = provider["parse_reverse"](payload) if payload is not None else None
    if out is None:


        answer = _backend_geo("/geo/reverse", {"lat": lat, "lon": lon}, cache_ttl=_CACHE_GEOCODE_S)
        if not (answer or {}).get("display_name"):
            return failure or tool_error(f"{provider['name']} found no address at that point.")
        out, provider_id = dict(answer), _fallback_provider(answer)
    out["provider"] = provider_id
    if args.get("_provider_note"):
        out["provider_note"] = args["_provider_note"]


    try:
        transformed = run_on_main_thread(
            _project_crs_transform, [(out["lon"], out["lat"])]
        )
        if transformed:
            authid, coords = transformed
            out["x_project_crs"] = coords[0][0]
            out["y_project_crs"] = coords[0][1]
            out["project_crs"] = authid
    except Exception:  # nosec B110
        pass

    return out






_PLACE_AREA_LAYERS = ("country", "state", "county", "city")


def _get_route(args: dict) -> dict:
    waypoints = args["waypoints"]
    profile = args.get("profile", "driving")
    layer_name = args.get("layer_name", "Route")

    if len(waypoints) < 2:
        return tool_error("At least 2 waypoints required", "INVALID_ARGS")
    if len(waypoints) > _MAX_ROUTE_WAYPOINTS:
        return tool_error(f"Too many waypoints (max {_MAX_ROUTE_WAYPOINTS} per route)", "INVALID_ARGS")

    prefer_backend = bool(tool_rules.section("routing").get("prefer_backend"))
    geometry = None
    distance_km = 0.0
    duration_min = 0.0
    answer = None
    used_backend = False
    failure = None

    def _try_backend():
        ans = _backend_geo("/geo/route", {"point": [f"{wp['lat']},{wp['lon']}" for wp in waypoints],
                                          "profile": profile}, cache_ttl=_CACHE_CATALOG_S)
        geom = (ans or {}).get("geometry")
        if not geom:
            return None
        return ans, geom, round(float(ans["distance_m"]) / 1000, 2), round(float(ans["duration_s"]) / 60, 1)

    def _try_osrm():
        coords_str = ";".join(f"{wp['lon']},{wp['lat']}" for wp in waypoints)
        base = _osrm_base(profile)
        url = f"{base}/{coords_str}?overview=full&geometries=geojson&steps=false"
        _osrm_hint = "osrm_failed"
        try:
            budget = tuning.limit("net", "route_timeout_s", _ROUTE_TIMEOUT)
            data = _http_get(url, timeout=budget, cache_ttl=_CACHE_CATALOG_S)
        except (urllib.error.URLError, OSError) as e:
            reason = str(e) or repr(e) or "network timeout"
            return None, tool_error(f"OSRM routing request failed: {reason}", "OSRM_UNREACHABLE",
                                    hint=_osrm_hint, waypoints=len(waypoints))
        try:
            res = json.loads(data)
        except (ValueError, TypeError) as e:
            snippet = (data[:200].decode("utf-8", "replace") if isinstance(data, (bytes, bytearray))
                       else str(data)[:200])
            return None, tool_error(f"OSRM returned a non-JSON response ({e}): {snippet}", "OSRM_BAD_RESPONSE",
                                    hint=_osrm_hint, waypoints=len(waypoints))
        if res.get("code") != "Ok":
            detail = res.get("message") or res.get("code") or "unknown OSRM error"
            return None, tool_error(f"OSRM error: {detail}", "OSRM_ERROR",
                                    hint=_osrm_hint, waypoints=len(waypoints))
        if not res.get("routes"):
            return None, tool_error("No route found between the given waypoints", "INVALID_ARGS",
                                    hint=_osrm_hint, waypoints=len(waypoints))
        route = res["routes"][0]
        return (route["geometry"], round(route["distance"] / 1000, 2), round(route["duration"] / 60, 1)), None

    if prefer_backend:
        got = _try_backend()
        if got is not None:
            answer, geometry, distance_km, duration_min = got
            used_backend = True
        else:
            osrm_got, failure = _try_osrm()
            if osrm_got is None:
                return failure
            geometry, distance_km, duration_min = osrm_got
    else:
        osrm_got, failure = _try_osrm()
        if osrm_got is not None:
            geometry, distance_km, duration_min = osrm_got
        else:
            got = _try_backend()
            if got is None:
                return failure
            answer, geometry, distance_km, duration_min = got
            used_backend = True

    geojson = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "distance_km": distance_km,
                "duration_min": duration_min,
                "profile": profile,
            },
        }],
    }
    geojson_str = json.dumps(geojson)
    fallback_credit = _fallback_attribution(answer) if used_backend else ""

    def _create():
        layer = _layer_from_geojson_str(geojson_str, layer_name, "route")
        if not layer.isValid():
            return tool_error("Failed to create route layer")
        QgsProject.instance().addMapLayer(layer)
        out = {
            "layer_name": layer.name(),

            "layer_id": layer.id(),
            "distance_km": distance_km,
            "duration_min": duration_min,
            "profile": profile,
            "waypoint_count": len(waypoints),
        }
        if used_backend:
            out.update(coded_fact(hint="route_backend_note", credit=fallback_credit))
        else:
            out.update(coded_fact(hint="route_osrm_note"))
        return out

    return run_on_main_thread(_create, timeout=10)


def _measure_distance(args: dict) -> dict:


    for lon_key, lat_key in (("from_lon", "from_lat"), ("to_lon", "to_lat")):
        lon, lat = float(args[lon_key]), float(args[lat_key])
        if not (-180.0 <= lon <= 360.0 and -90.0 <= lat <= 90.0):
            return tool_error(
                f"measure_distance reads longitude and latitude in EPSG:4326, and {lon_key}={lon:g}, "
                f"{lat_key}={lat:g} is outside -180 to 180 and -90 to 90: projected units, not degrees.",
                "INVALID_ARGS", hint="distance_not_degrees", lon=lon, lat=lat)
    d = QgsDistanceArea()
    d.setEllipsoid("WGS84")
    d.setSourceCrs(
        QgsCoordinateReferenceSystem("EPSG:4326"),
        QgsProject.instance().transformContext(),
    )

    p1 = QgsPointXY(args["from_lon"], args["from_lat"])
    p2 = QgsPointXY(args["to_lon"], args["to_lat"])

    dist_m = d.measureLine(p1, p2)
    return {
        "distance_m": round(dist_m, 1),
        "distance_km": round(dist_m / 1000, 3),
    }




__all__ = [
    "_BACKEND_GEOCODE_BATCH_MAX",
    "_DEFAULT_GEOCODE_PROVIDER",
    "_GEOCODE_PROVIDERS",
    "_GEOCODE_PROVIDER_IDS",
    "_PLACE_AREA_LAYERS",
    "_add_geocode_layer",
    "_arrondissement_key",
    "_backend_geo",
    "_geocode",
    "_geocode_fetch",
    "_geocode_one_address",
    "_get_route",
    "_http_get",
    "_measure_distance",
    "_parse_cartociudad_forward",
    "_parse_nominatim_forward",
    "_parse_photon_forward",
    "_photon_forward_url",
    "_resolve_geocode_provider",
    "_reverse_geocode",
    "_without_generic_place_words",
]
