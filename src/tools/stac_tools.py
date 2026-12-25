# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import calendar
import contextlib
import hashlib
import json
import os
import posixpath
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from qgis.core import (
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsVectorTileLayer,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP

from ..core import (
    accounts,
    accounts_cdse,
    data_date,
    dataset_docs,
    geodata_rules,
    ground,
    limits,
    link_vault,
    net,
    read_clock,
    tuning,
    vector_tile_scale,
    vsi,
)
from ..core.background import run_on_main_thread, still_awaited, take
from ..core.context_layers import canvas_bbox_4326
from ..core.crs_ref import crs_ref
from ..core.data_date import from_range
from ..core.host_platform import remove_tree, retry_file_op
from ..core.links import open_data_hosts
from ..core.logger import log_warning
from ..core.output_paths import file_stem
from ..core.policy import AGENT_TMP_DIR, PRIVATE_DIR_MODE, create_managed_temp_dir
from ..core.provider_uri import encode_tile_url
from ..core.settings import Settings
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from ..core.vsi import thread_options
from . import pmtiles_directory, volume_guard
from ._layers import error_summary
from .crs_at_load import normalise_crs
from .data_common import built_here, raster_variables, worker_options
from .elevation_style import apply_elevation_style, elevation_stretch



_DEFAULT_STAC_ROOT = "https://planetarycomputer.microsoft.com/api/stac/v1"
_PC_SIGN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"

_STAC_GET_TIMEOUT = 20
_SIGN_TIMEOUT = 15
_MAX_RESPONSE_SIZE = 8 * 1024 * 1024
_TOTAL_TIMEOUT_FACTOR = 3
_CACHE_STAC_S = 600


_RASTER_MEDIA_HINTS = ("geotiff", "image/tiff")



_COG_PROFILE_HINT = "cloud-optimized"





_PMTILES_MAGIC = b"PMTiles"
_PMTILES_VERSION = 3

_PMTILES_MAX_ZOOM_OFFSET = 101
_PMTILES_PROBE_BYTES = 16 * 1024
_PMTILES_PROBE_TIMEOUT = 20

_PMTILES_BUILD_TIMEOUT = 20





_PMTILES_MAX_AREA_KM2 = 400.0




_PMTILES_MAX_EXTRACT_BYTES = 16 * 1024 * 1024



_PMTILES_EXTRACT_ZOOM = 14

_PMTILES_LAYERS_TRIED = 3


_PMTILES_ADD_TIMEOUT = 30







_PMTILES_BLOCK_TILES = 8
_PMTILES_BLOCK_INSET = 1e-7


_PMTILES_LIFTED_CLOCK_SHARE = 0.75

_PMTILES_UNREAD_SHOWN = 12



_NOT_AWAITED = tool_error("The call this layer was built for had already ended; the layer was not added.",
                          "TIMEOUT")


def register_stac_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="add_cog_layer",
        danger="write",
        own_area_rule=True, loads_source=True, check_shape="arrives",
        label=QT_TRANSLATE_NOOP("AIAgent", "Add the raster[ {name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "name": {"type": "string"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
            },
            "required": ["url"],
        },
        handler=_add_cog_layer,
        background=True,
    ))

    registry.register(Tool(
        name="add_stac_layer",
        danger="write",
        own_area_rule=True,
        label=QT_TRANSLATE_NOOP("AIAgent", "Add the satellite image[ {name}]"),
        input_schema={
            "type": "object",
            "properties": {
                "item_url": {"type": "string"},
                "stac_url": {"type": "string"},
                "collection": {"type": "string"},
                "item_id": {"type": "string"},
                "asset": {
                    "type": "string",
                },
                "name": {"type": "string"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
            },
            "required": [],
        },
        handler=_add_stac_layer,
        background=True,
    ))






def _stac_get(url: str, timeout: int = _STAC_GET_TIMEOUT):
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ValueError("STAC URL must use http or https")
    req = urllib.request.Request(
        url,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )



    ttl = 0.0 if url.startswith(_PC_SIGN_URL.rsplit("/", 1)[0] + "/") else _CACHE_STAC_S
    raw = net.fetch(req, timeout=timeout, max_bytes=_MAX_RESPONSE_SIZE,
                    total_timeout=timeout * _TOTAL_TIMEOUT_FACTOR, cache_ttl=ttl).body
    return json.loads(raw)


def _stac_root(args: dict) -> str:
    return (args.get("stac_url") or _DEFAULT_STAC_ROOT).rstrip("/")


def _has_sas_token(url: str) -> bool:








    query = urllib.parse.urlsplit(url or "").query
    if not query:
        return False
    keys = {k.lower() for k in urllib.parse.parse_qs(query, keep_blank_values=True)}
    return "sig" in keys


_PC_BLOB_HOST = "blob.core.windows.net"


def _public_blob_hosts() -> frozenset:






    return frozenset(open_data_hosts())


def _sign_pc_href(url: str) -> tuple[str, str | None]:








    host = (urllib.parse.urlsplit(url or "").hostname or "").lower().rstrip(".")
    if not (host == _PC_BLOB_HOST or host.endswith("." + _PC_BLOB_HOST)) or _has_sas_token(url):
        return url, None
    if host in _public_blob_hosts():
        return url, None
    account = host.split(".", 1)[0]
    container = urllib.parse.urlsplit(url).path.lstrip("/").split("/", 1)[0]
    token = _pc_container_token(account, container) if container else None
    if token:
        return f"{url}{'&' if '?' in url else '?'}{token}", None
    for attempt in range(2):
        try:
            sign_url = f"{_PC_SIGN_URL}?href={urllib.parse.quote(url, safe='')}"
            signed = _stac_get(sign_url, timeout=_SIGN_TIMEOUT).get("href")
            if signed:
                return signed, None
        except (urllib.error.URLError, OSError, ValueError):
            pass
        if attempt == 0:
            time.sleep(1.0)
    return url, _PC_SIGN_FAILED


_PC_SIGN_FAILED = ("Planetary Computer did not sign this asset, so it was requested unsigned "
                   "and refused (HTTP 409). Signing often works on the next call.")



_PC_TOKENS: dict[tuple[str, str], tuple[str, float]] = {}
_PC_TOKENS_LOCK = threading.Lock()
_PC_TOKEN_MARGIN_S = 300


def _pc_container_token(account: str, container: str) -> str | None:

    sign = _PC_SIGN_URL
    if not sign.endswith("/sign"):
        return None
    key = (account, container)
    with _PC_TOKENS_LOCK:
        cached = _PC_TOKENS.get(key)
        if cached and cached[1] - _PC_TOKEN_MARGIN_S > time.time():
            return cached[0]
        try:
            payload = _stac_get(f"{sign[:-len('/sign')]}/token/{account}/{container}",
                                timeout=_SIGN_TIMEOUT)
            token = payload.get("token")
            expiry = payload.get("msft:expiry") or ""
            expires = calendar.timegm(time.strptime(expiry[:19], "%Y-%m-%dT%H:%M:%S"))
        except (urllib.error.URLError, OSError, ValueError, TypeError, AttributeError):
            return None
        if not token or "sig=" not in token:
            return None
        _PC_TOKENS[key] = (token, expires)
        return token




def _needs_backend_signing(url: str) -> bool:

    lowered = (url or "").strip()
    if lowered.startswith(tuple(geodata_rules.rule("stac", "signed_prefixes"))):
        return True
    parts = urllib.parse.urlsplit(lowered)
    if parts.scheme != "https":
        return False
    host = (parts.hostname or "").lower().rstrip(".")

    return host in geodata_rules.rule("stac", "signed_hosts") or any(
        host == suffix.lstrip(".") or host.endswith("." + suffix.lstrip("."))
        for suffix in geodata_rules.rule("stac", "signed_suffixes") if suffix.lstrip("."))


def _streamed_driver_refusal(source: str, url: str) -> str | None:




    if not str(source).startswith("/vsicurl/"):
        return None
    from osgeo import gdal

    try:
        dataset = gdal.OpenEx(source, gdal.OF_RASTER)
    except RuntimeError:
        dataset = None
    if dataset is None:
        return None
    driver = dataset.GetDriver().ShortName
    dataset = None
    return vsi.streamed_driver_refusal(driver, url)


def _backend_sign_url() -> str:


    parts = urllib.parse.urlsplit(Settings().server_url)
    scheme = "http" if parts.scheme == "ws" else "https"
    return f"{scheme}://{parts.netloc}/eodata/sign"


def _sign_backend_href(url: str) -> tuple[str, str | None, int]:








    key = Settings().activation_key
    if not key:
        return url, "This asset needs a signed address; sign in to AI Agent first", 0
    try:
        request = urllib.request.Request(
            f"{_backend_sign_url()}?href={urllib.parse.quote(url, safe='')}",
            headers={"Accept": "application/json",
                     "Authorization": f"Bearer {key}"},
        )
        raw = net.fetch(request, timeout=_SIGN_TIMEOUT, max_bytes=_MAX_RESPONSE_SIZE,
                        total_timeout=_SIGN_TIMEOUT * _TOTAL_TIMEOUT_FACTOR).body
        signed = (json.loads(raw) or {}).get("href")
        if signed:
            return signed, None, 200
        return url, "Signing this asset address failed, the layer may not load", 0
    except urllib.error.HTTPError as exc:


        log_warning(f"eodata signing refused: HTTP {exc.code}")
        try:
            said = str((json.loads(exc.read(4096) or b"{}") or {}).get("error") or "")
        except (OSError, ValueError, AttributeError):
            said = ""
        return url, said or "Signing this asset address failed, the layer may not load", exc.code
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log_warning(f"eodata signing failed: {exc}")
        return url, "Signing this asset address failed, the layer may not load", 0


def _public_s3_https(url: str) -> str:














    if not url.startswith("s3://"):
        return url
    bucket, _, key = url[len("s3://"):].partition("/")
    if not bucket or not key:
        return url
    return f"https://{bucket}.s3.amazonaws.com/{urllib.parse.quote(key)}"


def _signed_href(url: str) -> tuple[str, str | dict | None]:



    if _needs_backend_signing(url):
        signed, note, status = _sign_backend_href(url)
        if status in (429, 503) and accounts.provider_of(url):
            card = accounts.spent(url, note or "", f"Load {url.rsplit('/', 1)[-1]} with your account")
            return (url, None) if card is None else (url, card)
        return signed, note
    return _sign_pc_href(_public_s3_https(url))


def _raster_built_here(source: str, name: str):
















    vsi.apply_persistent()
    host = urllib.parse.urlsplit(source.replace("/vsicurl/", "", 1)).hostname
    if host:
        net.report_stage("wait:" + host)
    return built_here(lambda: QgsRasterLayer(source, name, "gdal", worker_options(QgsRasterLayer)))














_ONE_SHOT_PATH = "/eodata/file"

_ONE_SHOT_MAX_BYTES = 128 * 1024 * 1024
_ONE_SHOT_TIMEOUT = 60







def _one_shot(key: str, shipped: int, low: int, high: int) -> int:
    return tuning.threshold(f"one_shot_{key}", shipped, low, high)


_ONE_SHOT_RETRY_BASE_S = 1.0
_ONE_SHOT_RETRY_CODES = (429, 500, 502, 503, 504)
_ONE_SHOT_LOCKS = tuple(threading.Lock() for _ in range(32))


def _is_one_shot_result(url: str) -> bool:

    try:
        return urllib.parse.urlsplit(url).path == _ONE_SHOT_PATH
    except ValueError:
        return False


def _one_shot_part_paths(url: str) -> tuple[str, str]:


    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    token = (query.get("t") or [url])[0]
    key = hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
    folder = os.path.join(AGENT_TMP_DIR, "eodata-parts")
    os.makedirs(folder, mode=PRIVATE_DIR_MODE, exist_ok=True)
    return os.path.join(folder, f"{key}.part"), os.path.join(folder, f"{key}.json")


def _piece_size(given: str, at: int, end: int, total: int | None) -> int:

    span = net.content_range(given)
    if span is None or (total is not None and span[2] != total) or span[:2] != (at, min(end, span[2] - 1)):
        raise net.FetchTruncated(f"The server did not return the requested bytes {at} to {end} of the file.")
    return span[2]


def _piece_worth_asking_again(exc: BaseException) -> bool:

    if isinstance(exc, (net.FetchCancelled, net.FetchTooLarge, net.FetchTooSlow, net.FetchWithdrawn,
                        net.LocalUrlRefused)):
        return False
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _ONE_SHOT_RETRY_CODES
    return isinstance(exc, (net.FetchDropped, net.FetchDeadline)) or bool(net.describe_failure(exc))


def _read_piece(ask, start: int, end: int, stopped, total: int | None = None) -> tuple[bytes, dict, int]:









    have = b""
    stalls = asks = 0
    while True:
        if stopped():
            raise net.FetchCancelled("The run was stopped.")
        asks += 1
        at = start + len(have)
        try:
            answer = ask(at, end)
        except Exception as exc:
            if not _piece_worth_asking_again(exc):
                raise
            got = getattr(exc, "received", b"") or b""
            given = getattr(exc, "content_range", "")
            if got and given:
                total = _piece_size(given, at, end, total)
                if len(got) >= min(total, end + 1) - at:
                    raise
                have += got
            else:
                got = b""
            stalls = 0 if got else stalls + 1
            if stalls >= _one_shot("piece_stalls", 3, 1, 20) or asks >= _one_shot("piece_asks", 10, 1, 60):
                raise net.FetchDropped(
                    f"The download was cut {asks} times on bytes {start} to {end} of the file, the last "
                    f"time with {len(have)} of those {end - start + 1} bytes in hand: {exc}",
                    getattr(exc, "host", "")) from exc
            delay = 0.0 if got else _ONE_SHOT_RETRY_BASE_S * 2 ** (stalls - 1)
            log_warning(f"Result download: bytes {at} to {end} stopped after {len(got)} ({exc}); "
                        f"asking again from byte {start + len(have)} in {delay:.0f} s "
                        f"(try {asks + 1} of at most {_one_shot('piece_asks', 10, 1, 60)}).")
            waited_until = time.monotonic() + delay
            while time.monotonic() < waited_until:
                if stopped():
                    raise net.FetchCancelled("The run was stopped.") from exc
                time.sleep(min(0.2, max(0.0, waited_until - time.monotonic())))
            continue
        headers = {str(k): str(v) for k, v in (answer.headers or {}).items()}
        given = next((v for k, v in headers.items() if k.lower() == "content-range"), None)
        if given is None and start == 0 and (total is None or len(answer.body) == total):

            return answer.body, headers, len(answer.body)
        total = _piece_size(given or "", at, end, total)
        expected = min(total, end + 1) - at
        if len(answer.body) != expected:
            raise net.FetchTruncated(f"The server sent {len(answer.body)} of {expected} bytes of a piece.")
        return have + answer.body, headers, total


def _download_one_shot(url: str, polite: bool) -> tuple[str, dict]:

    part, _record_path = _one_shot_part_paths(url)
    lock = _ONE_SHOT_LOCKS[int(os.path.basename(part).split(".")[0], 16) % len(_ONE_SHOT_LOCKS)]
    cancel = net.current_cancel_check()
    while not lock.acquire(timeout=0.2):
        if net.is_cancelled(cancel):
            raise net.FetchCancelled("The run was stopped.")
    try:
        downloaded, headers = _download_one_shot_parts(url, polite)
        path = os.path.join(create_managed_temp_dir("eodata"), "result")
        retry_file_op(os.replace, downloaded, path)
        return path, headers
    finally:
        lock.release()


def _download_one_shot_parts(url: str, polite: bool) -> tuple[str, dict]:








    import concurrent.futures

    part, record_path = _one_shot_part_paths(url)
    piece_bytes = _one_shot("piece_bytes", 1024 * 1024, 64 * 1024, 16 * 1024 * 1024)


    cancel = net.current_cancel_check()
    gave_up = threading.Event()

    def stopped() -> bool:
        return gave_up.is_set() or net.is_cancelled(cancel)

    try:
        with open(record_path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        record = {}
    if not (isinstance(record, dict) and record.get("version") == 2
            and isinstance(record.get("total"), int) and 0 < record["total"] <= _ONE_SHOT_MAX_BYTES
            and isinstance(record.get("done"), list) and all(type(i) is int for i in record["done"])
            and isinstance(record.get("headers"), dict) and record.get("piece") == piece_bytes
            and os.path.exists(part) and os.path.getsize(part) == record["total"]):
        record = {}

    def ask(start: int, end: int, whole: bool = False):
        request = urllib.request.Request(url, headers={
            "Range": f"bytes={start}-{end}",

            "Accept-encoding": "identity"})



        return net.fetch(request, timeout=_ONE_SHOT_TIMEOUT,
                         max_bytes=_ONE_SHOT_MAX_BYTES if whole else end - start + 1,
                         total_timeout=_ONE_SHOT_TIMEOUT * (_TOTAL_TIMEOUT_FACTOR if whole else 2),
                         polite=polite, cancel=stopped)

    if not record:
        body, headers, total = _read_piece(lambda at, end: ask(at, end, whole=True), 0, piece_bytes - 1, stopped)
        if total > _ONE_SHOT_MAX_BYTES:
            raise net.FetchTooLarge(f"The file is {total} bytes, over the {_ONE_SHOT_MAX_BYTES} bytes this tool reads.")
        if total == len(body):
            with contextlib.suppress(FileNotFoundError):
                os.remove(record_path)
            with open(part, "wb") as handle:
                handle.write(body)
            return part, headers
        with open(part, "wb") as handle:
            handle.truncate(total)
            handle.seek(0)
            handle.write(body)
        record = {"version": 2, "total": total, "done": [0], "headers": headers, "piece": piece_bytes}
        with open(record_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
    total = record["total"]
    done = set(record.get("done") or [])
    missing = [i for i in range(max(1, -(-total // piece_bytes))) if i not in done]
    lock = threading.Lock()
    failures: list[BaseException] = []

    def piece(index: int) -> None:
        start = index * piece_bytes
        end = min(total, start + piece_bytes) - 1
        try:
            body, _, _ = _read_piece(ask, start, end, stopped, total)
            with lock:
                with open(part, "r+b") as handle:
                    handle.seek(start)
                    handle.write(body)
                record["done"].append(index)
                with open(record_path, "w", encoding="utf-8") as handle:
                    json.dump(record, handle)
        except BaseException as exc:
            with lock:
                if not gave_up.is_set():
                    failures.append(exc)
                    gave_up.set()
            raise

    if missing:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=_one_shot("streams", 2, 1, 8))
        try:
            futures = [pool.submit(piece, i) for i in missing]
            concurrent.futures.wait(futures, return_when=concurrent.futures.FIRST_EXCEPTION)
        finally:


            pool.shutdown(wait=True, cancel_futures=True)
        if failures:
            failure = failures[0]
            with lock:
                kept = sum(min(total, (i + 1) * piece_bytes) - i * piece_bytes
                           for i in record.get("done") or [])
            if isinstance(failure, net.FetchDropped) and kept:
                raise net.FetchDropped(f"{failure} {kept} of the file's {total} bytes are kept on this "
                                       "computer, and the same url asks only for the rest.",
                                       getattr(failure, "host", "")) from failure
            raise failure
        for future in futures:
            future.result()
    with contextlib.suppress(OSError):
        os.remove(record_path)
    return part, record["headers"]


def _localise_one_shot(url: str, name: str | None) -> dict | None:






    if not _is_one_shot_result(url):
        return None
    return add_raster_downloaded(url, name, polite=False, one_shot=True)


def _declare_nan_nodata(path: str) -> None:








    try:
        from osgeo import gdal
    except ImportError:  # nosec B110
        return
    try:
        dataset = gdal.Open(path, gdal.GA_Update)
        if dataset is None:
            return
        for index in range(1, dataset.RasterCount + 1):
            band = dataset.GetRasterBand(index)
            if band.DataType in (gdal.GDT_Float32, gdal.GDT_Float64) and band.GetNoDataValue() is None:
                band.SetNoDataValue(float("nan"))
        del dataset
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Downloaded raster: nodata not declared: {exc}")


def add_raster_downloaded(url: str, name: str | None, *, polite: bool = True,
                          one_shot: bool = False, layer: str | None = None) -> dict:








    request = urllib.request.Request(url)
    downloaded = body = None
    try:
        if one_shot:

            downloaded, headers = _download_one_shot(url, polite)
            if os.path.getsize(downloaded) == 0:
                body = b""
        else:
            response = net.fetch(request, timeout=_ONE_SHOT_TIMEOUT, max_bytes=_ONE_SHOT_MAX_BYTES,
                                 total_timeout=_ONE_SHOT_TIMEOUT * _TOTAL_TIMEOUT_FACTOR, polite=polite)
            body, headers = response.body, response.headers
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, net.FetchCancelled):
            return tool_error("The raster download was stopped.", "CANCELLED", hint="stac_download_stopped",
                              url=url)


        if one_shot and isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 404, 410):
            return tool_error(f"That result is no longer on the server: {exc}", "EXECUTION_FAILED",
                              hint="download_result_expired", url=url, http_status=exc.code)
        if isinstance(exc, net.FetchTooLarge):



            return tool_error(f"That raster cannot be streamed and is too large to download: {exc}",
                              "EXECUTION_FAILED", hint="download_too_large", url=url)
        if net.describe_failure(exc):
            return tool_error(f"The raster download did not finish: {net.failure_text(exc)}", "NETWORK_ERROR",
                              hint="download_interrupted", url=url)
        return tool_error(f"Could not download that raster: {exc}", "EXECUTION_FAILED",
                          hint="download_failed", url=url)



    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    credit = {key: urllib.parse.unquote(str(headers.get(header) or "")).strip()[:500]
              for key, header in (("licence", "x-data-licence"), ("attribution", "x-data-attribution"),
                                  ("data_date", "x-data-date"))}
    credit["data_date"] = data_date.clean(credit["data_date"])
    credit = {key: value for key, value in credit.items() if value}
    if body is not None and not body:
        return tool_error("That address returned an empty file.", "EXECUTION_FAILED",
                          hint="download_empty_one_shot" if one_shot else "download_empty", url=url)
    if body is not None:
        head = body
    else:
        with open(downloaded, "rb") as handle:
            head = handle.read(256)
            if vsi.looks_like_xml(head):
                head += handle.read(2 * 1024 * 1024)
    refused = vsi.xml_dataset_refusal(head, url)
    if refused:
        if downloaded is not None:
            with contextlib.suppress(OSError):
                os.remove(downloaded)
        return tool_error(f"This raster is not opened: {refused}.", "PERMISSION_DENIED",
                          hint="asset_address_refused", url=url)
    stem = file_stem(name, "result")



    own = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    suffix = own if own[1:].isascii() and own[1:].isalnum() and len(own) <= 6 else ".tif"
    folder = os.path.dirname(downloaded) if downloaded else create_managed_temp_dir("eodata")
    path = os.path.join(folder, f"{stem}{suffix}")
    try:
        if downloaded is not None:

            retry_file_op(os.replace, downloaded, path)
        else:
            with open(path, "wb") as handle:
                handle.write(body)
    except OSError as exc:
        return tool_error(f"Could not write the downloaded result to disk: {exc}", "EXECUTION_FAILED",
                          hint="download_write_failed", url=url)
    source = path
    variables = raster_variables(path)
    if variables:
        wanted = str(layer or "").strip().casefold()
        picked = [entry[0] for entry in variables if wanted and wanted in (entry[1].casefold(), entry[0].casefold())]
        listed = [{"variable": variable, "description": description} for _, variable, description in variables][:50]
        if not picked:
            facts = {"url": url, "variables": listed, "local_path": path}
            if wanted:
                return tool_error(f"The file holds no variable named {layer!r}.", "INVALID_ARGS",
                                  hint="raster_variable_not_found", **facts)
            return {**facts, "_note": f"The file holds {len(variables)} variables, none added yet.",
                    "load_note": coded_fact(hint="raster_variables_load", count=len(variables))}
        source = picked[0]
    else:
        _declare_nan_nodata(path)
    stretch = elevation_stretch(source, name)
    built = _raster_built_here(source, name or "Result")

    def _create():
        layer = take(built)
        if layer is None:
            layer = QgsRasterLayer(source, name or "Result", "gdal")
        if not layer.isValid():
            return tool_error("The downloaded file is not a raster QGIS can read.", "EXECUTION_FAILED",
                              hint="download_empty_one_shot" if one_shot else "download_not_raster", url=url)
        normalised = normalise_crs(layer)
        styled = apply_elevation_style(layer, stretch)
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        return {
            "layer_name": layer.name(),
            "layer_id": layer.id(),
            "path": path,
            **({"styled": styled} if styled else {}),
            **({"crs_note": f"The file names no CRS authority; read as {normalised}."} if normalised else {}),
            "width": layer.width(),
            "height": layer.height(),
            "band_count": layer.bandCount(),
            **ground.pixel_facts(layer),
            "crs": _crs_label(layer.crs()),
            **credit,
            "_note": ("Downloaded to this machine, so the layer keeps working after the server drops the file."
                      if one_shot else "Downloaded to this machine: this address is not streamable."),
        }

    return run_on_main_thread(_create, timeout=60)


def _probe_raster_url(url: str) -> tuple[int, str, str, str]:











    request, _ = accounts.signed(url, headers={"Range": "bytes=0-3"})
    try:
        response = net.fetch(request, timeout=10, max_bytes=64, total_timeout=15)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        causes = {
            401: "the host asks for credentials (HTTP 401)",
            403: "the host refuses access to this file (HTTP 403)",
            404: "the file does not exist at this address (HTTP 404)",
            410: "the file was removed from this address (HTTP 410)",
            429: "the host is rate limiting requests (HTTP 429)",
        }
        if code in causes:
            return code, causes[code] + ".", "", "cog_unopened"
        if code >= 500:
            return code, f"the host failed to serve the file (HTTP {code}).", "", "cog_unopened"
        return code, f"the host answered HTTP {code}.", "", "cog_unopened"
    except net.FetchCancelled:
        raise
    except net.FetchTooLarge:
        return 200, ("the address answers (HTTP 200) but ignores range requests, so the file cannot "
                     "be streamed."), "", "cog_no_ranges"
    except Exception as exc:  # noqa: BLE001
        said = net.describe_failure(exc)
        if said:
            return 0, f"a plain request for the file failed as well: {said}", "", "network_failed"
        text = str(getattr(exc, "reason", None) or exc)[:400]
        proxy = net.proxy_in_use()
        through = f" (through the proxy {proxy})" if proxy and proxy not in text else ""
        return 0, f"a plain request for the file failed as well{through}: {text}", "", "cog_unreached"
    body = bytes(getattr(response, "body", b"") or b"")[:4]
    if body[:2] not in (b"II", b"MM"):
        return 200, ("the address answers (HTTP 200) but the content is not a GeoTIFF; "
                     "it may be a web page or another format."), "", "cog_unopened"
    served = str(getattr(response, "url", "") or "")
    if any(str(key).lower() == "content-range" for key in (response.headers or {})):
        return 206, ("a plain range request reached the file (HTTP 206, a TIFF), so the server serves "
                     "ranges; GDAL's own read of it failed."), served, "cog_unopened"
    return 200, ("the file is a TIFF (HTTP 200) but GDAL could not stream it; it may not be "
                 "Cloud-Optimized, or the server ignores range requests."), served, "cog_no_ranges"


def _read_whole(url: str, name: str | None, note: str | None, extra: dict | None) -> dict:


    downloaded = add_raster_downloaded(url, name)
    if not downloaded.get("_error"):
        if note:
            downloaded["_note"] = f"{note} {downloaded.get('_note', '')}".strip()
        if extra:
            downloaded.update(extra)
    return downloaded


def _add_cog(final_url: str, name: str | None, note: str | None = None, extra: dict | None = None,
             bbox: list | None = None, moved: bool = False) -> dict:








    own_s3 = accounts.gdal_path(final_url)
    if own_s3:
        return _add_own_s3(final_url, own_s3, name, note, extra, bbox)
    if final_url.startswith("s3://"):
        return tool_error(note or ("This s3:// address was not opened: it needs a signature this server "
                                   "did not provide, or its bucket is not public."),
                          "PERMISSION_DENIED", hint="s3_address_unsigned", url=final_url)



    try:
        net.check_url(final_url)
    except Exception as exc:  # noqa: BLE001
        return tool_error(f"This asset address is not fetched: {exc}", "PERMISSION_DENIED",
                          hint="asset_address_refused", url=final_url)
    asked = accounts.check(final_url, f"Load the raster {name or final_url.rsplit('/', 1)[-1]}")
    if asked:
        return asked

    accounts.allow_gdal(final_url)
    local = _localise_one_shot(final_url, name)
    if local is None:
        refused = vsi.remote_dataset_refusal(final_url)
        if refused:
            return tool_error(f"This asset is not opened: {refused}.", "PERMISSION_DENIED",
                              hint="asset_address_refused", url=final_url)
    if local is not None:
        if note and not local.get("_error"):
            local["_note"] = f"{note} {local.get('_note', '')}".strip()
        return local
    if link_vault.from_user_link(final_url) and not bbox:


        stem = posixpath.splitext(posixpath.basename(urllib.parse.urlsplit(final_url).path))[0]
        return _read_whole(final_url, name or urllib.parse.unquote(stem) or None, note, extra)
    source, window = f"/vsicurl/{final_url}", None
    if bbox:
        window = _read_window(final_url, bbox, name)
        if window.get("_error"):
            err_lower = str(window.get("_error") or "").lower()
            if "range downloading not supported" in err_lower:
                whole = _read_whole(final_url, name, note, extra)
                if not whole.get("_error"):
                    whole["warning"] = ("The bbox was not applied: this server does not support range "
                                        "requests, so it was downloaded and added whole.")
                return whole
            if not moved and window.get("_unopened"):
                _status, _cause, served, hint = _probe_raster_url(final_url)
                if served and served != final_url:
                    return _add_cog(served, name, note=note, extra=extra, bbox=bbox, moved=True)
                if hint == "cog_no_ranges":
                    whole = _read_whole(final_url, name, note, extra)
                    if not whole.get("_error"):
                        whole["warning"] = ("The bbox was not applied: this server answers a range with the "
                                            "whole file, so it was downloaded and added whole.")
                    return whole
            window.pop("_unopened", None)
            return window
        source = window.pop("path")


    vsi.apply_persistent()
    refused = _streamed_driver_refusal(source, final_url)
    if refused:
        return tool_error(f"This asset is not opened: {refused}.", "PERMISSION_DENIED",
                          hint="asset_address_refused", url=final_url)
    stretch = elevation_stretch(source, name)
    built = _raster_built_here(source, name or "COG")

    def _create():
        layer = take(built)
        if layer is None:
            layer = QgsRasterLayer(source, name or "COG", "gdal")
        if not layer.isValid():


            said = error_summary(layer).strip().splitlines()
            return tool_error("Could not open the raster.", "INVALID_ARGS", hint="cog_unopened", url=final_url,
                              **({"gdal_error": said[-1][:300]} if said else {}))
        normalised = normalise_crs(layer)
        styled = apply_elevation_style(layer, stretch)
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        return {
            "layer_name": layer.name(),
            "layer_id": layer.id(),
            "url": final_url,
            **({"path": source, "window": window} if window else {}),
            **({"styled": styled} if styled else {}),
            **({"crs_note": f"The file names no CRS authority; read as {normalised}."} if normalised else {}),
            "width": layer.width(),
            "height": layer.height(),
            "band_count": layer.bandCount(),
            **ground.pixel_facts(layer),
            "crs": _crs_label(layer.crs()),
        }

    result = run_on_main_thread(_create, timeout=60)
    if result.get("_error"):
        if result.get("_error") == "Could not open the raster.":
            if "range downloading not supported" in str(result.get("gdal_error") or "").lower():
                return _read_whole(final_url, name, note, extra)
            status, cause, served, hint = _probe_raster_url(final_url)
            if served and served != final_url and not moved:


                return _add_cog(served, name, note=note, extra=extra, bbox=bbox, moved=True)
            if hint == "cog_no_ranges":
                return _read_whole(final_url, name, note, extra)
            result["_error"] = f"Could not open the raster: {cause}"
            if status:
                result["http_status"] = status
            if hint == "network_failed":
                result["code"] = net.NETWORK_ERROR
            if hint != "cog_unopened":
                result["hint"] = hint
            if status in (401, 403):
                result["code"] = "PERMISSION_DENIED"
                result.update(coded_fact(hint="cog_host_refused", url=final_url, http_status=status))
                return accounts.refused(final_url, status, result, "raster")
            if status and status != 200 and status != 206:
                result["code"] = "NETWORK_ERROR" if status >= 500 or status == 429 else "INVALID_ARGS"
                if status in (404, 410):
                    result.update(coded_fact(hint="cog_nothing_served", url=final_url))
                else:
                    result.update(coded_fact(hint="cog_host_not_serving", url=final_url, http_status=status))
            if note == _PC_SIGN_FAILED:
                result["_error"] = note
                result["code"] = "NETWORK_ERROR"
                result.update(coded_fact(hint="pc_signing_failed", url=final_url))
        return result
    if note:
        result["_note"] = note
    if extra:
        result.update(extra)
    if not result.get("crs"):

        result["warning"] = "This raster carries no CRS, so QGIS cannot place it on the map."
        result["advice"] = coded_fact(hint="raster_without_crs", url=final_url)
    return result


def _bounds(transformation, xmin: float, ymin: float, xmax: float, ymax: float) -> tuple:


    if hasattr(transformation, "TransformBounds"):
        return transformation.TransformBounds(xmin, ymin, xmax, ymax, 21)
    steps = [i / 20.0 for i in range(21)]
    edge = ([(xmin + (xmax - xmin) * t, y) for t in steps for y in (ymin, ymax)]
            + [(x, ymin + (ymax - ymin) * t) for t in steps for x in (xmin, xmax)])
    points = [transformation.TransformPoint(x, y)[:2] for x, y in edge]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _add_own_s3(final_url: str, path: str, name: str | None, note: str | None, extra: dict | None,
                bbox: list | None, on_refused=None) -> dict:




    if on_refused is not None:
        return _add_own_s3_once(final_url, path, name, note, extra, bbox, on_refused)
    result = _add_own_s3_once(final_url, path, name, note, extra, bbox)
    if (result.get(accounts.MARK) or {}).get("kind") != "retry" or not accounts_cdse.renew_from_worker():
        return result
    path = accounts.gdal_path(final_url)
    if not path:
        return result
    from osgeo import gdal
    if hasattr(gdal, "VSICurlPartialClearCache"):
        gdal.VSICurlPartialClearCache(path)
    return _add_own_s3_once(final_url, path, name, note, extra, bbox)


def _add_own_s3_once(final_url: str, path: str, name: str | None, note: str | None, extra: dict | None,
                     bbox: list | None, on_refused=None) -> dict:
    if on_refused is None:
        def on_refused(failure):
            return _own_s3_refused(final_url, failure, path)
    source, window = path, None
    if bbox:
        window = _read_window(final_url, bbox, name, source=path)
        if window.get("_error"):
            window.pop("_unopened", None)
            return on_refused(window)
        source = window.pop("path")
    vsi.apply_persistent()
    stretch = elevation_stretch(source, name)
    built = _raster_built_here(source, name or "COG")

    def _create():
        layer = take(built)
        if layer is None:
            layer = QgsRasterLayer(source, name or "COG", "gdal")
        if not layer.isValid():
            said = error_summary(layer).strip().splitlines()
            return tool_error("Could not open the raster.", "INVALID_ARGS", hint="cog_unopened", url=final_url,
                              **({"gdal_error": said[-1][:300]} if said else {}))
        normalised = normalise_crs(layer)
        styled = apply_elevation_style(layer, stretch)
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        return {"layer_name": layer.name(), "layer_id": layer.id(), "url": final_url,
                "read_with": "own_account",
                **({"path": source, "window": window} if window else {}),
                **({"styled": styled} if styled else {}),
                **({"crs_note": f"The file names no CRS authority; read as {normalised}."} if normalised else {}),
                "width": layer.width(), "height": layer.height(), "band_count": layer.bandCount(),
                **ground.pixel_facts(layer), "crs": _crs_label(layer.crs())}

    result = run_on_main_thread(_create, timeout=60)
    if result.get("_error"):
        return on_refused(result)
    if note:
        result["_note"] = note
    if extra:
        result.update(extra)
    return result



_S3_REFUSALS = ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch")


def _s3_error_code(path: str) -> str:



    from osgeo import gdal
    said: list[str] = []
    gdal.PushErrorHandler(lambda _cls, _no, msg: said.append(str(msg)))
    try:
        with thread_options(gdal, CPL_DEBUG="ON"):
            if hasattr(gdal, "VSICurlPartialClearCache"):
                gdal.VSICurlPartialClearCache(path)
            gdal.VSIStatL(path)
    except RuntimeError:
        pass
    finally:
        gdal.PopErrorHandler()
    for text in said:
        found = re.search(r"<Code>([A-Za-z]+)</Code>", text)
        if found:
            return found.group(1)
    return ""


def _own_s3_refused(final_url: str, failure: dict, path: str) -> dict:
    code = _s3_error_code(path)
    if code:
        failure["s3_error"] = code
    if code in _S3_REFUSALS:
        failure["code"] = "PERMISSION_DENIED"
        return accounts.refused(final_url, 403, failure, "Copernicus")
    return failure


def _read_window(url: str, bbox: list, name: str | None, source: str = "") -> dict:






    from osgeo import gdal, osr

    clock = read_clock.ReadClock()
    vsi.apply_persistent()
    try:
        dataset = gdal.Open(source or f"/vsicurl/{url}")
    except RuntimeError:
        dataset = None
    if dataset is None:
        return {**tool_error(f"Could not open the raster: {gdal.GetLastErrorMsg() or 'GDAL could not read it'}",
                             "INVALID_ARGS"), "url": url, "_unopened": True}
    refused = vsi.streamed_driver_refusal(dataset.GetDriver().ShortName, url)
    if refused:
        return tool_error(f"This asset is not opened: {refused}.", "PERMISSION_DENIED",
                          hint="asset_address_refused", url=url)
    transform = dataset.GetGeoTransform()
    wkt = dataset.GetProjection()
    if not wkt or transform[2] or transform[4]:
        return tool_error("This raster has no CRS or a rotated grid, so a bbox cannot be placed on it.",
                          "INVALID_ARGS", hint="cog_bbox_unplaceable", url=url)
    from ..core.crs_ref import ensure_osr_proj_paths, osr_wgs84

    ensure_osr_proj_paths(osr)
    target = osr.SpatialReference()
    horizontal = None
    try:
        target.ImportFromWkt(wkt)
        target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        horizontal = _horizontal_part(osr, target)
        wgs84 = osr_wgs84(osr)
        west, south, east, north = bbox
        xmin, ymin, xmax, ymax = _bounds(osr.CoordinateTransformation(wgs84, target), west, south, east, north)
    except RuntimeError as exc:

        try:
            from qgis.core import (
                QgsCoordinateReferenceSystem,
                QgsCoordinateTransform,
                QgsCoordinateTransformContext,
                QgsRectangle,
            )

            qgs_target = QgsCoordinateReferenceSystem.fromWkt(wkt)
            if not qgs_target.isValid():
                raise RuntimeError(str(exc)) from exc
            qgs_wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
            xform = QgsCoordinateTransform(qgs_wgs84, qgs_target, QgsCoordinateTransformContext())
            rect = xform.transformBoundingBox(QgsRectangle(*bbox))
            xmin, ymin, xmax, ymax = rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()
            wgs84 = None
        except Exception:  # noqa: BLE001
            return tool_error(f"Could not transform the bbox into this raster's CRS: {exc}",
                              "EXECUTION_FAILED", hint="cog_crs_transform_failed", url=url)
    width, height = dataset.RasterXSize, dataset.RasterYSize
    col = lambda x: (x - transform[0]) / transform[1]  # noqa: E731
    row = lambda y: (y - transform[3]) / transform[5]  # noqa: E731
    left, right = sorted((col(xmin), col(xmax)))
    top, bottom = sorted((row(ymin), row(ymax)))
    x0, y0 = max(0, int(left)), max(0, int(top))
    x1, y1 = min(width, int(-(-right // 1))), min(height, int(-(-bottom // 1)))
    if x1 <= x0 or y1 <= y0:
        try:
            if wgs84 is not None:
                corners = _bounds(osr.CoordinateTransformation(target, wgs84),
                    transform[0], transform[3] + height * transform[5], transform[0] + width * transform[1],
                    transform[3])
            else:
                from qgis.core import (
                    QgsCoordinateReferenceSystem,
                    QgsCoordinateTransform,
                    QgsCoordinateTransformContext,
                    QgsRectangle,
                )

                xform = QgsCoordinateTransform(
                    QgsCoordinateReferenceSystem.fromWkt(wkt),
                    QgsCoordinateReferenceSystem("EPSG:4326"),
                    QgsCoordinateTransformContext(),
                )
                rbox = xform.transformBoundingBox(QgsRectangle(
                    transform[0], transform[3] + height * transform[5],
                    transform[0] + width * transform[1], transform[3]))
                corners = (rbox.xMinimum(), rbox.yMinimum(), rbox.xMaximum(), rbox.yMaximum())
            covers = str([round(v, 5) for v in corners])
        except Exception:  # noqa: BLE001
            covers = ""
        return tool_error("The bbox does not overlap this raster.", "INVALID_ARGS", hint="cog_bbox_no_overlap",
                          **({"covers": covers} if covers else {}), url=url)
    cols, rows = x1 - x0, y1 - y0
    band_bytes = sum(gdal.GetDataTypeSize(dataset.GetRasterBand(i + 1).DataType) // 8
                     for i in range(dataset.RasterCount))
    size = cols * rows * max(1, band_bytes)


    ceiling = limits.MAX_STREAM_BYTES
    if size > ceiling:
        return tool_error(f"The window of this raster under that bbox is {cols} x {rows} cells "
                          f"({size // 1048576} MB), over the limit of {ceiling // 1048576} MB.",
                          limits.CEILING_CODE, hint="cog_window_too_large", url=url, cells=[cols, rows],
                          size_mb=size // 1048576, limit_mb=ceiling // 1048576)
    directory = create_managed_temp_dir("cog")
    path = os.path.join(directory, f"{file_stem(name, 'raster')}.tif")
    late: dict = {}
    try:
        failure = _copy_window(gdal, dataset, path, x0, y0, cols, rows,
                               horizontal.ExportToWkt() if horizontal is not None else None, clock, late)
    except Exception as exc:  # noqa: BLE001
        remove_tree(directory)
        return tool_error(f"This QGIS's GDAL {gdal.__version__} could not copy the window "
                          f"({type(exc).__name__}: {exc}).", "EXECUTION_FAILED",
                          hint="cog_window_copy_failed", url=url)
    if failure is not None:
        remove_tree(directory)
        if late:
            return _window_late(url, bbox, cols, rows, size, late["share"], clock)
        if failure == "":
            return tool_error("Stopped before the window was read.", "CANCELLED",
                              hint="stac_stopped_nothing_added", url=url)
        return tool_error(f"Could not read that window of the raster: {failure}", "NETWORK_ERROR",
                          hint="cog_window_read_cut", url=url)
    left_x, top_y = transform[0] + x0 * transform[1], transform[3] + y0 * transform[5]
    target = horizontal or target
    return {"path": path, "pixels": [cols, rows], "offset": [x0, y0], "size_bytes": os.path.getsize(path),
            "crs": (target.GetAuthorityName(None) or "") + (":" + target.GetAuthorityCode(None)
                                                             if target.GetAuthorityCode(None) else ""),
            "extent": [left_x, top_y + rows * transform[5], left_x + cols * transform[1], top_y]}






_WINDOW_STRIP_BYTES = 8 * 1024 * 1024
_WINDOW_SWATH_BYTES = 16 * 1024 * 1024
_WINDOW_SWATH_MAX_BYTES = 64 * 1024 * 1024


def _window_late(url: str, bbox: list, cols: int, rows: int, size: int, share: float,
                 clock: read_clock.ReadClock) -> dict:


    spent = clock.spent()
    needs = clock.needs(share)
    west, south, east, north = bbox
    smaller = None
    if needs:
        area = limits.bbox_km2(south, west, north, east)
        smaller = limits.shrink_bbox((south, west, north, east), area * clock.allowed / needs)
    pace = (f"in {spent:.0f} s {share:.0%} of it arrived, so the whole window needs about {needs / 60:.0f} minutes"
            if needs else f"{spent:.0f} s were not enough")
    out = tool_error(f"The window of this raster under that bbox is {cols} x {rows} cells ({size // 1048576} MB); "
                     f"{pace}, over the {clock.allowed:.0f} s one call has. Nothing was added.",
                     limits.CEILING_CODE, hint="cog_window_late", url=url, cells=[cols, rows],
                     share_read=round(share, 3), seconds=round(spent))
    if smaller:
        out["bbox_that_fits"] = [smaller[1], smaller[0], smaller[3], smaller[2]]
    return out


def _horizontal_part(osr, srs):








    try:
        if not srs.IsCompound():
            return None
        for node in ("PROJCS", "GEOGCS"):
            if srs.GetAuthorityName(node) == "EPSG" and srs.GetAuthorityCode(node):
                part = osr.SpatialReference()
                part.ImportFromEPSG(int(srs.GetAuthorityCode(node)))
                part.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                return part
    except Exception:  # noqa: BLE001
        return None
    return None


def _gtiff_creation_options(gdal, driver=None, *, bands: int = 1) -> list[str]:
    options = ["TILED=YES", "BIGTIFF=IF_SAFER", *vsi.gtiff_thread_options(gdal)]
    if driver is not None and "<Value>ZSTD</Value>" in (driver.GetMetadataItem("DMD_CREATIONOPTIONLIST") or ""):


        tiles = ["BLOCKXSIZE=512", "BLOCKYSIZE=128"] if bands > 1 else []
        return ["COMPRESS=ZSTD", "ZSTD_LEVEL=1", *tiles, *options]
    return ["COMPRESS=DEFLATE", *options]


def _can_direct_read_window(gdal, dataset) -> bool:





    count = dataset.RasterCount
    if count < 1:
        return False
    first_type = dataset.GetRasterBand(1).DataType
    allowed_mask = gdal.GMF_ALL_VALID | gdal.GMF_NODATA
    for index in range(1, count + 1):
        band = dataset.GetRasterBand(index)
        if band.DataType != first_type:
            return False
        if (band.GetMaskFlags() & ~allowed_mask) != 0:
            return False
    return True


def _window_spans(origin: int, length: int, block: int, limit: int):

    offset = 0
    while offset < length:
        size = min(limit, length - offset)
        if offset + size < length:
            aligned = size - (origin + offset + size) % block
            if aligned > 0:
                size = aligned
        yield offset, size
        offset += size


def _copy_window_direct(gdal, dataset, path: str, x0: int, y0: int, cols: int, rows: int,
                        srs_wkt: str | None, clock: read_clock.ReadClock | None,
                        late: dict | None) -> str | None:







    driver = gdal.GetDriverByName("GTiff")
    if driver is None:
        return "GTiff driver unavailable"
    count = dataset.RasterCount
    first_band = dataset.GetRasterBand(1)
    dtype = first_band.DataType
    pixel_bytes = max(1, (gdal.GetDataTypeSize(dtype) // 8) * count)
    block_w, block_h = (max(1, int(n or 256)) for n in first_band.GetBlockSize())
    pixels = max(1, _WINDOW_STRIP_BYTES // pixel_bytes)

    height = min(pixels, max(block_h, pixels // cols))

    gt = dataset.GetGeoTransform()
    out_gt = (gt[0] + x0 * gt[1], gt[1], 0.0, gt[3] + y0 * gt[5], 0.0, gt[5])
    dst = None
    try:
        large = cols >= 512 and cols * rows * pixel_bytes > _WINDOW_STRIP_BYTES
        options = _gtiff_creation_options(gdal, driver if large else None, bands=count)
        dst = driver.Create(path, cols, rows, count, dtype, options)
        if dst is None:
            return gdal.GetLastErrorMsg() or "GDAL could not create the output GeoTIFF"
        dst.SetGeoTransform(out_gt)
        proj = srs_wkt or dataset.GetProjection()
        if proj:
            dst.SetProjection(proj)
        meta = dataset.GetMetadata()
        if meta:
            dst.SetMetadata(meta)
        for index in range(1, count + 1):
            src_b = dataset.GetRasterBand(index)
            dst_b = dst.GetRasterBand(index)
            nodata = src_b.GetNoDataValue()
            if nodata is not None:
                dst_b.SetNoDataValue(nodata)
            scale = src_b.GetScale()
            if scale is not None:
                dst_b.SetScale(scale)
            offset = src_b.GetOffset()
            if offset is not None:
                dst_b.SetOffset(offset)
            desc = src_b.GetDescription()
            if desc:
                dst_b.SetDescription(desc)
            unit = src_b.GetUnitType()
            if unit:
                dst_b.SetUnitType(unit)
            ci = src_b.GetColorInterpretation()
            if ci is not None:
                dst_b.SetColorInterpretation(ci)
            ct = src_b.GetColorTable()
            if ct is not None:
                dst_b.SetColorTable(ct)
            cats = src_b.GetCategoryNames()
            if cats:
                dst_b.SetCategoryNames(cats)
            bmeta = src_b.GetMetadata()
            if bmeta:
                dst_b.SetMetadata(bmeta)

        done = 0
        total = cols * rows
        gdal.ErrorReset()
        for dy, ch in _window_spans(y0, rows, block_h, height):

            for dx, cw in _window_spans(x0, cols, block_w, pixels // ch):
                if _pmtiles_cancelled():
                    return ""
                if clock is not None and done and clock.over(done / total):
                    if late is not None:
                        late["share"] = done / total
                    return "window read exceeded call clock"
                buf = dataset.ReadRaster(x0 + dx, y0 + dy, cw, ch)
                if buf is None or gdal.GetLastErrorType() >= gdal.CE_Failure:
                    return "" if _pmtiles_cancelled() else (gdal.GetLastErrorMsg() or "GDAL could not read the window")
                if dst.WriteRaster(dx, dy, cw, ch, buf) != 0:
                    return gdal.GetLastErrorMsg() or "GDAL could not write the window"
                del buf
                done += cw * ch
        if dst.FlushCache() not in (0, None) or gdal.GetLastErrorType() >= gdal.CE_Failure:
            return gdal.GetLastErrorMsg() or "GDAL could not finish the GeoTIFF"
        dst = None
        return None
    except RuntimeError as exc:
        return "" if _pmtiles_cancelled() else str(exc)
    finally:
        dst = None


def _copy_window(gdal, dataset, path: str, x0: int, y0: int, cols: int, rows: int,
                 srs_wkt: str | None = None, clock: read_clock.ReadClock | None = None,
                 late: dict | None = None) -> str | None:






    if _can_direct_read_window(gdal, dataset):
        return _copy_window_direct(gdal, dataset, path, x0, y0, cols, rows, srs_wkt, clock, late)

    pixel_bytes = sum(gdal.GetDataTypeSize(dataset.GetRasterBand(i + 1).DataType) // 8
                      for i in range(dataset.RasterCount))
    window_bytes = cols * rows * max(1, pixel_bytes)

    def keep_going(complete, _message, _data):
        if _pmtiles_cancelled():
            return 0



        pace = complete if window_bytes > _WINDOW_STRIP_BYTES else None
        if clock is not None and clock.over(pace):
            if late is not None:
                late["share"] = float(complete or 0.0)
            return 0
        return 1


    tile_rows = min(rows, dataset.GetRasterBand(1).GetBlockSize()[1])
    swath = cols * tile_rows * max(1, pixel_bytes)
    try:
        with thread_options(gdal, GDAL_SWATH_SIZE=str(min(_WINDOW_SWATH_MAX_BYTES, max(_WINDOW_SWATH_BYTES, swath)))):
            written = gdal.Translate(path, dataset, srcWin=[x0, y0, cols, rows], callback=keep_going,
                                     creationOptions=_gtiff_creation_options(gdal),
                                     **({"outputSRS": srs_wkt} if srs_wkt else {}))
    except RuntimeError as exc:
        written, failure = None, str(exc)
    else:
        failure = gdal.GetLastErrorMsg()
    if written is None:
        return "" if _pmtiles_cancelled() else (failure or "GDAL could not write the window")
    written = None
    return None


def _crs_label(crs) -> str:





    try:
        if not getattr(crs, "isValid", lambda: True)():
            return ""
        authid = crs.authid()
        if authid:
            return authid


        return getattr(crs, "description", lambda: "")() or getattr(crs, "toProj", lambda: "")()[:80]
    except Exception:  # noqa: BLE001
        return ""


def _add_cog_layer(args: dict) -> dict:
    url = args.get("url")
    if not url:
        return tool_error("url is required", "INVALID_ARGS")
    name = args.get("name")
    bbox = None
    if args.get("bbox"):
        bbox = _parse_bbox(args["bbox"])
        if bbox is None:
            return tool_error("That bbox is not a usable box.", "INVALID_ARGS", hint="bbox_not_usable")
    final_url, note = _signed_href(url)
    if isinstance(note, dict):
        return note
    result = _add_cog(final_url, name, note=note, bbox=bbox)


    dataset_docs.attach(result, url)
    return result


def _is_raster_asset(asset: object) -> bool:

    if not isinstance(asset, dict) or not asset.get("href"):
        return False
    media = asset.get("type")
    if not isinstance(media, str):
        return False
    media = media.lower()
    return any(hint in media for hint in _RASTER_MEDIA_HINTS)


def _asset_alias(assets: dict, asset_key: str) -> str | None:

    wanted = str(asset_key or "").strip()
    by_lower = {str(key).lower(): key for key in assets}
    if wanted.lower() in by_lower:
        return by_lower[wanted.lower()]
    band = wanted.upper()
    if len(band) == 2 and band[0] == "B" and band[1].isdigit():
        band = "B0" + band[1]
    names = geodata_rules.rule("stac", "band_names")
    candidates = [names.get(band)] + [key for key, name in names.items() if name == wanted.lower()]
    for candidate in candidates:
        if candidate and candidate.lower() in by_lower:
            return by_lower[candidate.lower()]
    return None


def _band_colours(asset: dict) -> list:

    bands = asset.get("eo:bands") or asset.get("bands") or []
    if not isinstance(bands, list):
        return []
    return [str(b.get("common_name") or b.get("eo:common_name") or "").lower() for b in bands if isinstance(b, dict)]


def _roles(asset: dict) -> list:
    roles = asset.get("roles")
    return [str(role).lower() for role in roles] if isinstance(roles, list) else []


def _imagery_choice(assets: dict, candidates: list) -> tuple | None:





    picture = geodata_rules.rule("stac", "picture_role")
    colours = tuple(geodata_rules.rule("stac", "true_colour"))
    masks = frozenset(geodata_rules.rule("stac", "mask_roles"))
    for key in candidates:
        if picture in _roles(assets[key]):
            return assets[key]["href"], key, None, None
    for key in candidates:
        if all(colour in _band_colours(assets[key]) for colour in colours):
            return assets[key]["href"], key, None, None
    colour_keys = []
    for colour in colours:
        for key in candidates:
            if _band_colours(assets[key]) == [colour] and not masks.intersection(_roles(assets[key])):
                colour_keys.append(key)
                break
    if colour_keys and _band_colours(assets[colour_keys[0]]) == [colours[0]]:
        key = colour_keys[0]
        note = geodata_rules.note("stac", "single_band", key=key)
        if len(colour_keys) == len(colours) and note is not None:
            note += " " + (geodata_rules.note("stac", "true_colour", keys=", ".join(colour_keys), red=colour_keys[0],
                                              green=colour_keys[1], blue=colour_keys[2]) or "")
        return assets[key]["href"], key, note, None
    reflectance = geodata_rules.rule("stac", "reflectance_role")
    for key in candidates:
        if reflectance in _roles(assets[key]):
            return assets[key]["href"], key, geodata_rules.note("stac", "reflectance", key=key), None
    return None


def _pick_asset_href(assets: dict, asset_key: str | None) -> tuple[str | None, str | None, str | None, str | None]:







    assets = {k: a for k, a in assets.items() if isinstance(a, dict)} if isinstance(assets, dict) else None
    if not assets:
        return None, None, None, "The STAC item has no assets."

    if asset_key:
        asset = assets.get(asset_key)
        if not asset or not asset.get("href"):
            alias = _asset_alias(assets, asset_key)
            aliased = assets.get(alias) if alias else None
            if isinstance(aliased, dict) and aliased.get("href"):
                return aliased["href"], alias, geodata_rules.note("stac", "alias", asked=asset_key, key=alias), None
            return None, None, None, f"Asset '{asset_key}' not found. Available: {', '.join(assets.keys())}"
        return asset["href"], asset_key, None, None

    visual = assets.get("visual")
    if _is_raster_asset(visual):
        return visual["href"], "visual", None, None

    rasters = [key for key, asset in assets.items() if _is_raster_asset(asset)]
    cogs = [key for key in rasters if _COG_PROFILE_HINT in (assets[key].get("type") or "").lower()]
    picked = _imagery_choice(assets, cogs or rasters)
    if picked:
        return picked
    ranked = cogs or rasters
    if ranked:
        key, others = ranked[0], ranked[1:]
        note = None
        if not cogs:
            note = geodata_rules.note("stac", "not_cloud_optimized", key=key)
        elif others:
            note = geodata_rules.note("stac", "other_assets", key=key, others=", ".join(others[:8]))
        return assets[key]["href"], key, note, None

    if isinstance(visual, dict) and visual.get("href"):
        return visual["href"], "visual", None, None

    for key in geodata_rules.rule("stac", "browse_keys"):
        asset = assets.get(key)
        if isinstance(asset, dict) and asset.get("href"):
            return asset["href"], key, geodata_rules.note("stac", "browse", key=key), None

    return None, None, None, f"No display or GeoTIFF asset found. Available: {', '.join(assets.keys())}"


def _add_stac_layer(args: dict) -> dict:
    bbox = None
    if args.get("bbox"):
        bbox = _parse_bbox(args["bbox"])
        if bbox is None:
            return tool_error("That bbox is not a usable box.", "INVALID_ARGS", hint="bbox_not_usable")
    item_url = args.get("item_url")
    if not item_url:
        stac_url = _stac_root(args)
        collection = args.get("collection")
        item_id = args.get("item_id")
        if not (collection and item_id):
            return tool_error("item_url, or stac_url + collection + item_id, is needed.", "INVALID_ARGS")

        item_url = (f"{stac_url}/collections/{urllib.parse.quote(collection, safe='')}"
                    f"/items/{urllib.parse.quote(item_id, safe='')}")

    try:
        item = _stac_get(item_url)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {**tool_error(f"Failed to fetch STAC item: {e}"), "item_url": item_url}

    if not isinstance(item, dict):
        return {**tool_error("The STAC item has no assets.", "INVALID_ARGS"), "item_url": item_url}
    assets = item.get("assets")
    href, chosen_key, choice_note, err = _pick_asset_href(assets, args.get("asset"))
    if err:
        return {**tool_error(err, "INVALID_ARGS"), "item_url": item_url}




    href = urllib.parse.urljoin(item_url, href)
    final_url, sign_note = _signed_href(href)
    if isinstance(sign_note, dict):
        return sign_note
    note = " ".join(part for part in (choice_note, sign_note) if part) or None
    name = args.get("name") or item.get("id")
    extra = {
        "item_id": item.get("id"),
        "collection": item.get("collection"),
        "asset_key": chosen_key,
    }


    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    acquired = from_range(props.get("start_datetime") or props.get("datetime"),
                          props.get("end_datetime") or props.get("datetime"))
    if acquired:
        extra["data_date"] = acquired
    collection_facts = _collection_facts(item, item_url)
    if collection_facts:
        extra["source_facts"] = collection_facts
    result = _add_cog(final_url, name, note=note, extra=extra, bbox=bbox)
    dataset_docs.attach(result, item_url)
    return result


def _collection_facts(item: dict, item_url: str) -> dict:






    item_links = item.get("links")
    link = next((entry.get("href") for entry in (item_links if isinstance(item_links, list) else ())
                 if isinstance(entry, dict) and entry.get("rel") == "collection" and entry.get("href")), "")
    if not link:
        return {}
    try:
        collection = _stac_get(urllib.parse.urljoin(item_url, str(link)))
    except (urllib.error.URLError, OSError, ValueError):
        return {}
    if not isinstance(collection, dict):
        return {}
    facts = {}
    licence = str(collection.get("license") or "").strip()
    if licence and licence.lower() not in ("proprietary", "various", "other"):
        facts["licence"] = licence[:300]
    providers = collection.get("providers")
    names = [str(provider.get("name") or "").strip() for provider in (providers if isinstance(providers, list) else ())
             if isinstance(provider, dict) and isinstance(provider.get("roles"), list)
             and any(role in ("producer", "licensor") for role in provider["roles"] if isinstance(role, str))]
    names = [name for name in dict.fromkeys(names) if name]
    if names:
        facts["attribution"] = ", ".join(names)[:500]
    links = collection.get("links")
    page = next((entry.get("href") for entry in (links if isinstance(links, list) else ())
                 if isinstance(entry, dict) and entry.get("rel") in ("license", "about")
                 and str(entry.get("href") or "").startswith(("https://", "http://"))), "")
    if page:
        facts["page_url"] = str(page)[:500]
    title = str(collection.get("title") or "").strip()
    if facts and title:
        facts["title"] = title[:200]
    return facts


def _probe_pmtiles(url: str) -> dict:





















    request = urllib.request.Request(
        url,
        headers={"Range": f"bytes=0-{_PMTILES_PROBE_BYTES - 1}"},
    )
    try:


        head = net.fetch(request, timeout=_PMTILES_PROBE_TIMEOUT, max_bytes=_PMTILES_PROBE_BYTES,
                         total_timeout=_PMTILES_PROBE_TIMEOUT * _TOTAL_TIMEOUT_FACTOR).body
    except net.FetchTooLarge:
        return tool_error(f"The server ignored the byte range and began sending the whole archive at {url}. "
                          "A PMTiles archive is read in place over range requests, so this host cannot serve it.",
                          "INVALID_ARGS", hint="pmtiles_no_range_requests", url=url)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return tool_error(f"The PMTiles archive at {url} could not be read: {e}", "EXECUTION_FAILED",
                          hint="pmtiles_unreadable_url", url=url)

    if not head.startswith(_PMTILES_MAGIC):
        opening = head[:48].decode("utf-8", errors="replace").replace("\n", " ").strip()
        return tool_error(f"{url} is not a PMTiles archive: it begins with '{opening}' instead of the PMTiles "
                          "magic bytes.", "INVALID_ARGS", hint="pmtiles_bad_magic", url=url, begins_with=opening)
    version = head[len(_PMTILES_MAGIC)] if len(head) > len(_PMTILES_MAGIC) else 0
    if version != _PMTILES_VERSION:
        return tool_error(f"This archive is PMTiles version {version}; only version {_PMTILES_VERSION} can be read "
                          "in place.", "INVALID_ARGS", hint="pmtiles_version_unsupported", url=url, version=version,
                          supported=_PMTILES_VERSION)



    if len(head) > _PMTILES_MAX_ZOOM_OFFSET:
        return {"max_zoom": head[_PMTILES_MAX_ZOOM_OFFSET], "head": head}
    return {}


def _prefetch_pmtiles(url: str) -> None:








    try:
        from osgeo import gdal
    except Exception:  # noqa: BLE001
        return
    vsi.apply_persistent()
    try:


        net.check_url(url)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"PMTiles prefetch refused: {exc}")
        return
    try:
        dataset = gdal.OpenEx(f"/vsicurl/{url}", gdal.OF_VECTOR)
        del dataset
    except Exception:  # nosec B110
        pass


def _parse_bbox(raw) -> list | None:

    values = None
    if isinstance(raw, dict):
        try:
            values = [raw["xmin"], raw["ymin"], raw["xmax"], raw["ymax"]]
        except KeyError:
            keys = ("west", "south", "east", "north")
            if all(k in raw for k in keys):
                values = [raw[k] for k in keys]
    elif isinstance(raw, (list, tuple)) and len(raw) == 4:
        values = list(raw)
    elif isinstance(raw, str) and raw.count(",") == 3:
        values = raw.split(",")
    if values is None:
        return None
    try:
        west, south, east, north = (float(v) for v in values)
    except (TypeError, ValueError, OverflowError):
        return None
    if west > east:






        if (east + 360.0) - west < west - east:
            return None
        west, east = east, west
    if south > north:
        south, north = north, south
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0
            and -90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        return None
    if east - west <= 0 or north - south <= 0:
        return None
    return [west, south, east, north]


def _bbox_4326(args: dict) -> tuple[list | None, str]:






    for key in ("bbox", "extent", "area_of_interest", "aoi"):
        raw = args.get(key)
        if raw in (None, "", {}, []):
            continue
        parsed = _parse_bbox(raw)
        if parsed:
            return parsed, f"the {key} argument"
        return None, f"{key} was given but is not a bbox in EPSG:4326"
    try:
        canvas = run_on_main_thread(canvas_bbox_4326, timeout=10)
    except Exception:  # noqa: BLE001
        canvas = None
    if canvas:
        return canvas, "the current canvas extent"
    return None, "no bbox was given and the canvas extent could not be read"


def _bbox_area_km2(bbox: list) -> float:







    west, south, east, north = bbox
    return limits.bbox_km2(south, west, north, east)


def _pmtiles_cancelled() -> bool:

    check = net.current_cancel_check()
    try:
        return bool(check and check())
    except Exception:  # noqa: BLE001
        return False


_PMTILES_UNREAD_TILE = re.compile(r"Cannot read tile data of length (\d+) at offset (\d+)")


def _pmtiles_truncated(gdal, url: str, detail: str) -> dict | None:






    found = _PMTILES_UNREAD_TILE.search(detail or "")
    if not found:
        return None
    stat = None
    with contextlib.suppress(RuntimeError):
        stat = gdal.VSIStatL(f"/vsicurl/{url}")
    if stat is None or int(found[1]) + int(found[2]) <= stat.size:
        return None
    return tool_error(
        f"The archive at {url} is shorter than its own index: a tile of this box starts at byte "
        f"{int(found[2]):,}, and the host serves {stat.size:,} bytes. The host's copy is cut short, "
        "so this box fails on every retry, at any zoom.",
        "EXECUTION_FAILED", hint="pmtiles_archive_truncated", url=url, served_bytes=stat.size)


def _pmtiles_stopped(url: str) -> dict:
    return tool_error("Stopped before the extract finished.", "CANCELLED", hint="stac_stopped_nothing_added",
                      url=url)



def _pmtiles_blocks(bbox: list, zoom: int) -> list:





    import math

    west, south, east, north = bbox
    n = 2 ** zoom
    x0, y0 = _tiles_in_bbox([west, north, west, north], zoom)[0]
    x1, y1 = _tiles_in_bbox([east, south, east, south], zoom)[0]

    def lon(x):
        return x / n * 360.0 - 180.0

    def lat(y):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))

    step, eps, blocks = _PMTILES_BLOCK_TILES, _PMTILES_BLOCK_INSET, []
    for bx in range(x0, x1 + 1, step):
        left = west if bx == x0 else lon(bx) + eps
        last_x = min(bx + step - 1, x1)
        right = east if last_x == x1 else lon(last_x + 1) - eps
        for by in range(y0, y1 + 1, step):
            top = north if by == y0 else lat(by) - eps
            last_y = min(by + step - 1, y1)
            bottom = south if last_y == y1 else lat(last_y + 1) + eps
            if left < right and bottom < top:
                blocks.append([left, bottom, right, top])
    return blocks


def _pmtiles_read_blocks(gdal, dataset, url: str, bbox: list, chosen: str, zoom: int, path: str,
                         deadline: float) -> dict:





    blocks = _pmtiles_blocks(bbox, zoom)
    read, rescued, unread_tiles, stopped = 0, 0, [], False

    def keep_going(_complete, _message, _data):

        return 0 if (_pmtiles_cancelled() or time.monotonic() > deadline) else 1

    for index, block in enumerate(blocks):
        if _pmtiles_cancelled():
            stopped = True
            break
        if time.monotonic() > deadline:
            break
        options = {"format": "GPKG", "spatFilter": block, "spatSRS": "EPSG:4326", "dstSRS": "EPSG:4326",
                   "layers": [chosen], "layerName": chosen, "callback": keep_going}
        if index:
            options.update(accessMode="append")
        try:
            written = gdal.VectorTranslate(path, dataset, **options)
        except RuntimeError as exc:
            if _pmtiles_cancelled() or time.monotonic() > deadline:
                stopped = _pmtiles_cancelled()
                break
            if not index:
                return _pmtiles_truncated(gdal, url, str(exc)) or tool_error(
                    f"The extract from {url} failed: {exc}", "EXECUTION_FAILED",
                    hint="pmtiles_extract_failed", url=url)
            break
        if written is None:
            if not index:
                return tool_error(f"The extract from {url} produced nothing.", "EXECUTION_FAILED",
                                  hint="pmtiles_extract_failed", url=url)
            break
        del written
        rescue = _rescue_oversized_tiles(gdal, url, block, chosen, zoom, path)
        rescued += rescue["tiles_rescued"]
        unread_tiles += rescue["tiles_unread"]
        read += 1
    if stopped:
        return _pmtiles_stopped(url)
    return {"blocks_total": len(blocks), "blocks_read": read,
            "blocks_unread": [[round(v, 5) for v in b] for b in blocks[read:]],
            "tiles_rescued": rescued, "tiles_unread": unread_tiles}


def _first_layer_with_features(url: str, bbox: list, name: str | None, max_zoom: int | None, empty: dict) -> dict:


    for other in empty["layers_available"][1:1 + _PMTILES_LAYERS_TRIED]:
        if _pmtiles_cancelled():
            break
        found = _extract_pmtiles(url, bbox, other, name, max_zoom)
        if found.get("_error"):
            break
        if found["feature_count"]:
            remove_tree(os.path.dirname(empty["path"]))
            return found
        remove_tree(os.path.dirname(found["path"]))
    return empty


def _extract_zoom(max_zoom: int | None) -> int:
    return _PMTILES_EXTRACT_ZOOM if max_zoom is None else max(0, min(_PMTILES_EXTRACT_ZOOM, int(max_zoom)))


def _extract_pmtiles(url: str, bbox: list, sublayer: str | None, name: str | None,
                     max_zoom: int | None = None, deadline: float | None = None) -> dict:













    try:
        from osgeo import gdal
    except ImportError:
        return tool_error("GDAL's Python bindings are not available, so this archive cannot be extracted.",
                          "EXECUTION_FAILED", hint="pmtiles_no_gdal_bindings", url=url)


    net.check_url(url)





    zoom = _extract_zoom(max_zoom)
    with vsi.scoped_read(gdal):
        try:
            dataset = gdal.OpenEx(f"/vsicurl/{url}", gdal.OF_VECTOR,
                                  open_options=[f"ZOOM_LEVEL={zoom}"])
        except RuntimeError as exc:
            return tool_error(f"GDAL could not open the PMTiles archive at {url}: {exc}", "EXECUTION_FAILED",
                              hint="pmtiles_unreadable_url", url=url)
        if dataset is None:
            return tool_error(f"GDAL could not open the PMTiles archive at {url}.", "EXECUTION_FAILED",
                              hint="pmtiles_unreadable_url", url=url)

        available = []
        for index in range(dataset.GetLayerCount()):
            layer = dataset.GetLayer(index)
            if layer is not None:
                available.append(layer.GetName())
        if not available:
            return tool_error(f"The archive at {url} carries no vector layer at zoom {zoom}.", "EXECUTION_FAILED",
                              hint="pmtiles_no_vector_layer", url=url, zoom=zoom)
        chosen = str(sublayer) if sublayer else available[0]
        if chosen not in available:
            return tool_error(f"'{chosen}' is not a layer of this archive.", "INVALID_ARGS",
                              hint="pmtiles_layer_unknown", layers_available=available, url=url)
        if _pmtiles_cancelled():
            return _pmtiles_stopped(url)

        directory = create_managed_temp_dir("pmtiles")
        path = os.path.join(directory, f"{file_stem(name or chosen, 'pmtiles')}.gpkg")
        if deadline is not None:

            blocks = _pmtiles_read_blocks(gdal, dataset, url, bbox, chosen, zoom, path, deadline)
            del dataset
            if blocks.get("_error"):
                remove_tree(directory)
                return blocks
            reopened = gdal.OpenEx(path, gdal.OF_VECTOR)
            out_layer = reopened.GetLayerByName(chosen) if reopened is not None else None
            count = int(out_layer.GetFeatureCount()) if out_layer is not None else 0
            del out_layer
            del reopened
            return {"path": path, "layer": chosen, "layers_available": available, "feature_count": count,
                    **blocks}
        west, south, east, north = bbox
        try:
            written = gdal.VectorTranslate(
                path, dataset, format="GPKG",
                spatFilter=[west, south, east, north],
                spatSRS="EPSG:4326", dstSRS="EPSG:4326",
                layers=[chosen],
            )
        except RuntimeError as exc:
            return _pmtiles_truncated(gdal, url, str(exc)) or tool_error(
                f"The extract from {url} failed: {exc}", "EXECUTION_FAILED",
                hint="pmtiles_extract_failed", url=url)
        if written is None:
            return tool_error(f"The extract from {url} produced nothing.", "EXECUTION_FAILED",
                              hint="pmtiles_extract_failed", url=url)
        out_layer = written.GetLayer(0)
        count = int(out_layer.GetFeatureCount()) if out_layer is not None else 0
        del out_layer
        del written
        del dataset

        rescue = _rescue_oversized_tiles(gdal, url, bbox, chosen, zoom, path)
        if rescue["tiles_rescued"]:
            reopened = gdal.OpenEx(path, gdal.OF_VECTOR)
            out_layer = reopened.GetLayerByName(chosen) if reopened is not None else None
            if out_layer is not None:
                count = int(out_layer.GetFeatureCount())
            del out_layer
            del reopened

    return {"path": path, "layer": chosen, "layers_available": available, "feature_count": count, **rescue}









_MVT_GDAL_MAX_BYTES = 10 * 1024 * 1024
_MVT_PIECE_BUDGET = 8 * 1024 * 1024


_MVT_RESCUE_MIN_STORED = 512 * 1024

_MVT_RESCUE_MAX_TILES = 2048


_MVT_RESCUE_MAX_BYTES = 64 * 1024 * 1024


def _mvt_varint(buf, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def _mvt_varint_bytes(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _mvt_fields(buf):

    pos, end = 0, len(buf)
    while pos < end:
        start = pos
        key, pos = _mvt_varint(buf, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _mvt_varint(buf, pos)
        elif wire == 2:
            length, pos = _mvt_varint(buf, pos)
            value = buf[pos:pos + length]
            pos += length
        elif wire == 5:
            value, pos = buf[pos:pos + 4], pos + 4
        elif wire == 1:
            value, pos = buf[pos:pos + 8], pos + 8
        else:
            raise ValueError(f"protobuf wire type {wire}")
        if pos > end:
            raise ValueError("protobuf field runs past the message")
        yield number, wire, value, buf[start:pos]


def _mvt_message(number: int, payload: bytes) -> bytes:
    return _mvt_varint_bytes((number << 3) | 2) + _mvt_varint_bytes(len(payload)) + payload


def _mvt_piece(chunk: list, name_raw: bytes, keys: list, values: list, tail: list) -> bytes:

    key_index, value_index, chunk_keys, chunk_values, encoded = {}, {}, [], [], []
    for feature in chunk:
        record = bytearray()
        for field, _wire, value, raw in _mvt_fields(feature):
            if field != 2:
                record += raw
                continue
            tags, pos = bytearray(), 0
            while pos < len(value):
                key, pos = _mvt_varint(value, pos)
                val, pos = _mvt_varint(value, pos)
                if key not in key_index:
                    key_index[key] = len(chunk_keys)
                    chunk_keys.append(keys[key])
                if val not in value_index:
                    value_index[val] = len(chunk_values)
                    chunk_values.append(values[val])
                tags += _mvt_varint_bytes(key_index[key]) + _mvt_varint_bytes(value_index[val])
            record += _mvt_message(2, bytes(tags))
        encoded.append(_mvt_message(2, bytes(record)))
    body = (name_raw + b"".join(encoded) + b"".join(_mvt_message(3, k) for k in chunk_keys)
            + b"".join(_mvt_message(4, v) for v in chunk_values) + b"".join(tail))
    return _mvt_message(3, body)


def _mvt_pieces_under_limit(chunk: list, parts: tuple):
    piece = _mvt_piece(chunk, *parts)
    if len(piece) <= _MVT_GDAL_MAX_BYTES or len(chunk) == 1:
        yield piece
        return
    half = len(chunk) // 2
    yield from _mvt_pieces_under_limit(chunk[:half], parts)
    yield from _mvt_pieces_under_limit(chunk[half:], parts)


def _mvt_layer_pieces(tile: bytes, layer_name: str):

    tile = memoryview(tile)
    for number, wire, layer, _raw in _mvt_fields(tile):
        if number != 3 or wire != 2:
            continue
        name, name_raw, tail, features, keys, values = None, b"", [], [], [], []
        for field, _wire, value, raw in _mvt_fields(layer):
            if field == 1:
                name, name_raw = bytes(value).decode("utf-8", "replace"), bytes(raw)
            elif field == 2:
                features.append(value)
            elif field == 3:
                keys.append(bytes(value))
            elif field == 4:
                values.append(bytes(value))
            else:
                tail.append(bytes(raw))
        if name != layer_name:
            continue
        parts = (name_raw, keys, values, tail)
        chunk, size = [], 0
        for feature in features:
            if chunk and size + len(feature) > _MVT_PIECE_BUDGET:
                yield from _mvt_pieces_under_limit(chunk, parts)
                chunk, size = [], 0
            chunk.append(feature)
            size += len(feature)
        if chunk:
            yield from _mvt_pieces_under_limit(chunk, parts)
        return


def _tiles_in_bbox(bbox: list, zoom: int) -> list:
    import math

    west, south, east, north = bbox
    n = 2 ** zoom

    def column(lon):
        return min(n - 1, max(0, int((lon + 180.0) / 360.0 * n)))

    def row(lat):
        lat = math.radians(max(-85.0511, min(85.0511, lat)))
        return min(n - 1, max(0, int((1.0 - math.asinh(math.tan(lat)) / math.pi) / 2.0 * n)))

    return [(x, y) for x in range(column(west), column(east) + 1) for y in range(row(north), row(south) + 1)]


def _rescue_oversized_tiles(gdal, url: str, bbox: list, layer: str, zoom: int, path: str) -> dict:

    import zlib

    rescued, unread = 0, []
    tiles = _tiles_in_bbox(bbox, zoom)
    if len(tiles) > _MVT_RESCUE_MAX_TILES:
        return {"tiles_rescued": 0, "tiles_unread": []}
    for x, y in tiles:
        if _pmtiles_cancelled():
            break
        address = f"/vsipmtiles//vsicurl/{url}/{zoom}/{x}/{y}.mvt"
        stat = gdal.VSIStatL(address)
        if stat is None or stat.size < _MVT_RESCUE_MIN_STORED:
            continue
        if stat.size > _MVT_RESCUE_MAX_BYTES:
            unread.append(f"{zoom}/{x}/{y}")
            continue
        handle = gdal.VSIFOpenL(address, "rb")
        if handle is None:
            unread.append(f"{zoom}/{x}/{y}")
            continue
        try:
            stored = bytes(gdal.VSIFReadL(1, stat.size, handle) or b"")
        finally:
            gdal.VSIFCloseL(handle)
        raw = stored
        if stored[:2] == b"\x1f\x8b":
            try:
                inflater = zlib.decompressobj(wbits=31)
                raw = inflater.decompress(stored, _MVT_RESCUE_MAX_BYTES)
            except zlib.error:
                inflater = None
            if inflater is None or not inflater.eof:
                unread.append(f"{zoom}/{x}/{y}")
                continue
        if len(raw) <= _MVT_GDAL_MAX_BYTES:
            continue
        try:
            for index, piece in enumerate(_mvt_layer_pieces(raw, layer)):
                memory = f"/vsimem/pmtiles_piece_{zoom}_{x}_{y}_{index}.pbf"
                gdal.FileFromMemBuffer(memory, piece)
                try:
                    source = gdal.OpenEx("MVT:" + memory, gdal.OF_VECTOR, allowed_drivers=["MVT"],
                                         open_options=[f"X={x}", f"Y={y}", f"Z={zoom}"])
                    if source is None or source.GetLayerByName(layer) is None:
                        raise RuntimeError("piece not readable")
                    appended = gdal.VectorTranslate(
                        path, source, accessMode="append", addFields=True, layerName=layer,
                        spatFilter=list(bbox), spatSRS="EPSG:4326", dstSRS="EPSG:4326", layers=[layer],
                    )
                    if appended is None:
                        raise RuntimeError("piece not appended")
                    del appended
                    del source
                finally:
                    gdal.Unlink(memory)
            rescued += 1
        except (RuntimeError, ValueError, IndexError):
            unread.append(f"{zoom}/{x}/{y}")
    return {"tiles_rescued": rescued, "tiles_unread": unread}


def _add_pmtiles_extract(url: str, name: str | None, args: dict, max_zoom: int | None = None,
                         head: bytes = b"") -> dict:

    bbox, origin = _bbox_4326(args)
    if bbox is None:
        return tool_error(f"A PMTiles archive is loaded by extracting an area, and {origin}.", "INVALID_ARGS",
                          hint="pmtiles_needs_area", url=url)
    area = _bbox_area_km2(bbox)
    zoom = _extract_zoom(max_zoom)
    held = pmtiles_directory.bytes_under(url, head, bbox, zoom) if area > _PMTILES_MAX_AREA_KM2 else None
    over = held > _PMTILES_MAX_EXTRACT_BYTES if held is not None else area > _PMTILES_MAX_AREA_KM2


    lifted = volume_guard.lifted(args) and over
    if over and not lifted and held is not None:
        return tool_error(f"The tiles under this box hold {held / 1e6:,.1f} MB, over the "
                          f"{_PMTILES_MAX_EXTRACT_BYTES / 1e6:,.0f} MB one extract reads.", "INVALID_ARGS",
                          hint="pmtiles_extract_bytes_cap", cap_mb=round(_PMTILES_MAX_EXTRACT_BYTES / 1e6),
                          box_mb=round(held / 1e6, 1), bbox=bbox, box_km2=round(area, 1), url=url)
    if over and not lifted:



        x0, x1, y0, y1 = pmtiles_directory._tile_range(bbox, zoom)
        return tool_error(f"The area asked for is {area:,.0f} km2, over the {_PMTILES_MAX_AREA_KM2:,.0f} km2 "
                          "one extract may cover.", "INVALID_ARGS", hint="pmtiles_extract_area_cap",
                          cap_km2=_PMTILES_MAX_AREA_KM2, bbox=bbox, box_km2=round(area, 1), url=url,
                          box_tiles=max(0, x1 - x0 + 1) * max(0, y1 - y0 + 1), head_bytes=len(head),
                          directory_compression=head[97] if len(head) > 97 else -1)

    started = time.monotonic()
    deadline = (started + limits.current("CALL_MAX_SECONDS_BACKGROUND") * _PMTILES_LIFTED_CLOCK_SHARE
                if lifted else None)
    extract = _extract_pmtiles(url, bbox, args.get("layer"), name, max_zoom, deadline)
    if extract.get("_error"):
        return extract
    if not args.get("layer") and not lifted and not extract["feature_count"] and not extract.get("tiles_unread"):
        extract = _first_layer_with_features(url, bbox, name, max_zoom, extract)
    if _pmtiles_cancelled():
        return _pmtiles_stopped(url)

    path = extract["path"]
    chosen = extract["layer"]
    label = name or chosen
    source = f"{path}|layername={chosen}"

    def _create():
        layer = QgsVectorLayer(source, label, "ogr")
        if not layer.isValid():
            return tool_error(f"QGIS could not read the extract written to {path}.", "EXECUTION_FAILED",
                              hint="pmtiles_extract_failed", url=url)
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        return {"layer_name": layer.name(), "layer_id": layer.id(), "crs": crs_ref(layer.crs())}



    result = run_on_main_thread(_create, timeout=_PMTILES_ADD_TIMEOUT)
    if result.get("_error"):
        return result

    count = extract["feature_count"]
    result.update({
        "url": url,
        "path": path,
        "bbox": bbox,
        "box_km2": round(area, 1),
        "feature_count": count,
        "layer": chosen,
        "layers_available": extract["layers_available"],
        "provider": "GDAL extract from PMTiles",
        "seconds": round(time.monotonic() - started, 1),
        "_note": (f"{count:,} features of '{chosen}' cut out of the archive for {origin} "
                  f"({bbox[0]:.4f}, {bbox[1]:.4f}, {bbox[2]:.4f}, {bbox[3]:.4f}) and written to a local "
                  "GeoPackage. The archive itself was never downloaded."),
    })
    if extract.get("tiles_rescued"):
        result["tiles_rescued"] = extract["tiles_rescued"]
    unread = extract.get("tiles_unread") or []
    if lifted:
        result["size_bytes"] = os.path.getsize(path) if os.path.exists(path) else None
        result["wall_s"] = result["seconds"]
        result["blocks_total"] = extract.get("blocks_total")
        result["blocks_read"] = extract.get("blocks_read")
    left = extract.get("blocks_unread") or []
    if left:
        result["coverage"] = "partial"
        result["blocks_unread"] = left[:_PMTILES_UNREAD_SHOWN]
        result["warning"] = (f"The clock ran out after {extract.get('blocks_read')} of {extract.get('blocks_total')} "
                             f"blocks of this box: {count:,} features were written, and the {len(left)} blocks "
                             "listed in blocks_unread (west, south, east, north) are missing.")
        result["advice"] = coded_fact(hint="pmtiles_blocks_unread", blocks_unread=len(left))
    elif unread:
        result["tiles_unread"] = unread
        result["coverage"] = "partial"
        result["warning"] = (f"{len(unread)} tile(s) of this box could not be read, so the layer lacks their "
                             "features.")
        result["advice"] = coded_fact(hint="pmtiles_tiles_unread", tiles_unread=len(unread))
    elif count == 0:
        result["warning"] = "The archive has no feature of this layer inside that box."
        result["advice"] = coded_fact(hint="pmtiles_box_empty", layer=chosen)
    return result


def _add_pmtiles_as_tiles(url: str, name: str | None, args: dict) -> dict:







    _prefetch_pmtiles(url)

    uri = f"type=xyz&url={encode_tile_url(url)}"

    def _create():
        layer = QgsVectorTileLayer(uri, name or "PMTiles")
        if not layer.isValid():
            return {**tool_error("This QGIS has no PMTiles vector tile provider, so the archive could not be "
                                 "opened as vector tiles. It is reachable and valid: the probe read its header "
                                 "first.", "INVALID_ARGS"), "url": url}
        if not still_awaited():
            return dict(_NOT_AWAITED)
        vector_tile_scale.watch(layer)
        QgsProject.instance().addMapLayer(layer)
        return {"layer_name": layer.name(), "layer_id": layer.id(), "url": url,
                "provider": "vector tiles",
                "_note": ("The whole archive is read in place as vector tiles, which QGIS builds on the main "
                          "thread: the window can stay blocked while it opens.")}

    try:



        result = run_on_main_thread(_create, timeout=_PMTILES_BUILD_TIMEOUT)
    except TimeoutError:



        return tool_error(f"QGIS was still opening {url} after {_PMTILES_BUILD_TIMEOUT} seconds and the window is "
                          "blocked until it finishes.", "EXECUTION_FAILED", hint="pmtiles_build_timeout", url=url,
                          seconds=_PMTILES_BUILD_TIMEOUT)
    if result.get("_error"):



        from .data_inspect import _add_vector_over_range_requests

        try:
            fallback = _add_vector_over_range_requests(url, name, args.get("layer"))
        except Exception:  # noqa: BLE001
            return result
        if not fallback.get("_error"):
            fallback["_note"] = ("Read with GDAL over HTTP range requests: this QGIS could not open the "
                                 "archive as a vector tile layer. " + str(fallback.get("_note") or ""))
            return fallback
    return result


def _pmtiles_unreadable_here() -> dict | None:









    try:
        from osgeo import ogr
    except ImportError:
        return None
    try:
        if ogr.GetDriverByName("PMTiles") is not None:
            return None
    except Exception:  # noqa: BLE001
        return None
    return tool_error("This QGIS build has no PMTiles driver, so a PMTiles archive cannot be read here.",
                      "EXECUTION_FAILED", hint="pmtiles_driver_missing")


def _add_pmtiles_layer(args: dict) -> dict:







    url = args.get("url")
    if not url:
        return tool_error("url is required", "INVALID_ARGS")
    name = args.get("name")
    mode = str(args.get("mode") or "extract").strip().lower()
    if mode not in ("extract", "auto", "tiles"):
        return tool_error(f"'{mode}' is not a way to load a PMTiles archive.", "INVALID_ARGS",
                          hint="pmtiles_mode_unknown")

    refusal = _pmtiles_unreadable_here()
    if refusal:
        return refusal
    header = _probe_pmtiles(url)
    if header.get("_error"):
        return header
    if _pmtiles_cancelled():
        return _pmtiles_stopped(url)

    result = (_add_pmtiles_as_tiles(url, name, args) if mode == "tiles"
              else _add_pmtiles_extract(url, name, args, header.get("max_zoom"), header.get("head") or b""))
    dataset_docs.attach(result, url)
    return result
