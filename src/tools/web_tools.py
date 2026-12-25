# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import base64
import binascii
import bisect
import json
import posixpath
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import accounts, http_headers, limits, links, net, source_rules
from ..core.background import run_on_main_thread
from ..core.numbers import as_finite
from ..core.qt_compat import field_type
from ..core.security_urls import is_local_url, local_url_refusal
from ..core.serialization import CodedText
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from . import volume_guard
from .data_inspect import expand_link, http_refusal

_TIMEOUT_S = 30
_MAX_BYTES = 25 * 1024 * 1024

_TOTAL_TIMEOUT_S = 90

_CACHE_S = 300



_MAX_RECORDS = limits.MAX_FEATURES_PER_CALL
_MAX_FIELDS = 30
_DEFAULT_MAX_CHARS = 6000


_MAX_CHARS_CAP = 40000
_BINARY_DATA_TYPES = ("application/zip", "application/x-zip", "image/tiff", "application/geopackage",
                      "application/vnd.sqlite3", "application/x-sqlite3", "application/vnd.google-earth.kmz",
                      "application/flatgeobuf", "application/vnd.apache.parquet", "application/x-parquet",
                      "application/geo+json", "application/vnd.geo+json", "application/octet-stream",
                      "application/vnd.pmtiles", "application/vnd.openxmlformats-officedocument")
_ACCEPT = "application/json, application/geo+json;q=0.9, */*;q=0.5"


def register_web_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="fetch_json",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read data from a web page"),
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "path": {"type": "string"},
                "max_chars": {"type": "integer", "minimum": 200},
            },
            "required": ["url"],
        },
        handler=_fetch_json,
        background=True,
    ))

    registry.register(Tool(
        name="fetch_text",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Read a web page"),
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "section": {"type": "string"},
                "max_chars": {"type": "integer", "minimum": 200},
            },
            "required": ["url"],
        },
        handler=_fetch_text,
        background=True,
    ))

    registry.register(Tool(
        name="add_points_from_json",
        danger="write",
        held_in_memory=True, check_shape="arrives",
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "records_path": {"type": "string"},
                "lat_key": {"type": "string"},
                "lon_key": {"type": "string"},
                "fields": {
                    "type": "array", "items": {"type": "string"}, "maxItems": _MAX_FIELDS,
                },
                "name": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_RECORDS},
            },
            "required": ["url", "lat_key", "lon_key"],
        },
        handler=_add_points_from_json,
        background=True,
    ))


def _local_url_error(url: str) -> dict:

    refusal = local_url_refusal(url)
    return tool_error(refusal, "PERMISSION_DENIED", hint="" if isinstance(refusal, CodedText) else "local_url_refused")


def _fetch(url: str) -> tuple[object | None, dict | None]:

    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return None, tool_error("URL must use http or https.", "INVALID_ARGS")
    if is_local_url(url):
        return None, _local_url_error(url)
    req = urllib.request.Request(url, headers={"Accept": _ACCEPT})
    try:
        answer = net.fetch(req, timeout=_TIMEOUT_S, max_bytes=_MAX_BYTES,
                           total_timeout=_TOTAL_TIMEOUT_S, cache_ttl=_CACHE_S)
        raw, content_type = answer.body, str(answer.headers.get("content-type") or "")
    except net.FetchTooLarge:
        return None, tool_error(f"The document is over {_MAX_BYTES // (1024 * 1024)} MB.", "INVALID_ARGS",
                                hint="fetch_too_large", max_mb=_MAX_BYTES // (1024 * 1024))
    except net.FetchDeadline as e:
        return None, tool_error(f"{url} did not answer in time: {e}", "NETWORK_ERROR", hint="fetch_timeout")
    except net.FetchCancelled:
        return None, tool_error("The run was stopped.", "CANCELLED")
    except urllib.error.HTTPError as e:
        return None, http_refusal(url, e, "HTTP_ERROR")
    except (urllib.error.URLError, OSError) as e:
        return None, tool_error(f"Could not fetch {url}: {net.failure_text(e)}", "NETWORK_ERROR")
    try:





        return json.loads(raw.decode(_charset(raw, content_type), errors="replace")), None
    except ValueError:


        kind = content_type.split(";", 1)[0].strip() or "an answer with no content type"
        return None, tool_error(f"The answer from {url} is {kind}, not JSON.", "NOT_JSON",
                                hint="answer_not_json", kind=kind)



_PATH_STEP = re.compile(r"""\[\s*(?:'([^']*)'|"([^"]*)"|([^\]]*?))\s*\]|([^.\[\]]+)""")


def _walk(value, path: str):








    text = (path or "").strip()
    steps = [next(g for g in found.groups() if g is not None).strip()
             for found in _PATH_STEP.finditer(text[1:] if text.startswith("$") else text)]
    return _follow(value, [step for step in steps if step])


_FILTER = re.compile(r"""^\?\(?\s*@\.?([^=!<>)]*?)\s*(?:(==|!=|<=|>=|<|>)\s*(.*?))?\s*\)?$""")
_SLICE = re.compile(r"^(-?\d*):(-?\d*)$")


def _literal(text: str):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    try:
        return float(text)
    except ValueError:
        return {"true": True, "false": False, "null": None}.get(text, text)


def _kept(item, key: str, op, wanted) -> bool:

    got = _follow(item, [part for part in key.split(".") if part]) if key else item
    if op is None:
        return got is not None
    if isinstance(wanted, float) and not isinstance(got, bool):
        try:
            got = float(got)
        except (TypeError, ValueError):
            return op == "!="
    try:
        return {"==": got == wanted, "!=": got != wanted, "<": got < wanted, ">": got > wanted,
                "<=": got <= wanted, ">=": got >= wanted}[op]
    except TypeError:
        return False


def _follow(value, steps: list):
    for at, step in enumerate(steps):
        sliced, kept = _SLICE.match(step), _FILTER.match(step) if step.startswith("?") else None
        if isinstance(value, (list, tuple)) and (sliced or kept):

            if sliced:
                start, stop = (int(n) if n else None for n in sliced.groups())
                value = list(value[start:stop])
            else:
                op = kept.group(2)
                wanted = _literal(kept.group(3)) if op else None
                value = [item for item in value if _kept(item, kept.group(1).strip(), op, wanted)]
            if not value:
                return None
            continue
        if step == "*" or (isinstance(value, (list, tuple)) and not step.lstrip("-").isdigit()):
            if isinstance(value, dict):
                items = list(value.values())
            elif isinstance(value, (list, tuple)):
                items = value
            else:
                return None
            rest = steps[at + 1:] if step == "*" else steps[at:]
            found = [part for part in (_follow(item, rest) for item in items) if part is not None]
            return found or None
        if isinstance(value, dict):
            value = value.get(step)
        elif isinstance(value, (list, tuple)):
            try:
                value = value[int(step)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return value


def _link_first(url: str) -> tuple[dict, dict | None]:

    link = expand_link(url)
    if link.get("error"):
        return link, link["error"]
    if link["kind"] == "unreachable":
        return link, tool_error(link["note"], "INVALID_ARGS", hint="link_unreachable")
    if link["kind"] == "listing":
        files = link.get("files") or []

        text = "\n".join([f"{link['note']} Listed from {link['url']}, {len(files)} files:"] + [
            f"{entry['name']}  {entry['url']}" + (f"  ({entry['size_bytes']} bytes)" if entry.get("size_bytes") else "")
            for entry in files])
        return link, {"url": link["resolved_from"], "resolved_from": link["resolved_from"],
                      "listing_url": link["url"], "file_count": len(files), "layers": files,
                      **{k: link[k] for k in ("licence", "publisher") if link.get(k)},
                      "chars": len(text), "text": text, "note": link["note"]}
    return link, None


def _fetch_json(args: dict) -> dict:
    link, answer = _link_first(str(args.get("url") or "").strip())
    if answer is not None:
        return answer
    url = link["url"]
    if link["kind"] == "inline":
        try:
            doc, error = json.loads(link["inline"]), None
        except ValueError as e:
            doc, error = None, tool_error(f"The data inside the link is not JSON: {e}", "NOT_JSON")
    else:
        doc, error = _fetch(url)
    if error is not None:
        return error
    path = str(args.get("path") or "")
    part = _walk(doc, path) if path else doc
    if path and part is None:
        return tool_error(f"Nothing at path '{path}'.", "INVALID_ARGS", hint="json_path_missing")
    try:
        max_chars = max(200, min(int(args.get("max_chars") or _DEFAULT_MAX_CHARS), _MAX_CHARS_CAP))
    except (TypeError, ValueError):
        max_chars = _DEFAULT_MAX_CHARS
    text = json.dumps(part, ensure_ascii=False, separators=(",", ":"), default=str)
    out: dict = {"url": url, "chars": len(text)}
    if link.get("resolved_from"):
        out["resolved_from"] = link["resolved_from"]
    if path:
        out["path"] = path
    if isinstance(part, list):
        out["records"] = len(part)
    elif isinstance(part, dict):
        out["keys"] = list(part.keys())[:60]
    if len(text) > max_chars:
        out["json"] = text[:max_chars]
        out["truncated"] = True
        out["shown_chars"] = max_chars
        out["hint"] = "json_truncated"
    else:
        out["json"] = part
    return out


_ACCEPT_TEXT = "text/html, text/plain;q=0.9, text/markdown;q=0.9, */*;q=0.5"




_CLOSE_TAG_RE = re.compile(r"</([a-z][a-z0-9]*)\s*>", re.IGNORECASE)
_DROP_TAGS_RE = re.compile(r"<(script|style|nav|header|footer|noscript|svg|aside|template)\b", re.IGNORECASE)
_TAG_NAME_RE = re.compile(r"<([a-z][a-z0-9]*)\b", re.IGNORECASE)
_TAG_STOP_RE = re.compile(r"[>=]")
_SPACES_RE = re.compile(r"\s*")
_WHOLE_TAG_RE = re.compile(r"<([a-z][a-z0-9]*)\b.*", re.IGNORECASE | re.DOTALL)




_HIDDEN_ATTR_RE = re.compile(r"\shidden(?=[\s>=/])|aria-hidden=[\"']?true|display\s*:\s*none|visibility\s*:\s*hidden",
                             re.IGNORECASE)
_BLOCK_TAGS_RE = re.compile(r"</?(p|div|br|ul|ol|table|thead|tbody|section|article|main|pre|blockquote|dt|dd"
                            r"|figure|figcaption)\b[^<>]*>", re.IGNORECASE)
_HEADING_RE = re.compile(r"<h([1-6])\b[^<>]*>", re.IGNORECASE)
_ROW_RE = re.compile(r"<tr\b[^<>]*>", re.IGNORECASE)
_CELL_RE = re.compile(r"<t[hd]\b[^<>]*>", re.IGNORECASE)
_ITEM_RE = re.compile(r"<li\b[^<>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^<>]+>")
_ANCHOR_RE = r"""(?:id|name)\s*=\s*["']{anchor}["']"""
_MAIN_TAG_RE = re.compile(r"<main\b[^<>]*>", re.IGNORECASE)
_ROLE_MAIN_RE = re.compile(r"\brole\s*=\s*[\"']main[\"']", re.IGNORECASE)
_ARTICLE_TAG_RE = re.compile(r"<article\b[^<>]*>", re.IGNORECASE)
_TITLE_TAG_RE = re.compile(r"<title[^<>]*>", re.IGNORECASE)
_META_TAG_RE = re.compile(r"<meta\b[^<>]*", re.IGNORECASE)
_OG_TITLE_RE = re.compile(r"property\s*=\s*[\"']og:title[\"']", re.IGNORECASE)
_CONTENT_RE = re.compile(r"content\s*=\s*[\"']([^\"']*)", re.IGNORECASE)
_ANCHOR_TAG_RE = re.compile(r"<a\b[^<>]*>", re.IGNORECASE)
_HREF_RE = re.compile(r"href\s*=\s*[\"']([^\"'#][^\"']*)[\"']", re.IGNORECASE)
_SPAN_TAG_RE = re.compile(r"<span\b[^<>]*>", re.IGNORECASE)
_GEO_CLASS_RE = re.compile(r"class\s*=\s*[\"']geo[\"']", re.IGNORECASE)
_GEO_RE = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*[;,]\s*(-?\d+(?:\.\d+)?)")
_META_CHARSET_RE = re.compile(rb"<meta[^>]*charset\s*=\s*[\"']?([A-Za-z0-9_.:-]+)", re.IGNORECASE)
_SCRIPT_TAG_RE = re.compile(r"<script\b[^<>]*>", re.IGNORECASE)
_NEXT_DATA_RE = re.compile(r"id\s*=\s*[\"']__NEXT_DATA__[\"']", re.IGNORECASE)
_JSONLD_TYPE_RE = re.compile(r"application/ld\+json", re.IGNORECASE)
_INITIAL_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(?=\{)", re.IGNORECASE)
_SCRIPT_END_RE = re.compile(r"</script>", re.IGNORECASE)


class _Closers:



    def __init__(self, text: str):
        self._at: dict[str, list[tuple[int, int]]] = {}
        for found in _CLOSE_TAG_RE.finditer(text):
            self._at.setdefault(found.group(1).lower(), []).append((found.start(), found.end()))

    def find(self, names, after: int, last: bool = False):


        best = None
        for name in names:
            spans = self._at.get(name, ())
            index = bisect.bisect_left(spans, (after, -1))
            if index == len(spans):
                continue
            span = spans[-1] if last else spans[index]
            if best is None or (span > best if last else span < best):
                best = span
        return best


class _AnyTag:





    def __init__(self):
        self._text, self._last = None, {}

    def search(self, text: str, position: int = 0):
        if text is not self._text:
            self._text, self._last = text, {quote: text.rfind(quote) for quote in "\"'"}
        name = _TAG_NAME_RE.search(text, position)
        if name is None:
            return None
        at = name.end()
        while True:
            stop = _TAG_STOP_RE.search(text, at)
            if stop is None:
                return None
            if stop.group(0) == ">":
                return _WHOLE_TAG_RE.match(text, name.start(), stop.end())
            value = _SPACES_RE.match(text, stop.end()).end()
            quote = text[value:value + 1]
            if quote in ('"', "'") and self._last[quote] > value:
                at = text.index(quote, value + 1) + 1
            else:
                at = value


def _elements(text: str, opener, names, keep=None, last: bool = False):



    closers = _Closers(text)
    position = 0
    while True:
        start = opener.search(text, position)
        if start is None:
            return
        position = start.end()
        if keep is not None and not keep(start.group(0)):
            continue
        close = closers.find(names(start), start.end(), last)
        if close is None:
            continue
        yield start, text[start.end():close[0]], close[1]
        position = close[1]


def _sub_elements(text: str, opener, names, replace, keep=None) -> str:

    out, kept_to = [], 0
    for start, inner, end in _elements(text, opener, names, keep):
        out += [text[kept_to:start.start()], replace(start, inner)]
        kept_to = end
    return "".join(out) + text[kept_to:]


def _first_element(text: str, opener, names, keep=None, last: bool = False) -> str | None:
    return next((inner for _start, inner, _end in _elements(text, opener, names, keep, last)), None)


def _same_name(start) -> tuple[str]:
    return (start.group(1).lower(),)


def _without_comments(text: str) -> str:
    out, position = [], 0
    while True:
        start = text.find("<!--", position)
        end = text.find("-->", start + 4) if start >= 0 else -1
        if end < 0:
            return "".join(out) + text[position:]
        out += [text[position:start], " "]
        position = end + 3


_MAX_LINKS = 30



def _fetch_raw(url: str) -> tuple[bytes | None, str, dict | None]:

    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return None, "", tool_error("URL must use http or https.", "INVALID_ARGS")
    if is_local_url(url):
        return None, "", _local_url_error(url)
    asked = accounts.check(url, "Read this page")
    if asked:
        return None, "", asked
    req, signed = accounts.signed(url, headers={"Accept": _ACCEPT_TEXT})
    try:
        answer = net.fetch(req, timeout=_TIMEOUT_S, max_bytes=_MAX_BYTES,
                           total_timeout=_TOTAL_TIMEOUT_S, cache_ttl=0.0 if signed else _CACHE_S)
        return answer.body, str(answer.headers.get("content-type") or ""), None
    except net.FetchTooLarge:
        return None, "", tool_error(f"The document is over {_MAX_BYTES // (1024 * 1024)} MB.",
                                    "INVALID_ARGS", hint="fetch_too_large", variant="page",
                                    max_mb=_MAX_BYTES // (1024 * 1024))
    except net.FetchDeadline as e:
        return None, "", tool_error(f"{url} did not answer in time: {e}", "NETWORK_ERROR",
                                    hint="fetch_timeout")
    except net.FetchCancelled:
        return None, "", tool_error("The run was stopped.", "CANCELLED")
    except urllib.error.HTTPError as e:
        failure = http_refusal(url, e, "HTTP_ERROR")
        return None, "", accounts.refused(url, e.code, failure, "page") if accounts.is_refusal(e.code, url) else failure
    except (urllib.error.URLError, OSError) as e:
        return None, "", tool_error(f"Could not fetch {url}: {net.failure_text(e)}", "NETWORK_ERROR")


def _cell_text(fragment: str) -> str:
    return " ".join(_unescape(_TAG_RE.sub(" ", fragment)).split()).replace("|", "/")


def _html_to_text(html: str) -> str:

    text = _without_comments(html)
    text = _sub_elements(text, _DROP_TAGS_RE, _same_name, lambda _m, _inner: " ")
    text = _sub_elements(text, _AnyTag(), _same_name, lambda _m, _inner: " ", keep=_HIDDEN_ATTR_RE.search)
    text = _sub_elements(text, _HEADING_RE, lambda m: (f"h{m.group(1)}",),
                         lambda m, inner: f"\n{'#' * int(m.group(1))} {_cell_text(inner)}\n")
    text = _sub_elements(text, _ROW_RE, lambda _m: ("tr",), lambda _m, inner: "\n| " + " | ".join(
        _cell_text(cell) for _c, cell, _e in _elements(inner, _CELL_RE, lambda _m: ("th", "td"))) + " |\n")
    text = _ITEM_RE.sub("\n- ", text)
    text = re.sub(r"</li\s*>", "\n", text, flags=re.IGNORECASE)
    text = _BLOCK_TAGS_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = _unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line in ("-", "| |"):
            continue
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _unescape(text: str) -> str:
    import html

    return html.unescape(text)


def _charset(raw: bytes, content_type: str) -> str:

    name = http_headers.declared_charset(content_type)
    if not name:
        meta = _META_CHARSET_RE.search(raw[:4096])
        name = meta.group(1).decode("ascii", "ignore") if meta else ""
    import codecs

    try:
        return codecs.lookup(name).name if name else "utf-8"
    except LookupError:
        return "utf-8"


def _main_block(body: str) -> str:

    for opener, names, keep in ((_MAIN_TAG_RE, lambda _m: ("main",), None),
                                (_AnyTag(), _same_name, _ROLE_MAIN_RE.search),
                                (_ARTICLE_TAG_RE, lambda _m: ("article",), None)):
        block = _first_element(body, opener, names, keep, last=True)
        if block is not None and len(_TAG_RE.sub("", block).strip()) >= 200:
            return block
    return ""


def _page_links(body: str, base: str) -> list[dict]:

    host = urllib.parse.urlsplit(base).hostname or ""
    ranked: list[tuple[int, dict]] = []
    seen: set[str] = set()
    for tag, label, _end in _elements(body, _ANCHOR_TAG_RE, lambda _m: ("a",), _HREF_RE.search):
        url = urllib.parse.urljoin(base, _unescape(_HREF_RE.search(tag.group(0)).group(1).strip()))
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or url in seen:
            continue
        seen.add(url)
        lowered = url.lower()
        ext = links.extension(url)
        if ext in links.data_extensions() and ext != ".json":
            score = 0
        elif any(hint in lowered for hint in source_rules.table("pages", "service_hints", [])):
            score = 1
        elif parts.hostname == host and (lowered.endswith((".html", ".htm", ".md", ".pdf", "/")) or "doc" in lowered):
            score = 2
        else:
            continue
        text = " ".join(_unescape(_TAG_RE.sub(" ", label)).split())[:100]
        ranked.append((score, {"text": text or posixpath.basename(parts.path) or url, "url": url}))
    ranked.sort(key=lambda pair: pair[0])
    return [entry for _, entry in ranked[:_MAX_LINKS]]


def _page_title(body: str) -> str:

    title = _first_element(body, _TITLE_TAG_RE, lambda _m: ("title",))
    if title is not None:
        return title
    for tag in _META_TAG_RE.finditer(body):
        named = _OG_TITLE_RE.search(tag.group(0))
        content = _CONTENT_RE.search(tag.group(0), named.end()) if named else None
        if content:
            return content.group(1)
    return ""


def _geo_coordinates(body: str):

    for tag in _SPAN_TAG_RE.finditer(body):
        if _GEO_CLASS_RE.search(tag.group(0)):
            found = _GEO_RE.match(body, tag.end())
            if found:
                return found
    return None


def _embedded_json(body: str) -> str:

    for keep in (_NEXT_DATA_RE.search, _JSONLD_TYPE_RE.search):
        found = (_first_element(body, _SCRIPT_TAG_RE, lambda _m: ("script",), keep) or "").strip()
        if len(found) > 40:
            return found
    state = _INITIAL_STATE_RE.search(body)
    end = _SCRIPT_END_RE.search(body, state.end()) if state else None
    if end:
        found = body[state.end():end.start()].rstrip().rstrip(";").rstrip()
        if found.endswith("}") and len(found) > 40:
            return found
    return ""





_PDF_STREAM_RE = re.compile(rb"stream(?:\r\n|\n|\r)")
_PDF_ARRAY_PART_RE = re.compile(rb"(?<!\\)\(((?:\\.|[^\\()])*)\)|(-?\d+(?:\.\d+)?)")
_PDF_TOKEN_RE = re.compile(rb"(?<!\\)\(((?:\\.|[^\\()])*)\)\s*(?:Tj|'|\")|(?<!\\)\[((?:\\.|[^\\\[\]])*)\]\s*TJ"
                           rb"|\b(?:Td|TD|T\*|Tm)\b")
_PDF_TITLE_RE = re.compile(rb"/Title\s*\(((?:\\.|[^\\)]){1,300})\)")
_PDF_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"", b"f": b"", b"(": b"(", b")": b")", b"\\": b"\\"}
_PDF_MAX_INFLATED_BYTES = 64 * 1024 * 1024
_PDF_MAX_TEXT_CHARS = 2_000_000
_PDF_MAX_STREAMS = 2000


def _pdf_streams(raw: bytes):

    position = 0
    while True:
        start = _PDF_STREAM_RE.search(raw, position)
        end = raw.find(b"endstream", start.end()) if start else -1
        if end < 0:
            return
        body = raw[start.end():end]
        for eol in (b"\r\n", b"\n", b"\r"):
            if body.endswith(eol):
                body = body[:-len(eol)]
                break
        yield start.start(), body
        position = end + len(b"endstream")


def _text_blocks(data: bytes):

    position = 0
    while True:
        start = data.find(b"BT", position)
        end = data.find(b"ET", start + 2) if start >= 0 else -1
        if end < 0:
            return
        yield data[start + 2:end]
        position = end + 2


def _pdf_string(raw: bytes) -> str:
    out = re.sub(rb"\\([nrtbf()\\]|[0-7]{1,3})",

                 lambda m: (_PDF_ESCAPES[m.group(1)] if m.group(1) in _PDF_ESCAPES
                            else bytes([int(m.group(1), 8) & 0xFF])), raw)
    if out.startswith(b"\xfe\xff"):
        return out[2:].decode("utf-16-be", "ignore")
    return out.decode("latin-1", "ignore")


def _pdf_array_parts(array: bytes) -> list[str]:

    parts = []
    for text, kern in _PDF_ARRAY_PART_RE.findall(array):
        if text:
            parts.append(_pdf_string(text))
        elif kern and float(kern) < -200:
            parts.append(" ")
    return parts


def _ascii_decoded(before: bytes, stream: bytes) -> bytes:



    dictionary = before.rsplit(b"obj", 1)[-1]
    try:
        if b"/ASCII85Decode" in dictionary or b"/A85" in dictionary:
            body = b"".join(stream.split()).split(b"~>", 1)[0]
            return base64.a85decode(body[2:] if body.startswith(b"<~") else body)
        if b"/ASCIIHexDecode" in dictionary or b"/AHx" in dictionary:
            body = b"".join(stream.split()).split(b">", 1)[0]
            return binascii.unhexlify(body + b"0" * (len(body) % 2))
    except (ValueError, binascii.Error):
        return stream
    return stream


def _pdf_text(raw: bytes) -> tuple[str, str]:






    title_match = _PDF_TITLE_RE.search(raw)
    title = " ".join(_pdf_string(title_match.group(1)).split()) if title_match else ""
    pieces: list[str] = []


    inflate_left, chars_left = _PDF_MAX_INFLATED_BYTES, _PDF_MAX_TEXT_CHARS
    for index, (at, found) in enumerate(_pdf_streams(raw)):
        if index >= _PDF_MAX_STREAMS or inflate_left <= 0 or chars_left <= 0:
            break
        stream = _ascii_decoded(raw[max(0, at - 512):at], found)
        try:
            data = zlib.decompressobj().decompress(stream, inflate_left)
        except zlib.error:
            data = stream[:inflate_left]
        inflate_left -= len(data)
        if b"BT" not in data:
            continue
        for block in _text_blocks(data):
            line: list[str] = []

            for token in _PDF_TOKEN_RE.finditer(block):
                literal, array = token.group(1), token.group(2)
                if literal is not None:
                    line.append(_pdf_string(literal))
                elif array is not None:
                    line.extend(_pdf_array_parts(array))
                elif line and line[-1] != "\n":
                    line.append("\n")
            joined = "\n".join(" ".join(part.split()) for part in "".join(line).split("\n") if part.strip())
            if joined:
                pieces.append(joined[:chars_left])
                chars_left -= len(joined)
                if chars_left <= 0:
                    break
    text = re.sub(r"(?m)^([A-Z])\n(?=[A-Z])", r"\1", "\n".join(pieces))
    letters = sum(ch.isalpha() for ch in text)

    if not text or letters < 0.5 * len(text.replace(" ", "").replace("\n", "")):
        return "", title
    return text, title


def _fetch_text(args: dict) -> dict:


    link, answer = _link_first(str(args.get("url") or "").strip())
    if answer is not None:
        return answer
    section = str(args.get("section") or "").strip().lstrip("#")
    if link["kind"] == "inline":
        text = link["inline"]
        return {"url": link["resolved_from"], "resolved_from": link["resolved_from"], "chars": len(text),
                "content_type": "application/json", "text": text[:_MAX_CHARS_CAP], "note": link["note"]}
    url = link["url"]
    if link["kind"] == "unchanged" and not section and "#" in url:
        url, section = url.split("#", 1)
    raw, content_type, error = _fetch_raw(url)
    if error is not None:
        return error
    if len(raw) > _MAX_BYTES:
        return tool_error(f"The page is over {_MAX_BYTES // (1024 * 1024)} MB.", "INVALID_ARGS",
                          hint="page_too_large", max_mb=_MAX_BYTES // (1024 * 1024))
    try:
        max_chars = max(200, min(int(args.get("max_chars") or _DEFAULT_MAX_CHARS), _MAX_CHARS_CAP))
    except (TypeError, ValueError):
        max_chars = _DEFAULT_MAX_CHARS
    mime = content_type.split(";")[0].strip().lower()
    out: dict = {"url": url, "content_type": mime}
    if link.get("resolved_from"):
        out["resolved_from"] = link["resolved_from"]
    ext = links.extension(url)


    head = raw[:512].lstrip()[:15].lower()
    binary = mime.startswith(_BINARY_DATA_TYPES) or (
        ext in source_rules.table("pages", "binary_exts", []) and not head.startswith((b"<!doctype", b"<html")))
    if (binary and not raw.startswith(b"%PDF")) or raw[:4] == b"PK\x03\x04" or raw[:15] == b"SQLite format 3":
        name = posixpath.splitext(posixpath.basename(urllib.parse.urlsplit(url).path))[0] or "dataset"
        out.update({"chars": 0, "text": "", "data_file": True, "size_bytes": len(raw),
                    "call": {"tool": "add_data", "args": {"source": url, "name": name}},
                    "note": "A data file, not a page.", **coded_fact(hint="data_file_not_page")})
        return out

    if mime == "application/pdf" or raw.startswith(b"%PDF"):
        text, title = _pdf_text(raw)
        out["pdf"] = True
        if title:
            out["title"] = title
        if not text:
            out.update({"chars": 0, "text": "", "note": "A PDF whose text could not be read here.",
                        **coded_fact(hint="pdf_text_unreadable")})
            return out
        body_text = text
    else:
        body = raw.decode(_charset(raw, content_type), errors="replace")
        is_html = "html" in mime or body.lstrip()[:200].lower().startswith(("<!doctype", "<html"))
        if not is_html:
            body_text = body
            if ext in links.data_extensions():
                out["call"] = {"tool": "add_data", "args": {"source": url}}
        else:
            title = _page_title(body)
            if title:
                out["title"] = " ".join(_unescape(_TAG_RE.sub(" ", title)).split())[:200]
            coordinates = _geo_coordinates(body)
            if coordinates:
                out["coordinates"] = {"lat": float(coordinates.group(1)), "lon": float(coordinates.group(2))}
            started_at_section = False
            page = body
            if section:
                match = re.search(_ANCHOR_RE.format(anchor=re.escape(section)), body, re.IGNORECASE)
                if match is not None:
                    tag_start = body.rfind("<", 0, match.start())
                    page = body[tag_start if tag_start >= 0 else match.start():]
                    started_at_section = True
            else:
                page = _main_block(body) or body
            body_text = _html_to_text(page)
            found_links = _page_links(page if len(_page_links(page, url)) else body, url)
            if found_links:
                out["links"] = found_links
            if len(body_text) < 200 and "<script" in body.lower():
                embedded = _embedded_json(body)
                if embedded:
                    out["embedded_json"] = embedded[:max_chars]
                    out["note"] = "The page builds itself with JavaScript."

                    out["note_hint"] = "page_builds_itself"
                else:


                    out["js_rendered"] = True
            if section:
                out["section"] = section
                out["section_found"] = started_at_section
                if not started_at_section:
                    index = _section_index(body_text, section)
                    if index >= 0:
                        body_text = body_text[index:]
                        out["section_found"] = True
            return _cut(out, body_text, max_chars)
    if section:
        out["section"] = section
        index = _section_index(body_text, section)
        out["section_found"] = index >= 0
        if index >= 0:
            body_text = body_text[index:]
    return _cut(out, body_text, max_chars)


def _section_index(text: str, section: str) -> int:

    words = " ".join(section.replace("-", " ").replace("_", " ").split()).lower()
    if not words:
        return -1
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.startswith("#") and words in line.lower():
            return offset
        offset += len(line)
    return text.lower().find(words)


def _cut(out: dict, text: str, max_chars: int) -> dict:
    out["chars"] = len(text)
    if len(text) > max_chars:
        out["text"] = text[:max_chars]
        out["truncated"] = True
        out["shown_chars"] = max_chars
        out["hint"] = "text_truncated"
    else:
        out["text"] = text
    return out


def _attribute(value):
    if value is None or isinstance(value, (int, float, str)) and not isinstance(value, bool):
        return value
    if isinstance(value, bool):
        return int(value)
    return json.dumps(value, ensure_ascii=False, default=str)[:500]


def _column_type(values: list):

    seen = [v for v in values if v is not None and v != ""]
    if not seen:
        return field_type("String")
    if all(isinstance(v, int) and not isinstance(v, bool) for v in seen):
        return field_type("LongLong")
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in seen):
        return field_type("Double")
    return field_type("String")


def _typed(value, kind):
    if value is None or value == "":
        return None
    if kind == field_type("LongLong"):
        return int(value)
    if kind == field_type("Double"):
        return float(value)
    return str(value)


def _field_name(path: str) -> str:
    name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in path.strip()) or "field"
    return ("f_" + name if name[0].isdigit() else name)[:60]


def _add_points_from_json(args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    lat_key = str(args.get("lat_key") or "").strip()
    lon_key = str(args.get("lon_key") or "").strip()
    if not lat_key or not lon_key:
        return tool_error("lat_key and lon_key are required.", "INVALID_ARGS", hint="lat_lon_keys")
    doc, error = _fetch(url)
    if error is not None:
        return error
    records = _walk(doc, str(args.get("records_path") or ""))
    if isinstance(records, dict):
        records = [records]
    if not isinstance(records, list):
        return tool_error("records_path does not point to a list.", "INVALID_ARGS", hint="records_path_not_list")
    if not records:



        return tool_error("The answer holds no record, so there is nothing to place.", "INVALID_ARGS",
                          hint="no_records", records=0)
    ceiling = limits.current("MAX_FEATURES_PER_CALL")
    try:
        limit = max(1, min(int(args.get("limit") or ceiling), ceiling))
    except (TypeError, ValueError):
        limit = ceiling
    keys = [str(k) for k in (args.get("fields") or []) if str(k).strip()][:_MAX_FIELDS]
    names = []
    for key in keys:
        name = _field_name(key)
        while name in names:
            name += "_"
        names.append(name)
    layer_name = str(args.get("name") or "Points").strip() or "Points"

    rows = []
    skipped = 0
    for record in records[:limit]:
        lat = as_finite(_walk(record, lat_key))
        lon = as_finite(_walk(record, lon_key))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            skipped += 1
            continue
        rows.append((lon, lat, [_attribute(_walk(record, key)) for key in keys]))
    if not rows:
        return tool_error("No record had a valid latitude and longitude.", "INVALID_ARGS",
                          hint="no_valid_lat_lon", lat_key=lat_key, lon_key=lon_key)

    cut = {}
    if len(records) > limit:
        why = (f"one call keeps at most {ceiling:,} on this computer" if limit == ceiling
               else "the call's limit stopped there")
        cut = {"truncated": True, "coverage": "partial",
               "_note": f"The layer holds the first {limit:,} of {len(records):,} records: {why}."}



    refused = volume_guard.too_many(len(rows), args, "The JSON answer", held="add_points_from_json")
    if refused:
        return refused
    types = [_column_type([row[2][i] for row in rows]) for i in range(len(keys))]

    def _create():
        layer = QgsVectorLayer("Point?crs=EPSG:4326", layer_name, "memory")
        provider = layer.dataProvider()
        fields = QgsFields()
        for name, kind in zip(names, types):
            fields.append(QgsField(name, kind))
        provider.addAttributes(list(fields))
        layer.updateFields()
        features = []
        for lon, lat, values in rows:
            feature = QgsFeature(layer.fields())
            feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)))
            feature.setAttributes([_typed(v, kind) for v, kind in zip(values, types)])
            features.append(feature)
        provider.addFeatures(features)
        layer.updateExtents()
        layer.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
        QgsProject.instance().addMapLayer(layer)
        extent = layer.extent()
        return {
            "layer_id": layer.id(), "layer_name": layer.name(), "crs": "EPSG:4326",
            "feature_count": layer.featureCount(), "skipped": skipped, "fields": names,
            "records_available": len(records),
            "extent": {"xmin": extent.xMinimum(), "ymin": extent.yMinimum(),
                       "xmax": extent.xMaximum(), "ymax": extent.yMaximum()},
            "note": "Memory layer in EPSG:4326.", **coded_fact(hint="memory_layer_epsg4326"),
            **cut,
        }

    return run_on_main_thread(_create, timeout=60)
