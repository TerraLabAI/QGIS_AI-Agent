# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import os
import re

from qgis.core import QgsTask

from ..core import layer_order, net, text_encoding, tuning
from ..core.crs_ref import ensure_osr_proj_paths, osr_wgs84
from ..core.file_opens import create_geopackage
from ..core.host_platform import remove_quietly, remove_tree, retry_file_op
from ..core.layer_release import register_task
from ..core.logger import log_warning
from ..core.output_paths import avoid_reserved_name
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import task_flags
from ..core.tool_registry import coded_fact, tool_error
from . import kml_description
from .processing_run import _process_outputs



MERGE_EXTENSIONS = (".kml", ".kmz", ".shp", ".geojson", ".json", ".gml", ".gpx", ".fgb", ".tab", ".mif")


LIST_AT_MOST = 10

_FILES_PER_COMMIT = 200


_FEATURES_PER_CHECK = 100


_MAX_DEPTH = 4

_MAX_SEEN = 200_000
_FAMILIES = ("points", "lines", "polygons")


def _max_depth() -> int:
    return tuning.ceiling("vector_merge_max_depth", _MAX_DEPTH, 1)
_DESCRIPTION = "description"

_KML_RENDERING = frozenset({"altitudemode", "tessellate", "extrude", "visibility", "draworder", "icon"})
_SAMPLE = 20



_RESERVED = frozenset({"fid", "geom"})


class _Stopped(Exception):
    pass


def _ogr():
    from osgeo import gdal, ogr, osr

    return gdal, ogr, osr


def folder_files(folder: str, is_canceled=None) -> tuple[dict, int]:





    found: dict[str, list] = {}
    seen = 0
    stack = [(folder, 0)]
    max_seen = tuning.ceiling("vector_merge_max_seen", _MAX_SEEN, 10_000)
    max_depth = _max_depth()
    cancelled = is_canceled if callable(is_canceled) else net.is_cancelled
    while stack and seen < max_seen:
        if cancelled():
            break
        current, depth = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in entries:
            if seen % 256 == 0 and cancelled():
                return found, seen
            if entry.name.startswith((".", "__MACOSX")):
                continue
            try:
                is_dir = entry.is_dir()
            except OSError:
                continue
            if is_dir:
                if depth + 1 <= max_depth and not entry.name.lower().endswith(".gdb"):
                    stack.append((entry.path, depth + 1))
                continue
            seen += 1
            ext = os.path.splitext(entry.name)[1].lower()
            if ext in MERGE_EXTENSIONS:
                found.setdefault(ext, []).append(entry.path)
    for paths in found.values():
        paths.sort(key=lambda p: (p.count(os.sep), p.lower()))
    return found, seen


def _family(ogr, geometry_type: int) -> str | None:
    flat = ogr.GT_Flatten(geometry_type)
    if flat in (ogr.wkbPoint, ogr.wkbMultiPoint):
        return "points"
    if flat in (ogr.wkbLineString, ogr.wkbMultiLineString, ogr.wkbCircularString, ogr.wkbCompoundCurve,
                ogr.wkbMultiCurve):
        return "lines"
    if flat in (ogr.wkbPolygon, ogr.wkbMultiPolygon, ogr.wkbCurvePolygon, ogr.wkbMultiSurface):
        return "polygons"
    return None


def _parts(ogr, geometry) -> dict:

    flat = ogr.GT_Flatten(geometry.GetGeometryType())
    family = _family(ogr, flat)
    if family is not None:
        return {family: geometry}
    if flat != ogr.wkbGeometryCollection:
        return {}
    split: dict = {}
    for index in range(geometry.GetGeometryCount()):
        for name, part in _parts(ogr, geometry.GetGeometryRef(index)).items():
            split.setdefault(name, []).append(part)
    out = {}
    for name, parts in split.items():
        collected = ogr.Geometry(ogr.wkbGeometryCollection)
        for part in parts:
            collected.AddGeometry(part)
        out[name] = collected
    return out


def _as_multi(ogr, family: str, geometry):
    flat = ogr.GT_Flatten(geometry.GetGeometryType())
    if family == "polygons":
        if flat == ogr.wkbMultiPolygon:
            return geometry
        if geometry.HasCurveGeometry():
            geometry = geometry.GetLinearGeometry()
        return ogr.ForceToMultiPolygon(geometry)
    if family == "points":
        if flat == ogr.wkbMultiPoint:
            return geometry
        if geometry.HasCurveGeometry():
            geometry = geometry.GetLinearGeometry()
        return ogr.ForceToMultiPoint(geometry)
    if flat == ogr.wkbMultiLineString:
        return geometry
    if geometry.HasCurveGeometry():
        geometry = geometry.GetLinearGeometry()
    return ogr.ForceToMultiLineString(geometry)


def _field_mode(ogr, src_type: int, stored_type: int, is_list: bool, subtype: int) -> int:
    if is_list:
        return 3
    if stored_type == ogr.OFTString:
        return 0
    if (
        (src_type == ogr.OFTInteger or src_type == ogr.OFTInteger64)
        and subtype != ogr.OFSTBoolean
    ):
        if stored_type == ogr.OFTInteger or stored_type == ogr.OFTInteger64:
            return 1
        if stored_type == ogr.OFTReal:
            return 2
    elif src_type == ogr.OFTReal and stored_type == ogr.OFTReal:
        return 2
    return 4


class _Family:






    def __init__(self, layer, is_3d: bool):
        self.layer = layer
        self.is_3d = is_3d

        self.fields: dict[str, list] = {}
        self.order: list[str] = []
        self.col_index: dict[str, int] = {}
        self.taken: set[str] = set(_RESERVED)


        self.reserved: set[str] = set()
        self.columns = kml_description.Columns(self.taken)
        self.parsed: set[str] = set()
        self.count = 0
        self.defn = layer.GetLayerDefn()

    def _create(self, ogr, name: str, field_type: int, width: int = 0) -> None:
        definition = ogr.FieldDefn(name, field_type)
        if width and field_type == ogr.OFTString:
            definition.SetWidth(width)
        if self.layer.CreateField(definition) != 0:
            raise RuntimeError(f"Could not create field {name!r} in merged GeoPackage.")
        self.col_index[name] = len(self.order)
        self.order.append(name)
        self.defn = self.layer.GetLayerDefn()

    def own(self, ogr, name: str) -> None:

        self.taken.add(name.casefold())
        self._create(ogr, name, ogr.OFTString)

    def reserve(self, name: str) -> None:
        key = name.casefold()
        if key not in self.fields and key not in self.taken:
            self.taken.add(key)
            self.reserved.add(key)

    def field(self, ogr, name: str, field_type: int, width: int = 0) -> str:

        key = name.casefold()
        if key in self.fields:
            return self.fields[key][0]
        if key in self.reserved:
            self.reserved.discard(key)
            column = name
        else:
            column, number = name, 2
            while column.casefold() in self.taken:
                column, number = f"{name}_{number}", number + 1
            self.taken.add(column.casefold())
        self._create(ogr, column, field_type, width)
        self.fields[key] = [column, field_type]
        return column

    def parsed_column(self, ogr, name: str) -> str:

        if name not in self.parsed:
            self._create(ogr, name, ogr.OFTString)
            self.parsed.add(name)
        return name

    def widen(self, ogr, key: str, field_type: int) -> bool:






        column, current = self.fields[key]
        integers = (ogr.OFTInteger, ogr.OFTInteger64)
        if current in integers and field_type in integers:
            wider = ogr.OFTInteger64
        elif current in integers + (ogr.OFTReal,) and field_type in integers + (ogr.OFTReal,):
            wider = ogr.OFTReal
        else:
            wider = ogr.OFTString
        if wider != current:
            index = self.col_index[column]
            self.layer.AlterFieldDefn(index, ogr.FieldDefn(column, wider), ogr.ALTER_TYPE_FLAG)
            self.fields[key][1] = wider
            self.defn = self.layer.GetLayerDefn()
        return wider == ogr.OFTString


def write(sources: list, gpkg: str, *, provenance: bool, root: str = "",
          is_canceled=lambda: False, progress=lambda _value: None) -> dict:











    gdal, ogr, osr = _ogr()
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        return _write(gdal, ogr, osr, sources, gpkg, provenance, root, is_canceled, progress)
    finally:
        gdal.PopErrorHandler()


def _write(gdal, ogr, osr, sources, gpkg, provenance, root, is_canceled, progress) -> dict:
    stage = os.path.splitext(gpkg)[0] + "-stage.gpkg"
    try:
        out = create_geopackage(stage)
    except RuntimeError as exc:
        out, reason = None, str(exc)
    else:
        reason = gdal.GetLastErrorMsg()
    if out is None:
        return tool_error(f"Could not create {stage}: {reason or 'GDAL refused it'}")
    state = {"stem": os.path.splitext(os.path.basename(gpkg))[0], "families": {}, "target": None,
             "no_geometry": 0, "conflicts": set(), "provenance": provenance, "written": []}
    families: dict[str, _Family] = state["families"]
    unreadable: list[str] = []
    read = 0
    out.StartTransaction()
    stopped = False
    for number, (path, wanted) in enumerate(sources, 1):
        relative = os.path.relpath(path, root) if root else os.path.basename(path)
        state["written"] = []
        try:
            if is_canceled():
                raise _Stopped


            _read_file(ogr, osr, out, path, wanted, relative, state, is_canceled)
            read += 1
        except _Stopped:


            stopped = True
        except Exception:  # noqa: BLE001

            for family, fid in state["written"]:
                try:
                    family.layer.DeleteFeature(fid)
                    family.count -= 1
                except Exception:  # noqa: BLE001  # nosec B110
                    pass
            unreadable.append(path)
        if stopped:
            break
        if number % _FILES_PER_COMMIT == 0:
            out.CommitTransaction()
            out.StartTransaction()
        progress(number * 90.0 / max(1, len(sources)))
    if stopped:
        out.RollbackTransaction()

        out = family = None
        families.clear()
        state["written"] = []
        remove_quietly(stage)
        return {"canceled": True}
    out.CommitTransaction()
    tables = [(name, families[name]) for name in _FAMILIES if name in families and families[name].count]
    all_tables_kept = len(tables) == len(families)
    for fam in families.values():
        fam.layer = None
    out = None
    if not tables:
        remove_quietly(stage)
        return {"layers": [], "files": len(sources), "read": read, "unreadable": unreadable,
                "no_geometry": state["no_geometry"], "description_fields": [],
                "type_conflicts": sorted(state["conflicts"])}
    needs_rewrite = not all_tables_kept or any(family.parsed for _name, family in tables)
    added = None
    if not needs_rewrite and not is_canceled():
        try:
            retry_file_op(os.replace, stage, gpkg)
            added = [{"family": family_name, "table": f"{state['stem']}_{family_name}", "count": family.count}
                     for family_name, family in tables]
        except OSError:
            added = None
    if added is None:
        added = _finalise(gdal, stage, gpkg, tables, is_canceled)
        remove_quietly(stage)
    if isinstance(added, dict):
        if added.get("canceled"):
            remove_quietly(gpkg)
        return added
    progress(100.0)
    description_fields = []
    for _name, family in tables:
        for column in family.columns.names.values():
            if column in family.parsed and column not in description_fields:
                description_fields.append(column)
    return {"layers": added, "files": len(sources), "read": read, "unreadable": unreadable,
            "no_geometry": state["no_geometry"], "description_fields": description_fields,
            "description_kept": any(f.columns.keeps_raw() for _n, f in tables if f.parsed),
            "type_conflicts": sorted(state["conflicts"])}


def _read_file(ogr, osr, out, path: str, wanted, relative: str, state: dict, is_canceled) -> None:


    families = state["families"]
    kml = path.lower().endswith((".kml", ".kmz"))
    source = ogr.Open(path)
    if source is None:
        raise RuntimeError(f"cannot open {path}")
    if path.lower().endswith((".shp", ".dbf")):







        from osgeo import gdal

        first = source.GetLayer(0)
        page = ((text_encoding.shapefile_declared_encoding(first) if first is not None else "")
                or text_encoding.dbf_encoding(path))
        codec = text_encoding.python_codec(page) if page else ""
        if codec and codec != "utf-8":
            first = None
            source = gdal.OpenEx(path, gdal.OF_VECTOR, open_options=[f"ENCODING={codec}"]) or source
    layers = [source.GetLayerByName(wanted)] if wanted else [source.GetLayer(i)
                                                             for i in range(source.GetLayerCount())]
    for layer in layers:
        if layer is None:
            continue
        srs = layer.GetSpatialRef()
        if kml:
            srs = osr_wgs84(osr)
        elif srs is not None:
            ensure_osr_proj_paths(osr)
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if state["target"] is None and srs is not None:
            state["target"] = srs.Clone()
        target = state["target"]
        transform = None
        if srs is not None and target is not None and not srs.IsSame(target):
            transform = osr.CoordinateTransformation(srs, target)
        definition = layer.GetLayerDefn()
        list_types = (ogr.OFTIntegerList, ogr.OFTInteger64List, ogr.OFTRealList, ogr.OFTStringList)
        field_specs = []
        description = None
        for i in range(definition.GetFieldCount()):
            defn = definition.GetFieldDefn(i)
            fname = defn.GetName()
            lower = fname.lower()
            if lower == _DESCRIPTION and description is None:
                description = i
            if kml and lower in _KML_RENDERING:
                continue
            ftype = defn.GetType()
            if ftype == ogr.OFTBinary:
                continue
            is_list = ftype in list_types
            field_specs.append((i, fname, fname.casefold(), ogr.OFTString if is_list else ftype,
                                defn.GetWidth(), is_list, defn.GetSubType()))
        reserved_families: set[str] = set()
        layer_plans: dict[str, list] = {}
        layer_name = layer.GetName()
        layer_relative = relative if state["provenance"] else None
        kml_desc = description if kml else None
        layer.ResetReading()
        for number, feature in enumerate(layer, 1):
            if number % _FEATURES_PER_CHECK == 0 and is_canceled():
                raise _Stopped
            geometry = feature.GetGeometryRef()
            if geometry is None or geometry.IsEmpty():
                state["no_geometry"] += 1
                continue
            geometry = geometry.Clone()
            if transform is not None:
                try:
                    moved = geometry.Transform(transform) == 0
                except RuntimeError:
                    moved = False
                if not moved:
                    state["no_geometry"] += 1
                    continue
            flat = ogr.GT_Flatten(geometry.GetGeometryType())
            single_family = _family(ogr, flat)
            if single_family is not None:
                part_items = ((single_family, geometry),)
            elif flat == ogr.wkbGeometryCollection:
                part_items = tuple(_parts(ogr, geometry).items())
            else:
                continue
            for family_name, part in part_items:
                family = families.get(family_name)
                if family is None:
                    kind = {"points": ogr.wkbMultiPoint, "lines": ogr.wkbMultiLineString,
                            "polygons": ogr.wkbMultiPolygon}[family_name]
                    is_3d = part.Is3D()
                    created = out.CreateLayer(f"{state['stem']}_{family_name}", target,
                                              ogr.GT_SetZ(kind) if is_3d else kind,
                                              ["GEOMETRY_NAME=geom", "SPATIAL_INDEX=YES"])
                    if created is None:
                        raise RuntimeError(f"Could not create layer {state['stem']}_{family_name}.")
                    family = families[family_name] = _Family(created, is_3d)
                    if state["provenance"]:
                        family.own(ogr, "source_file")
                        family.own(ogr, "source_layer")
                if kml:
                    if family_name not in reserved_families:
                        for _idx, fname, _key, _ft, _w, _il, _st in field_specs:
                            family.reserve(fname)
                        reserved_families.add(family_name)
                    _write_feature(ogr, family, family_name, part, feature, field_specs, kml_desc,
                                   state, layer_relative, layer_name, kml)
                else:
                    plan = layer_plans.get(family_name)
                    if plan is None:
                        plan = _build_layer_plan(ogr, family, field_specs, kml_desc)
                        layer_plans[family_name] = plan
                    _write_feature_planned(ogr, family, family_name, part, feature, plan,
                                           state, layer_relative, layer_name)


def _build_layer_plan(ogr, family: _Family, field_specs: list, description: int | None) -> list:






    resolved: list[tuple[int, int, int]] = []
    pending: list[tuple[int, str, str, int, int, bool, int]] = []
    family_fields = family.fields
    col_index = family.col_index
    for index, name, key, field_type, width, is_list, subtype in field_specs:
        existing = family_fields.get(key)
        if existing is None:
            if index == description:
                pending.append((index, name, key, field_type, width, is_list, subtype))
            else:
                column = family.field(ogr, name, field_type, width)
                resolved.append((index, col_index[column], _field_mode(ogr, field_type, field_type, is_list, subtype)))
        else:
            column, stored_type = existing
            if stored_type == field_type:
                resolved.append((index, col_index[column], _field_mode(ogr, field_type, stored_type, is_list, subtype)))
            else:
                pending.append((index, name, key, field_type, width, is_list, subtype))
    prov_slots = (col_index["source_file"], col_index["source_layer"]) if "source_file" in col_index else None
    return [resolved, pending, prov_slots]


def _write_feature_planned(ogr, family: _Family, family_name: str, geometry, feature, plan: list,
                           state: dict, relative, layer_name: str) -> None:
    geometry = _as_multi(ogr, family_name, geometry)
    if geometry is None:
        state["no_geometry"] += 1
        return
    if family.is_3d:
        if not geometry.Is3D():
            geometry.Set3D(True)
    elif geometry.Is3D():
        geometry.FlattenTo2D()
    if geometry.IsMeasured():
        geometry.SetMeasured(False)
    resolved, pending, prov_slots = plan
    is_set = feature.IsFieldSetAndNotNull
    if pending:
        still_pending = []
        family_fields = family.fields
        col_index = family.col_index
        for spec in pending:
            index, name, key, field_type, width, is_list, subtype = spec
            if not is_set(index):
                still_pending.append(spec)
                continue
            existing = family_fields.get(key)
            if existing is None:
                column = family.field(ogr, name, field_type, width)
                stored_type = field_type
            else:
                column, stored_type = existing
                if stored_type != field_type:
                    if family.widen(ogr, key, field_type):
                        state["conflicts"].add(column)
                    stored_type = family_fields[key][1]
            resolved.append((index, col_index[column], _field_mode(ogr, field_type, stored_type, is_list, subtype)))
        plan[1] = still_pending
    row = ogr.Feature(family.defn)
    row.SetGeometryDirectly(geometry)
    set_str = row.SetFieldString
    set_i64 = row.SetFieldInteger64
    set_any = row.SetField
    if relative is not None and prov_slots is not None:
        set_str(prov_slots[0], relative)
        set_str(prov_slots[1], layer_name)
    get_str = feature.GetFieldAsString
    get_i64 = feature.GetFieldAsInteger64
    get_dbl = feature.GetFieldAsDouble
    get_any = feature.GetField
    for src_idx, dst_slot, mode in resolved:
        if not is_set(src_idx):
            continue
        if mode == 0:
            set_str(dst_slot, get_str(src_idx))
        elif mode == 1:
            set_i64(dst_slot, get_i64(src_idx))
        elif mode == 2:
            set_any(dst_slot, get_dbl(src_idx))
        elif mode == 3:
            set_str(dst_slot, ", ".join(str(item) for item in get_any(src_idx) or []))
        else:
            set_any(dst_slot, get_any(src_idx))
    if family.layer.CreateFeature(row) != 0:
        row = None
        raise RuntimeError("Could not write a merged feature to GeoPackage.")
    state["written"].append((family, row.GetFID()))
    row = None
    family.count += 1


def _write_feature(ogr, family, family_name, geometry, feature, field_specs, description, state, relative, layer_name,
                   kml):
    geometry = _as_multi(ogr, family_name, geometry)
    if geometry is None:
        state["no_geometry"] += 1
        return
    if family.is_3d:
        if not geometry.Is3D():
            geometry.Set3D(True)
    elif geometry.Is3D():
        geometry.FlattenTo2D()
    if geometry.IsMeasured():
        geometry.SetMeasured(False)


    col_index = family.col_index
    values = ([(col_index["source_file"], relative, 0), (col_index["source_layer"], layer_name, 0)]
              if relative is not None else [])
    family_fields = family.fields
    is_set = feature.IsFieldSetAndNotNull
    get_str = feature.GetFieldAsString
    get_i64 = feature.GetFieldAsInteger64
    get_dbl = feature.GetFieldAsDouble
    get_any = feature.GetField
    for index, name, key, field_type, width, is_list, subtype in field_specs:
        if not is_set(index):


            if index != description and not kml and key not in family_fields:
                family.field(ogr, name, field_type, width)
            continue
        existing = family_fields.get(key)
        if existing is None:
            column = family.field(ogr, name, field_type, width)
            stored_type = field_type
        else:
            column, stored_type = existing
            if stored_type != field_type:
                if family.widen(ogr, key, field_type):
                    state["conflicts"].add(column)
                stored_type = family_fields[key][1]
        slot = col_index[column]
        mode = _field_mode(ogr, field_type, stored_type, is_list, subtype)
        if mode == 0:
            values.append((slot, get_str(index), 0))
        elif mode == 1:
            values.append((slot, get_i64(index), 1))
        elif mode == 2:
            values.append((slot, get_dbl(index), 2))
        elif mode == 3:
            values.append((slot, ", ".join(str(item) for item in get_any(index) or []), 0))
        else:
            values.append((slot, get_any(index), 4))
    if description is not None and is_set(description):
        parsed_set = family.parsed
        for column, value in family.columns.read(get_str(description)).items():
            if column not in parsed_set:
                family.parsed_column(ogr, column)
            if value is not None:
                values.append((col_index[column], value, 0))
    row = ogr.Feature(family.defn)
    row.SetGeometryDirectly(geometry)
    set_field_str = row.SetFieldString
    set_field_i64 = row.SetFieldInteger64
    set_field = row.SetField
    for slot, value, mode in values:
        if mode == 0:
            set_field_str(slot, value)
        elif mode == 1:
            set_field_i64(slot, value)
        else:
            set_field(slot, value)
    if family.layer.CreateFeature(row) != 0:
        row = None
        raise RuntimeError("Could not write a merged feature to GeoPackage.")
    state["written"].append((family, row.GetFID()))
    row = None
    family.count += 1


def _finalise(gdal, stage: str, gpkg: str, tables: list, is_canceled):



    def going_on(_done, _message, _data):
        return 0 if is_canceled() else 1

    added = []
    for position, (family_name, family) in enumerate(tables):
        table = f"{os.path.splitext(os.path.basename(gpkg))[0]}_{family_name}"
        parsed = family.parsed
        raw = (family.fields.get(_DESCRIPTION) or [None])[0]
        drop_raw = bool(parsed) and not family.columns.keeps_raw()
        columns = []
        for name in family.order:
            if drop_raw and name == raw:
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            kind = family.columns.kind(name) if name in parsed else "text"
            if kind == "int":
                columns.append(f"CAST({quoted} AS INTEGER) AS {quoted}")
            elif kind == "float":
                columns.append(f"CAST({quoted} AS REAL) AS {quoted}")
            else:
                columns.append(quoted)
# nosec B608
        sql = f'SELECT geom{"".join(", " + c for c in columns)} FROM "{table}"'  # nosec B608
        dimension = "XYZ" if family.is_3d else "XY"
        geometry_type = {"points": "MULTIPOINT", "lines": "MULTILINESTRING", "polygons": "MULTIPOLYGON"}[family_name]
        try:
            options = gdal.VectorTranslateOptions(
                format="GPKG", SQLStatement=sql, SQLDialect="SQLITE", layerName=table,
                geometryType=geometry_type, dim=dimension, accessMode="update" if position else None,
                callback=going_on)
            written = gdal.VectorTranslate(gpkg, stage, options=options)
        except Exception as exc:  # noqa: BLE001
            written, failure = None, str(exc)
        else:
            failure = gdal.GetLastErrorMsg()
        if is_canceled():
            written = None
            return {"canceled": True}
        if written is None:
            return tool_error(f"Could not write {os.path.basename(gpkg)}: {failure}")
        written = None
        added.append({"family": family_name, "table": table, "count": family.count})
    return added


def _safe_stem(value: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "merged"))[:60].strip("._-") or "merged"
    return avoid_reserved_name(stem)


class FolderMergeTask(QgsTask):


    def __init__(self, folder: str, paths: list, name: str):
        super().__init__(f"AI Agent: merge {len(paths)} files", task_flags(QgsTask, False))
        self.folder = folder
        self.paths = paths
        self.name = name
        self.gpkg = os.path.join(create_managed_temp_dir("merged"), _safe_stem(name) + ".gpkg")
        self.outcome: dict = {}
        self.entry: dict | None = None
        self.run_token = layer_order.current_run()

    def run(self) -> bool:
        try:
            self.outcome = write([(path, None) for path in self.paths], self.gpkg, provenance=True,
                                 root=self.folder, is_canceled=self.isCanceled, progress=self.setProgress)
        except Exception as exc:  # noqa: BLE001
            self.outcome = tool_error(f"The merge stopped: {exc}")
        return not self.outcome.get("canceled")

    def finished(self, ok: bool) -> None:
        entry = self.entry
        if entry is None or entry.get("status") == "canceled":
            return
        if not ok or self.outcome.get("canceled"):
            entry["status"] = "canceled"
            remove_quietly(self.gpkg)
            return
        if self.outcome.get("_error"):
            entry.update({"status": "error", "error": self.outcome["_error"], "code": "EXECUTION_FAILED",
                          "hint": "folder_merge_unreadable", "folder": self.folder})
            return
        try:
            with layer_order.adopted(self.run_token):
                entry.update(merge_report(self.outcome, self.gpkg, self.name, self.folder))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"folder merge: {exc}")
            entry.update({"status": "error", "error": str(exc), "code": "EXECUTION_FAILED"})


def merge_report(outcome: dict, gpkg: str, name: str, folder: str) -> dict:


    layers = outcome.get("layers") or []
    if not layers:
        return {"status": "error", "code": "INVALID_ARGS",
                "error": (f"None of the {outcome.get('files', 0)} files gave a feature with a geometry "
                          f"({len(outcome.get('unreadable') or [])} could not be read).")}
    uris = {entry["family"]: f"{gpkg}|layername={entry['table']}" for entry in layers}
    outputs = _process_outputs(uris if len(uris) > 1 else {"OUTPUT": next(iter(uris.values()))}, output_name=name)
    unreadable = outcome.get("unreadable") or []
    merged = {"files": outcome.get("files", 0), "files_read": outcome.get("read", 0),
              "features": sum(entry["count"] for entry in layers), "folder": folder,
              "row_origin_fields": ["source_file", "source_layer"]}
    if unreadable:
        merged["unreadable_count"] = len(unreadable)
        merged["unreadable"] = [os.path.relpath(p, folder) for p in unreadable[:_SAMPLE]]
    if outcome.get("no_geometry"):
        merged["features_without_geometry"] = outcome["no_geometry"]
    if outcome.get("description_fields"):
        merged["description_fields"] = outcome["description_fields"]
        merged["description_kept"] = bool(outcome.get("description_kept"))
    if outcome.get("type_conflicts"):
        merged["type_conflicts"] = outcome["type_conflicts"]
    outputs["merge"] = merged
    report = {"status": "complete", "progress": 100, "outputs": outputs,
              "feature_count": merged["features"], "files_written": [gpkg]}
    if unreadable:
        report["warning"] = (f"{len(unreadable)} of {merged['files']} files could not be read and are not in "
                             "the merged layer; outputs.merge.unreadable names them.")
    return report


def start_folder_merge(folder: str, paths: list, name: str) -> dict:
    task = FolderMergeTask(folder, paths, name)

    def connect(_task_id: str, entry: dict) -> None:
        task.entry = entry

    task_id, _entry = register_task(task, "add_data (folder merge)", connect=connect)
    return {
        "task_id": task_id,
        "status": "running",
        "algorithm": "add_data (folder merge)",
        "note": f"Merging {len(paths)} files into one GeoPackage in the background, one layer per geometry type.",
        "poll": {"tool": "get_task_status", "args": {"task_id": task_id}, "interval_s": 2.0,
                 "label": f"Merging {len(paths)} files"},
    }


def split_description(path: str, sublayer: str | None, name: str) -> dict | None:











    cancel = net.current_cancel_check()
    _gdal, ogr, _osr = _ogr()
    try:
        source = ogr.Open(path)
    except RuntimeError:
        return None
    if source is None:
        return None
    if sublayer:
        layer = source.GetLayerByName(sublayer)
    else:
        layer = source.GetLayer(0) if source.GetLayerCount() == 1 else None
    index = -1 if layer is None else layer.GetLayerDefn().GetFieldIndex(_DESCRIPTION)
    probe = kml_description.Columns()
    if index >= 0:
        for number, feature in enumerate(layer):
            if feature.IsFieldSetAndNotNull(index):
                probe.read(feature.GetField(index))
            if number >= 49:
                break
    table = layer.GetName() if layer is not None else None
    layer = source = None
    if not probe.worth_it():
        return None
    folder = create_managed_temp_dir("kml")
    gpkg = os.path.join(folder, _safe_stem(name) + ".gpkg")
    outcome = write([(path, table)], gpkg, provenance=False, is_canceled=lambda: net.is_cancelled(cancel))
    if outcome.get("canceled"):
        remove_tree(folder)
        raise InterruptedError("Stopped while the KML's description table was turned into fields")
    if (outcome.get("_error") or outcome.get("unreadable") or outcome.get("read") != 1
            or len(outcome.get("layers") or []) != 1 or not outcome["layers"][0]["count"]
            or not outcome.get("description_fields")):
        remove_tree(folder)
        return None
    return {"uri": f"{gpkg}|layername={outcome['layers'][0]['table']}", "gpkg": gpkg,
            "description_fields": outcome["description_fields"],
            "description_kept": bool(outcome.get("description_kept"))}


def split_note(split: dict) -> str:
    fields = split["description_fields"]
    shown = ", ".join(fields[:12]) + (f" and {len(fields) - 12} more" if len(fields) > 12 else "")
    return (f"The KML kept its attributes as an HTML table inside description; they are now {len(fields)} real "
            f"fields ({shown}) in a GeoPackage copy, numbers typed. The raw description "
            + ("stays, since some descriptions say more than their table." if split["description_kept"]
               else "was dropped.") + " The original file is unchanged.")


def folder_plan(folder: str, wanted: str) -> tuple[str, object]:

    found, seen = folder_files(folder)
    total = sum(len(paths) for paths in found.values())
    counts = {ext.lstrip("."): len(paths) for ext, paths in sorted(found.items(), key=lambda kv: -len(kv[1]))}
    wanted = str(wanted or "").strip()
    if wanted:
        from .data_common import members_matching




        by_name = {os.path.relpath(path, folder).replace(os.sep, "/"): path
                   for paths in found.values() for path in paths}
        named = [by_name[name] for name in members_matching(list(by_name), wanted.replace("\\", "/"))]
        if len(named) == 1:
            return "load", named[0]
        if named:
            return "merge", named
        return "answer", tool_error(f"Nothing in {os.path.basename(folder)} matches layer={wanted!r}.",
                                    "INVALID_ARGS", hint="folder_layer_no_match", formats=counts,
                                    folder=os.path.basename(folder), layer=wanted)
    if total == 0:
        return "answer", tool_error(f"{os.path.basename(folder) or folder} holds no vector file add_data reads "
                                    f"({seen} files looked at, {_max_depth()} folder levels deep).",
                                    "INVALID_ARGS", hint="folder_no_vector", folder=os.path.basename(folder) or folder,
                                    files_seen=seen, depth=_max_depth())
    if total == 1:
        return "load", next(iter(found.values()))[0]
    if len(found) == 1 and total > LIST_AT_MOST:
        return "merge", next(iter(found.values()))
    listed = [os.path.relpath(path, folder) for paths in found.values() for path in paths][:50]
    return "answer", {
        "path": folder, "formats": counts, "files": listed,
        "_note": f"{os.path.basename(folder) or folder} holds {total} vector files, none added yet.",
        **coded_fact(hint="folder_choice", folder=os.path.basename(folder) or folder, total=total),
    }
