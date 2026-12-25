# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















from __future__ import annotations

import copy
import json
import os
import random
import re
import secrets
import time
import uuid
from urllib.parse import quote, urlencode, urlsplit

from qgis.core import Qgis, QgsMessageLog, QgsNetworkAccessManager
from qgis.PyQt.QtCore import QByteArray, QCoreApplication, QUrl
from qgis.PyQt.QtNetwork import QNetworkProxy, QNetworkReply, QNetworkRequest

from ..core.background import on_main_thread, run_on_main_thread
from ..core.dev_env import dev_env
from ..core.host_platform import os_info, plugin_version, qgis_version
from ..core.log_scrub import scrub_secrets
from ..core.net_hosts import retry_after_seconds
from ..core.served_state import PRODUCT_ID

TERRALAB_BASE_URL_DEFAULT = "https://terra-lab.ai"
_LOG_TAG = "AI Agent"

_TIMEOUT_API = 30_000

_SLOW_CALL_S = 3.0


_TIMEOUT_INTERACTIVE = 20_000


_TIMEOUT_LOGIN_LINK = 15_000



HARD_CONNECTIVITY_CODES = frozenset({"DNS_ERROR", "CONNECTION_REFUSED", "PROXY_ERROR", "NO_INTERNET"})

_NE = getattr(QNetworkReply, "NetworkError", QNetworkReply)
_HostNotFound = getattr(_NE, "HostNotFoundError", None)
_ConnRefused = getattr(_NE, "ConnectionRefusedError", None)
_Timeout = getattr(_NE, "TimeoutError", None)
_OpCanceled = getattr(_NE, "OperationCanceledError", None)
_SslFailed = getattr(_NE, "SslHandshakeFailedError", None)
_ContentDenied = getattr(_NE, "ContentAccessDenied", None)
_AuthRequired = getattr(_NE, "AuthenticationRequiredError", None)
_UnknownNetwork = getattr(_NE, "UnknownNetworkError", None)
_NoNetworkError = getattr(_NE, "NoError", 0)
_CONNECT_FAILURE_ERRORS = set(filter(None, [
    getattr(_NE, "TemporaryNetworkFailureError", None),
    getattr(_NE, "NetworkSessionFailedError", None),
]))
_PROXY_ERRORS = set(filter(None, [
    getattr(_NE, name, None) for name in (
        "ProxyConnectionRefusedError", "ProxyConnectionClosedError", "ProxyNotFoundError",
        "ProxyTimeoutError", "ProxyAuthenticationRequiredError", "UnknownProxyError")
]))
_ProxyType = getattr(QNetworkProxy, "ProxyType", QNetworkProxy)
_NOT_A_PROXY = (_ProxyType.NoProxy, _ProxyType.DefaultProxy)
_Attr = getattr(QNetworkRequest, "Attribute", QNetworkRequest)
_HTTP_STATUS_ATTR = getattr(_Attr, "HttpStatusCodeAttribute", None)
_REDIRECT_ATTR = getattr(_Attr, "RedirectPolicyAttribute", None)
_RedirectPolicy = getattr(QNetworkRequest, "RedirectPolicy", QNetworkRequest)
_NO_LESS_SAFE_REDIRECT = getattr(_RedirectPolicy, "NoLessSafeRedirectPolicy", None)
_SAME_ORIGIN_REDIRECT = getattr(_RedirectPolicy, "SameOriginRedirectPolicy", None)

_WORTH_ASKING_AGAIN_CODES = ("TIMEOUT", "NO_INTERNET", "NETWORK_ERROR")
_RATE_LIMITED_STATUS = 429

_WAIT_STATUSES = (_RATE_LIMITED_STATUS, 503)
_NOT_MODIFIED_STATUS = 304
_RETRY_AFTER_MAX_S = 10.0
_RETRY_PAUSE_MIN_S = 0.3
_RETRY_PAUSE_MAX_S = 0.8
_SERVER_CONTACT_TTL_S = 180.0
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_REQUEST_BYTES = 2 * 1024 * 1024



_MAX_CROP_REQUEST_BYTES = 4_100_000
REQUEST_TOO_LARGE = "Request is too large"
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_ETAG_RE = re.compile(r'^(W/)?"[\x21\x23-\x7e]{1,128}"$')





_config_validators: dict[str, tuple[str, dict]] = {}


def tr(text: str) -> str:
    return QCoreApplication.translate("TerraLabClient", text)


def _log_warning(msg: str):
    QgsMessageLog.logMessage(scrub_secrets(msg), _LOG_TAG, level=Qgis.MessageLevel.Warning)


def _scrub_urls(text: str) -> str:
    return _URL_RE.sub("<url>", text or "")


def terralab_base_url() -> str:
    raw = str(dev_env("TERRALAB_BASE_URL") or TERRALAB_BASE_URL_DEFAULT).strip()
    if not raw:
        return TERRALAB_BASE_URL_DEFAULT
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower()
        local = host in _LOCAL_HOSTS
        valid_scheme = parsed.scheme == "https" or (parsed.scheme == "http" and local)
        if not valid_scheme or not host or parsed.username or parsed.password or parsed.query:
            raise ValueError
        return raw.rstrip("/")
    except (TypeError, ValueError):
        _log_warning("Ignoring an invalid configured service URL")
        return TERRALAB_BASE_URL_DEFAULT


def own_cache_entry(url: str) -> str:










    return f"{url}{'&' if '?' in url else '?'}_={secrets.token_hex(6)}"


def config_query(product: str, lang: str = "") -> str:
    params = {"product": product}
    if lang:
        params["lang"] = lang[:5]
    params["v"] = plugin_version()
    if qgis_version():
        params["qgis"] = qgis_version()
    try:
        params["os"] = os_info()[0]
    except Exception:  # nosec B110
        pass
    return f"/api/plugin/config?{urlencode(params)}"


_last_server_contact_monotonic: float | None = None


def note_server_contact() -> None:
    global _last_server_contact_monotonic
    _last_server_contact_monotonic = time.monotonic()


def server_reached_recently() -> bool:
    stamp = _last_server_contact_monotonic
    if stamp is None:
        return False
    age = time.monotonic() - stamp
    return 0.0 <= age <= _SERVER_CONTACT_TTL_S


def _apply_redirect_policy(req: QNetworkRequest, has_auth: bool) -> None:


    if _REDIRECT_ATTR is None:
        return
    policy = _SAME_ORIGIN_REDIRECT if has_auth else _NO_LESS_SAFE_REDIRECT
    if policy is not None:
        req.setAttribute(_REDIRECT_ATTR, policy)


def _log_timing(req, reply, path: str, http_status, seconds: float) -> None:


    if os.environ.get("AI_AGENT_PERF") != "1" and seconds < _SLOW_CALL_S:
        return
    try:
        request_id = bytes(req.rawHeader(b"X-TerraLab-Request-Id")).decode("ascii", "replace")
        server = bytes(reply.rawHeader(b"Server-Timing")).decode("ascii", "replace")[:200] if reply is not None else ""
        QgsMessageLog.logMessage(f"perf site {path.split('?', 1)[0]} id={request_id} status={http_status} "
                                 f"ms={round(seconds * 1000)} server={server or '-'}", _LOG_TAG,
                                 level=Qgis.MessageLevel.Info)
    except Exception:  # nosec B110
        pass


def _parse_json_body(raw_body: str, allow_list: bool = False):
    parsed = json.loads(raw_body)
    if isinstance(parsed, dict):
        return parsed
    if allow_list and isinstance(parsed, list):
        return parsed
    return None


def _named_error_text(body: dict) -> str:
    for key in ("error", "message", "detail"):
        value = body.get(key)
        if isinstance(value, str):
            if value.strip():
                return value.strip()[:400]
            continue
        if value:
            return str(value)[:400]
    return ""


def _error_shaped(body: dict, fallback_code: str, fallback_msg: str) -> dict:



    answer = {}


    for key in ("code", "error", "message", "detail", "retry_after", "purge_after", "status",
                "reason", "used", "limit", "period_end", "failure_code", "field",
                "used_km2", "limit_km2", "needed_km2"):
        value = body.get(key)
        if isinstance(value, str):
            answer[key] = value[:400]
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            answer[key] = value
    if "error" not in answer:
        answer["error"] = _named_error_text(body) or fallback_msg
    if not answer.get("code"):
        answer["code"] = fallback_code
    return answer


def _unreadable_answer() -> dict:
    return {
        "error": tr("The reply did not come from the service. If this network has a sign-in page, open it in your "
                    "browser, then retry."),
        "code": "UNREADABLE_RESPONSE",
    }


def _http_status_of(reply) -> int | None:
    if reply is None or _HTTP_STATUS_ATTR is None:
        return None
    try:
        attr = reply.attribute(_HTTP_STATUS_ATTR)
        return None if attr is None else int(attr)
    except (TypeError, ValueError, RuntimeError):
        return None


def _retry_after_s(reply) -> float:
    try:
        raw = bytes(reply.rawHeader(b"Retry-After")).decode("ascii", "replace")
    except Exception:
        raw = ""
    value = retry_after_seconds(raw)
    if value is None:
        return 0.0
    return min(value, _RETRY_AFTER_MAX_S)


def _retry_pause_s() -> float:
    return random.uniform(_RETRY_PAUSE_MIN_S, _RETRY_PAUSE_MAX_S)  # nosec B311


def _worth_asking_again(answer, http_status: int | None) -> bool:
    if http_status == _RATE_LIMITED_STATUS:
        return True
    if not isinstance(answer, dict) or "error" not in answer:
        return False
    return str(answer.get("code") or "").upper() in _WORTH_ASKING_AGAIN_CODES


def _classify_qt_error(qt_error, error_string: str, http_status: int | None,
                       service_reachable: bool = False, through_proxy: bool = False) -> tuple[str, str]:




    qt_error_num = getattr(qt_error, "value", qt_error)
    _log_warning(f"Network error: qt_error={qt_error_num}, http_status={http_status}, "
                 f"detail={_scrub_urls(error_string or '')[:300]}")
    if qt_error == _HostNotFound:
        return "DNS_ERROR", tr("Cannot reach the server. Check your internet connection.")
    if qt_error == _ConnRefused:
        return "CONNECTION_REFUSED", tr("Server refused the connection.")
    if qt_error == _Timeout or (_OpCanceled is not None and qt_error == _OpCanceled):
        if http_status is None:
            if service_reachable:
                return "TIMEOUT", tr("Request timed out. Check your connection or try again.")
            return "NO_INTERNET", tr("Network error. Check your internet connection.")
        return "TIMEOUT", tr("Request timed out. Check your connection or try again.")
    if qt_error == _SslFailed:
        return "SSL_ERROR", tr("Certificate error. Your network may block secure connections.")




    if qt_error in _PROXY_ERRORS or (through_proxy and qt_error == _UnknownNetwork and http_status is None):
        return "PROXY_ERROR", tr("Proxy connection failed. Check QGIS proxy settings (Settings > Options > Network).")
    if qt_error in (_ContentDenied, _AuthRequired) and http_status == 401:
        return "AUTH_ERROR", tr("Authentication failed. Please sign in again.")
    if http_status is not None and http_status >= 500:
        return "SERVER_ERROR", tr("The service is down for now. Your connection is fine: try again in a few minutes.")
    if http_status is not None:

        return ("NETWORK_ERROR" if http_status < 400 else "SERVER_ERROR",
                tr("Unexpected server response. Try again."))
    if qt_error in _CONNECT_FAILURE_ERRORS:
        return "NO_INTERNET", tr("Network error. Check your internet connection.")
    return "NETWORK_ERROR", tr("Connection interrupted. Try again.")


def _went_through_proxy(reply) -> bool:







    try:
        url = reply.request().url()
        if on_main_thread():
            return _proxied(url)
        return bool(run_on_main_thread(_proxied, url, timeout=5))
    except Exception:  # noqa: BLE001
        return False


def _proxied(url) -> bool:

    from ..core.ws_proxy import resolve_proxy

    host = str(url.host() or "")
    if not host:
        return False
    secure = str(url.scheme() or "").lower() == "https"
    port = url.port(443 if secure else 80)
    return resolve_proxy(host, port, secure) is not None


def _classify_network_error(reply, detail: str = "") -> tuple[str, str]:

    try:
        qt_error = reply.error() if reply is not None else _UnknownNetwork
        detail = detail or reply.errorString()
    except (AttributeError, RuntimeError):
        qt_error = _UnknownNetwork
    http_status = _http_status_of(reply)
    through_proxy = (reply is not None and qt_error == _UnknownNetwork and http_status is None
                     and _went_through_proxy(reply))
    return _classify_qt_error(qt_error, detail, http_status,
                              service_reachable=server_reached_recently(), through_proxy=through_proxy)


class TerraLabClient:


    def __init__(self, base_url: str | None = None):
        if base_url is None:
            base_url = self._read_base_url()
        self.base_url = base_url.rstrip("/")

    @staticmethod
    def _read_base_url() -> str:
        return terralab_base_url()

    def _resolve_url(self, path_or_url: str) -> str:
        path_or_url = str(path_or_url or "")
        url = path_or_url if path_or_url.startswith(("http://", "https://")) else f"{self.base_url}{path_or_url}"
        self._reject_cleartext_remote(url)
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("Invalid service URL")
        return url

    @staticmethod
    def _reject_cleartext_remote(url: str) -> None:

        if not url.startswith("http://"):
            return
        try:
            host = (urlsplit(url).hostname or "").lower()
        except Exception:
            host = "?"
        if host not in _LOCAL_HOSTS:
            raise ValueError("Refusing to send an authenticated request over plain HTTP to a "
                             "remote host (the key would travel in cleartext). Use HTTPS.")

    def get_usage(self, auth: dict, lang: str = "") -> dict:

        path = f"/api/plugin/usage?{urlencode({'lang': lang[:5]})}" if lang else "/api/plugin/usage"
        return self._request("GET", path, auth=auth,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def image_upload_url(self, auth: dict, image_format: str) -> dict:
        body = json.dumps({"format": image_format}).encode("utf-8")
        return self._request("POST", "/api/ai-agent/image/upload-url", auth=auth, body=body, require_body=True)

    def image_generate(self, auth: dict, request: dict) -> dict:


        body = json.dumps(request).encode("utf-8")
        return self._request("POST", "/api/ai-agent/image/generate", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_API, require_body=True)

    def image_status(self, auth: dict, request_id: str, wait_s: int = 8) -> dict:
        path = "/api/ai-agent/image/generate/status?" + urlencode({"request_id": request_id, "wait": wait_s})
        return self._request("GET", path, auth=auth, timeout_ms=(wait_s + 15) * 1000, require_body=True)

    def image_cancel(self, auth: dict, request_id: str) -> dict:
        body = json.dumps({"request_id": request_id}).encode("utf-8")
        return self._request("POST", "/api/ai-agent/image/generate/cancel", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_INTERACTIVE)

    def seg_run_plan(self, auth: dict, prompt: str, zone_area_m2: float, zone_long_side_m: float = 0.0) -> dict:



        request = {"prompt": prompt[:64], "zone_area_m2": zone_area_m2, "capabilities": ["run_policy_trim"]}
        if zone_long_side_m > 0:

            request["zone_long_side_m"] = zone_long_side_m
        body = json.dumps(request).encode("utf-8")
        return self._request("POST", "/api/plugin/seg-run-plan", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def seg_predict(self, auth: dict, request: dict) -> dict:

        body = json.dumps(request).encode("utf-8")
        return self._request("POST", "/api/ai-agent/seg/predict", auth=auth, body=body,
                             timeout_ms=95_000, require_body=True, max_body=_MAX_CROP_REQUEST_BYTES)

    def get_account(self, auth: dict, include_usage: bool = False, lang: str = "") -> dict:

        params = {"include": "usage"} if include_usage else {}
        if include_usage and lang:
            params["lang"] = lang[:5]
        path = f"/api/plugin/account?{urlencode(params)}" if params else "/api/plugin/account"
        return self._request("GET", path, auth=auth, timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def post_team_request(self, auth: dict, answers: dict) -> dict:



        body = json.dumps(answers).encode("utf-8")
        return self._request("POST", "/api/plugin/team-request", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def get_data_retention(self, auth: dict) -> dict:

        return self._request("GET", "/api/plugin/data-retention", auth=auth,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def set_data_retention(self, auth: dict, days: int | None) -> dict:

        body = json.dumps({"history_retention_days": days}).encode("utf-8")
        return self._request("POST", "/api/plugin/data-retention", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def get_config(self, product: str = PRODUCT_ID, lang: str = "", auth: dict | None = None) -> dict:



        path = config_query(product, lang)
        held = _config_validators.get(product)
        meta: dict = {}
        answer = self._request("GET", path, auth=auth or None, timeout_ms=_TIMEOUT_INTERACTIVE,
                               require_body=True, meta=meta,
                               extra_headers={"If-None-Match": held[0]} if held else None)
        if held and isinstance(answer, dict) and answer.get("not_modified") is True:
            return copy.deepcopy(held[1])
        if isinstance(answer, dict) and "error" not in answer:
            etag = meta.get("etag")
            if etag:
                _config_validators[product] = (etag, copy.deepcopy(answer))
            else:
                _config_validators.pop(product, None)
        return answer

    def send_telemetry_batch(self, events: list, auth: dict, timeout_ms: int | None = None) -> dict:

        if not isinstance(events, list):
            return {"error": "Invalid telemetry batch", "code": "CLIENT_ERROR"}
        safe_events = [event for event in events[:50] if isinstance(event, dict)]
        body = json.dumps({"events": safe_events}, separators=(",", ":")).encode("utf-8")
        return self._request("POST", "/api/plugin/track", auth=auth, body=body,
                             timeout_ms=timeout_ms or _TIMEOUT_INTERACTIVE, require_body=True)

    def send_feedback(self, report: dict, auth: dict) -> dict:

        body = json.dumps(report, separators=(",", ":")).encode("utf-8")
        return self._request("POST", "/api/plugin/problem-report", auth=auth, body=body,
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def get_plugin_login_link(self, target: str, cta_source: str, auth: dict | None = None,
                              locale: str | None = None) -> dict:

        target = str(target or "")

        named = re.fullmatch(r"[a-z][a-z-]{0,39}", target) is not None
        if not named and (not target.startswith("/") or target.startswith("//") or "\\" in target
                          or any(ord(char) < 32 or ord(char) == 127 for char in target)):
            return {"error": "Invalid login target", "code": "CLIENT_ERROR"}
        payload: dict = {"target": target, "cta_source": cta_source, "plugin_version": plugin_version()}
        if locale:
            payload["locale"] = locale
        return self._request("POST", "/api/plugin/login-link", auth=auth,
                             body=json.dumps(payload).encode("utf-8"),
                             timeout_ms=_TIMEOUT_LOGIN_LINK, require_body=True)

    def delete_account(self, auth: dict, confirm: str) -> dict:






        payload = {"confirm": confirm}
        return self._request("POST", "/api/plugin/account/delete", auth=auth,
                             body=json.dumps(payload).encode("utf-8"),
                             timeout_ms=_TIMEOUT_INTERACTIVE, require_body=True)

    def poll_pairing(self, code: str, timeout_ms: int = 10_000) -> dict:


        code = str(code or "").strip()
        if not code or len(code) > 256:
            return {"error": "Invalid pairing code", "code": "CLIENT_ERROR"}
        answer = self._request("GET", f"/api/plugin/pair/poll?code={quote(code, safe='')}",
                               timeout_ms=timeout_ms, require_body=True)
        if isinstance(answer, dict) and "error" in answer:
            answer.pop("status", None)
        return answer

    def start_pairing_v2(self, secret_hash: str, loopback_port: int | None,
                         ttl: int = 1800) -> tuple[dict, int | None]:


        body = json.dumps({"product": PRODUCT_ID, "secret_hash": secret_hash,
                           "loopback_port": loopback_port, "ttl": int(ttl)}).encode("utf-8")
        answer, http_status, _ = self._request_once("POST", "/api/plugin/pair/start", None, body,
                                                    10_000, False, True)
        return (answer if isinstance(answer, dict) else {}), http_status

    def claim_pairing(self, code: str, secret: str, grant: str = "", user_code: str = "",
                      timeout_ms: int = 10_000) -> tuple[dict, int | None]:


        payload = {"code": str(code or ""), "secret": str(secret or "")}
        if grant:
            payload["grant"] = str(grant)
        else:
            payload["user_code"] = str(user_code or "")
        answer, http_status, _ = self._request_once("POST", "/api/plugin/pair/claim", None,
                                                    json.dumps(payload).encode("utf-8"),
                                                    timeout_ms, False, True)
        return (answer if isinstance(answer, dict) else {}), http_status

    def cancel_pairing(self, code: str) -> dict:
        code = str(code or "").strip()
        if not code or len(code) > 256:
            return {"error": "Invalid pairing code", "code": "CLIENT_ERROR"}
        body = json.dumps({"code": code, "product": PRODUCT_ID}).encode("utf-8")
        return self._request("POST", "/api/plugin/pair/cancel", body=body, timeout_ms=5_000)

    def _make_qnetwork_request(self, auth: dict | None, timeout_ms: int, path: str,
                               extra_headers: dict | None = None) -> QNetworkRequest:
        req = QNetworkRequest(QUrl(own_cache_entry(self._resolve_url(path))))
        req.setRawHeader(b"Content-Type", b"application/json")
        req.setRawHeader(b"X-Plugin-Version", plugin_version().encode("ascii", "replace"))

        req.setRawHeader(b"X-TerraLab-Request-Id", uuid.uuid4().hex.encode("ascii"))
        if hasattr(req, "setTransferTimeout"):
            req.setTransferTimeout(max(1_000, min(int(timeout_ms), 120_000)))
        _apply_redirect_policy(req, bool(auth))
        headers = {**(auth or {}), **(extra_headers or {})}
        if headers:
            for key, value in headers.items():
                if not _HEADER_NAME_RE.fullmatch(str(key)):
                    raise ValueError("Invalid request header")
                value = str(value)
                if (len(value) > 4096 or any(ord(char) < 32 or ord(char) == 127
                                             for char in value)):
                    raise ValueError("Invalid request header value")
                req.setRawHeader(str(key).encode("ascii"), value.encode("utf-8"))
        return req

    def _request(self, method: str, path: str, auth: dict | None = None, body: bytes | None = None,
                 timeout_ms: int | None = None, allow_list: bool = False,
                 require_body: bool = False, extra_headers: dict | None = None,
                 meta: dict | None = None, max_body: int = _MAX_REQUEST_BYTES):




        if timeout_ms is None:
            timeout_ms = _TIMEOUT_API


        state: dict = {} if meta is None else meta
        answer, http_status, _ = self._request_once(
            method, path, auth, body, timeout_ms, allow_list, require_body, state, extra_headers, max_body)
        if method == "GET" and _worth_asking_again(answer, http_status):
            time.sleep(state.get("retry_after_s") or _retry_pause_s())
            answer, _, _ = self._request_once(
                method, path, auth, body, timeout_ms, allow_list, require_body, state, extra_headers, max_body)
        if isinstance(answer, dict) and answer.get("error") and state.get("retry_after_s") \
                and answer.get("retry_after") is None:
            answer["retry_after"] = state["retry_after_s"]
        return answer

    def _request_once(self, method: str, path: str, auth: dict | None, body: bytes | None,
                      timeout_ms: int, allow_list: bool, require_body: bool, state: dict | None = None,
                      extra_headers: dict | None = None, max_body: int = _MAX_REQUEST_BYTES):
        state = {} if state is None else state
        state["retry_after_s"] = 0.0
        state.pop("etag", None)
        method = str(method or "").upper()
        if body is not None and len(body) > max_body:
            return ({"error": REQUEST_TOO_LARGE, "code": "CLIENT_ERROR"}, None, False)
        try:
            req = self._make_qnetwork_request(auth, timeout_ms, path, extra_headers)
        except ValueError as err:
            return ({"error": str(err), "code": "CLIENT_ERROR"}, None, False)












        asked = time.monotonic()
        if method == "GET":
            reply = QgsNetworkAccessManager.blockingGet(req, "", True)
        elif method == "POST":
            reply = QgsNetworkAccessManager.blockingPost(req, QByteArray(body) if body else QByteArray())
        else:
            return ({"error": f"Unsupported method: {method}", "code": "CLIENT_ERROR"}, None, False)

        http_status = _http_status_of(reply)
        _log_timing(req, reply, path, http_status, time.monotonic() - asked)
        if http_status == _NOT_MODIFIED_STATUS and "If-None-Match" in (extra_headers or {}):

            note_server_contact()
            return ({"not_modified": True}, http_status, False)




        try:
            reply_error = reply.error() if reply is not None else _UnknownNetwork
        except Exception:  # noqa: BLE001
            reply_error = _NoNetworkError
        empty_get = False
        if reply_error == _NoNetworkError and method == "GET":
            try:
                empty_get = reply is not None and not bytes(reply.content())
            except (AttributeError, RuntimeError, TypeError):
                empty_get = False
        if reply_error != _NoNetworkError or empty_get:
            detail = "empty response" if empty_get else ""
            if http_status is not None:
                note_server_contact()
            if http_status in _WAIT_STATUSES and reply is not None:
                state["retry_after_s"] = _retry_after_s(reply)
            if reply is not None and http_status is not None and http_status >= 400:
                raw = self._read_reply_body(reply)
                if raw:
                    try:
                        parsed = _parse_json_body(raw)
                    except Exception:
                        parsed = None
                    if parsed is not None:
                        code, msg = _classify_network_error(reply, detail)
                        return (_error_shaped(parsed, code, msg), http_status, True)
            code, msg = _classify_network_error(reply, detail)
            return ({"error": msg, "code": code}, http_status, False)

        raw_body, why = self._read_body(reply)
        if raw_body is None:
            if why == "RESPONSE_TOO_LARGE":
                _log_warning("Response exceeded the client size limit")
                return ({"error": "Server response is too large", "code": "RESPONSE_TOO_LARGE"},
                        http_status, False)
            return ({"error": "The server's answer was not valid UTF-8", "code": "SERVER_ERROR"},
                    http_status, False)
        note_server_contact()
        if http_status in _WAIT_STATUSES:
            state["retry_after_s"] = _retry_after_s(reply)

        if http_status is not None and http_status >= 400:
            _log_warning(f"HTTP {http_status} error response")
            try:
                error_body = _parse_json_body(raw_body)
            except Exception:
                error_body = None
            if error_body is None:
                return ({"error": f"Server error (HTTP {http_status})", "code": "SERVER_ERROR"}, http_status, False)
            return (_error_shaped(error_body, "SERVER_ERROR", f"Server error (HTTP {http_status})"), http_status, True)

        if not raw_body:
            if require_body:
                _log_warning("Empty body on a route that must carry one")
                return (_unreadable_answer(), http_status, False)
            return ({}, http_status, False)
        try:
            parsed = _parse_json_body(raw_body, allow_list=allow_list)
        except json.JSONDecodeError:
            parsed = None
        if parsed is None:
            _log_warning(f"Invalid JSON response ({len(raw_body)} bytes)")
            if require_body:
                return (_unreadable_answer(), http_status, False)
            return ({"error": "Invalid server response", "code": "SERVER_ERROR"}, http_status, False)
        try:
            etag = bytes(reply.rawHeader(b"ETag")).decode("ascii").strip()
        except (AttributeError, RuntimeError, TypeError, UnicodeDecodeError):
            etag = ""
        if _ETAG_RE.fullmatch(etag):
            state["etag"] = etag
        return (parsed, http_status, True)

    @staticmethod
    def _read_reply_body(reply) -> str | None:

        return TerraLabClient._read_body(reply)[0]

    @staticmethod
    def _read_body(reply) -> tuple[str | None, str]:








        try:
            data = bytes(reply.read(_MAX_RESPONSE_BYTES + 1))
        except (AttributeError, RuntimeError, TypeError):
            try:
                data = bytes(reply.content())
            except (AttributeError, RuntimeError, TypeError):
                return ("", "")
        if len(data) > _MAX_RESPONSE_BYTES:
            return (None, "RESPONSE_TOO_LARGE")
        try:
            return (data.decode("utf-8"), "")
        except UnicodeDecodeError:
            _log_warning(f"Response was not valid UTF-8 ({len(data)} bytes)")
            return (None, "SERVER_ERROR")
