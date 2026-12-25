# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import bisect
import json
import os
import re
import struct
import sys
from array import array
from itertools import chain

from qgis.PyQt.QtCore import QCoreApplication

from ..core import limits
from ..core.background import BREATHE_EVERY, breathe, gc_paused
from ..core.crs_ref import osr_wgs84
from ..core.tool_registry import tool_error
from .data_common import _is_number, _overpass_timeout
from .data_outline import _ring_contains, _ring_index, _ring_index_contains











_LIFTED_CHECK_EVERY = 2000
_LIFTED_FAMILIES = ("points", "lines", "polygons")


def tr(text: str) -> str:
    return QCoreApplication.translate("DataOsmGeometry", text)


def family_layer_name(name: str, family: str) -> str:

    word = {"points": tr("points"), "lines": tr("lines"), "polygons": tr("polygons")}.get(family, family)
    return f"{name} {word}"






_OVERPASS_TIMEOUT_MARKERS = ("runtime error", "out of memory")


def _overpass_timeout_remark(answer) -> str:

    remark = answer.get("remark") if isinstance(answer, dict) else None
    if isinstance(remark, str) and any(marker in remark.lower() for marker in _OVERPASS_TIMEOUT_MARKERS):
        return remark
    return ""
















_OSM_STREAM_QUERY_SHARE = 0.45
_OSM_STREAM_DOWNLOAD_SHARE = 0.6
_OSM_STREAM_CONVERT_SHARE = 0.85

_OSM_STREAM_SILENCE_S = 15


_OSM_STREAM_DISK_SHARE = 6
_OSM_STREAM_MIN_BYTES = 64 * 1024 * 1024
_OSM_STREAM_COMMIT_EVERY = 50_000


_OSM_STREAM_MAX_FIELDS = 1000
_OSM_STREAM_RENAMED = {"fid": "tag_fid", "geom": "tag_geom", "other_tags": "tag_other_tags"}
_OSM_STREAM_OWN_FIELDS = ("osm_id", "osm_type")
_OSM_GEOMETRY_TYPES = {"points": "Point", "lines": "Line", "polygons": "Polygon"}
_OVERPASS_REMARK_TAIL = re.compile(r'"remark"\s*:\s*("(?:[^"\\]|\\.)*")\s*\}\s*$')
_WS_COMMA = re.compile(r"[ \t\r\n,]*")
_WKB_LITTLE_ENDIAN = sys.byteorder == "little"
_PACK_U32 = struct.Struct("<I").pack
_PACK_POINT = struct.Struct("<BIdd").pack
_PACK_TYPE_COUNT = struct.Struct("<BII").pack
_WKB_LINE_HDR = struct.Struct("<BI").pack(1, 2)
_WKB_MULTILINE_1 = _PACK_TYPE_COUNT(1, 5, 1)
_WKB_MULTIPOLY_1 = _PACK_TYPE_COUNT(1, 6, 1)
_INF = float("inf")


class _LoadStopped(Exception):


    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class _OverpassFile:


    EDGE = 64 * 1024
    PIECE = 1024 * 1024

    def __init__(self, path: str):
        self.path = path

    def remark(self) -> str:





        with open(self.path, "rb") as handle:
            head = handle.read(self.EDGE)
            size = os.fstat(handle.fileno()).st_size
            handle.seek(max(0, size - self.EDGE))
            tail = handle.read()
        text = head.decode("utf-8", "replace").lstrip()
        marker = text.find('"elements"')
        if not text.startswith("{") or marker < 0 or text.find("[", marker) < 0:
            raise ValueError("Invalid response from Overpass API")
        found = _OVERPASS_REMARK_TAIL.search(tail.decode("utf-8", "replace"))
        if not found:
            return ""
        try:
            return _overpass_timeout_remark({"remark": json.loads(found.group(1))})
        except ValueError:
            return ""

    def elements(self, check=None):

        decoder = json.JSONDecoder()
        with open(self.path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(self.PIECE)
            marker = text.find('"elements"')
            start = text.find("[", marker) if marker >= 0 else -1
            if start < 0:
                raise ValueError("Invalid response from Overpass API")
            index, ended, want, count = start + 1, False, self.PIECE, 0
            while True:
                length = len(text)
                if index < length:
                    index = _WS_COMMA.match(text, index).end()
                end = 0
                if index < length:
                    if text[index] == "]":
                        return
                    try:
                        item, end = decoder.raw_decode(text, index)
                    except ValueError:
                        end = -1
                    if end > 0:
                        if not isinstance(item, dict) or "type" not in item:
                            raise ValueError("Invalid response from Overpass API")
                        index, want = end, self.PIECE
                        count += 1
                        if check is not None and count % _LIFTED_CHECK_EVERY == 0:
                            check()
                        if count % BREATHE_EVERY == 0:
                            breathe(0)
                        yield item
                        continue
                if ended:
                    raise ValueError("Invalid response from Overpass API")

                piece = handle.read(want)
                ended = not piece
                text = text[index:] + piece
                index = 0
                want = min(want * 2, 64 * self.PIECE) if end < 0 else self.PIECE


class _NodeIndex:








    def __init__(self):
        self._ids = array("q")
        self._lons = array("i")
        self._lats = array("i")
        self._map: dict | None = None
        self._packed_limit = max(1, int(limits.current("MAX_DOWNLOAD_BYTES")) // 16)
        self._map_limit = int(limits.current("MAX_FEATURES_MATERIALISED"))

    def _refusal(self, limit: int) -> str:
        return (f"The answer names more than {limit:,} nodes for its ways to be drawn from, over what this "
                "computer keeps in memory for one load.")

    def add(self, node_id, lon, lat) -> str:

        if self._map is not None:
            if len(self._map) >= self._map_limit:
                return self._refusal(self._map_limit)
            self._map[node_id] = (lon, lat)
            return ""
        try:
            out_of_order = bool(self._ids) and node_id <= self._ids[-1]
        except TypeError:
            raise ValueError("node id is not a number") from None
        if out_of_order:
            if len(self._ids) >= self._map_limit:
                return self._refusal(self._map_limit)
            self._map = {self._ids[i]: (self._lons[i] / 1e7, self._lats[i] / 1e7) for i in range(len(self._ids))}
            del self._ids[:], self._lons[:], self._lats[:]
            self._map[node_id] = (lon, lat)
            return ""
        if len(self._ids) >= self._packed_limit:
            return self._refusal(self._packed_limit)
        try:
            nid = int(node_id)
            lon_i = round(float(lon) * 1e7)
            lat_i = round(float(lat) * 1e7)
        except (TypeError, OverflowError):
            raise ValueError("node id or coordinate is not a finite number") from None
        if not (-9223372036854775808 <= nid < 9223372036854775808
                and -2147483648 <= lon_i < 2147483648
                and -2147483648 <= lat_i < 2147483648):
            raise ValueError("node id or coordinate is out of range")
        self._ids.append(nid)
        self._lons.append(lon_i)
        self._lats.append(lat_i)
        return ""

    def coords(self, refs) -> list:

        if self._map is not None:
            node_map = self._map
            return [node_map[ref] for ref in refs if ref in node_map]
        ids, lons, lats, size = self._ids, self._lons, self._lats, len(self._ids)
        bisect_left = bisect.bisect_left
        found = []
        append = found.append
        for ref in refs:
            at = bisect_left(ids, ref)
            if at < size and ids[at] == ref:
                append((lons[at] * 1e-7, lats[at] * 1e-7))
        return found


def _wkb_points(run) -> bytes:
    flat = array("d", chain.from_iterable(run))
    if not _WKB_LITTLE_ENDIAN:
        flat.byteswap()
    return _PACK_U32(len(run)) + flat.tobytes()


def _wkb_line(run) -> bytes:
    return _WKB_LINE_HDR + _wkb_points(run)


def _wkb_polygon(rings) -> bytes:
    if len(rings) == 1:
        return _PACK_TYPE_COUNT(1, 3, 1) + _wkb_points(rings[0])
    return _PACK_TYPE_COUNT(1, 3, len(rings)) + b"".join(_wkb_points(ring) for ring in rings)


def _osm_wkb(geometry: dict):

    kind, coordinates = geometry.get("type"), geometry.get("coordinates")
    if kind == "Point":
        return "points", _PACK_POINT(1, 1, float(coordinates[0]), float(coordinates[1]))
    if kind == "LineString":
        return "lines", _WKB_MULTILINE_1 + _wkb_line(coordinates)
    if kind == "MultiLineString":
        return "lines", _PACK_TYPE_COUNT(1, 5, len(coordinates)) + b"".join(_wkb_line(run) for run in coordinates)
    if kind == "Polygon":
        return "polygons", _WKB_MULTIPOLY_1 + _wkb_polygon(coordinates)
    if kind == "MultiPolygon":
        return "polygons", _PACK_TYPE_COUNT(1, 6, len(coordinates)) + b"".join(_wkb_polygon(p) for p in coordinates)
    return None, None


_OSM_STREAM_WRITE_FAILED = "write_failed"


def _packed(coords: list):

    return array("d", chain.from_iterable(coords))


def _unpacked(flat) -> list:

    return list(zip(flat[0::2], flat[1::2]))


def _osm_stream_convert(answer: _OverpassFile, query: str, final_query: str, path: str, stem: str,
                        check, clock_check) -> dict:









    from osgeo import ogr, osr

    wants_nodes = _osm_asks(query, _OSM_NODE_WORDS)
    wants_ways = _osm_asks(query, _OSM_WAY_WORDS)
    ceiling = int(limits.current("MAX_FEATURES_MATERIALISED"))
    fields: dict = {}

    used = {name.lower() for name in (*_OSM_STREAM_OWN_FIELDS, *_OSM_STREAM_RENAMED)}
    overflow = False
    in_relations: set = set()
    needs_ways: set = set()
    ways_after_relations = False
    nodes = _NodeIndex() if _OSM_RECURSION.search(final_query) else None
    refusal = ""
    elements = 0

    def refused(sentence: str) -> dict:
        return tool_error(sentence + " Nothing was added.", limits.CEILING_CODE, hint="osm_node_index_ceiling")

    def way_coords(el) -> list:
        if isinstance(el.get("geometry"), list) or nodes is None:
            return _osm_way_coords(el, {})
        return nodes.coords(el.get("nodes") or [])

    for el in answer.elements(check):
        elements += 1
        kind = el["type"]
        if kind == "node" and nodes is not None and "lat" in el and "lon" in el:
            refusal = nodes.add(el["id"], el["lon"], el["lat"])
            if refusal:
                return refused(refusal)
        elif kind == "way" and needs_ways:
            ways_after_relations = True
        tags = el.get("tags")
        if isinstance(tags, dict) and tags and (kind != "node" or wants_nodes):
            for key in tags:
                folded = str(key).lower()
                if folded in fields or folded in _OSM_STREAM_OWN_FIELDS:
                    continue
                if len(fields) >= _OSM_STREAM_MAX_FIELDS:
                    overflow = True
                    continue
                name = _OSM_STREAM_RENAMED.get(folded, str(key)) or "tag"
                while name.lower() in used:
                    name += "_"
                used.add(name.lower())
                fields[folded] = name
        if kind == "relation":
            for member in el.get("members") or []:
                if isinstance(member, dict) and member.get("type") == "way":
                    in_relations.add(_member_ref(member))
                    if not isinstance(member.get("geometry"), list):
                        needs_ways.add(_member_ref(member))
            if len(in_relations) > ceiling:
                return tool_error(f"The answer's relations are made of more than {ceiling:,} ways, over what this "
                                  "computer keeps in memory for one load. Nothing was added.",
                                  limits.CEILING_CODE, hint="osm_relations_ceiling", ceiling=ceiling)
    if not elements:
        return {"elements": 0}

    names = list(fields.values())
    positions = {folded: 2 + at for at, folded in enumerate(fields)}
    other = 2 + len(names) if overflow else -1
    relation_ways: dict = {}
    if ways_after_relations:

        for el in answer.elements(check):
            if el["type"] == "way" and el["id"] in needs_ways:
                relation_ways[el["id"]] = _packed(way_coords(el))
    kinds = {"points": ogr.wkbPoint, "lines": ogr.wkbMultiLineString, "polygons": ogr.wkbMultiPolygon}
    wgs84 = osr_wgs84(osr)
    target = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    if target is None:
        return tool_error("The GeoPackage for this load could not be created. Nothing was added.")
    write_failed = _OSM_STREAM_WRITE_FAILED
    layers: dict = {}
    layer_bufs: dict = {}
    key_slot: dict = {}
    counts = dict.fromkeys(_LIFTED_FAMILIES, 0)
    stopped = ""
    written = 0
    refusal = ""
    own_fields = set(_OSM_STREAM_OWN_FIELDS)
    create_geom_from_wkb = ogr.CreateGeometryFromWkb
    ogr_feature = ogr.Feature

    def layer_for(family: str):
        layer = layers.get(family)
        if layer is None:
            layer = target.CreateLayer(f"{stem}_{family}", wgs84, kinds[family], options=["SPATIAL_INDEX=YES"])
            layer.CreateField(ogr.FieldDefn("osm_id", ogr.OFTInteger64))
            layer.CreateField(ogr.FieldDefn("osm_type", ogr.OFTString))
            for name in names:
                layer.CreateField(ogr.FieldDefn(name, ogr.OFTString))
            if overflow:
                layer.CreateField(ogr.FieldDefn("other_tags", ogr.OFTString))
            layers[family] = layer
            layer_bufs[family] = (ogr_feature(layer.GetLayerDefn()), [])
        return layer, layer_bufs[family]

    try:
        target.StartTransaction()
        for el in answer.elements(check):
            kind = el["type"]
            geometry = None
            if kind == "node" and "lat" in el and "lon" in el:
                if not el.get("tags") or not wants_nodes:
                    continue
                geometry = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
            elif kind == "way":
                coords = way_coords(el)
                if el["id"] in needs_ways and el["id"] not in relation_ways:
                    if len(relation_ways) >= ceiling:
                        refusal = (f"The answer's relations are made of more than {ceiling:,} ways, over what "
                                   "this computer keeps in memory for one load.")
                        break
                    relation_ways[el["id"]] = _packed(coords)
                if el["id"] in in_relations and not (el.get("tags") and wants_ways):
                    continue
                geometry = _osm_line_or_polygon(coords, el.get("tags"))
            elif kind == "relation":
                members = {_member_ref(member): _unpacked(relation_ways[_member_ref(member)])
                           for member in el.get("members") or []
                           if isinstance(member, dict) and _member_ref(member) in relation_ways}
                geometry = _osm_relation_geometry(el, members)
            if geometry is None and kind in ("way", "relation"):
                geometry = _osm_center_point(el)
            if geometry is None:
                continue
            family, wkb = _osm_wkb(geometry)
            if family is None:
                continue
            layer, (feature, dirty) = layer_for(family)
            feature.SetFID(-1)
            if dirty:
                for slot in dirty:
                    feature.UnsetField(slot)
                dirty.clear()
            feature.SetFieldInteger64(0, int(el["id"]))
            feature.SetFieldString(1, str(kind))
            tags = el.get("tags")
            if tags:
                extra = None
                for key, value in tags.items():
                    slot = key_slot.get(key)
                    if slot is None:
                        folded = key.lower() if isinstance(key, str) else str(key).lower()
                        slot = -2 if folded in own_fields else positions.get(folded, -1)
                        key_slot[key] = slot
                    if slot >= 0:
                        feature.SetFieldString(slot, value if isinstance(value, str) else str(value))
                        dirty.append(slot)
                    elif slot == -1:
                        if extra is None:
                            extra = {}
                        extra[key] = value
                if extra and other >= 0:
                    feature.SetFieldString(other, json.dumps(extra, ensure_ascii=False))
                    dirty.append(other)
            feature.SetGeometryDirectly(create_geom_from_wkb(wkb))
            if layer.CreateFeature(feature) != 0:
                refusal = write_failed
                break
            counts[family] += 1
            written += 1
            if written % _OSM_STREAM_COMMIT_EVERY == 0:
                if target.CommitTransaction() != 0:
                    refusal = write_failed
                    break
                if clock_check():
                    stopped = "clock"
                    target.StartTransaction()
                    break
                target.StartTransaction()
        if target.CommitTransaction() != 0 and not refusal:
            refusal = write_failed
        extent = None
        for layer in layers.values():
            west, east, south, north = layer.GetExtent()
            extent = ((west, south, east, north) if extent is None else
                      (min(extent[0], west), min(extent[1], south), max(extent[2], east), max(extent[3], north)))
        tables = {family: layer.GetName() for family, layer in layers.items()}
    finally:
        layer_bufs = {}
        layers = {}
        target = None
    if refusal == _OSM_STREAM_WRITE_FAILED:
        return tool_error("Writing the GeoPackage failed partway (the disk may be full). Nothing was added.")
    if refusal:
        return refused(refusal)
    return {"elements": elements, "counts": counts, "tables": tables, "extent": extent, "stopped": stopped}



_OSM_STATEMENT = re.compile(r"(?<![A-Za-z_.])(node|way|relation|rel|nwr|nw|nr|wr)\s*[\[(;]")
_OSM_NODE_WORDS = frozenset({"node", "nwr", "nw", "nr"})
_OSM_WAY_WORDS = frozenset({"way", "nwr", "nw", "wr"})


def _osm_asks(query: str, words: frozenset) -> bool:








    if not query:
        return True
    return any(match.group(1) in words for match in _OSM_STATEMENT.finditer(query))


def _osm_to_geojson(elements: list, query: str = "") -> dict:
    with gc_paused():
        return _osm_to_geojson_inner(elements, query)


def _osm_to_geojson_inner(elements: list, query: str = "") -> dict:
























    features = []
    nodes = {}
    wants_nodes = _osm_asks(query, _OSM_NODE_WORDS)
    wants_ways = _osm_asks(query, _OSM_WAY_WORDS)
    candidates = []
    way_els = []
    rel_els = []




    for index, raw in enumerate(elements):
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")
        if kind == "node":
            if "lon" in raw and "lat" in raw:
                ident = raw.get("id")
                if isinstance(ident, int):
                    nodes[ident] = (raw["lon"], raw["lat"])
                if wants_nodes and raw.get("tags"):
                    candidates.append(_osm_clean_element(raw))
        elif kind == "way":
            el = _osm_clean_element(raw)
            way_els.append(el)
            candidates.append(el)
        elif kind == "relation":
            el = _osm_clean_element(raw)
            rel_els.append(el)
            candidates.append(el)
        if (index & 255) == 0:
            breathe(index)

    ways = {}
    for index, el in enumerate(way_els):
        ident = el.get("id")
        if isinstance(ident, int):
            ways[ident] = _osm_way_coords(el, nodes)
        if (index & 255) == 0:
            breathe(index)





    in_relations = {member.get("ref")
                    for el in rel_els
                    for member in (el.get("members") or [])
                    if member.get("type") == "way" and isinstance(member.get("ref"), int)}

    for index, el in enumerate(candidates):
        if (index & 255) == 0:
            breathe(index)
        geom = None
        kind = el.get("type")
        if kind == "node":
            if not el.get("tags"):
                continue
            geom = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
        elif kind == "way":
            ident = el.get("id")
            if not isinstance(ident, int):
                ident = None
            if ident in in_relations and not (el.get("tags") and wants_ways):
                continue
            geom = _osm_line_or_polygon(ways.get(ident) or [], el.get("tags"))
        elif kind == "relation":
            geom = _osm_relation_geometry(el, ways)
        if geom is None and kind in ("way", "relation"):
            geom = _osm_center_point(el)

        if geom:
            tags = el.get("tags")
            props = dict(tags) if tags else {}
            props["osm_id"] = el.get("id")
            props["osm_type"] = kind
            features.append({
                "type": "Feature",
                "geometry": geom,
                "properties": props,
            })




    counts = _geometry_counts(features)
    if len(counts) > 1:
        features.sort(key=lambda f: -counts[f["geometry"]["type"]])
    return {"type": "FeatureCollection", "features": features}






_OSM_ASKS_AREAS = re.compile(r"(?<![A-Za-z_])(way|rel|relation|nwr|nw|nr|wr)\s*[\[(]")
_OSM_RECURSION = re.compile(r">>?\s*;")
_OSM_PLAIN_OUT = re.compile(r"(?<![A-Za-z_])out\s*(?:body|meta)?\s*(?:qt|asc)?\s*;")


def _with_drawable_out(query: str) -> str:

    if not _OSM_ASKS_AREAS.search(query) or _OSM_RECURSION.search(query):
        return query
    if not _OSM_PLAIN_OUT.search(query):
        return query
    return _OSM_PLAIN_OUT.sub("out geom;", query)





_CASE_FLAG = re.compile(r'~\s*"\(\?i\)((?:[^"\\]|\\.)*)"(?!\s*,\s*i\b)')
_FLAG_NO_COMMA = re.compile(r'"\s+i\s*\]')
_COLON_KEY = re.compile(r"\[(\s*)([A-Za-z_]\w*(?::\w+)+)(\s*(?:=|~|!=|!~))")
_BARE_TAG = re.compile(r'^\s*"?([A-Za-z_][\w:]*)"?(?:\s*=\s*"?([^";\[\]()]+?)"?)?\s*;?\s*$')

_INLINE_BOX = re.compile(r"\(\s*-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?){3,}\s*\)")


def _repaired_query(query: str, box) -> str:





    settings, body = "", query
    stripped = query.lstrip()
    if stripped.startswith("["):
        end = stripped.find(";")
        if end > 0 and stripped[:end].rstrip().endswith("]"):
            settings, body = stripped[:end + 1], stripped[end + 1:]
    bare = _BARE_TAG.match(body)
    if bare and not re.match(r"\s*(node|way|rel|relation|nwr|nw|nr|wr|area|out)\b", body):
        key, value = bare.group(1), bare.group(2)
        test = f'["{key}"="{value.strip()}"]' if value else f'["{key}"]'
        body = f"nwr{test}({{{{bbox}}}});out geom;"
    body = _CASE_FLAG.sub(lambda m: f'~"{m.group(1)}",i', body)
    body = _FLAG_NO_COMMA.sub('",i]', body)
    body = _COLON_KEY.sub(lambda m: f'[{m.group(1)}"{m.group(2)}"{m.group(3)}', body)
    try:
        own = {round(float(v), 5) for v in box}
    except (TypeError, ValueError):
        own = set()
    if own:
        def inline(m):
            values = {round(float(v), 5) for v in re.findall(r"-?\d+(?:\.\d+)?", m.group(0))}
            return "({{bbox}})" if values == own else m.group(0)
        body = _INLINE_BOX.sub(inline, body)
    return settings + body


def _bounded_query(query: str, box) -> str:










    south, west, north, east = box
    text = f"{south},{west},{north},{east}"
    body = query.replace("{{bbox}}", text).lstrip()
    setting = f"[bbox:{text}]"
    if body.startswith("["):

        end = body.find(";")
        if end > 0 and body[:end].rstrip().endswith("]"):
            head, rest = body[:end].rstrip(), body[end + 1:]
            start = head.find("[bbox:")
            if start >= 0:
                close = head.find("]", start)
                head = head[:start] + head[close + 1:] if close > start else head[:start]
            return f"{head}{setting};{rest}"
    return f"{setting};{body}"


def _with_overpass_settings(query: str, timeout: int | None = None) -> str:












    stripped = query.lstrip()
    head = ""
    if stripped.startswith("["):
        end = stripped.find(";")
        head = stripped[:end] if end != -1 else stripped
    additions = ""
    if "[out:" not in head:
        additions += "[out:json]"
    if "[timeout:" not in head:
        additions += f"[timeout:{timeout or _overpass_timeout()}]"
    if not additions:
        return query
    if stripped.startswith("["):
        return additions + stripped
    return f"{additions};{stripped}"


def _member_ref(member: dict):

    ref = member.get("ref")
    return None if isinstance(ref, (list, dict)) else ref


def _osm_way_coords(el: dict, nodes: dict) -> list:






    inline = el.get("geometry")
    inf = _INF
    if isinstance(inline, list):
        out = []
        append = out.append
        for p in inline:
            if type(p) is dict or isinstance(p, dict):
                lon = p.get("lon")
                lat = p.get("lat")
                tlon = type(lon)
                tlat = type(lat)
                if ((tlon is float or tlon is int) and (tlat is float or tlat is int)
                        and abs(lon) != inf and abs(lat) != inf and lon == lon and lat == lat):
                    append((lon, lat))
        return out
    ids = el.get("nodes")
    if not isinstance(ids, list) or not nodes:
        return []
    out = []
    append = out.append
    get = nodes.get
    for nid in ids:
        if type(nid) is int or isinstance(nid, int):
            pt = get(nid)
            if pt is not None:
                lon, lat = pt
                tlon = type(lon)
                tlat = type(lat)
                if ((tlon is float or tlon is int) and (tlat is float or tlat is int)
                        and abs(lon) != inf and abs(lat) != inf and lon == lon and lat == lat):
                    append(pt)
    return out


def _osm_center_point(el: dict) -> dict | None:








    center = el.get("center")
    if isinstance(center, dict) and "lon" in center and "lat" in center:
        return {"type": "Point", "coordinates": [center["lon"], center["lat"]]}
    return None







_OSM_LINEAR_KEYS = ("highway", "barrier", "railway", "waterway")

_OSM_AREA_VALUES = {
    "highway": {"services", "rest_area", "platform", "pedestrian"},
    "waterway": {"riverbank", "dock", "boatyard"},
    "railway": {"platform", "station"},
    "barrier": set(),
}


def _osm_clean_element(el: dict) -> dict:

    tags, members = el.get("tags"), el.get("members")
    if (tags is None or isinstance(tags, dict)) and (
            members is None or (isinstance(members, list)
                                and all(isinstance(m, dict) for m in members))):
        return el
    el = dict(el)
    if tags is not None and not isinstance(tags, dict):
        el["tags"] = {}
    if members is not None:
        el["members"] = ([m for m in members if isinstance(m, dict)]
                         if isinstance(members, list) else [])
    return el


def _osm_is_area(tags: dict | None) -> bool | None:

    if not isinstance(tags, dict) or not tags:
        return None
    raw_area = tags.get("area")
    if raw_area is not None:
        explicit = str(raw_area).strip().lower()
        if explicit in ("yes", "true", "1"):
            return True
        if explicit in ("no", "false", "0"):
            return False
    for key in _OSM_LINEAR_KEYS:
        value = tags.get(key)
        if value is not None:
            return str(value).strip().lower() in _OSM_AREA_VALUES[key]
    return None


def _osm_line_or_polygon(coords: list, tags: dict | None = None) -> dict | None:







    if len(coords) < 2:
        return None
    closed = coords[0] == coords[-1] and len(coords) >= 4
    if closed and _osm_is_area(tags) is not False:
        return {"type": "Polygon", "coordinates": [coords]}
    return {"type": "LineString", "coordinates": coords}





_OSM_AREA_RELATIONS = frozenset({"multipolygon", "boundary"})


def _osm_relation_geometry(el: dict, ways: dict) -> dict | None:













    parts, roles, seen = [], [], set()
    el = _osm_clean_element(el)
    for member in el.get("members") or []:
        if member.get("type") != "way":
            continue
        ref = _member_ref(member)
        if ref is not None and ref in seen:
            continue
        seen.add(ref)
        coords = _osm_way_coords(member, {}) or ways.get(ref) or []
        if len(coords) >= 2:
            parts.append(coords)
            roles.append(str(member.get("role") or "outer"))
    if not parts and isinstance(el.get("geometry"), list):

        coords = _osm_way_coords(el, {})
        if len(coords) >= 2:
            parts.append(coords)
            roles.append("outer")
    if not parts:
        return None
    if str((el.get("tags") or {}).get("type") or "") in _OSM_AREA_RELATIONS:
        area = _osm_area_of(parts, roles)
        if area is not None:
            return area
    if all(part[0] == part[-1] and len(part) >= 4 for part in parts):
        return {"type": "MultiPolygon", "coordinates": [[part] for part in parts]}
    return {"type": "MultiLineString", "coordinates": parts}


def _ring_bbox(ring: list) -> tuple[float, float, float, float]:
    x0, y0 = ring[0]
    bx0 = bx1 = x0
    by0 = by1 = y0
    for rx, ry in ring:
        if rx < bx0:
            bx0 = rx
        elif rx > bx1:
            bx1 = rx
        if ry < by0:
            by0 = ry
        elif ry > by1:
            by1 = ry
    return bx0, by0, bx1, by1


def _osm_area_of(parts: list, roles: list) -> dict | None:

    outers = _osm_rings([part for part, role in zip(parts, roles) if role != "inner"])
    inners = _osm_rings([part for part, role in zip(parts, roles) if role == "inner"])
    if not outers or inners is None:
        return None

    polygons = [[ring] for ring in outers]
    if not inners:
        return {"type": "MultiPolygon", "coordinates": polygons}




    bboxes = [_ring_bbox(ring) for ring in outers]
    n_outers = len(outers)
    ring_indices: list = [None] * n_outers
    bbox_hits = [0] * n_outers

    for hole in inners:
        x, y = hole[0]
        holder = None
        for idx in range(n_outers):
            bx0, by0, bx1, by1 = bboxes[idx]
            if not (bx0 <= x <= bx1 and by0 <= y <= by1):
                continue
            ridx = ring_indices[idx]
            if ridx is not None:
                inside = _ring_index_contains(x, y, ridx)
            else:
                hits = bbox_hits[idx] + 1
                bbox_hits[idx] = hits
                outer = outers[idx]
                if hits >= 2 and len(outer) >= 32:
                    ridx = _ring_index(outer)
                    ring_indices[idx] = ridx
                    inside = _ring_index_contains(x, y, ridx)
                else:
                    inside = _ring_contains(x, y, outer)
            if inside:
                holder = polygons[idx]
                break
        if holder is None:
            return None
        holder.append(hole)
    return {"type": "MultiPolygon", "coordinates": polygons}



_OSM_NO_AREA = 1e-12


def _osm_rings(parts: list) -> list | None:






    rings = [list(part) for part in parts if len(part) >= 4 and part[0] == part[-1]]
    runs = {index: part for index, part in enumerate(parts) if not (len(part) >= 4 and part[0] == part[-1])}
    ends: dict = {}
    for index, run in runs.items():
        ends.setdefault(run[0], []).append(index)
        ends.setdefault(run[-1], []).append(index)

    def take(index: int) -> list:
        run = runs.pop(index)
        ends[run[0]].remove(index)
        ends[run[-1]].remove(index)
        return run

    while runs:
        breathe(len(rings))
        ring = list(take(next(iter(runs))))
        while ring[0] != ring[-1]:
            following = ends.get(ring[-1])
            if not following:
                return None
            run = take(following[0])
            ring.extend(run[1:] if run[0] == ring[-1] else run[-2::-1])
        rings.append(ring)
    for ring in rings:
        if len(ring) < 4:
            return None
        it = iter(ring)
        x0, y0 = next(it)
        area2 = 0.0
        for x1, y1 in it:
            area2 += x0 * y1 - x1 * y0
            x0, y0 = x1, y1
        if abs(area2) < _OSM_NO_AREA:
            return None
    return rings


def _geojson_bounds(features: list, cap: int = 400_000) -> tuple | None:

    west = south = east = north = None
    seen = 0

    def walk(coords) -> bool:

        nonlocal west, south, east, north, seen
        if not isinstance(coords, (list, tuple)) or not coords:
            return True
        c0 = coords[0]
        if (type(c0) is float or type(c0) is int) and len(coords) >= 2:
            c1 = coords[1]
            if type(c1) is float or type(c1) is int:
                lon, lat = float(c0), float(c1)
                if west is None:
                    west = east = lon
                    south = north = lat
                else:
                    if lon < west:
                        west = lon
                    elif lon > east:
                        east = lon
                    if lat < south:
                        south = lat
                    elif lat > north:
                        north = lat
                seen += 1
                return seen < cap
        if _is_number(c0) and len(coords) >= 2 and _is_number(coords[1]):
            lon, lat = float(c0), float(coords[1])
            if west is None:
                west = east = lon
                south = north = lat
            else:
                if lon < west:
                    west = lon
                elif lon > east:
                    east = lon
                if lat < south:
                    south = lat
                elif lat > north:
                    north = lat
            seen += 1
            return seen < cap
        return all(walk(item) for item in coords)

    def scan_seq(seq) -> bool:

        nonlocal west, south, east, north, seen
        for pt in seq:
            tpt = type(pt)
            if (tpt is tuple or tpt is list) and len(pt) >= 2:
                lon = pt[0]
                lat = pt[1]
                tlon = type(lon)
                tlat = type(lat)
                if (tlon is float or tlon is int) and (tlat is float or tlat is int):
                    if west is None:
                        west = east = float(lon)
                        south = north = float(lat)
                    else:
                        if lon < west:
                            west = float(lon)
                        elif lon > east:
                            east = float(lon)
                        if lat < south:
                            south = float(lat)
                        elif lat > north:
                            north = float(lat)
                    seen += 1
                    if seen >= cap:
                        return False
                    continue
            if not walk(pt):
                return False
        return True

    for feature in features:
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        if not isinstance(geometry, dict):
            continue
        coords = geometry.get("coordinates")
        if not isinstance(coords, (list, tuple)) or not coords:
            continue
        gtype = geometry.get("type")
        if gtype == "Polygon" or gtype == "MultiLineString":
            ok = True
            for ring in coords:
                if isinstance(ring, (list, tuple)):
                    if not scan_seq(ring):
                        ok = False
                        break
                elif not walk(ring):
                    ok = False
                    break
            if not ok:
                break
        elif gtype == "LineString" or gtype == "MultiPoint":
            if isinstance(coords[0], (list, tuple)):
                if not scan_seq(coords):
                    break
            elif not walk(coords):
                break
        elif gtype == "MultiPolygon":
            ok = True
            for poly in coords:
                if isinstance(poly, (list, tuple)):
                    for ring in poly:
                        if isinstance(ring, (list, tuple)):
                            if not scan_seq(ring):
                                ok = False
                                break
                        elif not walk(ring):
                            ok = False
                            break
                    if not ok:
                        break
                elif not walk(poly):
                    ok = False
                    break
            if not ok:
                break
        elif not walk(coords):
            break
    return (west, south, east, north) if west is not None else None


def _beyond_bbox(features: list, box: tuple) -> dict | None:









    return _reach_past(_geojson_bounds(features), box)


def _reach_past(bounds, box: tuple) -> dict | None:

    west, south, east, north = box
    span_x, span_y = limits.lon_span(west, east), abs(north - south)
    if not bounds or span_x <= 0 or span_y <= 0:
        return None
    if limits.crosses_180(west, east) and bounds[2] - bounds[0] > 180:

        return None
    times = max(abs(bounds[2] - bounds[0]) / span_x, abs(bounds[3] - bounds[1]) / span_y)
    if times < 3.0:
        return None
    return {
        "times_wider": round(times, 1),
        "extent": [round(value, 6) for value in bounds],
        "note": "A feature crossing the box arrives whole, so the layer reaches past it.",
        "note_hint": "overpass_whole_features",
    }


def _geometry_counts(features: list) -> dict:
    counts: dict[str, int] = {}
    for f in features:
        name = f["geometry"]["type"]
        counts[name] = counts.get(name, 0) + 1
    return counts




__all__ = [
    "_LIFTED_CHECK_EVERY",
    "_LIFTED_FAMILIES",
    "_LoadStopped",
    "_OSM_GEOMETRY_TYPES",
    "_OSM_STREAM_CONVERT_SHARE",
    "_OSM_STREAM_DISK_SHARE",
    "_OSM_STREAM_DOWNLOAD_SHARE",
    "_OSM_STREAM_MIN_BYTES",
    "_OSM_STREAM_QUERY_SHARE",
    "_OSM_STREAM_SILENCE_S",
    "_OVERPASS_TIMEOUT_MARKERS",
    "_OverpassFile",
    "_beyond_bbox",
    "_geometry_counts",
    "_osm_stream_convert",
    "_osm_to_geojson",
    "_overpass_timeout_remark",
    "_reach_past",
    "_with_drawable_out",
    "_with_overpass_settings",
]
