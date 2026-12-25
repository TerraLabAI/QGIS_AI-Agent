# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import contextlib
import errno
import http.client
import socket
import urllib.error
import urllib.parse


class _Failure(urllib.error.URLError):


    def __str__(self) -> str:
        return str(self.reason)


class LocalUrlRefused(_Failure):
    pass


class FetchCancelled(_Failure):
    pass


class FetchTooLarge(_Failure):
    pass


class FetchDeadline(_Failure):
    pass


class BodyTooSlow(FetchDeadline):
    pass





class FetchTooSlow(_Failure):
    pass








class FetchDropped(_Failure):













    received = b""

    def __init__(self, reason, host: str = ""):
        super().__init__(reason)
        self.host = host


class FetchTruncated(FetchDropped):
    pass


def _is_drop(exc: BaseException) -> bool:

    import ssl

    return isinstance(exc, (http.client.IncompleteRead, ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError, ssl.SSLEOFError))


def _stalled(exc: BaseException) -> bool:




    return isinstance(exc, (socket.timeout, TimeoutError)) and getattr(exc, "mid_body", False)


def _dropped(url: str, exc: BaseException) -> FetchDropped:
    host = _hostname(url)
    if isinstance(exc, http.client.RemoteDisconnected):
        how = "was closed before any answer came back"
    elif isinstance(exc, http.client.IncompleteRead):
        how = "was cut before the answer was complete"
    elif isinstance(exc, (ConnectionResetError, ConnectionAbortedError)):
        how = "was reset while the answer was on its way"
    else:
        how = "broke while the answer was on its way"
    return FetchDropped(f"The connection to {host or 'the host'} {how} ({type(exc).__name__}).", host)


def _name_host(exc: BaseException, host: str) -> None:

    if host and not getattr(exc, "host", ""):
        with contextlib.suppress(AttributeError, TypeError):
            exc.host = host


def _arrived(byte_count: int, seconds: float) -> str:

    if byte_count <= 0:
        return "no byte of the answer had arrived"
    size = (f"{byte_count / (1024 * 1024):.1f} MB" if byte_count >= 1024 * 1024
            else f"{max(1, round(byte_count / 1024))} kB")
    rate = byte_count / 1024 / seconds if seconds > 0 else 0.0
    return f"{size} had arrived, at {rate:.0f} kB/s"


def _transient(exc: BaseException) -> bool:







    if isinstance(exc, (FetchCancelled, FetchTooLarge, FetchDeadline, FetchTooSlow, FetchWithdrawn,
                        NetworkUnreachable, LocalUrlRefused)):
        return False
    if isinstance(exc, FetchDropped) or _is_drop(exc) or _stalled(exc):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, socket.gaierror) or (reason is not None and _is_drop(reason)):
        return True
    return (isinstance(reason, OSError) and not isinstance(reason, (socket.timeout, ConnectionRefusedError))
            and reason.errno in _NO_ROUTE_ERRNOS and reason.errno != errno.ECONNREFUSED)




NETWORK_ERROR = "NETWORK_ERROR"


NETWORK_SUGGESTION = ""


def describe_failure(exc: BaseException) -> str | None:









    if isinstance(exc, urllib.error.HTTPError):
        return None
    host = str(getattr(exc, "host", "") or "")
    where = host or "the host"
    if isinstance(exc, NetworkUnreachable):
        return str(exc.reason)
    if isinstance(exc, FetchDropped):
        return (f"{exc.reason} The connection between this computer and {where} dropped, as an unstable "
                "connection does; no error came from the service.")
    if _is_drop(exc):
        return describe_failure(_dropped(f"http://{host}/" if host else "", exc))
    reason = getattr(exc, "reason", None) if isinstance(exc, urllib.error.URLError) else exc
    if reason is not exc and reason is not None and _is_drop(reason):
        return describe_failure(_dropped(f"http://{host}/" if host else "", reason))
    if isinstance(reason, socket.gaierror):
        return f"This computer could not look up {where}: its internet connection or its DNS is not working."
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return f"{where} sent nothing for too long: the connection, or the service, is too slow to answer."
    if (isinstance(reason, OSError) and reason.errno in _NO_ROUTE_ERRNOS
            and reason.errno != errno.ECONNREFUSED):
        return f"This computer has no route to {where}: its network is down."
    return None


def failure_text(exc: BaseException) -> str:


    return describe_failure(exc) or str(getattr(exc, "reason", None) or exc)


class FetchWithdrawn(_Failure):
    pass


class NetworkUnreachable(_Failure):
    pass


_NO_ROUTE_ERRNOS = frozenset(
    code for code in (getattr(errno, name, None)
                      for name in ("ENETUNREACH", "EHOSTUNREACH", "ENETDOWN", "EHOSTDOWN", "ECONNREFUSED"))
    if code is not None
)


def host_unreachable(exc: BaseException, *, include_timeout: bool = True) -> bool:





    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, (LocalUrlRefused, FetchWithdrawn, NetworkUnreachable)):
        return True
    if include_timeout and isinstance(exc, FetchDeadline):
        return True
    reason = getattr(exc, "reason", None) if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
        return True
    if include_timeout and isinstance(reason, (socket.timeout, TimeoutError)):
        return True
    return isinstance(reason, OSError) and reason.errno in _NO_ROUTE_ERRNOS


def _hostname(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(str(url)).hostname or "").strip("[]").lower()
    except ValueError:
        return ""
