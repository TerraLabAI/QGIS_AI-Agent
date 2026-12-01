# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import codecs
import os

from .host_platform import IS_WINDOWS


def detect_encoding(sample: bytes) -> str:









    if sample.startswith(codecs.BOM_UTF8):
        return "UTF-8"
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):

        return "UTF-16"
    try:



        codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
    except UnicodeDecodeError:
        return ansi_encoding()
    return "UTF-8"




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
