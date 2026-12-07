# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import random
import time

from qgis.core import QgsTask
from qgis.PyQt.QtCore import QCoreApplication, pyqtSignal

from ..core.logger import log
from ..core.qt_compat import task_flags
from ..core.settings import KEY_RE as ACTIVATION_KEY_RE
from .terralab_client import HARD_CONNECTIVITY_CODES


def tr(text: str) -> str:
    return QCoreApplication.translate("PairingPollTask", text)


class PairingPollTask(QgsTask):
    pairing_succeeded = pyqtSignal(str)
    pairing_failed = pyqtSignal(str, str)
    pairing_timeout = pyqtSignal()


    pairing_browser_seen = pyqtSignal()


    pairing_stalled = pyqtSignal(str)

    pairing_link_back = pyqtSignal()

    pairing_confirmed = pyqtSignal()

    STALL_BROWSER_NOT_SEEN = "browser_not_seen"
    STALL_CODE_EXPIRED = "code_expired"
    STALL_OFFLINE = "offline"
    STALL_AFTER_S = 45.0



    CODE_TTL_S = 1800.0
    EXPIRY_HINT_LEAD_S = 30.0


    DEFAULT_TIMEOUT_S = CODE_TTL_S



    OFFLINE_STREAK = 2



    OFFLINE_BACKOFF_S = (2.0, 4.0, 8.0, 15.0)

    def __init__(self, client, code: str, interval_s: float = 2.0, total_timeout_s: float | None = None):
        super().__init__(tr("Connecting AI Agent"), task_flags(QgsTask, hidden=False))
        self._client = client
        self._code = code
        self._interval_s = interval_s
        self._total_timeout_s = self.DEFAULT_TIMEOUT_S if total_timeout_s is None else total_timeout_s
        self._key: str | None = None
        self._failure: tuple[str, str] | None = None
        self._timed_out = False

    @property
    def pairing_code(self) -> str:
        return self._code

    def is_active(self) -> bool:
        try:
            from ..core.qt_compat import enum_member
            active = (enum_member(QgsTask, "TaskStatus", "Running"),
                      enum_member(QgsTask, "TaskStatus", "Queued"),
                      enum_member(QgsTask, "TaskStatus", "OnHold"))
            return self.status() in active
        except Exception:
            return False

    @staticmethod
    def _unexpected_failure() -> tuple[str, str]:
        return (tr("Sign-in failed unexpectedly. Click Sign in to try again."), "POLL_ERROR")

    def run(self) -> bool:
        try:
            return self._run_poll()
        except Exception as err:  # noqa: BLE001
            if self.isCanceled():
                return False
            log(f"Pairing poll failed unexpectedly: {err}")
            self._failure = self._unexpected_failure()
            return False

    def _offline_pause_s(self, streak: int) -> float:

        steps = self.OFFLINE_BACKOFF_S
        base = steps[min(max(streak, 1), len(steps)) - 1]
        return base * random.uniform(0.8, 1.2)  # nosec B311

    def _run_poll(self) -> bool:
        started = time.monotonic()
        deadline = started + self._total_timeout_s
        browser_seen = False
        stall_hinted = False
        expiry_hinted = False
        offline_said = False
        last_logged_detail = ""
        offline_streak = 0
        confirmed_said = False
        while not self.isCanceled() and time.monotonic() < deadline:
            try:
                result = self._client.poll_pairing(self._code)
            except Exception:
                result = {"error": "poll failed", "code": "NO_INTERNET"}
            if self.isCanceled():
                return False

            status = result.get("status") if isinstance(result, dict) else None
            error_code = ""
            if status is None and isinstance(result, dict):
                error_code = str(result.get("code") or "").strip().upper()
            if error_code in HARD_CONNECTIVITY_CODES:
                offline_streak += 1
                if offline_streak >= self.OFFLINE_STREAK and not offline_said:
                    offline_said = True
                    self.pairing_stalled.emit(self.STALL_OFFLINE)
            else:
                offline_streak = 0
                if offline_said:
                    offline_said = False
                    self.pairing_link_back.emit()

            if status == "ready":
                raw_key = result.get("activation_key")
                key = raw_key.strip() if isinstance(raw_key, str) else ""
                if ACTIVATION_KEY_RE.match(key):
                    self._key = key
                    return True
                self._failure = (tr("Unexpected response from the server. Please try again."), "BAD_KEY")
                return False
            if status == "no_plan":
                self._failure = (
                    tr("No active AI Agent plan on this account. Activate it on terra-lab.ai, then sign in again."),
                    "NO_PLAN")
                return False
            if status == "cancelled":
                self._failure = (tr("Sign-in cancelled in the browser. Click Sign in to retry."),
                                 "CANCELLED")
                return False


            waited_s = time.monotonic() - started
            if status == "confirmed" and not confirmed_said:
                confirmed_said = True
                self.pairing_confirmed.emit()
            if status in ("pending", "confirmed") and not browser_seen:
                browser_seen = True
                self.pairing_browser_seen.emit()
            elif (not browser_seen and not stall_hinted and not offline_streak
                  and waited_s >= self.STALL_AFTER_S):


                stall_hinted = True
                self.pairing_stalled.emit(self.STALL_BROWSER_NOT_SEEN)
            elif browser_seen and not expiry_hinted and waited_s >= self.CODE_TTL_S - self.EXPIRY_HINT_LEAD_S:
                expiry_hinted = True
                self.pairing_stalled.emit(self.STALL_CODE_EXPIRED)

            sleep_s = self._offline_pause_s(offline_streak) if offline_streak else self._interval_s
            hint = result.get("retry_after") if isinstance(result, dict) else None
            if hint is not None:
                try:
                    sleep_s = min(max(float(hint), 1.0), 15.0)
                except (TypeError, ValueError):
                    pass
            detail = status or (result.get("code") if isinstance(result, dict) else None) or "unknown"
            if detail != last_logged_detail:
                last_logged_detail = detail
                log(f"Pairing poll: waiting ({detail})")

            self._sleep_cancellable(max(0.0, min(sleep_s, deadline - time.monotonic())))

        if self.isCanceled():
            return False
        if offline_streak >= self.OFFLINE_STREAK:

            self._failure = (
                tr("Can't reach TerraLab. Check your connection, then click Sign in."),
                "NO_INTERNET")
            return False
        self._timed_out = True
        return False

    def _sleep_cancellable(self, seconds: float) -> None:


        end = time.monotonic() + seconds
        while not self.isCanceled():
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.25, left))

    def finished(self, result: bool) -> None:








        try:
            if self.isCanceled() and not self._key:
                return
            if result and self._key:
                self.pairing_succeeded.emit(self._key)
            elif self._timed_out:
                self.pairing_timeout.emit()
            elif self._failure is not None:
                self.pairing_failed.emit(*self._failure)
            else:
                self.pairing_failed.emit(*self._unexpected_failure())
        finally:
            self._key = None
            self._code = ""
            self._client = None
