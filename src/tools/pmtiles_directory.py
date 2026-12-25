# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import bisect
import concurrent.futures
import math
import struct
import threading
import urllib.error
import urllib.request
import zlib

from ..core import net

HEADER_BYTES = 127


MAX_TILES = 1 << 16

MAX_LEAF_BYTES = 8 * 1024 * 1024


MAX_INFLATED_BYTES = 64 * 1024 * 1024
_MAX_LEVELS = 4
_TIMEOUT = 20

_GZIP = 2
_NONE = 1


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, pos


def _entries(buf: bytes) -> list[tuple[int, int, int, int]]:

    count, pos = _varint(buf, 0)
    last = 0
    ids: list[int] = []
    append_id = ids.append
    for _ in range(count):
        byte = buf[pos]
        pos += 1
        if byte < 0x80:
            last += byte
        else:
            value = byte & 0x7F
            shift = 7
            while True:
                byte = buf[pos]
                pos += 1
                value |= (byte & 0x7F) << shift
                if byte < 0x80:
                    break
                shift += 7
            last += value
        append_id(last)

    runs: list[int] = []
    lengths: list[int] = []
    for target in (runs, lengths):
        append_val = target.append
        for _ in range(count):
            byte = buf[pos]
            pos += 1
            if byte < 0x80:
                append_val(byte)
            else:
                value = byte & 0x7F
                shift = 7
                while True:
                    byte = buf[pos]
                    pos += 1
                    value |= (byte & 0x7F) << shift
                    if byte < 0x80:
                        break
                    shift += 7
                append_val(value)

    offsets: list[int] = []
    append_off = offsets.append
    for i in range(count):
        byte = buf[pos]
        pos += 1
        if byte < 0x80:
            value = byte
        else:
            value = byte & 0x7F
            shift = 7
            while True:
                byte = buf[pos]
                pos += 1
                value |= (byte & 0x7F) << shift
                if byte < 0x80:
                    break
                shift += 7
        append_off(offsets[i - 1] + lengths[i - 1] if value == 0 and i else value - 1)
    return list(zip(ids, runs, lengths, offsets))


def _zoom_base(z: int) -> int:
    return ((1 << (2 * z)) - 1) // 3


def tile_id(z: int, x: int, y: int) -> int:

    d = 0
    s = (1 << z) // 2
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s //= 2
    return _zoom_base(z) + d


def _tile_range(bbox: list, z: int) -> tuple[int, int, int, int]:
    west, south, east, north = (float(v) for v in bbox)
    n = 1 << z

    def column(lon: float) -> int:
        return min(n - 1, max(0, int((lon + 180.0) / 360.0 * n)))

    def row(lat: float) -> int:
        lat = max(-85.0511, min(85.0511, lat))
        r = math.radians(lat)
        return min(n - 1, max(0, int((1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n)))

    return column(west), column(east), row(north), row(south)


def _range(url: str, start: int, length: int) -> bytes:
    request = urllib.request.Request(url, headers={"Range": f"bytes={start}-{start + length - 1}"})
    return net.fetch(request, timeout=_TIMEOUT, max_bytes=length, total_timeout=_TIMEOUT * 3).body


def bytes_under(url: str, head: bytes, bbox: list, zoom: int) -> int | None:





    if len(head) < HEADER_BYTES:
        return None
    root_offset, root_length, _, _, leaf_offset = struct.unpack_from("<5Q", head, 8)
    compression = head[97]
    if compression not in (_GZIP, _NONE):
        return None

    inflated = [0]
    lock = threading.Lock()

    def directory(raw: bytes) -> list[tuple[int, int, int, int]]:

        if compression == _GZIP:
            inflater = zlib.decompressobj(wbits=31)
            raw = inflater.decompress(raw, MAX_INFLATED_BYTES + 1)
            if not inflater.eof:
                raise ValueError("a directory inflates past what this read holds, or is cut")
        with lock:
            inflated[0] += len(raw)
            if inflated[0] > MAX_INFLATED_BYTES:
                raise ValueError("the directories inflate past what this read holds")
        return _entries(raw)

    x0, x1, y0, y1 = _tile_range(bbox, zoom)
    if x0 > x1 or y0 > y1:
        return None
    if (x1 - x0 + 1) * (y1 - y0 + 1) > MAX_TILES:
        return None
    wanted = sorted(tile_id(zoom, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))
    wanted_first = wanted[0]
    wanted_last = wanted[-1]
    wanted_set = set(wanted)
    bisect_left = bisect.bisect_left
    total = fetched = 0
    cancel = net.current_cancel_check()
    try:
        if root_offset + root_length > len(head):
            return None
        level = [(directory(head[root_offset:root_offset + root_length]), _zoom_base(zoom + 1))]
        depth = 0
        while level:
            depth += 1
            if depth > _MAX_LEVELS:
                return None
            leaves: list[tuple[int, int, int]] = []
            for entries, end_all in level:
                n_entries = len(entries)
                for i, (first, run, length, offset) in enumerate(entries):
                    end = entries[i + 1][0] if i + 1 < n_entries else end_all
                    if run == 0:
                        j = bisect_left(wanted, first)
                        if j == len(wanted) or wanted[j] >= end:
                            continue
                        if length <= 0:
                            return None
                        fetched += length
                        if fetched > MAX_LEAF_BYTES:
                            return None
                        leaves.append((leaf_offset + offset, length, end))
                    elif first <= wanted_last and first + run > wanted_first:
                        if run == 1:
                            if first in wanted_set:
                                total += length
                        else:


                            hits = bisect_left(wanted, first + run) - bisect_left(wanted, first)
                            if hits:
                                total += length * hits
            if not leaves:
                break
            if len(leaves) == 1:
                start, length, end = leaves[0]
                level = [(directory(_range(url, start, length)), end)]
            else:
                def _fetch_leaf(item: tuple[int, int, int]) -> tuple[list[tuple[int, int, int, int]], int]:

                    net.set_cancel_check(cancel)
                    try:
                        start, length, end = item
                        return directory(_range(url, start, length)), end
                    finally:
                        net.set_cancel_check(None)

                with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(leaves))) as pool:
                    level = list(pool.map(_fetch_leaf, leaves))
    except (urllib.error.URLError, OSError, ValueError, IndexError, EOFError, struct.error, zlib.error,
            net.FetchTooLarge):
        return None
    return total
