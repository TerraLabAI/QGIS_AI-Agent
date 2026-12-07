# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




























from __future__ import annotations

import contextlib
import urllib.parse

from . import data_date, security_urls, tuning
from .logger import log_warning
from .numbers import as_int



_SHELF_CAP_MIN, _SHELF_CAP_MAX = 3, 24
_MAX_BASEMAPS = 40
_MAX_MIRRORS = 8


_MAX_SOURCE_LICENCES = 20000

_basemaps: list = []
_mirrors: list = []
_shelves: dict = {}
_source_licences: list = []


def _looks_like_xyz(url: str) -> bool:
    return "{z}" in url and "{x}" in url and "{y}" in url


def _fetchable(url: str) -> bool:







    try:
        scheme = urllib.parse.urlsplit(url).scheme.lower()
    except ValueError:
        return False
    if scheme not in ("http", "https"):
        return False
    return not security_urls.is_local_url(url, resolve=False) and not security_urls.is_private_url(url, resolve=False)


def _clean_basemap(row) -> dict | None:
    if not isinstance(row, dict):
        return None
    key = str(row.get("id") or "").strip().lower()
    url = str(row.get("url") or "").strip()
    kind = str(row.get("kind") or "xyz").strip().lower()
    if not key or kind not in ("xyz", "vectortile") or not _fetchable(url):
        return None



    if kind == "xyz" and not _looks_like_xyz(url):
        return None
    zoom = as_int(row.get("max_zoom") or 19, 19)
    clean = {
        "id": key,
        "name": str(row.get("name") or key),
        "url": url,
        "attribution": str(row.get("attribution") or ""),
        "max_zoom": max(1, min(zoom, 24)),
    }
    if kind == "vectortile":
        style = str(row.get("style") or "").strip()
        clean["kind"] = kind
        clean["style"] = style if style and _fetchable(style) else ""
    fallback = str(row.get("fallback") or "").strip().lower()
    if fallback and fallback != key:
        clean["fallback"] = fallback
    return clean


def set_basemaps(rows, authoritative: bool = False) -> None:







    global _basemaps
    cleaned = []
    seen = set()
    for row in rows[:_MAX_BASEMAPS] if isinstance(rows, list) else []:
        clean = _clean_basemap(row)
        if clean is not None and clean["id"] not in seen:
            seen.add(clean["id"])
            cleaned.append(clean)
    if not cleaned and authoritative:

        _basemaps = []
        with contextlib.suppress(Exception):
            from .settings import Settings

            Settings().known_basemaps = []
        return
    if not cleaned or cleaned == _basemaps:
        return
    _basemaps = cleaned

    with contextlib.suppress(Exception):
        from .settings import Settings

        Settings().known_basemaps = cleaned


def basemaps() -> dict:

    global _basemaps
    if not _basemaps:
        try:
            from .settings import Settings

            _basemaps = [c for c in (_clean_basemap(r) for r in Settings().known_basemaps) if c]
        except Exception:  # noqa: BLE001
            _basemaps = []
    return {row["id"]: dict(row) for row in _basemaps}


def _mirror_allowed(url: str) -> bool:











    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or not parts.hostname or not _fetchable(url):
        return False
    return tuning.host_policy(parts.hostname) is not None


def _mirror_dedup_key(url: str) -> str:



    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return url.strip()
    path = parts.path.rstrip("/")
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, parts.query, parts.fragment)
    )





_dropped_said: set = set()


def _log_dropped_mirror(url) -> None:

    try:
        host = urllib.parse.urlsplit(str(url or "").strip()).hostname
    except ValueError:
        host = None
    host = (host or str(url or "").strip() or "?").lower()
    if host in _dropped_said:
        return
    _dropped_said.add(host)
    log_warning(
        f"Overpass mirror {host} served by the backend is not used: the policy document "
        "states no rate for that host. "
        "Add a `hosts` row for it beside the mirror list."
    )


def set_overpass_mirrors(urls) -> None:











    global _mirrors
    kept = []
    seen = set()
    for url in urls[:_MAX_MIRRORS] if isinstance(urls, list) else []:
        if not isinstance(url, str) or not _mirror_allowed(url):
            _log_dropped_mirror(url)
            continue
        clean = url.strip()
        key = _mirror_dedup_key(clean)
        if key in seen:
            continue
        seen.add(key)
        kept.append(clean)
    _mirrors = kept


def overpass_mirrors() -> list:

    return list(_mirrors)


def set_connector_shelves(payload) -> None:
    global _shelves
    if not isinstance(payload, dict):
        return
    out: dict = {}
    cap = as_int(payload.get("cap"), 0)
    if cap:
        out["cap"] = max(_SHELF_CAP_MIN, min(cap, _SHELF_CAP_MAX))
    order = payload.get("order")
    if isinstance(order, list):
        out["order"] = [str(k) for k in order if isinstance(k, str) and k]
    _shelves = out


_MAX_TOOL_LINES = 200
_MAX_TOOL_LINE_CHARS = 160
_tool_lines: dict = {}


def set_tool_lines(payload) -> None:

    global _tool_lines
    if not isinstance(payload, dict):
        return
    kept: dict = {}
    for name, text in list(payload.items())[:_MAX_TOOL_LINES]:
        if isinstance(name, str) and name and isinstance(text, str) and text.strip():
            kept[name] = text.strip()[:_MAX_TOOL_LINE_CHARS]
    _tool_lines = kept


def tool_line(name: str) -> str:

    return _tool_lines.get(name, "")


def shelf_order() -> list:

    return list(_shelves.get("order") or [])


def _row_extras(row: dict) -> dict:







    def _address(key: str) -> str:
        value = str(row.get(key) or "").strip()
        return value if value.startswith(("https://", "http://")) and len(value) <= 500 else ""


    return {"title": str(row.get("title") or "").strip()[:200],
            "provider": str(row.get("provider") or "").strip()[:80],
            "data_date": data_date.clean(row.get("data_date")),
            "page_url": _address("page_url"), "date_note": str(row.get("date_note") or "").strip()[:120],
            "licence_url": _address("licence_url")}


def set_source_licences(rows) -> None:





    global _source_licences
    if not isinstance(rows, list):
        return
    cleaned = []
    for row in rows[:_MAX_SOURCE_LICENCES]:
        if not isinstance(row, dict):
            continue
        prefix = str(row.get("prefix") or "").strip()
        if prefix.startswith(("http://", "https://")):


            if len(prefix) < 10:
                continue
        elif not any(prefix.startswith(kind) and len(prefix) > len(kind) for kind in ("stac:", "overture:")):


            continue
        layer = str(row.get("layer") or "").strip()
        licence = str(row.get("licence") or "").strip()[:300]
        attribution = str(row.get("attribution") or "").strip()[:500]
        extras = _row_extras(row)
        if not licence and not attribution and not any(extras.values()):
            continue
        cleaned.append({"prefix": prefix, "layer": layer, "licence": licence, "attribution": attribution,
                        **extras})



    _source_licences = cleaned












_MAX_ROSTER_ROWS = 12
_roster: list = []


def _clean_roster_row(row) -> dict | None:
    if not isinstance(row, dict):
        return None
    product_id = str(row.get("product_id") or "").strip().lower()
    url = str(row.get("url") or "").strip()
    if not product_id or not _fetchable(url):
        return None
    tutorial_url = str(row.get("tutorial_url") or "").strip()
    thumbnail_url = str(row.get("thumbnail_url") or "").strip()
    return {
        "product_id": product_id,
        "name": str(row.get("name") or "").strip() or product_id,
        "label": str(row.get("label") or "").strip(),
        "url": url,
        "tutorial_url": tutorial_url if tutorial_url and _fetchable(tutorial_url) else "",
        "thumbnail_url": thumbnail_url if thumbnail_url and _fetchable(thumbnail_url) else "",
    }


def set_plugin_roster(rows) -> None:

    global _roster
    cleaned = []
    seen = set()
    for row in rows[:_MAX_ROSTER_ROWS] if isinstance(rows, list) else []:
        clean = _clean_roster_row(row)
        if clean is not None and clean["product_id"] not in seen:
            seen.add(clean["product_id"])
            cleaned.append(clean)
    if cleaned:
        _roster = cleaned


def plugin_roster() -> dict:

    return {row["product_id"]: dict(row) for row in _roster}


_MAX_CAPABILITIES = 40
_capabilities: list = []


def _clean_capability(row) -> dict | None:

    if not isinstance(row, dict):
        return None

    def text(key: str, cap: int) -> str:
        return str(row.get(key) or "").strip()[:cap]

    def items(key: str):
        value = row.get(key)
        return value if isinstance(value, list) else []

    includes = []
    for part in items("includes"):
        if isinstance(part, dict) and str(part.get("name") or "").strip():
            includes.append({"glyph": str(part.get("glyph") or "")[:40], "name": str(part["name"]).strip()[:60]})
    out = {"id": text("id", 64), "name": text("name", 60), "line": text("line", 120), "about": text("about", 600),
           "glyph": text("glyph", 40), "mark": text("mark", 24), "tone": text("tone", 24), "includes": includes[:24],
           "examples": [str(e)[:64] for e in items("examples") if isinstance(e, str) and e][:4],
           "tools": [str(t)[:64] for t in items("tools") if isinstance(t, str) and t][:8]}
    return out if out["id"] and out["name"] else None


def set_capabilities(rows) -> None:

    global _capabilities
    if isinstance(rows, list):
        _capabilities = [row for row in map(_clean_capability, rows[:_MAX_CAPABILITIES]) if row]


def capabilities() -> list:
    return [dict(row, examples=list(row["examples"]), tools=list(row["tools"]),
                 includes=[dict(p) for p in row["includes"]])
            for row in _capabilities]


def theme_licence(key: str) -> dict | None:






    for row in _source_licences:
        if row["prefix"] == key:
            return _answer(row)
    return None


def source_licence(url: str, layer: str = "") -> dict | None:

    url = str(url or "").strip()
    if url.startswith("/vsicurl/"):
        url = url[len("/vsicurl/"):]
    if not url:
        return None
    names = {part.strip().lower() for part in str(layer or "").split(",") if part.strip()}
    best = None
    best_key = (-1, -1)
    for row in _source_licences:
        prefix = row["prefix"]
        if not url.startswith(prefix):
            continue
        row_layer = row["layer"].strip().lower()
        if row_layer and row_layer not in names:
            continue


        key = (1 if row_layer else 0, len(prefix))
        if key > best_key:
            best_key, best = key, row
    if best is None:
        return None
    return _answer(best)


def names_host(host: str) -> bool:

    host = str(host or "").strip().lower()
    for row in _source_licences:
        prefix = row["prefix"]
        if prefix.startswith(("http://", "https://")) and urllib.parse.urlsplit(prefix).hostname == host:
            return True
    return False


def _answer(row: dict) -> dict:

    return {"licence": row["licence"], "attribution": row["attribution"], "title": row.get("title", ""),
            "provider": row.get("provider", ""), "data_date": row.get("data_date", ""),
            "page_url": row.get("page_url", ""),
            "date_note": row.get("date_note", ""),
            "licence_url": row.get("licence_url", "")}


def apply_session(session: dict) -> None:








    if not isinstance(session, dict):
        return
    rows = session.get("basemaps")
    reset = session.get("basemaps_reset") is True
    if isinstance(rows, list) and (rows or reset):
        set_basemaps(rows, authoritative=reset)
    mirrors = session.get("overpass_mirrors")
    if isinstance(mirrors, list) and mirrors:
        set_overpass_mirrors(mirrors)
    shelves = session.get("connector_shelves")
    if isinstance(shelves, dict) and shelves:
        set_connector_shelves(shelves)
    lines = session.get("tool_lines")
    if isinstance(lines, dict) and lines:
        set_tool_lines(lines)
    licences = session.get("source_licences")
    if isinstance(licences, list):
        set_source_licences(licences)
    rows = session.get("capabilities")
    if isinstance(rows, list) and rows:
        set_capabilities(rows)
    roster = session.get("plugin_roster")
    if isinstance(roster, list) and roster:
        set_plugin_roster(roster)

    from . import source_rows

    source_rows.apply_session(session)
