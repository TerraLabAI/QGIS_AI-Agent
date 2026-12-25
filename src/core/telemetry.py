# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

import math
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

from qgis.core import QgsTask
from qgis.PyQt.QtCore import QTimer

from . import telemetry_events as ev
from .host_platform import os_info, plugin_version, qgis_version
from .log_scrub import is_secret_key, scrub_secrets
from .privacy_notice import has_accepted_privacy_notice
from .qt_compat import task_flags
from .served_state import PRODUCT_ID
from .settings import profile_settings
from .task_start import add_task

SOURCE = "qgis_plugin"
TELEMETRY_ENABLED_KEY = "TerraLab/telemetry_enabled"

BATCH_MAX = 10
POST_MAX = 50
QUEUE_HARD_MAX = 200
PRE_AUTH_MAX = 50
FLUSH_INTERVAL_S = 60
RETRY_BACKOFF_S = 2.0




FINAL_TIMEOUT_MS = 3_000
STRING_MAX = 64
ENABLED_CACHE_S = 5.0




MAX_INFLIGHT = 1



SEND_TIMEOUT_MS = 8_000


LIFECYCLE = frozenset({
    ev.PLUGIN_FIRST_OPEN, ev.PLUGIN_OPENED, ev.PLUGIN_ACTIVATED, ev.PLUGIN_ERROR, ev.PLUGIN_UPDATED,
    ev.TELEMETRY_OPT_CHANGED, ev.TUTORIAL_OPENED, ev.PAIRING_STARTED, ev.PAIRING_FAILED, ev.PAIRING_CANCELLED,
})

FLUSH_NOW = frozenset({
    ev.AGENT_RUN_ENDED, ev.QUOTA_EXHAUSTED, ev.PLUGIN_ERROR,
    ev.TELEMETRY_OPT_CHANGED, ev.ACCOUNT_SIGNED_OUT,
})

_lock = threading.Lock()
_batch: list = []
_pending_pre_auth: list = []
_session_id = uuid.uuid4().hex
_enabled_cache: dict = {"value": None, "at": 0.0}
_flush_timer: QTimer | None = None
_auth_provider = None
_inflight: list = []
_first_open_key = "AIAgent/telemetry_first_open_sent"
FIRST_RUN_KEY = "AIAgent/telemetry_first_run_sent"
_first_paid_run_key = "AIAgent/telemetry_first_paid_run_sent"


_last_upsell: tuple = ("", 0.0)


def is_telemetry_enabled() -> bool:

    now = time.monotonic()
    cached = _enabled_cache["value"]
    if cached is not None and now - _enabled_cache["at"] < ENABLED_CACHE_S:
        return cached
    try:
        value = bool(profile_settings().value(TELEMETRY_ENABLED_KEY, True, type=bool))
    except Exception:  # nosec B110
        value = False
    _enabled_cache.update(value=value, at=now)
    return value


def set_telemetry_enabled(enabled: bool) -> None:





    if not enabled:
        track(ev.TELEMETRY_OPT_CHANGED, {"enabled": False}, flush_now=True)
    try:
        profile_settings().setValue(TELEMETRY_ENABLED_KEY, bool(enabled))
    except Exception:  # nosec B110
        pass
    _enabled_cache["value"] = None
    if enabled:
        track(ev.TELEMETRY_OPT_CHANGED, {"enabled": True}, flush_now=True)
    else:

        drop_queued_events(include_outbox=False)


def drop_queued_events(include_outbox: bool = True) -> None:
    with _lock:
        _batch.clear()
        _pending_pre_auth.clear()
    if include_outbox:
        for task in list(_inflight):
            try:
                task.cancel()
            except RuntimeError:
                pass


def new_session() -> None:

    global _session_id
    _session_id = uuid.uuid4().hex


def session_id() -> str:

    return _session_id


def set_auth_provider(provider) -> None:

    global _auth_provider
    _auth_provider = provider


def first_open_recorded() -> bool:

    try:
        settings = profile_settings()
        if settings.value(_first_open_key, False, type=bool):
            return False
        settings.setValue(_first_open_key, True)
        return True
    except Exception:  # noqa: BLE001
        return False


def first_run_recorded() -> bool:

    try:
        settings = profile_settings()
        if settings.value(FIRST_RUN_KEY, False, type=bool):
            return False
        settings.setValue(FIRST_RUN_KEY, True)
        return True
    except Exception:  # noqa: BLE001
        return False


def first_paid_run_recorded() -> bool:

    try:
        settings = profile_settings()
        if settings.value(_first_paid_run_key, False, type=bool):
            return False
        settings.setValue(_first_paid_run_key, True)
        return True
    except Exception:  # noqa: BLE001
        return False


def upsell_context() -> dict:

    where, at = _last_upsell
    if not where:
        return {}
    return {"where": where, "seconds_since_click": int(time.monotonic() - at)}



_ROUTE = re.compile(r"/[A-Za-z0-9_{}.\-/]{0,119}")


_STACK_LINE = re.compile(r"[A-Za-z0-9_]{1,60}\.py:[0-9]{1,8}:"
                         r"(?:[A-Za-z0-9_]{1,80}|<(?:lambda|module|listcomp|dictcomp|setcomp|genexpr)>)")


def clean(properties: dict | None, *, event: str = "") -> dict:





    out = {}
    if not isinstance(properties, dict):
        return out
    for key, value in properties.items():
        if (not isinstance(key, str) or len(key) > STRING_MAX or is_secret_key(key)
                or scrub_secrets(key) != key):
            continue
        if value is None or isinstance(value, (bool, int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            out[key] = value
        elif isinstance(value, str):
            if key == "stack":
                lines = value.split("\n", 8)
                if (event == ev.PLUGIN_ERROR and len(lines) <= 8 and all(_STACK_LINE.fullmatch(line) for line in lines)
                        and scrub_secrets(value) == value):
                    out[key] = value
                continue
            text = value.strip()

            max_len = 160 if key == "where" else STRING_MAX
            plain = (len(text) <= max_len and "/" not in text and "\\" not in text and "," not in text
                     and "@" not in text and not any(ord(c) < 32 for c in text))
            if ((key == "route" and _ROUTE.fullmatch(text)) or plain) and scrub_secrets(text) == text:
                out[key] = text
    return out


def _base_properties() -> dict:
    system, release, machine = os_info()
    props = {
        "product_id": PRODUCT_ID,
        "plugin_version": plugin_version(),
        "os": system,
        "os_version": release,
        "arch": machine,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "qgis_version": qgis_version() or "unknown",
        "session_id": _session_id,
        "registry_version": ev.REGISTRY_VERSION,
    }
    try:
        from .settings import Settings
        props["device_hash"] = Settings().device_hash
    except Exception:  # nosec B110
        pass
    return props


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def track(event: str, properties: dict | None = None, flush_now: bool = False) -> None:

    if not _on_main_thread():


        try:
            from qgis.PyQt.QtCore import QCoreApplication

            from .background import main_thread_invoker
            if QCoreApplication.instance() is not None:
                props = clean(properties, event=event)
                main_thread_invoker().invoke(lambda: track(event, props, flush_now))
        except Exception:  # nosec B110
            pass
        return
    if not event or not is_telemetry_enabled():
        return
    if event == ev.SUBSCRIBE_LINK_CLICKED:
        global _last_upsell
        _last_upsell = (str((properties or {}).get("where") or "")[:32], time.monotonic())
    try:
        record = {"event": event, "timestamp": _now_iso(),
                  "properties": {**_base_properties(), **clean(properties, event=event)}}
        record["properties"]["product_id"] = PRODUCT_ID
    except Exception:  # noqa: BLE001
        return




    if not has_accepted_privacy_notice():
        if event in LIFECYCLE:
            with _lock:
                if len(_pending_pre_auth) < PRE_AUTH_MAX:
                    _pending_pre_auth.append(record)
            _arm_flush_timer()
        return
    with _lock:
        _batch.append(record)
        _trim_locked()
        urgent = flush_now or event in FLUSH_NOW or len(_batch) >= BATCH_MAX
    if urgent:
        flush()
    _arm_flush_timer()


def track_setting(setting: str, value: object) -> None:

    text = "on" if value is True else "off" if value is False else str(value if value not in (None, "") else "auto")
    track(ev.SETTING_CHANGED, {"setting": setting, "value": text})


def _trim_locked() -> None:
    drop = len(_batch) - QUEUE_HARD_MAX
    if drop <= 0:
        return
    kept = []
    for record in _batch:
        if drop > 0 and record["event"] not in FLUSH_NOW:
            drop -= 1
            continue
        kept.append(record)
    _batch[:] = kept[drop:] if drop > 0 else kept


def _on_main_thread() -> bool:
    try:
        from qgis.PyQt.QtCore import QCoreApplication

        from .background import on_main_thread
        return QCoreApplication.instance() is not None and on_main_thread()
    except Exception:  # noqa: BLE001
        return False


def flush(final: bool = False) -> None:







    if not _on_main_thread():
        return
    if not is_telemetry_enabled():
        drop_queued_events()
        return



    if not has_accepted_privacy_notice():
        return
    capacity = max(0, MAX_INFLIGHT - len(_inflight)) * POST_MAX
    if not capacity:
        return
    with _lock:
        if not _batch and not _pending_pre_auth:
            return
    headers = _auth_headers()
    with _lock:
        if not headers:
            for record in _batch:
                if record["event"] in LIFECYCLE and len(_pending_pre_auth) < PRE_AUTH_MAX:
                    _pending_pre_auth.append(record)
            _batch.clear()
            return
        events = list(_pending_pre_auth) + list(_batch)
        _batch[:] = events[capacity:]
        events = events[:capacity]
        _pending_pre_auth.clear()
    if not events:
        return
    for start in range(0, len(events), POST_MAX):
        _start_flush_task(events[start:start + POST_MAX], dict(headers), final)


def _auth_headers() -> dict:
    try:
        headers = _auth_provider() if _auth_provider is not None else {}
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(headers, dict) or not headers.get("Authorization"):
        return {}
    return headers


class _TelemetryFlushTask(QgsTask):


    def __init__(self, events: list, auth: dict, final: bool = False):
        super().__init__("AI Agent telemetry", task_flags(QgsTask, hidden=True))
        self._events = list(events)


        self._auth = dict(auth)
        self._final = bool(final)

    def run(self) -> bool:
        attempts = 1 if self._final else 2
        payload = [{k: v for k, v in ev_row.items() if k != "_retried"} for ev_row in self._events]
        for attempt in range(attempts):
            if self.isCanceled():
                return False
            try:

                from ..api.terralab_client import TerraLabClient

                result = TerraLabClient().send_telemetry_batch(
                    payload, self._auth, timeout_ms=FINAL_TIMEOUT_MS if self._final else SEND_TIMEOUT_MS)
                if not isinstance(result, dict) or not result.get("error"):
                    return True
            except Exception:  # nosec B110
                pass
            if attempt + 1 < attempts:

                end = time.monotonic() + RETRY_BACKOFF_S
                while time.monotonic() < end:
                    if self.isCanceled():
                        return False
                    time.sleep(0.1)
        return False

    def finished(self, result: bool) -> None:
        self._auth.clear()
        if not result and not self._final and self._events:
            requeue = [dict(row, _retried=True) for row in self._events if not row.get("_retried")]
            if requeue:
                with _lock:
                    _batch[:0] = requeue
                    _trim_locked()
        self._events.clear()

        def _drop(task=self):
            try:
                _inflight.remove(task)
            except ValueError:
                pass
        try:
            QTimer.singleShot(0, _drop)
        except Exception:  # noqa: BLE001
            _drop()


def _start_flush_task(events: list, auth: dict, final: bool = False) -> None:
    task = None
    try:
        task = _TelemetryFlushTask(events, auth, final)
        _inflight.append(task)
        if not add_task(task):
            _inflight.remove(task)
    except Exception:  # nosec B110
        if task in _inflight:
            _inflight.remove(task)


def start_flush_timer() -> None:

    global _flush_timer
    if _flush_timer is not None or not _on_main_thread():
        return
    try:
        timer = QTimer()
        timer.setInterval(FLUSH_INTERVAL_S * 1000)
        timer.timeout.connect(_on_timer)
        timer.start()
        _flush_timer = timer
    except Exception:  # nosec B110
        _flush_timer = None


def _arm_flush_timer() -> None:

    timer = _flush_timer
    if timer is None:
        return
    try:
        if not timer.isActive():
            timer.start()
    except Exception:  # nosec B110
        pass


def _on_timer() -> None:
    try:
        flush()
    except Exception:  # nosec B110
        pass


    with _lock:
        idle = not _batch and not _pending_pre_auth
    timer = _flush_timer
    if idle and timer is not None:
        try:
            timer.stop()
        except Exception:  # nosec B110
            pass


def stop_flush_timer() -> None:
    global _flush_timer
    timer, _flush_timer = _flush_timer, None
    if timer is None:
        return
    try:
        timer.stop()
        timer.timeout.disconnect(_on_timer)
        timer.deleteLater()
    except Exception:  # nosec B110
        pass


def shutdown() -> None:









    global _auth_provider

    try:
        flush(final=True)
    except Exception:  # nosec B110
        pass
    stop_flush_timer()
    _auth_provider = None
