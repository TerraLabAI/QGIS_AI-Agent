# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET  # nosec B405

from ..core import links, net, source_rules, tuning
from ..core.numbers import as_int
from ..core.tool_registry import coded_fact, tool_error
from . import ogc_inspect
from .data_common import (
    _CACHE_CATALOG_S,
    _PORTAL_TIMEOUT,
    _http_get,
    _open_data_portals,
)


def _kind_by_ext() -> dict:


    return source_rules.table("files", "kind_by_ext", {})


def _portal_table(name: str, empty):




    portals = (tuning.service_doc("provider_rules") or {}).get("portals")
    found = portals.get(name) if isinstance(portals, dict) else None
    return found if isinstance(found, type(empty)) else empty


def _downloads_as_vector(entry: dict) -> bool:


    if entry.get("folder") or entry.get("service"):
        return False
    ext = links.extension(entry.get("name") or "") or links.extension(entry["url"])
    return ext in links.data_extensions() and ext not in _kind_by_ext()


def _link_file_call(entry: dict) -> dict:

    if entry.get("folder"):
        return {"tool": "inspect_data_source", "args": {"url": entry["url"]}}
    name = os.path.splitext(entry.get("name") or "")[0] or "dataset"
    if entry.get("service") and entry["url"].split("?", 1)[0].rstrip("/").endswith("/VectorTileServer"):

        base = entry["url"].split("?", 1)[0].rstrip("/")
        return {"tool": "add_data", "args": {"source": f"{base}/tile/{{z}}/{{y}}/{{x}}.pbf", "kind": "vectortile",
                                             "style": f"{base}/resources/styles/root.json", "name": name}}
    if entry.get("service"):
        return {"tool": "add_arcgis_rest_layer", "args": {"url": entry["url"], "name": name}}
    if _downloads_as_vector(entry):
        return {"tool": "add_vector_from_url", "args": {"url": entry["url"], "layer_name": name}}
    ext = links.extension(entry.get("name") or "") or links.extension(entry["url"])
    if ext in _kind_by_ext():
        return {"tool": "add_data", "args": {"source": entry["url"], "name": name, "kind": _kind_by_ext()[ext]}}
    return {"tool": "fetch_text", "args": {"url": entry["url"]}}


_DEFAULT_FORMAT_PREFERENCE = "geojson"



_PORTAL_RESULT_CAP = 15
_SOCRATA_GEOMETRY_TYPES = ("point", "multipoint", "line", "multiline", "polygon", "multipolygon", "location")


def _portal_by_name(value) -> dict | None:







    wanted = re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
    if not wanted:
        return None
    for key, portal in _open_data_portals().items():
        for spelling in (key, portal.get("name", "")):
            if re.sub(r"[^a-z0-9]+", "", str(spelling).lower()) == wanted:
                return portal
    return None


def _normalise_format_preference(value) -> str:













    text = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()
    if not text:
        return _DEFAULT_FORMAT_PREFERENCE
    first, position = _DEFAULT_FORMAT_PREFERENCE, len(text)
    for word, fmt in source_rules.table("portals", "format_words", {}).items():
        found = re.search(rf"\b{word}\b", text)
        if found and found.start() < position:
            first, position = fmt, found.start()
    return first


def _search_open_data(args: dict) -> dict:
    query = args["query"]
    portal_id = args.get("portal")
    portal_url = args.get("portal_url")
    if not portal_url and str(portal_id or "").lower().startswith(("https://", "http://")):

        portal_id, portal_url = None, str(portal_id)
    portal_type = args.get("portal_type", "opendatasoft")
    format_pref = _normalise_format_preference(args.get("format_preference"))




    cap = as_int(args.get("limit") or _PORTAL_RESULT_CAP, _PORTAL_RESULT_CAP)
    cap = max(1, min(cap, _PORTAL_RESULT_CAP))

    if portal_url:
        custom_portal = _build_custom_portal(portal_url, portal_type)
        if custom_portal is None:
            return tool_error(f"Unsupported portal_type '{portal_type}' for custom portal_url", "INVALID_ARGS")
        portals_to_search = [custom_portal]
    elif portal_id:
        portal = _portal_by_name(portal_id)
        if not portal:
            named = ", ".join(f"{key} ({p['name']})" for key, p in _open_data_portals().items())



            return tool_error(f"Unknown portal '{portal_id}'. Available: {named}", "INVALID_ARGS")
        portals_to_search = [portal]
    else:
        portals_to_search = list(_open_data_portals().values())

    all_results = []
    errors = []

    def _ask_portal(portal: dict, text: str) -> list:
        if portal["api_type"] == "opendatasoft":
            text = _ods_where(text)
        url = portal["search_url"].format(query=urllib.parse.quote(text))
        budget = tuning.limit("net", "portal_timeout_s", _PORTAL_TIMEOUT)
        parsed = json.loads(_http_get(url, timeout=budget, cache_ttl=_CACHE_CATALOG_S))
        if not isinstance(parsed, dict):
            raise ValueError("the answer is not a JSON object")
        if portal["api_type"] == "opendatasoft":
            return _parse_opendatasoft_results(parsed, portal["base_url"], format_pref)
        if portal["api_type"] == "ckan":
            return _parse_ckan_results(parsed, format_pref)
        if portal["api_type"] == "socrata":
            return _parse_socrata_results(parsed)
        return []

    def _query_portal(portal: dict) -> tuple[list, str | None]:
        try:
            results = _ask_portal(portal, query)
            for r in results:
                r["portal"] = portal["name"]
            return results, None
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
            return [], f"{portal['name']}: {e}"
        except Exception as e:  # noqa: BLE001
            return [], f"{portal['name']}: unexpected answer ({type(e).__name__}: {e})"

    if len(portals_to_search) == 1:
        results, error = _query_portal(portals_to_search[0])
        all_results.extend(results)
        if error:
            errors.append(error)
    else:


        cancel = net.current_cancel_check()

        def _query_portal_in_pool(portal: dict) -> tuple[list, str | None]:
            net.set_cancel_check(cancel)
            try:
                return _query_portal(portal)
            finally:
                net.set_cancel_check(None)

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(portals_to_search)) as pool:
            for results, error in pool.map(_query_portal_in_pool, portals_to_search):
                all_results.extend(results)
                if error:
                    errors.append(error)

    response = {
        "results": all_results[:cap],
        "count": len(all_results),
        "portals_searched": len(portals_to_search) - len(errors),
        "search_note": coded_fact(hint="open_data_search_hint"),
    }
    if errors:
        response["errors"] = errors
    return response


def _portal_text(value, limit: int = 200) -> str:







    if isinstance(value, dict):
        for key in ("en", "fr", "value", "text"):
            if isinstance(value.get(key), str):
                value = value[key]
                break
        else:
            value = next((v for v in value.values() if isinstance(v, str)), "")
    elif isinstance(value, (list, tuple)):
        value = next((v for v in value if isinstance(v, str)), "")
    return str(value or "")[:limit]


def _obj(value) -> dict:
    return value if isinstance(value, dict) else {}


def _first_datasets(value) -> list:


    if not isinstance(value, list):
        return []
    return [item for item in value[:10] if isinstance(item, dict)]


def _format_of(resource: dict) -> str:
    fmt = resource.get("format")
    return fmt.lower() if isinstance(fmt, str) else ""


def _parse_opendatasoft_results(data: dict, base_url: str, format_pref: str) -> list:
    data = _obj(data)
    results = []
    fmt_ext = "geojson" if format_pref in ("geojson", "any") else format_pref

    for ds in _first_datasets(data.get("results", [])):
        dataset_id = ds.get("dataset_id", "")
        metas = _obj(_obj(ds.get("metas", {})).get("default", {}))
        title = _portal_text(metas.get("title"), 300) or dataset_id
        description = _portal_text(metas.get("description"))
        download_url = f"{base_url}/api/explore/v2.1/catalog/datasets/{dataset_id}/exports/{fmt_ext}"
        result = _build_catalog_result(title, description, download_url, fmt_ext, "opendatasoft")
        result["dataset_id"] = dataset_id
        records = metas.get("records_count")
        if isinstance(records, int):
            result["records"] = records




        licence = _portal_text(metas.get("license"), 150)
        if licence:
            result["license"] = licence
        attribution = _portal_text(metas.get("attributions"), 200)
        if attribution:
            result["attribution"] = attribution






        result["area_filter"] = (
            "This URL is the whole dataset. For one area only, append "
            "?where=in_bbox(geo_shape, lat_min, lon_min, lat_max, lon_max) to it."
        )
        results.append(result)
    return results


def _parse_ckan_results(data: dict, format_pref: str) -> list:
    data = _obj(data)
    results = []
    datasets = _obj(data.get("result", {})).get("results", []) if "result" in data else data.get("results", [])
    if not isinstance(datasets, list):
        return results

    for ds in datasets[:10]:
        if not isinstance(ds, dict):
            continue
        title = _portal_text(ds.get("title"), 300)
        description = _portal_text(ds.get("notes") or ds.get("description"))
        resources = ds.get("resources") if isinstance(ds.get("resources"), list) else []
        resource = _pick_resource(resources, format_pref)
        if not resource:
            continue
        url = resource.get("url") or resource.get("download_url")
        fmt = _format_of(resource)
        if not url:
            continue
        result = _build_catalog_result(title, description, url, fmt, "ckan")
        licence = _portal_text(ds.get("license_title") or ds.get("license_id"), 150)
        if licence:
            result["license"] = licence
        results.append(result)
    return results


def _parse_socrata_results(data: dict) -> list:
    data = _obj(data)
    results = []
    for ds in _first_datasets(data.get("results", [])):
        resource = _obj(ds.get("resource", {}))
        metadata = _obj(ds.get("metadata", {}))
        domain = metadata.get("domain")
        dataset_id = resource.get("id")
        if not domain or not dataset_id:
            continue

        columns = resource.get("columns_datatype", [])
        datatypes = [str(value).lower() for value in columns] if isinstance(columns, (list, dict)) else []
        is_geospatial = any(any(geom in datatype for geom in _SOCRATA_GEOMETRY_TYPES) for datatype in datatypes)
        if not is_geospatial:
            continue

        title = _portal_text(resource.get("name"), 300) or dataset_id
        description = _portal_text(resource.get("description"))
        download_url = f"https://{domain}/resource/{dataset_id}.geojson?$limit=10000"
        result = _build_catalog_result(title, description, download_url, "geojson", "socrata")
        result["dataset_id"] = dataset_id
        result["landing_page"] = ds.get("link") or ds.get("permalink")
        results.append(result)
    return results


def _ods_where(text: str) -> str:




    words = [w.replace('"', "") for w in str(text or "").split()]
    words = [w for w in words if w]
    return " AND ".join(f'"{w}"' for w in words) or '""'


def _build_custom_portal(portal_url: str, portal_type: str) -> dict | None:
    base = portal_url.rstrip("/")
    if portal_type == "opendatasoft":
        search_url = f"{base}/api/explore/v2.1/catalog/datasets?where={{query}}&limit=10"
    elif portal_type == "ckan":
        search_url = f"{base}/api/3/action/package_search?q={{query}}&rows=10"
    elif portal_type == "socrata":
        if base.endswith("/api/catalog/v1"):
            search_url = f"{base}?q={{query}}&limit=10"
            base = base[: -len("/api/catalog/v1")]
        else:
            search_url = f"{base}/api/catalog/v1?q={{query}}&limit=10"
    else:
        return None
    return {
        "name": base,
        "api_type": portal_type,
        "base_url": base,
        "search_url": search_url,
    }


def _pick_resource(resources: list, format_pref: str) -> dict | None:
    preferred = None
    fallback = None
    for res in resources if isinstance(resources, list) else []:
        if not isinstance(res, dict):
            continue
        fmt = _format_of(res)
        if any(marker in fmt for marker in source_rules.table("portals", "skip_formats", [])):
            continue
        url = res.get("url") or res.get("download_url")
        if not url:
            continue
        if format_pref != "any" and format_pref in fmt:
            preferred = res
            break
        if fallback is None and any(marker in fmt for marker in source_rules.table("portals", "resource_formats", [])):
            fallback = res
    return preferred or fallback


def _build_catalog_result(title: str, description: str, url: str, fmt: str, source_family: str) -> dict:
    result = {
        "title": title,
        "description": description,
        "format": fmt,
        "source_family": source_family,
    }
    result.update(_build_import_strategy(url, title, fmt))
    return result


def _build_direct_import_result(url: str, title: str, source_family: str, fmt: str) -> dict:
    return {
        "source_family": source_family,
        "final_url": url,
        "format": fmt,
        "import_method": "add_vector_from_url",
        "import_arguments": {"url": url, "layer_name": os.path.splitext(title)[0] or title},
    }


def _build_import_strategy(url: str, title: str, fmt: str) -> dict:





    fmt_lower = (fmt or "").lower()
    if "wms" in fmt_lower or "wfs" in fmt_lower or ogc_inspect.ogc_request(url) is not None:
        return {
            "service_url": url,
            "import_method": "inspect_data_source",
            "import_arguments": {"url": url},
        }
    return {
        "download_url": url,
        "import_method": "add_vector_from_url",
        "import_arguments": {"url": url, "layer_name": title},
    }


_MAX_DISTRIBUTIONS = 10


def _entry_for(name: str, url: str, fmt: str = "", size=None) -> dict | None:

    url = links.resolve(url).url if url.startswith(("http://", "https://")) else ""
    if not url:
        return None
    entry = {"name": str(name or os.path.basename(urllib.parse.urlsplit(url).path) or "file")[:120], "url": url}
    ext = (links.extension(entry["name"]) or links.extension(url)
           or _portal_table("format_ext", {}).get(str(fmt or "").lower(), ""))
    if ext not in links.data_extensions():
        return None
    if not links.extension(entry["name"]):
        entry["name"] += ext
    if fmt:
        entry["format"] = str(fmt)[:40]
    if isinstance(size, int) and size > 0:
        entry["size_bytes"] = size
    entry["add"] = _link_file_call(entry)
    return entry


def _ranked(entries: list) -> list:
    seen, out = set(), []
    for entry in sorted((e for e in entries if e), key=links.rank):
        if entry["url"] not in seen:
            seen.add(entry["url"])
            out.append(entry)
    return out[:_MAX_DISTRIBUTIONS]


def _json_download_links(payload) -> list:

    record = payload[0] if isinstance(payload, list) and payload and isinstance(payload[0], dict) else payload
    if not isinstance(record, dict):
        return []
    return _ranked([_entry_for(key, value) for key, value in record.items()
                    if isinstance(value, str) and value.startswith(("http://", "https://"))])




_SCRIPT_TAG_RE = re.compile(r"<script[^<>]*>", re.IGNORECASE)
_JSONLD_TYPE_RE = re.compile(r"application/ld\+json", re.IGNORECASE)
_SCRIPT_END_RE = re.compile(r"</script>", re.IGNORECASE)
_LINK_TAG_RE = re.compile(r"<link\b[^<>]*>", re.IGNORECASE)
_ANCHOR_TAG_RE = re.compile(r"<a\b[^<>]*>", re.IGNORECASE)
_HREF_RE = re.compile(r"href\s*=\s*[\"']([^\"'#<>]+)[\"']", re.IGNORECASE)
_ANCHOR_END_RE = re.compile(r"</a>", re.IGNORECASE)
_ATTR_RE = re.compile(r"([a-zA-Z:-]+)\s*=\s*[\"']([^\"']*)[\"']")
_DATA_TYPES = ("application/geo+json", "application/vnd.geo+json", "application/json", "text/csv",
               "application/vnd.google-earth.kml+xml", "application/vnd.google-earth.kmz",
               "application/geopackage+sqlite3", "application/zip", "image/tiff", "application/x-shapefile")
_RDF_RE = re.compile(r"<dcat:(?:downloadURL|accessURL)[^<>]*rdf:resource=[\"']([^\"']+)[\"']", re.IGNORECASE)



def _spans(page: str, opener, closer, keep=None):






    position = 0
    while True:
        start = opener.search(page, position)
        if start is None:
            return
        if keep is not None and not keep(start.group(0)):
            position = start.end()
            continue
        end = closer.search(page, start.end())
        if end is None:
            return
        yield start, page[start.end():end.start()]
        position = end.end()


def _page_distributions(final_url: str, page: str) -> list:





    import html as _html

    page = page[:3_000_000]
    entries: list = []
    for _tag, block in _spans(page, _SCRIPT_TAG_RE, _SCRIPT_END_RE, _JSONLD_TYPE_RE.search):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else data.get("@graph") or [data] if isinstance(data, dict) else []
        for node in nodes:
            if not isinstance(node, dict) or "Dataset" not in str(node.get("@type")):
                continue
            distributions = node.get("distribution") or []
            for dist in distributions if isinstance(distributions, list) else [distributions]:
                if isinstance(dist, dict):
                    url = str(dist.get("contentUrl") or dist.get("url") or "")
                    fmt = str(dist.get("encodingFormat") or dist.get("fileFormat") or "")
                    short = fmt.rsplit("/", 1)[-1].replace("vnd.google-earth.", "").replace("+xml", "")
                    entries.append(_entry_for(str(dist.get("name") or ""), urllib.parse.urljoin(final_url, url),
                                              {"geo+json": "geojson", "vnd.geo+json": "geojson"}.get(short, short)))
    for url in _RDF_RE.findall(page):
        entries.append(_entry_for("", urllib.parse.urljoin(final_url, _html.unescape(url))))
    for tag in _LINK_TAG_RE.findall(page):
        attrs = {k.lower(): v for k, v in _ATTR_RE.findall(tag)}
        if "alternate" in attrs.get("rel", "").lower() and attrs.get("type", "").lower() in _DATA_TYPES \
                and not attrs.get("hreflang"):
            fmt = attrs["type"].lower().rsplit("/", 1)[-1]
            entries.append(_entry_for(attrs.get("title", ""), urllib.parse.urljoin(final_url, _html.unescape(
                attrs.get("href", ""))), {"geo+json": "geojson", "vnd.geo+json": "geojson"}.get(fmt, fmt)))
    for tag, text in _spans(page, _ANCHOR_TAG_RE, _ANCHOR_END_RE, _HREF_RE.search):
        url = urllib.parse.urljoin(final_url, _html.unescape(_HREF_RE.search(tag.group(0)).group(1).strip()))
        label = " ".join(re.sub(r"<[^<>]+>", " ", text).split())
        entries.append(_entry_for(label if links.extension(label) else "", url))
    return _ranked(entries)


def _inspect_json_payload(final_url: str, payload: dict) -> dict:
    if not isinstance(payload, dict):
        found = _json_download_links(payload)
        if found:
            return {"source_family": "json_api", "final_url": final_url, "layers": found,
                    "import_method": found[0]["add"]["tool"], "import_arguments": found[0]["add"]["args"],
                    "hint": "inspect_json_downloads"}
        return {"source_family": "json_api", "final_url": final_url, "message": "JSON source."}
    if payload.get("type") == "FeatureCollection":
        title = os.path.basename(urllib.parse.urlparse(final_url).path) or "dataset"
        return _build_direct_import_result(final_url, title, "geojson_feature_collection", "geojson")

    if "stac_version" in payload and payload.get("type") == "Feature":
        return {"source_family": "stac_item", "final_url": final_url, "stac_version": payload.get("stac_version"),
                "item_id": payload.get("id"), "collection": payload.get("collection"),
                "assets": sorted((payload.get("assets") or {}).keys())[:20],
                "hint": "inspect_stac_item"}
    if "stac_version" in payload and payload.get("type") == "Collection":
        items = next((link.get("href") for link in payload.get("links") or []
                      if isinstance(link, dict) and link.get("rel") == "items"), "") or final_url.rstrip("/") + "/items"
        return {"source_family": "stac_collection", "final_url": final_url, "collection": payload.get("id"),
                "title": payload.get("title"), "items_url": items,
                "hint": "inspect_stac_collection"}
    if "stac_version" in payload:
        return {
            "source_family": "stac_api",
            "final_url": final_url,
            "stac_version": payload.get("stac_version"),
            "collections": _extract_collection_ids(payload),
            "hint": "inspect_stac_api",
        }

    service = ogc_inspect.json_service(final_url, payload)
    if service is not None:
        return service

    if isinstance(payload.get("collections"), list):
        source_family = "stac_api" if ogc_inspect.is_stac_collections(payload) else "ogc_api"
        return {
            "source_family": source_family,
            "final_url": final_url,
            "collections": _extract_collection_ids(payload),
            "hint": "inspect_collection_api",
        }

    if isinstance(payload.get("result"), dict) and isinstance(payload["result"].get("results"), list):
        return {
            "source_family": "ckan_catalog",
            "final_url": final_url,
            "dataset_count": len(payload["result"].get("results", [])),
            "hint": "inspect_ckan_catalog",
        }

    if isinstance(payload.get("results"), list) and payload["results"]:
        first = payload["results"][0] if isinstance(payload["results"][0], dict) else {}
        if "dataset_id" in first:
            return {
                "source_family": "opendatasoft_catalog",
                "final_url": final_url,
                "dataset_count": len(payload["results"]),
                "hint": "inspect_ods_catalog",
            }
        if "resource" in first:
            return {
                "source_family": "socrata_catalog",
                "final_url": final_url,
                "dataset_count": len(payload["results"]),
                "hint": "inspect_socrata_catalog",
            }

    if isinstance(payload.get("data"), list):
        return {
            "source_family": "data_gouv_catalog",
            "final_url": final_url,
            "dataset_count": len(payload["data"]),
            "hint": "inspect_datagouv_catalog",
        }

    if isinstance(payload.get("tiles"), list) and "VectorTileServer" in final_url:
        base = final_url.split("?", 1)[0].rstrip("/")
        template = str(payload["tiles"][0])
        template = template if template.startswith("http") else f"{base}/{template}"
        styles = str(payload.get("defaultStyles") or "resources/styles")
        return {"source_family": "arcgis_vectortile", "final_url": final_url, "name": payload.get("name"),
                "tile_template": template, "style_url": f"{base}/{styles}/root.json",
                "hint": "inspect_arcgis_vt"}
    found = _json_download_links(payload)
    if found:
        out = {"source_family": "json_api", "final_url": final_url, "layers": found,
               "hint": "inspect_json_downloads"}
        out["import_method"] = found[0]["add"]["tool"]
        out["import_arguments"] = found[0]["add"]["args"]
        return out
    return {
        "source_family": "json_api",
        "final_url": final_url,
        "message": "JSON source detected, but no direct import strategy was inferred.",
    }


def _inspect_xml_payload(final_url: str, payload_text: str) -> dict:
    upper = payload_text.upper()
    if "<!ENTITY" in upper:
        return {
            "source_family": "xml",
            "final_url": final_url,
            "message": "XML that declares entities is not read.",
        }
    del upper


    payload_text = ogc_inspect.strip_doctype(payload_text)
    if len(payload_text) > _XML_TREE_CAP:
        streamed = _stream_capabilities(final_url, payload_text)
        if streamed is not None:
            return streamed
        return {
            "source_family": "xml",
            "final_url": final_url,
            "message": "XML payload too large to parse safely (>5MB).",
        }
    try:
        root = ET.fromstring(payload_text)  # nosec B314
    except ET.ParseError:
        return {
            "source_family": "xml",
            "final_url": final_url,
            "message": "XML source detected, but it could not be parsed safely.",
        }

    root_name = root.tag.split("}", 1)[-1].lower()
    if root_name == "featurecollection":
        return _wfs_hits_result(final_url, root.attrib)

    service = ogc_inspect.xml_capabilities(final_url, root, payload_text)
    if service is not None:
        return service
    listing = _inspect_object_listing(final_url, root, root_name)
    if listing is not None:
        return listing
    return {
        "source_family": "xml",
        "final_url": final_url,
        "root_element": root_name,
        "message": ("XML source detected, but it is neither a service description (WMS, WMTS, WCS, WFS) nor a "
                    "bucket listing."),
    }







_XML_TREE_CAP = 5_000_000
_STREAM_CHUNK = 1 << 20


def _stream_capabilities(final_url: str, payload_text: str) -> dict | None:





    parser = ET.XMLPullParser(("start", "end"))
    root_name = ""
    path: list[str] = []

    open_items: list[list[str]] = []
    names: list[list[str]] = []
    seen: set[str] = set()
    wanted = ogc_inspect.MAX_LAYERS + ogc_inspect.MAX_OTHER_NAMES
    whole = True
    try:
        for start in range(0, len(payload_text), _STREAM_CHUNK):
            parser.feed(payload_text[start:start + _STREAM_CHUNK])
            for event, element in parser.read_events():
                tag = element.tag.split("}", 1)[-1]
                if event == "start":
                    root_name = root_name or tag.lower()
                    if root_name not in ("wms_capabilities", "wmt_ms_capabilities", "wfs_capabilities"):
                        return None
                    path.append(tag)
                    if tag in _STREAM_ITEMS:
                        open_items.append(["", ""])
                    continue
                path.pop()
                if tag in _STREAM_ITEMS:
                    open_items.pop()
                elif open_items and path and path[-1] in _STREAM_ITEMS and tag in ("Name", "Title"):
                    item, text = open_items[-1], (element.text or "").strip()
                    if tag == "Title":
                        item[1] = text
                    elif text and text not in seen:
                        item[0] = text
                        seen.add(text)
                        names.append(item)
                element.clear()
            if len(names) >= wanted:
                whole = False
                break
    except ET.ParseError:
        if not names:
            return None
        whole = False
    family = "wfs_capabilities" if root_name == "wfs_capabilities" else "wms_capabilities"
    count = len(names) if whole else len(_STREAM_COUNT_RE.findall(payload_text))
    return ogc_inspect.names_listing(family, final_url, [tuple(item) for item in names[:wanted]], count)



_STREAM_ITEMS = frozenset({"FeatureType", "Layer"})

_STREAM_COUNT_RE = re.compile(r"<(?:\w+:)?(?:FeatureType|Layer)[\s>]")


def _wfs_hits_result(final_url: str, attrib: dict) -> dict:





    matched = attrib.get("numberMatched") or attrib.get("numberOfFeatures")
    returned = attrib.get("numberReturned")
    out = {
        "source_family": "wfs_feature_count",
        "final_url": final_url,

        "service_url": ogc_inspect.service_base(final_url),
        "import_method": "add_wfs_layer",
        "import_arguments": {"url": ogc_inspect.service_base(final_url)},
    }
    if matched not in (None, "", "unknown"):
        out["feature_count"] = matched
        out["message"] = (f"The service reports {matched} features for this request; add_wfs_layer loads "
                          "them, and a bounding box keeps the download to the view.")
    else:
        out["message"] = ("A WFS feature collection, with no count in it. Repeat the request with "
                          "RESULTTYPE=hits to get one, or load it with add_wfs_layer.")
    if returned not in (None, ""):
        out["features_returned"] = returned
    return out







_LISTING_MAX_FOLDERS = 40
_LISTING_MAX_FILES = 40


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _child_text(element, name: str) -> str:
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def _inspect_object_listing(final_url: str, root, root_name: str) -> dict | None:









    if root_name == "listbucketresult":
        store = "s3"
        prefix = _child_text(root, "Prefix")
        token = _child_text(root, "NextContinuationToken") or _child_text(root, "NextMarker")
        folders = [_child_text(el, "Prefix") for el in root if _local(el.tag) == "CommonPrefixes"]
        files = [(_child_text(el, "Key"), _child_text(el, "Size"))
                 for el in root if _local(el.tag) == "Contents"]
        container = _child_text(root, "Name")
    elif root_name == "enumerationresults":
        store = "azure_blob"
        prefix = _child_text(root, "Prefix")
        token = _child_text(root, "NextMarker")
        blobs = next((el for el in root if _local(el.tag) == "Blobs"), None)
        folders = [_child_text(el, "Name") for el in (blobs or []) if _local(el.tag) == "BlobPrefix"]
        files = []
        for el in (blobs or []):
            if _local(el.tag) != "Blob":
                continue
            properties = next((c for c in el if _local(c.tag) == "Properties"), None)
            size = _child_text(properties, "Content-Length") if properties is not None else ""
            files.append((_child_text(el, "Name"), size))
        container = (root.get("ContainerName") or "").rsplit("/", 1)[-1]
    else:
        return None

    base = _strip_query_string(final_url).rstrip("/")
    listed = []
    for key, size in files[:_LISTING_MAX_FILES]:
        if not key:
            continue


        entry = {"key": key, "url": f"{base}/{urllib.parse.quote(key, safe='/~')}"}
        if size.isdigit():
            entry["size_bytes"] = int(size)
        kind = deduce_listing_kind(key)
        if kind:
            entry["kind"] = kind
        listed.append(entry)

    out = {
        "source_family": "object_listing",
        "final_url": final_url,
        "store": store,
        "folders": [f for f in folders[:_LISTING_MAX_FOLDERS] if f],
        "files": listed,
        "message": ("A bucket listing, not a dataset. Each folder is a prefix to list next, and a file whose "
                    "entry carries a kind loads with add_data using that url and kind."),
    }
    if container:
        out["container"] = container
    if prefix:
        out["prefix"] = prefix
    if len(folders) > _LISTING_MAX_FOLDERS or len(files) > _LISTING_MAX_FILES:
        out["listing_truncated"] = True
        out["message"] += (f" This page held {len(folders)} folders and {len(files)} keys and only the first "
                           "forty of each are above: narrow the prefix rather than reading this as the whole "
                           "list.")
    if token:
        out["next_page"] = token
        out["message"] += (" More entries exist: continuation-token=<next_page> on S3, or marker=<next_page> "
                           "on Azure, reaches them.")
    return out


def deduce_listing_kind(key: str) -> str:

    from .layer_io_tools import point_cloud_provider
    lower = key.lower()
    if point_cloud_provider(lower):
        return "pointcloud"
    if lower.endswith(".pmtiles"):
        return "pmtiles"
    if lower.endswith((".tif", ".tiff")):
        return "cog"
    if lower.endswith((".fgb", ".parquet", ".geoparquet", ".gpkg", ".geojson", ".shp", ".zip")):
        return "vector"
    if lower.endswith("ept.json"):
        return "pointcloud"
    return ""


def _extract_collection_ids(payload: dict) -> list[str]:
    collections = payload.get("collections", [])
    ids = []
    if not isinstance(collections, list):
        return ids
    for collection in collections[:20]:
        if not isinstance(collection, dict):
            continue
        identifier = collection.get("id") or collection.get("name")
        if identifier:
            ids.append(str(identifier))
    return ids


def _strip_query_string(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
