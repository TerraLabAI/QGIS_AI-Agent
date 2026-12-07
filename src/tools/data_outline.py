# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



from __future__ import annotations

import json
import struct



_LIFTED_OUTLINE_VERTICES = 4000
_OUTLINE_PRECISION_DEG = 0.002


def _polys_bbox(polys: list):

    xs: list = []
    ys: list = []
    for exterior, _holes in polys:
        for x, y in exterior:
            xs.append(x)
            ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _ring_contains(x: float, y: float, ring: list) -> bool:

    inside = False
    count = len(ring)
    previous = count - 1
    for current in range(count):
        xi, yi = ring[current]
        xj, yj = ring[previous]
        if (yi > y) != (yj > y):
            if x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        previous = current
    return inside






_RING_BAND_EDGES = 8
_RING_MAX_BANDS = 4096


def _ring_index(ring: list):

    count = len(ring)
    if count < 3:
        return (0.0, 0.0, 1.0, 1, [[]])
    ys = [point[1] for point in ring]
    south, north = min(ys), max(ys)
    bands = max(1, min(_RING_MAX_BANDS, count // _RING_BAND_EDGES))
    height = (north - south) / bands or 1.0
    inv_height = 1.0 / height
    table: list = [[] for _ in range(bands)]
    last = bands - 1
    xj, yj = ring[-1]
    for xi, yi in ring:
        if yi != yj:

            low, high = (yi, yj) if yi < yj else (yj, yi)
            first = int((low - south) * inv_height)
            if first > last:
                first = last
            final = int((high - south) * inv_height)
            if final > last:
                final = last
            min_x, max_x = (xi, xj) if xi < xj else (xj, xi)

            max_pad = max_x + abs(max_x) * 1e-12 + 1e-12
            min_pad = min_x - abs(min_x) * 1e-12 - 1e-12
            edge = (max_pad, min_pad, xi, yi, xj, yj)
            for band in range(first, final + 1):
                table[band].append(edge)
        xj, yj = xi, yi
    for row in table:
        if len(row) > 1:
            row.sort(reverse=True)
    return (south, north, inv_height, bands, table)


def _ring_index_contains(x: float, y: float, index) -> bool:





    south, north, inv_height, bands, table = index
    if y < south or y >= north:
        return False
    band = int((y - south) * inv_height)
    if band >= bands:
        band = bands - 1
    inside = False
    for max_pad, min_pad, xi, yi, xj, yj in table[band]:
        if x > max_pad:
            break
        if (yi > y) != (yj > y) and (x < min_pad or x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
    return inside


def _outline_contains(x: float, y: float, outline: dict) -> bool:

    west, south, east, north = outline["bbox"]
    if not (west <= x <= east and south <= y <= north):
        return False
    indexed = outline.get("_rings")
    if indexed is None:

        indexed = outline["_rings"] = [
            (_ring_index(exterior), _polys_bbox([(exterior, [])]),
             [(_ring_index(hole), _polys_bbox([(hole, [])])) for hole in holes])
            for exterior, holes in outline["polys"]]
    for exterior, bounds, holes in indexed:
        if bounds is None or not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]):
            continue
        if not _ring_index_contains(x, y, exterior):
            continue
        in_hole = False
        for hole, hbounds in holes:
            if (hbounds is not None and hbounds[0] <= x <= hbounds[2] and hbounds[1] <= y <= hbounds[3]
                    and _ring_index_contains(x, y, hole)):
                in_hole = True
                break
        if in_hole:
            continue
        return True
    return False


def _outline_wkb(polys: list) -> tuple[bytes | None, int]:

    parts = [struct.pack("<BII", 1, 6, len(polys))]
    total = 0
    for exterior, holes in polys:
        if not exterior:
            return None, 0
        rings = (exterior, *holes) if holes else (exterior,)
        parts.append(struct.pack("<BII", 1, 3, len(rings)))
        for ring in rings:
            n = len(ring)
            if (n < 4 or len(ring[0]) != 2 or len(ring[-1]) != 2
                    or ring[0][0] != ring[-1][0] or ring[0][1] != ring[-1][1]):
                return None, 0
            total += n
            parts.append(struct.pack("<I", n))
            flat: list = []
            for pt in ring:
                if len(pt) != 2:
                    return None, 0
                flat.append(pt[0])
                flat.append(pt[1])
            try:
                parts.append(struct.pack(f"<{2 * n}d", *flat))
            except struct.error:
                return None, 0
    return b"".join(parts), total


def _outline_shape_with_exact(outline: dict, simplify: bool = True) -> tuple:

    from osgeo import ogr

    polys = outline.get("polys") or []
    wkb, total_vertices = _outline_wkb(polys)
    if wkb is not None:
        shape = ogr.CreateGeometryFromWkb(wkb)
    else:
        coordinates = [[[list(point) for point in exterior]] + [[list(point) for point in hole] for hole in holes]
                       for exterior, holes in polys]
        total_vertices = sum(len(ring) for polygon in coordinates for ring in polygon)
        shape = ogr.CreateGeometryFromJson(json.dumps({"type": "MultiPolygon", "coordinates": coordinates}))
    if shape is None:
        return None, False
    exact = True
    if simplify and total_vertices > _LIFTED_OUTLINE_VERTICES:


        sizes = sorted(max(east - west, north - south) for west, south, east, north in
                       (_polys_bbox([(exterior, [])]) for exterior, _holes in polys))
        shape = shape.SimplifyPreserveTopology(min(_OUTLINE_PRECISION_DEG, sizes[len(sizes) // 2] / 20.0))
        exact = False
    if not shape.IsValid():
        shape = shape.Buffer(0)
        exact = False
    return shape, exact


def _outline_shape(outline: dict, simplify: bool = True):



    return _outline_shape_with_exact(outline, simplify=simplify)[0]


def _prepared(shape):






    try:
        return shape.CreatePreparedGeometry()
    except Exception:  # noqa: BLE001
        return None
