# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import contextlib
import threading

from qgis.core import (
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeature,
    QgsFeatureRequest,
    QgsFeedback,
    QgsGeometry,
)
from qgis.PyQt.QtCore import QLocale, QVariant

from ..core import background, net
from ..core.geometry_budget import VertexBudget
from ..core.numbers import as_float
from ..core.qt_compat import enum_member
from ..core.tool_registry import tool_error
from .harvest_remote import _arcgis_describe



_NUMERIC_NULL_TYPES = frozenset({1, 2, 3, 4, 5, 6})
_NON_NULL_TYPES = frozenset({str, int, float, bool})
_MISSING = object()
_LOCALE_TLS = threading.local()


def type_code(kind) -> int:

    return int(getattr(kind, "value", kind))


def is_null(value) -> bool:

    if value is None:
        return True
    if type(value) in _NON_NULL_TYPES:
        return False
    return isinstance(value, QVariant) and value.isNull()


def _c_locale():
    locale = getattr(_LOCALE_TLS, "c_locale", None)
    if locale is None:
        locale = QLocale.c()
        locale.setNumberOptions(enum_member(QLocale, "NumberOption", "RejectGroupSeparator"))
        _LOCALE_TLS.c_locale = locale
    return locale


def qt_double(value, null_reads_zero: bool = False):








    if value is None:
        return 0.0 if null_reads_zero else None
    kind = type(value)
    if kind is float:
        return value
    if kind is int or kind is bool:
        return float(value)
    if kind is str:
        number, ok = _c_locale().toDouble(value)
        return float(number) if ok else None
    if isinstance(value, QVariant):
        if value.isNull():
            return 0.0 if (null_reads_zero or type_code(value.type()) in _NUMERIC_NULL_TYPES) else None
        return None
    if isinstance(value, (bool, int, float)):
        return float(value)
    if isinstance(value, str):
        number, ok = _c_locale().toDouble(value)
        return float(number) if ok else None
    return None


def _distinct_key(value):

    if value is None:
        return _NULL
    if type(value) in _NON_NULL_TYPES:
        return value
    if isinstance(value, QVariant) and value.isNull():
        return _NULL
    try:
        hash(value)
    except TypeError:
        return ("text", str(value))
    return value


_NULL = object()


class Read:


    def __init__(self, layer):
        self._layer = layer
        self.fields = layer.fields()
        self.context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        self.jobs: dict = {}
        self._names: set | None = set()
        self._geometry = False
        self._expressions: dict = {}

    def __bool__(self) -> bool:
        return bool(self.jobs)

    def field(self, index: int) -> tuple:

        if self._names is not None:
            self._names.add(self.fields.at(index).name())
        return ("f", index)

    def expression(self, text: str) -> tuple:

        if text not in self._expressions:
            expression = QgsExpression(text)
            expression.prepare(self.context)
            columns = {str(column) for column in expression.referencedColumns()}
            if QgsFeatureRequest.ALL_ATTRIBUTES in columns:
                self._names = None
            elif self._names is not None:
                self._names |= columns
            if expression.needsGeometry():
                self._geometry = True
            self._expressions[text] = expression
        return ("e", text)

    def needs(self, names=(), geometry: bool = False) -> None:

        if self._names is not None:
            self._names |= {str(name) for name in names}
        self._geometry = self._geometry or geometry

    def add(self, name: str, job):
        self.jobs[name] = job
        return job

    def spec(self) -> dict:

        request = QgsFeatureRequest()
        if self._names is not None:
            request.setSubsetOfAttributes(sorted(self._names), self.fields)
        if not self._geometry:
            request.setFlags(request.flags() | enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
        rows = [job.rows for job in self.jobs.values()]
        if rows and all(count is not None for count in rows):
            request.setLimit(max(rows))
        feedback = background.prime(QgsFeedback())
        if hasattr(request, "setFeedback"):
            request.setFeedback(feedback)
        from .layer_lookup import safe_feature_source
        source, err = safe_feature_source(self._layer)
        if err:
            return err
        return {"source": source, "request": request, "feedback": feedback,
                "jobs": self.jobs, "context": self.context, "expressions": self._expressions,
                "service": self._service()}

    def _service(self) -> dict | None:






        from qgis.core import QgsDataSourceUri

        layer = self._layer
        if layer.providerType() != "arcgisfeatureserver" or layer.subsetString():
            return None
        keys = {job.key for job in self.jobs.values()}
        if len(keys) != 1 or not all(isinstance(job, (Distinct, Frequencies, Nulls)) and not getattr(job, "test", False)
                                     for job in self.jobs.values()):
            return None
        key = next(iter(keys))
        if key[0] != "f":
            return None
        uri = QgsDataSourceUri(layer.source())
        url = str(uri.param("url") or "")
        if not url.startswith(("http://", "https://")) or uri.authConfigId() or uri.hasParam("referer") \
                or "http-header:" in layer.source():
            return None
        field = self.fields.at(key[1])
        kind = type_code(field.type())
        if kind not in _COUNTABLE_TYPES:
            return None
        return {"url": url.rstrip("/"), "field": field.name(), "type": kind}


class _Row:


    __slots__ = ("feature", "values", "context", "expressions")

    def __init__(self, context, expressions):
        self.feature = None
        self.values: dict = {}
        self.context = context
        self.expressions = expressions

    def value(self, key):
        values = self.values
        val = values.get(key, _MISSING)
        if val is not _MISSING:
            return val
        if key[0] == "f":
            val = self.feature[key[1]]
        else:
            self.context.setFeature(self.feature)
            val = self.expressions[key[1]].evaluate(self.context)
        values[key] = val
        return val


def read(spec: dict) -> dict:








    source, request, feedback = spec.pop("source"), spec.pop("request"), spec.pop("feedback")
    service = spec.pop("service", None)
    if service and not background.on_main_thread():
        counts = _service_counts(service)


        caps = [job.counted if isinstance(job, Distinct) else job.rows
                for job in spec["jobs"].values() if isinstance(job, (Distinct, Frequencies))]
        if counts is not None and sum(counts.values()) <= min(caps, default=float("inf")):
            return {name: job.from_counts(counts) for name, job in spec["jobs"].items()}
    if background.on_main_thread():
        return _fetch(spec, source, request, threading.Event())
    cancelled = net.current_cancel_check()
    halted, over, failure, out = threading.Event(), threading.Event(), [], {}

    def reader(source, request, feedback):
        try:
            with background.on_any_failure(failure.append):
                out["facts"] = _fetch(spec, source, request, halted)
        finally:
            over.set()

    background.start_kept_thread(reader, source, request, feedback, name="set_layer_style read")
    if background.stop_came_first(over, cancelled):
        halted.set()
        feedback.cancel()
        return tool_error("Stopped while the layer's rows were read.", "CANCELLED",
                          hint="style_stopped_unchanged")
    if failure:
        raise failure[0]
    return out["facts"]


def _single_field_column(jobs: dict) -> int | None:

    col = None
    for job in jobs.values():
        if type(job) not in _DIRECT_VALUE_JOBS:
            return None
        key = job.key
        if key[0] != "f":
            return None
        if col is None:
            col = key[1]
        elif col != key[1]:
            return None
    return col


def _fetch_categorized(features, feature, col: int, distinct: Distinct, freq: Frequencies,
                       nulls: Nulls, halted_is_set) -> bool:

    next_feature = features.nextFeature
    breathe_every = background.BREATHE_EVERY
    breathe = background.breathe
    seen = distinct.seen
    most = distinct.most
    counted = distinct.counted
    counts = freq.counts
    freq_rows = freq.rows
    scanned = freq.scanned
    null_count = nulls.count
    non_null = _NON_NULL_TYPES
    dist_on = True
    freq_on = True
    index = 0
    while next_feature(feature):
        if (index & 63) == 0 and halted_is_set():
            return False
        value = feature[col]
        kind = type(value)
        if kind is str:
            if dist_on:
                if index >= counted and len(seen) > most:
                    dist_on = False
                elif value not in seen:
                    seen[value] = value
            if freq_on:
                if index >= freq_rows:
                    freq_on = False
                else:
                    counts[value] = counts.get(value, 0) + 1
                    scanned += 1
        elif value is None:
            null_count += 1
            if dist_on:
                if index >= counted and len(seen) > most:
                    dist_on = False
                elif _NULL not in seen:
                    seen[_NULL] = value
            if freq_on:
                if index >= freq_rows:
                    freq_on = False
                else:
                    counts["None"] = counts.get("None", 0) + 1
                    scanned += 1
        elif kind in non_null:
            if dist_on:
                if index >= counted and len(seen) > most:
                    dist_on = False
                elif value not in seen:
                    seen[value] = value
            if freq_on:
                if index >= freq_rows:
                    freq_on = False
                else:
                    text = str(value)
                    counts[text] = counts.get(text, 0) + 1
                    scanned += 1
        else:
            if isinstance(value, QVariant) and value.isNull():
                null_count += 1
            if dist_on:
                if index >= counted and len(seen) > most:
                    dist_on = False
                else:
                    key = _distinct_key(value)
                    if key not in seen:
                        seen[key] = value
            if freq_on:
                if index >= freq_rows:
                    freq_on = False
                else:
                    text = str(value)
                    counts[text] = counts.get(text, 0) + 1
                    scanned += 1
        index += 1
        if index % breathe_every == 0:
            breathe(index)
    freq.scanned = scanned
    nulls.count = null_count
    return True


def _fetch_graduated(features, feature, col: int, doubles: Doubles, nulls: Nulls,
                     halted_is_set) -> bool:

    next_feature = features.nextFeature
    breathe_every = background.BREATHE_EVERY
    breathe = background.breathe
    keep = doubles.keep
    extremes = doubles.extremes
    zero = doubles.zero
    append = doubles.values.append
    low = doubles.low
    high = doubles.high
    null_count = nulls.count
    non_null = _NON_NULL_TYPES
    index = 0
    while next_feature(feature):
        if (index & 63) == 0 and halted_is_set():
            return False
        value = feature[col]
        kind = type(value)
        if kind is float:
            if keep:
                append(value)
            if extremes:
                if low is None:
                    low = high = value
                elif type(low) is float or type(low) is int:
                    if value < low:
                        low = value
                    if value > high:
                        high = value
                else:
                    try:
                        if value < low:
                            low = value
                        if value > high:
                            high = value
                    except TypeError:
                        pass
        elif kind is int:
            if keep:
                append(float(value))
            if extremes:
                if low is None:
                    low = high = value
                elif type(low) is int or type(low) is float:
                    if value < low:
                        low = value
                    if value > high:
                        high = value
                else:
                    try:
                        if value < low:
                            low = value
                        if value > high:
                            high = value
                    except TypeError:
                        pass
        elif value is None:
            null_count += 1
            if keep and zero:
                append(0.0)
        else:
            if keep:
                number = qt_double(value, zero)
                if number is not None:
                    append(number)
            val_null = kind not in non_null and isinstance(value, QVariant) and value.isNull()
            if val_null:
                null_count += 1
            elif extremes:
                try:
                    if low is None or value < low:
                        low = value
                    if high is None or value > high:
                        high = value
                except TypeError:
                    pass
        index += 1
        if index % breathe_every == 0:
            breathe(index)
    doubles.low = low
    doubles.high = high
    nulls.count = null_count
    return True


def _fetch(spec: dict, source, request, halted) -> dict:





    jobs = spec["jobs"]
    features = None
    try:
        for job in jobs.values():
            job.start()
        features = source.getFeatures(request)
        feature = QgsFeature()
        active = list(jobs.values())
        next_feature = features.nextFeature
        halted_is_set = halted.is_set
        breathe_every = background.BREATHE_EVERY
        breathe = background.breathe
        shared_col = _single_field_column(jobs)
        index = 0
        if shared_col is not None:
            by_type = {type(job): job for job in active} if len(active) in (2, 3) else {}
            if (len(active) == 3 and len(by_type) == 3
                    and Distinct in by_type and Frequencies in by_type and Nulls in by_type
                    and not by_type[Nulls].test):
                if not _fetch_categorized(features, feature, shared_col,
                                          by_type[Distinct], by_type[Frequencies], by_type[Nulls],
                                          halted_is_set):
                    return {}
            elif (len(active) == 2 and len(by_type) == 2
                    and Doubles in by_type and Nulls in by_type
                    and not by_type[Nulls].test):
                if not _fetch_graduated(features, feature, shared_col,
                                        by_type[Doubles], by_type[Nulls], halted_is_set):
                    return {}
            else:
                takes = [job.take_value for job in active]
                while takes and next_feature(feature):
                    if (index & 63) == 0 and halted_is_set():
                        return {}
                    value = feature[shared_col]
                    if len(takes) == 1:
                        if not takes[0](index, value):
                            break
                    else:
                        kept = None
                        for pos, take_fn in enumerate(takes):
                            if take_fn(index, value):
                                if kept is not None:
                                    kept.append(take_fn)
                            elif kept is None:
                                kept = takes[:pos]
                        if kept is not None:
                            takes = kept
                            if not takes:
                                break
                    index += 1
                    if index % breathe_every == 0:
                        breathe(index)
        else:
            row = _Row(spec["context"], spec["expressions"])
            row.feature = feature
            values_clear = row.values.clear
            while active and next_feature(feature):
                if (index & 63) == 0 and halted_is_set():
                    return {}
                values_clear()
                if len(active) == 1:
                    if not active[0].take(index, row):
                        break
                else:
                    kept = None
                    for pos, job in enumerate(active):
                        if job.take(index, row):
                            if kept is not None:
                                kept.append(job)
                        elif kept is None:
                            kept = active[:pos]
                    if kept is not None:
                        active = kept
                        if not active:
                            break
                index += 1
                if index % breathe_every == 0:
                    breathe(index)
        if halted.is_set():
            return {}
        return {name: job.result() for name, job in jobs.items()}
    finally:
        for job in jobs.values():
            with contextlib.suppress(Exception):
                job.finish()
        if features is not None:
            with contextlib.suppress(Exception):
                features.close()




_COUNTABLE_TYPES = frozenset({10, 2, 4, 6})
_SERVICE_TIMEOUT_S = 30
_SERVICE_MAX_BYTES = 16 * 1024 * 1024


def _service_counts(service: dict) -> dict | None:



    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    try:
        described = _arcgis_describe(service["url"], None)
    except net.FetchCancelled:
        raise
    if not isinstance(described, dict) or "error" in described:
        return None
    oid = described.get("objectIdField") or next(
        (f.get("name") for f in described.get("fields") or [] if f.get("type") == "esriFieldTypeOID"), None)
    if not oid or not ((described.get("advancedQueryCapabilities") or {}).get("supportsStatistics")
                       or described.get("supportsStatistics")):
        return None
    field = service["field"]
    query = {"where": "1=1", "groupByFieldsForStatistics": field, "returnGeometry": "false", "f": "json",
             "outStatistics": json.dumps([{"statisticType": "count", "onStatisticField": oid,
                                           "outStatisticFieldName": "terralab_n"}])}
    request = urllib.request.Request(f"{service['url']}/query?{urllib.parse.urlencode(query)}",
                                     headers={"Accept": "application/json"})
    try:
        payload = json.loads(net.fetch(request, timeout=_SERVICE_TIMEOUT_S, max_bytes=_SERVICE_MAX_BYTES,
                                       total_timeout=_SERVICE_TIMEOUT_S * 2).body)
    except net.FetchCancelled:
        raise
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if not isinstance(payload, dict) or "error" in payload or payload.get("exceededTransferLimit"):
        return None
    counts: dict = {}
    for feature in payload.get("features") or []:
        attributes = feature.get("attributes") or {}
        lowered = {str(name).lower(): value for name, value in attributes.items()}
        value, rows = lowered.get(field.lower(), _NULL), lowered.get("terralab_n")
        if value is _NULL or not isinstance(rows, int):
            return None
        if value is not None:
            kind = service["type"]
            try:
                value = str(value) if kind == 10 else int(value) if kind in (2, 4) else float(value)
            except (TypeError, ValueError):
                return None
        counts[value] = counts.get(value, 0) + rows
    return counts


class _Job:
    rows: int | None = None

    def from_counts(self, counts: dict):

        raise NotImplementedError

    def start(self) -> None:
        pass

    def finish(self) -> None:
        pass

    def take(self, index: int, row: _Row) -> bool:

        raise NotImplementedError

    def result(self):
        raise NotImplementedError


class Distinct(_Job):






    def __init__(self, key, most: int, counted: int):
        self.key, self.most, self.counted = key, most, counted
        self.seen: dict = {}

    def take_value(self, index, value):
        if index >= self.counted and len(self.seen) > self.most:
            return False
        seen = self.seen
        if type(value) in _NON_NULL_TYPES:
            if value not in seen:
                seen[value] = value
        else:
            key = _distinct_key(value)
            if key not in seen:
                seen[key] = value
        return True

    def take(self, index, row):
        if index >= self.counted and len(self.seen) > self.most:
            return False
        return self.take_value(index, row.value(self.key))

    def result(self):
        return list(self.seen.values())

    def from_counts(self, counts):
        return list(counts)


class Frequencies(_Job):


    def __init__(self, key, rows: int):
        self.key, self.rows = key, rows
        self.counts: dict = {}
        self.scanned = 0

    def take_value(self, index, value):
        if index >= self.rows:
            return False
        text = value if type(value) is str else str(value)
        counts = self.counts
        counts[text] = counts.get(text, 0) + 1
        self.scanned += 1
        return True

    def take(self, index, row):
        if index >= self.rows:
            return False
        return self.take_value(index, row.value(self.key))

    def result(self):
        return {"counts": self.counts, "scanned": self.scanned}

    def from_counts(self, counts):
        return {"counts": {("NULL" if value is None else str(value)): rows for value, rows in counts.items()},
                "scanned": sum(counts.values())}


class Values(_Job):


    def __init__(self, key, rows: int):
        self.key, self.rows = key, rows
        self.values: list = []
        self.scanned = 0

    def take(self, index, row):
        if index >= self.rows:
            return False
        self.scanned += 1
        value = row.value(self.key)
        if value is None or (hasattr(value, "isNull") and value.isNull()) or str(value) == "NULL":
            return True
        self.values.append(value)
        return True

    def result(self):
        return {"values": self.values, "scanned": self.scanned}


class Numbers(_Job):


    def __init__(self, key, rows: int, number):
        self.key, self.rows, self.number = key, rows, number
        self.values: list = []

    def take_value(self, index, value):
        if index >= self.rows:
            return False
        number = self.number(value)
        if number is not None:
            self.values.append(number)
        return True

    def take(self, index, row):
        if index >= self.rows:
            return False
        return self.take_value(index, row.value(self.key))

    def result(self):
        return self.values


class Doubles(_Job):









    def __init__(self, key, values: bool, extremes: bool, null_reads_zero: bool = False):
        self.key, self.keep, self.extremes, self.zero = key, values, extremes, null_reads_zero
        self.values: list = []
        self.low = self.high = None

    def take_value(self, index, value):
        kind = type(value)
        if kind is float:
            if self.keep:
                self.values.append(value)
            if self.extremes:
                low = self.low
                if low is None:
                    self.low = self.high = value
                elif type(low) is float or type(low) is int:
                    if value < low:
                        self.low = value
                    if value > self.high:
                        self.high = value
                else:
                    try:
                        if value < low:
                            self.low = value
                        if value > self.high:
                            self.high = value
                    except TypeError:
                        pass
            return True
        if kind is int:
            if self.keep:
                self.values.append(float(value))
            if self.extremes:
                low = self.low
                if low is None:
                    self.low = self.high = value
                elif type(low) is int or type(low) is float:
                    if value < low:
                        self.low = value
                    if value > self.high:
                        self.high = value
                else:
                    try:
                        if value < low:
                            self.low = value
                        if value > self.high:
                            self.high = value
                    except TypeError:
                        pass
            return True
        if self.keep:
            number = qt_double(value, self.zero)
            if number is not None:
                self.values.append(number)
        if self.extremes and not is_null(value):
            try:
                if self.low is None or value < self.low:
                    self.low = value
                if self.high is None or value > self.high:
                    self.high = value
            except TypeError:
                pass
        return True

    def take(self, index, row):
        return self.take_value(index, row.value(self.key))

    def result(self):
        low = 0.0 if self.low is None else (qt_double(self.low) or 0.0)
        high = 0.0 if self.high is None else (qt_double(self.high) or 0.0)
        return {"values": self.values if self.keep else None, "min": low, "max": high}


class Nulls(_Job):




    def __init__(self, key, test: bool):
        self.key, self.test = key, test
        self.count = 0

    def take_value(self, index, value):
        if self.test:
            if not is_null(value) and bool(value):
                self.count += 1
        elif value is None or (
            type(value) not in _NON_NULL_TYPES and isinstance(value, QVariant) and value.isNull()
        ):
            self.count += 1
        return True

    def take(self, index, row):
        return self.take_value(index, row.value(self.key))

    def result(self):
        return self.count

    def from_counts(self, counts):
        return counts.get(None, 0)


class LabelVotes(_Job):


    def __init__(self, key, label_key, rows: int):
        self.key, self.label_key, self.rows = key, label_key, rows
        self.votes: dict = {}
        self.scanned = 0

    def take(self, index, row):
        if index >= self.rows:
            return False
        self.scanned += 1
        label = row.value(self.label_key)
        if label is not None and str(label) != "NULL" and str(label).strip():
            bucket = self.votes.setdefault(str(row.value(self.key)), {})
            text = str(label).strip()
            bucket[text] = bucket.get(text, 0) + 1
        return True

    def result(self):
        return {"votes": self.votes, "scanned": self.scanned}


class ColourVotes(_Job):







    def __init__(self, key, rows: int, colour_of, renderer=None, context=None, fields=None):
        self.key, self.rows, self.colour_of = key, rows, colour_of
        self.renderer, self.context, self.fields = renderer, context, fields
        self.votes: dict = {}
        self.values: dict = {}
        self.blank: dict = {}
        self.scanned = self.no_value = self.unreadable = 0
        self.started = False

    def start(self):
        if self.renderer is not None:
            self.renderer.startRender(self.context, self.fields)
            self.started = True

    def finish(self):
        if self.started:
            self.started = False
            self.renderer.stopRender(self.context)

    def take(self, index, row):
        if index >= self.rows:
            return False
        self.scanned += 1
        value = row.value(self.key)
        colour = self.colour_of(row)
        if value is None or str(value) == "NULL":
            self.no_value += 1
            bucket = self.blank
        else:
            text = str(value)
            bucket = self.votes.get(text)
            if bucket is None:
                bucket = self.votes[text] = {}
                self.values[text] = value
        if colour is None:
            self.unreadable += 1
        else:
            bucket[colour] = bucket.get(colour, 0) + 1
        return True

    def result(self):
        return {"votes": self.votes, "values": self.values, "blank": self.blank, "scanned": self.scanned,
                "no_value": self.no_value, "unreadable": self.unreadable}


class MinMax(_Job):



    def __init__(self, key):
        self.key = key
        self.low = self.high = None

    def take_value(self, index, value):
        kind = type(value)
        if kind is float or kind is int:
            number = value if kind is float else float(value)
        elif not is_null(value):
            number = float(value)
        else:
            return True
        if self.low is None or number < self.low:
            self.low = number
        if self.high is None or number > self.high:
            self.high = number
        return True

    def take(self, index, row):
        return self.take_value(index, row.value(self.key))

    def result(self):
        return self.low, self.high


class Largest(_Job):


    def __init__(self, key, rows: int):
        self.key, self.rows = key, rows
        self.largest = 0.0

    def take(self, index, row):
        if index >= self.rows:
            return False
        value = as_float(row.value(self.key))
        if value is None:
            return True
        if value > self.largest:
            self.largest = value
        return True

    def result(self):
        return self.largest


class Touching(_Job):











    def __init__(self, key):
        self.key = key
        self.features: dict = {}
        self.classes: dict = {}
        self.budget = None

    def start(self):
        self.budget = VertexBudget()

    def take(self, index, row):
        if self.features is None:
            return False
        feature = row.feature
        geometry = feature.geometry()
        if geometry.isEmpty():
            return True
        if self.budget.oversize(geometry) is not None or self.budget.exhausted():
            self.features = None
            return False
        box = geometry.boundingBox()
        self.classes[feature.id()] = str(row.value(self.key))
        self.features[feature.id()] = (QgsGeometry(geometry),
                                       (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))
        return True

    def result(self):



        if self.features is None:
            return None
        boxes = sorted(self.features.items(), key=lambda item: item[1][1][0])
        pairs = set()
        classes = self.classes
        budget = self.budget
        for i, (fid, (geometry, (_x0, y0, x1, y1))) in enumerate(boxes):
            a = classes[fid]
            engine = None
            for other, (other_geometry, (ox0, oy0, _ox1, oy1)) in boxes[i + 1:]:
                if ox0 > x1:
                    break
                if oy0 > y1 or oy1 < y0:
                    continue
                b = classes[other]
                if a == b:
                    continue
                pair = (a, b) if fid < other else (b, a)
                if pair in pairs:
                    continue
                if budget.exhausted() == "time":
                    return None
                if engine is None:
                    const = geometry.constGet()
                    if const is not None:
                        engine = QgsGeometry.createGeometryEngine(const)
                        engine.prepareGeometry()
                other_const = other_geometry.constGet() if engine is not None else None
                touches = (engine.intersects(other_const) if other_const is not None
                           else geometry.intersects(other_geometry))
                if touches:
                    pairs.add(pair)
        return pairs


_DIRECT_VALUE_JOBS = frozenset({Distinct, Frequencies, Numbers, Doubles, Nulls, MinMax})
