# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



























from __future__ import annotations

import collections
import hashlib
import os
import threading
import time

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsDataSourceUri,
    QgsFeature,
    QgsFeatureRequest,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QEventLoop, Qt

from ..core import background, limits, net, quiet_credentials
from ..core.background import run_on_main_thread
from ..core.crs_ref import crs_ref, ensure_osr_proj_paths, osr_wgs84
from ..core.host_platform import remove_tree
from ..core.numbers import as_int
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import enum_member
from ..core.tool_registry import coded_fact, tool_error
from ._layers import error_summary
from .data_common import built_here, worker_options



_CLOCK_SHARE = 0.75

_COMMIT_EVERY = 20_000

_POLL_S = 0.1


_CLOSE_WAIT_S = 30.0
_ADD_TIMEOUT = 30


_SEEN_MAX = 100_000





_ONE_READER = threading.Lock()


_NO_GEOMETRY = 100
_BOOL, _INT, _UINT, _LONG, _ULONG, _DOUBLE = 1, 2, 3, 4, 5, 6
_DATE, _TIME, _DATETIME = 14, 15, 16
_ISO_WITH_MS = enum_member(Qt, "DateFormat", "ISODateWithMs")


def _type_number(field) -> int:
    kind = field.type()
    return as_int(getattr(kind, "value", kind), 10)


def _ogr_geometry_type(ogr, wkb: int) -> int:

    if wkb & 0x80000000:
        flat, has_z, has_m = wkb & 0xFF, True, False
    else:
        flat, modifier = wkb % 1000, wkb // 1000
        has_z, has_m = modifier in (1, 3), modifier in (2, 3)
    if flat == _NO_GEOMETRY:
        return ogr.wkbNone
    if not 1 <= flat <= 17:
        return ogr.wkbUnknown
    kind = flat
    if has_z:
        kind = ogr.GT_SetZ(kind)
    if has_m:
        kind = ogr.GT_SetM(kind)
    return kind


def _plain(value, number: int):

    if value is None:
        return None
    if isinstance(value, (str, int, float)):
        return int(bool(value)) if number == _BOOL else value
    is_null = getattr(value, "isNull", None)
    if callable(is_null) and not isinstance(value, bytes):
        try:
            if is_null():
                return None
        except TypeError:
            pass
    if number == _DATETIME and hasattr(value, "toString"):


        return value.toString(_ISO_WITH_MS) or None
    if number in (_DATE, _TIME) and hasattr(value, "toString"):
        return value.toString("yyyy-MM-dd" if number == _DATE else "HH:mm:ss") or None
    if number == _BOOL:
        return int(bool(value))
    return str(value)


def _create_layer(ogr, osr, path: str, name: str, state: dict):


    driver = ogr.GetDriverByName("GPKG")
    dataset = driver.CreateDataSource(path)
    if dataset is None:
        raise OSError(f"OGR could not create {path}")
    srs = osr.SpatialReference()
    authid = str(state.get("authid") or "")
    if authid.upper() == "EPSG:4326":
        srs = osr_wgs84(osr)
    elif authid.upper().startswith("EPSG:") and authid[5:].isdigit():
        ensure_osr_proj_paths(osr)
        try:
            srs.ImportFromEPSG(int(authid[5:]))
        except RuntimeError:
            if state.get("wkt"):
                srs.ImportFromWkt(state["wkt"])
            else:
                srs = None
    elif state.get("wkt"):
        srs.ImportFromWkt(state["wkt"])
    else:
        srs = None
    if srs is not None and hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    geometry_type = _ogr_geometry_type(ogr, state["wkb"])


    taken = {field_name.lower() for field_name, _number in state["fields"]}
    fid = next(candidate for candidate in ("fid", "gpkg_fid", "wfs_copy_fid") if candidate not in taken)
    layer = dataset.CreateLayer(name, srs, geometry_type, ["GEOMETRY_NAME=geom", f"FID={fid}"])
    if layer is None:
        raise OSError(f"OGR could not create the layer {name} in {path}")
    kinds = {_BOOL: ogr.OFTInteger, _INT: ogr.OFTInteger, _UINT: ogr.OFTInteger64, _LONG: ogr.OFTInteger64,
             _ULONG: ogr.OFTInteger64, _DOUBLE: ogr.OFTReal, _DATE: ogr.OFTDate, _TIME: ogr.OFTTime,
             _DATETIME: ogr.OFTDateTime}
    columns = []
    for field_name, number in state["fields"]:
        definition = ogr.FieldDefn(field_name, kinds.get(number, ogr.OFTString))
        if number == _BOOL:
            definition.SetSubType(ogr.OFSTBoolean)
        try:
            made = layer.CreateField(definition) == 0
        except RuntimeError:
            made = False
        index = layer.GetLayerDefn().GetFieldIndex(field_name) if made else -1
        columns.append(index if index >= 0 else None)
    return dataset, layer, geometry_type, columns


class _GeoPackage:







    def __init__(self, state: dict, path: str, name: str):
        from osgeo import ogr, osr

        self._ogr, self._state, self._path = ogr, state, path
        self._dataset, self._table, geometry_type, self._columns = _create_layer(ogr, osr, path, name, state)
        self._definition = self._table.GetLayerDefn()
        self._numbers = [number for _name, number in state["fields"]]
        self._geometry_type = geometry_type
        self._flat_multi = geometry_type not in (ogr.wkbNone, ogr.wkbUnknown) and ogr.GT_IsSubClassOf(
            ogr.GT_Flatten(geometry_type), ogr.wkbGeometryCollection)
        self._cap = int(limits.current("MAX_STREAM_BYTES"))
        self._keep = net.keep_free_bytes(os.path.dirname(path))
        self._seen: set[bytes] = set()
        self._order: collections.deque = collections.deque()

    def _key(self, plains: list, wkb: bytes) -> bytes:
        digest = hashlib.blake2b(repr(plains).encode("utf-8", "replace"), digest_size=12)
        digest.update(b"\0")
        if wkb:
            digest.update(wkb)
        return digest.digest()

    def add(self, layer, halted: threading.Event, drop_seen: bool = False) -> tuple[int, int]:

        ogr, state, table = self._ogr, self._state, self._table
        written = start = int(state.get("written") or 0)
        sent = 0
        numbers = self._numbers
        num_count = len(numbers)
        columns = self._columns
        definition = self._definition
        geom_type = self._geometry_type
        flat_multi = self._flat_multi
        force_to = getattr(ogr, "ForceTo", None) if flat_multi else None
        new_feature = ogr.Feature
        geom_from_wkb = ogr.CreateGeometryFromWkb
        create_feature = table.CreateFeature
        seen = self._seen
        order = self._order
        is_halted = halted.is_set
        key_of = self._key
        breathe = background.breathe
        plain_of = _plain
        bool_kind = _BOOL
        features = layer.getFeatures(QgsFeatureRequest())
        next_feature = features.nextFeature
        buf = QgsFeature()
        out = new_feature(definition)
        set_fid = out.SetFID
        set_str = out.SetFieldString
        set_field = out.SetField
        unset_field = out.UnsetField
        set_geom = out.SetGeometryDirectly
        table.StartTransaction()
        in_tx = True
        try:
            if not is_halted():
                while next_feature(buf):
                    if sent & 63 == 0 and is_halted():
                        break
                    sent += 1
                    attrs = buf.attributes()
                    n_attrs = min(len(attrs), num_count)
                    plains = [None] * n_attrs
                    for index in range(n_attrs):
                        val = attrs[index]
                        if val is None:
                            continue
                        t = type(val)
                        num = numbers[index]
                        if t is str or t is float or (t is int and num != bool_kind):
                            plains[index] = val
                        else:
                            plains[index] = plain_of(val, num)
                    geometry = buf.geometry()
                    wkb = bytes(geometry.asWkb()) if geometry is not None and not geometry.isNull() else b""
                    key = key_of(plains, wkb)
                    if key in seen:
                        if drop_seen:
                            continue
                    else:
                        seen.add(key)
                        order.append(key)
                        if len(order) > _SEEN_MAX:
                            seen.discard(order.popleft())
                    set_fid(-1)
                    for index in range(n_attrs):
                        col = columns[index]
                        if col is None:
                            continue
                        plain = plains[index]
                        if plain is None:
                            unset_field(col)
                        elif type(plain) is str:
                            set_str(col, plain)
                        else:
                            set_field(col, plain)
                    for index in range(n_attrs, num_count):
                        col = columns[index]
                        if col is not None:
                            unset_field(col)
                    if wkb:
                        shape = geom_from_wkb(wkb)
                        if shape is not None:
                            if force_to is not None and shape.GetGeometryType() != geom_type:
                                shape = force_to(shape, geom_type)
                            set_geom(shape)
                        else:
                            set_geom(None)
                    else:
                        set_geom(None)
                    create_feature(out)
                    written += 1
                    state["written"] = written


                    breathe(written)
                    if written % _COMMIT_EVERY == 0:
                        table.CommitTransaction()
                        in_tx = False
                        size = os.path.getsize(self._path)
                        free = net.free_disk_bytes(os.path.dirname(self._path))
                        table.StartTransaction()
                        in_tx = True
                        if size >= self._cap or (None not in (free, self._keep) and free < self._keep):
                            state["ended_by"] = "disk"
                            break
        finally:
            del out
            features.close()

            del features
            if in_tx:
                try:
                    table.CommitTransaction()
                except Exception as exc:  # noqa: BLE001
                    from ..core.logger import log_warning

                    log_warning(f"WFS copy transaction not committed: {exc}")
        return sent, written - start

    def close(self) -> None:
        self._table = None
        self._dataset = None


def _fell_short(written: int, uri: str, layer) -> bool:

    try:
        asked = int(QgsDataSourceUri(uri).param("maxNumFeatures") or 0)
        counted = int(layer.featureCount())
    except (TypeError, ValueError):
        return False
    wanted = [number for number in (asked, counted) if number > 0]
    return bool(wanted) and written < min(wanted)


def _flush_deletes() -> None:


    deferred = enum_member(QEvent, "Type", "DeferredDelete")
    QCoreApplication.sendPostedEvents(None, int(getattr(deferred, "value", deferred)))


def _page_source(source: QgsDataSourceUri, start: int, count: int) -> str:


    page = QgsDataSourceUri(source.uri(False))
    url = page.param("url")
    for key, value in (("url", f"{url}{'&' if '?' in url else '?'}STARTINDEX={start}"),
                       ("pagingEnabled", "false"), ("maxNumFeatures", str(count))):
        page.removeParam(key)
        page.setParam(key, value)
    return page.uri(False)


def _service_count(uri: str, name: str) -> int:


    layer = QgsVectorLayer(uri, name, "WFS", worker_options())
    try:
        return int(layer.featureCount()) if layer.isValid() else -1
    finally:
        sip.delete(layer)
        _flush_deletes()


def _rest(source: QgsDataSourceUri, name: str, state: dict, halted: threading.Event, copy: _GeoPackage) -> None:













    written = int(state["written"])
    cap = as_int(source.param("maxNumFeatures"), 0)
    total = state.get("total")
    if written == 0:

        return
    if total and written >= total:
        state["complete"] = True
        return
    if cap and written >= cap:
        return
    if source.param("version") not in ("", "2.0.0") or source.param("pagingEnabled") == "false":
        return
    paging_of = state.get("paging_of")
    said, pages_at_all = paging_of() if paging_of is not None else (0, False)
    if not pages_at_all or halted.is_set():
        return
    page = said or as_int(QgsSettings().value("wfs/max_feature_count_if_not_provided", 1000), 1000)
    if page <= 0:
        return
    if said or written > page:


        full = written // page
        start = written if written % page == 0 else full * page + (min(page, cap - full * page) if cap else page)
        step = page
    else:
        start = step = written
    pages = 0
    try:
        while not halted.is_set() and not state.get("ended_by"):
            ask = min(page, cap - int(state["written"])) if cap else page
            if ask <= 0:
                return
            layer = QgsVectorLayer(_page_source(source, start, ask), name, "WFS", worker_options())
            reported: list[str] = []
            layer.raiseError.connect(reported.append)
            try:
                if not layer.isValid():
                    state["page_error"] = "QGIS could not open the next page."
                    return
                sent, new = copy.add(layer, halted, drop_seen=True)
                QCoreApplication.processEvents()
                if halted.is_set():
                    return
                if not sent:
                    if reported:
                        state["page_error"] = str(reported[-1])[:400]
                    elif total and int(state["written"]) < total:
                        state["page_error"] = f"The service returned an empty page before its count of {total:,}."
                    else:
                        state["complete"] = True
                    return
                if not new:
                    state["repeated"] = True
                    return
                pages += 1
                if total and int(state["written"]) >= total:
                    state["complete"] = True
                    return
            finally:
                sip.delete(layer)
                _flush_deletes()
            start += min(step, ask)
    finally:
        state["pages"] = pages


def _read(uri: str, name: str, path: str, table: str, state: dict, halted: threading.Event) -> None:





    QEventLoop()
    layer = QgsVectorLayer(uri, name, "WFS", worker_options())



    reported: list[str] = []
    layer.raiseError.connect(reported.append)
    copy = None
    try:
        if not layer.isValid():
            try:
                state["invalid"] = error_summary(layer)
            except Exception:  # noqa: BLE001
                state["invalid"] = ""
            return
        crs = layer.crs()
        wkb = int(getattr(layer.wkbType(), "value", layer.wkbType()))
        if not crs.isValid() and wkb != _NO_GEOMETRY:



            crs = QgsCoordinateReferenceSystem(QgsDataSourceUri(uri).param("srsname"))
        state.update(fields=[(field.name(), _type_number(field)) for field in layer.fields()],
                     wkb=wkb, authid=crs.authid(), wkt=crs.toWkt())
        if halted.is_set():
            return
        source = QgsDataSourceUri(uri)
        if state.get("view"):






            view_filter, most = state["view"]
            counted = layer.featureCount()
            state["where_count"] = counted
            if not 0 < counted <= most:
                subset = f"({layer.subsetString()}) AND ({view_filter})"
                if not layer.setSubsetString(subset):
                    raise RuntimeError("QGIS did not take the map view's box on the where")
                state["in_view"] = True
                source.removeParam("filter")
                source.setParam("filter", subset)
            elif counted > 0:
                state["total"] = counted
        copy = _GeoPackage(state, path, table)
        copy.add(layer, halted)
        if halted.is_set():
            return


        QCoreApplication.processEvents()



        if reported and (not state["written"] or _fell_short(state["written"], uri, layer)):
            state["service_error"] = str(reported[-1])[:400]
        elif not state.get("ended_by"):
            _rest(source, name, state, halted, copy)
        count_at = state.get("count_at")
        if count_at and state["written"] >= count_at and not halted.is_set():



            state["matched"] = _service_count(source.uri(False), name) if state.get("pages") \
                else layer.featureCount()
    finally:
        if copy is not None:
            copy.close()
        sip.delete(layer)
        _flush_deletes()


def misses_the_view(layer) -> tuple[str, str]:








    try:
        from qgis.core import QgsCoordinateTransform
        from qgis.utils import iface as qgis_iface

        canvas = qgis_iface.mapCanvas() if qgis_iface is not None else None
        if canvas is None:
            return "", ""
        view = canvas.extent()
        if view.isEmpty():
            return "", ""
        extent = layer.extent()
        if extent.isEmpty():
            return "The layer reports an empty extent, so nothing will draw.", ""
        target = canvas.mapSettings().destinationCrs()
        if layer.crs().isValid() and target.isValid() and layer.crs() != target:
            extent = QgsCoordinateTransform(layer.crs(), target,
                                            QgsProject.instance()).transformBoundingBox(extent)
        if extent.intersects(view):
            return "", ""
        return ("The layer's own extent does not reach the current view, so the map will look empty.",
                "layer_off_view")
    except Exception:  # noqa: BLE001
        return "", ""


def extract(url: str, typename: str, name: str, uri: str, count_at: int | None = None,
            view: tuple[str, int] | None = None, budget_s: float | None = None, total: int | None = None,
            paging_of=None) -> dict:




















    started = time.monotonic()
    deadline = started + limits.current("CALL_MAX_SECONDS_BACKGROUND") * _CLOCK_SHARE
    directory = create_managed_temp_dir("wfs")
    stem = table = file_stem(typename, "wfs")
    path = os.path.join(directory, f"{stem}.gpkg")
    state: dict = {"written": 0, "ended_by": "", "count_at": count_at, "view": view, "total": total,
                   "paging_of": paging_of}
    halted, over, failure = threading.Event(), threading.Event(), []
    keep = {"file": True}
    try:
        held = quiet_credentials.hold_from_worker()
    except BaseException:
        remove_tree(directory)
        raise

    def reader():
        try:
            while not _ONE_READER.acquire(timeout=_POLL_S):
                if halted.is_set():
                    return
            try:
                state["read_from"] = time.monotonic()
                _read(uri, name, path, table, state, halted)
            finally:
                _ONE_READER.release()
        except BaseException as exc:  # noqa: BLE001
            failure.append(f"{type(exc).__name__}: {exc}")
        finally:
            if held:
                quiet_credentials.release_from_worker()
            over.set()
            if not keep["file"]:
                remove_tree(directory)

    def drop() -> None:

        keep["file"] = False
        halted.set()
        if over.is_set():
            remove_tree(directory)

    background.start_kept_thread(reader, name="add_wfs_layer read")
    cancelled = net.current_cancel_check()
    while not over.wait(_POLL_S):
        background.heartbeat()
        if cancelled is not None and cancelled():
            drop()
            return tool_error("Stopped while the WFS was being written to disk; nothing was added.", "CANCELLED")
        read_from = state.get("read_from")
        if (budget_s is not None and read_from is not None and time.monotonic() > read_from + budget_s
                and not halted.is_set()):
            written_by_then = int(state.get("written") or 0)
            drop()
            return {"_over_budget": True, "_written": written_by_then}
        if time.monotonic() > deadline and not halted.is_set():
            state["ended_by"] = "clock"
            halted.set()
            if "read_from" not in state:
                drop()
                return tool_error(f"Other WFS copies read one after the other and {typename} had not "
                                  "started when the clock ran out; nothing was added.", "TIMEOUT",
                                  hint="wfs_clock_ran_out", typename=typename)
            if not over.wait(_CLOSE_WAIT_S):
                drop()
                return tool_error(f"The WFS was still sending {typename} when the clock ran out, and the file "
                                  "could not be closed in time; nothing was added.", "TIMEOUT",
                                  hint="wfs_clock_ran_out", typename=typename)
    if "invalid" in state:
        remove_tree(directory)
        return {"_invalid": True, "_qgis_message": state["invalid"]}
    if failure:
        remove_tree(directory)
        return tool_error(f"Writing {typename} to a GeoPackage failed: {failure[0]}", "EXECUTION_FAILED")
    written = int(state.get("written") or 0)
    if state.get("service_error") and not written:
        remove_tree(directory)
        return {**tool_error(f"The service answered an error instead of the features of {typename}. "
                             f"QGIS said: {state['service_error']}", "EXECUTION_FAILED"),
                "_fields": [field_name for field_name, _number in state.get("fields") or ()]}
    if not os.path.exists(path):
        remove_tree(directory)
        return tool_error(f"The clock ran out while the WFS was describing {typename}, before any feature "
                          "came back; nothing was added.", "TIMEOUT",
                          hint="wfs_clock_ran_out", typename=typename)
    source = f"{path}|layername={table}"
    facts: dict = {}

    def make():
        made = QgsVectorLayer(source, name, "ogr", worker_options())
        if made.isValid():
            facts["feature_count"] = made.featureCount()
        return made

    built = built_here(make)
    added = {"layer": False}

    def _add():
        if not background.still_awaited():

            if built is not None:
                built.release()
            return tool_error("The call ended before the layer could be added.", "CANCELLED")
        layer = background.take(built)
        if layer is None:
            layer = QgsVectorLayer(source, name, "ogr")
        if not layer.isValid():

            background.delete_here(layer)
            return tool_error(f"QGIS could not read the GeoPackage written to {path}.", "EXECUTION_FAILED")
        added["layer"] = True
        QgsProject.instance().addMapLayer(layer)
        out = {"layer_name": layer.name(), "layer_id": layer.id(),
               "feature_count": facts["feature_count"] if "feature_count" in facts else layer.featureCount(),
               "crs": crs_ref(layer.crs())}
        missed, missed_hint = misses_the_view(layer)
        if missed:
            out["_note"] = missed
            if missed_hint:
                out.update(coded_fact(missed_hint))
        return out

    try:
        out = run_on_main_thread(_add, timeout=_ADD_TIMEOUT)
    except BaseException:
        if built is not None:
            built.release()
        if not added["layer"]:
            remove_tree(directory)
        raise
    if out.get("_error"):
        remove_tree(directory)
        return out
    out.update({"path": path, "size_bytes": os.path.getsize(path) if os.path.exists(path) else None,
                "wall_s": round(time.monotonic() - started, 1)})
    for key in ("ended_by", "matched", "service_error", "where_count", "in_view", "complete", "pages", "repeated",
                "page_error"):
        if state.get(key) not in (None, ""):
            out[f"_{key}"] = state[key]
    return out
