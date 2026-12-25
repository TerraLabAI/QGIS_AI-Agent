# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import errno
import html
import json
import os
import posixpath
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer, QgsWkbTypes

from ..core import (
    accounts,
    background,
    http_headers,
    limits,
    link_vault,
    links,
    net,
    read_clock,
    security,
    source_rules,
    tuning,
    vsi,
)
from ..core.background import MainThreadBusy, delete_here, run_on_main_thread, take
from ..core.crs_ref import crs_ref, ensure_osr_proj_paths, osr_wgs84
from ..core.host_platform import IS_WINDOWS, remove_tree
from ..core.output_paths import file_stem, safe_file_name
from ..core.policy import create_managed_temp_dir
from ..core.tool_registry import coded_fact, tool_error
from . import archive_io, crs_landing, ogc_inspect, volume_guard
from ._layers import error_summary
from .csv_loader import CSV_EXTENSIONS
from .data_common import (
    _CACHE_CATALOG_S,
    _DOWNLOAD_TOTAL_TIMEOUT,
    _INSPECT_TIMEOUT,
    _MAX_ARCHIVE_ENTRIES,
    _MAX_EXTRACTED_SIZE,
    _PORTAL_TIMEOUT,
    _SINGLE_LAYER_EXTENSIONS,
    _bbox_km2,
    _download_timeout,
    _http_fetch,
    _layer_from_geojson_str,
    _vector_uri_for,
    built_here,
    close_dataset,
    members_matching,
    ogr_opens,
    query_sublayers,
    worker_options,
)
from .data_portals import (
    _MAX_DISTRIBUTIONS,
    _build_direct_import_result,
    _downloads_as_vector,
    _inspect_json_payload,
    _inspect_xml_payload,
    _link_file_call,
    _page_distributions,
)
from .layer_io_tools import _ARCHIVE_LIST_MAX, _archive_names, is_archive_raster
from .missing_file import missing_file




RANGE_READABLE_EXTENSIONS = (".parquet", ".geoparquet", ".fgb", ".gpkg", ".pmtiles")
_VSICURL_TIMEOUT_S = 120




_WARN_REMOTE_BYTES = 200 * 1024 * 1024
_COUNT_CEILING = 200_000



_RANGE_PROBE_BYTES = 1024


_CACHE_PROBE_S = 300.0


def _remote_size(url: str) -> int:





    try:
        request = urllib.request.Request(url, headers={"Range": "bytes=0-0"})






        answer = net.fetch(request, timeout=15, max_bytes=_RANGE_PROBE_BYTES, total_timeout=20,
                           cache_ttl=_CACHE_PROBE_S)




        content_range = str(answer.headers.get("content-range") or "")
        total = content_range.rsplit("/", 1)[-1]
        if total.isdigit():
            return int(total)
        if content_range:


            return 0
        length = answer.headers.get("content-length")
        return int(length) if str(length).isdigit() else 0
    except net.FetchCancelled:
        raise
    except Exception:  # noqa: BLE001
        return 0


def _human_bytes(size: int) -> str:
    step = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if step < 1024 or unit == "TB":
            return f"{step:.0f} {unit}" if unit in ("B", "KB") else f"{step:.1f} {unit}"
        step /= 1024
    return f"{size} B"


def _tune_gdal_for_range_reads() -> None:








    vsi.apply_persistent()


def _range_readable(url: str) -> bool:
    path = urllib.parse.urlparse(url).path.lower()
    return path.endswith(RANGE_READABLE_EXTENSIONS)


class _NoSuchLayer(Exception):
    pass


def _given_srs(crs):

    from osgeo import osr

    if not crs:
        return None
    srs = osr.SpatialReference()
    try:
        if srs.SetFromUserInput(str(crs)) != 0:
            return None
    except RuntimeError:
        return None
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs







_EXTRACT_FEATURES_PER_S = 1_000


def _open_in_box(source: str, sublayer: str | None, bbox, given=None) -> tuple:






    from osgeo import ogr, osr

    west, south, east, north = bbox
    streamed = source.lower().startswith("/vsicurl/")
    refused = None if streamed else vsi.dataset_scope_refusal(source)
    if refused:
        raise OSError(refused)
    try:
        dataset = ogr.Open(source)
    except RuntimeError as exc:
        raise OSError(str(exc)) from exc
    if dataset is None:
        raise OSError("GDAL could not open it")
    if streamed:
        refused = vsi.streamed_driver_refusal(dataset.GetDriver().GetName(), source[len("/vsicurl/"):])
        if refused:
            dataset = None
            raise OSError(refused)
    layer = dataset.GetLayerByName(str(sublayer)) if sublayer else dataset.GetLayer(0)
    if layer is None:
        names = [dataset.GetLayer(i).GetName() for i in range(dataset.GetLayerCount())]
        dataset = None
        raise _NoSuchLayer(names)
    box = (west, south, east, north)
    declared = layer.GetSpatialRef()
    if declared is not None:
        declared = declared.Clone()
    layer_srs = declared or given
    if layer_srs is not None:
        wgs84 = osr_wgs84(osr)
        layer_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not layer_srs.IsSame(wgs84):
            try:
                transform = osr.CoordinateTransformation(wgs84, layer_srs)
                corners = [transform.TransformPoint(x, y)[:2] for x in (west, east) for y in (south, north)]
                box = (min(c[0] for c in corners), min(c[1] for c in corners),
                       max(c[0] for c in corners), max(c[1] for c in corners))
            except RuntimeError:
                pass
    layer.SetSpatialFilterRect(*box)
    return dataset, layer, declared, layer_srs


def _count_from_index(layer) -> int | None:



    try:
        return int(layer.GetFeatureCount(0))
    except Exception:  # noqa: BLE001
        return None


def _count_from_header(layer) -> int | None:



    box = layer.GetSpatialFilter()
    if box is None:
        return None
    box = box.Clone()
    try:
        layer.SetSpatialFilter(None)
        total = int(layer.GetFeatureCount(0))
        west, east, south, north = layer.GetExtent(force=0)
    except Exception:  # noqa: BLE001
        return None
    finally:
        layer.SetSpatialFilter(box)
    box_west, box_east, box_south, box_north = box.GetEnvelope()
    span = (east - west) * (north - south)
    if total <= 0 or span <= 0:
        return None
    overlap = (max(0.0, min(box_east, east) - max(box_west, west))
               * max(0.0, min(box_north, north) - max(box_south, south)))
    return int(total * overlap / span)


def _box_reads_whole_file(layer) -> bool:




    try:
        groups = layer.GetMetadataItem("NUM_ROW_GROUPS", "_PARQUET_")
        geo = layer.GetMetadataItem("geo", "_PARQUET_METADATA_")
    except Exception:  # noqa: BLE001
        return False
    if not geo:
        return False
    if str(groups or "").strip() == "1":
        return True
    try:
        meta = json.loads(geo)
        column = (meta.get("columns") or {}).get(meta.get("primary_column") or "geometry") or {}
    except (ValueError, AttributeError):
        return False
    return str(column.get("encoding") or "").upper() == "WKB" and not column.get("covering")



_COPY_COMMIT_EVERY = 20_000


def _copy_box(layer, layer_srs, path: str, clock, count: int | None) -> dict:











    from osgeo import gdal, ogr, osr

    copied = 0
    transaction = False
    target = out = out_defn = row = geometry = feature = None
    set_fid = set_from_map = set_from = get_geometry = create_feature = None
    try:
        ensure_osr_proj_paths(osr)
        wgs84 = osr_wgs84(osr)
        transform = None
        if layer_srs is not None and not layer_srs.IsSame(wgs84):
            transform = osr.CoordinateTransformation(layer_srs, wgs84)
            if transform is None:
                return {"failed": "could not prepare the transformation to WGS84", "copied": copied}
        target = ogr.GetDriverByName("GPKG").CreateDataSource(path)
        if target is None:
            return {"failed": f"GDAL could not create {os.path.basename(path)}"}
        source_defn = layer.GetLayerDefn()

        taken = {source_defn.GetFieldDefn(i).GetName().lower() for i in range(source_defn.GetFieldCount())}

        def reserve(name):
            while name.lower() in taken:
                name += "_"
            taken.add(name.lower())
            return name

        geometry_name = reserve(layer.GetGeometryColumn() or "geom")
        fid_name = reserve("fid")
        out = target.CreateLayer(layer.GetName() or "extract", wgs84, layer.GetGeomType(),
                                 ["SPATIAL_INDEX=YES", f"GEOMETRY_NAME={geometry_name}", f"FID={fid_name}"])
        if out is None:
            return {"failed": gdal.GetLastErrorMsg() or "could not create the extract layer", "copied": copied}
        for index in range(source_defn.GetFieldCount()):
            if out.CreateField(source_defn.GetFieldDefn(index)):
                return {"failed": gdal.GetLastErrorMsg() or "could not create an extract field", "copied": copied}
        out_defn = out.GetLayerDefn()
        field_map = [out_defn.GetFieldIndex(source_defn.GetFieldDefn(i).GetName())
                     for i in range(source_defn.GetFieldCount())]
        if -1 in field_map:
            return {"failed": "a source field is missing from the extract", "copied": copied}



        if out.GetFeatureCount() != 0:
            return {"failed": gdal.GetLastErrorMsg() or "could not prepare the extract table", "copied": copied}
        if out.StartTransaction():
            return {"failed": gdal.GetLastErrorMsg() or "could not start the extract", "copied": copied}
        transaction = True
        layer.ResetReading()



        gdal.ErrorReset()
        next_feature = layer.GetNextFeature
        create_feature = out.CreateFeature
        row = ogr.Feature(out_defn)
        set_fid = row.SetFID
        set_from_map = getattr(row, "SetFromWithMap", None)
        set_from = row.SetFrom
        get_geometry = row.GetGeometryRef
        is_cancelled = net.is_cancelled
        clock_over = clock.over
        while True:
            if (copied & 63) == 0:
                if is_cancelled():
                    return {"cancelled": True, "copied": copied}
                if clock_over(copied / count if count else None):
                    return {"late": True, "copied": copied}
            feature = next_feature()
            if feature is None:
                if gdal.GetLastErrorType() >= gdal.CE_Failure:
                    return {"failed": gdal.GetLastErrorMsg() or "the read of the box stopped", "copied": copied}
                break
            if set_fid(-1):
                return {"failed": "could not reset the feature id", "copied": copied}
            status = set_from_map(feature, 1, field_map) if set_from_map is not None else set_from(feature, 1)
            if status:
                return {"failed": gdal.GetLastErrorMsg() or "could not copy the feature", "copied": copied}
            if transform is not None:
                geometry = get_geometry()
                if geometry is not None and geometry.Transform(transform):
                    return {"failed": gdal.GetLastErrorMsg() or "could not reproject the feature", "copied": copied}
                geometry = None
            if create_feature(row) != 0:
                return {"failed": gdal.GetLastErrorMsg() or "a feature could not be written", "copied": copied}
            copied += 1
            if copied % _COPY_COMMIT_EVERY == 0:
                if out.CommitTransaction():
                    return {"failed": gdal.GetLastErrorMsg() or "could not save the extract", "copied": copied}
                transaction = False
                if out.StartTransaction():
                    return {"failed": gdal.GetLastErrorMsg() or "could not resume the extract", "copied": copied}
                transaction = True
        if out.CommitTransaction():
            return {"failed": gdal.GetLastErrorMsg() or "could not save the extract", "copied": copied}
        transaction = False
        return {"copied": copied, "layer_in_file": out.GetName()}
    except RuntimeError as exc:
        return {"failed": str(exc), "copied": copied}
    finally:


        set_fid = set_from_map = set_from = get_geometry = create_feature = None
        geometry = feature = row = out_defn = None
        if transaction:
            try:
                if out.RollbackTransaction():
                    raise RuntimeError(gdal.GetLastErrorMsg() or "OGR rollback returned an error")
            except RuntimeError as exc:
                from ..core.logger import log_warning

                log_warning(f"Discarding an unfinished extract after rollback failed: {exc}")
        out = None
        if target is not None:
            close_dataset(target)


def _whole_file_to_disk(url: str, file_name: str, clock) -> dict:




    folder = create_managed_temp_dir("download")
    path = os.path.join(folder, safe_file_name(file_name, "download") or "download.parquet")
    streamed = _stream_to_disk(url, path, max(10.0, clock.left()))
    if isinstance(streamed, dict):
        remove_tree(folder)
        if accounts.MARK in streamed:
            return streamed
        streamed["_error"] = (f"{file_name} cannot be read in part: any box of it reads the whole file "
                              f"(one row group, or no bbox covering), so it is downloaded whole. "
                              f"{streamed['_error']}")
        return streamed
    return {"path": path, "folder": folder}


def _extract_remote_vector(source: str, url: str, name: str, sublayer: str | None, bbox: list,
                           args: dict | None = None, clock: read_clock.ReadClock | None = None) -> dict:



















    from osgeo import gdal

    gdal.UseExceptions()
    clock = clock or read_clock.ReadClock()
    file_name = posixpath.basename(urllib.parse.urlparse(url).path)



    given_crs = (args or {}).get("crs")
    given = _given_srs(given_crs)
    downloaded = None
    try:
        dataset, layer, declared, layer_srs = _open_in_box(source, sublayer, bbox, given)
        if _box_reads_whole_file(layer):
            dataset = layer = None
            downloaded = _whole_file_to_disk(url, file_name, clock)
            if "_error" in downloaded:
                return downloaded
            dataset, layer, declared, layer_srs = _open_in_box(downloaded["path"], sublayer, bbox, given)
    except _NoSuchLayer as exc:
        _drop_download(downloaded)
        layers = list(exc.args[0])
        return tool_error(f"{file_name} holds no layer named {sublayer!r}; its layers: {', '.join(layers)}.",
                          "INVALID_ARGS", hint="layer_not_in_file", layers=layers)
    except OSError as exc:
        _drop_download(downloaded)


        try:
            net.fetch(urllib.request.Request(url, headers={"Range": "bytes=0-0"}), timeout=15,
                      max_bytes=_RANGE_PROBE_BYTES, total_timeout=20)
        except net.FetchCancelled:
            raise
        except Exception as refusal:  # noqa: BLE001
            refused = http_refusal(url, refusal)
            if refused:
                return refused
        return tool_error(f"GDAL could not open {file_name} over HTTP: {exc}", "EXECUTION_FAILED",
                          hint="gdal_open_failed")
    try:
        return _cut_box(layer, declared, layer_srs, url, file_name, name, bbox, args, clock)
    finally:
        layer = None
        dataset = None  # noqa: F841
        _drop_download(downloaded)


def _drop_download(downloaded: dict | None) -> None:
    if downloaded and downloaded.get("folder"):
        remove_tree(downloaded["folder"])


def _cut_box(layer, declared, layer_srs, url: str, file_name: str, name: str, bbox: list, args, clock) -> dict:

    west, south, east, north = bbox
    given_crs = (args or {}).get("crs")
    if layer_srs is None:
        return tool_error(f"The extract from {url} failed: {file_name} declares no coordinate system, so the box "
                          "cannot be placed on it; crs names the one its coordinates are in.", "EXECUTION_FAILED",
                          hint="extract_failed")
    count = _count_from_index(layer)
    if count is None:
        area = _bbox_km2(south, west, north, east)
        ceiling = limits.current("MAX_FETCH_KM2")
        if area > ceiling and not volume_guard.lifted(args or {}):
            return tool_error(f"The box is {area:,.0f} km2 and {file_name} "
                              f"could not say how many features it holds, so the {ceiling:,.0f} km2 limit for one "
                              "extract applies.",
                              limits.CEILING_CODE, hint="extract_box_over_ceiling", ceiling=ceiling)
    elif count == 0:
        return _empty_box(file_name)
    elif not volume_guard.lifted(args or {}):




        fits = int(clock.left() * tuning.threshold("extract_features_per_s", _EXTRACT_FEATURES_PER_S, 200, 20_000))
        guessed = count < 0
        if guessed:
            count = _count_from_header(layer) or -1
        if count > fits:
            return _over_clock(file_name, bbox, count, fits, f"the {clock.left():.0f} s this call has left copies "
                                                             f"about {fits:,}", about=guessed)
        if guessed:
            count = -1
    known = count if count and count > 0 else None
    directory = create_managed_temp_dir("extract")
    path = os.path.join(directory, f"{file_stem(name, 'extract')}.gpkg")
    copied = _copy_box(layer, layer_srs, path, clock, known)
    done = copied.get("copied", 0)
    if not any(key in copied for key in ("late", "cancelled", "failed")) and done:
        out = {"path": path, "feature_count": done, "layer_in_file": copied.get("layer_in_file")}
        crs_note = _extract_crs_note(declared, file_name, given_crs)
        if crs_note:
            out["crs_note"] = crs_note
        return out
    remove_tree(directory)
    if copied.get("cancelled"):
        return tool_error("The run was stopped.", "CANCELLED")
    if copied.get("failed"):
        return tool_error(f"The extract from {url} failed: {copied['failed']}", "EXECUTION_FAILED",
                          hint="extract_failed")
    if not copied.get("late"):
        return _empty_box(file_name)
    spent = clock.spent()
    rate = done / spent if spent > 0 else 0.0
    fits = int(rate * clock.allowed)
    if known:
        return _over_clock(file_name, bbox, known, fits,
                           f"in {spent:.0f} s this connection copied {done:,} of them ({rate:,.0f} a second): "
                           f"the {clock.allowed:.0f} s one call has copies about {fits:,}")
    return tool_error(f"In {spent:.0f} s, {done:,} features of {file_name} inside the box arrived "
                      f"({rate:,.0f} a second) and the box was not finished, so nothing was loaded: it holds more "
                      f"than this connection copies in the {clock.allowed:.0f} s one call has.",
                      limits.CEILING_CODE, hint="extract_late", features_copied=done, seconds=round(spent),
                      features_per_s=round(rate))


def _empty_box(file_name: str) -> dict:

    return {"loaded": False, "feature_count": 0, "note": f"{file_name} holds no feature in this box."}


def _over_clock(file_name: str, bbox: list, count: int, fits: int, pace: str, about: bool = False) -> dict:


    west, south, east, north = bbox
    area = _bbox_km2(south, west, north, east)


    smaller = limits.shrink_bbox((south, west, north, east), area * fits / count) if fits > 0 and not about \
        else None
    out = tool_error(f"The box holds {'about ' if about else ''}{count:,} features of {file_name}; {pace}. "
                     + ("Spread unevenly it holds more where the data is dense: a town or a district loads. "
                        if about else "") + "Nothing was loaded.",
                     limits.CEILING_CODE, feature_count=count,
                     **volume_guard.coded(hint="feature_ceiling", variant="cap"))
    if smaller:
        out["bbox_that_fits"] = [smaller[1], smaller[0], smaller[3], smaller[2]]
        out["variant"] = "cap_box"
    return out


def _extract_crs_note(declared, file_name: str, given_crs) -> str:

    given = _given_srs(given_crs)
    if given is None:
        return ""
    if declared is None:
        return f"{file_name} declares no CRS; it was read as {given_crs}, the crs of this call."
    if declared.IsSame(given):
        return ""
    code = declared.GetAuthorityCode(None)
    declared_name = (f"{declared.GetAuthorityName(None)}:{code}" if code else (declared.GetName() or "its own CRS"))
    return f"{file_name} declares {declared_name}, which was kept; the crs of this call, {given_crs}, was not applied."



def _add_vector_over_range_requests(url: str, layer_name: str | None, sublayer: str | None = None,
                                    bbox=None, args: dict | None = None) -> dict:











    clock = read_clock.ReadClock()


    net.check_url(url)
    refused = vsi.remote_dataset_refusal(url)
    if refused:
        return tool_error(f"This file is not opened: {refused}.", "PERMISSION_DENIED",
                          hint="asset_address_refused")
    _tune_gdal_for_range_reads()
    name = layer_name or os.path.splitext(posixpath.basename(urllib.parse.urlparse(url).path))[0] or "layer"
    size = _remote_size(url)
    source = f"/vsicurl/{url}"
    if sublayer:



        if "|" in str(sublayer):
            return tool_error(f"'{sublayer}' is not a layer name: the | character separates provider options.",
                              "INVALID_ARGS", hint="layer_name_has_pipe")
        source = f"{source}|layername={sublayer}"

    if bbox:
        cut = _extract_remote_vector(source.split("|", 1)[0], url, name, sublayer, bbox, args, clock)
        if "_error" in cut or "path" not in cut:
            return cut
        local = cut["path"]
        if cut.get("layer_in_file"):
            local = f"{local}|layername={cut['layer_in_file']}"

        built_local = built_here(lambda: QgsVectorLayer(local, name, "ogr", worker_options()))

        def _create_local():
            layer = take(built_local)
            if layer is None:
                layer = QgsVectorLayer(local, name, "ogr")
            if not layer.isValid():
                return tool_error(f"QGIS could not read the extract cut from {url}.", "EXECUTION_FAILED",
                                  hint="extract_unreadable")
            QgsProject.instance().addMapLayer(layer)
            return {
                "layer_name": layer.name(),
                "layer_id": layer.id(),
                "url": url,
                "provider": "ogr, local extract",
                "crs": crs_ref(layer.crs()),
                "fields": [f.name() for f in layer.fields()],
                "feature_count": cut["feature_count"],
                "extract_bbox": list(bbox),
                "_note": ("The box was cut out of the remote file through its spatial index and written "
                          "locally, so this layer holds only the area asked for and every read of it is "
                          "local. The whole file was not downloaded."),
                **({"crs_note": cut["crs_note"]} if cut.get("crs_note") else {}),
            }

        return run_on_main_thread(_create_local, timeout=_VSICURL_TIMEOUT_S)



    facts: dict = {}

    def _make():
        layer = QgsVectorLayer(source, name, "ogr", worker_options())
        if layer.isValid():
            if not sublayer:
                facts["others"] = _sublayers_of(layer)
            if size and size < _WARN_REMOTE_BYTES:
                facts["count"] = layer.featureCount()
                if facts["count"] == 0 and len(facts.get("others") or ()) > 1:
                    facts["table"], _names = _table_to_open(source)
                    if facts["table"]:
                        delete_here(layer)
                        layer = QgsVectorLayer(f"{source}|layername={facts['table']}", name, "ogr", worker_options())
                        facts["count"] = layer.featureCount()
        return layer

    built = built_here(_make)

    def _create():
        layer = take(built)
        if layer is None:
            table = f"|layername={facts['table']}" if facts.get("table") else ""
            layer = QgsVectorLayer(f"{source}{table}", name, "ogr")
        if not layer.isValid():
            return tool_error(f"QGIS could not read {url} over HTTP range requests.", "INVALID_ARGS",
                              hint="range_requests_unsupported")
        refused = vsi.streamed_driver_refusal(layer.dataProvider().storageType(), url)
        if refused:
            delete_here(layer)
            return tool_error(f"This file is not opened: {refused}.", "PERMISSION_DENIED",
                              hint="asset_address_refused")
        given_crs = (args or {}).get("crs")
        if given_crs and not layer.crs().isValid():

            assumed = QgsCoordinateReferenceSystem(str(given_crs))
            if assumed.isValid():
                layer.setCrs(assumed)
        QgsProject.instance().addMapLayer(layer)
        out = {
            "layer_name": layer.name(),
            "layer_id": layer.id(),
            "url": url,
            "provider": "ogr over /vsicurl/",
            "crs": crs_ref(layer.crs()),
            "fields": [f.name() for f in layer.fields()],
            "_note": "Read in place over HTTP range requests: the whole file is not copied.",
            "read_note": coded_fact(hint="vsicurl_read_in_place"),
        }
        if size:
            out["size_bytes"] = size
            out["size"] = _human_bytes(size)
            if size >= _WARN_REMOTE_BYTES:






                out["large_note"] = coded_fact(hint="vsicurl_large_file", size=_human_bytes(size))
        if sublayer or facts.get("table"):
            out["layer"] = sublayer or facts["table"]
        if not sublayer:
            others = facts["others"] if "others" in facts else _sublayers_of(layer)
            if len(others) > 1:
                out["layers_available"] = others
                out["_note"] += f" This source holds {len(others)} layers."
                out["layers_note"] = coded_fact(hint="source_layers_pick", count=len(others))


        if size and size < _WARN_REMOTE_BYTES:
            count = facts["count"] if "count" in facts else layer.featureCount()
            if count is not None and 0 <= count <= _COUNT_CEILING:
                out["feature_count"] = int(count)
        return out

    return run_on_main_thread(_create, timeout=_VSICURL_TIMEOUT_S)


def _sublayers_of(layer) -> list:

    try:
        source = str(layer.source() or "").split("|", 1)[0]




        path = (urllib.parse.urlparse(source).path or source).lower()
        if path.endswith(_SINGLE_LAYER_EXTENSIONS):
            return []
        try:



            details = query_sublayers(source)
            names = [str(d.name()) for d in details]
        except Exception:  # noqa: BLE001

            names = [(str(entry).split("!!::!!") + ["", ""])[1]
                     for entry in (layer.dataProvider().subLayers() or [])]
        return [n for n in dict.fromkeys(names) if n][:20]
    except Exception:  # noqa: BLE001
        return []


def _archive_entries(root: str) -> list:

    names = []
    for folder, _dirs, files in os.walk(root):
        names.extend(os.path.join(folder, f) for f in files)
    return names


def _discard_download(tmp_dir: str, result: dict) -> dict:





    remove_tree(tmp_dir)
    return result


def _extension_of_download(path_name: str, headers, body: bytes) -> str:

    ext = os.path.splitext(path_name)[1].lower()
    if ext and ext not in source_rules.table("files", "endpoint_exts", []):
        return ext
    ext = os.path.splitext(_disposition_filename(headers.get("content-disposition") or ""))[1].lower()
    if ext:
        return ext
    content_type = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    typed = source_rules.table("files", "content_type_exts", {}).get(content_type)
    if typed:
        return typed
    if body[:4] == b"PK\x03\x04":
        return ".zip"
    if body[:15] == b"SQLite format 3":
        return ".gpkg"
    return ""


def _add_vector_from_url(args: dict) -> dict:
    link = expand_link(str(args["url"]))
    if link.get("error"):
        return link["error"]
    kind = link["kind"]
    if kind == "unreachable":
        return tool_error(link["note"], "INVALID_ARGS", hint="link_unreachable")
    if kind == "inline":
        return _add_inline_geojson(link, args.get("layer_name"))
    url = link["url"]
    if kind == "listing":
        data = _link_data_files(link)
        if len(data) != 1:
            return tool_error(f"{link['note']} It holds {len(data)} data files, so none was picked.",
                              "INVALID_ARGS", hint="link_listing_pick",
                              files=[{"name": f["name"], "url": f["url"]} for f in data[:15]]
                              or [{"name": f["name"], "url": f["url"]} for f in (link.get("files") or [])[:15]])
        if not _downloads_as_vector(data[0]):

            return tool_error(f"{link['note']} It is read with {data[0]['add']['tool']}, not downloaded.",
                              "INVALID_ARGS", hint="link_read_not_downloaded", call=data[0]["add"],
                              tool=data[0]["add"]["tool"])
        url = data[0]["url"]
    out = _download_vector_from_url(args, url, args.get("layer_name"), shared=bool(link.get("resolved_from")))
    if link.get("resolved_from") and isinstance(out, dict):
        out["resolved_from"] = link["resolved_from"]
    return out


_REMOTE_VECTOR_PREFIXES = ("http://", "https://", "/vsicurl/")


def _add_vector_source(args: dict) -> dict:

    path = args["path"]
    if path.startswith(_REMOTE_VECTOR_PREFIXES):
        name = args.get("name") or os.path.splitext(os.path.basename(path))[0]
        url = path.replace("/vsicurl/", "") if path.startswith("/vsicurl/") else path
        return _add_vector_from_url({"url": url, "layer_name": name, "crs": args.get("crs")})
    from .layer_io_tools import _add_vector_layer

    return _add_vector_layer(args)


def _add_inline_geojson(link: dict, layer_name) -> dict:

    text = link.get("inline") or ""
    try:
        json.loads(text)
    except ValueError:
        return tool_error("The link carries data inside it, and it is not valid GeoJSON.", "INVALID_ARGS",
                          hint="geojson_io_link_invalid")
    name = layer_name or "geojson.io"

    def _create():
        layer = _layer_from_geojson_str(text, name, "geojson")
        if not layer.isValid():
            return tool_error("QGIS could not read the GeoJSON the link carries.", "INVALID_ARGS")
        QgsProject.instance().addMapLayer(layer)
        return {"layer_name": layer.name(), "layer_id": layer.id(), "feature_count": layer.featureCount(),
                "resolved_from": link["resolved_from"]}

    return run_on_main_thread(_create, timeout=30)


def _disposition_filename(disposition: str) -> str:

    return posixpath.basename(http_headers.disposition_filename(disposition))


def _gunzip_download(filepath: str, cap: int = _MAX_EXTRACTED_SIZE):







    import gzip

    target = filepath[:-3]
    try:
        with gzip.open(filepath, "rb") as source, open(target, "xb") as sink:
            archive_io.copy_bounded(source, sink, cap)
    except net.FetchCancelled:
        return tool_error("The run was stopped while the download was being unpacked.", "CANCELLED")
    except archive_io.TooLarge:
        return tool_error(f"The gzipped file unpacks to more than {_human_bytes(cap)}.",
                          hint="gzip_too_large", limit=_human_bytes(cap))
    except (OSError, EOFError, zlib.error) as exc:

        return tool_error(f"The .gz download could not be unpacked: {exc}", "INVALID_ARGS", hint="gz_unpack_failed")
    return target


def _download_vector_from_url(args: dict, url: str, layer_name, shared: bool = False) -> dict:


    if _range_readable(url) and (args.get("bbox") or not link_vault.from_user_link(url)):
        ranged = _add_vector_over_range_requests(url, layer_name, args.get("layer"), args.get("bbox"), args=args)
        if not ranged.get("_error"):
            return ranged







        range_failure = (
            ranged.get("code") == "INVALID_ARGS"
            and "over HTTP range requests" in str(ranged.get("_error") or "")
        )
        if args.get("bbox") or not range_failure:
            return ranged



    return _download_to_disk(args, url, layer_name, shared)



_STREAM_DOWNLOAD_SHARE = 0.6


def _share_page(shared: bool, head: bytes) -> dict | None:
    if shared and head[:512].lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):


        return tool_error("The share link answered a web page, not the file: it is not shared with anyone "
                          "who has the link, or the link is incomplete.", "INVALID_ARGS",
                          hint="share_page_not_file")
    return None


def _stream_to_disk(url: str, path: str, total_timeout: float):



    asked = accounts.check(url, "Download this file")
    if asked:
        return asked
    try:
        req, _signed = accounts.signed(url)
        return net.fetch_to_file(req, path, timeout=_download_timeout(),
                                 max_bytes=limits.current("MAX_STREAM_BYTES"), total_timeout=total_timeout)
    except net.FetchTooLarge as e:
        return tool_error(f"The file was not loaded: {e.reason}", limits.CEILING_CODE, hint="download_too_large")
    except net.FetchDeadline as e:
        return tool_error(f"The download did not finish in time: {e}", hint="download_late")
    except net.FetchTooSlow as e:
        return tool_error(f"The download would not finish in time: {e}", hint="download_late")
    except net.FetchCancelled:
        return tool_error("The run was stopped.", "CANCELLED")
    except urllib.error.HTTPError as e:
        failure = http_refusal(url, e) or tool_error(f"Failed to download: {e}")
        return accounts.refused(url, e.code, failure, "file") if accounts.is_refusal(e.code, url) else failure
    except (urllib.error.URLError, OSError) as e:
        if getattr(e, "errno", None) == errno.ENOSPC:


            return tool_error(f"The file was not loaded: {net.disk_full_sentence(os.path.dirname(path))}",
                              limits.CEILING_CODE, hint="download_too_large")
        network = net.describe_failure(e)
        if network:
            return tool_error(f"The file was not loaded: {network}", "NETWORK_ERROR", hint="network_failed")
        return http_refusal(url, e) or tool_error(f"Failed to download: {net.failure_text(e)}")


def _download_to_disk(args: dict, url: str, layer_name, shared: bool) -> dict:

    tmp_dir = create_managed_temp_dir("download")
    body = os.path.join(tmp_dir, "download.bin")
    if background.hands_back_call():
        clock = limits.current("HANDED_BACK_DOWNLOAD_SECONDS")
    else:
        clock = min(_DOWNLOAD_TOTAL_TIMEOUT, limits.current("CALL_MAX_SECONDS_BACKGROUND") * _STREAM_DOWNLOAD_SHARE)
    streamed = _stream_to_disk(url, body, clock)
    if isinstance(streamed, dict):
        return _discard_download(tmp_dir, streamed)
    with open(streamed.path, "rb") as handle:
        head = handle.read(512)
    refused = _share_page(shared, head)
    if refused:
        return _discard_download(tmp_dir, refused)
    filename, ext = _download_name(url, streamed.headers, head)
    filepath = os.path.join(tmp_dir, filename)
    if not security.fits_path(filepath, len("-journal")):
        filepath = os.path.join(tmp_dir, f"download{ext}")
    from ..core.host_platform import retry_file_op
    retry_file_op(os.replace, streamed.path, filepath)
    out = _load_download(args, url, layer_name, tmp_dir, filepath, ext, limits.current("MAX_STREAM_BYTES"))
    if isinstance(out, dict) and not out.get("_error"):
        out["download_bytes"] = streamed.size
    return out


def _download_name(url: str, headers, head: bytes) -> tuple[str, str]:

    content_type = headers.get("content-type", "")
    parsed = urllib.parse.urlparse(url)






    filename = safe_file_name(urllib.parse.unquote(posixpath.basename(parsed.path)).replace("%", "_"), "download")


    named = _disposition_filename(headers.get("content-disposition") or "")
    if named and (not os.path.splitext(filename)[1]
                  or os.path.splitext(filename)[1].lower() in source_rules.table("files", "endpoint_exts", [])):
        filename = safe_file_name(urllib.parse.unquote(named).replace("%", "_"), "download")
    ext = _extension_of_download(filename, headers, head)
    if ext and not filename.lower().endswith(ext):
        filename += ext
    if not ext and "json" in content_type:
        ext = ".geojson"
        filename += ext
    return filename, ext


def _unpacked_cloud_or_archives(tmp_dir: str, url: str, files: list, layer_name):







    from .layer_io_tools import _add_point_cloud_layer, point_cloud_provider

    clouds = [f for f in files if point_cloud_provider(f)]
    if len(clouds) == 1:
        loaded = run_on_main_thread(lambda: _add_point_cloud_layer({"path": clouds[0], "name": layer_name}),
                                    timeout=120)
        if isinstance(loaded, dict) and loaded.get("_error") is not None:
            return _discard_download(tmp_dir, loaded)
        if isinstance(loaded, dict):
            loaded["url"] = url
        return loaded
    inner = clouds or [f for f in files if f.lower().endswith(".zip")]
    if not inner:
        return None
    word = "point clouds" if clouds else "archives"
    return {"url": url, "layers": _archive_names(inner, tmp_dir), "local_paths": inner[:_ARCHIVE_LIST_MAX],
            "folder": tmp_dir,
            "_note": f"The archive holds {len(inner)} {word}, none added yet; each loads from its local path."}


def _service_exception(filepath: str) -> str:





    try:
        if os.path.getsize(filepath) > _REASON_BYTES * 16:
            return ""
        with open(filepath, "rb") as handle:
            body = handle.read(_REASON_BYTES * 16)
    except OSError:
        return ""
    if not body.lstrip().startswith(b"<") or not re.search(rb"<(?:\w+:)?(?:Service)?ExceptionReport\b", body[:2048]):
        return ""
    found = _OWS_EXCEPTION_RE.search(body)
    text = html.unescape(found.group(1).decode("utf-8", errors="replace")) if found else ""
    return " ".join(text.split())[:_REASON_CHARS] or "no reason given"


def _unpack_download(filepath: str, tmp_dir: str, cap: int) -> dict | None:

    try:
        with zipfile.ZipFile(filepath) as archive:
            members = archive.infolist()
            if len(members) > _MAX_ARCHIVE_ENTRIES:
                return tool_error(f"The archive holds {len(members)} entries, over the "
                                  f"{_MAX_ARCHIVE_ENTRIES} this tool unpacks in one call.",
                                  "INVALID_ARGS", hint="archive_too_many_entries", entries=len(members),
                                  max_entries=_MAX_ARCHIVE_ENTRIES)
            root = os.path.realpath(tmp_dir)
            for member in members:
                if net.is_cancelled():
                    raise net.FetchCancelled("The run was stopped.")
                target = os.path.realpath(os.path.join(root, member.filename))
                if target != root and not target.startswith(root + os.sep):
                    return tool_error(f"ZIP archive contains an unsafe path: {member.filename}")
            extracted = sum(member.file_size for member in members)
            if extracted > cap:
                raise archive_io.TooLarge
            archive_io.unpack(archive, members, tmp_dir, cap)
    except net.FetchCancelled:
        return tool_error("The run was stopped while the archive was being unpacked.", "CANCELLED")
    except archive_io.TooLarge:
        return tool_error(f"The archive unpacks to {_human_bytes(extracted)}, over the "
                          f"{_human_bytes(cap)} limit for one download.", hint="archive_too_big",
                          unpacked=_human_bytes(extracted), limit=_human_bytes(cap))
    return None


def _table_to_open(path: str, wanted: str = "") -> tuple[str, list]:






    from .layer_io_tools import container_layers, describe_sublayers

    names = [] if path.lower().endswith(".gpx") else [n for n in container_layers(path) or [] if "|" not in n]
    if len(names) < 2:
        return "", names
    named = next((n for n in names if n == wanted), "") or next((n for n in names if n.lower() == wanted.lower()), "")
    if named:
        return named, names
    counts = {row["name"]: row.get("feature_count") or 0 for row in describe_sublayers(path, names)}
    fullest = max(names, key=lambda n: counts.get(n, 0))
    return ("" if counts.get(names[0]) or not counts.get(fullest) else fullest), names


def _load_download(args: dict, url: str, layer_name, tmp_dir: str, filepath: str, ext: str,
                   extracted_cap: int) -> dict:

    refused = _service_exception(filepath)
    if refused:
        return _discard_download(tmp_dir, tool_error(
            f"The service answered with an exception report, not data: {refused}",
            "INVALID_ARGS", hint="service_exception", url=url))
    if ext == ".zip":
        try:
            problem = _unpack_download(filepath, tmp_dir, extracted_cap)
            if problem is not None:
                return _discard_download(tmp_dir, problem)


            from .layer_io_tools import (
                _add_vector_layer,
                archive_datasets,
                container_layers,
                gdb_folders,
                load_unpacked_raster,
            )



            files = sorted((f for f in _archive_entries(tmp_dir) if f != filepath),
                           key=lambda f: (f.count(os.sep), f.lower()))
            entries = [os.path.relpath(f, tmp_dir).replace(os.sep, "/") for f in files]

            def unpacked(name: str) -> str:
                return os.path.join(tmp_dir, *name.split("/"))



            vectors, tables = archive_datasets(entries, unpacked)
            readable = [unpacked(name) for name in vectors]
            gdbs = [unpacked(folder) for folder in gdb_folders(entries)]


            tables = [unpacked(name) for name in tables]
            wanted = str(args.get("layer") or "").strip()




            rasters = {name: unpacked(name) for name in entries if is_archive_raster(name)}



            if not readable and not gdbs and not (rasters and not wanted):
                readable, tables = tables, []

            candidates = {os.path.relpath(f, tmp_dir).replace(os.sep, "/"): f
                          for f in readable + gdbs + (tables if args.get("layer") else [])}
            named_raster = members_matching(list(rasters), wanted) if wanted and rasters else []
            if named_raster and not members_matching(list(candidates), wanted):
                return load_unpacked_raster(tmp_dir, url, [rasters[name] for name in named_raster], layer_name)
            if rasters and not readable and not gdbs and not wanted:
                return load_unpacked_raster(tmp_dir, url, list(rasters.values()), layer_name)
            if not readable and not gdbs and not rasters:
                loaded = _unpacked_cloud_or_archives(tmp_dir, url, files, layer_name)
                if loaded is not None:
                    return loaded
            if gdbs and not readable and len(gdbs) == 1:


                loaded = _add_vector_layer({"path": gdbs[0], "layer": wanted or None, "name": layer_name})
                if isinstance(loaded, dict) and loaded.get("_error") is not None:
                    return _discard_download(tmp_dir, loaded)
                if isinstance(loaded, dict) and loaded.get("layers") and not loaded.get("layer_id"):
                    loaded["url"] = url
                return loaded
            if wanted and candidates:



                picked = members_matching(list(candidates), wanted)
                only = next(iter(candidates.values()))
                if not picked and len(candidates) == 1 and container_layers(only) is not None:


                    return _add_vector_layer({"path": only, "layer": wanted, "name": layer_name,
                                              "crs": args.get("crs")})
                if not picked:
                    return _discard_download(tmp_dir, tool_error(
                        f"No vector file named {wanted!r} in the archive.", "INVALID_ARGS",
                        hint="archive_member_not_found", layers=list(candidates)[:_ARCHIVE_LIST_MAX]))
                if len(picked) > 1:


                    from .vector_merge import start_folder_merge

                    sources = [candidates[name] for name in picked]
                    merged_name = layer_name or os.path.splitext(os.path.basename(filepath))[0]
                    return run_on_main_thread(lambda: start_folder_merge(tmp_dir, sources, merged_name),
                                               timeout=30)
                if candidates[picked[0]] in gdbs:
                    gdb = candidates[picked[0]]
                    return _add_vector_layer({"path": gdb, "name": layer_name})
                readable = [candidates[picked[0]]]
            elif len(candidates) > 1:




                listed = list(candidates.values())
                return {
                    "url": url,
                    "layers": _archive_names(listed, tmp_dir),
                    "local_paths": listed[:_ARCHIVE_LIST_MAX],
                    "folder": tmp_dir,
                    "_note": f"The archive holds {len(listed)} vector sources, none added yet.",
                    "load_note": coded_fact(hint="archive_vectors_load", count=len(listed)),
                }
            if readable and len(container_layers(readable[0]) or []) > 1:


                loaded = _add_vector_layer({"path": readable[0], "layer": None, "name": layer_name})
                if isinstance(loaded, dict) and loaded.get("_error") is not None:
                    return _discard_download(tmp_dir, loaded)
                if isinstance(loaded, dict) and loaded.get("layers") and not loaded.get("layer_id"):
                    loaded["url"] = url
                return loaded
            if readable:
                filepath = readable[0]
            else:
                return _discard_download(tmp_dir, tool_error(
                    "The ZIP archive holds no file GDAL reads as vector data or a table.", "INVALID_ARGS",
                    hint="archive_no_vector", files=entries[:_ARCHIVE_LIST_MAX], file_count=len(entries)))
        except zipfile.BadZipFile:
            return _discard_download(tmp_dir, tool_error(
                f"{url} did not download a valid ZIP archive.", "INVALID_ARGS", hint="zip_invalid"))
        except (MainThreadBusy, InterruptedError):


            raise
        except (NotImplementedError, RuntimeError, OSError, EOFError, zlib.error) as exc:



            return _discard_download(tmp_dir, tool_error(
                "The ZIP archive could not be unpacked: "
                f"{'' if isinstance(exc, NotImplementedError) else type(exc).__name__ + ': '}{exc}", "INVALID_ARGS",
                hint="zip_unpack_failed"))

    if filepath.lower().endswith(".gz") and ext != ".zip":

        unpacked = _gunzip_download(filepath, extracted_cap)
        if isinstance(unpacked, dict):
            return _discard_download(tmp_dir, unpacked)
        filepath = unpacked


    refused = vsi.dataset_scope_refusal(filepath)
    if refused:
        return _discard_download(tmp_dir, tool_error(f"This file is not opened: {refused}.", "PERMISSION_DENIED",
                                                     hint="asset_address_refused"))
    if not layer_name:
        layer_name = os.path.splitext(os.path.basename(filepath))[0]

    final_layer_name = layer_name
    if filepath.lower().endswith((".dxf", ".dwg")):



        from .layer_io_tools import _add_cad_to_gpkg


        loaded = _add_cad_to_gpkg(filepath, layer_name, args.get("crs"))
        if isinstance(loaded, dict) and loaded.get("_error") is not None:
            return _discard_download(tmp_dir, loaded)
        return loaded
    if filepath.lower().endswith(CSV_EXTENSIONS):



        from .csv_loader import add_csv

        stem = layer_name or os.path.splitext(os.path.basename(filepath))[0]
        loaded = add_csv(filepath, stem, args.get("crs"), timeout=30)
        if isinstance(loaded, dict) and loaded.get("_error") is not None:
            return _discard_download(tmp_dir, loaded)
        return loaded
    try:
        final_filepath = _vector_uri_for(filepath)
    except InterruptedError:
        _discard_download(tmp_dir, {})
        raise
    table, tables_in_file = "", []
    if os.path.splitext(final_filepath)[1] == os.path.splitext(filepath)[1]:
        table, tables_in_file = _table_to_open(filepath, str(args.get("layer") or "").strip())
    if table:
        final_filepath = f"{final_filepath}|layername={table}"
    split = None
    if filepath.lower().endswith((".kml", ".kmz")):

        from .vector_merge import split_description, split_note

        try:
            split = split_description(filepath, table or None, final_layer_name)
        except InterruptedError:
            _discard_download(tmp_dir, {})
            raise
        if split is not None:
            final_filepath = split["uri"]

    def _open(options):
        layer = QgsVectorLayer(final_filepath, final_layer_name, "ogr", options)
        if layer.isValid() and final_filepath.lower().endswith(".gpx") and layer.featureCount() == 0:

            for sublayer in ("tracks", "routes", "track_points"):
                candidate = QgsVectorLayer(f"{final_filepath}|layername={sublayer}", final_layer_name, "ogr", options)
                if candidate.isValid() and candidate.featureCount() > 0:
                    delete_here(layer)
                    layer = candidate
                    break
                delete_here(candidate)
        return layer



    from .layer_io_tools import geometry_split, split_left_out_note

    more: list = []
    left_out = {"n": 0}

    def _open_split(options, on_worker: bool):
        with ogr_opens():
            return _opened_split(options, on_worker)

    def _opened_split(options, on_worker: bool):
        layer = _open(options)
        if not layer.isValid():
            return layer
        parts, left_out["n"] = geometry_split(layer.source())
        if not parts:
            return layer
        delete_here(layer)

        def label(word):
            return f"{final_layer_name} ({word})" if len(parts) > 1 else final_layer_name

        for uri, word in parts[1:]:
            name = label(word)
            handle = (built_here(lambda u=uri, n=name: QgsVectorLayer(u, n, "ogr", worker_options()))
                      if on_worker else None)
            more.append((handle, uri, name))
        return QgsVectorLayer(parts[0][0], label(parts[0][1]), "ogr", options)


    built = built_here(lambda: _open_split(worker_options(), True))

    def _create():
        layer = take(built)
        if layer is None:
            more.clear()
            layer = _open_split(QgsVectorLayer.LayerOptions(), False)
        siblings = []
        for handle, uri, label in more:
            sibling = take(handle) if handle is not None else None
            siblings.append(sibling if sibling is not None else QgsVectorLayer(uri, label, "ogr"))
        if not layer.isValid():
            return tool_error(f"QGIS could not open {os.path.basename(final_filepath)} as a vector layer: "
                              f"{error_summary(layer) or 'the format is unsupported or the file is empty'}.",
                              "INVALID_ARGS", hint="vector_open_failed")
        QgsProject.instance().addMapLayer(layer)
        added = [layer]
        for sibling in siblings:
            if sibling.isValid():
                QgsProject.instance().addMapLayer(sibling)
                added.append(sibling)
            else:
                delete_here(sibling)
        result = {
            "layer_name": layer.name(),
            "layer_id": layer.id(),
            "feature_count": layer.featureCount(),
            "geometry_type": (
                layer.geometryType().name
                if hasattr(layer.geometryType(), "name")
                else str(layer.geometryType())
            ),
            "crs": crs_ref(layer.crs()),
            "fields": [f.name() for f in layer.fields()],
        }
        if left_out["n"]:
            result["not_loaded"] = split_left_out_note(left_out["n"])
        if len(tables_in_file) > 1:
            result["layer"] = table or tables_in_file[0]
            result["layers_available"] = tables_in_file[:20]
        if split is not None:
            result.update({"description_fields": split["description_fields"], "_note": split_note(split)})
        if len(added) > 1:
            result["layers"] = [{"name": each.name(), "layer_id": each.id(),
                                 "geometry": QgsWkbTypes.geometryDisplayString(each.geometryType()),
                                 "feature_count": each.featureCount()} for each in added]
        if layer.featureCount() == 0:








            result["warning"] = "The layer loaded but holds no features."
            result["empty_note"] = coded_fact(hint="download_layer_empty")
        return result

    out = run_on_main_thread(_create, timeout=30)


    if isinstance(out, dict) and out.get("_error") is not None:
        return _discard_download(tmp_dir, out)
    return out


_LOCAL_VECTOR = {".geojson", ".json", ".gpkg", ".kml", ".kmz", ".shp", ".zip", ".gml", ".fgb", ".sqlite", ".parquet",
                 ".gdb"}
_LOCAL_RASTER = {".tif", ".tiff", ".geotiff", ".jp2", ".img", ".vrt", ".asc", ".nc", ".png", ".jpg"}


_FOLDER_DATA = (_LOCAL_VECTOR | _LOCAL_RASTER | {".csv", ".tsv", ".xlsx", ".xls", ".ods", ".las", ".laz",
                                                 ".vpc"}) - {".png", ".jpg"}
_FOLDER_SCANNED = 500
_FOLDER_SHOWN = 40
_FOLDER_OTHERS_SHOWN = 20


def _csv_crs_candidates(box) -> dict:




    if not box:
        return {}
    from qgis.core import QgsRectangle

    extent = QgsRectangle(*box)
    out = {"coordinate_range": {"x": [box[0], box[2]], "y": [box[1], box[3]]}}
    found = crs_landing.candidates(extent, crs_landing.anchors())
    if found:
        out["crs_candidates"] = found[:3]
        out["crs_sentence"] = f" Read against the project's layers, {crs_landing.sentence(found)}."
        out["crs_note"] = coded_fact(hint="csv_crs_read_against_layers", best=found[0]["crs"])
    return out


def _inspect_local_file(path: str) -> dict:

    ext = os.path.splitext(path)[1].lower()
    name = os.path.splitext(os.path.basename(path))[0] or "dataset"
    out = {"source_family": "local_file", "path": path, "format": ext.lstrip("."),
           "size_bytes": os.path.getsize(path)}
    if ext in CSV_EXTENSIONS:
        from .csv_loader import sniff
        try:
            info = sniff(path)
        except OSError as exc:
            return tool_error(f"Failed to read {path}: {exc}")
        out.update({
            "delimiter": info["delimiter"], "decimal_separator": info["decimal"],
            "columns": info["header"][:40], "rows_sampled": info["rows"],
            "x_column": info["lon"], "y_column": info["lat"], "wkt_column": info["wkt"],
        })
        if info.get("wkt_types"):
            out["wkt_geometry_types"] = info["wkt_types"]
        out["local_kind"] = "csv"
        out["name"] = name
        if info["lat"] and info["lon"] or info["wkt"]:
            out["message"] = "CSV with coordinates."
            out["load_note"] = coded_fact(hint="inspect_csv_points")
            if info.get("projected"):
                out["projected_coordinates"] = True
                out["projected_note"] = coded_fact(hint="csv_projected_crs")
                found = _csv_crs_candidates(info.get("box"))
                found.pop("crs_sentence", None)
                out.update(found)
        else:
            out["message"] = "No coordinate column."
            out["table_note"] = coded_fact(hint="csv_no_coordinates")
        return out
    identify = ext not in _LOCAL_RASTER and ext not in _ANSWERED_BELOW
    if ext in _LOCAL_VECTOR or (identify and _gdal_reads_vector(path)):
        return _local_vector_facts(path, name, out)
    if ext in _LOCAL_RASTER or (identify and _gdal_reads_raster(path)):
        out.update({"local_kind": "raster", "name": name, "message": "Raster file."})
        out.update(_raster_header(path))
        return out
    from .layer_io_tools import point_cloud_provider
    provider = point_cloud_provider(path)
    if provider:
        out.update({"local_kind": "pointcloud", "name": name,
                    "provider": provider,
                    "message": "Point cloud file.", "load_note": coded_fact(hint="point_cloud_file")})
        header = las_header(path) if ext in (".las", ".laz") else {}
        wkt, epsg = header.pop("crs_wkt", ""), header.pop("crs_epsg", 0)
        if wkt or epsg:
            crs = QgsCoordinateReferenceSystem.fromWkt(wkt) if wkt else QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
            header["crs"] = crs_ref(crs) if crs.isValid() else (f"EPSG:{epsg}" if epsg else "unreadable")
        elif header:
            header["crs"] = ""
        out.update(header)
        return out
    georeferenced = _geopdf(path) if ext == ".pdf" else None
    if georeferenced:
        out.update(georeferenced)
        out.update({"local_kind": "geopdf", "name": name,
                    "message": "Georeferenced PDF.", "load_note": coded_fact(hint="georeferenced_pdf_file")})
        return out
    if ext in {".txt", ".md", ".pdf", ".docx"}:
        out.update({"message": "Document file.", "load_note": coded_fact(hint="document_file")})
        return out
    if ext in {".qgs", ".qgz"}:
        out.update({"local_kind": "qgis_project",
                    "message": "QGIS project file.", "load_note": coded_fact(hint="qgis_project_file")})
        return out
    if ext in (".dxf", ".dwg"):




        if _gdal_reads_vector(path):

            _local_vector_facts(path, name, out)
            out.update({"message": "A CAD drawing.", "load_note": coded_fact(hint="cad_file")})
        else:
            out.update({"message": "A CAD drawing this GDAL cannot read.",
                        "load_note": coded_fact(hint="cad_unreadable_file")})
        return out
    out["message"] = "Unknown extension."
    out["load_note"] = coded_fact(hint="unknown_extension_file")
    return out


def _local_vector_facts(path: str, name: str, out: dict) -> dict:


    from .layer_io_tools import _sublayer_names, describe_sublayers

    out.update({"local_kind": "vector", "name": name, "message": "Vector file."})
    if os.path.splitext(path)[1].lower() in _PARSED_WHOLE and out["size_bytes"] > _PARSED_WHOLE_BYTES:

        out["layers_note"] = "not read before loading: the format has no header and the file is large"
        return out
    names = _sublayer_names(path)
    rows = describe_sublayers(path, names, schema=len(names) <= _SCHEMA_LAYERS) if names else []
    if os.path.splitext(path)[1].lower() == ".gpx":

        rows = [row for row in rows if row.get("feature_count")] or rows[:1]
        names = [row["name"] for row in rows]
    if rows:
        out["layers"] = rows
    if len(names) > 1:
        out["message"] = f"Holds {len(names)} layers."
        out["layers_note"] = coded_fact(hint="local_file_layers_pick", count=len(names))
    if os.path.splitext(path)[1].lower() in _RASTER_CONTAINERS and _gdal_reads_raster(path):

        header = _raster_header(path)
        if header and not rows:
            out.update(header)
            out.update({"local_kind": "raster", "name": name, "message": "Raster file."})
        elif header:
            out["raster"] = header
    return out


_RASTER_CONTAINERS = frozenset({".gpkg", ".mbtiles"})


_ANSWERED_BELOW = frozenset({".pdf", ".txt", ".md", ".docx", ".qgs", ".qgz", ".dxf", ".dwg", ".las", ".laz",
                             ".copc", ".ept", ".vpc"})
_PARSED_WHOLE = frozenset({".kml", ".kmz", ".gml", ".geojson", ".json", ".gpx"})
_PARSED_WHOLE_BYTES = 64 * 1024 * 1024

_SCHEMA_LAYERS = 10

_HEADER_BANDS = 8


def _gdal_reads_raster(path: str) -> bool:

    try:
        from osgeo import gdal

        return gdal.IdentifyDriverEx(path, gdal.OF_RASTER) is not None
    except Exception:  # noqa: BLE001
        return False


def _header_drivers(gdal) -> list:



    return [name for name in (gdal.GetDriver(i).ShortName for i in range(gdal.GetDriverCount())) if name != "JP2ECW"]


def _raster_header(path: str) -> dict:


    if vsi.dataset_scope_refusal(path):
        return {}
    try:
        from osgeo import gdal

        from .processing_paths import narrow_open_path

        dataset = gdal.OpenEx(narrow_open_path(path)[0], gdal.OF_RASTER | gdal.OF_READONLY,
                              allowed_drivers=_header_drivers(gdal))
    except Exception:  # noqa: BLE001
        return {}
    if dataset is None:
        return {}
    try:
        return _header_of(dataset)
    except Exception:  # noqa: BLE001
        return {}


_CF_STEPS = {"day": 86400.0, "hour": 3600.0, "minute": 60.0, "second": 1.0}


def cf_time(metadata: dict) -> list:



    import datetime

    out = []
    for dim in (metadata.get("NETCDF_DIM_EXTRA") or "").strip("{}").split(","):
        dim = dim.strip()
        raw = (metadata.get(f"NETCDF_DIM_{dim}_VALUES") or "").strip("{}")
        try:
            values = [float(v) for v in raw.split(",") if v.strip()]
        except ValueError:
            continue
        if not dim or not values:
            continue
        units = metadata.get(f"{dim}#units") or ""
        row = {"dimension": dim, "count": len(values), "units": units}
        step, _since, origin = units.partition(" since ")
        step = _CF_STEPS.get(step.strip().lower().rstrip("s"))
        calendar = (metadata.get(f"{dim}#calendar") or "standard").lower()
        if step and origin and calendar in ("standard", "gregorian", "proleptic_gregorian"):
            try:
                day, _sep, clock = origin.strip().replace("T", " ").partition(" ")
                stamp = [int(part) for part in day.split("-")[:3]]
                clock = (clock.split() or [""])[0].rstrip("Z")
                stamp += [int(float(part)) for part in clock.split(":")[:3] if part]
                start = datetime.datetime(*stamp)
                row["start"], row["end"] = [(start + datetime.timedelta(seconds=value * step)).isoformat()
                                            for value in (values[0], values[-1])]
            except (ValueError, OverflowError, TypeError):
                pass
        if "start" not in row:
            row["first"], row["last"] = values[0], values[-1]
        out.append(row)
    return out


def _header_of(dataset) -> dict:
    from osgeo import gdal

    out = {}
    variables = [value for key, value in sorted((dataset.GetMetadata("SUBDATASETS") or {}).items())
                 if key.endswith("_DESC")]
    if variables:
        out["variables"] = variables[:40]
    times = cf_time(dataset.GetMetadata() or {})
    if times:
        out["time"] = times
    if dataset.RasterCount:
        width, height = dataset.RasterXSize, dataset.RasterYSize
        out.update({"width": width, "height": height, "band_count": dataset.RasterCount})
        wkt = dataset.GetProjection() or dataset.GetGCPProjection()
        out["crs"] = crs_ref(QgsCoordinateReferenceSystem.fromWkt(wkt)) if wkt else ""
        transform = dataset.GetGeoTransform(can_return_null=True)
        if transform is not None:
            corners = [(transform[0] + x * transform[1] + y * transform[2],
                        transform[3] + x * transform[4] + y * transform[5])
                       for x, y in ((0, 0), (width, 0), (0, height), (width, height))]
            xs, ys = [c[0] for c in corners], [c[1] for c in corners]
            out["extent"] = {"xmin": min(xs), "ymin": min(ys), "xmax": max(xs), "ymax": max(ys)}
            out["pixel_size"] = [abs(transform[1]), abs(transform[5])]
        bands = []
        for index in range(1, min(dataset.RasterCount, _HEADER_BANDS) + 1):
            band = dataset.GetRasterBand(index)
            nodata = band.GetNoDataValue()
            row = {"band": index, "data_type": gdal.GetDataTypeName(band.DataType),

                   "nodata": "nan" if nodata is not None and nodata != nodata else nodata,
                   "colour": gdal.GetColorInterpretationName(band.GetColorInterpretation())}
            if band.GetDescription():
                row["description"] = band.GetDescription()
            if band.GetUnitType():
                row["unit"] = band.GetUnitType()
            if band.GetScale() not in (None, 1) or band.GetOffset() not in (None, 0):
                row.update(scale=band.GetScale(), offset=band.GetOffset())
            if band.GetColorTable() is not None:
                row["palette_entries"] = band.GetColorTable().GetCount()
            bands.append(row)
        out["bands"] = bands
    return out


def _gdal_reads_vector(path: str) -> bool:

    try:
        from osgeo import gdal

        return gdal.IdentifyDriverEx(path, gdal.OF_VECTOR) is not None
    except Exception:  # noqa: BLE001
        return False


def _geopdf(path: str) -> dict | None:

    dataset = None
    if vsi.dataset_scope_refusal(path):
        return None
    try:
        from osgeo import gdal

        dataset = gdal.OpenEx(path, gdal.OF_RASTER | gdal.OF_READONLY)
        if dataset is None:
            return None
        wkt = dataset.GetProjection() or dataset.GetGCPProjection()
        if not wkt or (dataset.GetGeoTransform(can_return_null=True) is None and not dataset.GetGCPCount()):
            return None
        try:
            return _header_of(dataset)
        except Exception:  # noqa: BLE001
            return {"crs": crs_ref(QgsCoordinateReferenceSystem.fromWkt(wkt)), "width": dataset.RasterXSize,
                    "height": dataset.RasterYSize, "band_count": dataset.RasterCount}
    except Exception:  # noqa: BLE001
        return None
    finally:
        dataset = None



_FOLDER_DESCRIBED = 10

_MEMBER_ROUTING = frozenset({"source_family", "path", "format", "size_bytes", "import_method", "import_arguments",
                             "message", "provider"})
_MEMBER_KIND = {"add_vector_layer": "table", "add_data": "vector"}


def _folder_member_facts(path: str) -> dict:


    try:
        facts = _inspect_local_file(path)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(facts, dict) or facts.get("_error"):
        return {}
    kind = _MEMBER_KIND.get(facts.get("import_method"), "")
    if kind == "table" and (facts.get("x_column") or facts.get("wkt_column")):
        kind = "vector"
    kind = {"pointcloud": "point cloud", "raster": "raster"}.get(
        (facts.get("import_arguments") or {}).get("kind"), kind)
    out = {key: value for key, value in facts.items() if key not in _MEMBER_ROUTING and not key.endswith("_note")}
    if kind:
        out["kind"] = kind
    return out


_LAS_VLRS = 64
_LAS_VLR_BYTES = 1024 * 1024


def las_header(path: str) -> dict:




    import struct

    try:
        with open(path, "rb") as stream:
            head = stream.read(375)
            if len(head) < 227 or head[:4] != b"LASF":
                return {}
            major, minor = head[24], head[25]
            header_size, = struct.unpack_from("<H", head, 94)
            vlr_count, = struct.unpack_from("<I", head, 100)
            count, = struct.unpack_from("<I", head, 107)
            if (major, minor) >= (1, 4) and len(head) >= 255:
                count = struct.unpack_from("<Q", head, 247)[0] or count
            xmax, xmin, ymax, ymin, zmax, zmin = struct.unpack_from("<6d", head, 179)
            out = {"las_version": f"{major}.{minor}", "point_format": head[104] & 0x3F, "point_count": count,
                   "compressed": bool(head[104] & 0xC0),
                   "extent": {"xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax, "zmin": zmin, "zmax": zmax}}
            records = []
            stream.seek(header_size)
            for _ in range(min(vlr_count, _LAS_VLRS)):
                vlr = stream.read(54)
                if len(vlr) < 54:
                    break
                record, length = struct.unpack_from("<HH", vlr, 18)
                records.append((vlr[2:18].rstrip(b"\0"), record, stream.read(length)))
            start, evlr_count = (struct.unpack_from("<QI", head, 235)
                                 if (major, minor) >= (1, 4) and len(head) >= 255 else (0, 0))
            if start and evlr_count and start < 2**63:
                stream.seek(start)
                for _ in range(min(evlr_count, _LAS_VLRS)):
                    evlr = stream.read(60)
                    if len(evlr) < 60:
                        break
                    record, length = struct.unpack_from("<HQ", evlr, 18)
                    if length > _LAS_VLR_BYTES:
                        break
                    records.append((evlr[2:18].rstrip(b"\0"), record, stream.read(length)))
    except (OSError, struct.error):
        return {}
    for user, record, data in records:
        if user != b"LASF_Projection":
            continue
        if record == 2112 and data.strip(b"\0"):
            out["crs_wkt"] = data.rstrip(b"\0").decode("utf-8", "replace")
            break
        if record == 34735 and len(data) >= 8:
            keys = struct.unpack_from(f"<{len(data) // 2}H", data)
            for at in range(4, min(len(keys) - 3, 4 + 4 * keys[3]), 4):

                if keys[at] in (3072, 2048) and keys[at + 1] == 0 and 0 < keys[at + 3] < 32767:
                    out["crs_epsg"] = keys[at + 3]
                    if keys[at] == 3072:
                        break
    return out


def _inspect_local_folder(folder: str) -> dict:







    data, folders, others = [], [], []
    scanned = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if scanned >= _FOLDER_SCANNED:
                    break
                scanned += 1
                if entry.name.startswith((".", "~$", "__MACOSX")):
                    continue
                ext = os.path.splitext(entry.name)[1].lower()
                try:
                    is_dir = entry.is_dir()
                    size = None if is_dir else entry.stat().st_size
                except OSError:
                    continue
                if ext in _FOLDER_DATA and (not is_dir or ext == ".gdb"):
                    data.append({"name": entry.name, "path": entry.path, "size_bytes": size})
                elif is_dir:
                    folders.append({"name": entry.name, "path": entry.path})
                else:
                    others.append(entry.name)
    except OSError as exc:
        return tool_error(f"Could not list the folder {folder}: {exc}", "EXECUTION_FAILED", hint="folder_list_failed")


    data = [item for item in data if security.validate_read(item["path"]) is None
            and vsi.dataset_scope_refusal(item["path"]) is None]
    folders = [dict(item, add={"tool": "inspect_data_source", "args": {"url": item["path"]}})
               for item in sorted(folders, key=lambda item: item["name"].casefold())
               if security.validate_read(item["path"]) is None]

    stems = {item["name"].split(".", 1)[0].casefold() for item in data}
    others = sorted((name for name in others if name.split(".", 1)[0].casefold() not in stems), key=str.casefold)
    shown = []
    for name in others:
        if len(shown) >= _FOLDER_OTHERS_SHOWN:
            break
        if security.validate_read(os.path.join(folder, name)) is None:
            shown.append(name)
    around = {}
    if folders:
        around["folders"] = folders[:_FOLDER_SHOWN]
    if shown:
        around["other_files"] = shown
        around["other_file_count"] = len(others)
    if len(data) == 1:
        out = _inspect_local_file(data[0]["path"])
        out["folder"] = folder
        out.update(around)
        return out
    data.sort(key=lambda item: (links.rank(item), item["name"].casefold()))
    for item in data[:_FOLDER_DESCRIBED]:
        item.update(_folder_member_facts(item["path"]))
    out = {"source_family": "local_folder", "path": folder, "file_count": len(data),
           "layers": [dict(item, add={"tool": "inspect_data_source", "args": {"url": item["path"]}})
                      for item in data[:_FOLDER_SHOWN]], **around}
    out["message"] = "A folder, not a file." if data else "A folder with no data file QGIS opens in it."
    out["folder_note"] = coded_fact(hint="folder_layers" if data else "folder_no_data")
    if scanned >= _FOLDER_SCANNED:
        out["message"] += f" Only its first {_FOLDER_SCANNED} entries were read."
    return out


def _direct_import_exts() -> list:
    return source_rules.table("files", "direct_import_exts", [])


def hosted_department_url(url: str) -> str:



    if not links.open_data_label(url or ""):
        return url
    parts = urllib.parse.urlsplit(url)
    low = parts.path.lower()
    for row in source_rules.departments():
        head, tail = row["head"].lower(), row["tail"].lower()
        if not low.endswith(tail):
            continue
        stem = low[:-len(tail)]
        for size in range(1, row["short_digits"] + 1):
            code = stem[-size:]
            corsican = row["corsica"] and size == 2 and code in ("2a", "2b")
            if stem[:-size].endswith(head) and (code.isdigit() or corsican):
                start = len(stem) - size
                path = parts.path[:start] + code.upper().zfill(row["width"]) + parts.path[len(stem):]
                return urllib.parse.urlunsplit(parts._replace(path=path))
    return url


def _format_named_by_url(url: str) -> str | None:






    segments = source_rules.table("files", "format_segments", {})
    parts = urllib.parse.urlparse(url)
    last = parts.path.rstrip("/").rsplit("/", 1)[-1].lower()
    if last in segments:
        return segments[last]
    for value in urllib.parse.parse_qs(parts.query).get("format", []):
        if value.lower() in segments:
            return segments[value.lower()]
    return None


def _inspect_by_head(url: str, ext: str) -> dict | None:








    req = urllib.request.Request(url, method="HEAD")
    try:


        answer = net.fetch(req, timeout=_PORTAL_TIMEOUT, max_bytes=1024,
                           total_timeout=_PORTAL_TIMEOUT)
    except net.FetchCancelled:
        raise
    except (urllib.error.URLError, OSError) as exc:
        if net.host_unreachable(exc):
            return _inspect_failure(url, exc)
        return None
    final_url = answer.url or url
    path = urllib.parse.urlparse(final_url).path.lower()
    final_ext = os.path.splitext(path)[1] or ext
    if final_ext not in _direct_import_exts():
        return None
    result = _build_direct_import_result(
        final_url, os.path.basename(path) or "dataset", "vector_file", final_ext.lstrip("."))
    length = next((str(v) for k, v in (answer.headers or {}).items()
                   if str(k).lower() == "content-length"), "").strip()
    if length.isdecimal():
        result["size_bytes"] = int(length)
    return result


def _reach(url: str) -> dict:



    req = urllib.request.Request(url, headers={"Range": "bytes=0-3"})
    try:
        answer = net.fetch(req, timeout=_PORTAL_TIMEOUT, max_bytes=64, total_timeout=_PORTAL_TIMEOUT)
    except net.FetchCancelled:
        raise
    except net.FetchTooLarge:
        return {"ranges": False}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code}
    except (urllib.error.URLError, OSError) as exc:
        said = net.describe_failure(exc)
        if said:
            return {"failure": said, "code": "NETWORK_ERROR"}
        text = str(getattr(exc, "reason", None) or exc)[:400]
        proxy = net.proxy_in_use()
        return {"failure": f"{text} (through the proxy {proxy})" if proxy and proxy not in text else text,
                "code": "EXECUTION_FAILED"}
    return {"ranges": True} if any(str(key).lower() == "content-range" for key in (answer.headers or {})) else {}


def _landing(url: str) -> tuple[str, dict, BaseException | None]:







    req = urllib.request.Request(url, method="HEAD")
    try:
        answer = net.fetch(req, timeout=_PORTAL_TIMEOUT, max_bytes=1024, total_timeout=_PORTAL_TIMEOUT)
    except net.FetchCancelled:
        raise
    except (urllib.error.URLError, OSError) as exc:
        if net.host_unreachable(exc):
            return "", {}, exc
        return "", {}, None
    return answer.url or "", {str(k).lower(): str(v) for k, v in (answer.headers or {}).items()}, None







_CLASSIFY_BODY_BYTES = 25 * 1024 * 1024


def _too_large_to_read(url: str, headers: dict) -> dict | None:


    length = str(headers.get("content-length") or "").strip()
    content_type = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if not length.isdecimal() or int(length) <= _CLASSIFY_BODY_BYTES or any(
            kind in content_type for kind in ("json", "xml", "html")):
        return None
    path = urllib.parse.urlparse(url).path
    ext = _extension_of_download(path.lower(), headers, b"")
    if ext in _direct_import_exts():
        result = _build_direct_import_result(url, os.path.basename(path) or "dataset", "vector_file", ext.lstrip("."))
    else:
        result = {"source_family": "unknown", "final_url": url, "content_type": content_type or "unknown",
                  "message": "A file whose name and content type name no format QGIS reads; it was not "
                             "downloaded to classify it."}
    result["size_bytes"] = int(length)
    return result
















_REASON_BYTES = 4096
_REASON_CHARS = 300
_OWS_EXCEPTION_RE = re.compile(rb"<(?:\w+:)?(?:ExceptionText|ServiceException)[^>]*>\s*(.*?)\s*</", re.DOTALL)
_JSON_REASON_KEYS = ("message", "messages", "error", "errors", "detail", "description", "reason", "title")


def _json_reason(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in _JSON_REASON_KEYS:
            found = _json_reason(value.get(key))
            if found:
                return found
    if isinstance(value, list) and value:


        if all(isinstance(item, str) for item in value):
            return " ".join(value)
        return _json_reason(value[0])
    return ""


def service_reason(exc: Exception) -> str:

    if not isinstance(exc, urllib.error.HTTPError):
        return ""
    try:
        body = exc.read(_REASON_BYTES) or b""
    except Exception:  # noqa: BLE001
        return ""
    if body[:2] == b"\x1f\x8b":

        try:
            body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, _REASON_BYTES * 4)
        except zlib.error:
            return ""
    head = body.lstrip()[:15].lower()
    if head.startswith((b"<!doctype html", b"<html")):
        return ""
    found = _OWS_EXCEPTION_RE.search(body)
    if found:
        text = found.group(1).decode("utf-8", errors="replace")
    elif head[:1] in (b"{", b"["):
        try:
            text = _json_reason(json.loads(body.decode("utf-8", errors="replace")))
        except ValueError:
            text = body.decode("utf-8", errors="replace")
    else:
        text = body.decode("utf-8", errors="replace")
    return " ".join(text.split())[:_REASON_CHARS]


_HTTP_WRONG_REQUEST = frozenset({400, 404, 405, 409, 410})


_HTTP_ADVISED = frozenset({400, 401, 403, 404, 405, 409, 410, 429})


def http_refusal(url: str, exc: Exception, code: str = "") -> dict | None:




    status = getattr(exc, "code", None)
    if not isinstance(status, int):
        return None
    code = code or ("INVALID_ARGS" if status in _HTTP_WRONG_REQUEST else "EXECUTION_FAILED")
    hint = ("inspect_http_5xx" if status >= 500
            else f"inspect_http_{status}" if status in _HTTP_ADVISED
            else "inspect_http_other")
    message = f"HTTP {status} from {url}."
    reason = service_reason(exc)
    if reason:
        message += f" The service says: {reason}"
    out = tool_error(message, code, hint=hint)
    out["status"] = status
    if reason:
        out["service_says"] = reason
    return out


def _inspect_failure(url: str, exc: Exception) -> dict:

    refused = http_refusal(url, exc)
    if refused:
        return refused
    if isinstance(exc, (net.FetchDeadline, TimeoutError)):
        return tool_error(f"The probe of {url} ran past its deadline.", "EXECUTION_FAILED", hint="probe_late")
    if isinstance(exc, net.FetchTooLarge):


        size = _remote_size(url)
        return {"source_family": "remote_file", "final_url": url,
                "import_method": "add_data", "import_arguments": {"source": url},
                **({"size_bytes": size} if size else {}),
                "message": ("A bulk file" + (f" of {_human_bytes(size)}" if size else "")
                            + ", not a service description: add_data downloads it.")}
    return tool_error(f"Failed to inspect source: {net.failure_text(exc)}", "EXECUTION_FAILED", hint="probe_no_answer")


def _unquoted_path(raw: str) -> str:





    text = raw.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'`" or text[:1] + text[-1:] == "<>":
        text = text[1:-1].strip()
    drive = len(text) > 2 and text[0].isalpha() and text[1] == ":" and text[2] in "\\/"
    if drive or text.startswith(("/", "~", "\\\\", "file://")):
        return text
    return ""


def _bare_name_files(name: str) -> list[str]:








    if not name or "/" in name or "\\" in name or not os.path.splitext(name)[1]:
        return []
    from ..core import output_paths, security

    attached = security.attached_file_named(name)
    if attached:
        return [attached]
    wanted = name.casefold()

    def loaded() -> list[str]:
        files = []
        for layer in QgsProject.instance().mapLayers().values():
            source = str(layer.source() or "").split("|", 1)[0]
            if os.path.basename(source).casefold() == wanted and os.path.isfile(source):
                files.append(os.path.normcase(os.path.abspath(source)))
        return files

    found = list(dict.fromkeys(run_on_main_thread(loaded) or []))
    if found:
        return found
    folders = [output_paths.default_folder(), output_paths.exports_folder(make=False),
               *output_paths.legacy_folders()]
    for folder in folders:
        path = os.path.join(folder, name) if folder else ""
        if path and os.path.isfile(path):
            return [os.path.abspath(path)]
    return []


def _inspect_data_source(args: dict) -> dict:
    raw = str(args["url"]).strip()



    if raw.startswith("<") and not _unquoted_path(raw):
        return _inspect_xml_payload("", raw)
    url = _unquoted_path(raw) or hosted_department_url(links.clean(raw))
    if url.startswith("file://"):



        parts = urllib.parse.urlsplit(url)
        if parts.netloc in ("", "localhost"):
            local = urllib.request.url2pathname(parts.path)
        elif IS_WINDOWS and re.fullmatch(r"[\w.-]+", parts.netloc):

            local = urllib.request.url2pathname("//" + parts.netloc + parts.path)
        else:
            local = urllib.parse.unquote(url[7:])
    else:
        local = url
    local = os.path.expanduser(local)
    if os.path.isfile(local) or (os.path.isdir(local) and local.rstrip("/\\").lower().endswith(".gdb")):

        return _inspect_local_file(os.path.abspath(local))
    if os.path.isdir(local):
        return _inspect_local_folder(os.path.abspath(local))
    if not url.lower().startswith(("http://", "https://")):
        found = _bare_name_files(local)
        if len(found) == 1:
            answer = _inspect_local_file(found[0])
            if isinstance(answer, dict) and "_error" not in answer:
                answer["resolved_from"] = local
            return answer
        if found:
            return tool_error(f"{local} names {len(found)} files; give one of them as the path.",
                              "INVALID_ARGS", hint="missing_file", variant="several", matches=found)
        return missing_file(local, f"Not a URL and no file at this path: {url}")


    link = expand_link(url)
    answer = _link_inspect_answer(link)
    if answer is not None:
        return answer
    asked = accounts.check(link["url"], "Read what this source serves")
    if asked:
        return asked
    result = _inspect_remote_url(link["url"])
    if isinstance(result, dict) and result.get("_error") and accounts.is_refusal(result.get("status")):
        return accounts.refused(link["url"], result["status"], result, "service")
    if link.get("resolved_from") and isinstance(result, dict):
        result["resolved_from"] = link["resolved_from"]
        result.setdefault("resolved_note", link["note"])


        arguments = result.get("import_arguments")
        if isinstance(arguments, dict) and arguments.get("url") and arguments["url"] != link["url"]:
            arguments["url"] = link["url"]
    return result




_LINK_LISTING_TTL = 600
_LINK_LISTING_BYTES = 5 * 1024 * 1024


def expand_link(url: str) -> dict:






    pasted = links.clean(url)
    resolved = links.resolve(pasted)
    out: dict = {"url": resolved.url, "kind": resolved.kind, "note": resolved.note}
    if resolved.kind != "unchanged":
        out["resolved_from"] = pasted
    if resolved.kind == "inline":
        out["inline"] = resolved.inline
    if resolved.kind != "listing":
        return out
    request = urllib.request.Request(resolved.url, headers={"Accept": "application/json"})
    try:
        answer = net.fetch(request, timeout=_PORTAL_TIMEOUT, max_bytes=_LINK_LISTING_BYTES,
                           total_timeout=_PORTAL_TIMEOUT * 2, cache_ttl=_LINK_LISTING_TTL)
        payload = json.loads(answer.body.decode("utf-8", "replace"))
    except net.FetchCancelled:
        raise
    except (urllib.error.URLError, OSError, ValueError) as exc:
        if resolved.optional:

            return {"url": pasted, "kind": "unchanged", "note": ""}
        status = getattr(exc, "code", None)
        out["error"] = tool_error(f"Could not list the files behind {pasted}: {exc}", "EXECUTION_FAILED",
                                  hint="link_listing_refused", **({"variant": "rate_limit"} if status == 403 else {}))
        return out
    files = sorted(links.listing_files(resolved.listing, resolved.url, payload), key=links.rank)
    out["files"] = [dict(entry, add=_link_file_call(entry)) for entry in files]
    out.update(links.listing_terms(resolved.listing, payload))
    return out


def _link_data_files(link: dict) -> list:
    data = links.data_extensions()
    return [f for f in link.get("files") or [] if not f.get("folder") and (
        f.get("service") or (links.extension(f.get("name", "")) or links.extension(f["url"])) in data)]


def _link_inspect_answer(link: dict) -> dict | None:

    if link.get("error"):
        return link["error"]
    kind = link["kind"]
    if kind == "unreachable":
        return {"source_family": "share_link_unreachable", "resolved_from": link["resolved_from"],
                "message": link["note"]}
    if kind == "inline":
        try:
            payload = json.loads(link["inline"])
        except ValueError:
            return {"source_family": "unknown", "resolved_from": link["resolved_from"],
                    "message": "The link carries data inside it, and it is not valid JSON."}
        features = payload.get("features") if isinstance(payload, dict) else None
        count = len(features) if isinstance(features, list) else 0
        return {"source_family": "inline_geojson", "resolved_from": link["resolved_from"],
                **({"feature_count": count} if count else {}), "geojson": link["inline"][:2000],
                "import_method": "add_vector_from_url", "import_arguments": {"url": link["resolved_from"]},
                "message": link["note"], "load_note": coded_fact(hint="inline_geojson_load")}
    if kind != "listing":
        return None
    files = link.get("files") or []
    out = {"source_family": "file_listing", "resolved_from": link["resolved_from"], "listing_url": link["url"],
           "file_count": len(files), "layers": files,
           **{k: link[k] for k in ("licence", "publisher") if link.get(k)},
           "message": link["note"] + ("" if files else " The listing is empty: nothing public is attached there.")}
    if files:
        out["layers_note"] = coded_fact(hint="file_listing_layers")
    data = _link_data_files(link)
    if len(data) == 1:
        out["import_method"] = data[0]["add"]["tool"]
        out["import_arguments"] = data[0]["add"]["args"]
    return out


def _inspect_remote_url(url: str, landed: bool = False) -> dict:
    path = urllib.parse.urlparse(url).path
    streamed = os.path.splitext(path.lower())[1]
    name = os.path.splitext(os.path.basename(path))[0] or "dataset"
    lowered = url.lower()
    if "{z}" in lowered and "{x}" in lowered and "{y}" in lowered:

        vector = streamed in (".pbf", ".mvt")
        return {"source_family": "tile_template", "final_url": url,
                "import_method": "add_data", "import_arguments": {"source": url, "kind": "vectortile" if vector
                                                                  else "xyz"},
                "message": "A tile URL template.",
                "load_note": coded_fact(hint="tile_template_load", tile_kind="vector tile" if vector else "tile")}
    kind = source_rules.table("files", "streamed_exts", {}).get(streamed)
    if kind:






        reach = _reach(url)
        status = reach.get("status")
        if status in (404, 410):
            return {"source_family": "not_found", "final_url": url, "status": status,
                    "message": f"HTTP {status} from {url}: there is nothing at this address."}
        if reach.get("failure"):
            code = reach.get("code") or "EXECUTION_FAILED"
            return {"_error": f"{url} was not reached, so nothing about the file was checked: {reach['failure']}",
                    "code": code, "suggestion": "", **({"hint": "network_failed"} if code == "NETWORK_ERROR" else {})}
        result = {"source_family": "remote_file", "final_url": url, "format": streamed.lstrip("."),
                  "import_method": "add_data", "import_arguments": {"source": url, "name": name, "kind": kind},
                  "message": "A remote file." if kind != "raster" else "A NetCDF file."}
        if status:
            result["http_status"] = status
            result["message"] += f" A range request for it answered HTTP {status}."
        elif "ranges" in reach:
            result["serves_ranges"] = reach["ranges"]
        if kind == "raster":
            result["load_note"] = coded_fact(hint="remote_netcdf_file")
        elif reach.get("ranges"):
            result["load_note"] = coded_fact(hint="remote_file_range_read")
        elif reach.get("ranges") is False:
            result["load_note"] = coded_fact(hint="remote_file_whole_body")
        return result
    if lowered.split("?", 1)[0].endswith(tuple(source_rules.table("files", "download_exts", []))):
        result = _build_direct_import_result(url, os.path.basename(path) or "dataset", "vector_file",
                                             os.path.basename(path).split(".", 1)[-1])
        result["message"] = "A downloadable file."
        result["load_note"] = coded_fact(hint="remote_download_file")
        return result





    head_attempted = False
    head_ext = os.path.splitext(urllib.parse.urlparse(url).path.lower())[1]
    if head_ext in _direct_import_exts() and head_ext != ".json":
        head_attempted = True
        probed = _inspect_by_head(url, head_ext)
        if probed is not None:
            return probed





    named = _format_named_by_url(url)
    if named:
        probed = _inspect_by_head(url, named)
        if probed is not None:
            return probed
        return _build_direct_import_result(
            url, os.path.basename(urllib.parse.urlparse(url).path.rstrip("/")) or "dataset",
            "vector_file", named.lstrip("."))





    request = ogc_inspect.ogc_request(url)
    if request is not None:
        probe = request["capabilities"]
        answer, _ = _inspect_fetched(probe, _INSPECT_TIMEOUT)
        answer = _inspect_follow(probe, answer)
        answer["asked_for_capabilities"] = probe
        return ogc_inspect.attach_layer_in_link(answer, url, request)






    if not landed and not head_attempted:
        landing, head, head_err = _landing(url)
        if head_err is not None:
            return _inspect_failure(url, head_err)
        large = _too_large_to_read(landing or url, head)
        if large is not None:
            return large
        if landing and landing != url:
            result = _inspect_remote_url(landing, landed=True)
            result.setdefault("resolved_from", url)
            return result


    url = ogc_inspect.arcgis_json_url(url)
    result, html_answer = _inspect_fetched(url, _INSPECT_TIMEOUT)
    result = _inspect_follow(url, result)
    if result.get("source_family") in ogc_inspect.RECOGNIZED_FAMILIES or not _worth_probing(result):
        return result




    for probe in ogc_inspect.capabilities_probes(url, html_answer):
        answer, _ = _inspect_fetched(probe, _INSPECT_PROBE_TIMEOUT)
        answer = _inspect_follow(probe, answer)
        if answer.get("source_family") in ogc_inspect.RECOGNIZED_FAMILIES:
            answer["asked_for_capabilities"] = probe
            return answer
    return result





_INSPECT_PROBE_TIMEOUT = 10
_PROBE_STATUSES = frozenset({400, 404, 405, 500, 501})
_PROBE_FAMILIES = frozenset({"unknown", "xml", "ogc_exception", "json_api", "ogc_api"})


def _worth_probing(result: dict) -> bool:

    if result.get("_error"):
        return result.get("status") in _PROBE_STATUSES
    return result.get("source_family") in _PROBE_FAMILIES


def _inspect_follow(url: str, result: dict) -> dict:

    follow = result.pop("follow", None) if isinstance(result, dict) else None
    if not follow:
        return result
    followed, _ = _inspect_fetched(follow, _INSPECT_TIMEOUT)
    if followed.get("_error"):
        return {"source_family": "ogc_api_landing", "final_url": url, "collections_url": follow,
                "message": "An OGC API landing page. Its collections did not answer.",
                "follow_note": coded_fact(hint="ogc_api_collections_unanswered")}
    return followed


def _response_charset(content_type: str) -> str:








    declared = http_headers.declared_charset(content_type)
    if not declared:
        return "utf-8"
    import codecs

    try:
        return codecs.lookup(declared).name
    except LookupError:
        return "utf-8"


def _inspect_fetched(url: str, timeout: int) -> tuple[dict, bool]:

    try:
        body, headers, final_url = _http_fetch(url, timeout=timeout, cache_ttl=_CACHE_CATALOG_S)
    except net.FetchCancelled:
        raise
    except (urllib.error.URLError, OSError) as e:
        return _inspect_failure(url, e), False

    raw_content_type = headers.get("content-type") or ""
    content_type = raw_content_type.split(";", 1)[0].strip().lower()
    path = urllib.parse.urlparse(final_url).path.lower()
    ext = _extension_of_download(path, headers, body)
    if "json" in content_type and ext == ".geojson" and not path.endswith((".json", ".geojson")):
        ext = ""
    text = body.decode(_response_charset(raw_content_type), "replace")

    if ext in _direct_import_exts():
        return _build_direct_import_result(
            final_url,
            os.path.basename(path) or "dataset",
            "vector_file",
            ext.lstrip(".") or content_type,
        ), False

    if "xml" in content_type or text.lstrip().startswith("<?xml"):
        return _inspect_xml_payload(final_url, ogc_inspect.decode_xml(body)), False

    if "json" in content_type or text.lstrip().startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return {
                "source_family": "unknown",
                "final_url": final_url,
                "content_type": content_type,
                "message": "Response looked like JSON but could not be parsed.",
            }, False
        result = _inspect_json_payload(final_url, payload)
        if "follow" not in result:
            result["content_type"] = content_type
        return result, False

    if "html" in content_type or text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
        found = _page_distributions(final_url, text)
        if found:
            out = {"source_family": "dataset_page", "final_url": final_url, "content_type": content_type or "text/html",
                   "distributions": found, "layers": found,
                   "message": "A web page that links to data files.",
                   "distributions_note": coded_fact(hint="dataset_page_distributions", limit=_MAX_DISTRIBUTIONS)}
            if len(found) == 1 or links.rank(found[0]) < links.rank(found[1]):
                out["import_method"] = found[0]["add"]["tool"]
                out["import_arguments"] = found[0]["add"]["args"]
            return out, True
    return {
        "source_family": "unknown",
        "final_url": final_url,
        "content_type": content_type or "unknown",
        "message": "Could not classify this source.",
        "classify_note": coded_fact(hint="source_unclassified"),
    }, "html" in content_type
