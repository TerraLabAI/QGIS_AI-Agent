# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import math
import re

from qgis.core import QgsGeometry, QgsSpatialIndex, QgsWkbTypes

from ..core import tool_rules



_MERGE_KEYS = (
    "merge_ios", "dedup_ios", "dup_ios_floor", "dup_centroid_frac", "ios_threshold",
    "jitter_erode_px", "score_floor_frac", "part_inside", "part_max_frac",
    "part_sibling_ios", "part_cover_frac",
)


def _served_merge_base() -> dict:
    base = tool_rules.section("geoai").get("merge")
    return dict(base) if isinstance(base, dict) else {}


def merge_thresholds(served) -> dict:

    served = served if isinstance(served, dict) else {}
    base = _served_merge_base()

    def number(key):
        top = 10 if key == "jitter_erode_px" else 1
        for src in (served, base):
            got = src.get(key)
            if isinstance(got, (int, float)) and not isinstance(got, bool) and 0 <= got <= top:
                return float(got)
        return 0.0

    rule = {key: number(key) for key in _MERGE_KEYS}
    words = served.get("restore_partition_prompts")
    if isinstance(words, list):
        rule["partition_prompts"] = [str(word).lower() for word in words if isinstance(word, str)]
    else:
        base_words = base.get("partition_prompts")
        rule["partition_prompts"] = [str(w).lower() for w in base_words if isinstance(w, str)] \
            if isinstance(base_words, list) else []
    children = served.get("part_min_children", base.get("part_min_children"))
    rule["part_min_children"] = int(children) if isinstance(children, int) and children >= 2 else 2
    return rule


def partitions(prompt: str, rule: dict) -> bool:

    words = re.findall(r"\w+", (prompt or "").lower())
    return any(word.startswith(start) for start in rule.get("partition_prompts") or ()
               for word in words)


def _mask_window(rle, width: int, height: int) -> tuple | None:


    tokens = rle.split() if isinstance(rle, str) else list(rle or ())
    total = width * height
    runs = []
    left, top, right, bottom = width, height, 0, 0
    for i in range(0, len(tokens) - 1, 2):
        start, count = int(tokens[i]) - 1, int(tokens[i + 1])
        if start < 0 or count <= 0 or start >= total:
            continue
        count = min(count, total - start)
        row, x = divmod(start, width)
        last = (start + count - 1) // width
        top, bottom = min(top, row), max(bottom, last + 1)
        if last == row:
            left, right = min(left, x), max(right, x + count)
        else:
            left, right = 0, width
        runs.append((row, x, count))
    if not runs:
        return None
    cols, rows = right - left, bottom - top
    buffer = bytearray(rows * cols)
    for row, x, count in runs:
        offset = (row - top) * cols + x - left
        buffer[offset:offset + count] = b"\x01" * count
    return left, top, cols, rows, bytes(buffer)


def _memory_ogr():
    from osgeo import ogr

    driver = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    return driver.CreateDataSource("masks")


def polygon(rle, width: int, height: int, extent: tuple) -> QgsGeometry | None:


    from osgeo import gdal, ogr

    window = _mask_window(rle, width, height)
    if window is None:
        return None
    left, top, cols, rows, data = window
    xmin, ymin, xmax, ymax = extent
    px, py = (xmax - xmin) / width, (ymax - ymin) / height
    raster = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    raster.SetGeoTransform((xmin + left * px, px, 0.0, ymax - top * py, 0.0, -py))
    band = raster.GetRasterBand(1)
    band.WriteRaster(0, 0, cols, rows, data)
    source = _memory_ogr()
    layer = source.CreateLayer("mask", geom_type=ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))

    gdal.Polygonize(band, band, layer, 0, [])
    parts = []
    for feature in layer:
        part = QgsGeometry()
        part.fromWkb(bytes(feature.GetGeometryRef().ExportToWkb()))
        if not part.isEmpty():
            parts.append(part)
    if not parts:
        return None
    shape = QgsGeometry.unaryUnion(parts) if len(parts) > 1 else parts[0]

    shape = shape.simplify(min(px, py) * 0.5)
    return valid_multipolygon(shape)


def valid_multipolygon(shape: QgsGeometry) -> QgsGeometry | None:

    if shape is None or shape.isEmpty():
        return None
    if not shape.isGeosValid():
        shape = shape.makeValid()
    from ..core.qt_compat import enum_member
    poly_type = enum_member(QgsWkbTypes, "GeometryType", "PolygonGeometry")
    if shape.type() != poly_type:
        parts = [part for part in shape.asGeometryCollection()
                 if part.type() == poly_type]
        if not parts:
            return None
        shape = QgsGeometry.unaryUnion(parts)
    if shape is None or shape.isEmpty() or shape.area() <= 0:
        return None
    shape.convertToMultiType()
    return shape


def _measured(item: dict) -> dict:
    shape = item["geometry"]
    box = shape.boundingBox()
    return {**item, "area": shape.area(), "box": box, "size": max(box.width(), box.height()),
            "centre": shape.centroid().asPoint()}


def _ios(a: dict, b: dict) -> float:

    smaller = min(a["area"], b["area"])
    if smaller <= 0 or not a["box"].intersects(b["box"]):
        return 0.0
    try:
        overlap = a["geometry"].intersection(b["geometry"])
    except Exception:  # noqa: BLE001
        return 0.0
    return overlap.area() / smaller if overlap is not None and not overlap.isEmpty() else 0.0


def _near(a: dict, b: dict, rule: dict) -> bool:

    size = a["size"] if a["area"] < b["area"] else b["size"] if b["area"] < a["area"] else min(a["size"], b["size"])
    return size > 0 and a["centre"].distance(b["centre"]) < rule["dup_centroid_frac"] * size


def _joined(a: dict, b: dict, seam_min_dim: float, rule: dict) -> bool:
    ios = _ios(a, b)
    if ios >= rule["dedup_ios"]:
        return True


    if a["size"] >= seam_min_dim and b["size"] >= seam_min_dim:
        return ios >= rule["merge_ios"]
    return ios >= rule["dup_ios_floor"] and _near(a, b, rule)


def _one_per_place(items: list, rule: dict) -> list:



    kept: list = []
    index = QgsSpatialIndex()
    for item in sorted(items, key=lambda m: -m["score"]):
        clash = False
        for k in index.intersects(item["box"]):
            ios = _ios(item, kept[k])
            if ios >= rule["ios_threshold"] or (ios >= rule["dup_ios_floor"] and _near(item, kept[k], rule)):
                clash = True
                break
        if not clash:
            index.addFeature(len(kept), item["box"])
            kept.append(item)
    return kept


def _compose(members: list, rule: dict, pixel: float) -> tuple:





    members = sorted(members, key=lambda m: -m["area"])
    largest = members[0]["area"]
    current, scores, pool = members[0]["geometry"], [members[0]["score"]], []
    for item in members[1:]:
        try:
            extra = item["geometry"].difference(current)
            redundant = extra is None or extra.isEmpty()
            if not redundant and pixel > 0:
                eroded = extra.buffer(-pixel * rule["jitter_erode_px"], 5)
                redundant = eroded is None or eroded.isEmpty() or eroded.area() <= 0
            if redundant:
                pool.append(item)
                if item["area"] >= rule["score_floor_frac"] * largest:
                    scores.append(item["score"])
                continue
            joined = current.combine(item["geometry"])
        except Exception:  # noqa: BLE001
            pool.append(item)
            continue
        if joined is not None and not joined.isEmpty():
            current = joined
            scores.append(item["score"])
    return current, max(scores), pool


def _parts_of(whole: QgsGeometry, pool: list, rule: dict) -> list:


    whole_area = whole.area()
    picked: list = []
    for item in sorted(pool, key=lambda m: -m["area"]):
        if item["area"] <= 0 or item["area"] > rule["part_max_frac"] * whole_area:
            continue
        try:
            inside = item["geometry"].intersection(whole).area() / item["area"]
        except Exception:  # noqa: BLE001
            inside = 0.0
        if inside < rule["part_inside"]:
            continue
        if any(_ios(item, other) >= rule["part_sibling_ios"] for other in picked):
            continue
        picked.append(item)
    if len(picked) < rule.get("part_min_children", 2):
        return []
    covered = QgsGeometry.unaryUnion([m["geometry"] for m in picked])
    covered = covered.intersection(whole) if covered is not None else None
    if covered is None or covered.isEmpty() or covered.area() < rule["part_cover_frac"] * whole_area:
        return []
    return picked


def merge(objects: list, seam_min_dim: float, rule: dict | None = None, prompt: str = "",
          pixel: float = 0.0, count: bool = True, cancelled=lambda: False) -> list | None:







    rule = {**merge_thresholds(None), **(rule or {})}
    items, crops = [], {}
    for number, item in enumerate(objects):
        if number % 200 == 0 and cancelled():
            return None
        if not item["geometry"].isEmpty():
            target = crops.setdefault(item.get("crop", 0), []) if count else items
            target.append(_measured(item))
    for crop in crops.values():
        if cancelled():
            return None
        items.extend(_one_per_place(crop, rule))
    crops.clear()

    index = QgsSpatialIndex()
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i


    for i, item in enumerate(items):
        if i % 200 == 0 and cancelled():
            return None
        for j in index.intersects(item["box"]):
            if root(i) != root(j) and _joined(items[j], item, seam_min_dim, rule):
                parent[root(i)] = root(j)
        index.addFeature(i, item["box"])
    groups: dict = {}
    for i in range(len(items)):
        groups.setdefault(root(i), []).append(items[i])
    give_back = count and partitions(prompt, rule)
    out = []
    for members in groups.values():
        if cancelled():
            return None
        if len(members) == 1:
            out.append({"geometry": members[0]["geometry"], "score": members[0]["score"]})
            continue
        if not count:
            shape = valid_multipolygon(QgsGeometry.unaryUnion([m["geometry"] for m in members]))
            if shape is not None:
                out.append({"geometry": shape, "score": max(m["score"] for m in members)})
            continue
        shape, score, pool = _compose(members, rule, pixel)
        parts = _parts_of(shape, pool, rule) if give_back and pool else []
        if parts:
            out.extend({"geometry": m["geometry"], "score": m["score"]} for m in parts)
            continue
        shape = valid_multipolygon(shape)
        if shape is not None:
            out.append({"geometry": shape, "score": score})
    return out


def tiles(extent: tuple, tile_side: float, overlap: float) -> list:



    xmin, ymin, xmax, ymax = extent

    def starts(low: float, high: float) -> list:
        length = high - low
        if length <= tile_side:
            return [(low, high)]
        count = math.ceil((length - tile_side) / (tile_side * (1 - overlap))) + 1
        step = (length - tile_side) / (count - 1)
        return [(low + k * step, low + k * step + tile_side) for k in range(count)]


    return [(x0, y0, x1, y1) for (y0, y1) in reversed(starts(ymin, ymax)) for (x0, x1) in starts(xmin, xmax)]
