# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import contextlib
import copy
import hashlib
import http.client
import io
import os
import random
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from . import data_access, limits, missing_roots, read_clock, source_rules, tuning
from .host_platform import retry_file_op
from .logger import log_warning
from .net_failure import (
    NETWORK_ERROR,
    NETWORK_SUGGESTION,
    BodyTooSlow,
    FetchCancelled,
    FetchDeadline,
    FetchDropped,
    FetchTooLarge,
    FetchTooSlow,
    FetchTruncated,
    FetchWithdrawn,
    LocalUrlRefused,
    NetworkUnreachable,
    _arrived,
    _dropped,
    _hostname,
    _is_drop,
    _name_host,
    _stalled,
    _transient,
    describe_failure,
    failure_text,
    host_unreachable,
)
from .net_hosts import (
    _GATES,
    _TICK,
    CLIENT_NAME,
    DEFAULT_POLICY,
    GATES_KEEP,
    RETRY_CODES,
    RETRY_JITTER_S,
    RETRY_MAX,
    USER_AGENT,
    FetchRateLimited,
    _budget_spent,
    _gate,
    _pause,
    _Policy,
    _policy_for,
    _refusal_delay,
    politeness_reset,
    politeness_stats,
    retry_after_seconds,
    retry_numbers,
    user_agent,
)
from .net_link import (
    LINK_REFERENCE_KBPS,
    OFFLINE_STRIKES,
    _never_reached_a_server,
    _note_reachable,
    _note_unreachable,
    forget_link_speed,
    forget_link_state,
    link_factor,
    link_is_down,
    link_kbps,
    link_report,
    note_transfer,
    seconds_to_transfer,
)
from .net_opener import (
    _CONNECT_LOCAL,
    DEFAULT_CONNECT_TIMEOUT_S,
    WITHDRAWN_HOSTS,
    _explain_url_error,
    _GuardedConnection,
    _NoLocalRedirect,
    _opener,
    _pin_table,
    _pinned_for,
    check_url,
    close_idle_connections,
    proxy_in_use,
    reload_system_trust,
    set_proxy,
    set_trust,
    withdrawn_reason,
)
from .net_state import (
    _CACHE,
    _CACHE_LOCK,
    clear_cache,
    current_cancel_check,
    current_progress_sink,
    current_timing_sink,
    is_cancelled,
    report_stage,
    set_cancel_check,
    set_progress_sink,
)
from .net_stream import (
    Streamed,
    _inflate,
    _StreamInflater,
    disk_full_sentence,
    free_disk_bytes,
    keep_free_bytes,
    room_to_write,
)
from .numbers import as_int



__all__ = [
    "CACHE_MAX_BYTES",
    "CACHE_MAX_ENTRIES",
    "CACHE_MAX_TOTAL_BYTES",
    "check_url",
    "CHUNK",
    "clear_cache",
    "close_idle_connections",
    "content_range",
    "current_cancel_check",
    "is_cancelled",
    "DEFAULT_CONNECT_TIMEOUT_S",
    "DEFAULT_POLICY",
    "describe_failure",
    "failure_text",
    "fetch",
    "fetch_to_file",
    "BodyTooSlow",
    "FetchCancelled",
    "FetchDeadline",
    "FetchDropped",
    "FetchRateLimited",
    "FetchTooLarge",
    "FetchTooSlow",
    "FetchTruncated",
    "FetchWithdrawn",
    "forget_link_speed",
    "forget_link_state",
    "disk_full_sentence",
    "free_disk_bytes",
    "keep_free_bytes",
    "room_to_write",
    "_GATES",
    "GATES_KEEP",
    "_GuardedConnection",
    "HEAD_START_S",
    "host_unreachable",
    "link_factor",
    "link_is_down",
    "link_kbps",
    "LINK_REFERENCE_KBPS",
    "link_report",
    "LocalUrlRefused",
    "NETWORK_ERROR",
    "NETWORK_SUGGESTION",
    "NetworkUnreachable",
    "_NoLocalRedirect",
    "note_transfer",
    "OFFLINE_STRIKES",
    "open_url",
    "_pinned_for",
    "_Policy",
    "_policy_for",
    "politeness_reset",
    "politeness_stats",
    "proxy_in_use",
    "race",
    "read_bounded",
    "Response",
    "retry_after_seconds",
    "RETRY_CODES",
    "RETRY_JITTER_S",
    "RETRY_MAX",
    "retry_numbers",
    "report_stage",
    "s3_regional_url",
    "seconds_to_transfer",
    "set_cancel_check",
    "set_progress_sink",
    "set_proxy",
    "set_trust",
    "Streamed",
    "TRANSPORT_RETRY_BASE_S",
    "TRANSPORT_RETRY_MAX",
    "USER_AGENT",
    "user_agent",
    "WITHDRAWN_HOSTS",
    "withdrawn_reason",
]


def ascii_url(url: str) -> str:


    if url.isascii():
        return url
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        netloc = parts.netloc
        if host and not host.isascii():
            user = netloc.rpartition("@")[0]
            netloc = ((user + "@") if "@" in netloc else "") + host.encode("idna").decode("ascii") \
                + (f":{parts.port}" if parts.port is not None else "")
        safe = "/?:@!$&'()*+,;=-._~%[]"
        return urllib.parse.urlunsplit((parts.scheme, netloc, urllib.parse.quote(parts.path, safe=safe),
                                        urllib.parse.quote(parts.query, safe=safe),
                                        urllib.parse.quote(parts.fragment, safe=safe)))
    except (ValueError, UnicodeError):
        return url


def open_url(request, timeout: float, connect_timeout: float | None = None):








    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    if not url.isascii():



        url = ascii_url(url)
        if isinstance(request, urllib.request.Request):
            request.full_url = url
        else:
            request = url
    _pin_table().clear()
    looked_up = time.perf_counter()
    check_url(url)
    looked_up = round((time.perf_counter() - looked_up) * 1000)
    if isinstance(request, urllib.request.Request):

        data_access.attach(request)
        named_in = source_rules.table("hosts", "client_name_headers", {}).get(_host_of(request))
        if named_in and url.lower().startswith("https://"):
            request.add_unredirected_header(named_in, CLIENT_NAME)
    opener = _opener()
    _CONNECT_LOCAL.connect_timeout = connect_timeout or None
    try:
        try:
            response = opener.open(request, timeout=timeout)  # nosec B310
        except urllib.error.URLError as exc:


            if not isinstance(exc.reason, ssl.SSLCertVerificationError) or not missing_roots.learn(url):
                raise
            reload_system_trust()
            response = _opener().open(request, timeout=timeout)  # nosec B310
        timing = getattr(response, "timing", None)
        if isinstance(timing, dict):
            timing["dns_ms"] = looked_up
        return response
    except urllib.error.URLError as exc:
        if isinstance(getattr(exc, "reason", None), LocalUrlRefused):
            raise exc.reason from None
        raise
    finally:
        _CONNECT_LOCAL.connect_timeout = None


        _pin_table().clear()








CHUNK = 64 * 1024
CACHE_MAX_ENTRIES = 64
CACHE_MAX_BYTES = 4 * 1024 * 1024
CACHE_MAX_TOTAL_BYTES = 24 * 1024 * 1024
_SHARE_WAIT_S = 30.0


class Response:


    __slots__ = ("body", "headers", "url", "cached")

    def __init__(self, body: bytes, headers: dict, url: str, cached: bool = False):
        self.body = body
        self.headers = headers
        self.url = url
        self.cached = cached

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")


def read_bounded(response, max_bytes: int, deadline: float | None = None, cancel=None,
                 budget: float | None = None, progress=None, expected: int | None = None,
                 host: str = "", offset: int = 0) -> bytes:















    parts: list[bytes] = []
    total = 0
    reader = getattr(response, "read1", None) or response.read
    reading_from = time.monotonic()
    try:
        while True:
            if is_cancelled(cancel):
                raise FetchCancelled("The run was stopped.")
            if deadline is not None and time.monotonic() > deadline:
                allowed = f"{budget:g}" if budget else "allotted"
                raise _late(f"The download took longer than the {allowed}s allowed: "
                            f"{_arrived(total, time.monotonic() - reading_from)}.",
                            total, time.monotonic() - reading_from)
            block = reader(min(CHUNK, max_bytes + 1 - total))
            if not block:
                break
            parts.append(block)
            total += len(block)
            slow = _pace_refusal(total, expected, time.monotonic() - reading_from, deadline, budget, host)
            if slow is not None:
                raise slow
            _tell_progress(progress, offset + total, None if expected is None else offset + expected)
            if total > max_bytes:
                raise FetchTooLarge(f"The answer is larger than the {max_bytes} bytes this tool reads.")
    except (http.client.HTTPException, OSError) as exc:

        with contextlib.suppress(AttributeError, TypeError):
            exc.received = b"".join(parts)
            exc.mid_body = True
        raise
    return b"".join(parts)


def _host_of(request) -> str:

    full = getattr(request, "full_url", request)
    return (urllib.parse.urlsplit(str(full)).hostname or "").lower()


def _declared_length(headers) -> int | None:

    raw = headers.get("Content-Length") or headers.get("content-length")
    value = as_int(str(raw).strip())
    if value is None:
        return None
    return value if value >= 0 else None


def _span(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())





_TRICKLE_BYTES_PER_S = 1024


def _late(message: str, done: int, spent: float) -> FetchDeadline:
    if spent > 0 and done / spent < _TRICKLE_BYTES_PER_S:
        return BodyTooSlow(message)
    return FetchDeadline(message)


def _pace_refusal(done: int, promised: int | None, spent: float, deadline: float | None,
                  budget: float | None, host: str = "") -> FetchDeadline | None:








    if not promised or deadline is None or done <= 0 or done >= promised or spent < read_clock.SETTLE_S:
        return None
    rate = done / spent
    rest = (promised - done) / rate
    allowed = spent + _span(deadline)
    if spent + rest <= allowed * read_clock.SLACK:
        return None
    note_transfer(done, spent, host)
    needs = f"{rest / 60:.0f} more minutes" if rest >= 120 else f"{rest:.0f} more seconds"
    return _late(
        f"{done / (1024 * 1024):.1f} of the {promised / (1024 * 1024):.1f} MB arrived in {spent:.0f} s "
        f"({rate / 1024:.0f} kB/s), so the rest needs about {needs}, over the {budget or allowed:.0f} "
        "seconds this call has.", done, spent)


_INFLIGHT: dict[str, threading.Event] = {}


def _cache_get(key: str) -> Response | None:
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        expires, response = entry
        if expires < time.monotonic():
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return Response(response.body, dict(response.headers), response.url, cached=True)


def _cache_put(key: str, response: Response, ttl: float) -> None:
    if ttl <= 0 or len(response.body) > CACHE_MAX_BYTES:
        return
    with _CACHE_LOCK:


        _CACHE[key] = (time.monotonic() + ttl,
                       Response(response.body, dict(response.headers), response.url))
        _CACHE.move_to_end(key)
        total = sum(len(entry.body) for _, entry in _CACHE.values())


        while _CACHE and (len(_CACHE) > CACHE_MAX_ENTRIES or total > CACHE_MAX_TOTAL_BYTES):
            _, (_, dropped) = _CACHE.popitem(last=False)
            total -= len(dropped.body)




_CREDENTIAL_HEADERS = ("authorization", "cookie", "proxy-authorization", "x-api-key")


def _credential_tag(request: urllib.request.Request) -> str:









    parts = [f"{name.lower()}={value}"
             for name, value in sorted(request.header_items())
             if name.lower() in _CREDENTIAL_HEADERS and value]
    if not parts:
        return ""
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def fetch(request, *, timeout: float, max_bytes: int, total_timeout: float | None = None,
          cache_ttl: float = 0.0, cancel=None, polite: bool = True,
          connect_timeout: float | None = None, progress=None) -> Response:
















    if progress is not None:
        previous = current_progress_sink()
        set_progress_sink(progress)
        try:
            return fetch(request, timeout=timeout, max_bytes=max_bytes, total_timeout=total_timeout,
                         cache_ttl=cache_ttl, cancel=cancel, polite=polite, connect_timeout=connect_timeout)
        finally:
            set_progress_sink(previous)
    _warn_if_on_main_thread()



    ceiling = limits.current("MAX_DOWNLOAD_BYTES")
    max_bytes = int(max_bytes) if max_bytes and max_bytes > 0 else ceiling
    max_bytes = min(max_bytes, ceiling)
    if not isinstance(request, urllib.request.Request):
        request = urllib.request.Request(str(request))
    url = request.full_url
    method = request.get_method()


    refusal = withdrawn_reason(urllib.parse.urlsplit(url).hostname or "")
    if refusal:
        raise FetchWithdrawn(refusal)
    if not request.has_header("User-agent"):


        request.add_header("User-agent", USER_AGENT)
    if not request.has_header("Accept-encoding"):


        request.add_header("Accept-encoding", "gzip, deflate")
    shareable = cache_ttl > 0 and method == "GET"



    key = (f"{url}|{request.get_header('Range', '')}|{request.get_header('Accept', '')}"
           f"|{_credential_tag(request)}" if shareable else "")



    deadline = time.monotonic() + total_timeout if total_timeout else None
    owns_key = False
    if shareable:



        if is_cancelled(cancel):
            raise FetchCancelled("The run was stopped.")
        hit = _cache_get(key)




        if hit is not None and len(hit.body) <= max_bytes:
            return hit
        waiter = _join_or_own(key)
        owns_key = waiter is None
        if waiter is not None:
            share_wait = _SHARE_WAIT_S if deadline is None else min(_SHARE_WAIT_S, _span(deadline))
            _wait_for_owner(waiter, share_wait, cancel)


            if is_cancelled(cancel):
                raise FetchCancelled("The run was stopped.")
            hit = _cache_get(key)
            if hit is not None and len(hit.body) <= max_bytes:
                return hit




    try:
        if is_cancelled(cancel):
            raise FetchCancelled("The run was stopped.")
        host = _hostname(url)
        held = link_is_down(host)
        if held:
            where = f"to {host}" if host else ""
            raise NetworkUnreachable(
                f"The last {OFFLINE_STRIKES} requests {where} did not reach a server, so this one was "
                f"not sent. The agent retries in {held:.0f}s.")
        try:
            if polite:
                out = _send_politely(request, url, method, timeout, max_bytes, deadline, cancel,
                                     total_timeout, connect_timeout)
            else:
                out = _send_once(request, timeout, max_bytes, deadline, cancel, total_timeout,
                                 connect_timeout)
        except urllib.error.HTTPError:
            _note_reachable(host)
            raise
        except Exception as exc:  # noqa: BLE001
            if _never_reached_a_server(exc):
                _note_unreachable(host)
            _name_host(exc, host)
            raise
        _note_reachable(host)
        partial = any(str(k).lower() == "content-range" for k in (out.headers or {}))
        if owns_key and (not partial or request.get_header("Range")):







            _cache_put(key, out, cache_ttl)
    finally:
        if owns_key:
            _release(key)
    return out




_REFUSAL_WIRE_BYTES = 64 * 1024
_REFUSAL_TEXT_BYTES = 256 * 1024


def report_timing(request, response, started: float, wire_bytes: int) -> None:





    sink = current_timing_sink()
    if sink is None:
        return
    try:
        facts = dict(getattr(response, "timing", None) or {})
        facts.update(total_ms=round((time.perf_counter() - started) * 1000), resp_bytes=wire_bytes,
                     status_code=getattr(response, "status", None), method=request.get_method(),
                     x_cache=str(response.headers.get("X-Cache") or ""),
                     server_timing=str(response.headers.get("Server-Timing") or ""))
        sink(request.full_url, facts)
    except Exception:  # nosec B110
        pass


def _refusal_drained(exc: urllib.error.HTTPError, headers) -> urllib.error.HTTPError:




    promised = _declared_length(headers) if headers is not None else None
    if promised is None or promised > _REFUSAL_WIRE_BYTES or getattr(exc, "fp", None) is None:
        return exc
    try:
        raw = exc.read(promised) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    with contextlib.suppress(Exception):
        exc.close()
    return urllib.error.HTTPError(exc.url, exc.code, exc.msg, headers, io.BytesIO(raw))


def _refusal_readable(exc: urllib.error.HTTPError) -> urllib.error.HTTPError:









    headers = getattr(exc, "headers", None)
    encoding = str(headers.get("Content-Encoding") or "") if headers is not None else ""
    kind = encoding.strip().lower().split(",")[0].strip()
    if kind not in ("gzip", "x-gzip", "deflate"):
        return _refusal_drained(exc, headers)
    try:
        raw = exc.read(_REFUSAL_WIRE_BYTES) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    with contextlib.suppress(Exception):
        exc.close()
    text = raw
    for wbits in ((16 + zlib.MAX_WBITS,) if "gzip" in kind else (zlib.MAX_WBITS, -zlib.MAX_WBITS)):
        try:

            text = zlib.decompressobj(wbits).decompress(raw, _REFUSAL_TEXT_BYTES)
            break
        except zlib.error:
            continue
    plain = http.client.HTTPMessage()
    for key, value in headers.items():
        if key.lower() not in ("content-encoding", "content-length"):
            plain[key] = value
    return urllib.error.HTTPError(exc.url, exc.code, exc.msg, plain, io.BytesIO(text))


_CONTENT_RANGE = re.compile(r"\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", re.IGNORECASE)


def content_range(value: str) -> tuple[int, int, int] | None:

    match = _CONTENT_RANGE.fullmatch(value)
    if not match:
        return None
    try:
        start, end, size = map(int, match.groups())
    except ValueError:
        return None
    return (start, end, size) if start <= end < size else None


class _Kept:







    __slots__ = ("size", "body", "validator", "etag", "total", "best")

    def __init__(self):
        self.size = 0
        self.body = b""
        self.validator = ""
        self.etag = ""
        self.total = None
        self.best = 0

    def reset(self) -> None:
        self.size = 0
        self.body = b""
        self.validator = self.etag = ""
        self.total = None

    def version(self, headers, total: int | None) -> None:

        self.reset()
        etag = str(headers.get("etag") or "").strip()
        modified = str(headers.get("last-modified") or "").strip()
        self.etag = etag if etag and not etag.startswith("W/") else ""
        self.validator = self.etag or modified
        self.total = total

    def reached(self, size: int, body: bytes | None = None) -> None:
        self.best = max(self.best, size)
        if self.validator:
            self.size = size
            if body is not None:
                self.body = body

    def asking(self, request):

        again = copy.copy(request)
        again.headers = dict(request.headers)
        again.unredirected_hdrs = dict(request.unredirected_hdrs)
        again.add_header("Range", f"bytes={self.size}-")
        again.add_header("If-range", self.validator)
        again.add_header("Accept-encoding", "identity")
        return again

    def remaining(self, response, headers, promised: int | None) -> int | None:

        if getattr(response, "status", 200) != 206:
            self.reset()
            return promised
        total = self._range_total(headers)
        if total is None or total <= self.size or promised not in (None, total - self.size):
            self.reset()
            raise _Misaligned()
        self.total = total
        return total - self.size

    def _range_total(self, headers) -> int | None:
        if str(headers.get("content-encoding") or "identity").strip().lower() != "identity":
            return None
        span = content_range(str(headers.get("content-range") or ""))
        if span is None or span[0] != self.size or span[1] + 1 != span[2]:
            return None
        total = span[2]
        if self.total is not None and total != self.total:
            return None
        key = "etag" if self.etag else "last-modified"
        return total if str(headers.get(key) or "").strip() == self.validator else None



class _Misaligned(Exception):
    pass


def _send_once(request, timeout: float, max_bytes: int, deadline: float | None, cancel,
               budget: float | None = None, connect_timeout: float | None = None,
               kept: _Kept | None = None) -> Response:



    extra = {"connect_timeout": connect_timeout} if connect_timeout else {}
    plain = False
    received_range = ""
    prefix = b""
    started = time.perf_counter()

    report_stage("wait:" + (urllib.parse.urlsplit(request.full_url).hostname or ""))
    resuming = kept is not None and kept.size > 0
    try:
        with open_url(kept.asking(request) if resuming else request, timeout=timeout, **extra) as response:


            plain = str(response.headers.get("Content-Encoding") or "identity").strip().lower() == "identity"
            if request.has_header("Range"):
                received_range = str(response.headers.get("Content-Range") or "")
                if getattr(response, "status", None) == 206 and not received_range:
                    raise FetchTruncated("The partial response has no Content-Range.")
                if received_range and not plain:
                    raise FetchTruncated("The server compressed a byte range.")
            promised = _declared_length(response.headers)
            if resuming:
                promised = kept.remaining(response, {k.lower(): v for k, v in response.headers.items()}, promised)
                prefix = kept.body
                max_bytes -= len(prefix)
            if kept is not None and not prefix and request.get_method() == "GET" and plain:
                kept.version({k.lower(): v for k, v in response.headers.items()}, promised)
            if (promised is not None and promised > max_bytes
                    and request.get_method() != "HEAD"):


                raise FetchTooLarge(
                    f"The server says the answer is {promised} bytes, over the {max_bytes} bytes "
                    "this tool reads. Less of it, or a narrower area, fits.")




            host = _host_of(request)
            if promised is not None and budget and request.get_method() != "HEAD":
                needed = seconds_to_transfer(promised, host)
                if needed is not None and needed > budget:
                    rate = link_kbps(host) or 0.0
                    raise FetchTooSlow(
                        f"The answer is {promised / (1024 * 1024):.0f} MB and {host} has been "
                        f"delivering {rate:.0f} kB/s, so it needs about {needed / 60:.0f} minutes, over "
                        f"the {budget:.0f} seconds this call has. A smaller area, a filtered "
                        "extract, or a lower resolution fits.")



            reading_from = time.perf_counter()
            body = read_bounded(response, max_bytes, deadline, cancel, budget,
                                progress=current_progress_sink(), expected=promised, host=host, offset=len(prefix))
            if prefix and len(body) > promised:
                kept.reset()
                raise _Misaligned()





            note_transfer(len(body), time.perf_counter() - reading_from, host)
            wire_bytes = len(body)
            headers = {k.lower(): v for k, v in response.headers.items()}





            if promised is not None and len(body) < promised and request.get_method() != "HEAD":
                cut = FetchTruncated(
                    f"The download stopped after {len(body)} of the {promised} bytes the server "
                    "said it was sending. The connection dropped.")
                cut.received = prefix + body if plain else b""
                if kept is not None and plain:
                    kept.reached(len(cut.received), cut.received)
                raise cut
            if prefix:
                body = prefix + body
                headers.pop("content-range", None)
                headers["content-length"] = str(len(body))
                wire_bytes = len(body)
            inflated = body if prefix else _inflate(body, headers.get("content-encoding", ""), max_bytes)
            if inflated is not body:


                headers.pop("content-encoding", None)
                headers["content-length"] = str(len(inflated))
            body = inflated
            report_timing(request, response, started, wire_bytes)
            return Response(body, headers, response.geturl())
    except urllib.error.HTTPError as exc:
        exc = _refusal_readable(exc)
        if exc.code == 407:


            raise urllib.error.HTTPError(
                exc.url, exc.code,
                "The network proxy asked for credentials that were not accepted. "
                "QGIS Settings > Options > Network holds the user name and password.",
                exc.headers, None) from exc
        raise exc
    except urllib.error.URLError as exc:
        with contextlib.suppress(AttributeError, TypeError):
            exc.received = getattr(exc, "received", b"") if plain else b""
            exc.content_range = received_range
        raise _explain_url_error(exc) from exc
    except (http.client.HTTPException, OSError) as exc:


        if _is_drop(exc) or _stalled(exc):
            dropped = _dropped(request.full_url, exc)
            dropped.received = prefix + getattr(exc, "received", b"") if plain else b""
            dropped.content_range = received_range
            if kept is not None and plain:
                kept.reached(len(dropped.received), dropped.received)
            raise dropped from exc
        raise








TRANSPORT_RETRY_MAX = 2
TRANSPORT_RETRY_BASE_S = 2.0


_S3_GLOBAL_HOST = "s3.amazonaws.com"
_S3_REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d{1,2}")


def s3_regional_url(url: str, error) -> str | None:










    if getattr(error, "code", None) != 400:
        return None
    try:
        region = str(error.headers.get("x-amz-bucket-region") or "").strip().lower()
    except Exception:  # noqa: BLE001
        return None
    if not _S3_REGION.fullmatch(region):
        return None
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == _S3_GLOBAL_HOST:
        regional = f"s3.{region}.amazonaws.com"
    elif host.endswith("." + _S3_GLOBAL_HOST):
        regional = f"{host[:-len(_S3_GLOBAL_HOST)]}s3.{region}.amazonaws.com"
    else:
        return None
    return urllib.parse.urlunsplit((parts.scheme, regional, parts.path, parts.query, parts.fragment))


def _send_politely(request, url: str, method: str, timeout: float, max_bytes: int,
                   deadline: float | None, cancel, budget: float | None = None,
                   connect_timeout: float | None = None, send=None) -> Response:








    host = urllib.parse.urlparse(url).hostname or ""
    gate = _gate(host)
    idempotent = method in ("GET", "HEAD")

    refusals = retry_numbers()
    retries = refusals["retry_max"] if idempotent else 0
    transport_max = int(tuning.limit("net", "retry_max", TRANSPORT_RETRY_MAX))
    transport_base = float(tuning.number("net", "retry_base_s", TRANSPORT_RETRY_BASE_S))
    attempt = dropped = stalled = 0
    backoff = 0.0
    regional = None


    kept = _Kept() if method == "GET" and not request.has_header("Range") else None
    while True:




        _pause(backoff, cancel, deadline)
        backoff = 0.0
        gate.hold(cancel, deadline)
        try:
            wait = gate.reserve()
            try:
                _pause(wait, cancel, deadline)
            except BaseException:
                gate.refund()
                raise
            try:
                reached = kept.best if kept else 0
                out = (send or _send_once)(request, timeout, max_bytes, deadline, cancel, budget, connect_timeout,
                                           *((kept,) if kept else ()))
            except _Misaligned:
                continue
            except urllib.error.HTTPError as exc:
                regional = s3_regional_url(url, exc)
                if regional:
                    with contextlib.suppress(Exception):
                        exc.close()
                    break
                if exc.code == 416 and kept is not None and kept.size > 0:

                    with contextlib.suppress(Exception):
                        exc.close()
                    kept.reset()
                    continue
                if exc.code not in RETRY_CODES:
                    raise
                delay = _refusal_delay(exc, attempt)
                gate.penalise(delay)
                if attempt >= retries or delay > refusals["max_wait_s"]:
                    raise _budget_spent(url, host, exc, attempt + 1, delay) from exc



                with contextlib.suppress(Exception):
                    exc.close()
                gate.retried()
                attempt += 1
                _pause(delay, cancel, deadline)
                continue
            except urllib.error.URLError as exc:
                if not (idempotent and dropped < 3 * transport_max and _transient(exc)):
                    raise
                progressed = kept is not None and kept.best > reached
                if not progressed and stalled >= transport_max:
                    raise
# nosec B311
                delay = transport_base * (2 ** stalled) + random.uniform(0.0, RETRY_JITTER_S)  # nosec B311
                if deadline is not None and time.monotonic() + delay >= deadline:
                    raise
                dropped += 1
                stalled += 0 if progressed else 1
                log_warning(f"{host}: {exc.reason}; asking again in {delay:.1f}s ({dropped}/{transport_max})")
                backoff = delay
                continue
            gate.recovered()
            return out
        finally:
            gate.free()



    moved = urllib.request.Request(regional, data=request.data, method=method,
                                   headers={k: v for k, v in request.header_items() if k.lower() != "host"})
    return _send_politely(moved, regional, method, timeout, max_bytes, deadline, cancel, budget,
                          connect_timeout, send)


def fetch_to_file(request, path: str, *, timeout: float, max_bytes: int, total_timeout: float | None = None,
                  cancel=None, polite: bool = True, connect_timeout: float | None = None) -> Streamed:













    _warn_if_on_main_thread()
    ceiling = limits.current("MAX_STREAM_BYTES")
    max_bytes = int(max_bytes) if max_bytes and max_bytes > 0 else ceiling
    max_bytes = min(max_bytes, ceiling)
    if not isinstance(request, urllib.request.Request):
        request = urllib.request.Request(str(request))
    url = request.full_url
    method = request.get_method()
    refusal = withdrawn_reason(urllib.parse.urlsplit(url).hostname or "")
    if refusal:
        raise FetchWithdrawn(refusal)
    if not request.has_header("User-agent"):
        request.add_header("User-agent", USER_AGENT)
    if not request.has_header("Accept-encoding"):
        request.add_header("Accept-encoding", "gzip, deflate")
    deadline = time.monotonic() + total_timeout if total_timeout else None
    if is_cancelled(cancel):
        raise FetchCancelled("The run was stopped.")
    host = _hostname(url)
    held = link_is_down(host)
    if held:
        where = f"to {host}" if host else ""
        raise NetworkUnreachable(
            f"The last {OFFLINE_STRIKES} requests {where} did not reach a server, so this one was "
            f"not sent. The agent retries in {held:.0f}s.")

    def send(req, timeout_s, cap, until, stop, budget=None, connect_s=None, kept=None):
        return _send_to_file(req, path, timeout_s, cap, until, stop, budget, connect_s, kept)

    try:
        if polite:
            out = _send_politely(request, url, method, timeout, max_bytes, deadline, cancel,
                                 total_timeout, connect_timeout, send=send)
        else:
            out = send(request, timeout, max_bytes, deadline, cancel, total_timeout, connect_timeout)
    except urllib.error.HTTPError:
        _note_reachable(host)
        _drop_part(path)
        raise
    except Exception as exc:  # noqa: BLE001
        if _never_reached_a_server(exc):
            _note_unreachable(host)


        _name_host(exc, host)
        _drop_part(path)
        raise
    except BaseException:
        _drop_part(path)
        raise
    _note_reachable(host)
    return out


def _drop_part(path: str) -> None:

    with contextlib.suppress(OSError):
        os.remove(f"{path}.part")


def _send_to_file(request, path: str, timeout: float, max_bytes: int, deadline: float | None, cancel,
                  budget: float | None = None, connect_timeout: float | None = None,
                  kept: _Kept | None = None) -> Streamed:


    part = f"{path}.part"
    try:
        return _stream_once(request, path, part, timeout, max_bytes, deadline, cancel, budget, connect_timeout, kept)
    except BaseException:
        if kept is not None and kept.size > 0:
            on_disk = os.path.getsize(part) if os.path.exists(part) else 0
            if on_disk == kept.size:
                raise
            kept.reset()
        with contextlib.suppress(OSError):
            os.remove(part)
        raise


def _tell_progress(progress, done: int, expected: int | None) -> None:
    if progress is not None:
        with contextlib.suppress(Exception):
            progress(done, expected)


def _stream_once(request, path: str, part: str, timeout: float, max_bytes: int, deadline: float | None, cancel,
                 budget: float | None, connect_timeout: float | None, kept: _Kept | None = None) -> Streamed:
    extra = {"connect_timeout": connect_timeout} if connect_timeout else {}
    started = time.perf_counter()
    resuming = kept is not None and kept.size > 0
    try:
        with open_url(kept.asking(request) if resuming else request, timeout=timeout, **extra) as response:
            promised = _declared_length(response.headers)
            headers = {k.lower(): v for k, v in response.headers.items()}
            start = 0
            if resuming:
                promised = kept.remaining(response, headers, promised)
                start = kept.size
            plain = not headers.get("content-encoding") or headers["content-encoding"].strip().lower() == "identity"
            if kept is not None and not start and plain and request.get_method() == "GET":
                kept.version(headers, promised)
            folder = os.path.dirname(os.path.abspath(path))
            room = room_to_write(folder)
            cap = max_bytes - start
            if room is not None:
                cap = min(cap, room)
            if cap <= 0:
                raise FetchTooLarge(disk_full_sentence(folder) + " Nothing was written.")

            on_disk = room is not None and room < max_bytes - start
            if promised is not None and promised > cap:
                raise FetchTooLarge(
                    f"The server says the answer is {promised / (1024 ** 2):,.0f} MB, over the "
                    f"{cap / (1024 ** 2):,.0f} MB this load may write"
                    + (" on this disk now." if on_disk else ".") + " Less of it fits.")
            host = _host_of(request)
            if promised is not None and budget:
                needed = seconds_to_transfer(promised, host)
                if needed is not None and needed > budget:
                    raise FetchTooSlow(
                        f"The answer is {promised / (1024 * 1024):.0f} MB and {host} has been "
                        f"delivering {link_kbps(host) or 0.0:.0f} kB/s, so it needs about {needed / 60:.0f} "
                        f"minutes, over the {budget:.0f} seconds this call has. A smaller area fits.")
            inflater = _StreamInflater(headers.get("content-encoding", ""), cap,
                                       " " + disk_full_sentence(folder) if on_disk else "")
            reader = getattr(response, "read1", None) or response.read
            wire = 0
            reading_from = time.perf_counter()

            progress = current_progress_sink()
            with open(part, "ab" if start else "wb") as handle:
                while True:
                    if is_cancelled(cancel):
                        raise FetchCancelled("The run was stopped.")
                    if deadline is not None and time.monotonic() > deadline:
                        allowed = f"{budget:g}" if budget else "allotted"
                        raise _late(f"The download took longer than the {allowed}s allowed: "
                                    f"{_arrived(wire, time.perf_counter() - reading_from)}.",
                                    wire, time.perf_counter() - reading_from)
                    try:
                        block = reader(CHUNK)
                    except (socket.timeout, TimeoutError) as stall:
                        stall.mid_body = True
                        raise
                    if not block:
                        break
                    wire += len(block)
                    if start and wire > promised:
                        kept.reset()
                        raise _Misaligned()
                    inflater.write(block, handle)
                    if kept is not None and plain:
                        kept.reached(start + inflater.written)
                    _tell_progress(progress, start + wire, None if promised is None else start + promised)
                    slow = _pace_refusal(wire, promised, time.perf_counter() - reading_from, deadline, budget,
                                         host)
                    if slow is not None:
                        raise slow
                inflater.close(handle)
            note_transfer(wire, time.perf_counter() - reading_from, host)
            if promised is not None and wire < promised:
                raise FetchTruncated(
                    f"The download stopped after {wire} of the {promised} bytes the server "
                    "said it was sending. The connection dropped.")
            if inflater.inflated:
                headers.pop("content-encoding", None)
            headers["content-length"] = str(start + inflater.written)
            if start:
                headers.pop("content-range", None)
            try:


                retry_file_op(os.replace, part, path)
            except PermissionError as exc:
                raise PermissionError(
                    exc.errno, f"The download finished but could not replace {path}: another program holds "
                    f"that file open ({exc.strerror or exc}); another name avoids it.") from exc
            report_timing(request, response, started, wire)
            return Streamed(path, start + inflater.written, start + wire, headers, response.geturl())
    except urllib.error.HTTPError as exc:
        exc = _refusal_readable(exc)
        if exc.code == 407:
            raise urllib.error.HTTPError(
                exc.url, exc.code,
                "The network proxy asked for credentials that were not accepted. "
                "QGIS Settings > Options > Network holds the user name and password.",
                exc.headers, None) from exc
        raise exc
    except urllib.error.URLError as exc:
        raise _explain_url_error(exc) from exc
    except (http.client.HTTPException, OSError) as exc:
        if _is_drop(exc) or _stalled(exc):
            raise _dropped(request.full_url, exc) from exc
        raise


def _wait_for_owner(event: threading.Event, seconds: float, cancel) -> None:





    end = time.monotonic() + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:
            return
        if is_cancelled(cancel):
            return
        if event.wait(min(left, _TICK)):
            return


def _join_or_own(key: str):

    with _CACHE_LOCK:
        event = _INFLIGHT.get(key)
        if event is None:
            _INFLIGHT[key] = threading.Event()
            return None
        return event


def _release(key: str) -> None:
    with _CACHE_LOCK:
        event = _INFLIGHT.pop(key, None)
    if event is not None:
        event.set()





HEAD_START_S = 2.5


class _NotNeeded(Exception):
    pass


def race(attempts, *, workers: int | None = None, stagger: float | None = None):
















    import concurrent.futures

    attempts = list(attempts)
    if not attempts:
        return None, None, []
    if len(attempts) == 1:
        label, call = attempts[0]
        try:
            return label, call(), []
        except FetchCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            return None, None, [f"{label}: {exc}"]

    state = {"failed": 0, "won": False}
    ready = threading.Condition()



    parent_cancel = current_cancel_check()

    if stagger is None:
        stagger = tuning.threshold("net_head_start_s", HEAD_START_S, 0.5, 10.0)

    def staggered(index: int, call):
        set_cancel_check(parent_cancel)
        try:
            return _staggered(index, call)
        finally:
            set_cancel_check(None)

    def _staggered(index: int, call):



        if index and stagger > 0:
            end = time.monotonic() + stagger * index
            with ready:
                while not state["won"] and state["failed"] < index:
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    ready.wait(left)
                if state["won"]:
                    raise _NotNeeded(f"a mirror ahead of {index} answered first")
            if is_cancelled(parent_cancel):
                raise _NotNeeded("the run was stopped before this mirror was asked")
        try:
            value = call()
        except BaseException:
            with ready:
                state["failed"] += 1
                ready.notify_all()
            raise
        with ready:


            state["won"] = True
            ready.notify_all()
        return value

    errors: list[str] = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers or len(attempts))
    futures = {pool.submit(staggered, i, call): label for i, (label, call) in enumerate(attempts)}
    winner_label, winner = None, None
    try:
        for future in concurrent.futures.as_completed(futures):
            label = futures[future]
            try:
                value = future.result()
            except _NotNeeded:
                continue
            except FetchCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{label}: {exc}")
                continue
            winner_label, winner = label, value
            break
    finally:
        with ready:
            state["won"] = True
            ready.notify_all()
        for future in futures:
            future.cancel()


        pool.shutdown(wait=False)
    return winner_label, winner, errors


def _warn_if_on_main_thread() -> None:









    try:
        from .background import on_main_thread

        if not on_main_thread():
            return
        from qgis.core import QgsApplication

        if QgsApplication.instance() is None:
            return
    except Exception:  # noqa: BLE001
        return
    log_warning("net.fetch called on the Qt main thread: QGIS is blocked for the "
                "length of this request. The tool should declare background=True.")
