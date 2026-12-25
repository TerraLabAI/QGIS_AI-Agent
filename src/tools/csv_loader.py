# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import csv
import io
import itertools
import os
import re
import unicodedata
from urllib.parse import quote

from qgis.core import QgsCoordinateReferenceSystem, QgsFeatureRequest, QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QUrl

from ..core import tuning
from ..core.background import on_main_thread, run_on_main_thread
from ..core.qt_compat import enum_member
from ..core.text_encoding import detect_encoding, python_codec
from ..core.tool_registry import coded_fact, tool_error
from . import crs_landing
from .data_common import built_here, worker_options

CSV_EXTENSIONS = (".csv", ".tsv", ".txt")

_DECIMAL_COMMA = re.compile(r"^-?\d+,\d+$")


def _norm(name: str) -> str:


    kept = unicodedata.normalize("NFC", name).lower()
    return "".join(c for c in kept if c.isdecimal() or (c.isalpha() and c not in "ºª"))



_UNIT_WORDS = frozenset({"m", "deg", "dd", "dec", "wgs84", "epsg", "4326"})
_WORD_EDGE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[0-9])(?=[^0-9])|(?<=[^0-9])(?=[0-9])")


def _words(header: str) -> list:



    out = []
    for chunk in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", header)):
        if chunk.lower() in _UNIT_WORDS:
            continue
        out += [w for w in _WORD_EDGE.sub(" ", chunk).lower().split() if w not in _UNIT_WORDS]
    return out


def _column(keys: dict, words: list, kind: str, exclude=None):


    names = [_norm(n) for n in _column_names(kind)]
    for k in names:
        if k in keys and keys[k] != exclude:
            return keys[k]
    for k in names:
        for h, ws in words:
            if k in ws and h != exclude:
                return h
    return None


_HEMISPHERE = re.compile(r"^(?:([-+]?[\d.,]+)\s*\u00b0?\s*([NSEWnsew])|([NSEWnsew])\s*([-+]?[\d.,]+)\s*\u00b0?)$")


def _column_numbers(body: list, i: int):


    values, fine, coarse = [], 0, 0
    for r in body:
        cell = r[i].strip() if i < len(r) else ""
        if not cell:
            continue
        sign = 1.0
        hemi = _HEMISPHERE.match(cell)
        if hemi:
            cell = hemi.group(1) or hemi.group(4)
            sign = -1.0 if (hemi.group(2) or hemi.group(3)).upper() in "SW" else 1.0
        cell = cell.replace(",", ".")
        if _DECIMAL_POINT.match(cell) is None and not _INTEGER.match(cell):
            return None
        values.append(sign * float(cell))
        places = len(cell.partition(".")[2])
        fine += places >= 4
        coarse += places >= 3
    return (values, fine / len(values), coarse / len(values)) if len(values) >= 3 else None


def _pair_from_values(header: list, body: list, headerless: bool = False):





    cols = [_column_numbers(body, i) for i in range(len(header))]
    grid_pairs = []

    def read(i: int, j: int):
        a, b = cols[i], cols[j]
        if not a or not b:
            return None
        (va, vb) = a[0], b[0]
        ra, rb = (min(va), max(va)), (min(vb), max(vb))
        if min(ra[0], rb[0]) >= 1e4 and max(ra[1], rb[1]) <= 1e7 and min(ra[1] - ra[0], rb[1] - rb[0]) > 100:



            a_east, b_east = ra[0] >= 1e5 and ra[1] <= 9e5, rb[0] >= 1e5 and rb[1] <= 9e5
            if a_east != b_east:
                return (header[j], header[i]) if a_east else (header[i], header[j])
            if a_east and not headerless:
                grid_pairs.append((header[j], header[i]))
            return None
        spread = min(ra[1] - ra[0], rb[1] - rb[0])
        if spread <= 0.01:
            return None

        if min(a[1], b[1]) < 0.6 and not (spread > 0.1 and min(a[2], b[2]) >= 0.6):
            return None
        if ra[0] < 0 < ra[1] and rb[0] < 0 < rb[1]:
            return None


        if max(abs(x) for x in (*ra, *rb)) <= 1.5:
            return None
        a90, b90 = max(abs(x) for x in ra) <= 90, max(abs(x) for x in rb) <= 90
        a180, b180 = max(abs(x) for x in ra) <= 180, max(abs(x) for x in rb) <= 180
        if a90 and b90:


            return None
        if a90 and b180:
            return header[i], header[j]
        if b90 and a180:
            return header[j], header[i]
        return None

    for i in range(len(header) - 1):
        found = read(i, i + 1)
        if found:
            return found
    if len(grid_pairs) == 1:
        return grid_pairs[0]


    apart = [found for found in (read(i, i + gap) for gap in (2, 3) for i in range(len(header) - gap)) if found]
    if len(apart) == 1:
        return apart[0]
    return None, None


_WKT_CELL = re.compile(r"\s*(?:SRID=\d+;\s*)?(?:MULTI)?(?:POINT|LINESTRING|POLYGON|GEOMETRYCOLLECTION)"
                       r"(?:\s+(?:Z|M|ZM))?"
                       r"\s*\(+\s*[-+]?[\d.]", re.IGNORECASE)


def _wkt_from_values(header: list, body: list):


    for i, h in enumerate(header):
        cells = [r[i] for r in body if i < len(r) and r[i].strip()]
        if len(cells) >= 3 and all(_WKT_CELL.match(c) for c in cells):
            return h
    return None


def _column_names(kind: str) -> list:


    return ((tuning.service_doc("vocab_rules") or {}).get("csv_columns") or {}).get(kind) or []


_EPSG_CELL = re.compile(r"(?:EPSG:)?(\d{4,6})", re.IGNORECASE)


def _crs_in_column(path: str, header: list, body: list, delimiter: str, projected: bool):


    index = next((i for i, h in enumerate(header) if _norm(h).startswith("epsg")), None)
    codes = {r[index].strip() for r in body if index < len(r)} if index is not None else set()
    code = _EPSG_CELL.fullmatch(codes.pop()) if len(codes) == 1 else None
    if not code:
        return None
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - 16384))
        tail = fh.read().decode("latin-1").splitlines()[1:]
    try:
        last = [_EPSG_CELL.fullmatch(r[index].strip()) for r in csv.reader(tail, delimiter=delimiter)
                if len(r) == len(header)]
    except csv.Error:
        return None
    if any(cell and cell.group(1) != code.group(1) for cell in last):
        return None
    found = QgsCoordinateReferenceSystem(f"EPSG:{code.group(1)}")
    return (found.authid(), header[index]) if found.isValid() and found.isGeographic() != projected else None


def _delimiter(sample: str) -> str:


    best, best_key = "", (0, 0)
    for cand in ",;\t|":
        if cand not in sample:
            continue
        tally: dict = {}
        try:
            for r in itertools.islice(csv.reader(io.StringIO(sample), delimiter=cand), 50):
                if len(r) > 1:
                    tally[len(r) - 1] = tally.get(len(r) - 1, 0) + 1
        except csv.Error:
            pass
        for count, n in tally.items():
            if (n, count) > best_key:
                best, best_key = cand, (n, count)
    if best:
        return best
    return ";" if sample.count(";") > sample.count(",") else ","


def sniff(path: str, encoding: str = "") -> dict:


    with open(path, "rb") as fh:
        raw = fh.read(65536)
    found = detect_encoding(raw)

    read_how = "given" if encoding else "declared" if found in ("UTF-8", "UTF-16") else "assumed"
    encoding = encoding or found


    try:
        sample = raw.decode("utf-8-sig" if encoding == "UTF-8" else python_codec(encoding), errors="replace")
    except LookupError:

        sample = raw.decode("latin-1")
    delimiter = _delimiter(sample)




    try:
        rows = list(itertools.islice(csv.reader(io.StringIO(sample), delimiter=delimiter), 50))
    except csv.Error:

        rows = [line.split(delimiter) for line in sample.splitlines()[:50]]
    rows = [r for r in rows if r]
    headerless = bool(rows) and _is_data_row(rows[0], rows[1:])
    if headerless:


        width = max(len(r) for r in rows)
        header, body = [f"field_{i + 1}" for i in range(width)], rows
    else:


        header, body = ([h.strip() for h in rows[0]] if rows else []), rows[1:]
    keys = {_norm(h): h for h in header}
    words = [(h, _words(h)) for h in header]
    lat = _column(keys, words, "lat")
    lon = _column(keys, words, "lon", exclude=lat)
    wkt = _column(keys, words, "wkt")
    if not (lat or lon or wkt):
        wkt = _wkt_from_values(header, body)
    from_values = not (lat or lon or wkt)
    if from_values:
        lat, lon = _pair_from_values(header, body, headerless)
    decimal = "."
    projected = False
    box = None
    if lat and lon and body:
        i_lat, i_lon = header.index(lat), header.index(lon)
        cells = [r[i] for r in body for i in (i_lat, i_lon) if i < len(r)]



        if any(_DECIMAL_COMMA.match(c.strip()) for c in cells):
            decimal = ","
        xs = _numbers(r[i_lon] for r in body if i_lon < len(r))
        ys = _numbers(r[i_lat] for r in body if i_lat < len(r))
        projected = bool(xs and ys) and not lonlat_fits(min(xs), max(xs), min(ys), max(ys))
        if xs and ys:
            box = (min(xs), min(ys), max(xs), max(ys))
    if decimal == "." and _decimal_comma(body, delimiter):
        decimal = ","

    kinds = []
    if wkt and body:
        i_wkt = header.index(wkt)
        kinds = list(dict.fromkeys(_WKT_TYPE.match(r[i_wkt]).group(1).upper() for r in body
                                   if i_wkt < len(r) and _WKT_TYPE.match(r[i_wkt])))
    crs_column = None
    if lat and lon and box and not headerless:
        crs_column = _crs_in_column(path, header, body, delimiter, projected)
    return {"delimiter": delimiter, "header": header, "headerless": headerless, "rows": len(body),
            "crs_column": crs_column,
            "lat": lat, "lon": lon, "wkt": wkt, "wkt_types": kinds, "decimal": decimal, "projected": projected,
            "encoding": encoding, "encoding_from": read_how, "box": box,
            "mixed_line_endings": _mixed_line_endings(sample),
            "coordinates_from": "values" if from_values and lat else "names"}


def _mixed_line_endings(sample: str) -> bool:





    crlf = lf = 0
    quoted = False
    for line in sample.split("\n")[:-1]:
        quoted ^= line.count('"') % 2 == 1
        if not quoted:
            crlf += line.endswith("\r")
            lf += not line.endswith("\r")
    return bool(crlf and lf)










_DECIMAL_POINT = re.compile(r"^-?\d+\.\d+$")
_GROUPS = re.compile(r"^-?\d{1,3}(,\d{3})+$")
_TWO_GROUPS = re.compile(r"^-?\d{1,3}(,\d{3}){2,}(\.\d+)?$")


def _decimal_comma(body: list, delimiter: str) -> bool:




    comma = clear = False
    for row in body:
        for cell in row:
            cell = cell.strip()
            if _DECIMAL_POINT.match(cell) or _TWO_GROUPS.match(cell):
                return False
            if _DECIMAL_COMMA.match(cell):
                comma = True
                clear = clear or not _GROUPS.match(cell)
    return comma and (clear or delimiter == ";")


_WKT_TYPE = re.compile(r"\s*(?:SRID=\d+;\s*)?([A-Za-z]+(?:\s+(?:Z|M|ZM))?)\s*(?:\(|EMPTY)", re.IGNORECASE)














_DATE_OR_TIME = re.compile(r"^(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}([ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?)?"
                           r"|\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?)$")
_FRACTION = re.compile(r"^[-+]?\d*[.,]\d+([eE][-+]?\d+)?$")
_INTEGER = re.compile(r"^[-+]?\d+$")


def _cell_kind(cell: str) -> str:

    cell = cell.strip()
    if not cell:
        return ""
    if _DATE_OR_TIME.match(cell) or _FRACTION.match(cell):
        return "marked"
    return "integer" if _INTEGER.match(cell) else "text"


def _is_data_row(first: list, body: list) -> bool:


    if not body:
        return False
    marked = False
    for i, cell in enumerate(first):
        kind = _cell_kind(cell)
        if not kind:
            continue
        below = {_cell_kind(r[i]) for r in body if i < len(r)} - {""}
        numeric = {"marked", "integer"}
        if kind == "text":
            if not below or below & numeric:
                return False
        elif not below or not below <= numeric:
            return False
        marked = marked or kind == "marked"
    return marked


def _numbers(cells) -> list[float]:

    out = []
    for cell in cells:
        try:
            out.append(float(cell.strip().replace(",", ".")))
        except ValueError:
            continue
    return out


def lonlat_fits(xmin: float, xmax: float, ymin: float, ymax: float) -> bool:






    def fits(x0, x1, y0, y1):
        return x0 >= -180.0 and x1 <= 180.0 and y0 >= -90.0 and y1 <= 90.0
    return fits(xmin, xmax, ymin, ymax) or fits(ymin, ymax, xmin, xmax)


def build_uri(path: str, info: dict, crs: str | None = None) -> tuple[str, str]:


    delimiter = "\\t" if info["delimiter"] == "\t" else info["delimiter"]
    params = ["type=csv", "delimiter=" + delimiter, "detectTypes=yes", "trimFields=yes",


              "encoding=" + info.get("encoding", "UTF-8")]
    if info.get("headerless"):
        params.append("useHeader=no")
    if info["decimal"] == ",":
        params.append("decimalPoint=,")
    geometry = "none"
    if info.get("wkt"):
        params.append("wktField=" + quote(info["wkt"]))
        geometry = "wkt"
    elif info.get("lat") and info.get("lon"):
        params += ["xField=" + quote(info["lon"]), "yField=" + quote(info["lat"])]
        geometry = "point"
    else:
        params.append("geomType=none")
    if geometry != "none":
        params.append("crs=" + (crs or (info.get("crs_column") or ("EPSG:4326",))[0]))


    file_url = bytes(QUrl.fromLocalFile(os.path.abspath(path)).toEncoded()).decode("ascii")
    return file_url + "?" + "&".join(params), geometry


_GEOMETRY_SAMPLE_LIMIT = 2000


def _geometry_check(layer, geometry: str, info: dict) -> str | None:

    if geometry not in ("point", "wkt"):
        return None
    lat_field, lon_field = info.get("lat"), info.get("lon")
    lat_idx = layer.fields().indexOf(lat_field) if lat_field else -1
    lon_idx = layer.fields().indexOf(lon_field) if lon_field else -1
    total = 0
    empty = 0
    swap_suspect = False
    request = QgsFeatureRequest().setLimit(_GEOMETRY_SAMPLE_LIMIT)



    if lat_idx >= 0 and lon_idx >= 0 and not info.get("projected"):
        request.setSubsetOfAttributes(sorted({lat_idx, lon_idx}))
    else:
        request.setNoAttributes()
    for feat in layer.getFeatures(request):
        total += 1
        geom = feat.geometry()
        if geom is None or geom.isEmpty():
            empty += 1
        if lat_idx >= 0 and lon_idx >= 0 and not info.get("projected"):
            try:
                lat_val, lon_val = float(feat[lat_idx]), float(feat[lon_idx])
            except (TypeError, ValueError):
                continue
            if abs(lat_val) > 90 and abs(lon_val) <= 90:
                swap_suspect = True

    if swap_suspect:
        return "csv_lat_lon_swapped"
    if total and empty * 2 > total:
        return "csv_rows_without_geometry"
    return None


def read_as(layer, encoding: str, how: str) -> dict:





    words = [field.name() for field in layer.fields()]
    for feature in layer.getFeatures(QgsFeatureRequest().setLimit(1)):
        words += [value for value in feature.attributes() if isinstance(value, str)]
    sample = [word[:40] for word in dict.fromkeys(words) if not word.isascii()][:4]
    return {"read_as": encoding, "from": how, **({"sample": sample} if sample else {}),
            **(coded_fact(hint="encoding_assumed") if how == "assumed" else {})}


def _geometry_kind_of(layer) -> str:

    try:
        from qgis.core import QgsWkbTypes

        wkb = layer.wkbType()
        if wkb in (QgsWkbTypes.Type.NoGeometry, QgsWkbTypes.Type.Unknown):
            return "none"
        flat = QgsWkbTypes.flatType(QgsWkbTypes.singleType(wkb))
        return "point" if flat == QgsWkbTypes.Type.Point else "wkt"
    except Exception:  # noqa: BLE001
        return "none"





_WORLD_WIDTH_DEGREES = 90.0


_AREA_MARGIN_DEGREES = 1.0


def _fits_area(candidate, extent) -> bool | None:


    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform

    try:
        bounds = candidate.bounds()
        if bounds.isEmpty() or bounds.width() >= _WORLD_WIDTH_DEGREES:
            return None
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        box = QgsCoordinateTransform(candidate, wgs84, QgsProject.instance()).transformBoundingBox(extent)
    except Exception:  # noqa: BLE001
        return False
    margin = _AREA_MARGIN_DEGREES
    return (box.xMinimum() >= bounds.xMinimum() - margin and box.xMaximum() <= bounds.xMaximum() + margin
            and box.yMinimum() >= bounds.yMinimum() - margin and box.yMaximum() <= bounds.yMaximum() + margin)


def _covers(candidate, extent) -> bool:

    return _fits_area(candidate, extent) is True


def _sidecar_crs(path: str):

    from qgis.core import QgsCoordinateReferenceSystem

    stem = os.path.splitext(path)[0]
    for prj in (stem + ".prj", stem + ".PRJ"):
        if not os.path.isfile(prj):
            continue
        try:
            with open(prj, encoding="utf-8", errors="replace") as fh:
                crs = QgsCoordinateReferenceSystem.fromWkt(fh.read().strip())
        except OSError:
            return None
        if crs.isValid() and not crs.isGeographic():
            return crs, os.path.basename(prj)
    return None


def _project_candidates(extent) -> list:

    project = QgsProject.instance()
    sources = [(project.crs(), "the project CRS")]
    sources += [(layer.crs(), f"the CRS of layer '{layer.name()}'") for layer in project.mapLayers().values()]
    found: dict = {}
    for candidate, origin in sources:
        if not candidate.isValid() or candidate.isGeographic():
            continue
        key = candidate.authid() or candidate.toWkt()
        if key not in found and _covers(candidate, extent):
            found[key] = (candidate, origin)
    return list(found.values())


def _outside_named_crs(path: str, named, extent):

    if extent.isNull() or _fits_area(named, extent) is not False:
        return None
    label = named.authid() or named.description()
    candidates = [c.authid() for c, _origin in _project_candidates(extent) if c.authid() and c.authid() != label]
    box = [round(v, 2) for v in (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())]
    return tool_error(
        f"CRS_OUTSIDE_AREA: read in {label}, the coordinates of {os.path.basename(path)} ({box}) land outside "
        f"the area {label} is defined for, so they were not written in it. Nothing was loaded.",
        code="INVALID_ARGS",
        hint="csv_crs_outside_area", variant="candidates" if candidates else "none",
        crs=label, coordinates=box, candidate_crs=candidates)


def _off_project(path: str, named, extent):







    anchor_list = crs_landing.anchors()
    if extent.isNull() or not anchor_list:
        return None
    on, km = crs_landing.landing(named, extent, anchor_list)
    if on:
        return None
    label = named.authid() or named.description()
    found = crs_landing.candidates(extent, anchor_list, exclude=named.authid())
    if not found:
        return None
    best = found[0]
    where = ", ".join(f"'{n}'" for n in best["lands_on"])
    far = f"{km:.0f} km from every layer of the project" if km is not None else "nowhere near the project"
    box = [round(v, 2) for v in (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())]
    candidate_crs = [c["crs"] for c in found[:3]]
    facts = {"km": round(km)} if km is not None else {}
    return tool_error(
        f"CRS_OFF_PROJECT: read in {label}, the coordinates of {os.path.basename(path)} ({box}) land {far}; "
        f"{crs_landing.sentence(found)}. Nothing was loaded.",
        code="INVALID_ARGS",
        hint="csv_crs_off_project", crs=label, candidate_crs=candidate_crs, best=best["crs"], lands_on=where,
        coordinates=box, **facts)


def _rounded_box(extent) -> list:
    return [round(extent.xMinimum(), 3), round(extent.yMinimum(), 3),
            round(extent.xMaximum(), 3), round(extent.yMaximum(), 3)]


def _projected_source(path: str, layer, info: dict, crs: str | None):




















    from qgis.core import QgsRectangle

    try:
        extent = QgsRectangle(layer.extent())
        if not layer.crs().isGeographic():
            if info.get("crs_column") and not crs:


                return None
            return _outside_named_crs(path, layer.crs(), extent) or _off_project(path, layer.crs(), extent)
    except Exception:  # noqa: BLE001
        return None
    if extent.isNull() or lonlat_fits(extent.xMinimum(), extent.xMaximum(), extent.yMinimum(), extent.yMaximum()):
        return None
    base = os.path.basename(path)
    columns = (f"columns {info.get('lon')}/{info.get('lat')}" if info.get("lat") and info.get("lon")
               else f"WKT column {info.get('wkt')}")
    def num(value: float) -> str:
        return f"{value:.0f}" if abs(value) >= 1000 else f"{value:.6g}"
    numbers = (f"x runs from {num(extent.xMinimum())} to {num(extent.xMaximum())} and y from "
               f"{num(extent.yMinimum())} to {num(extent.yMaximum())}")
    if crs:
        return tool_error(
            f"PROJECTED_COORDINATES: {base} was asked for in {crs}, a longitude/latitude CRS, but its "
            f"{columns} hold projected coordinates ({numbers}). Nothing was loaded.",
            "INVALID_ARGS", hint="csv_projected_coordinates", variant="given", coordinates=_rounded_box(extent))
    sidecar = _sidecar_crs(path)
    if sidecar is not None:
        found, prj = sidecar
        label = found.authid() or found.description()
        return found, (f"Loaded in {label}, read from {prj} next to the file: the coordinates are projected "
                       f"({numbers}), not longitude/latitude.")
    candidates = _project_candidates(extent)
    if len(candidates) == 1:
        found, origin = candidates[0]
        label = found.authid() or found.description()
        return found, (f"No CRS was given and the coordinates are projected ({numbers}), not longitude/latitude: "
                       f"loaded in {label}, {origin}, the only one in the project whose area of use holds them. "
                       f"crs=<EPSG code> loads them in another CRS the source names.")
    named = ", ".join(f"{(c.authid() or c.description())} ({origin})" for c, origin in candidates)

    landing = crs_landing.candidates(extent, crs_landing.anchors())
    candidate_crs = list(dict.fromkeys([c["crs"] for c in landing[:3]]
                                       + [c.authid() for c, _origin in candidates if c.authid()]))
    message = (f"PROJECTED_COORDINATES: the {columns} of {base} hold projected coordinates ({numbers}), not "
               f"longitude/latitude, and nothing says which CRS they are in. Loaded as EPSG:4326 they "
               f"would land nowhere, so nothing was loaded."
               + (f" More than one CRS of the project fits them: {named}." if candidates else "")
               + (f" Read against the project's layers: {crs_landing.sentence(landing)}." if landing else ""))
    if landing:
        return tool_error(message, "INVALID_ARGS", hint="csv_projected_coordinates", variant="landing",
                          candidate_crs=candidate_crs, crs=landing[0]["crs"],
                          lands_on=[repr(n) for n in landing[0]["lands_on"]])

    return tool_error(message, "INVALID_ARGS", hint="csv_projected_coordinates", candidate_crs=candidate_crs,
                      coordinates=_rounded_box(extent))


def rows_without_point(layer) -> int:


    flag = enum_member(QgsFeatureRequest, "Flag", "NoGeometry")
    rows = sum(1 for _ in layer.getFeatures(QgsFeatureRequest().setFlags(flag).setNoAttributes()))
    return max(0, rows - layer.featureCount())


def _with_every_point(layer, path: str, name: str, info: dict, crs, prepared: dict):





    missing = rows_without_point(layer)
    if missing and info["decimal"] == ".":
        comma_uri, _ = build_uri(path, dict(info, decimal=","), crs)
        other = QgsVectorLayer(comma_uri, name, "delimitedtext", worker_options())
        if other.isValid() and other.featureCount() > layer.featureCount():
            sip.delete(layer)
            layer, info["decimal"], prepared["uri"] = other, ",", comma_uri
            missing = rows_without_point(layer)
        else:
            sip.delete(other)
    prepared["rows_without_point"] = missing
    return layer


_STRAY_SHARE = 0.1
_IN_DEGREES = "$x BETWEEN -180 AND 180 AND $y BETWEEN -90 AND 90"


def _without_stray_rows(layer, name: str, info: dict, crs, prepared: dict):




    extent, rows = layer.extent(), layer.featureCount()
    if (crs or info.get("crs_column") or not rows or extent.isNull()
            or lonlat_fits(extent.xMinimum(), extent.xMaximum(), extent.yMinimum(), extent.yMaximum())):
        return layer
    uri = f"{prepared['uri']}&subset={quote(_IN_DEGREES)}"
    kept = QgsVectorLayer(uri, name, "delimitedtext", worker_options())
    stray = rows - kept.featureCount() if kept.isValid() else rows
    if not 0 < stray <= max(1, rows * _STRAY_SHARE) or kept.featureCount() < 2:
        sip.delete(kept)
        return layer
    sip.delete(layer)
    prepared.update(uri=uri, stray_rows=stray)
    return kept


def prepare_csv(path: str, name: str, crs: str | None = None, encoding: str = "") -> dict | None:







    try:
        info = sniff(path, encoding)
    except OSError:
        return None
    uri, geometry = build_uri(path, info, crs)
    prepared = {"info": info, "uri": uri, "geometry": geometry}

    def make():
        layer = QgsVectorLayer(uri, name, "delimitedtext", worker_options())
        if layer.isValid():
            if geometry == "point":
                layer = _with_every_point(layer, path, name, info, crs, prepared)
                layer = _without_stray_rows(layer, name, info, crs, prepared)
            prepared["geometry_note"] = _geometry_check(layer, geometry, info)
            return layer

        sip.delete(layer)
        prepared["ogr"] = True
        fallback = QgsVectorLayer(path, name, "ogr", worker_options())
        if fallback.isValid():
            prepared["geometry_note"] = _geometry_check(fallback, _geometry_kind_of(fallback), info)
        return fallback


    prepared["handle"] = built_here(make)
    return prepared if prepared["handle"] is not None else None


def add_csv(path: str, name: str, crs: str | None = None, timeout: float = 60, encoding: str = "") -> dict:







    if on_main_thread():
        return load_csv(path, name, crs, encoding=encoding)
    prepared = prepare_csv(path, name, crs, encoding)
    if prepared is None:
        return run_on_main_thread(lambda: load_csv(path, name, crs, encoding=encoding), timeout=timeout)
    held = [prepared]
    try:
        decided = run_on_main_thread(lambda: _csv_decision(path, prepared, crs), timeout=timeout)
        if isinstance(decided, tuple) and decided[0].authid():
            again = prepare_csv(path, name, decided[0].authid(), encoding)
            if again is not None and not again.get("ogr"):
                again.update(decided=decided, rebuilt=True)
                held.append(again)
                prepared = again
        if "decided" not in prepared:
            prepared["decided"] = decided
        chosen = prepared
        return run_on_main_thread(lambda: load_csv(path, name, crs, chosen), timeout=timeout)
    finally:
        for each in held:
            each["handle"].release()


def _csv_decision(path: str, prepared: dict, crs: str | None):


    layer = prepared["handle"].peek()
    if layer is None or prepared.get("ogr") or not layer.isValid() or prepared["geometry"] == "none":
        return None
    return _projected_source(path, layer, prepared["info"], crs)


def load_csv(path: str, name: str, crs: str | None = None, prepared: dict | None = None,
             encoding: str = "") -> dict:


    if prepared is not None:
        info, uri, geometry = prepared["info"], prepared["uri"], prepared["geometry"]
        layer = prepared["handle"].take()
        if layer is None:
            return load_csv(path, name, crs, encoding=encoding)
    else:
        try:
            info = sniff(path, encoding)
        except OSError as exc:
            return tool_error(f"Cannot read {os.path.basename(path)}: {exc}")
        uri, geometry = build_uri(path, info, crs)
        layer = QgsVectorLayer(uri, name, "delimitedtext")
    checked = layer if prepared is not None else None
    crs_note = ""
    if prepared is not None and prepared.get("ogr"):

        if not layer.isValid():
            return tool_error(f"Failed to load the table from: {path}")
        geometry = _geometry_kind_of(layer)
    elif not layer.isValid():
        layer = QgsVectorLayer(path, name, "ogr")
        if not layer.isValid():
            return tool_error(f"Failed to load the table from: {path}")


        geometry = _geometry_kind_of(layer)
    elif geometry != "none":

        if info.get("crs_column") and not crs:
            crs_note = "The coordinates are read in {}, the code in the column {!r}.".format(*info["crs_column"])
        decided = (prepared["decided"] if prepared is not None and "decided" in prepared
                   else _projected_source(path, layer, info, crs))
        if isinstance(decided, dict):
            return decided
        if decided is not None:
            source_crs, crs_note = decided
            if source_crs.authid() and not (prepared is not None and prepared.get("rebuilt")):
                uri, geometry = build_uri(path, info, source_crs.authid())
                layer = QgsVectorLayer(uri, name, "delimitedtext")
            else:
                layer.setCrs(source_crs)
    QgsProject.instance().addMapLayer(layer)
    out = {
        "name": layer.name(),
        "layer_id": layer.id(),
        "feature_count": layer.featureCount(),
        "crs": layer.crs().authid() if geometry != "none" else (layer.crs().authid() or ""),
        "geometry": geometry,
        "delimiter": info["delimiter"],
        "fields": [f.name() for f in layer.fields()][:40],
    }
    if geometry == "point":
        out["x_field"], out["y_field"] = info["lon"], info["lat"]
        if info.get("coordinates_from") == "values":

            out["_note"] = (f"No column is named as coordinates; x and y were read from the values of "
                            f"{info['lon']!r} and {info['lat']!r}. If they are not coordinates, the attribute "
                            "table holds every row as read; ignore the points.")
        if info["decimal"] == ",":
            out["decimal_separator"] = ","
    elif geometry == "wkt":

        out["wkt_field"] = info.get("wkt")
        out["_note"] = f"Geometry read from the WKT column {info.get('wkt')!r}."
        out["wkt_hint"] = "csv_wkt_crs"
    else:
        out["_note"] = "No latitude/longitude or WKT column found: loaded as an attribute table without geometry."
        out["table_note"] = coded_fact(hint="csv_no_coordinates")
    if crs_note:
        out["_note"] = f"{crs_note} {out['_note']}" if out.get("_note") else crs_note
    if info["encoding_from"] != "declared":
        out["encoding"] = read_as(layer, info["encoding"], info["encoding_from"])
    if info.get("mixed_line_endings"):
        out["line_endings"] = coded_fact(hint="csv_mixed_line_endings")
    geometry_note = (prepared.get("geometry_note") if checked is not None and layer is checked
                     else _geometry_check(layer, geometry, info))
    if geometry_note:
        out["geometry_hint"] = geometry_note
    if checked is not None and layer is checked and prepared.get("rows_without_point"):
        out["rows_without_point"] = prepared["rows_without_point"]
    if checked is not None and layer is checked and prepared.get("stray_rows"):
        stray = prepared["stray_rows"]
        note = (f"{stray} row{'s' if stray > 1 else ''} of the file hold coordinates that are no longitude/latitude "
                "and are hidden by the layer's filter; clearing the filter shows them, far off the map.")
        out["_note"] = f"{out['_note']} {note}" if out.get("_note") else note
    return out
