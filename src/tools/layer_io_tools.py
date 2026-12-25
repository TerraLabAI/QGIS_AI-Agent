# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import contextlib
import json
import os
import re
import unicodedata
import urllib.parse

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsField,
    QgsProject,
    QgsRasterLayer,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)

from ..core import ground, limits, net, text_encoding
from ..core.attribute_tables import tables_closed
from ..core.background import (
    delete_here,
    hand_over,
    on_main_thread,
    run_on_main_thread,
    still_awaited,
    take,
)
from ..core.crs_ref import crs_ref
from ..core.host_platform import IS_WINDOWS, release_pooled_handles, remove_quietly, remove_tree
from ..core.layer_order import canvas_frozen, feature_count_of, is_remote_vector
from ..core.layer_release import let_go, register_task, watch_removals
from ..core.logger import log_warning
from ..core.net_stream import room_to_write
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import enum_member
from ..core.security import validate_path
from ..core.snapshot_files import _sqlite_copy
from ..core.task_start import add_task
from ..core.tool_registry import coded_fact, tool_error
from ..core.vsi import thread_options
from . import archive_io, vector_write
from ._compat import FIELD_TYPES, QVAR_LIST, QVAR_MAP, QVAR_STRING
from ._layers import layer_not_found, resolve_layer, unreadable_error
from .crs_at_load import _VERDICT_FACT, normalise_crs, verdict
from .csv_loader import CSV_EXTENSIONS, add_csv
from .data_common import (
    _SINGLE_LAYER_EXTENSIONS,
    built_here,
    members_matching,
    ogr_opens,
    query_sublayers,
    raster_variables,
    read_through,
    translate_gpkg,
    worker_options,
)
from .elevation_style import apply_elevation_style, elevation_stretch
from .layer_files import (
    companions,
    detach_vector_layers_at_path,
    discard_staged_write,
    gpkg_revision,
    layers_reading,
    publish_staged_write,
    release_layers_at_path,
    restore_detached_layers,
    staging_path,
    swap_in,
)
from .layer_lookup import require_vector
from .missing_file import missing_file

_CONTAINER_EXTENSIONS = (".gpkg", ".sqlite", ".gdb", ".kml", ".kmz", ".gml", ".gpx", ".dxf", ".vrt")









_NOT_AWAITED = tool_error("The call this layer was read for had already ended; the layer was not added.",
                          "TIMEOUT")


def _checked_path(path: str) -> str | None:

    return run_on_main_thread(validate_path, path, False, timeout=60)


def _on_main_with(built, build_on_main, add) -> dict:







    def _main():
        layer = take(built)
        if layer is None:
            layer = build_on_main()
        try:
            return add(layer)
        finally:
            if QgsProject.instance().mapLayer(layer.id()) is not layer:
                delete_here(layer)

    try:
        return run_on_main_thread(_main, timeout=60)
    finally:
        if built is not None:
            built.release()


def _virtual_source_path(path: str) -> str | None:

    if not path.startswith("/vsizip/"):
        return None
    match = re.match(r"^/vsizip/(.+?\.zip)(?:/.*)?$", path, flags=re.IGNORECASE)
    return match.group(1) if match else None


def _source_exists(path: str) -> bool:





    if not path.lower().startswith("/vsi"):
        return os.path.exists(path)
    try:
        from osgeo import gdal

        return gdal.VSIStatL(path) is not None
    except Exception:  # noqa: BLE001
        return True


def _vector_dataset(path: str):









    try:
        from osgeo import gdal

        from .processing_paths import narrow_open_path

        return gdal.OpenEx(narrow_open_path(path)[0], gdal.OF_VECTOR | gdal.OF_READONLY)
    except Exception:  # noqa: BLE001
        return None



_SYSTEM_TABLES = frozenset({"layer_styles", "qgis_projects"})
_SQLITE_GEOMETRY_INDEX = re.compile(r"idx_.*_geom(etry)?($|_.*)", re.IGNORECASE)


def _listed_tables(dataset) -> list:

    driver = dataset.GetDriver().ShortName
    is_private = getattr(dataset, "IsLayerPrivate", None)
    tables = []
    for index in range(dataset.GetLayerCount()):
        table = dataset.GetLayer(index)
        name = table.GetName() if table is not None else ""
        if not name or name in _SYSTEM_TABLES or (driver == "SQLite" and _SQLITE_GEOMETRY_INDEX.search(name)):
            continue
        if is_private is not None and is_private(index):
            continue
        tables.append(table)
    return tables


def _sublayer_names(path: str) -> list:

    dataset = _vector_dataset(path)
    if dataset is None:
        return []
    return list(dict.fromkeys(table.GetName() for table in _listed_tables(dataset)))


def container_layers(source: str) -> list | None:







    low = source.lower()
    if "|" in source:
        return None
    if low.endswith(_CONTAINER_EXTENSIONS):
        return _sublayer_names(source)
    if low.endswith(_SINGLE_LAYER_EXTENSIONS):
        return None
    names = _sublayer_names(source)
    return names if len(names) > 1 else None


def _zip_names(path: str) -> tuple[list, str]:


    import zipfile

    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (OSError, zipfile.BadZipFile) as exc:
        return [], str(exc) or type(exc).__name__
    locked = [info for info in infos if info.flag_bits & 0x1]
    files = [info for info in infos if not info.is_dir()]
    if files and len(locked) == len(files):
        return [], f"every file in it is password-protected ({len(files)}), and QGIS reads no encrypted member"
    return [info.filename for info in infos if not info.flag_bits & 0x1], ""


def _is_sidecar(name: str, lowered: set) -> bool:

    stem = name.lower()
    while True:
        stem, ext = os.path.splitext(stem)
        if not ext:
            return False
        if stem in lowered:
            return True



_SAME_FORMAT_PROOF = 20

_TEXT_TABLE = "text"


def _vector_driver(gdal, path: str) -> str:

    try:
        driver = gdal.IdentifyDriverEx(path, gdal.OF_VECTOR)
        if driver is None:
            return ""
        if gdal.IdentifyDriverEx(path, gdal.OF_RASTER) is not None:
            opened = gdal.OpenEx(path, gdal.OF_VECTOR)
            if opened is None or not opened.GetLayerCount():
                return ""
        return str(driver.ShortName)
    except Exception:  # noqa: BLE001
        return ""


def archive_datasets(names: list, gdal_path) -> tuple[list, list]:















    try:
        from osgeo import gdal
    except ImportError:
        return [], []
    files = [name for name in names
             if not name.endswith("/") and not name.startswith("__MACOSX/")
             and not os.path.basename(name).startswith("._")
             and not any(part.lower().endswith(".gdb") for part in name.split("/")[:-1])]
    lowered = {name.lower() for name in files}
    found: dict = {}
    verdicts: dict = {}

    gdal.PushErrorHandler("CPLQuietErrorHandler")
    with thread_options(gdal, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        try:
            for name in files:
                if _is_sidecar(name, lowered):
                    continue
                ext = os.path.splitext(name)[1].lower()
                seen = verdicts.get(ext, [])
                if len(seen) >= _SAME_FORMAT_PROOF and len(set(seen)) == 1:


                    driver_name = seen[0]
                else:



                    driver_name = (_vector_driver(gdal, gdal_path(name))
                                   or (_TEXT_TABLE if ext in CSV_EXTENSIONS else ""))
                    verdicts.setdefault(ext, []).append(driver_name)
                if driver_name:
                    found.setdefault((os.path.splitext(name)[0].lower(), driver_name), []).append(name)
        finally:
            gdal.PopErrorHandler()
    vectors, tables, texts = [], [], []
    for (_stem, driver_name), members in found.items():
        if driver_name == _TEXT_TABLE:
            texts.append(min(members))
            continue
        own = "." + str(gdal.GetDriverByName(driver_name).GetMetadataItem("DMD_EXTENSION") or "").lower()
        member = next((m for m in members if m.lower().endswith(own)), min(members))
        (tables if driver_name == "CSV" else vectors).append(member)

    def order(name: str) -> tuple:
        return name.count("/"), name.lower()


    return sorted(vectors, key=order), sorted(tables or texts, key=order)


def _zip_member_uri(path: str, member: str) -> str:
    return f"/vsizip/{path.replace(chr(92), '/')}/{member}"


def gdb_folders(names: list) -> list:





    found = []
    for name in names:
        parts = re.split(r"[\\/]", name)
        for index, part in enumerate(parts[:-1]):
            if part.lower().endswith(".gdb"):
                folder = "/".join(parts[:index + 1])
                if folder not in found:
                    found.append(folder)
                break
    return found


def _table_wkb_type(table) -> int:


    from osgeo import ogr

    kind = table.GetGeomType()
    if ogr.GT_Flatten(kind) == ogr.wkbUnknown:
        table.ResetReading()
        for feature in table:
            geometry = feature.GetGeometryRef()
            if geometry is not None:
                kind = geometry.GetGeometryType()
                break
        table.ResetReading()

    return ogr.GT_Flatten(kind) + (1000 if ogr.GT_HasZ(kind) else 0) + (2000 if ogr.GT_HasM(kind) else 0)


def _geometry_word(wkb_type: int) -> str:
    from qgis.core import Qgis

    try:
        kind = Qgis.WkbType(wkb_type)
    except (AttributeError, TypeError, ValueError):
        kind = QgsWkbTypes.Type(wkb_type)
    return QgsWkbTypes.displayString(kind)


def _table_crs(table) -> str:
    reference = table.GetSpatialRef()
    if reference is None:
        return ""
    try:
        wkt = reference.ExportToWkt(["FORMAT=WKT2_2018"])
    except Exception:  # noqa: BLE001
        wkt = reference.ExportToWkt()
    return crs_ref(QgsCoordinateReferenceSystem.fromWkt(wkt))


def describe_sublayers(path: str, names: list, schema: bool = False) -> list:





    dataset = _vector_dataset(path)
    out = []
    for name in names:
        table = dataset.GetLayerByName(name) if dataset is not None else None
        if table is None:
            out.append({"name": name, "valid": False})
            continue
        try:
            row = {
                "name": name,
                "geometry": _geometry_word(_table_wkb_type(table)),
                "feature_count": table.GetFeatureCount() if not schema or _reads_cheaply(table, path) else None,
                "crs": _table_crs(table),
            }
            if schema:
                row.update(_table_schema(table, path))
                counts = _geometry_counts(table, path)
                if counts:
                    row["geometry_counts"] = counts
                if row["feature_count"] is None:
                    row["feature_count_note"] = "not counted: the format keeps no count and the file is large"
            out.append(row)
        except RuntimeError as exc:
            out.append({"name": name, "valid": False, "error": str(exc)[:180]})
    return out



_SCHEMA_FIELDS = 60

_SCHEMA_SCAN_BYTES = 64 * 1024 * 1024




_TYPES_SCAN_BYTES = 16 * 1024 * 1024


def _geometry_counts(table, path: str) -> dict:



    from osgeo import ogr

    if ogr.GT_Flatten(table.GetGeomType()) != ogr.wkbUnknown:
        return {}
    try:
        if os.path.getsize(path) > _TYPES_SCAN_BYTES:
            return {}
    except OSError:
        return {}
    definition = table.GetLayerDefn()
    counts: dict = {}
    try:
        table.SetIgnoredFields([definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())])
        table.ResetReading()
        for feature in table:
            geometry = feature.GetGeometryRef()
            if geometry is None:
                continue
            kind = geometry.GetGeometryType()
            kind = ogr.GT_Flatten(kind) + (1000 if ogr.GT_HasZ(kind) else 0) + (2000 if ogr.GT_HasM(kind) else 0)
            counts[kind] = counts.get(kind, 0) + 1
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Geometry count stopped early: {exc}")
    finally:
        table.SetIgnoredFields([])
        table.ResetReading()
    return {_geometry_word(kind): count for kind, count in sorted(counts.items(), key=lambda item: -item[1])}


def _small(path: str) -> bool:
    try:
        return os.path.getsize(path) <= _SCHEMA_SCAN_BYTES
    except OSError:
        return True


def _reads_cheaply(table, path: str) -> bool:

    from osgeo import ogr

    return bool(table.TestCapability(ogr.OLCFastFeatureCount)) or _small(path)


def _table_schema(table, path: str) -> dict:






    from osgeo import ogr

    out = {}
    definition = table.GetLayerDefn()
    count = definition.GetFieldCount()
    encoding = text_encoding.shapefile_declared_encoding(table)
    names = [definition.GetFieldDefn(i).GetName() for i in range(min(count, _SCHEMA_FIELDS))]
    readable = [_readable(name, encoding) for name in names]
    out["fields"] = [{"name": name, "type": definition.GetFieldDefn(i).GetTypeName()}
                     for i, name in enumerate(readable)]
    if readable != names:
        out["names_encoding"] = f"the file declares none; read as {encoding or text_encoding.ansi_encoding()}"
    if count > _SCHEMA_FIELDS:
        out["field_count"] = count
    if table.GetGeomType() != ogr.wkbNone:
        if table.TestCapability(ogr.OLCFastGetExtent) or _small(path):
            try:

                box = table.GetExtent(can_return_null=True)
            except Exception:  # noqa: BLE001
                box = None
            if box:
                out["extent"] = {"xmin": box[0], "ymin": box[2], "xmax": box[1], "ymax": box[3]}
    if encoding:
        out["encoding"] = encoding
    return out


def _readable(text: str, encoding: str = "") -> str:






    if not any(0xDC80 <= ord(char) <= 0xDCFF for char in text):
        return text
    raw = text.encode("utf-8", "surrogateescape")
    for name in (encoding, text_encoding.ansi_encoding()):
        try:
            if name:
                return raw.decode(text_encoding.python_codec(name))
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace")




_CAD_EXTENSIONS = (".dwg", ".dxf")


def _safe_cad_stem(value: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "cad"))[:80].strip("._-") or "cad"
    if stem.upper() in {"CON", "PRN", "AUX", "NUL"}:
        stem = f"cad_{stem}"
    return stem







GML_COPY_BYTES = 5 * 1024 * 1024


def _gml_to_gpkg(path: str) -> str:


    stem = _safe_cad_stem(os.path.splitext(os.path.basename(path))[0])[:60] or "gml"
    gpkg = os.path.join(create_managed_temp_dir("gml"), stem + ".gpkg")
    try:
        from osgeo import gdal

        gdal.UseExceptions()
        translate_gpkg(gdal, gpkg, path)
    except InterruptedError:
        remove_tree(os.path.dirname(gpkg))
        raise
    except Exception as exc:  # noqa: BLE001
        remove_tree(os.path.dirname(gpkg))
        log_warning(f"GML not copied to a GeoPackage, read as it is: {exc}")
        return ""
    return gpkg


def _cad_crs_question(path: str, name: str) -> dict:






    def refusal(probe) -> dict:
        if not probe.isValid():


            return tool_error(f"GDAL cannot read {os.path.basename(path)}; nothing was imported.",
                              "EXECUTION_FAILED", hint="cad_unreadable")
        found = verdict(probe, QgsCoordinateReferenceSystem(), declared=False)
        found = found or {"verdict": "missing", "crs": "", "candidates": []}
        candidate_crs = list(found["candidates"])
        return tool_error(
            "CAD import needs the CRS the drawing was made in, and a drawing does not say it: "
            "nothing was imported.",
            "INVALID_ARGS",
            candidate_crs=candidate_crs,
            variant="candidates" if candidate_crs else "none", layer=name, cad=True,
            declared=found.get("crs") or "", candidates=candidate_crs,

            coordinates=[round(v, 3) for v in (probe.extent().xMinimum(), probe.extent().yMinimum(),
                                                 probe.extent().xMaximum(), probe.extent().yMaximum())],


            **_VERDICT_FACT.get(found["verdict"], {}))

    if on_main_thread():
        probe = QgsVectorLayer(path, name, "ogr")
        try:
            return refusal(probe)
        finally:
            delete_here(probe)
    probe = QgsVectorLayer(path, name, "ogr", worker_options())
    if probe.isValid():
        probe.extent()
    held = hand_over(probe)
    del probe

    def judge() -> dict:
        probe = held.take()
        try:
            return refusal(probe)
        finally:
            delete_here(probe)

    try:
        return run_on_main_thread(judge, timeout=60)
    finally:
        held.release()


def _add_cad_to_gpkg(path: str, name: str, crs: str | None) -> dict:








    if not str(crs or "").strip():



        return _cad_crs_question(path, name)
    target = QgsCoordinateReferenceSystem(str(crs).strip())
    if not target.isValid():
        return tool_error(f"The CRS {crs!r} is not known to QGIS; the CAD file was not imported.",
                          "INVALID_ARGS", hint="cad_bad_crs", crs=str(crs))
    try:
        from osgeo import gdal, ogr
        driver_names = ("CAD", "DWG") if path.lower().endswith(".dwg") else ("DXF", "CAD")
        driver_name = next((candidate for candidate in driver_names
                            if ogr.GetDriverByName(candidate) is not None), driver_names[0])
        driver = ogr.GetDriverByName(driver_name)
    except Exception as exc:  # noqa: BLE001
        return tool_error(f"GDAL CAD support is unavailable ({exc}).", "EXECUTION_FAILED",
                          hint="cad_no_driver")
    if driver is None:
        return tool_error(
            f"This QGIS/GDAL build has no {driver_name} driver, so {os.path.basename(path)} cannot be read.",
            "EXECUTION_FAILED", hint="cad_no_driver", driver=driver_name)
    directory = create_managed_temp_dir("cad")
    gpkg = os.path.join(directory, _safe_cad_stem(name) + ".gpkg")
    try:
        gdal.UseExceptions()




        assigned_crs = target.authid() or target.toWkt()
        translate_gpkg(gdal, gpkg, path, srcSRS=assigned_crs, dstSRS=assigned_crs,
                       layerName=_safe_cad_stem(name))
    except InterruptedError:
        remove_tree(directory)
        raise
    except Exception as exc:  # noqa: BLE001
        remove_tree(directory)
        return tool_error(f"Could not convert {os.path.basename(path)} to GeoPackage: {exc}",
                          "EXECUTION_FAILED", hint="cad_convert_failed")
    table = _safe_cad_stem(name)
    parts = _geometry_parts(gpkg, table) or [(f"{gpkg}|layername={table}", "")]


    built: list = []
    for uri, word in parts:
        facts: dict = {}
        label = f"{name} ({word})" if word else name

        def make(uri=uri, label=label, facts=facts):
            with ogr_opens():
                layer = QgsVectorLayer(uri, label, "ogr", worker_options())
            if layer.isValid():
                facts["count"] = layer.featureCount()
                facts["by_layer"] = layer.fields().lookupField("Layer") >= 0
            return layer

        built.append({"handle": built_here(make), "uri": uri, "label": label, "word": word, "facts": facts})
    colours = (_cad_colours(path) if any(p["handle"] is None or p["facts"].get("by_layer") for p in built)
               else None)

    def add() -> dict:
        taken = []
        try:
            layers = []
            for part in built:
                layer = take(part["handle"])
                if layer is None:
                    layer = QgsVectorLayer(part["uri"], part["label"], "ogr")
                    part["facts"].clear()
                taken.append(layer)
                if not layer.isValid():
                    return tool_error(f"GDAL created {gpkg}, but QGIS could not open its GeoPackage layer.",
                                      "EXECUTION_FAILED", hint="cad_open_failed")
                layers.append((layer, part["word"], _cad_layer_style(layer, colours), part["facts"].get("count")))
            if not still_awaited():
                return dict(_NOT_AWAITED)
            for layer, _word, _styled, _count in layers:
                QgsProject.instance().addMapLayer(layer)

            def count(layer, known):
                return known if known is not None else layer.featureCount()

            layer, _word, styled, known = layers[0]
            out = {"name": layer.name(), "layer_id": layer.id(), "feature_count": count(layer, known),
                   "crs": crs_ref(layer.crs()), "path": gpkg, "gpkg_path": gpkg,
                   "source_format": os.path.splitext(path)[1].lower().lstrip("."), "crs_assigned": target.authid()}
            if styled:
                out["styled"] = styled
            if len(layers) > 1:
                out["layers"] = [{"name": each.name(), "layer_id": each.id(), "geometry": word,
                                  "feature_count": count(each, known)} for each, word, _styled, known in layers]
            return out
        finally:
            for layer in taken:
                if QgsProject.instance().mapLayer(layer.id()) is not layer:
                    delete_here(layer)

    try:
        return run_on_main_thread(add, timeout=60)
    finally:
        for part in built:
            if part["handle"] is not None:
                part["handle"].release()


def _split_entries(entries) -> tuple:






    collection = enum_member(QgsWkbTypes, "Type", "GeometryCollection")
    unknown = enum_member(QgsWkbTypes, "Type", "Unknown")
    parts, left_out = [], 0
    for uri, wkb, count in entries:
        if count == 0:
            continue
        if QgsWkbTypes.flatType(wkb) in (collection, unknown):
            left_out += max(count, 0)
            continue
        parts.append((uri, wkb, count))
    if not parts or (len(parts) < 2 and not left_out):
        return [], 0
    parts.sort(key=lambda part: -part[2])
    return [(uri, QgsWkbTypes.geometryDisplayString(QgsWkbTypes.geometryType(wkb))) for uri, wkb, _n in parts], left_out


def _geometry_parts(gpkg: str, table: str | None) -> list:







    try:
        from qgis.core import Qgis

        details = query_sublayers(gpkg, Qgis.SublayerQueryFlag.ResolveGeometryType)
    except Exception:  # noqa: BLE001
        return []
    return _split_entries([(d.uri(), d.wkbType(), d.featureCount()) for d in details
                           if table is None or d.name() == table])[0]


def geometry_split(uri: str) -> tuple:










    source, _sep, table = uri.partition("|layername=")
    if "|" in source or source.lower().startswith(("/vsicurl", "http://", "https://")):
        return [], 0
    try:
        from qgis.core import Qgis

        details = query_sublayers(source, Qgis.SublayerQueryFlag.ResolveGeometryType)
    except Exception:  # noqa: BLE001
        return [], 0
    table = table.split("|", 1)[0]
    if not table and len({d.name() for d in details}) != 1:
        return [], 0
    return _split_entries([(d.uri(), d.wkbType(), d.featureCount()) for d in details
                           if not table or d.name() == table])


def split_left_out_note(left_out: int) -> str:

    return (f"{left_out} feature(s) of the file are geometry collections, which a QGIS layer of one "
            "geometry type does not hold; they are not loaded.")





_CAD_COLOUR_RE = re.compile(r"\b(?:fc|c):#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?")
_CAD_COLOUR_READ_MAX = 500_000


def _cad_colours(path: str) -> tuple | None:


    from collections import Counter

    try:
        from osgeo import ogr

        source = ogr.Open(path)
    except Exception:  # noqa: BLE001
        return None
    if source is None:
        return None
    colours: dict[str, Counter] = {}
    hidden: dict[str, int] = {}
    read = 0
    for index in range(source.GetLayerCount()):
        if read >= _CAD_COLOUR_READ_MAX:
            break
        cad = source.GetLayer(index)
        field = cad.GetLayerDefn().GetFieldIndex("Layer")
        for feature in cad:
            read += 1
            if read > _CAD_COLOUR_READ_MAX:
                break
            name = feature.GetFieldAsString(field) if field >= 0 else cad.GetName()
            match = _CAD_COLOUR_RE.search(feature.GetStyleString() or "")
            counter = colours.setdefault(name, Counter())
            if match is None:
                continue
            if (match.group(2) or "ff").lower() == "00":
                hidden[name] = hidden.get(name, 0) + 1
                continue
            counter[match.group(1).lower()] += 1
    source = None
    return colours, hidden


def _cad_layer_style(layer, read: tuple | None) -> str:









    from qgis.core import QgsCategorizedSymbolRenderer, QgsRendererCategory, QgsSymbol
    from qgis.PyQt.QtGui import QColor

    if read is None or layer.fields().lookupField("Layer") < 0:
        return ""
    colours, hidden = read
    if not colours:
        return ""
    categories = []
    for name in sorted(colours):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        if symbol is None:
            return ""
        common = colours[name].most_common(1)
        hexa = common[0][0] if common else "000000"
        symbol.setColor(QColor("#000000" if hexa == "ffffff" else f"#{hexa}"))
        shown = hidden.get(name, 0) <= sum(colours[name].values())
        categories.append(QgsRendererCategory(name, symbol, name, shown))

    others = QgsSymbol.defaultSymbol(layer.geometryType())
    if others is not None:
        others.setColor(QColor("#808080"))
        categories.append(QgsRendererCategory("", others, "Other CAD layers", True))
    layer.setRenderer(QgsCategorizedSymbolRenderer("Layer", categories))
    off = [c.label() for c in categories if not c.renderState()]
    return (f"by CAD layer, {len(colours)} layers in the drawing's own colours"
            + (f"; switched off in the drawing, so unticked: {', '.join(off[:10])}" if off else ""))


def _add_vector_layer(args: dict) -> dict:





    path = args["path"]
    name = args.get("name") or os.path.splitext(os.path.basename(path))[0]



    file_part, _bar, options = path.partition("|")
    if options and not args.get("name"):
        from qgis.core import QgsProviderRegistry

        name = QgsProviderRegistry.instance().decodeUri("ogr", path).get("layerName") or name
    real_path = _virtual_source_path(file_part) or file_part
    path_error = _checked_path(real_path)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")

    if not os.path.exists(real_path):
        return missing_file(real_path, f"File not found: {real_path}")

    encoding = _asked_encoding(args)
    if isinstance(encoding, dict):
        return encoding

    if os.path.isdir(real_path) and not real_path.rstrip("/\\").lower().endswith(".gdb"):


        from .vector_merge import folder_plan, start_folder_merge

        action, value = folder_plan(real_path, args.get("layer"))
        if action == "load":
            return _add_vector_layer({"path": value, "crs": args.get("crs"), "encoding": args.get("encoding"),
                                      "name": args.get("name") or os.path.splitext(os.path.basename(value))[0]})
        if action == "merge":

            return run_on_main_thread(lambda: start_folder_merge(real_path, value, name), timeout=60)
        return value

    if real_path.lower().endswith(_CAD_EXTENSIONS):
        return _add_cad_to_gpkg(real_path, name, args.get("crs"))

    if path.lower().endswith(CSV_EXTENSIONS):
        return add_csv(path, name, args.get("crs"), encoding=encoding)

    if not options and real_path.lower().endswith(".gml") and os.path.getsize(real_path) > GML_COPY_BYTES:
        copied = _gml_to_gpkg(real_path)
        if copied:
            added = _add_vector_layer({**args, "path": copied, "name": name})
            if isinstance(added, dict) and added.get("_error") is None:
                added["read_from"] = copied
                added["gml"] = real_path
            return added


    read_through(real_path)
    from .processing_paths import narrow_open_path


    opened, unopenable = narrow_open_path(file_part)
    uri = opened + path[len(file_part):]
    wanted = str(args.get("layer") or "").strip()
    archive_members: list = []
    if path.lower().endswith(".zip"):
        names, problem = _zip_names(path)
        if problem:
            return tool_error(f"Could not read the archive {os.path.basename(path)}: {problem}",
                              hint="archive_unreadable")


        members, tables = archive_datasets(names, lambda name: _zip_member_uri(path, name))
        gdbs = gdb_folders(names)
        rasters = [n for n in names if is_archive_raster(n)]
        if wanted and rasters:
            selected = members_matching(rasters, wanted)
            if selected and not members_matching(members + gdbs + tables, wanted):
                return _add_zipped_rasters(path, selected, args)
        if gdbs and not members and len(gdbs) == 1:


            listed = _add_vector_layer({**args, "path": _zip_member_uri(path, gdbs[0])})
            if isinstance(listed, dict) and listed.get("layers") and not listed.get("layer_id"):
                listed["path"] = path
            return listed
        members = members + gdbs





        if wanted:
            table = [n for n in tables if wanted.casefold() in (n.casefold(), os.path.basename(n).casefold())][:1]
        else:
            table = tables if not members and not rasters and len(tables) == 1 else []
        if table:
            unpacked = _unpack_local(path, table)
            if isinstance(unpacked, dict):
                return unpacked
            local = unpacked[1][0]
            return add_csv(local, args.get("name") or os.path.splitext(os.path.basename(table[0]))[0],
                           args.get("crs"), encoding=encoding)
        sublayer = ""
        if wanted:
            picked = members_matching(members, wanted)

            if (not picked and len(members) == 1
                    and container_layers(_zip_member_uri(path, members[0])) is not None):
                picked, sublayer = members, wanted
            if not picked:
                return tool_error(f"No file named {wanted!r} in {os.path.basename(path)}.",
                                  hint="archive_file_not_found", files=(members + tables or names)[:50])
            members = picked
        inner = [n for n in names if n.lower().endswith(".zip") and not n.startswith("__MACOSX/")]
        if not members and not tables and inner:


            return _add_inner_zips(path, inner, args)
        if not members and rasters and not wanted:
            return _add_zipped_rasters(path, rasters, args)
        if not members:
            return tool_error(f"{os.path.basename(path)} holds no vector file QGIS reads.",
                              hint="archive_no_vector_file", files=names[:50])
        if len(members) > 1 and wanted:

            from . import vector_merge

            folder, sources = _zip_member_uri(path, "").rstrip("/"), [_zip_member_uri(path, m) for m in members]
            return run_on_main_thread(lambda: vector_merge.start_folder_merge(folder, sources, name), timeout=60)
        if len(members) > 1:

            return {
                "path": path,
                "layers": members[:50],
                "_note": f"{os.path.basename(path)} holds {len(members)} vector files, none added yet.",
                **coded_fact(hint="archive_files_listed", archive=os.path.basename(path), count=len(members)),
            }
        if members[0] in gdbs:
            return _add_vector_layer({**args, "layer": None, "path": _zip_member_uri(path, members[0])})
        uri = _zip_member_uri(path, members[0])
        if not args.get("name"):
            name = os.path.splitext(os.path.basename(members[0]))[0]
        wanted = sublayer
    elif path.startswith("/vsizip/"):
        archive_members = archive_datasets(_zip_names(real_path)[0],
                                           lambda name: _zip_member_uri(real_path, name))[0]
    source = uri
    names = container_layers(source)
    if names is not None:
        if wanted:
            if names and wanted not in names:
                return tool_error(f"No layer named {wanted!r} in {os.path.basename(source)}.", "INVALID_ARGS",
                                  hint="container_layer_not_found", sublayers=names)
            uri = f"{source}|layername={wanted}"
            if not args.get("name"):
                name = wanted
        elif len(names) > 1:

            return {
                "path": path,
                "layers": describe_sublayers(source, names),
                "_note": f"{os.path.basename(source)} holds {len(names)} layers, none added yet.",
                **coded_fact(hint="container_layers_listed", source=os.path.basename(source), count=len(names)),
            }
        elif len(names) == 1:
            uri = f"{source}|layername={names[0]}"
            if not args.get("name"):
                name = names[0]

    facts: dict = {}


    siblings: list = []

    def split_parts(layer, options):
        if not layer.isValid():
            return layer

        parts, facts["left_out"] = geometry_split(layer.source())
        if not parts:
            return layer
        delete_here(layer)
        for part_uri, word in parts[1:]:
            label = f"{name} ({word})"
            siblings.append((built_here(lambda u=part_uri, n=label: QgsVectorLayer(u, n, "ogr", worker_options())),
                             part_uri, label))
        label = f"{name} ({parts[0][1]})" if len(parts) > 1 else name
        return QgsVectorLayer(parts[0][0], label, "ogr", options)

    def make():
        with ogr_opens():
            layer, facts["split"] = _open_vector(uri, name, real_path, worker_options(), encoding)
            layer = split_parts(layer, worker_options())
        if layer.isValid():
            facts["count"] = layer.featureCount()
        return layer

    built = built_here(make)
    on_main: dict = {}

    def build_on_main():
        siblings.clear()
        with ogr_opens():
            layer, on_main["split"] = _open_vector(uri, name, real_path, QgsVectorLayer.LayerOptions(), encoding)
            return split_parts(layer, QgsVectorLayer.LayerOptions())

    def add(layer) -> dict:
        if not layer.isValid():
            if archive_members:
                return tool_error(f"Failed to load vector layer from: {uri}", hint="archive_member_load_failed",
                                  layers=archive_members[:50])
            return tool_error(f"Failed to load vector layer from: {uri}"
                              + (f": {unopenable}" if unopenable else ""))
        split = facts.get("split") if built is not None else on_main.get("split")
        crs_outcome = _apply_requested_crs(layer, args.get("crs"))
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        added = [layer]
        for handle, part_uri, label in siblings:
            sibling = take(handle)
            sibling = sibling if sibling is not None else QgsVectorLayer(part_uri, label, "ogr")
            if sibling.isValid():
                _apply_requested_crs(sibling, args.get("crs"))
                QgsProject.instance().addMapLayer(sibling)
                added.append(sibling)
            else:
                delete_here(sibling)
        out = {
            "name": layer.name(),
            "layer_id": layer.id(),
            "feature_count": facts["count"] if built is not None and "count" in facts else layer.featureCount(),
            "crs": crs_ref(layer.crs()),
        }
        if len(added) > 1:
            out["layers"] = [{"name": each.name(), "layer_id": each.id(),
                              "geometry": QgsWkbTypes.geometryDisplayString(each.geometryType()),
                              "feature_count": each.featureCount()} for each in added]
        if facts.get("left_out"):
            out["not_loaded"] = split_left_out_note(facts["left_out"])
        out.update(crs_outcome)
        if layer.customProperty(_ENCODING_PROPERTY):
            from .csv_loader import read_as


            out["encoding"] = read_as(layer, layer.dataProvider().encoding(), "given" if encoding else "assumed")
        if split is not None:
            from .vector_merge import split_note

            out.update({"path": split["gpkg"], "source_format": os.path.splitext(real_path)[1].lstrip(".").lower(),
                        "description_fields": split["description_fields"], "_note": split_note(split)})
        return out

    return _on_main_with(built, build_on_main, add)



_INNER_ZIPS = 20



_ARCHIVE_RASTER_EXTENSIONS = (".tif", ".tiff", ".img", ".jp2", ".asc", ".nc", ".bil", ".flt", ".hgt", ".xyz",
                               ".sid")


def is_archive_raster(name: str) -> bool:


    if name.startswith("__MACOSX/") or os.path.basename(name).startswith("._"):
        return False
    lowered = name.lower()
    return lowered.endswith(_ARCHIVE_RASTER_EXTENSIONS) or os.path.basename(lowered) == "hdr.adf"



_ARCHIVE_LIST_MAX = 50


def _archive_names(paths: list, root: str) -> list:

    return [os.path.relpath(f, root).replace(os.sep, "/") for f in paths[:_ARCHIVE_LIST_MAX]]


def load_unpacked_raster(tmp_dir: str, url: str, paths: list, layer_name) -> dict:


    if len(paths) > 1:
        return {"url": url, "layers": _archive_names(paths, tmp_dir), "local_paths": paths[:_ARCHIVE_LIST_MAX],
                "folder": tmp_dir,
                "_note": f"The archive holds {len(paths)} rasters, none added yet.",
                "load_note": coded_fact(hint="archive_rasters_load")}
    loaded = _add_raster_layer({"path": paths[0], "name": layer_name or None})
    if isinstance(loaded, dict) and loaded.get("_error") is not None:
        remove_tree(tmp_dir)
        return loaded
    if isinstance(loaded, dict):
        loaded["url"] = url
    return loaded


def _unpack_local(path: str, names: list, *, sidecars: bool = False) -> tuple[str, list[str]] | dict:

    import zipfile
    import zlib

    folder = create_managed_temp_dir("unzipped")
    room = limits.current("MAX_STREAM_BYTES")
    keep = False
    try:
        on_disk = room_to_write(folder)
        if on_disk is not None:
            room = min(room, on_disk)
        with zipfile.ZipFile(path) as archive:
            members = ([info for info in archive.infolist() if not info.flag_bits & 0x1]
                       if sidecars else [archive.getinfo(name) for name in names])
            size = sum(info.file_size for info in members)
            if size > room:
                raise archive_io.TooLarge
            paths = archive_io.unpack(archive, members, folder, room)
        selected = [paths[name] for name in names]
        keep = True
        return folder, selected
    except net.FetchCancelled:
        return tool_error("The run was stopped while the archive was being unpacked.", "CANCELLED")
    except archive_io.TooLarge:
        return tool_error(f"{os.path.basename(path)} unpacks to {size / 2 ** 20:,.0f} MB, over the "
                          f"{max(room, 0) / 2 ** 20:,.0f} MB this computer can unpack now.",
                          hint="archive_too_large", files=names[:50])
    except (zipfile.BadZipFile, KeyError, RuntimeError, OSError, EOFError, zlib.error) as exc:
        return tool_error(f"Could not read the archive {os.path.basename(path)}: {exc}", hint="archive_unreadable")
    finally:
        if not keep:
            remove_tree(folder)


def _add_zipped_rasters(path: str, rasters: list, args: dict) -> dict:




    unpacked = _unpack_local(path, rasters, sidecars=True)
    if isinstance(unpacked, dict):
        return unpacked
    folder, paths = unpacked
    loaded = load_unpacked_raster(folder, path, paths, args.get("name"))
    if isinstance(loaded, dict):
        loaded.pop("url", None)
        loaded["archive"] = path
    return loaded


def _add_inner_zips(path: str, inner: list, args: dict) -> dict:


    unpacked = _unpack_local(path, inner[:_INNER_ZIPS])
    if isinstance(unpacked, dict):
        return unpacked
    _, local = unpacked
    if len(local) == 1:
        added = _add_vector_layer({**args, "path": local[0]})
        if isinstance(added, dict):
            added["inner_archive"] = inner[0]
        return added
    return {
        "path": path,
        "layers": inner[:_INNER_ZIPS],
        "local_paths": local,
        "_note": f"{os.path.basename(path)} holds {len(inner)} zip files, none added yet.",
        **coded_fact(hint="archive_files_listed", archive=os.path.basename(path), count=len(inner)),
    }


def _asked_encoding(args: dict):

    asked = str(args.get("encoding") or "").strip()
    if not asked:
        return ""
    from qgis.core import QgsVectorDataProvider

    listed = {name.casefold(): name for name in QgsVectorDataProvider.availableEncodings()}
    for spelling in text_encoding.spellings(asked):
        if spelling.casefold() in listed:
            return listed[spelling.casefold()]
    return tool_error(f"Unknown encoding {asked!r}.", "INVALID_ARGS", hint="pg_encoding_unknown", encoding=asked)


def _open_vector(uri: str, name: str, real_path: str, options, encoding: str = "") -> tuple:






    if real_path.lower().endswith((".kml", ".kmz")):

        from .vector_merge import split_description

        source, _sep, sublayer = uri.partition("|layername=")
        split = split_description(source, sublayer or None, name)
        if split is not None:
            rebuilt = QgsVectorLayer(split["uri"], name, "ogr", options)
            if rebuilt.isValid():
                return rebuilt, split
            delete_here(rebuilt)
    layer = QgsVectorLayer(uri, name, "ogr", options)

    encoding = encoding or text_encoding.dbf_encoding(real_path)
    if encoding and layer.isValid():


        layer.setProviderEncoding(encoding)
        layer.setCustomProperty(_ENCODING_PROPERTY, encoding)
    return layer, None


_ENCODING_PROPERTY = "terralab/encoding_read"




NO_CRS_WARNING = "The file declares no CRS, so QGIS cannot place it."


def _apply_requested_crs(layer, wanted) -> dict:








    provider = layer.dataProvider()
    declared = provider.crs() if provider is not None else layer.crs()
    wanted = str(wanted or "").strip()
    if not wanted:


        if declared.isValid() or layer.crs().isValid() or not layer.isSpatial():
            return {}
        return {"warning": NO_CRS_WARNING}
    target = QgsCoordinateReferenceSystem(wanted)
    if not target.isValid():
        return {"warning": (f"crs {wanted!r} is not a CRS QGIS knows, so it was not applied."
                            + ("" if declared.isValid() else " The file declares none either: QGIS cannot place it."))}
    if not declared.isValid():
        layer.setCrs(target)
        return {"crs_assigned": target.authid() or wanted}
    if declared == target:
        return {}
    named = declared.authid() or declared.description() or "a custom CRS"
    return {"warning": f"The file declares {named}, so crs {wanted} was not applied.",
            **coded_fact(hint="crs_request_not_applied", declared=named, requested=wanted)}


def _add_raster_layer(args: dict) -> dict:
    path = args["path"]
    name = args.get("name") or os.path.splitext(os.path.basename(path))[0]

    if path.startswith(("http://", "https://", "/vsicurl/", "ftp://")):
        return tool_error("This loader reads local raster files only.", hint="raster_remote_source")

    path_error = _checked_path(path)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")

    if not _source_exists(path):
        return missing_file(path, f"File not found: {path}")

    from .processing_paths import narrow_open_path


    source, unopenable = narrow_open_path(path)
    subdataset = str(args.get("layer") or "").strip()
    variables = [] if path.lower().endswith(".zip") else raster_variables(source)
    if variables:

        picked = [entry[0] for entry in variables
                  if subdataset and subdataset.casefold() in (entry[1].casefold(), entry[0].casefold())]
        if not picked:
            listed = [{"variable": variable, "description": description} for _, variable, description in variables]
            if subdataset:
                return tool_error(f"{os.path.basename(path)} holds no variable named {subdataset!r}.", "INVALID_ARGS",
                                  hint="raster_variable_not_found", variables=listed[:50], local_path=path)
            return {"variables": listed[:50], "local_path": path,
                    "_note": f"The file holds {len(variables)} variables, none added yet.",
                    "load_note": coded_fact(hint="raster_variables_load", count=len(variables))}
        source = picked[0]
    elif path.lower().endswith(".zip") and subdataset:



        names, problem = _zip_names(path)
        picked = members_matching([n for n in names if not n.endswith("/")], subdataset)
        if problem or len(picked) != 1:
            return {**tool_error(f"{path} could not be read: {problem}" if problem else
                                 f"layer '{subdataset}' names {len(picked)} files of {os.path.basename(path)}, "
                                 "and a raster loads from one.",
                                 "EXECUTION_FAILED" if problem else "INVALID_ARGS"),
                    "files": [n for n in names if not n.endswith("/")][:50]}
        source = _zip_member_uri(path, picked[0])
        if not args.get("name"):
            name = os.path.splitext(os.path.basename(picked[0]))[0]



    stretch = elevation_stretch(source, name)
    built = built_here(lambda: QgsRasterLayer(source, name, "gdal", worker_options(QgsRasterLayer)))

    def add(layer) -> dict:
        if not layer.isValid():
            return tool_error(f"Failed to load raster layer from: {source}"
                              + (f": {unopenable}" if unopenable else ""))
        normalise_crs(layer)
        styled = apply_elevation_style(layer, stretch)
        if not still_awaited():
            return dict(_NOT_AWAITED)
        QgsProject.instance().addMapLayer(layer)
        return {
            "name": layer.name(),
            "layer_id": layer.id(),
            "crs": crs_ref(layer.crs()),
            "width": layer.width(),
            "height": layer.height(),
            **({"styled": styled} if styled else {}),
        }

    return _on_main_with(built, lambda: QgsRasterLayer(source, name), add)














_REMOTE_POINT_CLOUD_PROVIDERS = ("copc", "ept", "vpc")


def point_cloud_provider(source: str) -> str:

    lower = source.lower().split("?", 1)[0].rstrip("/")
    if lower.endswith("ept.json"):
        return "ept"
    if lower.endswith(".vpc"):
        return "vpc"
    if lower.endswith(".copc.laz"):
        return "copc"
    if lower.endswith((".las", ".laz")):
        return "pdal"
    return ""


def _provider_available(key: str) -> bool:







    try:
        from qgis.core import QgsProviderRegistry
        return key in QgsProviderRegistry.instance().providerList()
    except Exception:  # noqa: BLE001
        return True


def _local_vpc(url: str, name: str) -> str | dict:


    from .data_inspect import http_refusal

    try:
        document = json.loads(net.fetch(url, timeout=60, max_bytes=limits.current("MAX_DOWNLOAD_BYTES"),
                                        total_timeout=120).body)
        assets = [asset for tile in document["features"] for asset in tile["assets"].values()]
        hosts = {}
        for asset in assets:
            asset["href"] = urllib.parse.urljoin(url, asset["href"])
            hosts.setdefault(urllib.parse.urlsplit(asset["href"])[:2], asset["href"])
    except net.FetchCancelled:
        return tool_error("The run was stopped.", "CANCELLED")
    except (ValueError, KeyError, TypeError, AttributeError):
        return tool_error(f"{url} is not a virtual point cloud: it lists no tile.", "INVALID_ARGS",
                          hint="point_cloud_load_failed")
    except (OSError, net.FetchTooLarge, net.FetchDeadline) as exc:
        return http_refusal(url, exc) or tool_error(f"Could not fetch {url}: {net.failure_text(exc)}", "NETWORK_ERROR")
    for (scheme, _host), href in hosts.items():
        if scheme not in ("http", "https"):
            return tool_error(f"{url} lists a tile that is not on the web: {href}", "INVALID_ARGS",
                              hint="point_cloud_load_failed")
        net.check_url(href)
    path = os.path.join(create_managed_temp_dir("extract"), f"{file_stem(name, 'cloud')}.vpc")
    with open(path, "w", encoding="utf-8") as sink:
        json.dump(document, sink)
    return path


def _add_point_cloud_layer(args: dict) -> dict:

    source = str(args.get("path") or args.get("source") or "").strip()
    if not source:
        return tool_error("A point cloud needs a file path or a URL.", "INVALID_ARGS")

    provider = point_cloud_provider(source)
    if not provider:
        return tool_error(f"Not a point cloud source: {source}", "INVALID_ARGS")

    remote = source.lower().startswith(("http://", "https://", "ftp://", "/vsicurl/"))
    if remote:
        source = source.replace("/vsicurl/", "", 1)
        if provider not in _REMOTE_POINT_CLOUD_PROVIDERS:
            return tool_error(f"A remote {os.path.splitext(source)[1]} has no index, so it can only be read "
                              "once downloaded in full.", hint="point_cloud_remote_unindexed")
    else:
        path_error = validate_path(source, write=False)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")
        if not os.path.exists(source):
            return tool_error(f"File not found: {source}")

    if not _provider_available(provider):
        return tool_error(f"This QGIS build has no {provider} provider, so it cannot open point clouds.",
                          hint="point_cloud_provider_missing", provider=provider)

    try:
        from qgis.core import QgsPointCloudLayer
    except ImportError:
        return tool_error("This QGIS version has no point cloud support.", hint="point_cloud_qgis_version")

    name = args.get("name") or os.path.splitext(os.path.basename(source.split("?", 1)[0]))[0] or "point cloud"
    address = source
    if remote and provider == "vpc":
        source = _local_vpc(address, name)
        if isinstance(source, dict):
            return source

    def make():
        options = worker_options(QgsPointCloudLayer)

        options.skipStatisticsCalculation = True
        return QgsPointCloudLayer(source, name, provider, options)

    def add(layer) -> dict:
        return _point_cloud_added(layer, address, provider, remote)

    if not remote:
        return _on_main_with(None, lambda: QgsPointCloudLayer(source, name, provider), add)

    return _on_main_with(built_here(make), make, add)


def _point_cloud_added(layer, source: str, provider: str, remote: bool) -> dict:

    if not layer.isValid():
        return tool_error(f"Failed to load point cloud from: {source}", hint="point_cloud_load_failed")

    from .pointcloud_style import give_3d_renderer, style_first_time

    styled = style_first_time(layer) if remote and provider != "vpc" else ""
    if not still_awaited():
        return dict(_NOT_AWAITED)
    give_3d_renderer(layer)
    QgsProject.instance().addMapLayer(layer)
    out = {
        "name": layer.name(),
        "layer_id": layer.id(),
        "provider": provider,
        "crs": crs_ref(layer.crs()),
        **({"styled": styled} if styled else {}),
    }
    try:
        out["point_count"] = int(layer.pointCount())
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    try:
        stats = layer.attributes()
        out["attributes"] = [stats.at(i).name() for i in range(stats.count())]
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    if remote:
        out["_note"] = ("Read in place over HTTP range requests: nothing was downloaded, and only the octree "
                        "nodes the view needs are fetched.")
        if provider == "vpc":
            out["_note"] += " QGIS outlines the tiles until the map is zoomed in on a few of them."
    return out


def _raster_staged_files(staging: str) -> list:






    directory = os.path.dirname(staging) or "."
    stem = os.path.splitext(os.path.basename(staging))[0]
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return [os.path.join(directory, name) for name in names
            if (name == stem or name.startswith(stem + ".")) and os.path.isfile(os.path.join(directory, name))]


def _style_into_export(layer, path: str, driver: str, table: str) -> dict:









    if driver != "GPKG" or not isinstance(layer, QgsVectorLayer):
        return {}
    renderer = layer.renderer()
    if renderer is None or (renderer.type() == "singleSymbol" and not layer.labelsEnabled()):
        return {}
    from .style_defaults import carry_style

    written = QgsVectorLayer(f"{path}|layername={table}", table, "ogr")
    try:
        if not written.isValid() or not carry_style(layer, written, "export_layer", replace=True):
            return {}
        saver = getattr(written, "saveStyleToDatabaseV2", None) or written.saveStyleToDatabase
        saver(table, "", True, "")
        listed = written.listStylesInDatabase()
        names = listed[2] if isinstance(listed, tuple) and len(listed) > 2 else []
        if table not in list(names or []):
            return {}
    except Exception as exc:  # noqa: BLE001
        log_warning(f"export_layer: style of {layer.name()} not stored in {os.path.basename(path)}: {exc}")
        return {}
    finally:
        release_pooled_handles(written)
        del written
    return {"style_in_gpkg": True, "renderer": renderer.type(),
            "note": "the table opens with this layer's style in any QGIS project (its default style)"}


def _unsaved_edits_at(path: str, skip_ids=()) -> dict:

    for reading in layers_reading(path):
        if isinstance(reading, QgsVectorLayer) and reading.id() not in skip_ids and reading.isModified():
            return tool_error(f"Layer '{reading.name()}' has unsaved edits in {os.path.basename(path)}. "
                              f"The file is unchanged.", hint="export_target_unsaved_edits",
                              layer=reading.name(), file=os.path.basename(path))
    return {}


def _publish_export(layer, staging: str, path: str, driver: str, expected: tuple) -> tuple[dict, dict]:






    lead = f"Could not put the export in place at {path}: "
    if driver != "GPKG" or not expected:

        edited = _unsaved_edits_at(path, {layer.id()})
        if edited:
            return edited, {}
        released = [] if driver == "GPKG" else release_layers_at_path(path, skip_ids={layer.id()})
        left = {"replaced_layers": released} if released else {}
        written = publish_staged_write(staging, path, gpkg_before=expected if driver == "GPKG" else None)
        return ({**_export_failure(path, written, lead=lead), **left} if written else {}), left

    with canvas_frozen():
        states, detach_error = detach_vector_layers_at_path(path)
        if detach_error:
            return detach_error, {}
        try:
            written = publish_staged_write(staging, path, gpkg_before=expected)
        finally:
            failed = restore_detached_layers(states)
    if failed:
        outcome = lead + written if written else f"The export was saved to {path}."
        return tool_error(f"{outcome} Could not restore these layers: {', '.join(failed)}"), {}
    if written:
        return _export_failure(path, written, lead=lead), {}
    return {}, {"refreshed_layers": [state["name"] for state in states]} if states else {}





_NON_FINITE_PHRASE = "non-finite values"


def _export_failure(path: str, error_msg: str, lead: str = "Export failed: ") -> dict:







    if IS_WINDOWS and os.path.exists(path) and any(
            word in (error_msg or "").lower() for word in ("already exists", "[winerror 32]")):
        return tool_error(f"{lead}{error_msg}", hint="export_file_held", file=os.path.basename(path))
    collapsed, repeats = vector_write.collapse_repeats(error_msg)
    if _NON_FINITE_PHRASE in (error_msg or ""):
        many = f"{repeats} features hold" if repeats > 1 else "A feature holds"
        return tool_error(f"{lead}{collapsed} {many} a coordinate that is NaN or infinite, which no OGR "
                          "format can write; the rest of the layer was not written either.",
                          hint="export_non_finite_coordinates", features=repeats)
    return tool_error(f"{lead}{collapsed}")











SHAPEFILE_FIELD_NAME_MAX = 10


def _dbase_name(original: str) -> str:




    folded = "".join(char for char in unicodedata.normalize("NFKD", original) if not unicodedata.combining(char))
    kept = folded if folded.isascii() else original
    return "".join(char if char.isalnum() else "_" for char in kept).strip("_") or "field"


def _cut_to_bytes(name: str, size: int) -> str:

    while len(name.encode("utf-8")) > size:
        name = name[:-1]
    return name


def _shapefile_field_names(layer) -> tuple[list[str], dict[str, str]]:






    used = set()
    names = []
    mapping = {}
    for field in layer.fields():
        original = str(field.name())
        base = _cut_to_bytes(_dbase_name(original), SHAPEFILE_FIELD_NAME_MAX)
        candidate = base
        suffix = 2
        while candidate.casefold() in used:
            tail = str(suffix)
            candidate = _cut_to_bytes(base, SHAPEFILE_FIELD_NAME_MAX - len(tail)) + tail
            suffix += 1
        used.add(candidate.casefold())
        names.append(candidate)
        mapping[original] = candidate
    return names, mapping


def _field_kind_name(field) -> str:

    try:
        actual = field.type()
    except Exception:  # noqa: BLE001
        return ""
    for name, qtype in FIELD_TYPES.items():
        if qtype == actual:
            return name
    return ""


def _staging_failure(path: str, exc: Exception) -> dict:
    return tool_error(f"Could not prepare the export beside {os.path.basename(path)}: {exc}",
                      "EXECUTION_FAILED", hint="export_staging_failed")


def _copy_into_staging(_task, source: str, staging: str) -> bool:


    _sqlite_copy(source, staging)
    return True


def _export_in_background(layer, path: str, staging: str, driver: str, options, count: int, *,
                          expected: tuple,
                          extra: dict | None = None, stage_from: str | None = None):








    try:
        from qgis.core import QgsTask, QgsVectorFileWriterTask
    except ImportError:
        return None
    try:


        task = QgsVectorFileWriterTask(layer, staging, options)
    except (TypeError, ValueError):
        discard_staged_write(staging)
        return None
    copy = None
    if stage_from:
        try:
            copy = QgsTask.fromFunction(f"Copy {os.path.basename(stage_from)} before the export",
                                        _copy_into_staging, stage_from, staging)
        except (AttributeError, TypeError, ValueError):
            discard_staged_write(staging)
            return None
    done = {"exported": path, "format": driver, "feature_count": count,
            "selected_only": options.onlySelectedFeatures}
    done.update(extra or {})

    def wire(_task_id: str, entry: dict) -> None:



        entry["partial_file"] = staging
        entry["staged_for"] = path


        entry["parameters"] = {"INPUT": layer}
        watch_removals()




        def complete(_name: str) -> None:




            try:
                if entry.get("status") != "running":
                    discard_staged_write(staging)
                    entry.pop("partial_file", None)
                    entry["note"] = (f"The export was stopped. {os.path.basename(path)} was not touched: the "
                                     f"write went to a file of its own, which has been removed.")
                    return
                publish_error, facts = _publish_export(layer, staging, path, driver, expected)
                if publish_error:
                    discard_staged_write(staging)
                    entry.pop("partial_file", None)
                    entry.pop("staged_for", None)
                    entry["status"] = "error"
                    entry["error"] = publish_error["_error"]
                    for key in ("code", "suggestion", "hint", "layer", "replaced_layers"):
                        if key in publish_error:
                            entry[key] = publish_error[key]
                    return
                done.update(facts)
                try:
                    done.update(_style_into_export(layer, path, driver, options.layerName))
                except RuntimeError:
                    pass
                entry.pop("partial_file", None)
                entry.pop("staged_for", None)
                entry["status"] = "complete"
                entry["progress"] = 100
                entry["outputs"] = done
            finally:
                let_go(entry)

        def failed(_code, message) -> None:
            try:
                discard_staged_write(staging)
                entry.pop("partial_file", None)
                if entry.get("status") != "running":
                    return
                entry["status"] = "error"
                entry["error"] = (f"Export failed: {message}. {os.path.basename(path)} is unchanged: the write "
                                  f"went to a file of its own.")
            finally:
                let_go(entry)

        def stopped() -> None:



            try:
                if copy is not None:
                    with contextlib.suppress(RuntimeError):
                        copy.cancel()
                discard_staged_write(staging)
                entry.pop("partial_file", None)
                failed_copy = getattr(copy, "exception", None) if copy is not None else None
                if failed_copy is not None and entry.get("status") != "canceled":
                    entry["status"] = "error"
                    entry.pop("hint", None)
                    entry["error"] = (f"Could not prepare the export beside {os.path.basename(path)}: {failed_copy}. "
                                      f"{os.path.basename(path)} is unchanged.")
                    return
                entry.setdefault("note", (f"The export was stopped. {os.path.basename(path)} was not touched: "
                                          f"the write went to a file of its own, which has been removed."))
            finally:
                let_go(entry)

        task.writeComplete.connect(complete)
        task.errorOccurred.connect(failed)
        try:
            task.taskTerminated.connect(stopped)
        except (AttributeError, TypeError):  # noqa: BLE001
            pass

    try:
        task_id, entry = register_task(task, f"export_layer {driver}", connect=wire, after=copy)
        if copy is not None:
            def copied() -> None:

                if entry.get("status") != "running":
                    discard_staged_write(staging)

            copy.taskCompleted.connect(copied)
            copy.taskTerminated.connect(copied)
            if add_task(copy) == 0:
                task.cancel()
    except Exception:  # noqa: BLE001
        discard_staged_write(staging)
        return None
    return {"task_id": task_id, "status": "running", "exporting": path, "feature_count": count,
            **coded_fact(hint="export_running", task_id=task_id),
            "poll": {"tool": "get_task_status", "args": {"task_id": task_id},
                     "interval_s": 0.4, "label": f"Writing {os.path.basename(path)}"}}


def _folder_letters(folder: str) -> str:

    return re.sub(r"[\W_]+", "", folder.casefold())


def misspelt_folder(path: str) -> dict | None:











    folder = os.path.dirname(os.path.abspath(os.path.expanduser(path)))
    if not folder or os.path.isdir(folder):
        return None
    basename = os.path.basename(path).lower()
    wanted = _folder_letters(folder)
    for layer in QgsProject.instance().mapLayers().values():
        try:
            source = layer.source().split("|", 1)[0]
        except Exception:  # nosec B112
            continue
        if (os.path.basename(source).lower() == basename and os.path.isfile(source)
                and _folder_letters(os.path.dirname(os.path.abspath(source))) == wanted):
            return tool_error(
                f"The folder {folder} does not exist, and the project already reads {os.path.basename(source)} "
                f"from {source} (layer {layer.name()!r}). Nothing was written.",
                "INVALID_ARGS", hint="export_folder_misspelt", existing_path=source,
            )
    return None


_RASTER_DRIVERS = {".tif": "GTiff", ".tiff": "GTiff", ".vrt": "VRT", ".img": "HFA", ".asc": "AAIGrid"}


def _export_raster(layer, path: str, args: dict) -> dict:

    ext = os.path.splitext(path)[1].lower()
    driver = _RASTER_DRIVERS.get(ext)
    if not driver:
        return tool_error(f"Unsupported raster format '{ext}'.", "INVALID_ARGS", hint="export_raster_format")
    if args.get("crs") and args["crs"] != layer.crs().authid():
        return tool_error(
            f"export_layer copies a raster on its own grid and does not reproject it ({layer.crs().authid()} "
            f"to {args['crs']}).", "INVALID_ARGS", hint="export_raster_reproject", path=path)
    if os.path.exists(path) and not args.get("overwrite"):
        return tool_error(f"{path} already exists.", "INVALID_ARGS", hint="export_raster_exists", path=path)
    source = layer.source().split("|", 1)[0]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    staging = staging_path(path)
    try:
        if layer.providerType() == "gdal" and os.path.isfile(source):
            from osgeo import gdal

            translate_kwargs = {"format": driver}
            if driver == "GTiff":
                translate_kwargs["creationOptions"] = ["TILED=YES", "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"]
            copied = gdal.Translate(staging, source, **translate_kwargs)
            if copied is None:
                raise RuntimeError(gdal.GetLastErrorMsg() or "GDAL could not write the copy")
            del copied
        else:
            from qgis.core import QgsRasterFileWriter, QgsRasterPipe

            width, height = int(layer.width() or 0), int(layer.height() or 0)
            if width <= 0 or height <= 0 or width * height > 250_000_000:
                return tool_error(
                    f"Raster '{layer.name()}' ({width:,}x{height:,} px) cannot be exported whole on "
                    "this provider. Clip to a smaller extent or lower resolution with run_processing.",
                    "INVALID_ARGS", hint="export_raster_too_large")
            provider = layer.dataProvider()
            pipe = QgsRasterPipe()
            if not pipe.set(provider.clone()):
                raise RuntimeError("the raster pipe refused the layer's provider")
            writer = QgsRasterFileWriter(staging)
            writer.setOutputFormat(driver)
            if driver == "GTiff" and hasattr(writer, "setCreateOptions"):
                writer.setCreateOptions(["TILED=YES", "BIGTIFF=IF_SAFER"])
            code = writer.writeRaster(pipe, layer.width(), layer.height(), layer.extent(), layer.crs(),
                                      QgsProject.instance().transformContext())
            if int(code) != 0:
                raise RuntimeError(f"QgsRasterFileWriter returned error {int(code)}")
        released = release_layers_at_path(path, skip_ids={layer.id()})




        staged_stem = os.path.splitext(staging)[0]
        target_stem = os.path.splitext(path)[0]
        moves = [(produced, target_stem + produced[len(staged_stem):]) for produced in _raster_staged_files(staging)]
        landing = {os.path.normcase(final) for _produced, final in moves}
        if os.path.normcase(path) not in landing:
            raise RuntimeError("the writer left no file to put in place")
        refused = swap_in(moves, [part for part in companions(path) if os.path.normcase(part) not in landing])
        if refused:
            raise RuntimeError(refused)
    except Exception as exc:  # noqa: BLE001
        for produced in _raster_staged_files(staging):
            remove_quietly(produced)
        return tool_error(f"Could not write {path}: {exc}", "EXECUTION_FAILED", hint="export_raster_write_failed")
    try:
        opts = QgsRasterLayer.LayerOptions()
        opts.loadDefaultStyle = False
        written = QgsRasterLayer(path, "check", "gdal", opts)
    except Exception:  # noqa: BLE001
        written = QgsRasterLayer(path, "check")
    out = {"exported": path, "format": driver, "kind": "raster",
           "width": written.width(), "height": written.height(), "band_count": written.bandCount(),
           "crs": crs_ref(written.crs())}
    if written.isValid() and written.bandCount():
        provider = written.dataProvider()
        out["nodata"] = provider.sourceNoDataValue(1) if provider.sourceHasNoDataValue(1) else None
    if released:
        out["replaced_layers"] = released
    return out


def _csv_geometry(layer) -> tuple[str, list[str]] | dict:










    wkb = layer.wkbType()
    by_name = {field.name().casefold(): field.name() for field in layer.fields()}
    if (QgsWkbTypes.flatType(wkb) == enum_member(QgsWkbTypes, "Type", "Point")
            and not QgsWkbTypes.hasM(wkb)):
        has_z = QgsWkbTypes.hasZ(wkb)
        columns = ["X", "Y", "Z"] if has_z else ["X", "Y"]
        if not any(column.casefold() in by_name for column in columns):
            return ("GEOMETRY=AS_XYZ" if has_z else "GEOMETRY=AS_XY", columns)
    if "wkt" not in by_name:
        return ("GEOMETRY=AS_WKT", ["WKT"])
    return tool_error(
        f"Layer '{layer.name()}' already has a field named {by_name['wkt']}, the name the CSV geometry column "
        f"would take, so the file could not be read back. Nothing was written.",
        "INVALID_ARGS", hint="csv_geometry_column_clash", field=by_name["wkt"], layer=layer.name(),
    )


def _holds_json(field) -> bool:
    return field.type() in (QVAR_MAP, QVAR_LIST)


def _json_as_text():









    class JsonAsText(QgsVectorFileWriter.FieldValueConverter):
        def fieldDefinition(self, field):
            return QgsField(field.name(), QVAR_STRING) if _holds_json(field) else QgsField(field)

        def convert(self, index, value):
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, default=str)
            return value

        def clone(self):
            return JsonAsText()

    _CONVERTERS_IN_USE.append(JsonAsText())
    return _CONVERTERS_IN_USE[-1]


_CONVERTERS_IN_USE: list = []


def _export_layer(args: dict) -> dict:
    from qgis.core import QgsCoordinateReferenceSystem, QgsVectorFileWriter

    layer = resolve_layer(args["layer_name"])
    if not layer:
        return layer_not_found(args["layer_name"])
    invalid = unreadable_error(layer)
    if invalid is not None:
        return invalid

    path = args["path"]
    path_error = validate_path(path, write=True)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")


    path = os.path.abspath(os.path.expanduser(path))
    misspelt = misspelt_folder(path)
    if misspelt:
        return misspelt
    if isinstance(layer, QgsRasterLayer):
        return _export_raster(layer, path, args)
    if not isinstance(layer, QgsVectorLayer):
        return tool_error(f"Layer '{args['layer_name']}' is neither a vector nor a raster layer", "INVALID_ARGS")

    ext = os.path.splitext(path)[1].lower()
    if ext == ".dxf":


        from .cad_export import export_dxf

        return export_dxf(layer, path, args)
    if ext == ".dwg":
        return tool_error("QGIS cannot write DWG: GDAL reads it but has no DWG writer.", "INVALID_ARGS",
                          hint="dwg_not_writable")
    driver_map = {
        ".gpkg": "GPKG",
        ".geojson": "GeoJSON",
        ".json": "GeoJSON",
        ".shp": "ESRI Shapefile",
        ".csv": "CSV",
        ".kml": "KML",
        ".xlsx": "XLSX",
    }
    driver = driver_map.get(ext)
    if not driver:
        return tool_error(f"Unsupported format '{ext}'. Formats: .gpkg, .geojson, .shp, .csv, .kml, .xlsx, .dxf",
                          "INVALID_ARGS")

    crs = QgsCoordinateReferenceSystem(args["crs"]) if args.get("crs") else layer.crs()



    if args.get("crs") and not crs.isValid():
        return tool_error(f"Invalid CRS: {args.get('crs')}", "INVALID_ARGS")

    geometry_written = None
    if driver == "CSV" and layer.isSpatial() and not args.get("geometryless"):
        csv_geometry = _csv_geometry(layer)
        if isinstance(csv_geometry, dict):
            return csv_geometry
        csv_option, columns = csv_geometry
        geometry_written = {"columns": columns, "crs": crs.authid() or crs.description()}

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)


    edited = _unsaved_edits_at(path, () if driver == "GPKG" else (layer.id(),))
    if edited:
        return edited

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    options.fileEncoding = "UTF-8"
    options.onlySelectedFeatures = bool(args.get("selected_only", False))





    options.layerName = str(args.get("layer_name_in_file") or layer.name())


    options.saveMetadata = True
    options.layerMetadata = layer.metadata()
    if any(_holds_json(field) for field in layer.fields()):
        options.fieldValueConverter = _json_as_text()
    shapefile_mapping = None
    if driver == "ESRI Shapefile":
        safe_names, shapefile_mapping = _shapefile_field_names(layer)
        options.attributesExportNames = safe_names
        options.fieldNameSource = enum_member(QgsVectorFileWriter, "FieldNameSource", "Original")






    replaced_layer_in_place = False
    stage_from = None




    staging = staging_path(path)
    expected = ()
    if driver == "GPKG":





        field_names = {field.name().casefold() for field in layer.fields()}
        if "fid" in field_names:
            primary_key = "_export_fid"
            suffix = 2
            while primary_key.casefold() in field_names:
                primary_key = f"_export_fid_{suffix}"
                suffix += 1
            options.layerOptions = [f"FID={primary_key}"]
        try:
            expected = gpkg_revision(path)
        except OSError as exc:
            return _staging_failure(path, exc)
        if expected:







            import sqlite3

            from ..core.snapshot import INLINE_BACKUP_BYTES
            from ..core.snapshot_files import _backup_size, _sqlite_copy

            try:
                if _backup_size(path) > INLINE_BACKUP_BYTES:
                    stage_from = path
                else:
                    _sqlite_copy(path, staging)
            except (OSError, sqlite3.Error) as exc:
                discard_staged_write(staging)
                return _staging_failure(path, exc)
            options.actionOnExistingFile = enum_member(
                QgsVectorFileWriter, "ActionOnExistingFile", "CreateOrOverwriteLayer")
            replaced_layer_in_place = True
    if geometry_written:
        options.layerOptions = [csv_option]
    if driver == "CSV" and IS_WINDOWS:



        options.layerOptions = list(options.layerOptions or []) + ["WRITE_BOM=YES"]
    if args.get("geometryless"):
        options.overrideGeometryType = enum_member(QgsWkbTypes, "Type", "NoGeometry")
    if layer.isSpatial() and crs != layer.crs():
        options.ct = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())

    remote = not options.onlySelectedFeatures and is_remote_vector(layer)
    if options.onlySelectedFeatures:
        count = layer.selectedFeatureCount()
    elif remote:




        count = feature_count_of(layer)
    else:
        count = layer.featureCount()




    if remote or stage_from or count > limits.current("SYNC_FEATURE_LOOP_MAX"):
        started = _export_in_background(layer, path, staging, driver, options, count,
                                        expected=expected,
                                        extra={"geometry_written": geometry_written} if geometry_written else None,
                                        stage_from=stage_from)
        if started is not None:
            return started
    if stage_from:

        import sqlite3

        from ..core.snapshot_files import _sqlite_copy

        try:
            _sqlite_copy(stage_from, staging)
        except (OSError, sqlite3.Error) as exc:
            discard_staged_write(staging)
            return _staging_failure(path, exc)

    error_code, error_msg, *_ = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, staging, QgsProject.instance().transformContext(), options
    )

    if error_code != enum_member(QgsVectorFileWriter, "WriterError", "NoError"):
        discard_staged_write(staging)
        return _export_failure(path, error_msg)

    publish_failure, facts = _publish_export(layer, staging, path, driver, expected)
    if publish_failure:
        discard_staged_write(staging)
        return publish_failure

    if shapefile_mapping:

        expected_names = safe_names
        written = QgsVectorLayer(path, "shapefile export verification", "ogr")
        actual_names = written.fields().names() if written.isValid() else []
        if actual_names != expected_names:
            return tool_error(f"The shapefile was written, but its field names were not preserved: expected "
                              f"{expected_names!r}, got {actual_names!r}. The export is not reported as successful.")

    out = {"exported": path, "format": driver, "feature_count": count, "selected_only": options.onlySelectedFeatures}
    if geometry_written:
        out["geometry_written"] = geometry_written
    if shapefile_mapping and any(old != new for old, new in shapefile_mapping.items()):
        out["field_name_mapping"] = shapefile_mapping
        out["warning"] = ("The export used the explicit mapping in field_name_mapping; the source layer was "
                          "not changed.")
        out.update(coded_fact(hint="shapefile_field_names_mapped", max_chars=SHAPEFILE_FIELD_NAME_MAX))
    if driver == "GPKG":
        out["layer_name_in_file"] = options.layerName
        out.update(_style_into_export(layer, path, driver, options.layerName))
        if replaced_layer_in_place:
            out["kept_other_tables"] = True
    out.update(facts)
    return out




def _add_field_off_main(args: dict) -> bool:







    if not isinstance(args, dict) or not args.get("expression") or args.get("measurement_mode", "ground") != "ground":
        return False
    layer = resolve_layer(str(args.get("layer_name") or ""))
    if not isinstance(layer, QgsVectorLayer) or layer.isEditable():
        return False
    total = feature_count_of(layer)
    return total is not None and total > limits.current("SYNC_FEATURE_LOOP_MAX")


def _add_field_in_slices(args: dict) -> dict:

    from .harvest_analysis import _field_calculator

    result = _field_calculator({"layer_name": args["layer_name"], "field_name": args.get("field_name"),
                                "expression": args["expression"],
                                "field_type": str(args.get("field_type") or "string").strip().lower()})
    if isinstance(result, dict) and result.get("_error") is None:
        note = (f"The layer has over {limits.current('SYNC_FEATURE_LOOP_MAX'):,} features, so the field "
                "was filled in slices, as field_calculator fills it.")
        result["_note"] = f"{result['_note']} {note}" if result.get("_note") else note
    return result


def _add_field(args: dict) -> dict:
    if not on_main_thread():
        return _add_field_in_slices(args)
    from qgis.core import (
        QgsExpression,
        QgsExpressionContext,
        QgsExpressionContextUtils,
        QgsFeatureRequest,
        QgsField,
    )

    layer, error = require_vector(args["layer_name"])
    if error:
        return error


    field_name = str(args.get("field_name") or "").strip()
    if not field_name:
        return tool_error("Field names cannot be empty.", "INVALID_ARGS", hint="field_name_empty")
    kind = str(args.get("field_type") or "string").strip().lower()
    expression_str = args.get("expression")




    qtype = FIELD_TYPES.get(kind)
    if qtype is None:
        return tool_error(f"field_type {args.get('field_type')!r} is not a field kind this tool builds.",
                          "INVALID_ARGS", hint="field_type_unknown", kinds=sorted(FIELD_TYPES))



    measurement_mode = args.get("measurement_mode", "ground")
    if not isinstance(measurement_mode, str) or measurement_mode not in {"ground", "planar_project"}:
        return tool_error("measurement_mode must be ground or planar_project", "INVALID_ARGS")
    expr = None
    measured_on = ""
    planar_transform = None
    planar_crs = None
    if expression_str:
        expr = QgsExpression(expression_str)





        if ground.MEASURE_FUNCTIONS.intersection(expr.referencedFunctions()):
            if measurement_mode == "ground":
                measured_on = ground.measure_on_ellipsoid(expr, layer)
            else:
                from qgis.core import QgsDistanceArea, QgsUnitTypes

                project = QgsProject.instance()
                planar_crs = project.crs()
                if not planar_crs.isValid() or not layer.crs().isValid():
                    return tool_error("Planar measurement requires valid layer and project CRS", "INVALID_ARGS")
                planar_transform = QgsCoordinateTransform(layer.crs(), planar_crs, project)
                calculator = QgsDistanceArea()
                calculator.setSourceCrs(planar_crs, project.transformContext())
                calculator.setEllipsoid("NONE")
                expr.setGeomCalculator(calculator)
                expr.setDistanceUnits(planar_crs.mapUnits())
                expr.setAreaUnits(QgsUnitTypes.distanceToAreaUnit(planar_crs.mapUnits()))
        if expr.hasParserError():
            return tool_error(f"Invalid expression: {expr.parserErrorString()}", "INVALID_ARGS")








        ceiling = limits.current("SYNC_FEATURE_LOOP_MAX")
        total = feature_count_of(layer)
        if total is None or total > ceiling:
            has = (f"has more than {ceiling} features" if total is not None
                   else "gives its feature count only over the network")
            return tool_error(
                f"Layer '{layer.name()}' {has}; "
                "populating a new field with an expression would freeze QGIS.",
                code="INVALID_ARGS", hint="field_expression_loop_ceiling",
            )



    if layer.fields().indexOf(field_name) < 0:
        too_long = vector_write.shapefile_field_name_error(layer, field_name)
        if too_long:
            return too_long

    if layer.isEditCommandActive():
        return tool_error(
            f"Layer {layer.name()!r} has an active QGIS edit command.",
            code="INVALID_ARGS", hint="edit_command_active",
        )







    started_here, cannot_edit = vector_write.open_edit(layer, "add fields")
    if cannot_edit:
        return cannot_edit
    was_editing = not started_here




    finished_command = False
    layer.beginEditCommand(f"Add field {field_name}")
    try:
        type_plan: dict = {}
        existing_index = layer.fields().indexOf(field_name)
        reused = existing_index >= 0
        existing_kind = ""
        if reused:



            existing_field = layer.fields().at(existing_index)
            existing_kind = _field_kind_name(existing_field)


            try:
                same_type = existing_field.type() == qtype
            except Exception:  # noqa: BLE001
                same_type = True
            if existing_kind and not same_type:
                return tool_error(
                    f"Layer {layer.name()!r} already has a field named {field_name!r}, and it is "
                    f"{existing_kind}, not {kind}.", "INVALID_ARGS",
                    hint="field_name_taken_other_type", existing_type=existing_kind,
                )
        else:




            type_plan = vector_write.plan_field_type(layer, qtype)
            if type_plan.get("type_name"):
                new_field = QgsField(field_name, type_plan["type"], type_plan["type_name"],
                                     type_plan["length"], type_plan["precision"])
            else:
                new_field = QgsField(field_name, type_plan.get("type", qtype))
            with tables_closed(layer):
                layer.addAttribute(new_field)
                layer.updateFields()



        idx = layer.fields().indexOf(field_name)
        if idx < 0:
            return tool_error(
                f"The provider refused to add field {field_name!r} to {layer.name()!r}.",
                code="EXECUTION_FAILED", hint="field_refused",
            )

        populated_features = 0
        if expr is not None:
            context = QgsExpressionContext()
            context.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
            expr.prepare(context)





            columns = list(expr.referencedColumns())
            request = QgsFeatureRequest()
            if "*" not in columns:
                request.setSubsetOfAttributes(columns + [field_name], layer.fields())
            if not (expr.needsGeometry() or planar_transform is not None):
                request.setFlags(request.flags() | enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
            from qgis.core import QgsCsException, QgsFeature, QgsGeometry

            set_feature = context.setFeature
            evaluate = expr.evaluate
            has_eval_error = expr.hasEvalError
            change_attr = layer.changeAttributeValue
            qgis_null = vector_write._QGIS_NULL
            read_old = vector_write.old_value
            for feat in layer.getFeatures(request):
                evaluated_feature = feat
                if planar_transform is not None and feat.hasGeometry():
                    geometry = QgsGeometry(feat.geometry())
                    try:
                        geometry.transform(planar_transform)
                    except QgsCsException as exc:
                        return tool_error(f"Planar geometry transformation failed: {exc}", "INVALID_ARGS")
                    evaluated_feature = QgsFeature(feat)
                    evaluated_feature.setGeometry(geometry)
                set_feature(evaluated_feature)
                value = evaluate(context)
                if has_eval_error():
                    return tool_error(f"Expression evaluation error: {expr.evalErrorString()}", "INVALID_ARGS")
                old = read_old(feat, idx) if reused else qgis_null
                if not change_attr(feat.id(), idx, value, old):
                    return tool_error(
                        f"QGIS refused the calculated value for feature {feat.id()} in {field_name!r}.",
                        code="EXECUTION_FAILED",
                    )
                populated_features += 1

        layer.endEditCommand()
        finished_command = True
    finally:
        if not finished_command:
            layer.destroyEditCommand()
            if started_here:
                vector_write.force_out_of_edit(layer)

    if not was_editing:
        if not layer.commitChanges():
            errors = layer.commitErrors()



            vector_write.force_out_of_edit(layer)
            return vector_write.field_commit_error(layer, errors)

    result = {
        "field_added": field_name,

        "type": existing_kind or kind,  # noqa: E501
        "reused": reused,


        "layer": layer.name(),
        "populated": bool(expression_str),
        "populated_features": populated_features,
        "committed": not was_editing,
    }
    if type_plan.get("note"):
        result["type_note"] = type_plan["note"]
    if type_plan.get("type_name"):
        result["provider_type"] = type_plan["type_name"]
    if was_editing:
        result.update(coded_fact(hint="field_in_open_edit_session"))

    if expr is not None and ground.MEASURE_FUNCTIONS.intersection(expr.referencedFunctions()):
        from qgis.core import QgsUnitTypes



        result["measure_units"] = {"area": QgsUnitTypes.toString(expr.areaUnits()),
                                   "length": QgsUnitTypes.toString(expr.distanceUnits())}
    if expr is not None:
        result.update(ground.planar_measurement(expr, layer))
    if planar_crs is not None:
        result["measurement_mode"] = "planar_project"
        result["measurement_crs"] = planar_crs.authid() or planar_crs.description()
        result["measure_note"] = (
            "Geometry measurements use the project CRS plane and its map units "
            "(squared for area), without ellipsoidal correction. Source geometries are unchanged."
        )
    if measured_on:
        result["measure_note"] = coded_fact(hint="measure_field_on_ellipsoid", crs=layer.crs().authid(),
                                            ellipsoid=measured_on, field=field_name, layer=layer.name())
    return result
