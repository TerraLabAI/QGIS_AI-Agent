# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import threading
import time
import urllib.parse
import uuid

from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QImage

from ..api import terralab_client
from ..api.terralab_client import TerraLabClient
from ..core import background
from ..core.background import run_on_main_thread
from ..core.net_hosts import retry_after_seconds
from ..core.net_state import current_cancel_check, is_cancelled
from ..core.qt_compat import enum_member, qt_deleted
from ..core.tool_registry import tool_error
from . import capture

_HINTS = {"IMAGES_EXHAUSTED": "images_exhausted", "NOT_ENABLED": "images_not_enabled",
          "PROMPT_NOT_ALLOWED": "image_prompt_refused", "RATE_LIMITED": "image_rate_limited"}
_TRANSIENT = ("NETWORK_ERROR", "TIMEOUT", "SERVER_ERROR")

_STATUS_RETRY = (*_TRANSIENT, "UNREADABLE_RESPONSE", "RATE_LIMITED", "NO_INTERNET", "DNS_ERROR", "CONNECTION_REFUSED")


def _tr(text: str) -> str:
    return QCoreApplication.translate("AIAgent", text)


def secure(url: str) -> bool:

    try:
        terralab_client.TerraLabClient._reject_cleartext_remote(url)
    except ValueError:
        return False
    return url.startswith(("https://", "http://"))


def refusal(answer: dict) -> dict:

    code = str(answer.get("code") or "SERVER_ERROR")
    facts = {key: answer[key] for key in ("reason", "used", "limit", "period_end", "failure_code")
             if answer.get(key) is not None}
    if facts.get("reason") not in (None, "limit"):
        facts["variant"] = facts["reason"]
    message = str(answer.get("error") or "The image could not be generated.")
    if code == "IMAGES_EXHAUSTED" and answer.get("period_end"):
        from ..api.account import format_local_date

        stamp = str(answer["period_end"])
        message = _tr("No images left this month. They come back on {date}.").format(
            date=format_local_date(stamp) or stamp[:10])
    return tool_error(message, code, hint=_HINTS.get(code, ""), **facts)


def _abort(reply) -> None:
    if not qt_deleted(reply) and reply.isRunning():
        reply.abort()


def _put(url: str, data: bytes, headers: dict) -> int | None:

    from qgis.core import QgsNetworkAccessManager
    from qgis.PyQt.QtCore import QByteArray, QUrl
    from qgis.PyQt.QtNetwork import QNetworkRequest

    if not secure(url):
        raise ValueError("The upload address is not https.")
    done = threading.Event()
    held: dict = {}

    def start():
        request = QNetworkRequest(QUrl(url))
        for key, value in (headers or {}).items():
            request.setRawHeader(str(key).encode("ascii"), str(value).encode("utf-8"))
        if hasattr(request, "setTransferTimeout"):
            request.setTransferTimeout(120_000)
        reply = QgsNetworkAccessManager.instance().put(request, QByteArray(data))

        def finished():
            held["status"] = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            reply.deleteLater()
            done.set()

        reply.finished.connect(finished)
        held["reply"] = background.hand_over(reply, drop=_abort)
        if reply.isFinished():
            finished()

    run_on_main_thread(start)
    cancel = current_cancel_check()
    deadline = time.monotonic() + 130
    while not done.wait(0.2):
        if (cancel is not None and cancel()) or time.monotonic() > deadline:
            held["reply"].release()
            raise InterruptedError("Upload stopped.")
    held["reply"].release()
    status = held.get("status")
    return int(status) if status is not None else None


def upload(client: TerraLabClient, auth: dict, image: QImage) -> dict:

    asked = client.image_upload_url(auth, "png")
    if asked.get("error"):
        return asked
    data, image_format = capture.encoded(image, int(asked.get("max_bytes") or 0))
    if not data:
        return {"error": "The picture is too large to upload.", "code": "PAYLOAD_TOO_LARGE"}
    if image_format != "png":
        asked = client.image_upload_url(auth, image_format)
        if asked.get("error"):
            return asked
    headers = dict(asked.get("required_headers") or {})
    headers.setdefault("Content-Type", f"image/{image_format}")
    status = _put(str(asked.get("upload_url") or ""), data, headers)
    if status is None or not 200 <= status < 300:
        return {"error": f"The upload failed (HTTP {status}).", "code": "UPLOAD_FAILED"}
    return {"upload_token": asked.get("upload_token")}


def _cancel_sleep(seconds: float, cancel=None) -> bool:

    end = time.monotonic() + seconds
    while not is_cancelled(cancel):
        remaining = end - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.25, remaining))
    return False


def submit(client: TerraLabClient, auth: dict, request: dict) -> dict:



    if is_cancelled():
        return {"error": "Cancelled.", "code": "CANCELLED"}
    request = {**request, "idempotency_key": uuid.uuid4().hex}
    answer = client.image_generate(auth, request)
    for _again in range(2):
        if answer.get("code") not in ("QUOTA_CHECK_FAILED", *_TRANSIENT):
            break
        if not _cancel_sleep(min(10.0, retry_after_seconds(answer.get("retry_after")) or 3.0)):
            return {"error": "Cancelled.", "code": "CANCELLED"}
        answer = client.image_generate(auth, request)
    return answer


def wait(client: TerraLabClient, auth: dict, request_id: str, max_wait_s: float, cancelled, progress) -> dict:


    started = time.monotonic()
    deadline = started + max(60.0, max_wait_s)
    while not cancelled():
        poll_started = time.monotonic()
        remaining = deadline - poll_started
        if remaining <= 0:
            answer = {"error": "The image took too long.", "code": "TIMEOUT"}
            break
        answer = client.image_status(auth, request_id, wait_s=min(8, int(remaining)))
        if str(answer.get("status") or "") in ("completed", "failed", "cancelled"):
            return answer
        if answer.get("error") and answer.get("code") not in _STATUS_RETRY:
            break
        now = time.monotonic()


        if answer.get("error"):
            pause = retry_after_seconds(answer.get("retry_after")) or 2.0
        else:
            pause = (retry_after_seconds(answer.get("retry_after")) or 1.0) - (now - poll_started)
        if pause > 0 and not _cancel_sleep(min(pause, deadline - now), cancelled):
            answer = {"status": "cancelled"}
            break
        progress(time.monotonic() - started)
    else:
        answer = {"status": "cancelled"}

    client.image_cancel(auth, request_id)
    return answer




_DOWNLOAD_WAITS_S = (3, 10, 30)


def download(url: str) -> QImage | None:

    if not secure(url):
        return None
    image = _download_once(url)
    if image is not None:
        return image



    parts = urllib.parse.urlsplit(url)
    if parts.path.startswith("/api/ai-edit/image/") and "stream" not in urllib.parse.parse_qs(parts.query):
        query = parts.query + "&stream=1" if parts.query else "stream=1"
        url = parts._replace(query=query).geturl()
    for wait_s in _DOWNLOAD_WAITS_S:
        if not _cancel_sleep(wait_s):
            return None
        image = _download_once(url)
        if image is not None:
            return image
    return None


def _download_once(url: str) -> QImage | None:
    from qgis.core import QgsNetworkAccessManager
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

    request = QNetworkRequest(QUrl(url))
    if hasattr(request, "setTransferTimeout"):
        request.setTransferTimeout(120_000)

    request.setAttribute(enum_member(QNetworkRequest, "Attribute", "RedirectPolicyAttribute"),
                         enum_member(QNetworkRequest, "RedirectPolicy", "NoLessSafeRedirectPolicy"))
    reply = QgsNetworkAccessManager.blockingGet(request, "", True)
    if reply.error() != enum_member(QNetworkReply, "NetworkError", "NoError"):
        return None


    status = reply.attribute(enum_member(QNetworkRequest, "Attribute", "HttpStatusCodeAttribute"))
    if status != 200 or reply.rawHeader(b"Content-Range"):
        return None
    content = reply.content()
    length = bytes(reply.rawHeader(b"Content-Length"))
    if not reply.rawHeader(b"Content-Encoding") and length.isdigit() and int(length) != len(content):
        return None
    image = QImage()
    return image if image.loadFromData(content) else None
