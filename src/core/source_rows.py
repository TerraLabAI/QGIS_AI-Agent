# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



















from __future__ import annotations

import json
import urllib.parse

from qgis.PyQt.QtCore import QTimer, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from .i18n import current_locale
from .numbers import as_int
from .qt_compat import disconnect_quietly, enum_member, qt_deleted
from .settings import Settings

OTHER = "__other__"
_MAX_BYTES = 8 * 1024 * 1024

_flag: dict | None = None
_tag = ""
_cache: dict = {}


def user_place() -> tuple:

    try:
        from .connector_locale import system_locale

        language, region = system_locale()
    except Exception:  # noqa: BLE001
        language, region = "", ""
    return str(region or "").upper(), str(language or "").lower()


def relevance(row: dict, country: str = "", language: str = "") -> tuple:

    covers = [str(c).upper() for c in (row.get("countries") or [])]
    languages = [str(x).lower().split("_")[0] for x in (row.get("languages") or [])]
    if country and str(row.get("country") or "").upper() == country:
        step = 0
    elif country and country in covers:
        step = 1
    elif language and language in languages:
        step = 2
    elif "GLOBAL" in covers:
        step = 3
    else:
        step = 4
    rank = as_int(row.get("rank") or 0, 0)
    datasets = as_int(row.get("datasets") or 0, 0)
    return (step, -rank, -datasets, str(row.get("name") or row.get("title") or "").lower())


def apply_session(session: dict) -> None:

    global _flag, _tag
    value = session.get("sources_rows") if isinstance(session, dict) else None
    _flag = dict(value) if isinstance(value, dict) else None
    tag = str(session.get("catalog_tag") or "") if isinstance(session, dict) else ""
    if tag != _tag:
        _cache.clear()
    _tag = tag


def available() -> bool:
    return _flag is not None


def other_count() -> int:
    return as_int((_flag or {}).get("other") or 0, 0)


def _browse_flag() -> dict:
    value = (_flag or {}).get("browse")
    return value if isinstance(value, dict) else {}


def browsable() -> bool:
    return bool(_browse_flag())


def totals() -> tuple:

    flag = _browse_flag()
    return as_int(flag.get("publishers") or 0, 0), as_int(flag.get("datasets") or 0, 0)


def _address(path: str) -> str:

    parts = urllib.parse.urlsplit(Settings().server_url)
    scheme = "http" if parts.scheme == "ws" else "https"
    return f"{scheme}://{parts.netloc}/sources/{path}"


def _locale() -> str:

    return str(current_locale() or "").replace("-", "_")[:8]


def _disk_path(family: str, locale: str) -> str:
    import hashlib
    import os

    from .policy import PLUGIN_CACHE_DIR

    digest = hashlib.sha256(f"{family}|{locale}|{_tag}".encode()).hexdigest()[:32]
    return os.path.join(PLUGIN_CACHE_DIR, "source_rows", f"{digest}.json")


def _valid_rows(rows) -> bool:
    return isinstance(rows, list) and all(isinstance(row, dict) and row.get("id") for row in rows)


def _read_disk(family: str, locale: str) -> list | None:
    if not _tag:
        return None
    try:
        with open(_disk_path(family, locale), encoding="utf-8") as handle:
            rows = json.load(handle)
    except (OSError, ValueError):
        return None
    return rows if _valid_rows(rows) else None


def _write_disk(family: str, locale: str, rows: list) -> None:
    if not _tag:
        return
    try:
        import os

        from .writeback import write_atomic

        path = _disk_path(family, locale)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_atomic(path, json.dumps(rows, ensure_ascii=False))
    except Exception:  # nosec B110
        pass


def cached(family: str) -> list | None:

    locale = _locale()
    hit = _cache.get((family, locale, _tag))
    if hit is None and family:
        hit = _read_disk(family, locale)
        if hit is not None:
            _cache[(family, locale, _tag)] = hit
    return hit


def fetch(on_done, family: str = "", query: str = "", country: str = ""):




    if not available():
        return None
    locale, tag = _locale(), _tag
    if family:
        hit = cached(family)
        if hit is not None:
            on_done(list(hit), "")
            return None
        params = {"family": family}
    else:
        params = {"q": query, **({"country": country} if country else {})}

    def answered(doc: dict, error: str) -> None:
        rows = doc.get("rows")
        if not error and (not _valid_rows(rows) or doc.get("total", len(rows)) != len(rows)):
            error = "incomplete source list"
        if error:
            on_done([], error)
            return
        if family:
            _cache[(family, locale, tag)] = rows
            _write_disk(family, locale, rows)
        on_done(list(rows), "")

    return _ask("rows", params, answered)


def browse(on_done, filters: dict, after: int = 0, query: str = ""):



    wanted = {key: value for key, value in filters.items() if value}
    if query:
        wanted["q"] = query

    def answered(doc: dict, error: str) -> None:
        if not error and not (_valid_rows(doc.get("rows")) and isinstance(doc.get("total"), int)):
            error = "incomplete source list"
        on_done({} if error else doc, error)

    return _ask("browse", {**wanted, "after": after}, answered) if browsable() else None


def offers(on_done, filters: dict, find: str = "", after: int = 0):


    wanted = {key: value for key, value in filters.items() if value}
    if find:
        wanted["find"] = find

    def answered(doc: dict, error: str) -> None:
        kept = all(isinstance(doc.get(key), list) for key in ("countries", "themes", "publishers"))
        if not error and not kept:
            error = "incomplete source list"
        on_done({} if error else doc, error)

    return _ask("browse", {**wanted, "offers": 1, "publishers_after": after}, answered) if browsable() else None


def _ask(path: str, params: dict, on_answer):

    from qgis.core import QgsNetworkAccessManager

    locale, tag = _locale(), _tag
    key = Settings().activation_key
    if not key:
        on_answer({}, "no key")
        return None
    request = QNetworkRequest(QUrl(_address(path) + "?" + urllib.parse.urlencode({"locale": locale, **params})))
    if hasattr(request, "setTransferTimeout"):
        request.setTransferTimeout(30_000)
    request.setAttribute(enum_member(QNetworkRequest, "Attribute", "CacheLoadControlAttribute"),
                         enum_member(QNetworkRequest, "CacheLoadControl", "AlwaysNetwork"))
    request.setRawHeader(b"Accept", b"application/json")
    request.setRawHeader(b"Authorization", f"Bearer {key}".encode())
    reply = QgsNetworkAccessManager.instance().get(request)

    done = False

    def finished() -> None:
        nonlocal done
        if done:
            return
        done = True
        if qt_deleted(reply):
            return
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                on_answer({}, reply.errorString() or "network error")
                return
            if tag != _tag or locale != _locale() or not available():
                on_answer({}, "catalog changed")
                return
            raw = bytes(reply.read(_MAX_BYTES + 1))
            if len(raw) > _MAX_BYTES:
                on_answer({}, "source list too large")
                return
            try:
                doc = json.loads(raw.decode("utf-8"))
            except ValueError:
                on_answer({}, "unreadable answer")
                return
            if isinstance(doc, dict):
                on_answer(doc, "")
            else:
                on_answer({}, "unreadable answer")
        except RuntimeError:
            pass
        finally:
            try:
                if not qt_deleted(reply):
                    reply.deleteLater()
            except RuntimeError:
                pass

    reply.finished.connect(finished)
    if reply.isFinished():
        QTimer.singleShot(0, finished)
    return reply


def abort(reply) -> None:
    if reply is None:
        return
    disconnect_quietly(reply, "finished")
    try:
        reply.abort()
        reply.deleteLater()
    except RuntimeError:
        pass
