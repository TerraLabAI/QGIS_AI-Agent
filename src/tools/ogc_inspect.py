# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import datetime
import functools
import html
import re
import urllib.parse

from ..core import source_rules
from ..core.numbers import as_finite
from ..core.tool_registry import coded_fact









MAX_LAYERS = 12
MAX_OTHER_NAMES = 1000
_OTHER_TITLE_CHARS = 50
_TITLE_CHARS = 80
_CRS_SHOWN = 8
_FORMATS_SHOWN = 6




_OGC_KEYS = frozenset({"service", "request", "version", "acceptversions", "sections", "updatesequence",
                       "acceptformats", "f"})








_REQUEST_KEYS = frozenset({
    "layer", "layers", "styles", "style", "format", "width", "height", "bbox", "crs", "srs", "transparent",
    "bgcolor", "sld", "sld_body", "sld_version", "time", "elevation", "exceptions", "dpi", "map_resolution",
    "format_options", "tiled", "tilesorigin", "buffer",
    "legend_options", "scale", "rule", "language",
    "query_layers", "info_format", "feature_count", "i", "j", "x", "y",
    "typename", "typenames", "count", "maxfeatures", "startindex", "outputformat", "srsname", "resulttype",
    "propertyname", "featureid", "resourceid", "filter", "cql_filter", "sortby", "storedquery_id", "namespaces",
    "namespace", "valuereference",
    "tilematrixset", "tilematrix", "tilerow", "tilecol",
    "coverageid", "coverage", "identifier", "identifiers", "subset", "subsettingcrs", "outputcrs", "scalefactor",
    "scalesize", "resx", "resy", "interpolation", "rangesubset", "mediatype",
})

_REQUEST_SERVICE = {
    "getmap": "WMS", "getlegendgraphic": "WMS", "getfeatureinfo": "WMS", "describelayer": "WMS", "getstyles": "WMS",
    "getfeature": "WFS", "describefeaturetype": "WFS", "getpropertyvalue": "WFS", "liststoredqueries": "WFS",
    "describestoredqueries": "WFS",
    "gettile": "WMTS",
    "getcoverage": "WCS", "describecoverage": "WCS",
}

_REQUEST_LAYER_KEYS = {
    "WMS": ("layers", "layer", "query_layers"),
    "WFS": ("typenames", "typename"),
    "WMTS": ("layer",),
    "WCS": ("coverageid", "coverage", "identifiers", "identifier"),
}
_SERVICE_KIND = {"WMS": "wms", "WMTS": "wms", "WFS": "wfs", "WCS": "wcs"}



RECOGNIZED_FAMILIES = frozenset({
    "wms_capabilities", "wmts_capabilities", "wcs_capabilities", "wfs_capabilities",
    "arcgis_services", "arcgis_mapserver", "arcgis_featureserver", "arcgis_imageserver", "arcgis_layer",
    "ogc_api_collections", "ogc_api_tilesets",
})


def _local(tag: str) -> str:
    if isinstance(tag, str):
        idx = tag.find("}")
        return tag[idx + 1:] if idx >= 0 else tag
    return str(tag).split("}", 1)[-1]


def _namespace(tag: str) -> str:
    text = tag if isinstance(tag, str) else str(tag)
    if text.startswith("{"):
        idx = text.find("}")
        return text[1:idx].lower() if idx >= 0 else text[1:].lower()
    return ""


def _text(element) -> str:
    if element is None:
        return ""
    raw = element.text
    return " ".join(raw.split()) if raw else ""


def _child(element, name: str):
    if element is None:
        return None
    for child in element:
        tag = child.tag
        if isinstance(tag, str):
            idx = tag.find("}")
            local = tag[idx + 1:] if idx >= 0 else tag
        else:
            local = str(tag).split("}", 1)[-1]
        if local == name:
            return child
    return None


def _children(element, name: str) -> list:
    if element is None:
        return []
    out = []
    for child in element:
        tag = child.tag
        if isinstance(tag, str):
            idx = tag.find("}")
            local = tag[idx + 1:] if idx >= 0 else tag
        else:
            local = str(tag).split("}", 1)[-1]
        if local == name:
            out.append(child)
    return out


def _find(element, *path: str):
    for name in path:
        element = _child(element, name)
        if element is None:
            return None
    return element


def _short(text: str, limit: int = _TITLE_CHARS) -> str:
    raw = str(text or "")
    if "&" in raw:
        raw = html.unescape(raw)
    text = " ".join(raw.split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _href(element) -> str:
    if element is None:
        return ""
    return (element.get("{http://www.w3.org/1999/xlink}href") or element.get("href")
            or element.get("onlineResource") or "").strip()


def _unique(values) -> list:
    out: list = []
    seen: set = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out





_NAMED_CRS = {
    "urn:ogc:def:crs:ogc:1.3:crs84": "OGC:CRS84",
    "urn:ogc:def:crs:ogc::crs84": "OGC:CRS84",
    "http://www.opengis.net/def/crs/ogc/1.3/crs84": "OGC:CRS84",
    "crs84": "OGC:CRS84",
    "crs:84": "OGC:CRS84",
}


_EPSG_RE = re.compile(r"(\d{4,6})\s*$")

_WEB_MERCATOR_ALIASES = frozenset({"102100", "102113", "900913"})


@functools.lru_cache(maxsize=2048)
def _epsg_of_stripped(text: str) -> str:
    if not text:
        return ""
    if text.startswith("EPSG:") and len(text) in (9, 10, 11):
        code = text[5:]
        if code.isascii() and code.isdigit():
            return "EPSG:3857" if code in _WEB_MERCATOR_ALIASES else text
    named = _NAMED_CRS.get(text.lower())
    if named:
        return named
    found = _EPSG_RE.search(text)
    if not found:
        return ""
    code = found.group(1)
    return "EPSG:3857" if code in _WEB_MERCATOR_ALIASES else f"EPSG:{code}"


def epsg_of(supported_crs: str) -> str:

    return _epsg_of_stripped((supported_crs or "").strip())


def _pick_crs(crs_list: list) -> str:

    return _pick_crs_fast(crs_list, set(crs_list), tuple(source_rules.table("ogc", "crs_preference", [])))


def _pick_crs_fast(crs_list: list, crs_set: set, prefs: tuple) -> str:
    for wanted in prefs:
        if wanted in crs_set:
            return wanted
    for crs in crs_list:
        if crs.startswith("EPSG:"):
            return crs
    return ""


def service_base(url: str) -> str:





    parts = urllib.parse.urlsplit(str(url or "").strip())


    kept = []
    for pair in parts.query.split("&"):
        key = urllib.parse.unquote_plus(pair.split("=", 1)[0]).strip().lower()
        if key and key not in _OGC_KEYS and key not in _REQUEST_KEYS:
            kept.append(pair)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "&".join(kept), ""))


def wms_dimensions(url: str) -> str:







    parts = urllib.parse.urlsplit(str(url or "").strip())
    kept = []
    for pair in parts.query.split("&"):
        key = urllib.parse.unquote_plus(pair.split("=", 1)[0]).strip().lower()
        if key == "time" or key.startswith("dim_"):
            kept.append(pair)
    return "&".join(kept)


def with_path(url: str, suffix: str) -> str:

    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + suffix, parts.query, ""))


def ogc_request(url: str) -> dict | None:






    parts = urllib.parse.urlsplit(str(url or "").strip())
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    lowered = {}
    for key, value in query:
        lowered.setdefault(key.lower(), value)
    request = lowered.get("request", "").strip()
    if not request or request.lower() == "getcapabilities":
        return None
    named = lowered.get("service", "").strip().upper()
    service = named if named in _SERVICE_KIND else _REQUEST_SERVICE.get(request.lower(), "")
    if not service:
        return None
    layers: list[str] = []
    for key in _REQUEST_LAYER_KEYS[service]:
        for value in lowered.get(key, "").split(","):
            if value.strip() and value.strip() not in layers:
                layers.append(value.strip())
        if layers:
            break
    endpoint = service_base(url)
    return {"service": service, "request": request, "layers": layers, "endpoint": endpoint,
            "capabilities": with_query(endpoint, {"SERVICE": service, "REQUEST": "GetCapabilities"})}


def _same_layer(wanted: str, name: str) -> bool:
    wanted, name = wanted.strip().lower(), str(name or "").strip().lower()
    return bool(wanted) and (wanted == name or wanted.split(":")[-1] == name.split(":")[-1] and (
        ":" not in wanted or ":" not in name))


def attach_layer_in_link(answer: dict, pasted: str, request: dict) -> dict:







    out = dict(answer)
    out["pasted_request"] = request["request"]
    out["pasted_url"] = pasted
    service, endpoint = request["service"], request["endpoint"]
    kind = _SERVICE_KIND[service]
    if not request["layers"]:
        out["message"] = (f"The link is a {service} {request['request']} request, not the service itself. "
                          + str(answer.get("message") or ""))
        return out
    wanted = request["layers"][0] if service != "WMS" else ",".join(request["layers"])
    first = request["layers"][0]
    layers = list(out.get("layers") or [])
    found = next((entry for entry in layers if _same_layer(first, entry.get("name", ""))), None)
    listed_other = any(_same_layer(first, str(item).split(": ", 1)[0]) for item in out.get("other_layers") or [])
    if found is not None:
        layers.remove(found)
        layers.insert(0, found)
        out["layers"] = layers
        entry = dict(found)
        if service == "WMS" and len(request["layers"]) > 1:
            entry["name"] = wanted
    else:
        entry = {"name": wanted}
    out["layer_in_link"] = entry
    out["pasted_kind"] = kind
    out.setdefault("service_url", endpoint)
    listed = found is not None or listed_other
    recognized = out.get("source_family") in RECOGNIZED_FAMILIES
    said = f"The link is a {service} {request['request']} request for {wanted}, not the service itself."
    out["layer_in_link_note"] = coded_fact(hint="ogc_link_layer_call")
    partial = int(out.get("layer_count") or 0) > len(layers) + len(out.get("other_layers") or [])
    if recognized and not listed and partial:
        said += (" The listing below is cut before this layer's name, so the call uses the name the link "
                 "carries.")
    elif recognized and not listed:
        said += " The service's capabilities do not list this layer to this request."
        out["unlisted_note"] = coded_fact(hint="ogc_layer_unlisted")
    elif not recognized:
        said += " The service did not describe itself, so the layer name is the link's and unchecked."
    bbox = next((value for key, value in urllib.parse.parse_qsl(urllib.parse.urlsplit(pasted).query,
                                                                 keep_blank_values=True)
                 if key.lower() == "bbox" and value), "")
    if bbox:


        out["bbox_in_link"] = bbox
        said += (" bbox_in_link is the area the link asked for, in the CRS it names (EPSG:4326 in a WFS 2.0 "
                 "or WMS 1.3.0 link is lat,lon).")
        out["bbox_note"] = coded_fact(hint="ogc_link_bbox_use")
    if service == "WFS" and request["request"].lower() == "getfeature":
        out["direct_download"] = {"tool": "add_vector_from_url", "args": {"url": pasted}}
        said += " The link itself is a feature download."
        out["download_note"] = coded_fact(hint="ogc_link_direct_download")
    out["message"] = said + (" " + str(answer.get("message")) if answer.get("message") and recognized else "")
    return out


def with_query(url: str, params: dict) -> str:
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)


_with_query = with_query


def document_endpoint(root) -> str:

    for element in root.iter():
        if _local(element.tag) == "ServiceMetadataURL" and _href(element):
            return _href(element)
    for element in root.iter():
        if _local(element.tag) == "Get":
            href = _href(element) or _href(_child(element, "OnlineResource"))
            if href:
                return href
    return ""


def _endpoint(final_url: str, root) -> str:
    return service_base(final_url or document_endpoint(root))


def capabilities_probes(url: str, html_answer: bool = False) -> list[str]:






    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    request = ogc_request(url)
    if request is not None:
        return [request["capabilities"]]
    if any(key.lower() in ("request", "f") for key, _ in query):
        return []
    base = service_base(url)
    lower = parts.path.lower() + " " + parts.query.lower()
    named = next((value.upper() for key, value in query if key.lower() == "service"), "")
    if named in ("WMS", "WMTS", "WCS", "WFS"):
        kinds = [named]
    else:
        kinds = [kind for hint, kind in (("wmts", "WMTS"), ("wcs", "WCS"), ("wfs", "WFS"), ("wms", "WMS"))
                 if hint in lower]
    probes = []
    if not kinds:
        if html_answer:

            probes.append(_with_query(base, {"f": "json"}))
        kinds = ["WMS", "WFS", "WCS", "WMTS"]
    probes += [_with_query(base, {"SERVICE": kind, "REQUEST": "GetCapabilities"}) for kind in kinds]
    return probes[:4]


_ARCGIS_RE = re.compile(r"/(?:MapServer|FeatureServer|ImageServer|VectorTileServer)(?:/\d+)?/?$"
                        r"|/rest/services(?:/[^?]*)?$", re.IGNORECASE)


def arcgis_json_url(url: str) -> str:

    parts = urllib.parse.urlsplit(url)
    if not _ARCGIS_RE.search(parts.path):
        return url
    if any(key.lower() == "f" for key, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)):
        return url
    return _with_query(url, {"f": "json"})









_WMTS_LAYER_RE = re.compile(rb"<(?:wmts:)?Layer>(.*?)</(?:wmts:)?Layer>", re.DOTALL)
_WMTS_IDENTIFIER_RE = re.compile(rb"<ows:Identifier>\s*([^<\s][^<]*?)\s*</ows:Identifier>")
_WMTS_TITLE_RE = re.compile(rb"<ows:Title[^>]*>\s*([^<]*?)\s*</ows:Title>")
_WMTS_SET_RE = re.compile(rb"<TileMatrixSet>\s*([^<\s][^<]*?)\s*</TileMatrixSet>")
_WMTS_FORMAT_RE = re.compile(rb"<Format>\s*([^<\s][^<]*?)\s*</Format>")
_WMTS_STYLE_RE = re.compile(rb"<Style[^>]*>.*?<ows:Identifier>\s*([^<\s][^<]*?)\s*</ows:Identifier>", re.DOTALL)


def _wmts_set_crs_from_root(root) -> dict[str, str]:
    out: dict[str, str] = {}
    if root is None:
        return out
    for element in root.iter():
        if _local(element.tag) == "TileMatrixSet":
            name = ""
            supported = ""
            for child in element:
                local = _local(child.tag)
                if local == "Identifier" and not name:
                    name = _text(child)
                elif local == "SupportedCRS" and not supported:
                    supported = _text(child)
                if name and supported:
                    break
            if name:
                out.setdefault(name, supported)
    return out


def _wmts_set_crs(body: bytes) -> dict[str, str]:






    return _wmts_set_crs_from_root(_service_root(body))


def _wmts_layers_with_crs(body: bytes, crs_of: dict[str, str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for block in _WMTS_LAYER_RE.findall(body):
        found = _WMTS_IDENTIFIER_RE.search(block)
        if not found:
            continue
        layer_id = found.group(1).decode("utf-8", "replace")
        title = _WMTS_TITLE_RE.search(block.split(b"<Style", 1)[0])
        sets = [name.decode("utf-8", "replace") for name in _WMTS_SET_RE.findall(block)]
        out[layer_id] = {
            "title": html.unescape(title.group(1).decode("utf-8", "replace")) if title else "",
            "sets": sets,
            "formats": [f.decode("utf-8", "replace") for f in _WMTS_FORMAT_RE.findall(block)],
            "styles": [st.decode("utf-8", "replace") for st in _WMTS_STYLE_RE.findall(block)],
            "crs": {name: crs_of.get(name, "") for name in sets},
        }
    return out


def wmts_layers(body: bytes) -> dict[str, dict]:

    body = body or b""
    return _wmts_layers_with_crs(body, _wmts_set_crs(body))


def wmts_capabilities_url(url: str) -> str:

    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parts.query)
    if any(key.lower() == "service" for key in query) or parts.path.lower().endswith(".xml"):
        return url
    return _with_query(url, {"SERVICE": "WMTS", "REQUEST": "GetCapabilities", "VERSION": "1.0.0"})


def _service_root(body: bytes):

    import xml.etree.ElementTree as ET  # nosec B405

    text = decode_xml(body or b"")
    if not text.strip() or "<!ENTITY" in text.upper():
        return None
    try:
        return ET.fromstring(strip_doctype(text))  # nosec B314
    except ET.ParseError:
        return None


def wms_named_layers(body: bytes) -> list[tuple[str, str]]:




    root = _service_root(body)
    if root is None:
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for layer in root.iter():
        if _local(layer.tag) != "Layer":
            continue
        name_el = None
        title_el = None
        for child in layer:
            local = _local(child.tag)
            if local == "Name" and name_el is None:
                name_el = child
            elif local == "Title" and title_el is None:
                title_el = child
            if name_el is not None and title_el is not None:
                break
        name = _text(name_el)
        if name and name not in seen:
            seen.add(name)
            out.append((name, _short(_text(title_el))))
    return out




_SCALEHINT_TO_DENOMINATOR = 1.0 / (2 ** 0.5) / 0.00028


def _float(text) -> float | None:
    value = as_finite(text)
    return value if value is not None and value > 0 else None


def wms_scale_range(body: bytes, names: list[str]) -> dict | None:








    root = _service_root(body)
    if root is None:
        return None
    wanted = {str(name).strip() for name in names if str(name).strip()}
    if not wanted:
        return None
    wanted_count = len(wanted)
    found: dict[str, tuple] = {}

    def walk(layer, low, high) -> None:
        if len(found) >= wanted_count:
            return
        min_el = None
        max_el = None
        hint = None
        name_el = None
        sublayers = []
        for child in layer:
            local = _local(child.tag)
            if local == "Layer":
                sublayers.append(child)
            elif local == "Name" and name_el is None:
                name_el = child
            elif local == "MinScaleDenominator" and min_el is None:
                min_el = child
            elif local == "MaxScaleDenominator" and max_el is None:
                max_el = child
            elif local == "ScaleHint" and hint is None:
                hint = child
        own_low = _float(_text(min_el)) if min_el is not None else None
        own_high = _float(_text(max_el)) if max_el is not None else None
        if hint is not None and own_low is None and own_high is None:
            hint_low, hint_high = _float(hint.get("min")), _float(hint.get("max"))
            own_low = hint_low * _SCALEHINT_TO_DENOMINATOR if hint_low else None
            own_high = hint_high * _SCALEHINT_TO_DENOMINATOR if hint_high else None
        low = own_low if own_low is not None else low
        high = own_high if own_high is not None else high
        name = _text(name_el)
        if name in wanted and name not in found:
            found[name] = (low, high)
            if len(found) >= wanted_count:
                return
        for sub in sublayers:
            walk(sub, low, high)
            if len(found) >= wanted_count:
                return

    for top in _children(_child(root, "Capability"), "Layer"):
        walk(top, None, None)
    if not found or len(found) < len(wanted):
        return None
    lows, highs = [low for low, _ in found.values()], [high for _, high in found.values()]
    low = None if any(value is None for value in lows) else min(lows)
    high = None if any(value is None for value in highs) else max(highs)
    if low is None and high is None:
        return None
    return {"min_scale_denominator": round(low, 1) if low else None,
            "max_scale_denominator": round(high, 1) if high else None}


def wmts_scale_range(body: bytes, layer_id: str, matrix_set: str) -> dict | None:







    root = _service_root(body)
    if root is None:
        return None
    contents = _child(root, "Contents")
    scales = {}
    for tms in _children(contents, "TileMatrixSet"):
        if _text(_child(tms, "Identifier")) != matrix_set:
            continue
        for matrix in _children(tms, "TileMatrix"):
            scale = _float(_text(_child(matrix, "ScaleDenominator")))
            if scale:
                scales[_text(_child(matrix, "Identifier"))] = scale
    if not scales:
        return None
    for layer in _children(contents, "Layer"):
        if _text(_child(layer, "Identifier")) != layer_id:
            continue
        for link in _children(layer, "TileMatrixSetLink"):
            if _text(_child(link, "TileMatrixSet")) != matrix_set:
                continue
            limits = _child(link, "TileMatrixSetLimits")
            allowed = [scales.get(_text(_child(row, "TileMatrix"))) for row in _children(limits, "TileMatrixLimits")]
            allowed = [scale for scale in allowed if scale]
            if not allowed or max(allowed) >= max(scales.values()):
                return None
            return {"min_scale_denominator": None, "max_scale_denominator": round(max(allowed), 1)}
    return None


def _wmts(final_url: str, root, text: str) -> dict:
    endpoint = final_url if urllib.parse.urlsplit(final_url).path.lower().endswith(".xml") \
        else _endpoint(final_url, root)
    described = _wmts_layers_with_crs(text.encode("utf-8"), _wmts_set_crs_from_root(root))
    entries = []
    for layer_id, row in list(described.items())[:MAX_LAYERS]:
        served = _unique(epsg_of(row["crs"].get(name, "")) for name in row["sets"])
        entries.append({
            "name": layer_id,
            **({"title": _short(row["title"])} if row["title"] else {}),

            "crs": sorted(served, key=lambda crs: crs != "EPSG:3857")[:4],
        })
    formats = _unique(f for row in described.values() for f in row["formats"])
    return _listing("wmts_capabilities", "WMTS", final_url, endpoint, root, entries,
                    [(layer_id, row["title"]) for layer_id, row in described.items()],
                    formats=formats, message="WMTS capabilities read.",
                    notes={"layer_calls": coded_fact(hint="ogc_wmts_layer_calls"),
                           "picture_only": coded_fact(hint="ogc_picture_only")})


def _wms(final_url: str, root) -> dict:
    capability = _child(root, "Capability")
    formats = [_text(f) for f in _children(_find(capability, "Request", "GetMap"), "Format")]
    endpoint = service_base(final_url) if final_url else service_base(
        _href(_find(capability, "Request", "GetMap", "DCPType", "HTTP", "Get", "OnlineResource"))
        or document_endpoint(root))
    crs_prefs = tuple(source_rules.table("ogc", "crs_preference", []))
    named: list[tuple[str, str, str]] = []
    service_crs: list[str] = []
    tree: list[dict] = []
    trimmed = False

    def walk(layer, inherited: list[str], inherited_set: set[str], inherited_pref: str,
             parent: list[dict] | None) -> None:
        nonlocal trimmed
        name_el = None
        title_el = None
        sublayers = []
        extra_crs: list[str] = []
        for element in layer:
            local = _local(element.tag)
            if local == "Layer":
                sublayers.append(element)
            elif local in ("CRS", "SRS"):
                raw_crs = element.text
                if raw_crs:
                    for value in raw_crs.split():
                        code = _epsg_of_stripped(value) or value
                        if code and code not in inherited_set:
                            extra_crs.append(code)
            elif local == "Name" and name_el is None:
                name_el = element
            elif local == "Title" and title_el is None:
                title_el = element

        if extra_crs:
            crs = list(inherited)
            crs_set = set(inherited_set)
            for code in extra_crs:
                if code not in crs_set:
                    crs_set.add(code)
                    crs.append(code)
            chosen = _pick_crs_fast(crs, crs_set, crs_prefs)
        else:
            crs = inherited
            crs_set = inherited_set
            chosen = inherited_pref

        if not service_crs and crs:
            service_crs.extend(crs)

        name = _text(name_el)
        title = _text(title_el)
        child_parent: list[dict] | None = None
        if name:
            named.append((name, title, chosen))
            if parent is not None:
                if len(named) <= MAX_LAYERS:
                    node: dict = {"name": name}
                    if title:
                        node["title"] = _short(title)
                    if crs:
                        node["crs"] = crs[:4]
                    if chosen:
                        node["preferred_crs"] = chosen
                    node["children"] = []
                    parent.append(node)
                    child_parent = node["children"]
                else:
                    trimmed = True
            else:
                trimmed = True
        elif title and parent is not None and len(named) < MAX_LAYERS:



            node = {"title": _short(title), "children": []}
            parent.append(node)
            child_parent = node["children"]
        elif parent is not None and len(named) < MAX_LAYERS:
            child_parent = parent

        for sub in sublayers:
            walk(sub, crs, crs_set, chosen, child_parent)

    empty_set: set[str] = set()
    for top in _children(capability, "Layer"):
        walk(top, [], empty_set, "", tree)
    entries = []
    for name, title, chosen in named[:MAX_LAYERS]:
        entries.append({
            "name": name,
            **({"title": _short(title)} if title else {}),
            **({"preferred_crs": chosen} if chosen else {}),
        })
    out = _listing("wms_capabilities", "WMS", final_url, endpoint, root, entries, [(n, t) for n, t, _ in named],
                   crs=service_crs, formats=formats,
                   message="WMS capabilities read.",
                   notes={"layer_calls": coded_fact(hint="ogc_wms_layer_calls"),
                          "picture_only": coded_fact(hint="ogc_picture_only")})



    def prune(node: dict) -> dict | None:
        is_named = "name" in node
        children = []
        for child in node.get("children", []):
            pruned = prune(child)
            if pruned is not None:
                children.append(pruned)
        if children:
            node["children"] = children
        else:
            node.pop("children", None)
            if not is_named:
                return None
        return node

    pruned_tree = []
    for node in tree:
        pruned = prune(node)
        if pruned is not None:
            pruned_tree.append(pruned)
    out["capabilities_tree"] = pruned_tree
    if trimmed:
        out["capabilities_tree_truncated"] = True


    service = _child(root, "Service")
    for key, tag in (("max_width", "MaxWidth"), ("max_height", "MaxHeight")):
        try:
            size = int(_text(_child(service, tag))) if service is not None else 0
        except ValueError:
            size = 0
        if size > 0:
            out[key] = size
    return out


def _wfs(final_url: str, root) -> dict:
    endpoint = _endpoint(final_url, root)
    types = _children(_child(root, "FeatureTypeList"), "FeatureType")
    names: list[tuple[str, str]] = []
    entries = []
    for idx, element in enumerate(types):
        name_el = None
        title_el = None
        if idx < MAX_LAYERS:
            crs_tags: dict[str, object] = {}
            for child in element:
                local = _local(child.tag)
                if local == "Name" and name_el is None:
                    name_el = child
                elif local == "Title" and title_el is None:
                    title_el = child
                elif local in ("DefaultCRS", "DefaultSRS", "SRS") and local not in crs_tags:
                    crs_tags[local] = child
            name = _text(name_el)
            title = _text(title_el)
            if name:
                names.append((name, title))
                default = ""
                for tag in ("DefaultCRS", "DefaultSRS", "SRS"):
                    if tag in crs_tags:
                        default = _text(crs_tags[tag])
                        break
                entries.append({"name": name, **({"title": _short(title)} if title else {}),
                                **({"crs": epsg_of(default) or default} if default else {})})
        else:
            for child in element:
                tag = child.tag
                local = tag[tag.find("}") + 1:] if isinstance(tag, str) and "}" in tag else _local(tag)
                if local == "Name" and name_el is None:
                    name_el = child
                    if title_el is not None:
                        break
                elif local == "Title" and title_el is None:
                    title_el = child
                    if name_el is not None:
                        break
            name = _text(name_el)
            if name:
                names.append((name, _text(title_el)))
    page = _wfs_page_size(root)
    message = "WFS capabilities read."
    notes = {"layer_calls": coded_fact(hint="ogc_wfs_layer_calls", feature_limit=1000)}
    if page:
        message += f" The service answers at most {page:,} features per request (CountDefault)."
        notes["page_note"] = coded_fact(hint="ogc_wfs_count_default", page_size=page)
    out = _listing("wfs_capabilities", "WFS", final_url, endpoint, root, entries, names,
                   message=message, notes=notes)
    if page:
        out["page_size"] = page
    return out


def _wfs_page_size(root) -> int:





    ops = _child(root, "OperationsMetadata")
    search_roots = (ops, root) if ops is not None else (root,)
    for branch in search_roots:
        for element in branch.iter():
            if element.get("name") == "CountDefault" and _local(element.tag) == "Constraint":
                value = _find(element, "DefaultValue")
                try:
                    return max(0, int(float(_text(value))))
                except (TypeError, ValueError):
                    return 0
    return 0


def _envelope(element) -> list | None:

    if element is None:
        return None
    corners = [_text(c) for c in element if _local(c.tag) in ("pos", "LowerCorner", "UpperCorner")]
    try:
        (west, south), (east, north) = [[float(v) for v in corner.split()[:2]] for corner in corners[:2]]
    except (ValueError, TypeError):
        return None
    return [round(west, 2), round(south, 2), round(east, 2), round(north, 2)]


def _wcs_entry(coverage: str, title: str, bbox: list | None, crs: list) -> dict:
    entry = {"name": coverage, **({"title": _short(title)} if title else {})}
    if crs:
        entry["crs"] = crs[:4]
    if bbox:
        entry["wgs84_bbox"] = bbox
    return entry


_WCS_MESSAGE = "WCS capabilities read."


def _wcs10(final_url: str, root) -> dict:
    endpoint = service_base(final_url) if final_url else service_base(
        _href(_find(root, "Capability", "Request", "GetCoverage", "DCPType", "HTTP", "Get", "OnlineResource"))
        or document_endpoint(root))
    briefs = _children(_child(root, "ContentMetadata"), "CoverageOfferingBrief")
    entries = [_wcs_entry(_text(_child(b, "name")), _text(_child(b, "label")),
                          _envelope(_child(b, "lonLatEnvelope")), [])
               for b in briefs[:MAX_LAYERS] if _text(_child(b, "name"))]
    return _listing("wcs_capabilities", "WCS", final_url, endpoint, root, entries,
                    [(_text(_child(b, "name")), _text(_child(b, "label"))) for b in briefs], message=_WCS_MESSAGE,
                    notes={"coverage_calls": coded_fact(hint="ogc_wcs_coverage_calls")})


def _wcs_ows(final_url: str, root) -> dict:

    endpoint = _endpoint(final_url, root)
    metadata = _child(root, "ServiceMetadata")
    formats = [_text(f) for f in metadata.iter() if _local(f.tag) == "formatSupported"] if metadata is not None else []
    service_crs = _unique(epsg_of(_text(c)) for c in root.iter() if _local(c.tag) == "crsSupported")
    summaries = [s for s in root.iter() if _local(s.tag) == "CoverageSummary"]
    names, entries = [], []
    for summary in summaries:
        coverage = _text(_child(summary, "CoverageId")) or _text(_child(summary, "Identifier"))
        if not coverage:
            continue
        names.append(coverage)
        if len(entries) >= MAX_LAYERS:
            continue
        crs = _unique(epsg_of(_text(c)) for c in summary if _local(c.tag) == "SupportedCRS")
        formats += [_text(f) for f in summary if _local(f.tag) == "SupportedFormat"]
        entries.append(_wcs_entry(coverage, _text(_child(summary, "Title")),
                                  _envelope(_child(summary, "WGS84BoundingBox")), crs))
    return _listing("wcs_capabilities", "WCS", final_url, endpoint, root, entries, names,
                    crs=service_crs, formats=_unique(formats), message=_WCS_MESSAGE,
                    notes={"coverage_calls": coded_fact(hint="ogc_wcs_coverage_calls")})


def wcs10_description(body: bytes) -> dict:







    import xml.etree.ElementTree as ET  # nosec B405

    text = decode_xml(body)
    if "<!ENTITY" in text.upper():
        return {"exception": "the answer declares XML entities"}
    try:
        root = ET.fromstring(strip_doctype(text))  # nosec B314
    except ET.ParseError:
        return {"exception": _short(text, 240)}
    if _local(root.tag).lower() in ("exceptionreport", "serviceexceptionreport"):
        return {"exception": exception_report("", root)["exception"]}
    formats = [_text(f) for f in root.iter() if _local(f.tag) == "formats"]
    native = [_text(c) for c in root.iter() if _local(c.tag) == "nativeCRSs"]
    offered = [_text(c) for c in root.iter() if _local(c.tag) in ("requestResponseCRSs", "responseCRSs")]
    envelopes = [e.get("srsName", "") for e in root.iter() if _local(e.tag) == "Envelope"]
    grid_crs = next((epsg_of(name) for name in envelopes if epsg_of(name) not in ("", "EPSG:4326")), "")
    crs = epsg_of((native or [""])[0].split()[0] if native and native[0] else "") or grid_crs or epsg_of(
        (offered or [""])[0])
    resolution = 0.0
    for vector in (v for v in root.iter() if _local(v.tag) == "offsetVector"):
        try:
            resolution = max(abs(float(value)) for value in _text(vector).split())
        except ValueError:
            continue
        if resolution:
            break
    return {"formats": formats, "crs": crs, "resolution": resolution,
            "crs_offered": _unique(epsg_of(c) for c in offered)}


def pick_grid_format(formats: list) -> tuple[str, str, int]:






    tiffs = [f for f in formats if "tif" in f.lower() and "rgb" not in f.lower()]
    if tiffs:
        return next((f for f in tiffs if "float" in f.lower()), tiffs[0]), ".tif", 4
    grid = next((f for f in formats if "aaigrid" in f.lower() or "arcgrid" in f.lower()), "")
    return (grid, ".asc", 20) if grid else ("", "", 0)


def _service_title(root) -> str:
    for path in (("Service", "Title"), ("ServiceIdentification", "Title"), ("Service", "label")):
        element = _find(root, *path)
        if element is not None and _text(element):
            return _short(_text(element))
    return ""


def _listing(family: str, service: str, final_url: str, endpoint: str, root, entries: list, names: list,
             message: str, crs: list | None = None, formats: list | None = None,
             local_copy: dict | None = None, notes: dict | None = None, count: int = 0) -> dict:
    out: dict = {"source_family": family, "service": service}
    version = root.get("version") if root is not None else ""
    if version:
        out["version"] = version
    title = _service_title(root) if root is not None else ""
    if title:
        out["title"] = title
    if final_url:
        out["final_url"] = final_url
    out["service_url"] = endpoint
    if crs:
        out["crs"] = crs[:_CRS_SHOWN]
        if len(crs) > _CRS_SHOWN:
            out["crs_count"] = len(crs)
    if formats:
        out["formats"] = _unique(formats)[:_FORMATS_SHOWN]
    out["layer_count"] = max(count, len(names))
    out["layers"] = entries
    listed = {entry["name"] for entry in entries}
    others = []
    for item in names:
        name, title = item if isinstance(item, tuple) else (item, "")
        if name and name not in listed:
            title = _short(title, _OTHER_TITLE_CHARS)
            others.append(f"{name}: {title}" if title and title != name else name)
            if len(others) >= MAX_OTHER_NAMES:
                break
    if others:
        out["other_layers"] = others
        message += (f" {out['layer_count']} layers: {len(entries)} with their call, "
                    f"{len(others)} more in other_layers as name: title.")
        out["other_layers_note"] = coded_fact(hint="ogc_other_layers", total=out["layer_count"],
                                              shown=len(entries), others=len(others))
    unnamed = out["layer_count"] - len(entries) - len(out.get("other_layers") or [])
    if unnamed > 0:
        message += f" The other {unnamed} are not named here."
    if local_copy:
        out["local_copy"] = local_copy
    if not endpoint:
        message += (" The document does not name its own address: nothing loads from it until the "
                    "service URL is known.")
    out.update(notes or {})
    out["message"] = message
    return out


def names_listing(family: str, final_url: str, names: list, count: int = 0) -> dict:


    endpoint = service_base(final_url)
    service = "WFS" if family == "wfs_capabilities" else "WMS"
    entries = [{"name": name, **({"title": _short(title)} if title else {})}
               for name, title in names[:MAX_LAYERS]]
    return _listing(family, service, final_url, endpoint, None, entries, names, count=count,
                    message=f"{service} capabilities read in one pass (large document; CRS and formats omitted).")


def exception_report(final_url: str, root) -> dict:
    text = " ".join(_text(element) for element in root.iter()
                    if _local(element.tag) in ("ExceptionText", "ServiceException"))
    return {"source_family": "ogc_exception", "final_url": final_url,
            "exception": _short(text or "no text", 240),
            "message": "The service answered with an exception instead of describing itself."}


def xml_capabilities(final_url: str, root, text: str) -> dict | None:

    root_tag = _local(root.tag).lower()
    namespace = _namespace(root.tag)
    if root_tag in ("wms_capabilities", "wmt_ms_capabilities"):
        return _wms(final_url, root)
    if root_tag == "wfs_capabilities":
        return _wfs(final_url, root)
    if root_tag == "wcs_capabilities":
        return _wcs10(final_url, root)
    if root_tag == "capabilities":
        if "wmts" in namespace:
            return _wmts(final_url, root, text)
        if "wcs" in namespace:
            return _wcs_ows(final_url, root)
        if "wfs" in namespace:
            return _wfs(final_url, root)
        if _find(root, "Contents") is not None and "<TileMatrixSet" in text:
            return _wmts(final_url, root, text)
    if root_tag in ("exceptionreport", "serviceexceptionreport"):
        return exception_report(final_url, root)
    return None


_XML_ENCODING_RE = re.compile(rb"""^\s*<\?xml[^>]*encoding=["']([A-Za-z0-9_.-]+)["']""")
_DOCTYPE_RE = re.compile(r"<!DOCTYPE[^\[>]*(\[.*?\])?\s*>", re.DOTALL | re.IGNORECASE)
_DOCTYPE_START_RE = re.compile(r"<!DOCTYPE", re.IGNORECASE)


def decode_xml(body: bytes) -> str:

    found = _XML_ENCODING_RE.match(body[:200] or b"")
    if found:
        try:
            return body.decode(found.group(1).decode("ascii"), "replace")
        except LookupError:
            pass
    return body.decode("utf-8", "ignore")


def strip_doctype(text: str) -> str:








    start = _DOCTYPE_START_RE.search(text)
    found = _DOCTYPE_RE.match(text, start.start()) if start else None
    return text[:found.start()] + text[found.end():] if found else text


_ARCGIS_SERVICE_RE = re.compile(r"^(?P<url>.*?/(?P<type>MapServer|FeatureServer|ImageServer))(?:/(?P<layer>\d+))?/?$",
                                re.IGNORECASE)
_REL_TILESETS = ("tilesets-vector", "tilesets-map")


def _arcgis_crs(payload: dict) -> str:
    extent = payload.get("extent")
    ext_ref = extent.get("spatialReference") if isinstance(extent, dict) else None
    reference = payload.get("spatialReference") or ext_ref or {}
    code = reference.get("latestWkid") or reference.get("wkid") if isinstance(reference, dict) else None
    return epsg_of(str(code)) if code else ""


def _arcgis(final_url: str, payload: dict) -> dict | None:
    base = service_base(final_url)
    path = urllib.parse.urlsplit(base).path
    if "currentVersion" in payload and ("services" in payload or "folders" in payload) and "layers" not in payload:
        access = urllib.parse.urlsplit(base).query
        root = re.split(r"(?i)(?<=/rest/services)", base.split("?", 1)[0], maxsplit=1)[0].rstrip("/")
        services, skipped = [], 0
        listed = payload.get("services")
        listed = listed if isinstance(listed, list) else []
        for service in listed:
            if not isinstance(service, dict):
                continue
            kind, name = str(service.get("type") or ""), str(service.get("name") or "")
            if kind not in ("MapServer", "ImageServer", "FeatureServer"):
                skipped += 1
                continue
            if len(services) < MAX_LAYERS:
                services.append({"name": name, "type": kind})
        folders = payload.get("folders")
        folders = [folder for folder in folders if isinstance(folder, str)] if isinstance(folders, list) else []
        out = {"source_family": "arcgis_services", "service": "ArcGIS REST", "final_url": final_url,
               "service_url": root, "layers": services, "layer_count": len(listed)}
        if access:
            out["access_query"] = access
        if folders:
            out["folders"] = folders[:MAX_OTHER_NAMES]
        out["message"] = ("ArcGIS REST directory."
                          + (f" {skipped} services of other types (geocoding, geoprocessing) are left out."
                             if skipped else ""))
        out["directory_note"] = coded_fact(hint="arcgis_directory_routing")
        return out
    match = _ARCGIS_SERVICE_RE.match(path)
    if not match:
        return None
    parts = urllib.parse.urlsplit(base)
    url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, match.group("url"), parts.query, ""))
    kind = match.group("type").lower()
    crs = _arcgis_crs(payload)
    if match.group("layer") is not None:
        layer_url = with_path(url, f"/{match.group('layer')}")
        vector = str(payload.get("type") or "") in ("Feature Layer", "Table") or bool(payload.get("geometryType"))
        out = {"source_family": "arcgis_layer", "service": "ArcGIS REST", "final_url": final_url,
               "service_url": layer_url, "name": _short(payload.get("name") or ""),
               "type": payload.get("type"), **({"crs": crs} if crs else {})}
        if payload.get("geometryType"):
            out["geometry_type"] = str(payload["geometryType"]).replace("esriGeometry", "").lower()


        if isinstance(payload.get("maxRecordCount"), int) and payload["maxRecordCount"] > 0:
            out["page_size"] = payload["maxRecordCount"]

        time_info = payload.get("timeInfo") if isinstance(payload.get("timeInfo"), dict) else {}
        if time_info.get("startTimeField"):
            out["time_field"] = str(time_info["startTimeField"])
            if time_info.get("endTimeField"):
                out["time_end_field"] = str(time_info["endTimeField"])
            span = time_info.get("timeExtent")
            if isinstance(span, list) and len(span) == 2 and all(isinstance(v, (int, float)) for v in span):
                out["time_extent"] = [datetime.datetime.fromtimestamp(v / 1000, datetime.timezone.utc)
                                      .strftime("%Y-%m-%d") for v in span]
        out["is_vector"] = vector
        if vector:
            out["message"] = "An ArcGIS feature layer."
            out["load_note"] = coded_fact(hint="arcgis_feature_layer_load")
        else:
            out["parent_service_url"] = url
            out["message"] = "Not a feature layer."
            out["load_note"] = coded_fact(hint="arcgis_not_feature_layer")
        return out
    if kind == "imageserver":
        out = {"source_family": "arcgis_imageserver", "service": "ArcGIS REST", "final_url": final_url,
               "service_url": url, "name": _short(payload.get("name") or ""), **({"crs": crs} if crs else {}),
               "band_count": payload.get("bandCount"), "pixel_type": payload.get("pixelType"),
               "message": "An ArcGIS image service.", "load_note": coded_fact(hint="arcgis_image_service_load")}
        if payload.get("pixelSizeX"):
            out["pixel_size"] = payload.get("pixelSizeX")
        return out
    queryable = kind == "featureserver" or "query" in str(payload.get("capabilities") or "").lower()
    entries, names = [], []
    for layer in list(payload.get("layers") or []) + list(payload.get("tables") or []):
        if not isinstance(layer, dict) or layer.get("subLayerIds"):
            continue
        if str(layer.get("type") or "Feature Layer") not in ("Feature Layer", "Table"):
            continue
        names.append(str(layer.get("name")))
        if len(entries) < MAX_LAYERS:
            entry = {"name": _short(layer.get("name") or ""), "id": layer.get("id")}
            if layer.get("geometryType"):
                entry["geometry_type"] = str(layer["geometryType"]).replace("esriGeometry", "").lower()
            entries.append(entry)
    family = "arcgis_featureserver" if kind == "featureserver" else "arcgis_mapserver"
    out = {"source_family": family, "service": "ArcGIS REST", "final_url": final_url, "service_url": url,
           "queryable": queryable,
           **({"title": _short(payload.get("mapName") or payload.get("serviceDescription") or "")}
              if payload.get("mapName") else {}),
           **({"crs": crs} if crs else {}), "layer_count": len(names), "layers": entries}
    out["message"] = "ArcGIS REST service." + ("" if queryable else " This service does not allow queries.")
    out["load_note"] = (coded_fact(hint="arcgis_service_calls", variant="mapserver") if kind == "mapserver"
                        else coded_fact(hint="arcgis_service_calls"))
    if not queryable:
        out["query_note"] = coded_fact(hint="arcgis_not_queryable")
    return out


def _links(payload: dict) -> list[dict]:
    links = payload.get("links")
    return [link for link in (links if isinstance(links, list) else []) if isinstance(link, dict) and link.get("href")]


def _rel(link: dict) -> str:
    return str(link.get("rel") or "").rsplit("/", 1)[-1]


def _tile_template(href: str, matrix_set: str) -> str:
    return (href.replace("{tileMatrixSetId}", matrix_set).replace("{tileMatrix}", "{z}")
            .replace("{tileRow}", "{y}").replace("{tileCol}", "{x}"))


def _tilesets(final_url: str, payload: dict) -> dict:
    parent_items = [link["href"] for link in _links(payload) if _rel(link) == "item"]
    sets = payload.get("tilesets") if isinstance(payload.get("tilesets"), list) else [payload]
    entries = []
    for tileset in sets:
        if not isinstance(tileset, dict):
            continue
        matrix_set = str(tileset.get("tileMatrixSetId") or tileset.get("tileMatrixSetURI") or "").rstrip("/")
        matrix_set = matrix_set.rsplit("/", 1)[-1]
        data_type = str(tileset.get("dataType") or "")
        entry = {"name": matrix_set or "tileset",
                 **({"title": _short(tileset["title"])} if tileset.get("title") else {}),
                 "data_type": data_type}
        items = [link["href"] for link in _links(tileset) if _rel(link) == "item"] or parent_items
        own = next((link["href"] for link in _links(tileset) if _rel(link) == "self"), "")
        if matrix_set == "WebMercatorQuad" and items:
            entry["tile_template"] = _tile_template(items[0], matrix_set)
        elif matrix_set == "WebMercatorQuad" and own:
            entry["self_url"] = own
        else:
            entry["note"] = coded_fact(hint="tileset_not_web_mercator", matrix_set=matrix_set or "tileset")
        entries.append(entry)
    return {"source_family": "ogc_api_tilesets", "service": "OGC API - Tiles", "final_url": final_url,
            "layer_count": len(entries), "layers": entries[:MAX_LAYERS],
            "message": "OGC API tilesets.", "load_note": coded_fact(hint="ogc_api_tilesets_load")}


def _collections(final_url: str, payload: dict) -> dict:
    base = service_base(final_url)
    access = urllib.parse.urlsplit(base).query
    path_base = base.split("?", 1)[0].rstrip("/")
    root = path_base[: -len("/collections")] if path_base.endswith("/collections") else path_base
    root = root + (f"?{access}" if access else "")
    entries, names, kinds = [], [], set()
    for collection in payload.get("collections") or []:
        if not isinstance(collection, dict):
            continue
        identifier = str(collection.get("id") or collection.get("name") or "")
        if not identifier:
            continue
        names.append((identifier, str(collection.get("title") or "")))
        links = _links(collection)
        rels = {_rel(link) for link in links}
        item_type = str(collection.get("itemType") or "").lower()
        items_url = with_path(root, f"/collections/{urllib.parse.quote(identifier)}/items")
        tilesets = next((link["href"] for link in links if _rel(link) in _REL_TILESETS), "")
        if "items" in rels and item_type == "record":
            kind = "records"
        elif "items" in rels:
            kind = "features"
        elif tilesets:
            kind = "tiles"
        elif "coverage" in rels:
            kind = "coverage"
        elif "map" in rels:
            kind = "map"
        else:
            kind = "other"
        kinds.add(kind)
        if len(entries) < MAX_LAYERS:
            entry = {"name": identifier, **({"title": _short(collection["title"])} if collection.get("title") else {}),
                     "kind": kind}
            if kind in ("records", "features"):
                entry["items_url"] = items_url
            if tilesets:
                entry["tilesets_url"] = service_base(tilesets)
            entries.append(entry)
    out = {"source_family": "ogc_api_collections", "service": "OGC API", "final_url": final_url,
           "service_url": root, "layer_count": len(names), "layers": entries}
    others = [f"{name}: {_short(title, _OTHER_TITLE_CHARS)}" if title else name
              for name, title in names[len(entries):]]
    if others:
        out["other_layers"] = others[:MAX_OTHER_NAMES]
    out["message"] = ("OGC API collections."
                      + (" Coverage and map collections have no loader here." if kinds & {"coverage", "map"}
                         else ""))
    out["load_note"] = coded_fact(hint="ogc_api_collections_load")
    return out


def is_stac_collections(payload: dict) -> bool:
    if "stac_version" in payload:
        return True
    collections = payload.get("collections")
    return any(isinstance(c, dict) and ("stac_version" in c or c.get("type") == "Collection")
               for c in (collections if isinstance(collections, list) else []))


def json_service(final_url: str, payload) -> dict | None:





    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("error"), dict) and "currentVersion" not in payload:
        error = payload["error"]
        if "code" in error and "message" in error and _ARCGIS_RE.search(urllib.parse.urlsplit(final_url).path):
            return {"source_family": "arcgis_error", "final_url": final_url,
                    "status": error.get("code"), "exception": _short(error.get("message") or "", 240),
                    "message": "The ArcGIS service refused.", "refusal_note": coded_fact(hint="arcgis_token_protected")}
    arcgis = _arcgis(final_url, payload)
    if arcgis is not None:
        return arcgis
    if isinstance(payload.get("tilesets"), list) or (
            (payload.get("tileMatrixSetURI") or payload.get("tileMatrixSetId")) and payload.get("links")):
        return _tilesets(final_url, payload)
    if isinstance(payload.get("collections"), list) and not is_stac_collections(payload):
        return _collections(final_url, payload)
    if "collections" not in payload and "stac_version" not in payload:
        data = next((link["href"] for link in _links(payload) if _rel(link) == "data"), "")
        if data:
            return {"follow": _with_query(service_base(data), {"f": "json"})}
    return None


