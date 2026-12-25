# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import re as _re
import urllib.parse














_URI_VALUE_SAFE = "/:?"


def encode_uri_url(url: str) -> str:

    return urllib.parse.quote(url, safe=_URI_VALUE_SAFE)


def encode_uri_name(name: str) -> str:


    return urllib.parse.quote(name, safe=_URI_VALUE_SAFE + "!$'()*+,;@")


_ESCAPES = _re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def encode_tile_url(url: str) -> str:



    path, mark, query = url.partition("?")

    def plain(part: str, kept: str) -> str:
        def read(found):
            try:
                text = urllib.parse.unquote(found.group(), errors="strict")
            except UnicodeDecodeError:
                return found.group()
            return found.group() if any(c in kept or not c.isprintable() for c in text) else text
        return _ESCAPES.sub(read, part)

    return encode_uri_url(plain(path, "#%&+{}/?") + mark + plain(query, "#%&+{}"))








_CRS_RE = _re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}:[A-Za-z0-9_.\-]{1,40}$")


def crs_problem(crs: str) -> str | None:

    text = str(crs or "").strip()
    if not text:
        return "A CRS is required, for example EPSG:4326."
    if not _CRS_RE.match(text):
        return (f"{crs!r} is not a CRS name. An authority and code work, "
                f"e.g. EPSG:4326 or IGNF:LAMB93.")
    return None







_URI_SECRET_KEYS = (
    "password", "passwd", "pwd", "token", "access_token", "refresh_token", "api_key", "apikey",
    "api-key", "secret", "client_secret", "signature", "authorization", "auth_token", "activation_key",
)  # pragma: allowlist secret




_URI_KV_RE = _re.compile(
    r"(?i)\b(" + "|".join(_re.escape(k) for k in _URI_SECRET_KEYS)
    + r")\s*(?:=|%3[dD])\s*('(?:[^'\\]|\\.)*'|\"[^\"]*\"|[^\s&;,'\"]+)"
)


_URL_QUERY_KEY_RE = _re.compile(
    r"(?i)((?:[?&]|%26)(?:key|sig|session|sessionid|auth|credentials?)(?:=|%3[dD]))[^&\s'\"]{12,}")


_URL_QUERY_SUFFIX_RE = _re.compile(
    r"(?i)((?:[?&;]|%26)[\w.\-]*(?:token|secret|password|passwd|signature|credential|api[-_]?key|access[-_]?key"
    r"|subscription[-_]?key|jwt)(?:=|%3[dD]))[^&\s'\"#]+")








_URL_USERINFO_RE = _re.compile(r"(?<=[a-zA-Z0-9+.-])(://[^/\s:@]+):([^/\s?#]+)@")
REDACTED = "***"



_QUERY_KEY_WORDS = ("key", "sig", "session", "auth", "credential", "token", "secret", "passw", "jwt")
_SUFFIX_WORDS = ("token", "secret", "passw", "signature", "credential", "key", "jwt")
_KV_WORDS = ("pwd", "passw", "token", "key", "secret", "sig", "auth")


_KV_BACK = max(min(k.lower().find(w) for w in _KV_WORDS if w in k.lower()) for k in _URI_SECRET_KEYS)


_ASCII_FOLD = str.maketrans({"\u0130": "i", "\u0131": "i", "\u017f": "s", "\u212a": "k"})


def gate_text(text: str) -> str:

    return text.lower() if text.isascii() else text.translate(_ASCII_FOLD).lower()


_LITERAL_MIN_LEN = 20000
_LITERAL_CAP = 400
_WALK_CAP = 256
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")


def literal_sub(rx, repl, text: str, words: tuple, back: int = 0, walk: bool = False):



    if len(text) < _LITERAL_MIN_LEN or not text.isascii():
        return rx.sub(repl, text)
    low = text.lower()
    starts = set()
    for word in words:
        i = low.find(word)
        while i != -1:
            if len(starts) > _LITERAL_CAP:
                return rx.sub(repl, text)
            if walk:
                j = i
                while j > 0 and text[j - 1] in _NAME_CHARS:
                    j -= 1
                    if i - j > _WALK_CAP:
                        return rx.sub(repl, text)
                starts.add(j - 1 if j else 0)
            else:
                for b in range(back + 1):
                    if i >= b:
                        starts.add(i - b)
            i = low.find(word, i + 1)
    if not starts:
        return text
    out = []
    pos = end = 0
    for i in sorted(starts):
        if i < end:
            continue
        m = rx.match(text, i)
        if m is None:
            continue
        out.append(text[pos:i])
        out.append(repl(m) if callable(repl) else m.expand(repl))
        pos = end = m.end()
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


def scrub_uri_secrets(text: str, lowered: str = "") -> str:





    if not text:
        return text or ""
    lowered = lowered or gate_text(text)
    if "://" in lowered and "@" in lowered:
        text = literal_sub(_URL_USERINFO_RE, r"\1:" + REDACTED + "@", text, ("://",), 0)
    if any(w in lowered for w in _QUERY_KEY_WORDS):
        text = literal_sub(_URL_QUERY_KEY_RE, r"\1" + REDACTED, text, _QUERY_KEY_WORDS, 3)
        text = literal_sub(_URL_QUERY_SUFFIX_RE, r"\1" + REDACTED, text, _SUFFIX_WORDS, walk=True)
    if any(w in lowered for w in _KV_WORDS):
        text = literal_sub(_URI_KV_RE, lambda m: f"{m.group(1)}={REDACTED}", text, _KV_WORDS, _KV_BACK)
    return text
