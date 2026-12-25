# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsLayerMetadata,
    QgsVectorFileWriter,
    QgsWkbTypes,
)
from qgis.PyQt.QtXml import QDomDocument, QDomImplementation

from ..core.host_platform import remove_quietly, retry_file_op
from ..core.logger import log_warning
from ..core.qt_compat import field_type
from . import masks

CANDIDATES = "candidates"


RUN_STANDARD = "https://stac-extensions.github.io/mlm/v1.6.0/schema.json"

BANDS = (0.1, 0.2, 0.3, 0.5, 0.7)

NUMBERS = {"confidence": (0.0, 1.0), "min_size_m2": (0.0, 1e9), "max_size_m2": (0.0, 1e12),
           "simplify_m": (0.0, 50.0), "max_points": (0, 500), "round_corners_m": (0.0, 20.0),
           "fill_holes_m2": (0.0, 1e9), "expand_m": (-20.0, 20.0)}
SWITCHES = ("right_angles", "trim_spikes")


def settings_from(args: dict, base: dict) -> dict:

    out = dict(base)
    for key, (low, high) in NUMBERS.items():
        value = args.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
            out[key] = int(value) if key == "max_points" else float(value)
    for key in SWITCHES:
        if isinstance(args.get(key), bool):
            out[key] = args[key]
    return out


def class_defaults(review: dict, mupp: float, confidence: float) -> dict:

    def number(key) -> float:
        value = review.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    return {"confidence": confidence, "min_size_m2": number("min_size_m2"), "max_size_m2": 0.0,
            "simplify_m": round(number("simplify_px") * mupp, 3), "max_points": 0,
            "right_angles": bool(review.get("ortho")), "round_corners_m": 0.0,
            "fill_holes_m2": number("fill_holes_max_m2") if review.get("fill_holes") else 0.0,
            "expand_m": round(number("expand_px") * mupp, 3), "trim_spikes": number("clean_px") > 0}


def _points(shape: QgsGeometry) -> int:
    geometry = shape.constGet()
    return geometry.nCoordinates() if geometry is not None else 0


def _outline(shape: QgsGeometry, applied: dict, unit: float, mupp_units: float) -> QgsGeometry | None:

    holes = applied["fill_holes_m2"] * unit * unit
    if holes > 0:
        shape = shape.removeInteriorRings(holes)
    square = applied["right_angles"]

    def grown(geometry, distance):

        if square:
            return geometry.buffer(distance, 4, Qgis.EndCapStyle.Flat, Qgis.JoinStyle.Miter, 2.0)
        return geometry.buffer(distance, 4)

    if applied["trim_spikes"]:

        reach = 1.5 * mupp_units
        opened = grown(grown(shape, -reach), reach)
        shape = opened if not opened.isEmpty() else shape
        shape = grown(grown(shape, reach), -reach)
    if applied["simplify_m"] > 0:
        shape = shape.simplify(applied["simplify_m"] * unit)
    if square:



        walls = shape.simplify(2 * mupp_units)
        walls = walls if not walls.isEmpty() else shape
        squared = walls.orthogonalize(1e-8, 1000, 15.0)
        shape = squared if squared is not None and not squared.isEmpty() else walls
        straight = shape.simplify(0.1 * mupp_units)
        shape = straight if not straight.isEmpty() else shape
    if applied["round_corners_m"] > 0:
        radius = applied["round_corners_m"] * unit
        rounded = shape.buffer(-radius, 8).buffer(radius, 8)
        shape = rounded if not rounded.isEmpty() else shape
    if applied["expand_m"]:
        shape = shape.buffer(applied["expand_m"] * unit, 5)
    if applied["max_points"] > 0:
        tolerance = max(mupp_units * 0.5, 1e-9)
        for _step in range(24):
            if _points(shape) <= applied["max_points"]:
                break
            thinner = shape.simplify(tolerance)
            if thinner.isEmpty():
                break
            shape, tolerance = thinner, tolerance * 1.5
    return masks.valid_multipolygon(shape)


def _percentile(ordered: list, share: float) -> float:
    if not ordered:
        return 0.0
    return round(ordered[min(len(ordered) - 1, int(share * (len(ordered) - 1) + 0.5))], 1)


def build(candidates: list, run: dict, applied: dict, cancelled=lambda: False, cache: dict | None = None) -> tuple:






    unit = run["units_per_m"]
    mupp_units = run["mupp"] * unit


    merged = masks.merge(candidates, run["seam_min_dim"], run["merge_rule"], run.get("prompt", ""),
                         mupp_units, run.get("prompt_mode", "count") != "map", cancelled)
    if merged is None or cancelled():
        return None, {}
    bands = {f"{low:g}": sum(1 for item in merged if item["score"] >= low) for low in BANDS}
    merged = [item for item in merged if item["score"] >= applied["confidence"]]
    zone = run["zone"]
    dropped = {"too_small": 0, "too_large": 0, "outside_zone": 0}
    objects, areas, points = [], [], []
    for number, item in enumerate(merged):
        if number % 200 == 0 and cancelled():
            return None, {}
        if cache is None:
            shape = _outline(item["geometry"], applied, unit, mupp_units)
        else:
            key = bytes(item["geometry"].asWkb())
            if key not in cache:
                cache[key] = _outline(item["geometry"], applied, unit, mupp_units)
            shape = cache[key]
        if shape is None:
            dropped["too_small"] += 1
            continue
        area = shape.area() / (unit * unit)
        if area < applied["min_size_m2"]:
            dropped["too_small"] += 1
            continue
        if applied["max_size_m2"] and area > applied["max_size_m2"]:
            dropped["too_large"] += 1
            continue
        if not zone.contains(shape.pointOnSurface()):
            dropped["outside_zone"] += 1
            continue
        objects.append({"geometry": shape, "score": item["score"], "area_m2": round(area, 2),
                        "perimeter_m": round(shape.length() / unit, 2)})
        areas.append(area)
        points.append(_points(shape))
    areas.sort()
    points.sort()
    diagnostics = {
        "applied": {key: (round(value, 3) if isinstance(value, float) else value) for key, value in applied.items()},
        "objects_by_confidence": bands,
        "size_m2": {"p10": _percentile(areas, 0.1), "median": _percentile(areas, 0.5),
                    "p90": _percentile(areas, 0.9), "max": round(areas[-1], 1) if areas else 0.0},
        "dropped": dropped, "points_median": int(_percentile(points, 0.5)),
    }
    return objects, diagnostics


def write(path: str, objects: list, candidates: list, prompt: str, layer_name: str, crs, context,
          metadata: QgsLayerMetadata, run: dict) -> None:



    stem, ext = os.path.splitext(path)
    part = f"{stem}.part{ext or '.gpkg'}"
    fields = QgsFields()
    for name, kind in (("det_id", "Int"), ("class", "String"), ("confidence", "Double"),
                       ("area_m2", "Double"), ("perimeter_m", "Double")):
        fields.append(QgsField(name, field_type(kind)))
    rows = [[number + 1, prompt, round(item["score"], 3), item["area_m2"], item["perimeter_m"]]
            for number, item in enumerate(objects)]
    try:
        _write_table(part, layer_name, fields, objects, rows, crs, context, create=True)
        loose = QgsFields()
        for name, kind in (("score", "Double"), ("crop", "Int")):
            loose.append(QgsField(name, field_type(kind)))
        _write_table(part, CANDIDATES, loose, candidates,
                     [[round(item["score"], 4), int(item.get("crop") or 0)] for item in candidates], crs, context,
                     create=False)
        try:
            _stamp(part, layer_name, metadata, run)
        except sqlite3.Error as exc:

            log_warning(f"segment_objects: run record: {exc}")
    except BaseException:
        remove_quietly(part)
        raise

    retry_file_op(os.replace, part, path)


def _stamp(path: str, table: str, metadata: QgsLayerMetadata, run: dict) -> None:



    doc = QDomDocument(QDomImplementation().createDocumentType("qgis", "http://mrcc.com/qgis.dtd", "SYSTEM"))
    root = doc.createElement("qgis")
    root.setAttribute("version", Qgis.version())
    doc.appendChild(root)
    metadata.writeMetadataXml(root, doc)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS gpkg_metadata (id INTEGER CONSTRAINT m_pk PRIMARY KEY ASC NOT NULL, "
                   "md_scope TEXT NOT NULL DEFAULT 'dataset', md_standard_uri TEXT NOT NULL, "
                   "mime_type TEXT NOT NULL DEFAULT 'text/xml', metadata TEXT NOT NULL DEFAULT '')")
        db.execute("CREATE TABLE IF NOT EXISTS gpkg_metadata_reference (reference_scope TEXT NOT NULL, "
                   "table_name TEXT, column_name TEXT, row_id_value INTEGER, timestamp DATETIME NOT NULL "
                   "DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), md_file_id INTEGER NOT NULL, md_parent_id INTEGER, "
                   "CONSTRAINT crmr_mfi_fk FOREIGN KEY (md_file_id) REFERENCES gpkg_metadata(id), "
                   "CONSTRAINT crmr_mpi_fk FOREIGN KEY (md_parent_id) REFERENCES gpkg_metadata(id))")
        for name in ("gpkg_metadata", "gpkg_metadata_reference"):
            db.execute("INSERT INTO gpkg_extensions (table_name, column_name, extension_name, definition, scope) "
                       "SELECT ?, NULL, 'gpkg_metadata', 'http://www.geopackage.org/spec120/#extension_metadata', "
                       "'read-write' WHERE NOT EXISTS (SELECT 1 FROM gpkg_extensions WHERE table_name = ? "
                       "AND extension_name = 'gpkg_metadata')", (name, name))
        for uri, mime, text in (("http://mrcc.com/qgis.dtd", "text/xml", doc.toString()),
                                (RUN_STANDARD, "application/json", json.dumps(run))):
            cursor = db.execute("INSERT INTO gpkg_metadata (md_scope, md_standard_uri, mime_type, metadata) "
                                "VALUES ('dataset', ?, ?, ?)", (uri, mime, text))
            db.execute("INSERT INTO gpkg_metadata_reference (reference_scope, table_name, md_file_id) "
                       "VALUES ('table', ?, ?)", (table, cursor.lastrowid))


def read_run(path: str, table: str) -> dict | None:


    if not os.path.isfile(path):
        return None
    try:

        with closing(sqlite3.connect(path)) as db:
            row = db.execute(
                "SELECT m.metadata FROM gpkg_metadata m JOIN gpkg_metadata_reference r ON r.md_file_id = m.id "
                "WHERE m.md_standard_uri = ? AND (r.table_name = ? OR ? = '') ORDER BY m.id DESC LIMIT 1",
                (RUN_STANDARD, table, table)).fetchone()
        record = json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _write_table(path: str, name: str, fields, items: list, rows: list, crs, context, create: bool) -> None:
    from ..core.file_opens import create_writer
    from ..core.qt_compat import enum_member
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if not create:
        options.actionOnExistingFile = enum_member(
            QgsVectorFileWriter, "ActionOnExistingFile", "CreateOrOverwriteLayer")
    writer = create_writer(
        path, fields, enum_member(QgsWkbTypes, "Type", "MultiPolygon"), crs, context, options)
    try:
        if writer.hasError():
            raise RuntimeError(writer.errorMessage())
        for item, row in zip(items, rows):
            feature = QgsFeature(fields)
            shape = QgsGeometry(item["geometry"])
            shape.convertToMultiType()
            feature.setGeometry(shape)
            feature.setAttributes(row)
            writer.addFeature(feature)
    finally:
        del writer


def read_candidates(path: str) -> list | None:

    from osgeo import ogr

    from ..tools.data_common import close_dataset

    source = ogr.Open(path)
    if source is None:
        return None
    try:
        table = source.GetLayerByName(CANDIDATES)
        if table is None:
            return None
        defn = table.GetLayerDefn()
        score_idx = defn.GetFieldIndex("score")
        crop_idx = defn.GetFieldIndex("crop")
        out = []
        for feature in table:
            geometry = feature.GetGeometryRef()
            if geometry is None:
                continue
            shape = QgsGeometry()
            shape.fromWkb(bytes(geometry.ExportToWkb()))
            if not shape.isEmpty():
                out.append({"geometry": shape,
                            "score": float((feature.GetField(score_idx) if score_idx >= 0 else 0) or 0),
                            "crop": int((feature.GetField(crop_idx) if crop_idx >= 0 else 0) or 0)})
        return out
    finally:
        table = None
        close_dataset(source)
        source = None
