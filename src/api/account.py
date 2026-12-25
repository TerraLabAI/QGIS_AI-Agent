# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Callable

from qgis.core import QgsApplication, QgsTask
from qgis.PyQt.QtCore import (
    QCoreApplication,
    QDateTime,
    QLocale,
    QObject,
    QSysInfo,
    Qt,
    QUrl,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QGuiApplication

from ..core import sibling_sign_in, telemetry
from ..core import telemetry_events as ev
from ..core.logger import log, log_warning
from ..core.qt_compat import disconnect_quietly, one_shot, task_flags, try_desktop_open
from ..core.served_state import (
    DASHBOARD_URL,
    PRICING_URL,
    build_utm_url,
    get_dashboard_url,
    get_payment_failed,
    get_pricing_url,
    set_more_tasks_offer,
    set_payment_failed,
    set_pro_offer,
    set_student_offer,
    set_team_card,
    set_yearly_offer,
)
from ..core.served_state import get_trial_checkout_url as served_trial_checkout_url
from ..core.settings import KEY_RE, Settings, key_prefix, reset_account_tag_cache
from ..core.task_start import add_task
from ..core.telemetry_errors import report_exception
from . import account_state
from .pairing_poll_task import PairingPollTask
from .pairing_v2 import PairingV2
from .terralab_client import HARD_CONNECTIVITY_CODES, PRODUCT_ID, TerraLabClient

_UTM = f"utm_source=qgis&utm_medium=plugin&utm_campaign={PRODUCT_ID}"
_REVALIDATE_EVERY_S = 900.0


_FOCUS_CHECK_GAP_S = 300.0
_UPGRADE_WATCH_S = 7200.0
_UPGRADE_CHECK_GAP_S = 10.0

_LINK_REPRESS_S = 10.0



_RETURN_CONFIRM_MS = 15_000

_PERIOD_END_MARGIN_S = 60.0
_TIMER_MAX_S = 2_000_000.0
_PLATFORM_MAX_LEN = 48
_cached_platform: str | None = None


def tr(text: str) -> str:
    return QCoreApplication.translate("Account", text)


def openable_https(url: object) -> bool:







    if not isinstance(url, str) or not url:
        return False
    try:
        from urllib.parse import urlsplit

        parsed = urlsplit(url)
    except ValueError:
        return False
    return (parsed.scheme == "https" and bool(parsed.hostname)
            and not parsed.username and not parsed.password
            and not any(ord(char) < 32 or ord(char) == 127 for char in url))


def _mark(key: str) -> str:

    return hashlib.sha256(key.encode("utf-8")).hexdigest() if key else ""


def auth_key_mark(auth: dict) -> str:
    return _mark(str(auth.get("Authorization") or "").removeprefix("Bearer "))


def _ui_lang() -> str:

    try:
        from ..core.i18n import current_locale

        return str(current_locale() or "")
    except Exception:  # noqa: BLE001
        return ""


def _seconds_until(iso: str) -> float | None:

    try:
        when = datetime.fromisoformat(str(iso or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (when - datetime.now(timezone.utc)).total_seconds()


def usage_to_runs(payload: dict) -> dict:

    payload = payload if isinstance(payload, dict) else {}
    return {"runs_used": payload.get("images_used"), "runs_limit": payload.get("images_limit"),
            "period_end": payload.get("period_end") or payload.get("reset_date") or "",
            "is_subscriber": payload.get("is_subscriber"),

            "trial_days_available": payload.get("trial_days_available"),
            "trial_ends_on": payload.get("trial_ends_on"),

            "plan_trial_ends_on": payload.get("plan_trial_ends_on"),

            "plan_trial_interval": payload.get("plan_trial_interval"),


            "offer_kind": payload.get("offer_kind"),

            "keep_url": site_url((payload.get("cancel_scheduled") or {}).get("keep_url")
                                 if isinstance(payload.get("cancel_scheduled"), dict) else ""),


            "keep_ends_on": (payload.get("cancel_scheduled") or {}).get("ends_on")
                            if isinstance(payload.get("cancel_scheduled"), dict) else None,


            "trial_cap": payload.get("trial_cap") if isinstance(payload.get("trial_cap"), dict) else None,

            "images": payload.get("images") if isinstance(payload.get("images"), dict) else None,

            "detection": payload.get("detection") if isinstance(payload.get("detection"), dict) else None}


def site_url(url: object) -> str:

    if not openable_https(url):
        return ""
    from urllib.parse import urlsplit

    host = (urlsplit(url).hostname or "").lower()
    return url if host == "terra-lab.ai" or host.endswith(".terra-lab.ai") else ""


def payment_failed(issue: object) -> dict | None:






    if not isinstance(issue, dict) or issue.get("kind") != "trial_charge_failed":
        return None
    reason = issue.get("reason")
    if reason and reason != "trial_card_declined":
        return None
    url = site_url(issue.get("pay_url"))
    if not url:
        return None
    if reason:
        return {"amount": "", "url": url, "declined": True}
    amount = issue.get("amount_label")
    amount = amount.strip() if isinstance(amount, str) else ""
    plain = 0 < len(amount) <= 24 and amount.isprintable() and not set(amount) & set("<>&\"'")
    return {"amount": amount if plain else "", "url": url, "declined": False}


def _with_cta_source(url: str, cta_source: str) -> str:

    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "cta_source"]
    return urlunsplit(parts._replace(query=urlencode(query + [("cta_source", cta_source)])))


def get_trial_checkout_url() -> str:
    return served_trial_checkout_url()


def get_plans_page_url(cta_source: str = "plugin") -> str:
    source = "".join(ch for ch in str(cta_source or "") if ch.isalnum() or ch == "_") or "plugin"
    return _with_cta_source(site_url(get_pricing_url()) or PRICING_URL, source)


def get_device_platform() -> str:

    global _cached_platform
    if _cached_platform is None:
        try:
            name = QSysInfo.prettyProductName() or ""
        except Exception:  # nosec B110
            name = ""
        name = " ".join(name.split()).encode("ascii", "ignore").decode("ascii")
        _cached_platform = name.strip()[:_PLATFORM_MAX_LEN]
    return _cached_platform


def stored_auth_header() -> dict:


    try:
        settings = Settings()
        if not settings.has_activation_key:
            return {}
        headers = {"Authorization": f"Bearer {settings.activation_key}", "X-Product-ID": PRODUCT_ID}
        try:
            headers["X-Device-Hash"] = settings.device_hash
            platform_label = get_device_platform()
            if platform_label:
                headers["X-Device-Platform"] = platform_label
        except Exception:  # nosec B110
            pass
        return headers
    except Exception:  # noqa: BLE001
        return {}


def format_local_date(stamp: str) -> str:






    raw = str(stamp or "").strip()
    if not raw:
        return ""
    for form in (Qt.DateFormat.ISODateWithMs, Qt.DateFormat.ISODate):
        when = QDateTime.fromString(raw, form)
        if when.isValid():
            return QLocale().toString(when.toLocalTime().date(), QLocale.FormatType.ShortFormat)
    return ""


class GenericRequestTask(QgsTask):


    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)

    def __init__(self, description: str, request_fn: Callable[[], Any], hidden: bool = True):
        super().__init__(description, task_flags(QgsTask, hidden))
        self._request_fn = request_fn
        self._result: Any = None
        self._failure: tuple[str, str] | None = None

    def is_active(self) -> bool:
        try:
            from ..core.qt_compat import enum_member
            active = (enum_member(QgsTask, "TaskStatus", "Running"),
                      enum_member(QgsTask, "TaskStatus", "Queued"),
                      enum_member(QgsTask, "TaskStatus", "OnHold"))
            return self.status() in active
        except Exception:
            return False

    def run(self) -> bool:
        if self.isCanceled():
            return False
        try:
            result = self._request_fn()
        except Exception as exc:  # noqa: BLE001

            report_exception(exc, "account_request", __name__)
            self._failure = (str(exc)[:300], "CLIENT_ERROR")
            return False
        if isinstance(result, dict) and "error" in result:
            self._failure = (str(result.get("error") or "")[:300], str(result.get("code") or "UNKNOWN"))
            return False
        self._result = result
        return True

    def finished(self, result: bool) -> None:
        if self.isCanceled():
            self._request_fn = lambda: None
            self._result = None
            return
        try:
            if result:
                self.succeeded.emit(self._result)
            else:
                message, code = self._failure or ("", "UNKNOWN")
                self.failed.emit(message, code)
        finally:


            self._request_fn = lambda: None
            self._result = None


class Account(QObject):
    state_changed = pyqtSignal(str, str)
    paired = pyqtSignal(str)
    signed_out = pyqtSignal()
    session_expired = pyqtSignal(str)
    pairing_started = pyqtSignal(str)
    pairing_address = pyqtSignal(str, str)
    pairing_browser_seen = pyqtSignal()
    pairing_stalled = pyqtSignal(str, str)
    pairing_link_back = pyqtSignal()
    pairing_failed = pyqtSignal(str, str)
    pairing_timeout = pyqtSignal()
    pairing_code_needed = pyqtSignal()
    usage_refreshed = pyqtSignal(object)
    account_loaded = pyqtSignal(object)
    account_failed = pyqtSignal(str, str)
    notice = pyqtSignal(str, str)
    browser_unavailable = pyqtSignal(str)
    checkout_not_finished = pyqtSignal()
    checkout_return_paid = pyqtSignal()

    SIGNED_OUT, PAIRING, ACTIVATED, LOCKED, EXPIRED = account_state.STATES

    def __init__(self, settings: Settings | None = None, parent=None):
        super().__init__(parent)
        self._settings = settings or Settings()
        self._client = TerraLabClient()
        self._pairing_worker: PairingPollTask | None = None
        self._pairing_cancel_task = None
        self._revalidate_task: GenericRequestTask | None = None
        self._account_task: GenericRequestTask | None = None
        self._delete_task: GenericRequestTask | None = None
        self._login_link_task: GenericRequestTask | None = None
        self._link_opened_at = float("-inf")
        self._link_target = ""
        self._pending_code = ""
        self._pairing_url = ""

        self._v2: PairingV2 | None = None
        self._last_key_validation_at = float("-inf")
        self._billing_warning_shown = False
        self._upgrade_watch_since = 0.0
        self._upgrade_checked_at = float("-inf")
        self._upgrade_watching = False

        self._return_armed = False
        self._return_check_pending = False

        self._return_confirming = False
        self._return_timer = one_shot(self, self._confirm_return)
        self._at_zero = False
        self._period_timer = one_shot(self, self._on_period_end)
        self._period_timer_for = ""

        self.signed_in_from: tuple[str, str] | None = None

        self._refused = False
        self._state = account_state.resting(self._stored())



        self._revalidate_asked = ""
        self._account_asked = ""
        self._balance_frame = 0
        self._account_frame = self._revalidate_frame = 0



        self._told = _mark(self.activation_key) if self._state == self.ACTIVATED else ""

        self._key_seen = self._state != self.SIGNED_OUT

    def _stored(self) -> str:
        if self._settings.activation_key_is_locked():
            return account_state.KEY_LOCKED
        if self._settings.has_activation_key:
            return account_state.KEY
        return account_state.KEY_REFUSED if self._refused else account_state.NO_KEY

    @property
    def state(self) -> str:
        return self._state

    def _move(self, event: str, message: str = "") -> bool:









        before = self._state
        stored = self._stored()
        after = account_state.step(before, event, stored)
        if after is None:
            log_warning(f"Account: {event} refused in state {before}")
            return False
        self._state = after

        kept_pairing = before == after == self.PAIRING and event != account_state.PAIR_START
        if after != before or (message and not kept_pairing):
            self.state_changed.emit(after, message)
        if stored in (account_state.KEY, account_state.KEY_LOCKED):
            self._key_seen, self._refused = True, False
            return True
        if self._told and event != account_state.SIGN_OUT:
            self._forget_plan()
        self._told = ""
        if self._key_seen and after in (self.SIGNED_OUT, self.EXPIRED):
            self._key_seen = False
            if event == account_state.SIGN_OUT:
                self.signed_out.emit()
            else:
                self.session_expired.emit(tr("Session expired. Sign in again to continue."))
        return True

    @property
    def activation_key(self) -> str:
        return self._settings.activation_key

    @property
    def has_activation_key(self) -> bool:
        return self._settings.has_activation_key

    @property
    def key_prefix(self) -> str:
        return key_prefix(self.activation_key)

    @property
    def device_hash(self) -> str:
        return self._settings.device_hash

    @property
    def base_url(self) -> str:
        return self._client.base_url

    def get_auth_header(self) -> dict:

        token = self.activation_key
        if not token:
            return {}
        headers = {"Authorization": f"Bearer {token}", "X-Product-ID": PRODUCT_ID}
        try:
            headers["X-Device-Hash"] = self.device_hash
            platform_label = get_device_platform()
            if platform_label:
                headers["X-Device-Platform"] = platform_label
        except Exception:  # nosec B110
            pass
        return headers

    def connect_url(self, code: str) -> str:



        from urllib.parse import quote
        safe_code = quote(str(code or ""), safe="")
        return (f"{self._client.base_url}/connect?code={safe_code}&product={PRODUCT_ID}"
                f"&ttl={int(PairingPollTask.CODE_TTL_S)}&{_UTM}&utm_content=connect")

    def start_pairing(self) -> None:


        self.cancel_pairing()
        v2 = PairingV2(self._client, self)
        v2.started.connect(self._on_v2_started)
        v2.legacy.connect(self._on_v2_legacy)
        v2.code_needed.connect(self.pairing_code_needed)
        v2.code_refused.connect(lambda message: self.pairing_address.emit(message, "warning"))
        v2.claimed.connect(self._on_pairing_succeeded)
        v2.failed.connect(self._on_pairing_failed)
        self._v2 = v2
        self._move(account_state.PAIR_START, tr("Waiting for the sign-in page in your browser..."))
        self.pairing_started.emit("")
        v2.begin()

    def _on_v2_started(self, url: str, expires_in: int) -> None:
        v2 = self._v2
        if v2 is None or self.sender() is not v2:
            return
        self._pending_code = v2.code
        self._pairing_url = url
        self._start_pairing_poll(v2.code, float(expires_in))
        if not try_desktop_open(QUrl(url)):
            self._show_pairing_address(url)

    def _on_v2_legacy(self, _reason: str) -> None:
        if self._v2 is None or self.sender() is not self._v2:
            return
        self._v2 = None
        self._pending_code = secrets.token_urlsafe(32)
        self._open_pairing_page(self._pending_code)

    def submit_pairing_code(self, text: str) -> None:

        if self._v2 is not None:
            self._v2.submit_code(text)

    def _end_v2(self) -> None:
        v2, self._v2 = self._v2, None
        if v2 is not None:
            v2.end()

    def reopen_pairing_page(self) -> None:




        if self._v2 is not None:
            if self._pairing_url:
                if not try_desktop_open(QUrl(self._pairing_url)):
                    self._show_pairing_address(self._pairing_url)
                elif self._copy_to_clipboard(self._pairing_url):
                    self.pairing_address.emit(tr("Link copied: paste it in your browser."), "info")
            return
        if self._pending_code:
            self._open_pairing_page(self._pending_code)
            if self._copy_to_clipboard(self._pairing_url):
                self.pairing_address.emit(tr("Link copied: paste it in your browser."), "info")

    @staticmethod
    def _copy_to_clipboard(text: str) -> bool:
        if not text:
            return False
        try:
            from qgis.PyQt.QtWidgets import QApplication

            clipboard = QApplication.clipboard()
            if clipboard is None:
                return False
            clipboard.setText(text)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _open_pairing_page(self, code: str) -> None:
        self._start_pairing_poll(code)
        url = self.connect_url(code)
        self._pairing_url = url
        self._move(account_state.PAIR_START, tr("Waiting for the sign-in page in your browser..."))
        self.pairing_started.emit(url)
        if not try_desktop_open(QUrl(url)):
            self._show_pairing_address(url)

    def _start_pairing_poll(self, code: str, total_timeout_s: float | None = None) -> None:
        worker = self._pairing_worker
        if worker is not None and worker.is_active():
            if worker.pairing_code == code:
                return
            for signal_name in ("pairing_succeeded", "pairing_failed", "pairing_timeout",
                                "pairing_stalled", "pairing_browser_seen", "pairing_link_back",
                                "pairing_confirmed"):
                try:
                    getattr(worker, signal_name).disconnect()
                except (TypeError, RuntimeError):
                    pass
            try:
                worker.cancel()
            except RuntimeError:
                pass
        worker = PairingPollTask(self._client, code, total_timeout_s=total_timeout_s)
        if self._v2 is not None:
            worker.pairing_confirmed.connect(self._v2.on_confirmed)
        worker.pairing_succeeded.connect(self._on_pairing_succeeded)
        worker.pairing_failed.connect(self._on_pairing_failed)
        worker.pairing_timeout.connect(self._on_pairing_timeout)
        worker.pairing_stalled.connect(self._on_pairing_stalled)
        worker.pairing_browser_seen.connect(self.pairing_browser_seen)
        worker.pairing_link_back.connect(self.pairing_link_back)
        self._pairing_worker = worker
        add_task(worker)
        log("Pairing started")

    def _show_pairing_address(self, url: str) -> None:
        if self._copy_to_clipboard(url):
            message = tr("QGIS could not open a browser. The sign-in link is copied: paste it into a browser, then "
                         "come back. It works once.")
        else:
            message = tr("QGIS could not open a browser. Open this address to sign in, then come back. It works "
                         "once:\n{}").format(url)
        self.pairing_address.emit(message, "warning")

    def _on_pairing_succeeded(self, key: str) -> None:
        if not self.is_valid_key(key):
            self._on_pairing_failed(tr("Unexpected server response. Try again."),
                                    "BAD_KEY")
            return
        self._end_v2()
        self._stop_poll()
        self._settings.set_activation_key(key)
        self._pending_code = ""
        self._pairing_url = ""
        self._last_key_validation_at = float("-inf")
        self._billing_warning_shown = False
        if not self._move(account_state.PAIR_OK, tr("Signed in.")):


            self._on_pairing_failed(tr("QGIS could not save your sign-in. Click Sign in to retry."), "KEY_NOT_STORED")
            return
        self._say_paired(key)
        log("Pairing successful")

    def _say_paired(self, key: str) -> None:
        current = _mark(key)
        if current != self._told:
            self._forget_plan()
        self._told = current
        self.paired.emit(key_prefix(key))

    def try_sibling_sign_in(self) -> None:


        sibling_sign_in.start(PRODUCT_ID, self._client.base_url, self.device_hash, self._on_sibling_answer)

    def _on_sibling_answer(self, result: dict) -> None:
        if (not result.get("ok") or self.has_activation_key
                or account_state.step(self._state, account_state.SIBLING_KEY, account_state.KEY) is None):
            return
        key = str(result.get("key") or "")
        if not self.is_valid_key(key):
            return
        self._settings.set_activation_key(key)
        self._last_key_validation_at = float("-inf")
        self._billing_warning_shown = False
        email, label = str(result.get("email") or ""), str(result.get("label") or "")
        self.signed_in_from = (email, label)
        message = (tr("Signed in as {} (from {}).").format(email, label) if email
                   else tr("Signed in (from {}).").format(label))
        if not self._move(account_state.SIBLING_KEY, message):
            self.signed_in_from = None
            return
        self._say_paired(key)
        log(f"Signed in with the account of {label}")

    def _stop_poll(self) -> None:
        worker = self._pairing_worker
        if worker is not None and worker.is_active():
            try:
                worker.cancel()
            except RuntimeError:
                pass

    def _on_pairing_failed(self, message: str, code: str) -> None:
        self._end_v2()
        self._stop_poll()
        self._pending_code = ""
        self._move(account_state.PAIR_END, message)
        self.pairing_failed.emit(message, code)
        self._ask_after_sign_in()
        log_warning(f"Pairing failed ({code})")

    def _ask_after_sign_in(self) -> None:





        if self._state == self.ACTIVATED:
            self.refresh_activation_async(force=True)

    def _on_pairing_timeout(self) -> None:
        self._end_v2()
        self._pending_code = ""
        message = tr("Sign-in timed out. Click Sign in to try again.")
        self._move(account_state.PAIR_END, message)
        self.pairing_timeout.emit()
        self._ask_after_sign_in()
        log("Pairing timed out")

    def _on_pairing_stalled(self, reason: str = "") -> None:
        if reason == PairingPollTask.STALL_OFFLINE:
            self.pairing_stalled.emit(reason, tr("Can't reach TerraLab. Retrying."))
            return
        if reason == PairingPollTask.STALL_CODE_EXPIRED:
            message = tr("This code expired. Cancel, then Sign in for a new one.")
        else:
            message = tr("Still waiting for the sign-in page. No browser? Open browser also copies the link.")
        self.pairing_stalled.emit(reason, message)

    def cancel_pairing(self) -> None:
        self._end_v2()
        code, self._pending_code = self._pending_code, ""
        self._pairing_url = ""
        worker = self._pairing_worker
        if worker is not None and worker.is_active():
            try:
                worker.cancel()
            except RuntimeError:
                pass
        if code:
            client = self._client
            self._pairing_cancel_task = QgsTask.fromFunction(
                tr("Cancelling sign-in"), lambda task, c=code: client.cancel_pairing(c))
            add_task(self._pairing_cancel_task)
        if self._state == self.PAIRING:
            self._move(account_state.PAIR_END)
            self._ask_after_sign_in()
        log("Pairing cancelled")

    @staticmethod
    def _read_in_progress(task: GenericRequestTask | None) -> bool:
        if task is None:
            return False
        if task.is_active():
            return True


        disconnect_quietly(task, "succeeded")
        disconnect_quietly(task, "failed")
        return False

    def refresh_activation_async(self, force: bool = False) -> None:


        if self._settings.activation_key_is_locked():
            self._move(account_state.LOCK, tr("Signed in, but QGIS needs its master password to read your sign-in. "
                                              "Click Sign in to enter it."))
            return
        if not self.has_activation_key:
            self._move(account_state.KEY_GONE)
            return




        if not force and (time.monotonic() - self._last_key_validation_at) < _REVALIDATE_EVERY_S:
            return
        if self._read_in_progress(self._revalidate_task):
            return
        auth = self.get_auth_header()
        client = self._client
        lang = _ui_lang()
        task = GenericRequestTask(tr("Checking your AI Agent subscription"),
                                  lambda: client.get_usage(auth=auth, lang=lang), hidden=True)
        task.succeeded.connect(self._on_key_revalidate_ok)
        task.failed.connect(self._on_key_revalidate_failed)
        self._revalidate_task = task
        self._revalidate_asked = auth_key_mark(auth)
        self._revalidate_frame = self._balance_frame
        add_task(task)

    def note_usage_frame(self) -> None:

        self._balance_frame += 1

    def note_session_accepted(self) -> None:



        self._last_key_validation_at = time.monotonic()

    def unlock(self) -> bool:






        if not self._settings.activation_key_is_locked():
            return False
        try:
            manager = QgsApplication.authManager()
            unlocked = bool(manager is not None and manager.setMasterPassword(True))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"QGIS master password not asked: {exc}")
            return False
        if not unlocked or self._settings.activation_key_is_locked() or not self.has_activation_key:
            return False
        self._told = _mark(self.activation_key)

        reset_account_tag_cache()
        return self._move(account_state.UNLOCK)

    def fetch_account_async(self) -> None:




        if not self.has_activation_key:
            self.account_failed.emit(tr("Sign in to see your account."), "SIGNED_OUT")
            return
        if self._read_in_progress(self._account_task):
            return
        auth = self.get_auth_header()
        client = self._client
        lang = _ui_lang()

        def _fetch():




            account = client.get_account(auth=auth, include_usage=True, lang=lang)
            if not isinstance(account, dict) or "error" in account:
                return account
            account = dict(account)
            usage = account.pop("usage", None)
            if not isinstance(usage, dict) or not usage:
                usage = client.get_usage(auth=auth, lang=lang)
            if not isinstance(usage, dict) or "error" in usage:
                return usage if isinstance(usage, dict) else {
                    "error": tr("Could not load account usage."), "code": "USAGE_ERROR"}
            account["usage"] = usage_to_runs(usage)
            account["_usage_payload"] = usage
            return account

        task = GenericRequestTask(tr("Loading the TerraLab account"), _fetch)
        task.succeeded.connect(self._on_account_ok)
        task.failed.connect(self._on_account_failed)
        self._account_task = task
        self._account_asked = auth_key_mark(auth)
        self._account_frame = self._balance_frame
        add_task(task)

    def _about_another_key(self, asked: str) -> bool:

        return bool(asked) and asked != _mark(self.activation_key)

    def _on_account_ok(self, account: object) -> None:
        self._account_task = None
        asked, self._account_asked = self._account_asked, ""
        if self._about_another_key(asked) or self._account_frame != self._balance_frame:
            self.fetch_account_async()
            return
        account = dict(account) if isinstance(account, dict) else {}
        payload = account.pop("_usage_payload", None)
        if isinstance(payload, dict):
            self._last_key_validation_at = time.monotonic()
            self.usage_refreshed.emit(payload)
        self.account_loaded.emit(account)

    def _on_account_failed(self, message: str, code: str) -> None:
        self._account_task = None
        asked, self._account_asked = self._account_asked, ""
        if self._about_another_key(asked):
            self.fetch_account_async()
            return
        if (code or "").strip().upper() == "INVALID_KEY":
            self._key_refused_by_website()
        self.account_failed.emit(message, code)

    def delete_account_async(self, confirm: str) -> None:








        confirm = str(confirm or "").strip()
        if not confirm:
            return
        if not self.has_activation_key:
            self.notice.emit("warning", tr("Sign in first, then you can delete your account."))
            return
        task = self._delete_task
        if task is not None and task.is_active():
            return
        auth = self.get_auth_header()
        client = self._client
        answer: dict = {}

        def _call():
            result = client.delete_account(auth=auth, confirm=confirm)
            if isinstance(result, dict):
                answer.clear()
                answer.update(result)
            return result

        asked = auth_key_mark(auth)
        task = GenericRequestTask(tr("Deleting your TerraLab account"), _call)
        task.succeeded.connect(lambda payload: self._on_delete_ok(payload, asked))
        task.failed.connect(lambda message, code: self._on_delete_failed(message, code, dict(answer), asked))
        self._delete_task = task
        add_task(task)

    def _another_account_now(self, asked: str) -> bool:


        stored = self.activation_key
        return bool(asked) and bool(stored) and asked != _mark(stored)

    def _on_delete_ok(self, payload: object, asked: str = "") -> None:
        self._delete_task = None
        payload = payload if isinstance(payload, dict) else {}
        if self._another_account_now(asked):


            log("Account deletion scheduled for an account no longer signed in here")
            return
        self._clear_local_session()
        log("Account deletion scheduled")
        date = format_local_date(str(payload.get("purge_after") or ""))
        if date:
            self.notice.emit("info", tr("Your account is scheduled for deletion: everything is erased on {date}. Sign "
                                        "in on terra-lab.ai before then to cancel.").format(date=date))
        else:
            self.notice.emit("info", tr("Your account is scheduled for deletion. Sign in on terra-lab.ai before the "
                                        "grace period ends to cancel."))

    def _on_delete_failed(self, message: str, code: str, payload: dict, asked: str = "") -> None:
        self._delete_task = None
        normalized = (code or "").strip().upper()
        payload = payload if isinstance(payload, dict) else {}
        log_warning(f"Account deletion refused ({normalized or 'unknown'})")
        if self._another_account_now(asked):
            return
        if normalized == "CONFIRM_MISMATCH":
            self.notice.emit("warning", tr("That address does not match the account. Nothing was "
                                           "deleted."))
            return
        if normalized in ("ALREADY_SCHEDULED", "ACCOUNT_DELETION_SCHEDULED"):
            date = format_local_date(str(payload.get("purge_after") or ""))
            if date:
                self.notice.emit("warning", tr("Already scheduled for deletion: everything is erased on {date}. Sign "
                                               "in on terra-lab.ai to cancel.").format(date=date))
            else:
                self.notice.emit("warning", tr("This account is already scheduled for deletion. Sign "
                                               "in on terra-lab.ai to cancel it."))
            return
        if normalized == "RATE_LIMITED":
            seconds = 0
            try:
                seconds = int(float(payload.get("retry_after") or 0))
            except (TypeError, ValueError):
                seconds = 0
            if seconds > 0:
                self.notice.emit("warning", tr("Too many attempts. Wait {n} seconds, then try "
                                               "again.").format(n=seconds))
            else:
                self.notice.emit("warning", tr("Too many attempts. Wait a moment, then try again."))
            return
        if normalized in ("NO_AUTH", "INVALID_KEY", "NO_ACCOUNT"):
            self.notice.emit("warning", tr("This computer is not signed in to that account. Sign in, then delete it."))
            return
        if normalized == "SUBSCRIPTION_INACTIVE":
            self.notice.emit("warning", tr("Your subscription is not active. Open your TerraLab "
                                           "dashboard, then try again."))
            return
        self.notice.emit("warning", message or tr("Could not delete your account. Try again, or "
                                                  "delete it from terra-lab.ai."))

    def _dropped_stale_answer(self) -> bool:


        asked, self._revalidate_asked = self._revalidate_asked, ""
        if not self._about_another_key(asked):
            return False
        log("Answer about a key that is no longer stored: dropped")
        if self.has_activation_key:
            self.refresh_activation_async(force=True)
        return True

    def _on_key_revalidate_ok(self, usage: object) -> None:
        self._revalidate_task = None
        if self._dropped_stale_answer():
            return
        if self._revalidate_frame != self._balance_frame:
            self.refresh_activation_async(force=True)
            return
        self._last_key_validation_at = time.monotonic()
        self._move(account_state.KEY_OK)
        if self._state == self.ACTIVATED and self._told != _mark(self.activation_key):
            self._say_paired(self.activation_key)
        self.usage_refreshed.emit(usage if isinstance(usage, dict) else {})
        paid = usage.get("is_subscriber") if isinstance(usage, dict) and "error" not in usage else None
        if paid is True:
            returned = self._return_armed and (self._return_check_pending or self._return_confirming)
            self.stop_upgrade_watch()
            self._reset_return_check()
            if returned:
                self.checkout_return_paid.emit()
            return
        if not self._return_check_pending:
            return
        self._return_check_pending = False
        if not self._return_armed or paid is not False:
            self._reset_return_check()
            return
        if not self._return_confirming:

            self._return_confirming = True
            self._return_timer.start(_RETURN_CONFIRM_MS)
            return
        self._reset_return_check()
        self.checkout_not_finished.emit()

    def _confirm_return(self) -> None:
        if not self._return_armed or not self.has_activation_key:
            self._reset_return_check()
            return
        self._return_check_pending = True
        self.refresh_activation_async(force=True)

    def _reset_return_check(self) -> None:

        self._return_armed = False
        self._return_check_pending = False
        self._return_confirming = False
        try:
            self._return_timer.stop()
        except RuntimeError:
            pass  # nosec B110

    def _on_key_revalidate_failed(self, message: str, code: str) -> None:
        self._revalidate_task = None
        if self._dropped_stale_answer():
            return

        if self._return_check_pending:
            self._reset_return_check()
        normalized = (code or "").strip().upper()
        if normalized == "INVALID_KEY":
            self._key_refused_by_website()
            log_warning("Stored key rejected on revalidation")
            return


        self._last_key_validation_at = time.monotonic()
        if normalized == "SUBSCRIPTION_INACTIVE":
            if not self._billing_warning_shown:
                self._billing_warning_shown = True
                self.notice.emit("warning", tr("Subscription problem. Update your payment method in your TerraLab "
                                               "dashboard."))
            return
        if normalized in ("DEVICE_LIMIT_EXCEEDED", "DEVICE_LIMIT"):
            self.notice.emit("warning", tr("Your plan is in use on its maximum number of computers. Close AI Agent on "
                                           "one, then retry."))
            return
        if normalized in HARD_CONNECTIVITY_CODES:
            log_warning(f"Key revalidation skipped, no connection ({normalized})")
            return
        log_warning(f"Key revalidation failed ({normalized or 'unknown'})")
        self.notice.emit("warning", tr("Could not check your account. If this lasts, sign out and in again."))

    def _key_refused_by_website(self) -> None:







        self._settings.clear_activation_key()
        self._refused = True
        self._last_key_validation_at = float("-inf")
        self._move(account_state.KEY_DEAD, tr("Session expired. Sign in again to continue."))

    def _forget_plan(self) -> None:

        self._reset_return_check()
        self.stop_upgrade_watch()
        self._upgrade_checked_at = self._link_opened_at = float("-inf")
        self.note_balance(0, 0, "")
        self._billing_warning_shown = False
        set_payment_failed(None)
        set_pro_offer("none")
        set_student_offer(None)
        set_yearly_offer(None)
        set_more_tasks_offer(None)
        set_team_card(None)

    def _clear_local_session(self) -> None:






        self._key_seen = False
        self.cancel_pairing()
        self._forget_plan()
        self._drop_requests()
        self._settings.clear_activation_key()
        self._refused = False
        self._last_key_validation_at = float("-inf")
        self._key_seen = True
        if not self._move(account_state.SIGN_OUT):
            self.signed_out.emit()

    def sign_out(self) -> None:
        self._clear_local_session()
        log("Signed out")

    @property
    def at_run_limit(self) -> bool:

        return self._at_zero

    def note_balance(self, used: int, limit: int, period_end: str) -> None:




        self._at_zero = limit > 0 and used >= limit
        if not self._at_zero:
            self._period_timer.stop()
            self._period_timer_for = ""
            return
        if period_end == self._period_timer_for:
            return
        wait = _seconds_until(period_end)
        if wait is None or wait + _PERIOD_END_MARGIN_S <= 0:
            return
        self._period_timer_for = period_end
        self._period_timer.start(int(min(wait + _PERIOD_END_MARGIN_S, _TIMER_MAX_S) * 1000))

    def _on_period_end(self) -> None:
        self._period_timer_for = ""
        if self.has_activation_key:
            log("The period of a spent allowance is over: reading the count")
            self.refresh_activation_async(force=True)

    def watch_for_upgrade(self) -> None:






        if not self.has_activation_key:
            return
        if not self._upgrade_watch_since:
            self._upgrade_checked_at = float("-inf")
        self._upgrade_watch_since = time.monotonic()
        self.watch_focus()

    def watch_focus(self) -> None:

        if self._upgrade_watching:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        try:
            app.applicationStateChanged.connect(self._on_application_state)
        except (TypeError, RuntimeError, AttributeError):
            return
        self._upgrade_watching = True

    def unwatch_focus(self) -> None:

        self._upgrade_watch_since = 0.0
        if not self._upgrade_watching:
            return
        self._upgrade_watching = False
        app = QGuiApplication.instance()
        if app is not None:
            disconnect_quietly(app, "applicationStateChanged", self._on_application_state)

    def _drop_requests(self) -> None:

        for attr in ("_revalidate_task", "_account_task", "_delete_task", "_login_link_task"):
            task = getattr(self, attr, None)
            if task is not None:
                disconnect_quietly(task, "succeeded")
                disconnect_quietly(task, "failed")
                if getattr(task, "is_active", lambda: False)():
                    try:
                        task.cancel()
                    except (RuntimeError, AttributeError):
                        pass
            setattr(self, attr, None)

    def shutdown(self) -> None:



        self.unwatch_focus()
        self._reset_return_check()
        self._period_timer.stop()
        self._period_timer_for = ""
        self._drop_requests()

    def stop_upgrade_watch(self) -> None:

        self._upgrade_watch_since = 0.0

    def _on_application_state(self, state) -> None:
        if state != Qt.ApplicationState.ApplicationActive or not self.has_activation_key:
            return
        now = time.monotonic()
        upgrading = bool(self._upgrade_watch_since) and now - self._upgrade_watch_since <= _UPGRADE_WATCH_S
        if not upgrading:
            self._upgrade_watch_since = 0.0
        fast = upgrading or self._at_zero
        if now - self._upgrade_checked_at < (_UPGRADE_CHECK_GAP_S if fast else _FOCUS_CHECK_GAP_S):
            return
        self._upgrade_checked_at = now
        if upgrading:
            log("QGIS is back after a Pro offer: checking the plan")

            self._return_check_pending = not self._return_confirming
        self.refresh_activation_async(force=True)

    def open_dashboard(self, source: str) -> None:

        self.open_website(f"/dashboard/{PRODUCT_ID}", source, site_url(get_dashboard_url()) or DASHBOARD_URL)

    def open_website(self, target: str, cta_source: str, fallback_url: str,
                     on_outcome=None, *, offer: bool = False) -> None:





        auth = self.get_auth_header()
        fallback_url = str(fallback_url or "")
        if not openable_https(fallback_url):
            return

        asked = auth_key_mark(auth)

        def _go(url: str, checkout_link: str) -> None:
            if self._about_another_key(asked):
                return
            opened = try_desktop_open(QUrl(url))
            if offer:

                self.watch_for_upgrade()
                self._reset_return_check()
                self._return_armed = opened and self.has_activation_key
            if opened:
                self._link_opened_at = time.monotonic()
                self._link_target = target
            else:

                self.browser_unavailable.emit(fallback_url)
                if self._about_another_key(asked):
                    return
            if on_outcome is not None:
                try:
                    on_outcome(checkout_link if opened else "fallback")
                except Exception:  # nosec B110
                    pass

        if not auth:
            _go(fallback_url, "fallback")
            return



        if self._login_link_task is not None and self._login_link_task.is_active():
            return
        if target == self._link_target and time.monotonic() - self._link_opened_at < _LINK_REPRESS_S:
            log("Pro page already opening in the browser: second press ignored")
            return
        client = self._client
        locale = self._settings.locale

        def _open(result):

            url = result.get("url") if isinstance(result, dict) else None
            if site_url(url):
                _go(url, "direct")
            else:
                _go(fallback_url, "fallback")

        def _done(*_args):
            self._login_link_task = None

        task = GenericRequestTask(tr("Opening your TerraLab account"),
                                  lambda: client.get_plugin_login_link(target, cta_source, auth=auth, locale=locale))
        task.succeeded.connect(_open)
        task.failed.connect(lambda _m, _c: _go(fallback_url, "fallback"))
        task.succeeded.connect(_done)
        task.failed.connect(_done)
        self._login_link_task = task
        add_task(task)

    def open_plans(self, cta_source: str = "plugin_quota", on_outcome=None, trial_surface: str = "") -> None:










        if get_payment_failed():

            opened = self.open_payment(cta_source.removeprefix("plugin_"))
            if on_outcome is not None:
                try:
                    on_outcome("direct" if opened else "fallback")
                except Exception:  # nosec B110
                    pass
            return

        if trial_surface:
            source = f"plugin_trial_button_{trial_surface}"
            served = site_url(_with_cta_source(get_trial_checkout_url(), source))
            self.open_website("checkout", source, served or get_plans_page_url(source), on_outcome, offer=True)
            return
        self.open_website("/pricing", cta_source, get_plans_page_url(cta_source), on_outcome, offer=True)

    def open_payment(self, surface: str) -> bool:

        info = get_payment_failed()
        if not info:
            return False

        telemetry.track(ev.PAYMENT_FAILED_CARD_CLICKED,
                        {"surface": str(surface or "")[:32], "amount_shown": bool(info["amount"]),
                         **({"reason": "trial_card_declined"} if info.get("declined") else {})})

        self._reset_return_check()
        self.watch_for_upgrade()
        if try_desktop_open(QUrl(info["url"])):
            return True
        self.browser_unavailable.emit(build_utm_url("/dashboard/settings", "plugin_payment", "plan"))
        return False

    def is_valid_key(self, key: str) -> bool:
        return bool(KEY_RE.match((key or "").strip()))
