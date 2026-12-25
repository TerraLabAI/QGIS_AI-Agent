# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import hashlib
import os
import zipfile
import zlib
from contextlib import contextmanager

from ..core import net, security
from ..core.output_paths import safe_file_name


class TooLarge(Exception):
    pass


_DEFLATE64 = 9
_DEFLATE64_REFUSED = ("its files are compressed with Deflate64, which this version of QGIS does not read. "
                      "Unzipped with the computer's own tool, they open.")


class _GdalMember:


    def __init__(self, gdal, handle, member):
        self._gdal, self._handle, self._member = gdal, handle, member
        self._size = self._crc = 0

    def read(self, count: int) -> bytes:
        chunk = bytes(self._gdal.VSIFReadL(1, count, self._handle) or b"")
        self._size += len(chunk)
        self._crc = zlib.crc32(chunk, self._crc)
        if not chunk and (self._size, self._crc) != (self._member.file_size, self._member.CRC):
            raise zipfile.BadZipFile(f"{self._member.filename} does not match its checksum")
        return chunk


@contextmanager
def _opened(archive, member):

    if member.compress_type != _DEFLATE64:
        with archive.open(member) as source:
            yield source
        return
    from osgeo import gdal

    try:
        handle = gdal.VSIFOpenL(f"/vsizip/{{{archive.filename}}}/{member.filename}", "rb")
    except RuntimeError:
        handle = None
    if handle is None:
        raise NotImplementedError(_DEFLATE64_REFUSED)
    try:
        yield _GdalMember(gdal, handle, member)
    finally:
        gdal.VSIFCloseL(handle)


def copy_bounded(src, dst, budget: int) -> int:
    cancelled = net.current_cancel_check()
    copied = 0
    while not net.is_cancelled(cancelled):
        chunk = src.read(1 << 20)
        if not chunk:
            return copied
        copied += len(chunk)
        if copied > budget:
            raise TooLarge
        dst.write(chunk)
    raise net.FetchCancelled("The run was stopped.")


def _tag(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _stem(name: str, names: set[str]) -> str:

    base = part = name
    while part:
        part, ext = os.path.splitext(part)
        if not ext:
            break
        if part in names:
            base = part
    return os.path.splitext(base)[0]


def _targets(members: list, folder: str):


    groups = {}
    for member in members:
        if net.is_cancelled():
            raise net.FetchCancelled("The run was stopped.")
        if member.is_dir():
            continue
        parts = [part for part in member.filename.replace("\\", "/").split("/")
                 if part not in ("", ".", "..")]
        if not parts or parts[-1].startswith("._"):
            continue
        groups.setdefault(tuple(parts[:-1]), []).append((member, parts[-1]))
    for parent, items in groups.items():
        directory = os.path.join(folder, *(safe_file_name(part, "entry", stem_limit=None) for part in parent))
        files = [(member, safe_file_name(raw, "entry", stem_limit=None)) for member, raw in items]
        longest = max(len(name) for _, name in files)
        if parent and not security.fits_path(directory, longest + 1):
            suffix = ".gdb" if directory.lower().endswith(".gdb") else ""
            directory = os.path.join(folder, _tag("/".join(parent)) + suffix)
        os.makedirs(directory, exist_ok=True)
        shorten = set()
        if not security.fits_path(directory, longest + 1):
            names = {name for _, name in files}
            shorten = {_stem(name, names) for name in names if not security.fits_path(directory, len(name) + 1)}
        for member, name in files:
            if shorten:
                stem = _stem(name, names)
                if stem in shorten:
                    name = _tag(stem) + name[len(stem):]
            yield member, os.path.join(directory, name)


def unpack(archive, members: list, folder: str, budget: int) -> dict[str, str]:

    paths = {}
    for member, target in _targets(members, folder):
        if net.is_cancelled():
            raise net.FetchCancelled("The run was stopped.")
        with _opened(archive, member) as source, open(target, "xb") as sink:
            budget -= copy_bounded(source, sink, budget)
        paths[member.filename] = target
    if net.is_cancelled():
        raise net.FetchCancelled("The run was stopped.")
    return paths
