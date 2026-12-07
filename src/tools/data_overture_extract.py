# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import json
import math
import os
import time

from qgis.core import QgsProject, QgsTask, QgsVectorLayer

from ..core import background, geodata_rules, layer_order, limits, net
from ..core.background import run_on_main_thread
from ..core.crs_ref import osr_wgs84
from ..core.host_platform import remove_quietly, remove_tree
from ..core.layer_release import register_task
from ..core.logger import log_warning
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import enum_member
from ..core.tool_registry import coded_fact, tool_error
from . import volume_guard
from .data_common import _bbox_km2, _footprint_box, _vector_source_from_features, close_dataset
from .data_inspect import _VSICURL_TIMEOUT_S, _human_bytes, _tune_gdal_for_range_reads
from .data_osm_geometry import _LIFTED_CHECK_EVERY, _LIFTED_FAMILIES, _beyond_bbox
from .data_outline import (
    _OUTLINE_PRECISION_DEG,
    _outline_contains,
    _outline_shape,
    _outline_shape_with_exact,
    _polys_bbox,
    _prepared,
)
from .data_overture import (
    _CLIP_CHECK_EVERY,
    _OVERTURE_MAX_KM2,
    _OVERTURE_MAX_SPAN_DEG,
    _clip_grid,
    _clip_split_refusal,
    _division_names,
    _divisions_subtypes_asked,
    _filter_miss_suggestion,
    _max_tiles,
    _named_sentence,
    _names_the_place,
    _osm_themes,
    _overture_attribution,
    _overture_boxes,
    _overture_divisions_named,
    _overture_divisions_presence,
    _overture_feature_key,
    _overture_filter_miss,
    _overture_layer,
    _overture_layer_name,
    _overture_licence,
    _overture_matches,
    _overture_source,
    _overture_stream,
    _overture_themes,
    _overture_tile_url,
    _overture_tiles,
    _overture_twin_url,
    _present_tiles,
    _stop_if_cancelled,
    _stream_refusal,
    _subset_string,
    _tile_sample,
    _tile_zoom,
    _tiles_base,
)
from .data_places import _resolve_outline


def _say(result: dict, hint: str, variant: str = "", **facts) -> None:



    result.pop("variant", None)
    result.update(coded_fact(hint=hint, **({"variant": variant} if variant else {}), **facts))


def _say_unless_miss(empty: dict, hint: str, **facts) -> None:


    miss = _filter_miss_suggestion(empty)
    if miss:
        empty["suggestion"] = miss
        empty.pop("hint", None)
        empty.pop("variant", None)
    else:
        _say(empty, hint=hint, **facts)


def _say_named(empty: dict, asked: list, names: list, box, inside: bool = False) -> bool:







    named = _overture_divisions_named(box, names) if names and asked else None
    if named is None:
        return False
    empty["named_here"] = named[:6]
    if not named:
        empty["message"] = f"{empty.get('message') or ''} {_named_sentence(asked, names, [])}".strip()
        return False
    empty["message"] = _named_sentence(asked, names, named, inside)
    where = {"variant": "inside", "asked": " or ".join(asked)} if inside else {}
    if "locality" in asked:



        _say(empty, hint="overture_town_elsewhere", levels=", ".join(sorted({e["subtype"] for e in named})),
             name=str(named[0]["name"]), **where)
    else:
        _say(empty, hint="overture_subtype_named", subtype=named[0]["subtype"], name=str(named[0]["name"]), **where)
    return True


def _overture_clip(theme: str, box, args: dict, deadline: float | None = None, later: list | None = None) -> dict:







    west, south, east, north = box
    call = {"theme": theme, "mode": "clip",
            "bbox": {"south": south, "west": west, "north": north, "east": east}}
    for key in ("layer_name", "confirm_area_km2", "filter", "full_extent"):
        if args.get(key) is not None:
            call[key] = args[key]
    return _fetch_overture(call, deadline=deadline, later=later)

_LIFTED_CLOCK_SHARE = 0.8


def _lifted_deadline() -> float:






    budget = min(float(limits.current("OVERTURE_LIFTED_READ_SECONDS")),
                 limits.current("CALL_MAX_SECONDS_BACKGROUND") * _LIFTED_CLOCK_SHARE)
    return time.monotonic() + budget


def _extract_miss_reason(text: str) -> str:

    text = str(text or "").lower()





    absent = "404" in text or "no such file" in text
    return "absent" if absent else "unknown"


def _features_until_failure(layer, failures: list):


    features = iter(layer)
    while True:
        try:
            feature = next(features)
        except StopIteration:
            return
        except RuntimeError as exc:
            failures.append(str(exc))
            return
        yield feature




_OGR = None
_FAMILY_OF_FLAT: dict = {}
_MULTI_OF_FAMILY: dict = {}


def _ogr():
    global _OGR
    if _OGR is None:
        from osgeo import ogr

        _OGR = ogr
    return _OGR


def _lifted_family(geometry_type: int) -> str:
    if not _FAMILY_OF_FLAT:
        ogr = _ogr()
        _FAMILY_OF_FLAT.update({ogr.wkbPoint: "points", ogr.wkbMultiPoint: "points",
                                ogr.wkbLineString: "lines", ogr.wkbMultiLineString: "lines",
                                ogr.wkbPolygon: "polygons", ogr.wkbMultiPolygon: "polygons",
                                "flatten": ogr.GT_Flatten})
    return _FAMILY_OF_FLAT.get(_FAMILY_OF_FLAT["flatten"](geometry_type), "")





_SELECTED_WHOLE_THEMES = frozenset({"divisions", "boundaries"})


def _outline_test(outline: dict, cut: bool = False):

























    shape, exact = _outline_shape_with_exact(outline, simplify=not cut)
    if shape is None:
        return None
    prepared = _prepared(shape)
    tester = prepared if prepared is not None else shape
    min_x, max_x, min_y, max_y = shape.GetEnvelope()
    core = shape.PointOnSurface()
    core_xy = (core.GetX(), core.GetY()) if core is not None and not core.IsEmpty() else None
    inner: list = []

    def deep_inside(geometry, low_x: float, high_x: float, low_y: float, high_y: float) -> bool:








        if not inner:
            inner_shape = shape.Buffer(-_OUTLINE_PRECISION_DEG)
            if inner_shape is None or inner_shape.IsEmpty():
                inner.append((None, None, None))
            else:
                inner_prep = _prepared(inner_shape)
                inner.append((inner_shape, inner_prep if inner_prep is not None else inner_shape,
                              inner_shape.GetEnvelope()))
        inner_shape, inner_tester, inner_env = inner[0]
        if inner_shape is None:
            return False
        if high_x < inner_env[0] or low_x > inner_env[1] or high_y < inner_env[2] or low_y > inner_env[3]:
            return False
        if not inner_tester.Intersects(geometry):
            return False
        shrunk = geometry.Buffer(-_OUTLINE_PRECISION_DEG)
        return shrunk is not None and not shrunk.IsEmpty() and bool(inner_tester.Intersects(shrunk))

    def keep(geometry):
        low_x, high_x, low_y, high_y = geometry.GetEnvelope()
        if high_x < min_x or low_x > max_x or high_y < min_y or low_y > max_y:
            return None
        family = _lifted_family(geometry.GetGeometryType())
        if cut:
            return _cut(geometry, shape, family, prepared)
        if family == "polygons":
            if exact and prepared is not None:
                if not prepared.Intersects(geometry):
                    return None
                if prepared.Contains(geometry):
                    if not geometry.IsValid():
                        geometry = geometry.Buffer(0)
                        if geometry.IsEmpty():
                            return None
                    return geometry
            if not geometry.IsValid():
                geometry = geometry.Buffer(0)
            probe = geometry.PointOnSurface()
            if probe is not None and not probe.IsEmpty() and _outline_contains(probe.GetX(), probe.GetY(), outline):
                return geometry
            if (core_xy is not None and low_x <= core_xy[0] <= high_x and low_y <= core_xy[1] <= high_y
                    and geometry.Contains(core)):
                return geometry
            return geometry if deep_inside(geometry, low_x, high_x, low_y, high_y) else None
        if family == "lines":
            if prepared is not None:
                if prepared.Contains(geometry):
                    return geometry
                if not prepared.Intersects(geometry):
                    return None
                return None if geometry.Touches(shape) else geometry
            return geometry if geometry.Intersects(shape) and not geometry.Touches(shape) else None
        return geometry if tester.Intersects(geometry) else None




    keep.prepared = prepared if cut else None
    keep.shape = shape if cut else None
    keep.parts = [part for part in (_polys_bbox([(exterior, [])]) for exterior, _holes in outline.get("polys") or [])
                  if part]
    return keep


def _tile_meets(label: str, outline) -> bool:





    bounds = _tile_bounds(label)
    if bounds is None:
        return True
    ogr = _ogr()

    pad = 1e-7
    west, south, east, north = bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)):
        ring.AddPoint_2D(x, y)
    cell = ogr.Geometry(ogr.wkbPolygon)
    cell.AddGeometry(ring)
    return bool(outline.Intersects(cell))


def _filter_field_keys(wanted) -> set:

    if isinstance(wanted, list):
        keys: set = set()
        for one in wanted:
            keys.update(_filter_field_keys(one))
        return keys
    return {str(field) for field in (wanted or {})}


def _filter_can_match(wanted, fields: set) -> bool:




    if isinstance(wanted, list):
        return any(_filter_can_match(one, fields) for one in wanted)
    for field, value in (wanted or {}).items():
        values = value if isinstance(value, (list, tuple, set)) else [value]
        if str(field) not in fields and not any(str(one).lower() == "none" for one in values):
            return False
    return True


def _cut(geometry, shape, family: str, prepared=None):





    if not family:
        return None
    if family == "points":
        return geometry if (prepared or shape).Intersects(geometry) else None
    if family == "polygons" and not geometry.IsValid():
        geometry = geometry.Buffer(0)
    if prepared is not None:
        if prepared.Contains(geometry):
            return geometry
        if not prepared.Intersects(geometry):
            return None
    elif geometry.Within(shape):
        return geometry
    return _own_kind(geometry.Intersection(shape), family)


def _point_or_line_inside(shape, west, south, east, north) -> bool:





    kind = shape.get("type") if isinstance(shape, dict) else None
    coords = shape.get("coordinates") if kind in ("Point", "LineString") else None
    if not isinstance(coords, (list, tuple)):
        return False
    points = [coords] if kind == "Point" else coords
    if kind == "LineString" and len(points) < 2:
        return False
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            return False
        x, y = point[0], point[1]
        if not (isinstance(x, (int, float)) and isinstance(y, (int, float))
                and west < x < east and south < y < north):
            return False
    return True


def _own_kind(part, family: str):

    if part is None or part.IsEmpty():
        return None
    if _lifted_family(part.GetGeometryType()) == family:
        return part
    ogr = _ogr()


    pieces = ogr.Geometry(ogr.wkbGeometryCollection)
    stack = [part]
    while stack:
        piece = stack.pop()
        flat = ogr.GT_Flatten(piece.GetGeometryType())
        if flat in (ogr.wkbGeometryCollection, ogr.wkbMultiLineString, ogr.wkbMultiPolygon, ogr.wkbMultiPoint):
            stack.extend(piece.GetGeometryRef(i) for i in range(piece.GetGeometryCount()))
        elif _lifted_family(piece.GetGeometryType()) == family and not piece.IsEmpty():
            pieces.AddGeometry(piece)
    if pieces.IsEmpty():
        return None
    return ogr.ForceTo(pieces, _multi_kind(family))


def _multi_kind(family: str) -> int:
    if not _MULTI_OF_FAMILY:
        ogr = _ogr()
        _MULTI_OF_FAMILY.update({"points": ogr.wkbMultiPoint, "lines": ogr.wkbMultiLineString,
                                 "polygons": ogr.wkbMultiPolygon})
    return _MULTI_OF_FAMILY.get(family, _MULTI_OF_FAMILY["polygons"])


def _made_valid(geometry, family: str):


    if geometry.IsValid():
        return geometry
    try:
        made = geometry.MakeValid()
    except Exception:  # noqa: BLE001
        made = geometry.Buffer(0) if family == "polygons" else None
    return _own_kind(made, family) if made is not None else None


def _union_pieces(pieces: list):






    ogr = _ogr()

    families = {_lifted_family(piece.GetGeometryType()) for piece in pieces if piece is not None}
    if len(families) != 1 or "" in families or any(piece is None or piece.IsEmpty() for piece in pieces):
        return None
    family = families.pop()
    shapes = [_made_valid(piece, family) for piece in pieces]


    while len(shapes) > 1:
        if any(shape is None for shape in shapes):
            return None
        paired = [shapes[index].Union(shapes[index + 1]) for index in range(0, len(shapes) - 1, 2)]
        shapes = paired + shapes[len(paired) * 2:]
    merged = shapes[0]
    merged = _made_valid(merged, family) if merged is not None and not merged.IsEmpty() else None
    return ogr.ForceTo(merged, _multi_kind(family)) if merged is not None else None


def _osm_piece_key(get) -> tuple | None:

    osm_id = get("osm_id")
    return None if osm_id in (None, "") else (get("osm_type") or "", osm_id)


def _merge_pieces(features: list, stopped=None) -> list:







    from osgeo import ogr

    places: dict = {}
    for index, feature in enumerate(features):
        properties = feature.get("properties") if isinstance(feature, dict) else None
        key = _osm_piece_key(properties.get) if isinstance(properties, dict) else None
        if key is not None:
            places.setdefault(key, []).append(index)
    merged: dict = {}
    for number, indexes in enumerate(group for group in places.values() if len(group) > 1):
        if number % _CLIP_CHECK_EVERY == 0:
            _stop_if_cancelled(stopped)
        shapes = [features[index].get("geometry") for index in indexes]
        if not all(isinstance(shape, dict) for shape in shapes):
            continue
        union = _union_pieces([ogr.CreateGeometryFromJson(json.dumps(shape)) for shape in shapes])
        if union is None:
            continue
        merged.update(dict.fromkeys(indexes[1:]))
        merged[indexes[0]] = {**features[indexes[0]], "geometry": json.loads(union.ExportToJson())}
    if not merged:
        return features
    kept = []
    for index, feature in enumerate(features):
        if index not in merged:
            kept.append(feature)
        elif merged[index] is not None:
            kept.append(merged[index])
    return kept



_CLASS_COUNT_SHOWN = 12

_NAMES_SHOWN = 30




def _osm_class_fields(theme: str) -> tuple:


    routing = volume_guard._routing()
    if routing is None:
        return ()
    keys = {key for key, owner in routing.theme_keys.items() if owner == theme}
    keys |= {key for key, (_values, owner) in routing.value_themes.items() if owner == theme}
    published = routing.fields.get(theme) or frozenset()
    ordered = tuple(sorted(key for key in keys if not published or key in published))
    cover = geodata_rules.rule("overture_extract", "cover_key")
    return ordered + ((cover,) if cover in published and cover not in keys else ())


def _class_of(get, osm_fields: tuple, class_fields: tuple) -> str:

    if osm_fields:
        for field in osm_fields:
            value = get(field)
            if value not in (None, ""):
                return f"{field}={value}"
        return "untagged"
    values = [get(field) for field in class_fields]
    return "/".join(str(value) for value in values if value not in (None, "")) or "unclassified"


class _ClassCounter:


    def __init__(self, theme: str):
        self.theme = theme
        self.osm_fields = _osm_class_fields(theme) if theme in _osm_themes() else ()
        self.class_fields: tuple | None = None
        self.counts: dict = {}

    def _ensure_fields(self) -> None:
        if self.class_fields is None:
            self.class_fields = () if self.osm_fields else tuple(
                geodata_rules.rule("overture_extract", "class_fields"))

    def add(self, get, count: int = 1) -> None:
        self._ensure_fields()
        label = _class_of(get, self.osm_fields, self.class_fields)
        self.counts[label] = self.counts.get(label, 0) + count

    def bind_feature(self, field_index: dict):

        self._ensure_fields()
        counts = self.counts
        if self.osm_fields:
            osm_slots = tuple((field, field_index[field]) for field in self.osm_fields if field in field_index)
            if not osm_slots:
                def add_untagged(_feature) -> None:
                    counts["untagged"] = counts.get("untagged", 0) + 1
                return add_untagged

            def add_osm(feature) -> None:
                for field, idx in osm_slots:
                    value = feature.GetField(idx)
                    if value not in (None, ""):
                        label = f"{field}={value}"
                        counts[label] = counts.get(label, 0) + 1
                        return
                counts["untagged"] = counts.get("untagged", 0) + 1
            return add_osm

        class_slots = tuple(field_index[field] for field in self.class_fields if field in field_index)
        if not class_slots:
            def add_unclassified(_feature) -> None:
                counts["unclassified"] = counts.get("unclassified", 0) + 1
            return add_unclassified

        if len(class_slots) == 1:
            i0 = class_slots[0]

            def add_one(feature) -> None:
                v0 = feature.GetField(i0)
                label = "unclassified" if v0 in (None, "") else str(v0)
                counts[label] = counts.get(label, 0) + 1
            return add_one

        label_cache: dict = {}

        if len(class_slots) == 2:
            i0, i1 = class_slots

            def add_two(feature) -> None:
                raw = (feature.GetField(i0), feature.GetField(i1))
                label = label_cache.get(raw)
                if label is None:
                    parts = [str(v) for v in raw if v not in (None, "")]
                    label = "/".join(parts) if parts else "unclassified"
                    if len(label_cache) < 4096:
                        label_cache[raw] = label
                counts[label] = counts.get(label, 0) + 1
            return add_two

        if len(class_slots) == 3:
            i0, i1, i2 = class_slots

            def add_three(feature) -> None:
                raw = (feature.GetField(i0), feature.GetField(i1), feature.GetField(i2))
                label = label_cache.get(raw)
                if label is None:
                    parts = [str(v) for v in raw if v not in (None, "")]
                    label = "/".join(parts) if parts else "unclassified"
                    if len(label_cache) < 4096:
                        label_cache[raw] = label
                counts[label] = counts.get(label, 0) + 1
            return add_three

        def add_class(feature) -> None:
            raw = tuple(feature.GetField(idx) for idx in class_slots)
            label = label_cache.get(raw)
            if label is None:
                parts = [str(v) for v in raw if v not in (None, "")]
                label = "/".join(parts) if parts else "unclassified"
                if len(label_cache) < 4096:
                    label_cache[raw] = label
            counts[label] = counts.get(label, 0) + 1
        return add_class

    def result(self) -> dict:
        ranked = sorted(self.counts.items(), key=lambda pair: -pair[1])
        shown = dict(ranked[:_CLASS_COUNT_SHOWN])
        rest = sum(count for _label, count in ranked[_CLASS_COUNT_SHOWN:])
        if rest:
            shown["other"] = shown.get("other", 0) + rest
        return shown




_COVER_CHECK_EVERY = 5_000


def _polygon_cover(geometries, area_shape, stopped=None):







    from osgeo import ogr

    total = area_shape.GetArea() if area_shape is not None else 0.0
    if total <= 0:
        return None

    vectors = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("")

    polygons = vectors.CreateLayer("polygons", None, ogr.wkbMultiPolygon)
    polygons_defn = polygons.GetLayerDefn()
    count = 0
    for geometry in geometries:
        if geometry is None or _lifted_family(geometry.GetGeometryType()) != "polygons":
            continue
        feature = ogr.Feature(polygons_defn)
        feature.SetGeometry(geometry)
        polygons.CreateFeature(feature)
        count += 1
        if count % _COVER_CHECK_EVERY == 0:
            _stop_if_cancelled(stopped)
    if not count:
        return 0.0
    return _burned_share(polygons, area_shape, stopped)[0]


def _burned_share(polygons, area_shape, stopped=None) -> tuple:



    from osgeo import gdal, ogr

    vectors = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("")
    area = vectors.CreateLayer("area", None, ogr.wkbMultiPolygon)
    feature = ogr.Feature(area.GetLayerDefn())
    feature.SetGeometry(area_shape)
    area.CreateFeature(feature)
    min_x, max_x, min_y, max_y = area_shape.GetEnvelope()
    width, height = max(max_x - min_x, 1e-9), max(max_y - min_y, 1e-9)
    columns = max(1, round((geodata_rules.rule("overture_extract", "cover_cells") * width / height) ** 0.5))
    rows = max(1, round(geodata_rules.rule("overture_extract", "cover_cells") / columns))
    grid = gdal.GetDriverByName("MEM").Create("", columns, rows, 1, gdal.GDT_Byte)
    grid.SetGeoTransform((min_x, width / columns, 0.0, max_y, 0.0, -height / rows))
    _stop_if_cancelled(stopped)
    burnt = gdal.RasterizeLayer(grid, [1], polygons, burn_values=[1]) == gdal.CE_None
    gdal.RasterizeLayer(grid, [1], area, burn_values=[2], options=["MERGE_ALG=ADD"])
    counts = grid.GetRasterBand(1).GetHistogram(-0.5, 3.5, 4, include_out_of_range=0, approx_ok=0)
    inside = counts[2] + counts[3]
    return (round(counts[3] / inside, 3) if inside else None), inside, burnt




_WHOLE_POLYGON_TYPES = frozenset({"Polygon", "MultiPolygon"})


def _file_cover(source: str, count: int, area_shape, stopped):










    from osgeo import gdal

    path, _, table = source.partition("|layername=")
    dataset = layer = None
    try:
        dataset = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_READONLY)
        layer = dataset.GetLayerByName(table) if table else dataset.GetLayer(0)
        if layer is None or layer.GetFeatureCount() != count:
            return None
        share, cells, burnt = _burned_share(layer, area_shape, stopped)
        return (share,) if cells and burnt else None
    except InterruptedError:
        raise
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Polygon cover not read from {os.path.basename(path)}: {exc}")
        return None
    finally:
        layer = None
        if dataset is not None:
            close_dataset(dataset)


def _served_cover(features: list, outline, box, stopped, source: str = ""):






    from osgeo import ogr

    shapes = []
    whole = bool(source)
    for feature in features:
        shape = feature.get("geometry") if isinstance(feature, dict) else None
        if isinstance(shape, dict) and str(shape.get("type") or "").endswith("Polygon"):
            shapes.append(shape)
        whole = whole and isinstance(feature, dict) and (
            shape is None or (isinstance(shape, dict) and shape.get("type") in _WHOLE_POLYGON_TYPES))
    if not shapes:
        return None
    west, south, east, north = box
    area = _outline_shape(outline) if outline is not None else None
    if area is None:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)):
            ring.AddPoint_2D(x, y)
        area = ogr.Geometry(ogr.wkbPolygon)
        area.AddGeometry(ring)
    if area.GetArea() <= 0:
        return None
    if whole:
        burnt = _file_cover(source, len(features), area, stopped)
        if burnt is not None:
            return burnt[0]
    geometries = [ogr.CreateGeometryFromJson(json.dumps(shape)) for shape in shapes]
    return _polygon_cover(geometries, area, stopped)


def _cover_entry(share, area_label: str, theme: str) -> dict:
    percent = round(share * 100)
    return {"share": share, "of": area_label,
            "note": (f"{percent}% of {area_label} lies under a returned {theme} polygon; the other "
                     f"{100 - percent}% has none in the source."),
            **coded_fact(hint="overture_polygon_cover", percent=percent, uncovered=100 - percent,
                         area=area_label, theme=theme)}


def _tile_bounds(label: str):

    try:
        x, y = (int(part) for part in str(label).split("/"))
    except ValueError:
        return None
    side = 2 ** _tile_zoom()

    def latitude(row: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / side))))

    return (x / side * 360.0 - 180.0, latitude(y + 1), (x + 1) / side * 360.0 - 180.0, latitude(y))


def _strictly_inside(geometry, bounds) -> bool:

    try:
        min_x, max_x, min_y, max_y = geometry.GetEnvelope()
    except Exception:  # noqa: BLE001
        return False
    west, south, east, north = bounds
    margin = 1e-7
    return west + margin < min_x and max_x < east - margin and south + margin < min_y and max_y < north - margin




_WRITE_EVERY_S = 1.0

_C_ROWS_PER_COMMIT = 10_000



def _window_grid() -> int:
    return geodata_rules.rule("overture_extract", "window_grid")



def _windows(box, bounds, parts, prepared) -> list:












    from osgeo import ogr

    west, south, east, north = box
    if bounds is not None:
        west, south = max(west, bounds[0]), max(south, bounds[1])
        east, north = min(east, bounds[2]), min(north, bounds[3])
        if east <= west or north <= south:
            return []
    if prepared is None or not parts:
        return [(west, south, east, north, None)]
    rects = []
    for left, low, right, high in parts:
        rect = [max(west, left), max(south, low), min(east, right), min(north, high)]
        if rect[0] <= rect[2] and rect[1] <= rect[3]:
            rects.append(rect)
    merged = True
    while merged:
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    rects[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del rects[j]
                    merged = True
                    break
            if merged:
                break
    if len(rects) > geodata_rules.rule("overture_extract", "max_windows"):

        rects = [[min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects),
                  max(r[3] for r in rects)]]
    grid = _window_grid()
    windows = []
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for _ in range(5):
        ring.AddPoint_2D(0.0, 0.0)
    cell = ogr.Geometry(ogr.wkbPolygon)
    cell.AddGeometryDirectly(ring)
    ring_ref = cell.GetGeometryRef(0)
    contains = prepared.Contains
    intersects = prepared.Intersects
    for left, low, right, high in rects:
        width, height = (right - left) / grid, (high - low) / grid
        cells = [[False] * grid for _ in range(grid)]
        if width > 0 and height > 0:
            xs = [left + column * width for column in range(grid)]
            x_ends = [x + width for x in xs]
            ys = [low + row * height for row in range(grid)]
            y_ends = [y + height for y in ys]

            def fill(r0: int, r1: int, c0: int, c1: int,
                     cells=cells, xs=xs, x_ends=x_ends, ys=ys, y_ends=y_ends) -> None:
                x0, x1 = xs[c0], x_ends[c1 - 1]
                y0, y1 = ys[r0], y_ends[r1 - 1]
                ring_ref.SetPoint_2D(0, x0, y0)
                ring_ref.SetPoint_2D(1, x1, y0)
                ring_ref.SetPoint_2D(2, x1, y1)
                ring_ref.SetPoint_2D(3, x0, y1)
                ring_ref.SetPoint_2D(4, x0, y0)
                if contains(cell):
                    span = [True] * (c1 - c0)
                    for row in range(r0, r1):
                        cells[row][c0:c1] = span
                    return
                if (r1 - r0 == 1 and c1 - c0 == 1) or not intersects(cell):
                    return
                rm = (r0 + r1) >> 1
                cm = (c0 + c1) >> 1
                if r1 - r0 > 1 and c1 - c0 > 1:
                    fill(r0, rm, c0, cm)
                    fill(r0, rm, cm, c1)
                    fill(rm, r1, c0, cm)
                    fill(rm, r1, cm, c1)
                elif r1 - r0 > 1:
                    fill(r0, rm, c0, c1)
                    fill(rm, r1, c0, c1)
                else:
                    fill(r0, r1, c0, cm)
                    fill(r0, r1, cm, c1)

            fill(0, grid, 0, grid)
        windows.append((left, low, right, high, cells))
    return windows


def _within(envelope, window) -> bool:

    min_x, max_x, min_y, max_y = envelope
    west, south, east, north = window[:4]
    return west < min_x and max_x < east and south < min_y and max_y < north


def _whole(envelope, window) -> bool:

    west, south, east, north, cells = window
    if not cells:
        return False
    grid = len(cells)
    min_x, max_x, min_y, max_y = envelope
    scale_x = grid / (east - west)
    scale_y = grid / (north - south)
    column = int((min_x - west) * scale_x)
    row = int((min_y - south) * scale_y)
    if column != int((max_x - west) * scale_x):
        return False
    if row != int((max_y - south) * scale_y):
        return False
    return 0 <= row < grid and 0 <= column < grid and cells[row][column]


def _window_features(layer, windows: list, failures: list):

    for index, (west, south, east, north, _inside) in enumerate(windows):
        layer.SetSpatialFilterRect(west, south, east, north)
        for feature in _features_until_failure(layer, failures):
            yield index, feature
        if failures:
            return


class _ExtractRead:










    def __init__(self, *, theme, name, path, directory, box, sources, where, code_where, in_python, wanted,
                 inside, dedupe):
        self.theme, self.name, self.path, self.directory = theme, name, path, directory
        self.box, self.sources = box, list(sources)
        self.where, self.code_where, self.in_python, self.wanted = where, code_where, in_python, wanted
        self.inside, self.dedupe = inside, dedupe
        self.queue = list(sources)
        self.seen: set = set()
        self.pending: dict = {}
        self.retried: set = set()
        self.no_twin: set = set()
        self.skip: dict = {}
        self.missing: list = []
        self.finished: list = []
        self.counts = dict.fromkeys(_LIFTED_FAMILIES, 0)
        self.outside = 0





        self.edge: dict = {}
        self.left_out: dict = {}
        self.classes = _ClassCounter(theme)
        self.tables: dict = {}
        self.layer_ids: dict = {}
        self.made: dict = {}

        self.share, self.reading = 0.0, False

        self.merging = None

    def read(self, target, deadline: float, cancelled=None, room=None) -> str:

        from osgeo import gdal, ogr, osr

        wgs84 = osr_wgs84(osr)
        kinds = {"points": ogr.wkbMultiPoint, "lines": ogr.wkbMultiLineString, "polygons": ogr.wkbMultiPolygon}
        outputs = {family: target.GetLayerByName(table) for family, table in self.tables.items()}
        stopped = ""
        while self.queue:
            label, url = self.queue.pop(0)
            self.share, self.reading = 0.0, True
            if cancelled is not None and cancelled():
                self.queue.insert(0, (label, url))
                return "cancelled"
            if time.monotonic() > deadline:
                self.queue.insert(0, (label, url))
                return "clock"
            if room is not None and not room():
                self.queue.insert(0, (label, url))
                return self._merge(target, cancelled) or "disk"
            gdal.ErrorReset()
            local = ""
            source = None
            twin = self._twin(label)
            if twin:
                try:


                    source = gdal.OpenEx(f"/vsicurl/{twin}", gdal.OF_VECTOR | gdal.OF_READONLY)
                except RuntimeError:
                    source = None
                if source is None:


                    self.no_twin.add(label)
                    gdal.ErrorReset()
            if source is None:
                try:
                    source = gdal.OpenEx(f"/vsicurl/{url}", gdal.OF_VECTOR | gdal.OF_READONLY)
                    message = "" if source is not None else gdal.GetLastErrorMsg()
                except RuntimeError as exc:
                    source, message = None, str(exc)
            if source is None:



                reason = _extract_miss_reason(message) if message else "absent"
                if reason != "absent":
                    source, local, message = self._downloaded(label, url, deadline, cancelled, message)

                    reason = _extract_miss_reason(message)
                if source is None:
                    self.missing.append({"tile": label, "reason": reason, "detail": str(message)[:200]})
                    continue
            layer_in = source.GetLayer(0)



            in_file = max(layer_in.GetFeatureCount(0), 0)
            bounds = _tile_bounds(label)
            windows = _windows(self.box, bounds, getattr(self.inside, "parts", None),
                               getattr(self.inside, "prepared", None))
            if not windows:

                source = None
                if local:
                    remove_quietly(local)
                self.pending.pop(label, None)
                self.skip.pop(label, None)
                self.finished.append(label)
                continue
            clause = " AND ".join(part for part in (self.where, self.code_where) if part)
            applied = clause
            if clause:
                try:



                    unusable = layer_in.SetAttributeFilter(clause) not in (0, None)
                except RuntimeError:
                    unusable = True
                if unusable:
                    layer_in.SetAttributeFilter(self.code_where or None)
                    self.in_python = self.in_python or self.wanted
                    applied = self.code_where
            definition = layer_in.GetLayerDefn()
            field_names = [definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())]
            field_set = set(field_names)

            field_index = {name: index for index, name in enumerate(field_names)}
            id_index = field_index.get("id")
            if self.in_python is not None and not _filter_can_match(self.in_python, field_set):



                source = None
                if local:
                    remove_quietly(local)
                self.pending.pop(label, None)
                self.skip.pop(label, None)
                self.finished.append(label)
                continue
            filter_slots = (tuple((name, field_index[name]) for name in _filter_field_keys(self.in_python)
                                  if name in field_index)
                            if self.in_python is not None else ())


            fields_ready: set = set()
            failed: list = []




            file_ids = self.pending.setdefault(label, set())
            skip = self.skip.get(label, 0)

            read_outside = 0


            crossing: set = set()
            windowed = len(windows) > 1 or windows[0][4] is not None
            areas = [(window[2] - window[0]) * (window[3] - window[1]) for window in windows]
            area_prefix = [0.0]
            for area in areas:
                area_prefix.append(area_prefix[-1] + area)
            total_area = area_prefix[-1] or 1.0
            osm_id_idx = field_index.get("osm_id")
            osm_type_idx = field_index.get("osm_type")
            check_osm_piece = not self.dedupe and osm_id_idx is not None
            track_left_out = self.theme in _SELECTED_WHOLE_THEMES
            dedupe_id = self.dedupe and id_index is not None
            add_class = self.classes.bind_feature(field_index)
            family_writers: dict = {}

            batch: list = []

            def write(batch=batch, fields_ready=fields_ready, field_names=field_names, definition=definition,
                      family_writers=family_writers):









                if not batch:
                    return
                target.StartTransaction()
                for family, row, shape, piece in batch:
                    writer = family_writers.get(family)
                    if writer is None:
                        out = outputs.get(family)
                        if out is None:
                            table = f"{file_stem(self.name, 'extract')}_{family}"
                            out = target.CreateLayer(table, wgs84, kinds[family], options=["SPATIAL_INDEX=YES"])
                            outputs[family] = out
                            self.tables[family] = table
                        if family not in fields_ready:
                            defn = out.GetLayerDefn()
                            known = {defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())}
                            for i, field_name in enumerate(field_names):
                                if field_name not in known:
                                    out.CreateField(definition.GetFieldDefn(i))
                            fields_ready.add(family)
                        defn = out.GetLayerDefn()
                        field_map = [defn.GetFieldIndex(name) for name in field_names]
                        reused = ogr.Feature(defn)
                        writer = (out, kinds[family], field_map, reused, getattr(reused, "SetFromWithMap", None))
                        family_writers[family] = writer
                    out, target_kind, field_map, written, set_from_map = writer
                    written.SetFID(-1)
                    if set_from_map is not None:
                        set_from_map(row, 1, field_map)
                    else:
                        written.SetFrom(row, 1)
                    if shape.GetGeometryType() == target_kind:
                        written.SetGeometry(shape)
                    else:
                        written.SetGeometryDirectly(ogr.ForceTo(shape.Clone(), target_kind))
                    out.CreateFeature(written)
                    if piece is not None:
                        self.edge.setdefault((family, *piece), []).append(written.GetFID())
                target.CommitTransaction()
                batch.clear()

            gdal.ErrorReset()
            written_at = time.monotonic()
            features = _window_features(layer_in, windows, failed)
            if self._reads_in_c(windows, bounds, skip, source):
                features = ()
                stopped, read_outside = self._read_in_c(source, layer_in, windows[0], bounds, applied, in_file,
                                                        deadline, cancelled, failed, file_ids, target, outputs)
            for number, (window, feature) in enumerate(features, start=1):
                if number % _LIFTED_CHECK_EVERY == 0 or (
                        number & 255 == 0 and time.monotonic() - written_at > _WRITE_EVERY_S):
                    position = min(feature.GetFID() / in_file, 1.0) if in_file else 0.0
                    self.share = (area_prefix[window] + areas[window] * position) / total_area
                    write()
                    written_at = time.monotonic()
                    if cancelled is not None and cancelled():
                        stopped = "cancelled"
                    elif written_at > deadline:
                        stopped = "clock"
                    if stopped:


                        self.skip[label] = number - 1
                        break
                geometry = feature.GetGeometryRef()
                if geometry is None:
                    continue
                whole = False
                if windowed:
                    envelope = geometry.GetEnvelope()
                    if _within(envelope, windows[window]):
                        whole = _whole(envelope, windows[window])
                    else:
                        fid = feature.GetFID()
                        if fid in crossing:
                            continue
                        crossing.add(fid)
                if number <= skip:
                    continue
                family = _lifted_family(geometry.GetGeometryType())
                if not family:
                    continue
                if self.in_python is not None and not _overture_matches(
                        {"properties": {name: feature.GetField(idx) for name, idx in filter_slots}},
                        self.in_python):
                    continue

                piece = None
                if check_osm_piece and (bounds is None or not _strictly_inside(geometry, bounds)):
                    osm_id = feature.GetField(osm_id_idx)
                    if osm_id not in (None, ""):
                        osm_type = feature.GetField(osm_type_idx) if osm_type_idx is not None else ""
                        piece = (osm_type or "", osm_id)
                if self.inside is not None:

                    kept = geometry if whole else self.inside(geometry)
                    if kept is None:
                        self.outside += 1
                        read_outside += 1
                        if piece is not None and track_left_out:
                            self.left_out.setdefault(piece, []).append(bytes(geometry.ExportToWkb()))
                        continue
                    geometry = kept
                if dedupe_id:
                    identity = feature.GetField(id_index)
                    if identity:
                        if identity in self.seen or identity in file_ids:
                            continue
                        file_ids.add(identity)
                        if bounds is None or not _strictly_inside(geometry, bounds):
                            self.seen.add(identity)
                batch.append((family, feature, geometry, piece))
                self.counts[family] += 1
                add_class(feature)
            if not failed and not stopped and gdal.GetLastErrorType() >= gdal.CE_Failure:


                failed.append(gdal.GetLastErrorMsg() or "the read ended on an error")
            write()
            family_writers.clear()
            self.reading = False
            source = None
            if local:
                remove_quietly(local)
            if stopped:
                self.queue.insert(0, (label, url))
                return stopped
            if failed:







                if self.dedupe and label not in self.retried and time.monotonic() < deadline:
                    self.retried.add(label)

                    self.outside -= read_outside
                    clear = getattr(gdal, "VSICurlPartialClearCache", None)
                    if clear is not None:
                        clear(f"/vsicurl/{url}")
                    self.queue.append((label, url))
                    continue
                self.pending.pop(label, None)
                self.missing.append({"tile": label, "reason": _extract_miss_reason(failed[0])})
                continue
            self.pending.pop(label, None)
            self.skip.pop(label, None)
            self.finished.append(label)
        return self._merge(target, cancelled)

    def _twin(self, label: str) -> str:

        if label in self.no_twin:
            return ""
        try:
            x, y = (int(part) for part in str(label).split("/"))
        except ValueError:
            return ""
        return _overture_twin_url(self.theme, x, y)

    def _reads_in_c(self, windows: list, bounds, skip: int, source=None) -> bool:


        from osgeo import gdal

        window = windows[0] if len(windows) == 1 else None
        if source is not None and not isinstance(source, gdal.Dataset):
            return False
        return (self.dedupe and bounds is not None and window is not None and self.in_python is None
                and not skip and (self.inside is None or window[4] is not None))

    def _read_in_c(self, source, layer_in, window, bounds, where: str, in_file: int, deadline: float, cancelled,
                   failed: list, file_ids: set, target, outputs: dict) -> tuple:









        from osgeo import gdal, ogr

        stage_name = "stage"
        stage_path = os.path.join(self.directory, f"stage_{len(self.finished)}.gpkg")
        west, south, east, north, cells = window
        stopped = []
        calls = [0]
        expected = max(in_file, 1)

        def progress(_share, _message, _data):
            calls[0] += 1
            if calls[0] % _LIFTED_CHECK_EVERY:
                return 1
            self.share = min(calls[0] / expected, 0.99)
            if cancelled is not None and cancelled():
                stopped.append("cancelled")
            elif time.monotonic() > deadline:
                stopped.append("clock")
            return 0 if stopped else 1

        try:
            stage = gdal.VectorTranslate(stage_path, source, options=gdal.VectorTranslateOptions(
                format="GPKG", layers=[layer_in.GetName()], layerName=stage_name, where=where or None,
                spatFilter=[west, south, east, north], callback=progress,
                layerCreationOptions=["SPATIAL_INDEX=NO"]))
        except RuntimeError as exc:
            stage = None
            if not stopped:
                failed.append(str(exc))
        if stage is None or stopped:
            stage = None
            remove_quietly(stage_path)
            return (stopped[0] if stopped else ""), 0
        try:
            layer = stage.GetLayerByName(stage_name)
            geometry_column = layer.GetGeometryColumn() or "geom"
            stage.ExecuteSQL(f'DELETE FROM "{stage_name}" WHERE "{geometry_column}" IS NULL')  # nosec B608
            grid = _window_grid()
            whole = [row * grid + column for row, line in enumerate(cells or []) for column, held in enumerate(line)
                     if held]


            minx, maxx, miny, maxy = (f'ST_{edge}("{geometry_column}")' for edge in ("MinX", "MaxX", "MinY", "MaxY"))
            margin = 1e-7
            near_edge = (f"NOT ({minx} > {bounds[0] + margin!r} AND {maxx} < {bounds[2] - margin!r} AND "
                         f"{miny} > {bounds[1] + margin!r} AND {maxy} < {bounds[3] - margin!r})")
            if self.inside is not None:
                column = f"CAST(({minx} - {west!r}) / {east - west!r} * {grid} AS INTEGER)"
                row = f"CAST(({miny} - {south!r}) / {north - south!r} * {grid} AS INTEGER)"
                held = (f"({minx} > {west!r} AND {maxx} < {east!r} AND {miny} > {south!r} AND {maxy} < {north!r} AND "
                        f"{column} = CAST(({maxx} - {west!r}) / {east - west!r} * {grid} AS INTEGER) AND "
                        f"{row} = CAST(({maxy} - {south!r}) / {north - south!r} * {grid} AS INTEGER) AND "
                        f"({row} * {grid} + {column}) IN ({', '.join(map(str, whole)) or '-1'}))")
                near_edge = f"NOT {held} OR {near_edge}"
            definition = layer.GetLayerDefn()
            has_id = definition.GetFieldIndex("id") >= 0
            fid_column = layer.GetFIDColumn() or "fid"
            columns = ", ".join(f'"{name}"' for name in (fid_column, "id" if has_id else "", geometry_column) if name)
            found = stage.ExecuteSQL(f'SELECT {columns} FROM "{stage_name}" WHERE {near_edge} ORDER BY "{fid_column}"')  # nosec B608
            id_slot = found.GetLayerDefn().GetFieldIndex("id") if has_id else -1
            outside = 0
            dropped = []
            reshaped = []

            for feature in found:
                geometry = feature.GetGeometryRef()
                family = _lifted_family(geometry.GetGeometryType()) if geometry is not None else ""
                if not family:
                    continue
                fid = feature.GetFID()
                if self.inside is not None:
                    envelope = geometry.GetEnvelope()
                    if not (_within(envelope, window) and _whole(envelope, window)):
                        kept = self.inside(geometry)
                        if kept is None:
                            outside += 1
                            dropped.append(fid)
                            continue
                        if kept is not geometry:
                            geometry = ogr.ForceTo(kept.Clone(), _multi_kind(family))
                            reshaped.append((fid, geometry))
                identity = feature.GetField(id_slot) if id_slot >= 0 else None
                if identity:
                    if identity in self.seen or identity in file_ids:
                        dropped.append(fid)
                        if reshaped and reshaped[-1][0] == fid:
                            reshaped.pop()
                        continue
                    file_ids.add(identity)
                    if not _strictly_inside(geometry, bounds):
                        self.seen.add(identity)
            stage.ReleaseResultSet(found)
            stage.StartTransaction()
            if dropped:

                for offset in range(0, len(dropped), 500):
                    chunk = ",".join(str(int(fid)) for fid in dropped[offset:offset + 500])
                    stage.ExecuteSQL(f'DELETE FROM "{stage_name}" WHERE "{fid_column}" IN ({chunk})')  # nosec B608
            for fid, geometry in reshaped:
                feature = layer.GetFeature(fid)
                feature.SetGeometry(geometry)
                layer.SetFeature(feature)
            stage.CommitTransaction()
            names = {definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())}
            if self.classes.class_fields is None:
                self.classes.class_fields = tuple(geodata_rules.rule("overture_extract", "class_fields"))
            asked = [field for field in self.classes.class_fields if field in names]
            quoted = ", ".join(f'"{field}"' for field in asked)


            for family, kind in (("points", "POINT"), ("lines", "LINESTRING"), ("polygons", "POLYGON")):
                of_family = f"ST_GeometryType(\"{geometry_column}\") IN ('{kind}', 'MULTI{kind}')"
                counted = stage.ExecuteSQL(f'SELECT {quoted + ", " if quoted else ""}COUNT(*) FROM "{stage_name}" '  # nosec B608
                                           f"WHERE {of_family}" + (f" GROUP BY {quoted}" if quoted else ""))
                kept_total = 0
                for one in counted:
                    values = {field: one.GetField(index) for index, field in enumerate(asked)}
                    count = one.GetField(len(asked))
                    kept_total += count
                    if count:
                        self.classes.add(values.get, count)
                stage.ReleaseResultSet(counted)
                if not kept_total:
                    continue
                self.counts[family] += kept_total
                table = f"{file_stem(self.name, 'extract')}_{family}"


                gdal.VectorTranslate(target, stage, options=gdal.VectorTranslateOptions(
                    accessMode="append", addFields=True, layerName=table, geometryType=f"MULTI{kind}",
                    SQLStatement=f'SELECT * FROM "{stage_name}" WHERE {of_family}',  # nosec B608
                    transactionSize=_C_ROWS_PER_COMMIT, layerCreationOptions=["SPATIAL_INDEX=YES"]))
                outputs[family] = target.GetLayerByName(table)
                self.tables[family] = table
            self.outside += outside


            gdal.ErrorReset()
        finally:
            stage = None
            remove_quietly(stage_path)
        return "", outside

    def _merge(self, target, cancelled=None) -> str:







        from osgeo import ogr

        groups = [(key, fids) for key, fids in self.edge.items() if len(fids) > 1 or key[1:] in self.left_out]
        if not groups:
            return ""
        stopped = ""
        target.StartTransaction()
        try:
            for number, (key, fids) in enumerate(groups):
                self.merging = (number, len(groups))
                if number % _LIFTED_CHECK_EVERY == 0 and cancelled is not None and cancelled():
                    stopped = "cancelled"
                    break
                family = key[0]
                out = target.GetLayerByName(self.tables[family])
                rows = [out.GetFeature(fid) for fid in fids]
                if any(row is None or row.GetGeometryRef() is None for row in rows):
                    continue
                left = [ogr.CreateGeometryFromWkb(wkb) for wkb in self.left_out.get(key[1:], ())]
                left = [shape for shape in left
                        if shape is not None and _lifted_family(shape.GetGeometryType()) == family]
                union = _union_pieces([row.GetGeometryRef() for row in rows] + left)
                if union is None:
                    continue
                first = rows[0]
                first.SetGeometry(union)
                out.SetFeature(first)
                for fid in fids[1:]:
                    out.DeleteFeature(fid)
                self.edge[key] = fids[:1]
                self.counts[family] -= len(fids) - 1
                names = {first.GetFieldDefnRef(i).GetName() for i in range(first.GetFieldCount())}
                self.classes.add(lambda field, row=first, names=names: row.GetField(field) if field in names else None,
                                 1 - len(fids))
                if left:
                    self.outside -= len(left)
                    self.left_out.pop(key[1:], None)
        finally:
            self.merging = None
            target.CommitTransaction()
        return stopped

    def _downloaded(self, label: str, url: str, deadline: float, cancelled, why: str):











        import time
        import urllib.request

        from osgeo import gdal

        left = deadline - time.monotonic()
        if left <= 1:
            return None, "", why
        path = os.path.join(self.directory, f"{file_stem(self.theme + '_' + label, 'extract')}.fgb")
        try:
            net.fetch_to_file(urllib.request.Request(url), path,
                              timeout=_VSICURL_TIMEOUT_S, max_bytes=limits.current("MAX_STREAM_BYTES"),
                              total_timeout=left, cancel=cancelled)
            source = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_READONLY)
        except Exception as exc:  # noqa: BLE001
            remove_quietly(path)
            return None, "", f"{why}; downloaded: {exc}"
        if source is None:
            remove_quietly(path)
            return None, "", why
        return source, path, why

    def unread(self) -> list:

        absent = {entry["tile"] for entry in self.missing if entry["reason"] == "absent"}
        return [label for label, _url in self.sources if label not in self.finished and label not in absent]

    def refused(self) -> list:
        return [entry["tile"] for entry in self.missing if entry["reason"] != "absent"]

    def add_layers(self) -> list:

        several = len(self.tables) > 1
        added = []
        if not background.still_awaited():
            return added
        for family in _LIFTED_FAMILIES:
            if family not in self.tables or family in self.layer_ids:
                continue
            shown = f"{self.name} {family}" if several else self.name
            layer = QgsVectorLayer(f"{self.path}|layername={self.tables[family]}", shown, "ogr")
            if not layer.isValid():
                continue
            QgsProject.instance().addMapLayer(layer)
            self.layer_ids[family] = layer.id()
            added.append({"layer_name": layer.name(), "layer_id": layer.id(), "feature_count": self.counts[family],
                          "geometry": family, "licence": _overture_licence(self.theme),
                          "attribution": _overture_attribution(self.theme)})
        return added


def _overture_extract(theme: str, box, wanted, outline, args: dict, forced_clip: bool = False,
                      deadline: float | None = None, later: list | None = None) -> dict:











    import time

    from osgeo import gdal, ogr

    started = time.monotonic()
    if deadline is None:
        deadline = _lifted_deadline()
    west, south, east, north = box
    name = _overture_layer_name(theme, args)
    filters = dict(wanted) if isinstance(wanted, dict) else {}
    if theme == "divisions":
        subtypes, refusal = _divisions_subtypes_asked(wanted)
        if refusal:
            return refusal
        filters.pop("subtype", None)
        sources = [(subtype, f"{_tiles_base('divisions')}/divisions/{subtype}.fgb") for subtype in subtypes]
    else:
        sources = [(f"{x}/{y}", _overture_tile_url(theme, x, y))
                   for x, y in _present_tiles(theme, _overture_tiles(box))]
    for _label, url in sources[:1]:
        net.check_url(url)
    _tune_gdal_for_range_reads()
    gdal.UseExceptions()
    where = _subset_string(filters, set(filters)) if filters else ""
    in_python = wanted if isinstance(wanted, list) or (filters and not where) else None
    division = (outline or {}).get("division") or {}
    code_field = {"country": "country", "region": "region"}.get(str(division.get("subtype") or ""))
    code_where = ""
    if theme == "divisions" and code_field and division.get(code_field):
        code_where = f'"{code_field}" = ' + "'" + str(division[code_field]).replace("'", "''") + "'"
    inside = (_outline_test(outline, cut=theme not in _SELECTED_WHOLE_THEMES)
              if outline is not None and not code_where else None)




    cut_shape = getattr(inside, "prepared", None) or getattr(inside, "shape", None)
    if cut_shape is not None and theme in _osm_themes():
        sources = [(label, url) for label, url in sources if _tile_meets(label, cut_shape)]
    from ..core import security
    directory = create_managed_temp_dir("lifted")
    path = os.path.join(directory, f"{file_stem(name, 'extract')}.gpkg")
    if not security.fits_path(path, len("-journal")):
        path = os.path.join(directory, "extract.gpkg")
    reader = _ExtractRead(theme=theme, name=name, path=path, directory=directory, box=box, sources=sources,
                          where=where, code_where=code_where, in_python=in_python, wanted=wanted,
                          inside=inside, dedupe=theme not in _osm_themes())
    driver = ogr.GetDriverByName("GPKG")
    target = driver.CreateDataSource(path) if driver is not None else None
    if target is None:
        remove_tree(directory)
        return tool_error(f"Could not create GeoPackage at {path}.", "EXECUTION_FAILED")
    completed = False
    try:
        stopped = reader.read(target, deadline, net.current_cancel_check())
        completed = True
    finally:
        close_dataset(target)
        target = None
        if not completed:

            remove_tree(directory)
    if stopped == "cancelled":


        remove_tree(directory)
        return tool_error("The load was stopped before it finished.", "CANCELLED")


    continuing = stopped == "clock" and bool(reader.queue) and later is not None
    total = sum(reader.counts.values())
    size = os.path.getsize(path) if os.path.exists(path) else 0
    wall = time.monotonic() - started
    area = round(_bbox_km2(south, west, north, east), 1)
    read = len(reader.finished)
    refused = reader.refused()
    unread = reader.unread()
    shown = ", ".join(unread[:8]) + (f" and {len(unread) - 8} more" if len(unread) > 8 else "")
    if continuing:
        later.append(reader)
    if not total and unread and not continuing:
        remove_tree(directory)
        why = " and ".join(part for part in (
            f"{len(refused)} could not be read" if refused else "",
            "the read reached its time limit" if stopped == "clock" else "") if part)
        return tool_error(
            f"No {theme} came back from the {read} of {len(sources)} published files read, but "
            f"{why}, leaving {len(unread)} unread ({shown}): this does not show that the area has none.",
            "TIMEOUT" if stopped == "clock" and not refused else "EXECUTION_FAILED",
            hint="overture_files_unread", theme=theme, box_km2=area, lifted=True, files_read=read,
            files_total=len(sources), unread_files=unread, missing_tiles=reader.missing,
            coverage="partial" if read else "none")
    if not total and not continuing:
        empty = {"feature_count": 0, "theme": theme, "box_km2": area, "lifted": True, "files_read": read,
                 "missing_tiles": reader.missing,
                 "message": (f"{_overture_source(theme)} has no {theme} in the area the user asked for"
                             + (" that match the filter" if wanted else "") + "."),
                 **coded_fact(hint="overture_empty_area", theme=theme, filtered=bool(wanted))}
        flat = wanted if isinstance(wanted, dict) else {k: v for one in wanted or [] for k, v in one.items()}
        flat = {key: value for key, value in flat.items() if not (theme == "divisions" and key == "subtype")}
        if flat and sources:



            sample = _tile_sample(sources[0][1], box)
            if sample and not any(_overture_matches(feature, flat) for feature in sample):
                empty.update(_overture_filter_miss(sample, flat))
                _say_unless_miss(empty, hint="overture_empty_area", theme=theme, filtered=True)
        remove_tree(directory)
        return empty
    added = run_on_main_thread(reader.add_layers, timeout=_VSICURL_TIMEOUT_S) if total else []
    if total and not added:
        return {**tool_error(f"QGIS could not read the GeoPackage written for {name}."), "path": path}
    made = {"theme": theme, "mode": "clip", "lifted": True, "crs": "EPSG:4326", "box_km2": area,
            "feature_count": total, "size_bytes": size, "size": _human_bytes(size), "files_read": read,
            "wall_s": round(wall, 1), "path": path, "truncated": stopped == "clock" and not continuing,
            "licence": _overture_licence(theme), "attribution": _overture_attribution(theme),
            "by_class": reader.classes.result()}
    if len(added) > 1:
        made["layers"] = added
    elif added:
        made.update(added[0])
    if reader.missing:
        made["missing_tiles"] = reader.missing
    if unread and not continuing:
        made["unread_files"] = unread
        made["coverage"] = "partial"
    if outline is not None:
        made["clipped_to"] = outline["label"]
        made["outline_source"] = outline["outline_source"]
        made["cut_at_outline"] = inside is not None and theme not in _SELECTED_WHOLE_THEMES
        if inside is not None:
            made["dropped_outside"] = reader.outside
    made["_note"] = (f"Loaded in full, as the user asked: {total:,} features, {_human_bytes(size)} on disk in a "
                     f"GeoPackage, read from the published files in {wall:.0f} s.")
    _say(made, hint="overture_loaded_full", features=total, size=_human_bytes(size), seconds=round(wall))
    if continuing:
        made.pop("hint", None)
        made["files_left"] = len(reader.queue)
        made["_note"] = (f"{total:,} features from {read} of {len(sources)} published files are on the map; the "
                         f"other {len(reader.queue)} are being read in the background into the same GeoPackage, "
                         "and the layers are refreshed when it completes.")
    elif stopped == "clock":
        made["_note"] += (f" The read stopped at the time limit after {read} of {len(sources)} files, so part of "
                          f"the area is missing ({shown}).")
        _say(made, hint="overture_loaded_full", variant="clock", features=total, size=_human_bytes(size),
             seconds=round(wall), files_read=read, files_total=len(sources))
    elif refused:
        made["_note"] += (f" {len(refused)} of the {len(sources)} files could not be read ({shown}), so part of "
                          "the area is missing from the map, not empty.")
    elif forced_clip:
        made["_note"] += " The published tiles were read into one file rather than opened as many layers."
    reader.made = made
    return made




_CONTINUE_KEEP_FREE_BYTES = 1024 * 1024 * 1024
_CONTINUE_POLL_S = 5.0
_CONTINUE_POLL_TIMEOUT_S = 1800.0


def _tr(text: str) -> str:
    from qgis.PyQt.QtCore import QCoreApplication

    return QCoreApplication.translate("OvertureExtract", text)


class ExtractContinuation(QgsTask):











    def __init__(self, readers: list, label: str):

        super().__init__(label, enum_member(QgsTask, "Flag", "CanCancel"))
        self.readers = readers
        self.entry: dict | None = None
        self.stopped = ""
        self.error = ""
        self.run_token = layer_order.current_run()
        self.files = sum(len(reader.queue) for reader in readers)
        self.started = 0.0
        self.written_before = 0

    def _pace(self, share: float) -> None:

        import time

        entry = self.entry
        elapsed = time.monotonic() - self.started
        if entry is None or elapsed <= 0:
            return
        written = sum(sum(reader.counts.values()) for reader in self.readers) - self.written_before
        pace = {"features_written": written + self.written_before, "features_per_s": round(written / elapsed)}
        if share >= 0.02:
            pace["eta_s"] = round(elapsed * (1.0 - share) / share)
        entry.update(pace)

    def _room(self, path: str):
        import shutil

        def enough() -> bool:
            try:
                return shutil.disk_usage(os.path.dirname(path) or ".").free > _CONTINUE_KEEP_FREE_BYTES
            except OSError:
                return True
        return enough

    def run(self) -> bool:
        import math
        import time

        from osgeo import gdal, ogr

        self.started = time.monotonic()
        self.written_before = sum(sum(reader.counts.values()) for reader in self.readers)
        done = 0
        try:
            gdal.UseExceptions()
            for reader in self.readers:
                target = ogr.Open(reader.path, 1)
                if target is None:
                    self.error = f"The GeoPackage of {reader.name} could not be reopened."
                    return False
                try:
                    before = len(reader.queue)

                    def progress_cancelled(reader=reader, before=before, done=done):



                        if reader.merging is not None:


                            joined, groups = reader.merging
                            self.setProgress(100.0 * joined / max(groups, 1))
                            return self.isCanceled()
                        files = done + before - len(reader.queue) - (1 if reader.reading else 0)
                        share = (files + (reader.share if reader.reading else 0.0)) / max(self.files, 1)
                        self.setProgress(100.0 * share)
                        self._pace(share)
                        return self.isCanceled()
                    self.stopped = reader.read(target, math.inf, progress_cancelled, self._room(reader.path))
                    done += before - len(reader.queue)
                finally:
                    close_dataset(target)
                    target = None
                if self.stopped:
                    return self.stopped != "cancelled"
        except Exception as exc:  # noqa: BLE001
            self.error = f"The background read stopped: {exc}"
            return False
        return not self.isCanceled()

    def finished(self, ok: bool) -> None:
        import time

        entry = self.entry
        wall = time.monotonic() - self.started if self.started else 0.0
        try:
            report = self._refresh()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"lifted extract continuation: {exc}")
            report = {"layers": [], "feature_count": 0}
        for reader in self.readers:
            if not reader.layer_ids and not any(reader.counts.values()):
                remove_tree(reader.directory)
        if entry is None:
            return
        if entry.get("status") == "canceled" or self.stopped == "cancelled" or (not ok and not self.error):
            entry["status"] = "canceled"
            entry["note"] = (f"The background read was stopped; the {report['feature_count']:,} features already "
                             "read stay on the map.")
            return
        if self.error:
            entry.update({"status": "error", "error": self.error, "code": "EXECUTION_FAILED",
                          "feature_count": report["feature_count"],
                          **coded_fact(hint="overture_background_failed", features=report["feature_count"])})
            return
        total = report["feature_count"]
        note = (f"Loaded in full, as the user asked: {total:,} features, the last {self.files} files read in the "
                f"background in {wall:.0f} s.")
        coded = coded_fact(hint="overture_background_done", features=total, files=self.files,
                           seconds=round(wall))
        if not total:
            themes = ", ".join(report["themes"])
            note = f"No {themes} in the area the user asked for, read in full from the published files."
            coded = coded_fact(hint="overture_empty_area", variant="note", themes=themes)
        if report.get("unread_files"):
            note = (f"{total:,} features are on the map; {len(report['unread_files'])} files could not be read "
                    f"({', '.join(report['unread_files'][:8])}), so that part is missing, not empty.")
            coded = coded_fact(hint="overture_background_unread", features=total,
                               unread_files=report["unread_files"][:8])
        if self.stopped == "disk":
            note = (f"{total:,} features are on the map; the read stopped with less than "
                    f"{_CONTINUE_KEEP_FREE_BYTES / 1024 ** 3:.0f} GB left on the drive, so the rest is missing.")
            coded = {}
        entry.update({"status": "complete", "progress": 100, "feature_count": total,
                      "outputs": report, "files_written": sorted({reader.path for reader in self.readers}),
                      "note": note, **coded})
        if report.get("unread_files") or self.stopped:
            entry["warning"] = note
        self._tell_user(total, bool(report.get("unread_files") or self.stopped))

    def _refresh(self) -> dict:


        layers, unread = [], []
        for reader in self.readers:
            project = QgsProject.instance()
            for layer_id in reader.layer_ids.values():
                layer = project.mapLayer(layer_id)
                if layer is None or layer.dataProvider() is None:
                    continue
                layer.dataProvider().reloadData()
                layer.updateExtents()
                layer.triggerRepaint()
            with layer_order.adopted(self.run_token):
                reader.add_layers()
            for family, layer_id in reader.layer_ids.items():
                layer = project.mapLayer(layer_id)
                layers.append({"theme": reader.theme, "geometry": family, "layer_id": layer_id,
                               "layer_name": layer.name() if layer is not None else "",
                               "feature_count": reader.counts.get(family, 0)})
            unread += reader.unread()
            reader.made.update({"feature_count": sum(reader.counts.values()), "files_read": len(reader.finished),
                                "files_left": len(reader.queue), "by_class": reader.classes.result()})
            if "dropped_outside" in reader.made:
                reader.made["dropped_outside"] = reader.outside
        report = {"layers": layers, "feature_count": sum(sum(r.counts.values()) for r in self.readers),
                  "themes": sorted({reader.theme for reader in self.readers}),
                  "licence": ", ".join(sorted({_overture_licence(r.theme) for r in self.readers} - {""})),
                  "attribution": "; ".join(sorted({_overture_attribution(r.theme) for r in self.readers})),
                  "lifted": True, "coverage": "partial" if unread or self.stopped else "complete"}
        if unread:
            report["unread_files"] = unread
        return report

    def _tell_user(self, total: int, partial: bool) -> None:
        try:
            from qgis.core import Qgis
            from qgis.PyQt.QtCore import QLocale
            from qgis.utils import iface

            names = ", ".join(sorted({reader.name for reader in self.readers}))
            text = (_tr("{names}: loaded in full, {count} features.") if not partial
                    else _tr("{names}: {count} features loaded; part of the area could not be read."))
            from ..core.qt_compat import enum_member
            level = enum_member(Qgis, "MessageLevel", "Warning" if partial else "Success")
            iface.messageBar().pushMessage("AI Agent", text.format(names=names, count=QLocale().toString(int(total))),
                                           level=level, duration=10)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"lifted extract continuation: message bar: {exc}")


def continue_in_background(readers: list, made: dict) -> dict:

    names = ", ".join(sorted({reader.name for reader in readers}))
    label = f"AI Agent: rest of {names}"

    def start():
        task = ExtractContinuation(readers, label)

        def connect(_task_id: str, entry: dict) -> None:
            task.entry = entry

        task_id, _entry = register_task(task, "fetch_overture (full extent, rest of the files)", connect=connect)
        return task_id

    task_id = run_on_main_thread(start)
    made.update({
        "task_id": task_id, "status": "running",
        "poll": {"tool": "get_task_status", "args": {"task_id": task_id}, "interval_s": _CONTINUE_POLL_S,
                 "timeout_s": _CONTINUE_POLL_TIMEOUT_S, "label": _tr("Reading {names}").format(names=names)},
    })
    made["_note"] = (str(made.get("_note") or "") + " It continues as a QGIS background task.").strip()
    _say(made, hint="overture_continues", files_left=made.get("files_left"))
    return made


def _fetch_overture_preflight(args: dict) -> dict:

    return _fetch_overture(args, check_only=True)


def _fetch_overture(args: dict, deadline: float | None = None, check_only: bool = False,
                    later: list | None = None) -> dict:






    if deadline is None and volume_guard.lifted(args):
        deadline = _lifted_deadline()
    stopped = net.current_cancel_check()
    theme = str(args.get("theme") or "").strip().lower()
    if theme not in _overture_themes():
        return tool_error(f"theme must be one of: {', '.join(_overture_themes())}.", "INVALID_ARGS")
    mode = str(args.get("mode") or "clip").strip().lower()
    if mode not in ("clip", "stream"):
        return tool_error('mode must be "clip" (the service clips the box) or "stream" (the tiles in place).',
                          "INVALID_ARGS")
    wanted = args.get("filter")
    forced_clip = False



    clip_to = str(args.get("clip_to") or "").strip()
    outline = None
    if clip_to:


        net.report_stage("place")
        outline, refusal = _resolve_outline(clip_to, box=args.get("bbox"))
        if outline is None:
            return refusal
        if mode == "stream":



            forced_clip = True
            mode = "clip"

    raw_box = args.get("bbox") or {}
    if outline is not None and not raw_box:
        box = outline["bbox"]
    elif not raw_box:
        return tool_error("This call says where to fetch with neither a bbox nor clip_to.", "INVALID_ARGS",
                          hint="overture_where_missing")
    else:
        box, problem = _footprint_box(raw_box)
        if box is None:
            return tool_error(problem, "INVALID_ARGS")
        problem = volume_guard.not_degrees(*box)
        if problem:
            return tool_error(problem, "INVALID_ARGS", hint="overture_bbox_not_degrees", bbox=list(box))
        if outline is not None:



            west = max(box[0], outline["bbox"][0])
            south = max(box[1], outline["bbox"][1])
            east = min(box[2], outline["bbox"][2])
            north = min(box[3], outline["bbox"][3])
            if east <= west or north <= south:
                return tool_error(f"The bbox and {clip_to!r} do not overlap.", "INVALID_ARGS",
                                  hint="overture_bbox_outline_apart", clip_to=str(clip_to), bbox=list(box))
            box = (west, south, east, north)
    west, south, east, north = box

    if theme == "divisions" and mode == "stream":




        forced_clip = True
        mode = "clip"
    if (mode == "stream" and theme != "divisions" and volume_guard.lifted(args)
            and len(_overture_tiles(box)) > _max_tiles()):


        forced_clip = True
        mode = "clip"
    if mode == "stream":
        refused = _stream_refusal(theme, box)
        if check_only or refused:
            return refused or {}
        if not wanted:
            return _overture_stream(theme, box, args)








        readers = [] if later is None else later
        made = _overture_extract(theme, box, wanted, None, args, forced_clip=True,
                                 deadline=deadline or _lifted_deadline(), later=readers)
        if later is None and readers and not made.get("_error"):
            return continue_in_background(readers, made)
        return made

    if outline is None and volume_guard.lifted(args):






        found, _refused = _resolve_outline(str(args["full_extent"]["place"]).strip(), layers=False)
        if found is not None:
            found_west, found_south, found_east, found_north = found["bbox"]
            if not (found_east < west or found_west > east or found_north < south or found_south > north):
                outline = found




    max_km2, max_span = volume_guard.hosted_caps().get(theme, (_OVERTURE_MAX_KM2, _OVERTURE_MAX_SPAN_DEG))
    area_km2 = _bbox_km2(south, west, north, east)
    over_one_call = max(east - west, north - south) > max_span or area_km2 > max_km2




    if (volume_guard.lifted(args) and over_one_call
            and not (outline is not None and _clip_grid(box, max_km2, max_span, outline)[0])):
        if check_only:
            return {}


        readers = [] if later is None else later
        made = _overture_extract(theme, box, wanted, outline, args, forced_clip, deadline=deadline, later=readers)
        if later is None and readers and not made.get("_error"):
            return continue_in_background(readers, made)
        return made
    if outline is None:




        if max(east - west, north - south) > max_span:



            return tool_error(f"Each side of the box must stay under {max_span:.0f} degree.", "INVALID_ARGS",
                              **volume_guard.coded(hint="overture_too_big", variant="span"))



        if area_km2 > max_km2 * volume_guard.near_miss():
            return tool_error(f"This box is {area_km2:.0f} km2 and the Overture service takes at most "
                              f"{max_km2:.0f} km2.", "INVALID_ARGS",
                              **volume_guard.coded(hint="overture_too_big", variant="area"),
                              box_km2=round(area_km2, 1))






    subtypes = [""]
    if theme == "divisions":
        subtypes, refusal = _divisions_subtypes_asked(wanted)
        if refusal:
            return refusal
    if check_only:

        pieces, count = _clip_grid(box, max_km2, max_span, outline)
        return {} if pieces else _clip_split_refusal(theme, box, max_km2, count if outline is not None else None,
                                                     spread=outline is not None and count is None)
    features, payload, failed, missed = None, None, None, []
    net.report_stage("query")
    for subtype in subtypes:
        got, meta = _overture_boxes(theme, box, max_km2, max_span, args, subtype=subtype, outline=outline)
        if got is None:
            failed = failed or meta
            if len(subtypes) > 1:
                missed.append({"subtype": subtype, "reason": str(meta.get("_error") or "")[:120]})
            continue
        if features is None:
            features, payload = got, meta
            continue
        seen = {key for key in map(_overture_feature_key, features) if key is not None}
        features = features + [feature for feature in got if _overture_feature_key(feature) not in seen]
        payload["truncated"] = bool(payload.get("truncated") or meta.get("truncated"))
    if features is None:
        return failed
    if missed:
        payload.setdefault("missing_boxes", []).extend(missed)
    if payload.get("truncated") and volume_guard.lifted(args):




        readers = [] if later is None else later
        made = _overture_extract(theme, box, wanted, outline, args, forced_clip, deadline=deadline, later=readers)
        if later is None and readers and not made.get("_error"):
            return continue_in_background(readers, made)
        return made

    served = features
    if isinstance(wanted, (dict, list)) and wanted:
        features = [f for f in features if _overture_matches(f, wanted)]
    if theme in _osm_themes():


        features = _merge_pieces(features, stopped)
    served_in_box = len(features)
    dropped_outside = 0
    cut = theme not in _SELECTED_WHOLE_THEMES



    edge = outline if outline is not None else (
        {"label": "the box", "polys": [([[west, south], [east, south], [east, north], [west, north],
                                         [west, south]], [])]} if cut else None)
    if edge is not None:
        from osgeo import ogr

        net.report_stage("clip")
        inside = _outline_test(edge, cut=cut)
        if inside is None:
            return tool_error(f"The outline of {edge['label']!r} could not be read as a polygon.",
                              "INVALID_ARGS", hint="overture_outline_unreadable", outline=edge["label"])
        kept = []
        plain_box = cut and outline is None
        for index, feature in enumerate(features):
            if index % _CLIP_CHECK_EVERY == 0:
                _stop_if_cancelled(stopped)
            shape = feature.get("geometry") if isinstance(feature, dict) else None
            if plain_box and _point_or_line_inside(shape, west, south, east, north):
                kept.append(feature)
                continue
            geometry = ogr.CreateGeometryFromJson(json.dumps(shape)) if isinstance(shape, dict) else None
            part = inside(geometry) if geometry is not None else None
            if part is None:
                continue

            kept.append({**feature, "geometry": json.loads(part.ExportToJson())} if cut and part is not geometry
                        else feature)
        dropped_outside = len(features) - len(kept)
        features = kept
    name = _overture_layer_name(theme, args)
    if not features:
        truncated = bool(payload.get("truncated"))


        empty = {"feature_count": 0, "theme": theme, "box_km2": round(area_km2, 1),
                 "bbox": {"west": round(west, 5), "south": round(south, 5),
                          "east": round(east, 5), "north": round(north, 5)},
                 "release": payload.get("release", ""),
                 "truncated": truncated, "served": len(served)}
        empty.update(payload.get("_trace") or {})
        if outline is not None and served_in_box:


            empty["clipped_to"] = outline["label"]
            empty["dropped_outside"] = dropped_outside
            if outline.get("note"):
                empty["clip_note"] = outline["note"]
            empty["message"] = (f"{served_in_box} {theme} came back for the box around {outline['label']}, "
                                f"and none of them fall inside its outline.")
            _say(empty, hint="overture_outline_held_none", theme=theme, clipped_to=outline["label"],
                 served_in_box=served_in_box)
            if theme == "divisions":
                _say_named(empty, [s for s in subtypes if s], _division_names(wanted, args, outline), box,
                           _names_the_place(wanted))
            return empty
        if isinstance(wanted, (dict, list)) and wanted:
            flat = wanted if isinstance(wanted, dict) else {k: v for one in wanted for k, v in one.items()}


            sample = served or ([] if not payload.get("service_filter") else
                                _tile_sample(_overture_tile_url(theme, *_overture_tiles(box)[0]), box))
            if sample:
                empty.update(_overture_filter_miss(sample, flat))
        if truncated:




            empty["message"] = (f"The service stopped at its limit after {len(served)} {theme}, and none "
                                f"of those matched the filter. Whether the box holds a match further on is "
                                f"not known from this answer.")
            _say(empty, hint="overture_service_limit", theme=theme, served=len(served))
        elif served and theme == "divisions" and any(subtypes):



            level = " or ".join(s for s in subtypes if s)
            empty["message"] = (f"{len(served):,} {level} divisions came back in this box and none matched "
                                f"the rest of the filter; values_present holds what they carry.")
            _say_unless_miss(empty, hint="overture_name_miss", level=level, served=len(served))
            _say_named(empty, [s for s in subtypes if s], _division_names(wanted, args, outline), box,
                       _names_the_place(wanted))
        else:
            asked = [s for s in subtypes if s] if theme == "divisions" else []
            names = _division_names(wanted, args, outline) if asked else []
            if _say_named(empty, asked, names, box, _names_the_place(wanted)):
                return empty
            elsewhere = _overture_divisions_presence(box) if asked else {}
            for subtype in asked:
                elsewhere.pop(subtype, None)
            if elsewhere:

                ranked = sorted(elsewhere.items(), key=lambda item: -item[1])
                named = ", ".join(f"{name} has {count:,} here" for name, count in ranked[:2])
                empty["message"] = f"No {' or '.join(asked)} divisions in this box, but {named}."
                empty["other_subtypes_here"] = dict(ranked)
                if "locality" in asked:
                    _say(empty, hint="overture_town_elsewhere", levels=", ".join(sorted(elsewhere)))
                else:
                    _say(empty, hint="overture_other_level", subtype=ranked[0][0], asked=" or ".join(asked))
            else:
                empty["message"] = (f"{_overture_source(theme)} has no {theme} in this box"
                                    + (" that match the filter" if wanted else "") + ".")
                _say_unless_miss(empty, hint="overture_empty_box", theme=theme, filtered=bool(wanted))
            if names and empty.get("named_here") == []:
                empty["message"] = f"{_named_sentence(asked, names, [])} {empty['message']}"
        return empty

    net.report_stage("layer")
    uri = _vector_source_from_features(features, name, "overture")

    cover = _served_cover(features, outline, (west, south, east, north), stopped, source=uri)
    made = _overture_layer(features, name, args, uri=uri)
    if made.get("_error"):
        return made
    made.update({
        "theme": theme, "mode": "clip", "crs": "EPSG:4326", "box_km2": round(area_km2, 1),
        "release": payload.get("release", ""),
        "licence": payload.get("licence") or _overture_licence(theme),
        "attribution": payload.get("attribution") or _overture_attribution(theme),
        "truncated": bool(payload.get("truncated")),
        **(payload.get("_trace") or {}),
    })
    if payload.get("boxes", 1) > 1:
        made["boxes"] = payload["boxes"]
    if payload.get("missing_boxes"):
        made["missing_boxes"] = payload["missing_boxes"]
        made["coverage"] = "partial"
    if outline is not None:
        made["clipped_to"] = outline["label"]
        made["outline_source"] = outline["outline_source"]
        made["dropped_outside"] = dropped_outside
        made["cut_at_outline"] = cut
        if outline.get("note"):
            made["clip_note"] = outline["note"]
        made["bbox"] = {"south": round(south, 5), "west": round(west, 5),
                        "north": round(north, 5), "east": round(east, 5)}
    else:




        reach = _beyond_bbox(features, (west, south, east, north))
        if reach:
            made["beyond_bbox"] = reach
    if theme == "divisions":




        nested = [feature for feature in features
                  if isinstance(feature, dict) and (feature.get("properties") or {}).get("nested_in")]



        if len(features) <= _NAMES_SHOWN:
            made["names"] = [str((feature.get("properties") or {}).get("name") or "") for feature in features
                             if isinstance(feature, dict)]
        if nested:
            sample = nested[0]["properties"]
            made["nested"] = (f"{len(nested)} of {len(features)} lie inside another feature of the same subtype "
                              f"in this answer, named by their nested_in field (e.g. {sample.get('name')!r} in "
                              f"{sample.get('nested_in')!r}); the other {len(features) - len(nested)} are not "
                              "inside one, and filter [{field: nested_in, value: none}] loads those alone.")
    if theme == "buildings":


        counts: dict = {}
        for feature in features:
            origin = str((feature.get("properties") or {}).get("source") or "unknown")
            counts[origin] = counts.get(origin, 0) + 1
        made["by_source"] = dict(sorted(counts.items(), key=lambda pair: -pair[1]))
    classes = _ClassCounter(theme)
    for feature in features:
        properties = (feature.get("properties") or {}) if isinstance(feature, dict) else {}
        classes.add(properties.get)
    made["by_class"] = classes.result()
    if cover is not None:
        made["polygon_cover"] = _cover_entry(cover, outline["label"] if outline is not None else "the box", theme)
    if made.get("truncated"):


        made["coverage"] = "partial"
        made["_note"] = (f"The service stopped at its limit of {len(features):,} features: this layer covers part "
                         "of the box, and the rest is missing from the map, not empty.")
        if payload.get("clock_stopped"):
            made["_note"] = (f"The call's time ran out with {payload.get('unread_boxes', 0)} of the "
                             f"{payload.get('boxes', 0)} clips covering the area not asked for: this layer covers "
                             "part of it, and the rest is missing from the map, not empty.")
        _say(made, hint="overture_truncated", features=len(features), unread_boxes=payload.get("unread_boxes", 0))
        if payload.get("unread_boxes"):
            made["unread_boxes"] = payload["unread_boxes"]
    elif forced_clip:
        made["_note"] = 'mode "stream" was asked and this came back clipped instead.'
        _say(made, hint="overture_stream_clipped", mode="stream")
    return made
