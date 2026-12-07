# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import codecs
import os
import unicodedata

from .host_platform import IS_WINDOWS


def detect_encoding(sample: bytes) -> str:









    if sample.startswith(codecs.BOM_UTF8):
        return "UTF-8"
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):

        return "UTF-16"
    try:



        codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
    except UnicodeDecodeError:
        machine = ansi_encoding()


        best, best_count, best_cases = "", 0, 0
        own = {}


        start = len(sample) - len(sample.lstrip(_ASCII_BYTES))
        layout = _byte_layout(sample[start:start + _WINDOW])
        try:
            korean = codecs.getincrementaldecoder("cp949")().decode(sample, final=False)
        except UnicodeDecodeError:
            pass
        else:
            if _one_script(korean[start:start + _WINDOW], "EUC-KR") > 1:
                return "EUC-KR"
        for name in dict.fromkeys([machine, *_ANSI_NAMES.values()]):
            if layout > 0 and name in _OTHER_SCRIPT_PAGES or layout < 0 and name in _LATIN_PAGES:
                continue
            try:

                text = codecs.getincrementaldecoder(python_codec(name))().decode(sample, final=False)
            except (UnicodeDecodeError, LookupError):
                continue
            window = text[start:start + _WINDOW]
            if name in _OWN_SCRIPT:
                own[name] = window
            if name in _DOUBLE_BYTE_PAGES:
                if not _one_script(window, name):
                    continue
            count = _mixed_script_tokens(window, best_count + 1 if best else _WINDOW)
            if best and count > best_count:
                continue

            cases = _case_violations(window) if count == 0 else 0
            if not best or count < best_count or cases < best_cases:
                best, best_count, best_cases = name, count, cases
                if not count and not cases and name not in _OWN_SCRIPT:
                    break
        if best in _OWN_SCRIPT and len(own) > 1:


            top = 0.5
            for name, window in own.items():
                share = _own_share(window, _OWN_SCRIPT[name])
                if share > top:
                    best, top = name, share
        if best:
            return best
        return machine
    return "UTF-8"


_FOREIGN_SCRIPTS = ("CJK", "HIRAGANA", "KATAKANA", "HANGUL", "CYRILLIC", "GREEK", "HEBREW",
                    "ARABIC", "THAI")
_FOREIGN_CACHE: dict = {}
_ASCII_BYTES = bytes(range(128))
_WINDOW = 4096
_LATIN_PAGES = frozenset(f"windows-{page}" for page in (1250, 1252, 1254, 1257, 1258))
_OTHER_SCRIPT_PAGES = frozenset(f"windows-{page}" for page in (1251, 1253, 1255, 1256)) | {"cp874"}
_DELIMITERS = bytes.maketrans(b',;|\t"', b"     ")
_NOT_LETTERS = bytes(b for b in range(256) if not (65 <= b <= 90 or 97 <= b <= 122))


def _byte_layout(window: bytes) -> int:





    mixed = whole = 0
    for token in window.translate(_DELIMITERS).split():
        if token.isascii():
            continue
        high = len(token.translate(None, _ASCII_BYTES))
        if high == len(token):
            whole += len(token) >= 3
        elif token.translate(None, _NOT_LETTERS):
            mixed += 1
    if mixed > 3 * whole:
        return 1
    return -1 if whole > mixed else 0


_OWN_SCRIPT = {"windows-1255": "HEBREW", "windows-1256": "ARABIC", "cp874": "THAI"}
_OWN_CACHE: dict = {}


def _own_share(window: str, script: str) -> float:

    high = hits = 0
    for char in window:
        if char.isascii():
            continue
        high += 1
        key = (char, script)
        found = _OWN_CACHE.get(key)
        if found is None:
            found = (unicodedata.name(char, "").startswith(script)
                     and unicodedata.category(char)[0] in "LM")
            _OWN_CACHE[key] = found
        hits += found
    return hits / high if high else 0.0


_DOUBLE_BYTE_PAGES = frozenset(("Shift_JIS", "GBK", "EUC-KR", "Big5"))


def _one_script(window: str, name: str) -> int:







    han = kana = hangul = odd = 0
    chars = set(window)
    for char in chars:
        code = ord(char)
        if code < 128:
            continue
        if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            han += 1
        elif 0x3040 <= code <= 0x30FF:
            kana += 1
        elif 0xAC00 <= code <= 0xD7A3 or 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F:
            hangul += 1
        elif code < 0x100 or 0xE000 <= code <= 0xFAFF:
            odd += 1
    if odd * 2 > len(chars):
        return 0
    if name == "EUC-KR":
        if han or kana:
            return 0



        rare = 0
        for char in chars:
            if char > "\x7f":
                try:
                    rare += len(char.encode("euc_kr")) != 2
                except UnicodeEncodeError:
                    rare += 1
        return 0 if rare * 2 > hangul else 2 if hangul >= 8 else 1
    if hangul or kana and name != "Shift_JIS":
        return 0
    if name == "GBK" and han:

        rare = 0
        for char in chars:
            if 0x4E00 <= ord(char) <= 0x9FFF:
                try:
                    char.encode("gb2312")
                except UnicodeEncodeError:
                    rare += 1
        return 0 if rare * 2 > han else 1
    return 1


def _foreign(char: str) -> bool:
    found = _FOREIGN_CACHE.get(char)
    if found is None:
        found = unicodedata.name(char, "").startswith(_FOREIGN_SCRIPTS)
        _FOREIGN_CACHE[char] = found
    return found


_SYMBOL_CACHE: dict = {}


def _symbol(char: str) -> bool:
    found = _SYMBOL_CACHE.get(char)
    if found is None:
        found = _SYMBOL_CACHE[char] = unicodedata.category(char)[0] in "SPC"
    return found


_EDGE_CACHE: dict = {}


def _edge_symbol(char: str) -> bool:
    found = _EDGE_CACHE.get(char)
    if found is None:
        category = unicodedata.category(char)
        found = _EDGE_CACHE[char] = category[0] == "S" or category == "No"
    return found


def _case_violations(text: str) -> int:





    count = 0
    for token in text.split():
        if token.isascii():
            continue
        for before, char, after in zip(token, token[1:], token[2:]):
            if char.isupper():
                if before.islower() and after.islower():
                    count += 1
            elif char.islower():
                if before.isupper() and after.isupper():
                    count += 1
            elif char > "\x7f" and before.isalpha() and after.isalpha() and _symbol(char):


                count += 1


        if len(token) > 1:
            first, last = token[0], token[-1]
            if first > "\x7f" and token[1].isalpha() and _edge_symbol(first):
                count += 1
            if last > "\x7f" and token[-2].isalpha() and _edge_symbol(last):
                count += 1
    return count


def _mixed_script_tokens(text: str, stop: int) -> int:






    count = 0
    for token in text.split():
        if token.isascii():
            continue
        previous = ""
        for char in token:
            if char.isascii():
                if previous and not previous.isascii() and char.isalnum() and _foreign(previous):
                    count += 1
                    break
            elif previous.isascii() and previous.isalnum() and _foreign(char):
                count += 1
                break
            previous = char
        if count >= stop:
            break
    return count




_ANSI_NAMES = {874: "cp874", 932: "Shift_JIS", 936: "GBK", 949: "EUC-KR", 950: "Big5",
               **{page: f"windows-{page}" for page in range(1250, 1259)}}





_PYTHON_CODECS = {"shift_jis": "cp932", "euc_kr": "cp949", "big5": "cp950"}


def python_codec(name: str) -> str:






    for spelling in (name, name.lower().replace("windows-", "cp")):
        try:
            canonical = codecs.lookup(spelling).name
        except LookupError:
            continue
        return _PYTHON_CODECS.get(canonical, canonical)
    return name


def spellings(name: str) -> list[str]:


    out = [name]
    try:
        canonical = codecs.lookup(name).name
    except LookupError:
        return out
    out += [canonical, canonical.replace("_", "-")]
    if canonical.startswith("cp") and canonical[2:].isdigit():
        out.append("windows-" + canonical[2:])
    if canonical.startswith("iso8859-"):
        out.append("ISO-8859-" + canonical[8:])
    return out


def ansi_encoding() -> str:







    if IS_WINDOWS:
        try:
            import ctypes

            name = _ANSI_NAMES.get(int(ctypes.windll.kernel32.GetACP()))
            if name:
                return name
        except Exception:  # nosec B110
            pass
    return "windows-1252"


def shapefile_declared_encoding(table) -> str:





    for key in ("SOURCE_ENCODING", "ENCODING_FROM_CPG", "ENCODING_FROM_LDID"):
        value = table.GetMetadataItem(key, "SHAPEFILE")
        if value:
            return value
    return ""



_LDID_GDAL_LACKS = {0x7D: "windows-1255", 0x7E: "windows-1256"}


def dbf_encoding(path: str) -> str:













    stem, ext = os.path.splitext(path)
    if ext.lower() not in (".shp", ".dbf"):
        return ""
    dbf = next((stem + suffix for suffix in (".dbf", ".DBF") if os.path.isfile(stem + suffix)), "")
    cpg = next((stem + suffix for suffix in (".cpg", ".CPG") if os.path.isfile(stem + suffix)), "")
    if not dbf:
        return ""
    try:
        with open(dbf, "rb") as fh:
            head = fh.read(32)
            if len(head) < 32:
                return ""
            header_size = int.from_bytes(head[8:10], "little")
            fh.seek(header_size)
            sample = fh.read(65536)
        declared = ""
        if cpg:
            with open(cpg, "rb") as fh:
                declared = "".join(chr(byte) for byte in fh.read(32) if chr(byte).isalnum()).lower()
    except OSError:
        return ""
    language = head[29]
    if not cpg and not language:
        found = detect_encoding(sample)
        return "" if found == "UTF-8" else found
    text = sample.decode("utf-8", errors="replace")
    broken = text.count("�")
    whole = sum(1 for char in text if ord(char) > 127) - broken
    is_utf8 = broken == 0 and whole >= 2
    if cpg and declared in ("utf8", "65001"):
        return ansi_encoding() if broken > whole else ""
    if is_utf8:
        return "UTF-8"
    return "" if cpg else _LDID_GDAL_LACKS.get(language, "")
