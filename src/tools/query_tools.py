# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



from __future__ import annotations

import contextlib
import json
import math
import re
import struct
import threading
import time
from array import array

from qgis.core import (
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsExpressionNodeBetweenOperator,
    QgsExpressionNodeBinaryOperator,
    QgsExpressionNodeColumnRef,
    QgsExpressionNodeCondition,
    QgsExpressionNodeFunction,
    QgsExpressionNodeInOperator,
    QgsExpressionNodeLiteral,
    QgsExpressionNodeUnaryOperator,
    QgsFeature,
    QgsFeatureRequest,
    QgsFeedback,
    QgsGeometry,
    QgsJsonUtils,
    QgsProject,
    QgsRasterLayer,
    QgsRasterRange,
    QgsStatisticalSummary,
    QgsStringStatisticalSummary,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt

from ..core import background, ground, limits, net
from ..core.background import run_on_main_thread
from ..core.context_layers import crs_units
from ..core.crs_ref import crs_ref
from ..core.feature_requests import feature_request, first_feature
from ..core.geometry_budget import VertexBudget
from ..core.layer_order import feature_count_of, is_web_vector, source_gone
from ..core.logger import log_debug
from ..core.policy import MAX_LIST_CHARS
from ..core.qt_compat import enum_member
from ..core.tool_registry import coded_fact, tool_error
from ..core.vsi import PERSISTENT_OPTIONS, streamed_in_place, streamed_size, thread_options
from . import columnar_stats, vector_write
from ._layers import invalid_layer_error, layer_not_found, loaded_feature_count, resolve_layer, source_gone_error
from .layer_lookup import (
    _field_not_found_error,
    _jsonable_value,
    extent_block,
    require_raster,
    require_vector,
    safe_feature_source,
)
from .postconditions import sampled_invalid_geometries
from .project_tools import _is_remote_vector, filter_facts, is_remote_raster





STATS_CHUNK = 20_000







_SCAN_PERMITS = threading.BoundedSemaphore(1)


_SCAN_WAIT_S = 240.0












_SPATIAL_PREDICATES = frozenset({
    "intersects", "within", "contains", "overlaps", "touches", "crosses", "disjoint",
    "overlay_intersects", "overlay_within", "overlay_contains", "overlay_touches",
    "overlay_crosses", "overlay_disjoint", "overlay_equals",
})




_PREDICATE_HINT = {
    "intersects": coded_fact(hint="predicate_intersects"),
    "within": coded_fact(hint="predicate_within"),
    "contains": coded_fact(hint="predicate_contains"),
    "overlaps": coded_fact(hint="predicate_overlaps"),
    "touches": coded_fact(hint="predicate_touches"),
    "crosses": coded_fact(hint="predicate_crosses"),
    "disjoint": coded_fact(hint="predicate_disjoint"),
}



_PREDICATE_ALTERNATIVE = {"intersects": "within", "touches": "within", "overlaps": "within",
                          "crosses": "within", "within": "intersects"}



_COUNT_SCAN_MAX = 200_000
_COUNT_BUDGET_S = 0.3


def _count_matching(layer, expression: str) -> tuple:






    from qgis.core import QgsExpressionContext, QgsExpressionContextUtils

    expr = QgsExpression(expression)
    if expr.hasParserError():
        return 0, False
    request = QgsFeatureRequest()
    request.setFilterExpression(expression)
    context = QgsExpressionContext()
    context.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    request.setExpressionContext(context)
    try:
        columns = list(expr.referencedColumns())



        if not expr.needsGeometry():
            request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
        if "*" not in columns:
            request.setSubsetOfAttributes(columns, layer.fields())
    except Exception as exc:  # noqa: BLE001
        log_debug(f"_count_matching: narrowing the request failed: {exc}")
    deadline = time.monotonic() + _COUNT_BUDGET_S
    counted = 0
    iterator = layer.getFeatures(request)
    try:
        for counted, _feature in enumerate(iterator, start=1):
            if counted >= _COUNT_SCAN_MAX:
                return counted, False
            if counted % 1024 == 0 and time.monotonic() > deadline:
                return counted, False
    except Exception:  # noqa: BLE001
        return counted, False
    finally:
        try:
            iterator.close()
        except Exception:  # nosec B110
            pass
    return counted, True


def _swapped_predicate(expression: str, before: str, after: str):






    swapped, hits = re.subn(rf"\b{before}\s*\(", f"{after}(", str(expression or ""), flags=re.IGNORECASE)
    if not hits:
        return None
    return None if QgsExpression(swapped).hasParserError() else swapped


def _spatial_rule(expression: str, expr) -> tuple:




    try:
        used = _SPATIAL_PREDICATES.intersection(name.lower() for name in expr.referencedFunctions())
    except Exception:  # noqa: BLE001
        return None, None, None
    if not used:
        return None, None, None
    predicate = next((name for name in ("within", "intersects", "contains", "overlaps",
                                        "touches", "crosses", "disjoint") if name in used), min(used))
    other = _PREDICATE_ALTERNATIVE.get(predicate) if len(used) == 1 else None
    swapped = _swapped_predicate(expression, predicate, other) if other else None
    return predicate, other, swapped


def _spatial_criterion(layer, expression: str, expr, exact: bool, count_other=None) -> dict:







    predicate, other, swapped = _spatial_rule(expression, expr)
    if predicate is None:
        return {}
    criterion = {"predicate": predicate, "counts": predicate,
                 **_PREDICATE_HINT.get(predicate, {})}
    if other and exact:
        if swapped:
            counter = count_other or (lambda text: _count_matching(layer, text))
            alternative, alternative_exact = counter(swapped)
            if alternative_exact:
                criterion["under_" + other] = alternative
                criterion["under_" + other + "_counts"] = other
                other_fact = _PREDICATE_HINT.get(other, {})
                if other_fact.get("hint"):
                    criterion["under_" + other + "_hint"] = other_fact["hint"]

    criterion["note_hint"] = "spatial_count_rule"
    return {"criterion": criterion}




_SCAN_WHOLE_BYTES = 16 * int(PERSISTENT_OPTIONS["CPL_VSIL_CURL_CHUNK_SIZE"])
_SCAN_ON_WORKER_BYTES = 64 * 1048576


def _get_features_off_main(layer_args: dict) -> bool:







    layer = resolve_layer(str((layer_args or {}).get("layer_name") or ""))
    return isinstance(layer, QgsVectorLayer)


def _features_plan(args: dict, for_worker: bool = False) -> dict:






    layer, error = require_vector(args["layer_name"])
    if error:
        return error

    limit = max(int(args.get("limit", 100) or 100), 1)
    offset = max(int(args.get("offset", 0) or 0), 0)
    include_geometry = bool(args.get("include_geometry", False))

    available = {f.name() for f in layer.fields()}
    names = [f.name() for f in layer.fields()]
    fields_arg = args.get("fields")
    missing: list = []
    columns: list = [(name, None) for name in names]
    computed: dict = {}
    not_parsed: dict = {}
    if isinstance(fields_arg, list) and fields_arg:





        columns = []
        for item in fields_arg:
            text = str(item)
            if text in available:
                columns.append((text, None))
                continue
            named = layer.fields().lookupField(text)
            if named >= 0:


                real = layer.fields().at(named).name()
                if (real, None) not in columns:
                    columns.append((real, None))
                continue
            if text.strip() == "*":


                columns.extend((name, None) for name in names if (name, None) not in columns)
                continue
            parsed = None if text.isidentifier() else QgsExpression(text)
            if parsed is not None and parsed.hasParserError():
                not_parsed[text] = parsed.parserErrorString()
            elif parsed is not None and all(column == QgsFeatureRequest.ALL_ATTRIBUTES
                                            or layer.fields().lookupField(column) >= 0
                                            for column in parsed.referencedColumns()):
                columns.append((text, parsed))
                computed.update(ground.expression_measurement(parsed, layer).get("measurement") or {})
                continue
            missing.append(text)
        if not columns:
            return {**tool_error(f"None of the requested fields exist: {fields_arg}", "INVALID_ARGS"),
                    "fields": names, **({"not_parsed": not_parsed} if not_parsed else {})}
        names = [name for name, parsed in columns if parsed is None]
    expressions = [parsed for _name, parsed in columns if parsed is not None]

    request = QgsFeatureRequest()
    expression = args.get("expression")
    expr = None








    streamed = streamed_size(layer) if expression and streamed_in_place(layer) else None
    scanned_on_worker = for_worker and streamed is not None and streamed <= _SCAN_ON_WORKER_BYTES
    if expression and streamed_in_place(layer) and (streamed is None or streamed > _SCAN_WHOLE_BYTES) \
            and not scanned_on_worker:
        size = f" ({streamed / 1048576:.1f} MB)" if streamed else ""
        return tool_error(
            f"'{layer.name()}' is read over HTTP where it is published{size}, so filtering it "
            "scans the whole file across the network instead of reading its index.",
            "INVALID_ARGS", hint="streamed_filter_scan", layer=layer.name())
    if expression:
        from qgis.core import QgsExpressionContext, QgsExpressionContextUtils
        expr = QgsExpression(expression)
        if expr.hasParserError():
            return tool_error(f"Invalid expression: {expr.parserErrorString()}", "INVALID_ARGS")
        request.setFilterExpression(expression)





        ctx = QgsExpressionContext()
        ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        request.setExpressionContext(ctx)



    order_by = str(args.get("order_by") or "").strip()
    order_expr = None
    if args.get("descending") and not order_by:
        return tool_error("descending sorts by order_by, and the call gives none.", "INVALID_ARGS",
                          hint="query_descending_needs_order_by")
    if order_by:
        named = layer.fields().lookupField(order_by)
        if named >= 0:


            order_by = QgsExpression.quotedColumnRef(layer.fields().at(named).name())
        order_expr = QgsExpression(order_by)
        if order_expr.hasParserError():
            return tool_error(f"Invalid order_by: {order_expr.parserErrorString()}", "INVALID_ARGS")
        descending = bool(args.get("descending"))
        request.setOrderBy(QgsFeatureRequest.OrderBy([
            QgsFeatureRequest.OrderByClause(order_by, not descending, False)
        ]))

    native_offset = hasattr(request, "setOffset")
    if native_offset:
        request.setOffset(offset)
        request.setLimit(limit + 1)
    else:
        request.setLimit(offset + limit + 1)

    if expressions:
        from qgis.core import QgsExpressionContext, QgsExpressionContextUtils


        plan_context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        for column in expressions:
            column.prepare(plan_context)
    plan = {"layer": layer, "layer_name": layer.name(), "names": names, "missing": missing,
            "columns": columns, "computed": computed, "not_parsed": not_parsed,
            "column_context": plan_context if expressions else None,
            "geometry_columns": any(column.needsGeometry() for column in expressions), "eval_errors": {},
            "limit": limit, "offset": offset, "include_geometry": include_geometry,
            "native_offset": native_offset, "request": request, "expression": expression, "expr": expr,
            "all_fields": [f.name() for f in layer.fields()],
            "indices": {name: layer.fields().indexOf(name) for name, parsed in columns if parsed is None},
            "geometry_crs": crs_ref(layer.crs()),
            "filter_facts": filter_facts(layer)}
    if order_by:
        plan["ordered_by"] = {"expression": order_by, "descending": bool(args.get("descending"))}
    if not for_worker:
        return plan
    needed = list(names)
    needs_geometry = include_geometry or plan["geometry_columns"]
    for column in expressions:
        referenced = list(column.referencedColumns())
        needed = None if needed is None or QgsFeatureRequest.ALL_ATTRIBUTES in referenced else needed + referenced
    if expr is not None:
        columns = list(expr.referencedColumns())
        needed = None if needed is None or "*" in columns else needed + columns
        needs_geometry = needs_geometry or expr.needsGeometry()
        plan["count_request"] = _count_request(layer, expression, request.expressionContext(), expr)
        swapped = _spatial_rule(expression, expr)[2] if not _is_remote_vector(layer) else None
        if swapped:
            plan["other_count_request"] = _count_request(layer, swapped, request.expressionContext(),
                                                         QgsExpression(swapped))
    if not _is_remote_vector(layer):

        plan["total"] = loaded_feature_count(layer, layer.featureCount())
    if order_expr is not None:
        columns = list(order_expr.referencedColumns())
        needed = None if needed is None or "*" in columns else needed + columns
        needs_geometry = needs_geometry or order_expr.needsGeometry()

    if not needs_geometry:
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    if needed is not None:
        request.setSubsetOfAttributes(sorted(set(needed)), layer.fields())
    from .layer_lookup import safe_feature_source
    source, err = safe_feature_source(layer)
    if err:
        return err
    feedback = background.prime(QgsFeedback())
    if hasattr(request, "setFeedback"):
        request.setFeedback(feedback)
    plan.update(source=source, feedback=feedback)
    plan.pop("layer")
    return plan


def _count_request(layer, expression: str, context, expr):

    request = QgsFeatureRequest()
    request.setFilterExpression(expression)
    request.setExpressionContext(context)
    columns = list(expr.referencedColumns())

    if not expr.needsGeometry():
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
    if "*" not in columns:
        request.setSubsetOfAttributes(columns, layer.fields())
    request.setLimit(_COUNT_SCAN_MAX)
    return request


def _page_rows(features, plan: dict, halted=None) -> tuple:

    collected = []
    size = 0
    over_budget = False
    native_offset = plan["native_offset"]
    offset = plan["offset"]
    context = plan["column_context"]
    include_geometry = plan["include_geometry"]
    eval_errors = plan["eval_errors"]
    plain_cols = [(name, plan["indices"][name]) for name, expr in plan["columns"] if expr is None]
    expr_cols = [(name, expr) for name, expr in plan["columns"] if expr is not None]
    encode_value = QgsJsonUtils.encodeValue
    json_loads = json.loads
    json_dumps = json.dumps
    isfinite = math.isfinite
    def _iter_feats(it):
        nxt = getattr(it, "nextFeature", None)
        if nxt is not None:
            buf = QgsFeature()
            while nxt(buf):
                yield buf
        else:
            yield from it

    for i, feat in enumerate(_iter_feats(features)):
        if halted is not None and halted.is_set():
            break
        if not native_offset and i < offset:
            continue
        row = {"_fid": feat.id()}
        attributes = feat.attributes()
        n_attrs = len(attributes)
        for name, index in plain_cols:





            value = attributes[index] if 0 <= index < n_attrs else None


            val_type = type(value)
            if value is None or val_type is str or val_type is int or val_type is bool or (
                    val_type is float and isfinite(value)):
                row[name] = value
            else:
                encoded = encode_value(value)
                try:
                    row[name] = json_loads(encoded) if encoded else _jsonable_value(value)
                except ValueError:
                    row[name] = _jsonable_value(value)
        if expr_cols:
            if context is not None:
                context.setFeature(feat)
            for name, expr in expr_cols:
                row[name] = _jsonable_value(expr.evaluate(context))
                if expr.hasEvalError():
                    eval_errors.setdefault(name, expr.evalErrorString())
        if include_geometry:
            geom = feat.geometry()
            row["_wkt"] = None if (geom is None or geom.isNull()) else geom.asWkt(6)




        size += len(json_dumps(row, default=str))
        if collected and size > MAX_LIST_CHARS:
            over_budget = True
            break
        collected.append(row)
    return collected, over_budget


def _features_result(plan: dict, collected: list, over_budget: bool, total, count, criterion: dict) -> dict:

    limit, offset = plan["limit"], plan["offset"]
    fetched = len(collected)
    features = collected[:limit]
    result = {"layer": plan["layer_name"], "count": len(features), "offset": offset, "features": features}

    if isinstance(total, int) and total >= 0:
        result["layer_feature_count"] = total
    result.update(plan.get("filter_facts") or {})
    if plan.get("ordered_by"):
        result["ordered_by"] = plan["ordered_by"]
    if count is not None:
        matched, exact = count
        result["matched" if exact else "matched_at_least"] = matched
        result["count_is"] = ("rows in this page; 'matched' is how many features the expression selects in "
                              "the whole layer")
        result.update(criterion)
    if plan["missing"]:
        result["fields_not_found"] = plan["missing"]
        result["fields"] = plan["all_fields"]
    if plan["include_geometry"] or plan["geometry_columns"]:
        result["geometry_crs"] = plan["geometry_crs"]
    if plan["computed"]:
        result["measurement"] = plan["computed"]
    if plan["not_parsed"]:
        result["not_parsed"] = plan["not_parsed"]
    if plan["eval_errors"]:
        result["evaluation_errors"] = plan["eval_errors"]
    if over_budget or fetched > limit:
        result["next_offset"] = offset + len(features)
        result["more_available"] = True
    if over_budget:
        result["page_limited_by"] = f"{MAX_LIST_CHARS} characters."
        result["page_limited_by_hint"] = "page_limited"
    return result


def _get_features(args: dict) -> dict:
    if not background.on_main_thread():

        return _get_features_off_thread(args)
    plan = _features_plan(args)
    if "_error" in plan:
        return plan
    layer = plan["layer"]
    collected, over_budget = _page_rows(layer.getFeatures(plan["request"]), plan)
    count = criterion = None
    if plan["expression"]:


        if not over_budget and len(collected) <= plan["limit"] and (plan["offset"] == 0 or collected):
            count = (plan["offset"] + len(collected), True)
        else:
            count = _count_matching(layer, plan["expression"])
        criterion = _spatial_criterion(layer, plan["expression"], plan["expr"], count[1])
    return _features_result(plan, collected, over_budget, loaded_feature_count(layer, layer.featureCount()),
                            count, criterion or {})












_REMOTE_COUNT_BUDGET_S = 20.0


def _get_features_off_thread(args: dict) -> dict:
    cancelled = net.current_cancel_check()
    plan = run_on_main_thread(_features_plan, args, True, timeout=60)
    if "_error" in plan:
        return plan
    out: dict = {}
    halted, over, failure = threading.Event(), threading.Event(), []

    def reader(source, request, count_request, feedback):
        try:
            with background.on_any_failure(failure.append):
                features = source.getFeatures(request)
                try:
                    out["page"] = _page_rows(features, plan, halted)
                finally:
                    features.close()
                if count_request is not None and not halted.is_set():
                    collected_rows, was_over_budget = out["page"]
                    if (not was_over_budget and len(collected_rows) <= plan["limit"]
                            and (plan["offset"] == 0 or collected_rows)):
                        out["count"] = (plan["offset"] + len(collected_rows), True)
                    else:
                        out["count"] = _count_source(source, count_request, halted)
                    other = plan.get("other_count_request")
                    if other is not None and out["count"][1] and not halted.is_set():
                        out["other"] = _count_source(source, other, halted)
        finally:
            over.set()

    background.start_kept_thread(reader, plan.pop("source"), plan["request"], plan.get("count_request"),
                                 plan["feedback"], name="get_features read")
    if background.stop_came_first(over, cancelled):
        halted.set()
        plan["feedback"].cancel()
        return tool_error("Stopped while the features were read from the service.", "CANCELLED")
    if failure:
        raise failure[0]
    collected, over_budget = out.get("page", ([], False))


    criterion = {}
    if plan["expression"]:
        exact = "other" in out
        criterion = _spatial_criterion(None, plan["expression"], plan["expr"], exact,
                                       count_other=lambda _text: out["other"])
    return _features_result(plan, collected, over_budget, plan.get("total"), out.get("count"), criterion)


def _count_source(source, request, halted) -> tuple:

    deadline = time.monotonic() + _REMOTE_COUNT_BUDGET_S
    counted = 0
    features = source.getFeatures(request)
    try:
        nxt = getattr(features, "nextFeature", None)
        if nxt is not None:
            buf = QgsFeature()
            while nxt(buf):
                counted += 1
                if counted >= _COUNT_SCAN_MAX:
                    return counted, False
                if counted & 1023 == 0 and (halted.is_set() or time.monotonic() > deadline):
                    return counted, False
        else:
            for counted, _feature in enumerate(features, start=1):
                if counted >= _COUNT_SCAN_MAX:
                    return counted, False
                if counted & 1023 == 0 and (halted.is_set() or time.monotonic() > deadline):
                    return counted, False
    finally:
        features.close()
    return counted, True


def _evaluate_expression(args: dict) -> dict:
    from qgis.core import QgsExpressionContext, QgsExpressionContextUtils

    expression = args.get("expression")
    if not expression:
        return tool_error("expression is required", "INVALID_ARGS")
    expr = QgsExpression(expression)
    if expr.hasParserError():
        return tool_error(f"Expression parser error: {expr.parserErrorString()}", "INVALID_ARGS")

    ctx = QgsExpressionContext()
    layer = None
    layer_name = args.get("layer_name")
    if layer_name:
        layer = resolve_layer(layer_name)
        if not layer:
            return layer_not_found(layer_name)
        invalid = invalid_layer_error(layer)
        if invalid is not None:
            return invalid
        ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    else:
        ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(None))

    measurement = ground.expression_measurement(expr, layer)
    expr.prepare(ctx)
    feature_id = args.get("feature_id")
    is_vector = isinstance(layer, QgsVectorLayer)
    needs_feature = _needs_feature(expr)



    if is_vector and feature_id is not None:
        request = feature_request(expression=expr, fields=layer.fields()).setFilterFid(int(feature_id))
        feat = first_feature(layer, request)
        if feat is None or not feat.isValid():



            if int(feature_id) <= 0 and not needs_feature:
                value = expr.evaluate(ctx)
                if expr.hasEvalError():
                    return tool_error(f"Expression evaluation error: {expr.evalErrorString()}", "INVALID_ARGS")
                return {"expression": expression, "layer": layer.name(), "result": _jsonable_value(value),
                        "note": "evaluated in the layer scope, no feature: an aggregate over the whole layer",
                        **measurement}
            first = first_feature(layer, feature_request(attributes=[], geometry=False, limit=1))
            hint = f"; ids start at {first.id()}" if first is not None and first.isValid() else ""
            return tool_error(f"No feature with id {feature_id} in '{layer.name()}'{hint}", "INVALID_ARGS",
                              hint="expression_feature_missing", layer=layer.name())
        ctx.setFeature(feat)
        value = expr.evaluate(ctx)
        if expr.hasEvalError():
            return tool_error(f"Expression evaluation error: {expr.evalErrorString()}", "INVALID_ARGS")
        return {"expression": expression, "feature_id": int(feature_id), "result": _jsonable_value(value),
                **measurement}

    if is_vector and needs_feature:
        limit = args.get("limit", 10)
        try:
            limit = max(1, min(int(limit), 1000))
        except (TypeError, ValueError):
            limit = 10
        results = []
        request = feature_request(expression=expr, fields=layer.fields(), limit=limit)
        for feat in layer.getFeatures(request):
            ctx.setFeature(feat)
            value = expr.evaluate(ctx)
            if expr.hasEvalError():
                return tool_error(f"Expression evaluation error on feature {feat.id()}: {expr.evalErrorString()}",
                                  "INVALID_ARGS")
            results.append({"feature_id": feat.id(), "result": _jsonable_value(value)})
        return {
            "expression": expression,
            "per_feature": True,
            "evaluated": len(results),
            "feature_count": feature_count_of(layer),
            "results": results,
            **measurement,
            "_note": "Expression references geometry/fields, so it is evaluated per feature.",
            "_note_hint": "expression_per_feature",
        }

    value = expr.evaluate(ctx)
    if expr.hasEvalError():
        return tool_error(f"Expression evaluation error: {expr.evalErrorString()}", "INVALID_ARGS")
    out = {"expression": expression, "result": _jsonable_value(value), **measurement}
    if value is None and needs_feature and not is_vector:
        out["_note"] = "Result is null: the expression needs a feature but no vector layer_name was given."
        out["_note_hint"] = "expression_needs_feature"
    return out


def _needs_feature(expr) -> bool:









    try:
        root = expr.rootNode()
        if root is not None:
            return _node_needs_feature(root)
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return expr.needsGeometry() or bool(expr.referencedColumns())


def _node_needs_feature(node) -> bool:
    if node is None or isinstance(node, QgsExpressionNodeLiteral):
        return False
    if isinstance(node, QgsExpressionNodeColumnRef):
        return True
    if isinstance(node, QgsExpressionNodeBinaryOperator):
        return _node_needs_feature(node.opLeft()) or _node_needs_feature(node.opRight())
    if isinstance(node, QgsExpressionNodeUnaryOperator):
        return _node_needs_feature(node.operand())
    if isinstance(node, QgsExpressionNodeInOperator):
        return _node_needs_feature(node.node()) or any(_node_needs_feature(n) for n in node.list().list())
    if isinstance(node, QgsExpressionNodeBetweenOperator):
        return any(_node_needs_feature(n) for n in (node.node(), node.lowerBound(), node.higherBound()))
    if isinstance(node, QgsExpressionNodeCondition):
        return (any(_node_needs_feature(c.whenExp()) or _node_needs_feature(c.thenExp()) for c in node.conditions())
                or _node_needs_feature(node.elseExp()))
    if isinstance(node, QgsExpressionNodeFunction):
        function = QgsExpression.Functions()[node.fnIndex()]
        arguments = node.args().list() if node.args() is not None else []
        if "Aggregates" in function.groups():


            if function.name() == "relation_aggregate" or "parent" in node.referencedVariables():
                return True
            names = [parameter.name() for parameter in function.parameters()]
            if "group_by" in names and names.index("group_by") < len(arguments):
                grouped = arguments[names.index("group_by")]
                return not (isinstance(grouped, QgsExpressionNodeLiteral) and grouped.value() is None)
            return False
        if function.usesGeometry(node) or function.referencedColumns(node):
            return True
        if function.name() in ("$id", "$currentfeature"):
            return True
        return any(_node_needs_feature(n) for n in arguments)

    return node.needsGeometry() or bool(node.referencedColumns())


def _get_field_statistics(args: dict) -> dict:


















    if not _SCAN_PERMITS.acquire(timeout=_SCAN_WAIT_S):
        return tool_error("Another field is still being scanned; this one waited "
                          f"{_SCAN_WAIT_S:.0f} seconds for its turn.", "INVALID_ARGS", hint="field_scan_busy")
    try:
        return _scan_field(args)
    finally:
        _SCAN_PERMITS.release()


def _scan_field(args: dict) -> dict:







    cancelled = net.current_cancel_check()
    state = run_on_main_thread(_stats_open, args["layer_name"], args.get("field"), args, timeout=60)
    if state.get("_error"):
        return state
    feedback = state.pop("feedback")
    halted, over, failure = threading.Event(), threading.Event(), []

    def reader(source, request, feedback):
        try:
            with background.on_any_failure(failure.append):
                columns = state.pop("columnar")
                served = columnar_stats.read(columns, halted.is_set) if columns else None
                if served is not None:
                    state.update(served)
                    return
                state["features"] = source.getFeatures(request)
                try:
                    while not halted.is_set() and not _stats_read(state):
                        pass
                finally:
                    _stats_close(state)
        finally:
            over.set()

    background.start_kept_thread(reader, state.pop("source"), state.pop("request"), feedback,
                                 name="get_field_statistics read")
    if background.stop_came_first(over, cancelled):
        halted.set()
        feedback.cancel()
        return tool_error("The run was stopped.", "CANCELLED")
    if failure:
        raise failure[0]

    out = {**_stats_summary(state), **state["filter_facts"], **state["extra"]}
    if state.get("groups") is not None:
        out.update(_group_rows(state))
    return out


def _band_number(field: str) -> int:

    match = re.search(r"(\d+)", str(field or ""))
    return int(match.group(1)) if match else 1


def _not_a_vector_error(layer, field: str = "") -> dict:







    name = layer.name()
    if isinstance(layer, QgsRasterLayer):
        band = _band_number(field)
        return tool_error(f"Layer {name!r} is a raster, and this tool reads attribute columns of a vector layer. "
                          "A raster has no attribute table, it has bands.",
                          "INVALID_ARGS", hint="stats_layer_is_raster", layer=name, band=band)
    kind = type(layer).__name__.replace("Qgs", "").replace("Layer", "").lower() or "other"
    return tool_error(f"Layer {name!r} is a {kind} layer, and this tool reads the attribute columns of a vector layer.",
                      "INVALID_ARGS", hint="stats_layer_not_vector", layer=name, kind=kind)


def _stats_expression(layer, text: str, what: str):







    expr = QgsExpression(text)
    if expr.hasParserError():
        return None, None, {**tool_error(f"{what} {text!r} is not a field of {layer.name()!r} and does not parse as "
                                         f"an expression: {expr.parserErrorString()}", "INVALID_ARGS"),
                            "fields": [f.name() for f in layer.fields()]}
    fields = layer.fields()
    for column in sorted(expr.referencedColumns()):
        if column != QgsFeatureRequest.ALL_ATTRIBUTES and fields.lookupField(column) < 0:
            return None, None, _field_not_found_error(layer, column)
    return expr, ground.expression_measurement(expr, layer), None


def _stats_open(layer_name: str, field: str, args: dict = None) -> dict:






    args = args or {}
    layer = resolve_layer(layer_name)
    if not layer:
        return layer_not_found(layer_name)
    if not isinstance(layer, QgsVectorLayer):
        return _not_a_vector_error(layer, field)
    if not field:
        return tool_error(f"Which field of {layer.name()!r}? This tool summarises one attribute column.",
                          "INVALID_ARGS", hint="query_stats_field_missing",
                          fields=[f.name() for f in layer.fields()])
    fields = layer.fields()
    index = fields.indexOf(field)
    expr = context = None
    extra: dict = {}
    if index < 0:
        if QgsExpression(field).hasParserError() or field.isidentifier():



            return _field_not_found_error(layer, field)
        expr, measured, error = _stats_expression(layer, field, "field")
        if error:
            return error
        extra.update(measured)
        if expr.needsGeometry():

            sample = sampled_invalid_geometries(layer)
            if sample and sample.get("invalid"):
                extra["invalid_geometries"] = sample
    group_by = str(args.get("group_by") or "").strip()
    group_index = -1
    group_expr = None
    if group_by:
        group_index = fields.lookupField(group_by)
        if group_index < 0 and group_by.isidentifier():
            return _field_not_found_error(layer, group_by)
        if group_index < 0:


            group_expr, measured, error = _stats_expression(layer, group_by, "group_by")
            if error:
                return error
            extra.update(measured)
    row_filter = str(args.get("filter") or "").strip()
    keep = None
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    if row_filter:
        keep, measured, error = _stats_expression(layer, row_filter, "filter")
        if error:
            return error
        extra["filter"] = row_filter
        if not measured:

            keep = None
            request_filter = row_filter
    request = QgsFeatureRequest()
    filter_expr = QgsExpression(row_filter) if row_filter and keep is None else None
    if expr is None and group_expr is None and not row_filter:
        request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))
        request.setSubsetOfAttributes([i for i in (index, group_index) if i >= 0])
    else:
        if row_filter and keep is None:
            request.setFilterExpression(request_filter)
            request.setExpressionContext(QgsExpressionContext(context))
        active_exprs = [e for e in (expr, keep, group_expr, filter_expr) if e is not None]
        if not any(e.needsGeometry() for e in active_exprs):
            request.setFlags(enum_member(QgsFeatureRequest, "Flag", "NoGeometry"))


        needed_cols: set[int] | None = {i for i in (index, group_index) if i >= 0}
        for active in active_exprs:
            if needed_cols is None:
                break
            for col in active.referencedColumns():
                if col == QgsFeatureRequest.ALL_ATTRIBUTES or col == "*":
                    needed_cols = None
                    break
                col_idx = fields.lookupField(col)
                if col_idx < 0:
                    needed_cols = None
                    break
                needed_cols.add(col_idx)
        if needed_cols is not None:
            request.setSubsetOfAttributes(sorted(needed_cols))
    for prepared in (expr, keep, group_expr):
        if prepared is not None:
            prepared.prepare(context)
    state = {"layer_name": layer.name(), "field": field, "index": index, "numbers": array("d"), "texts": None,
             "total": 0, "missing": 0, "numeric_only": True, "filter_facts": filter_facts(layer),
             "expr": expr, "keep": keep, "context": context, "group_index": group_index, "group_by": group_by,
             "group_expr": group_expr, "groups": {} if group_by else None, "extra": extra}
    from .layer_lookup import safe_feature_source
    source, err = safe_feature_source(layer)
    if err:
        return err

    feedback = background.prime(QgsFeedback())
    request.setFeedback(feedback)

    plain = expr is None and group_expr is None and not row_filter
    state.update(source=source, request=request, feedback=feedback,
                 columnar=columnar_stats.plan(layer, index, group_index) if plain else None)
    return state


def _stats_read(state: dict) -> bool:







    numbers, index = state["numbers"], state["index"]
    numbers_append = numbers.append
    expr, context, groups, group_index = state["expr"], state["context"], state["groups"], state["group_index"]
    keep, group_expr = state["keep"], state["group_expr"]
    has_expr = expr is not None or keep is not None or group_expr is not None
    total = state["total"]
    missing = state["missing"]
    numeric_only = state["numeric_only"]
    texts = state["texts"]
    breathe = background.breathe
    breathe_every = background.BREATHE_EVERY
    done = True
    iterator = state["features"]
    nxt = getattr(iterator, "nextFeature", None)
    reused = QgsFeature() if nxt is not None else None
    try:
        read = 0



        if nxt is not None and not has_expr and groups is None:
            while nxt(reused):
                read += 1
                if read % breathe_every == 0:
                    breathe(0)
                total += 1
                value = reused[index]
                val_type = type(value)
                if numeric_only and (val_type is float or val_type is int):
                    numbers_append(value)
                elif value is None or (hasattr(value, "isNull") and value.isNull()):
                    missing += 1
                elif numeric_only and not isinstance(value, bool) and isinstance(value, (int, float)):
                    numbers_append(float(value))
                else:
                    if texts is None:
                        texts = _text_summary(numbers)
                        numeric_only = False
                    texts.addString(value if val_type is str else _stat_text(value))
                if read >= STATS_CHUNK:
                    done = False
                    break
        else:
            while True:
                if nxt is not None:
                    if not nxt(reused):
                        break
                    feature = reused
                else:
                    try:
                        feature = next(iterator)
                    except StopIteration:
                        break
                read += 1
                if read % breathe_every == 0:
                    breathe(0)
                if has_expr:
                    context.setFeature(feature)
                if keep is not None and not keep.evaluate(context):
                    if read >= STATS_CHUNK:
                        done = False
                        break
                    continue
                total += 1
                if expr is None:
                    value = feature[index] if hasattr(feature, "__getitem__") else feature.attributes()[index]
                else:
                    value = expr.evaluate(context)
                number = None
                val_type = type(value)
                if numeric_only and (val_type is float or val_type is int):
                    number = float(value)
                    numbers_append(number)
                elif value is None or (hasattr(value, "isNull") and value.isNull()):
                    missing += 1
                elif numeric_only and not isinstance(value, bool) and isinstance(value, (int, float)):
                    number = float(value)
                    numbers_append(number)
                else:
                    if texts is None:
                        texts = _text_summary(numbers)
                        numeric_only = False
                    texts.addString(value if val_type is str else _stat_text(value))
                if groups is not None:
                    if group_expr is None:
                        raw_key = (feature[group_index] if hasattr(feature, "__getitem__")
                                   else feature.attributes()[group_index])
                    else:
                        raw_key = group_expr.evaluate(context)
                    key_type = type(raw_key)
                    if raw_key is None or key_type is str or key_type is int or key_type is bool or (
                            key_type is float and math.isfinite(raw_key)):
                        key = raw_key
                    else:
                        key = _jsonable_value(raw_key)
                        if not isinstance(key, (str, int, float, bool, type(None))):
                            key = str(key)
                    row = groups.get(key)
                    if row is None:
                        row = groups[key] = [0, 0, 0.0, None, None]
                    row[0] += 1
                    if number is not None:
                        row[1] += 1
                        row[2] += number
                        row[3] = number if row[3] is None else min(row[3], number)
                        row[4] = number if row[4] is None else max(row[4], number)
                if read >= STATS_CHUNK:
                    done = False
                    break
    finally:
        state["total"] = total
        state["missing"] = missing
        state["numeric_only"] = numeric_only
        state["texts"] = texts
    return done



_GROUP_ROWS = 100


def _group_rows(state: dict) -> dict:

    rows = []
    for key, (count, numbers, total, low, high) in state["groups"].items():
        row = {"value": key, "count": count}
        if numbers:
            row.update(sum=_jsonable_value(total), mean=_jsonable_value(total / numbers),
                       min=_jsonable_value(low), max=_jsonable_value(high))
        rows.append(row)
    rows.sort(key=lambda row: (-(row.get("sum") or 0), -row["count"]))
    out = {"group_by": state["group_by"], "groups_total": len(rows), "groups": rows[:_GROUP_ROWS]}
    if len(rows) > _GROUP_ROWS:
        out["groups_note"] = f"The {_GROUP_ROWS} groups with the largest sum of {len(rows)}."
    return out


def _stats_close(state: dict) -> None:

    features = state.pop("features", None)
    if features is not None:
        try:
            features.close()
        except Exception:  # nosec B110
            pass


def _numeric_stats_numpy(numbers):






    try:
        import numpy as np
    except ImportError:
        return None
    arr = (np.frombuffer(numbers, dtype=np.float64) if isinstance(numbers, array)
           else np.asarray(numbers, dtype=np.float64))
    if arr.size == 0 or not np.isfinite(arr).all():
        return None
    ordered = np.sort(arr)
    n = ordered.size
    mn = float(ordered[0])
    mx = float(ordered[-1])
    sm = float(ordered.sum())
    mean = sm / n
    diff = ordered - mean
    std = math.sqrt(float(np.dot(diff, diff)) / n)
    variety = int(np.count_nonzero(ordered[1:] != ordered[:-1])) + 1

    def _med(view) -> float:
        m = view.size
        h = m >> 1
        return float(view[h]) if (m & 1) else 0.5 * (float(view[h - 1]) + float(view[h]))

    median = _med(ordered)
    if n == 1:
        q1 = q3 = mn
    else:

        q1 = _med(ordered[: (n + 1) >> 1])
        q3 = _med(ordered[n >> 1 :])
    return ({
        "variety": variety, "min": mn, "max": mx, "sum": sm, "mean": mean,
        "median": median, "stdev": std, "q1": q1, "q3": q3, "iqr": q3 - q1,
    }, ordered)


def _stats_summary(state: dict) -> dict:







    name, field = state["layer_name"], state["field"]
    numbers, texts, missing = state["numbers"], state["texts"], state["missing"]
    stats: dict = {"count": state["total"]}
    if state["numeric_only"] and numbers:
        fast = _numeric_stats_numpy(numbers)
        if fast is not None:
            metrics, ordered = fast

            stats["count_distinct"] = metrics["variety"] + (1 if missing else 0)
            stats["count_missing"] = missing
            min_val, max_val, sum_val, median_val = metrics["min"], metrics["max"], metrics["sum"], metrics["median"]
            for key in ("min", "max", "sum", "mean", "median", "stdev", "q1", "q3", "iqr"):
                stats[key] = _jsonable_value(metrics[key])
            split = (_fragment_split(numbers, min_val=min_val, max_val=max_val, median_val=median_val,
                                     total_val=sum_val, ordered=ordered)
                     if len(numbers) <= limits.current("MAX_FEATURES_MATERIALISED") else {})
            return _statistics_result(name, field, stats, split)
        summary = QgsStatisticalSummary()
        summary.calculate(numbers)

        stats["count_distinct"] = summary.variety() + (1 if missing else 0)
        stats["count_missing"] = missing
        min_val, max_val, sum_val, median_val = summary.min(), summary.max(), summary.sum(), summary.median()
        for key, value in (("min", min_val), ("max", max_val), ("sum", sum_val),
                           ("mean", summary.mean()), ("median", median_val),
                           ("stdev", summary.stDev()), ("q1", summary.firstQuartile()),
                           ("q3", summary.thirdQuartile()), ("iqr", summary.interQuartileRange())):
            stats[key] = _jsonable_value(value)


        split = (_fragment_split(numbers, min_val=min_val, max_val=max_val, median_val=median_val, total_val=sum_val)
                 if len(numbers) <= limits.current("MAX_FEATURES_MATERIALISED") else {})
        return _statistics_result(name, field, stats, split)

    if texts is not None or missing:
        summary = texts if texts is not None else QgsStringStatisticalSummary()
        for _ in range(missing):
            summary.addString(None)
        summary.finalize()
        stats["count_distinct"] = summary.countDistinct()
        stats["count_missing"] = summary.countMissing()
        if texts is not None:
            stats["min"] = _jsonable_value(summary.min())
            stats["max"] = _jsonable_value(summary.max())
    else:
        stats["count_distinct"] = 0
        stats["count_missing"] = missing
    return _statistics_result(name, field, stats)














def _fragment_split(values: list, *, min_val=None, max_val=None, median_val=None,
                    total_val=None, ordered=None) -> dict:

    from ..core import tool_rules

    rules = tool_rules.section("query_fragments")
    if not rules:
        return {}
    min_features = int(rules.get("min_features") or 5)
    min_spread = float(rules.get("min_spread") or 100.0)
    share_pct = float(rules.get("share_pct") or 1.0)
    min_row_share = float(rules.get("min_row_share") or 0.2)
    if len(values) < min_features:
        return {}



    if min_val is not None:
        if not math.isfinite(min_val) or min_val <= 0:
            return {}
        if total_val is not None and (not math.isfinite(total_val) or total_val <= 0):
            return {}
        if median_val is not None and max_val is not None and (
                not math.isfinite(median_val) or median_val <= 0 or max_val / median_val < min_spread):
            return {}
    elif any(value <= 0 for value in values):
        return {}
    if ordered is None:
        ordered = sorted(values)
        count = len(ordered)
        total = math.fsum(ordered)
        median = ordered[count // 2]
        if total <= 0 or median <= 0 or ordered[-1] / median < min_spread:
            return {}
        cut = total * share_pct / 100.0
        running = 0.0
        small = 0
        for value in ordered:
            running += value
            if running > cut:
                break
            small += 1
        if small < max(2, int(round(min_row_share * count))):
            return {}
        carried = math.fsum(ordered[:small])
        largest_small = ordered[small - 1]
    else:
        import numpy as np

        count = int(ordered.size)
        total = float(total_val) if total_val is not None else float(ordered.sum())
        median = float(ordered[count >> 1])
        if total <= 0 or median <= 0 or float(ordered[-1]) / median < min_spread:
            return {}
        cut = total * share_pct / 100.0
        prefix = np.cumsum(ordered)
        small = int(np.searchsorted(prefix, cut, side="right"))
        if small < max(2, int(round(min_row_share * count))):
            return {}
        carried = float(prefix[small - 1])
        largest_small = float(ordered[small - 1])
    return {
        "features": count,
        "smallest": small,
        "smallest_share_of_sum_pct": round(100.0 * carried / total, 3),
        "smallest_largest_value": largest_small,
        "rest": count - small,
        "rest_share_of_sum_pct": round(100.0 * (total - carried) / total, 3),
    }


def _fragment_note(split: dict, field: str) -> str:

    return (f"'count' is {split['features']} rows of this layer, one per geometry. "
            f"{split['smallest']} of them together carry {split['smallest_share_of_sum_pct']}% of the sum "
            f"of {field!r} (none above {split['smallest_largest_value']:.4g}), and the other "
            f"{split['rest']} carry "
            f"{split['rest_share_of_sum_pct']}%.")


def _text_summary(numbers):

    summary = QgsStringStatisticalSummary()
    for number in numbers:
        summary.addString(_stat_text(number))
    del numbers[:]
    return summary


def _stat_text(value) -> str:








    if type(value) is str:
        return value
    if type(value).__name__ in ("QDate", "QDateTime", "QTime"):
        return value.toString(Qt.DateFormat.ISODate)
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return isoformat()
    return str(value)


def _statistics_result(layer_name: str, field: str, stats: dict, split: dict = None) -> dict:

    order = ("count", "count_distinct", "count_missing", "min", "max", "sum", "mean",
             "median", "stdev", "q1", "q3", "iqr")
    ordered = {key: stats[key] for key in order if key in stats}
    out = {"layer": layer_name, "field": field, "statistics": ordered}
    if split:
        out["count_breakdown"] = split
        out["count_note"] = _fragment_note(split, field)
        out["count_note_hint"] = "count_rows_are_fragments"
    return out


def _symbol_info(symbol, budget: dict, depth: int = 0):

    if symbol is None:
        return None
    if budget["symbols"] <= 0 or depth > 3:
        return {"details_omitted": True}
    budget["symbols"] -= 1
    from qgis.core import QgsUnitTypes

    color = symbol.color()
    info = {"color": color.name(), "color_alpha": color.alphaF(), "opacity": symbol.opacity(),
            "data_defined": bool(symbol.hasDataDefinedProperties())}
    for name in ("width", "size", "angle"):
        getter = getattr(symbol, name, None)
        if callable(getter):
            info[name] = getter()
    for name in ("outputUnit", "widthUnit", "sizeUnit"):
        getter = getattr(symbol, name, None)
        if callable(getter):
            info[name] = QgsUnitTypes.encodeUnit(getter())
    layers = []
    total = symbol.symbolLayerCount()
    for idx in range(min(total, 8)):
        if budget["layers"] <= 0:
            break
        budget["layers"] -= 1
        part = symbol.symbolLayer(idx)
        raw = part.properties()
        properties = {}
        for key in list(raw)[:40]:
            value = str(raw[key])[:500]
            cost = len(key) + len(value)
            if cost > budget["property_chars"]:
                break
            budget["property_chars"] -= cost
            properties[key] = value
        keys = list(properties)
        entry = {"type": part.layerType(), "properties": properties,
                 "data_defined": bool(part.hasDataDefinedProperties()), "enabled": part.enabled()}
        if len(keys) < len(raw):
            entry["properties_omitted"] = len(raw) - len(keys)
        truncated = [key for key in keys if len(str(raw[key])) > 500]
        if truncated:
            entry["properties_truncated"] = truncated
        child = part.subSymbol()
        if child is not None:
            entry["sub_symbol"] = _symbol_info(child, budget, depth + 1)
        layers.append(entry)
    info["symbol_layers"] = layers
    if len(layers) < total:
        info["symbol_layers_omitted"] = total - len(layers)
    return info


def _get_renderer_info(args: dict) -> dict:


    found = resolve_layer(str(args.get("layer_name") or ""))
    if isinstance(found, QgsRasterLayer):
        return {"layer": found.name(), "renderer": _raster_renderer_info(found, args)}
    layer, error = require_vector(args["layer_name"])
    if error:
        return error

    renderer = layer.renderer()
    if renderer is None:
        return {"layer": layer.name(), "renderer": None}

    def _color(symbol):
        try:
            return symbol.color().name() if symbol else None
        except Exception:  # nosec B112
            return None

    rtype = renderer.type()
    info = {"type": rtype, "opacity": layer.opacity()}
    budget = {"symbols": 16, "layers": 64, "property_chars": 12000}
    try:
        if rtype in ("categorizedSymbol", "graduatedSymbol"):
            info.update(_class_page(renderer, rtype, args, _color, budget))
        elif rtype == "singleSymbol":
            info["color"] = _color(renderer.symbol())
            info["symbol"] = _symbol_info(renderer.symbol(), budget)
        elif rtype == "embeddedSymbol":
            info["default_symbol"] = _symbol_info(renderer.defaultSymbol(), budget)
            info["feature_symbols"] = "provider_defined_not_inspected"
            info["copy_note"] = "The default symbol is only a fallback."
            info["copy_note_hint"] = "embedded_renderer_fallback"
        elif rtype == "RuleRenderer":
            stack = [(renderer.rootRule(), None)]
            rules = []
            while stack and len(rules) < 128:
                rule, parent_index = stack.pop()
                index = len(rules)
                rules.append({"parent": parent_index, "label": rule.label(), "filter": rule.filterExpression(),
                              "else": rule.isElse(), "active": rule.active(),
                              "minimum_scale": rule.minimumScale(), "maximum_scale": rule.maximumScale(),
                              "symbol": _symbol_info(rule.symbol(), budget)})
                stack.extend((child, index) for child in reversed(rule.children()))
            info["rules"] = rules
            if stack:
                info["rules_truncated"] = True
        else:
            info["inspection_note"] = "This renderer has no complete property inspector here."
            info["inspection_note_hint"] = "renderer_not_inspectable"
    except Exception as e:
        info["_warning"] = f"Partial renderer introspection: {e}"
    return {"layer": layer.name(), "renderer": info}


def _raster_renderer_info(layer, args: dict) -> dict | None:


    from .symbology_tools import _band_ranges

    renderer = layer.renderer()
    if renderer is None:
        return None
    rtype = str(renderer.type())
    info: dict = {"type": rtype, "opacity": renderer.opacity(), "band_count": layer.bandCount()}
    try:
        if rtype in ("singlebandgray", "singlebandpseudocolor", "multibandcolor"):
            info["bands"] = _band_ranges(renderer)
        classes = None
        if rtype == "singlebandpseudocolor":
            function = renderer.shader().rasterShaderFunction()
            kind = function.colorRampType()
            info["interpolation"] = getattr(kind, "name", str(kind))
            classes = [{"value": _jsonable_value(item.value), "color": item.color.name(), "label": item.label}
                       for item in function.colorRampItemList()]
        elif rtype == "paletted":
            classes = [{"value": _jsonable_value(item.value), "color": item.color.name(), "label": item.label}
                       for item in renderer.classes()]
        elif rtype == "hillshade":
            info.update(azimuth=renderer.azimuth(), altitude=renderer.altitude(), z_factor=renderer.zFactor(),
                        multidirectional=renderer.multiDirectional())
        elif rtype != "singlebandgray" and rtype != "multibandcolor":
            info["inspection_note"] = "This renderer has no complete property inspector here."
            info["inspection_note_hint"] = "renderer_not_inspectable"
        if classes is not None:
            info["class_count"] = len(classes)
            wanted = str(args.get("filter") or "").strip().lower()
            if wanted:
                classes = [row for row in classes if wanted in f"{row['value']} {row['label']}".lower()]
                info["filter"], info["classes_matched"] = wanted, len(classes)
            try:
                offset = max(0, int(args.get("offset") or 0))
                limit = max(1, int(args.get("limit") or _CLASS_PAGE))
            except (TypeError, ValueError):
                offset, limit = 0, _CLASS_PAGE
            info["classes"] = classes[offset:offset + limit]
            if offset + limit < len(classes):
                info["next_offset"] = offset + limit
                info["classes_not_listed"] = len(classes) - len(info["classes"])
    except Exception as e:
        info["_warning"] = f"Partial renderer introspection: {e}"
    return info





_CLASS_PAGE = 100


def _class_page(renderer, rtype: str, args: dict, colour_of, budget: dict) -> dict:







    categorized = rtype == "categorizedSymbol"
    items = list(renderer.categories() if categorized else renderer.ranges())
    out: dict = {"field": renderer.classAttribute(), "class_count": len(items)}
    ramp = renderer.sourceColorRamp() if hasattr(renderer, "sourceColorRamp") else None
    if ramp is not None:
        described = {"type": ramp.type()}
        with contextlib.suppress(Exception):
            described["from"] = ramp.color1().name()
            described["to"] = ramp.color2().name()
        out["ramp"] = described
    colours = [colour_of(item.symbol()) for item in items]
    out["distinct_colors"] = len({c for c in colours if c})
    wanted = str(args.get("filter") or "").strip().lower()
    rows = list(zip(items, colours))
    if wanted:
        rows = [(item, colour) for item, colour in rows
                if wanted in (str(item.value()) if categorized else f"{item.lowerValue()} {item.upperValue()}").lower()
                or wanted in str(item.label()).lower()]
        out["filter"] = wanted
        out["classes_matched"] = len(rows)
    try:
        offset = max(0, int(args.get("offset") or 0))
        limit = max(1, int(args.get("limit") or _CLASS_PAGE))
    except (TypeError, ValueError):
        offset, limit = 0, _CLASS_PAGE
    page = rows[offset:offset + limit]
    listed = []
    for position, (item, colour) in enumerate(page):
        if categorized:
            row = {"value": _jsonable_value(item.value()), "label": item.label(), "color": colour}
        else:
            row = {"lower": item.lowerValue(), "upper": item.upperValue(), "label": item.label(), "color": colour}
        if position < 16:
            row["symbol"] = _symbol_info(item.symbol(), budget)
            row["enabled"] = item.renderState()
        listed.append(row)
    out["categories" if categorized else "ranges"] = listed
    if offset:
        out["offset"] = offset
    if len(page) > 16:
        out["symbol_details_omitted"] = len(page) - 16
    if offset + len(page) < len(rows):
        out["next_offset"] = offset + len(page)
        out["classes_not_listed"] = len(rows) - len(page)
    return out


def _samples_in_worker(args: dict) -> bool:





    layer, error = require_raster(str((args or {}).get("layer_name") or ""))
    return not error and layer.providerType() == "gdal"


def _raster_sample(args: dict) -> dict:
    if not background.on_main_thread():
        plan = run_on_main_thread(_point_plan, args, {}, timeout=30)
        if "source" not in plan:
            return plan
        read = _gdal_sample(plan)
        if read is None:
            return run_on_main_thread(_point_plan, args, None, timeout=60)
        if read is False:
            return tool_error("No data at this location (outside extent or nodata)", "INVALID_ARGS")
        return {**plan["answer"], "value": read}
    return _point_plan(args, None)


def _gdal_sample(plan: dict):


    from osgeo import gdal

    try:
        dataset = gdal.OpenEx(plan["source"], gdal.OF_RASTER | gdal.OF_READONLY)
    except RuntimeError:
        dataset = None
    if dataset is None:
        return None
    try:
        grid = pixel_grid(dataset)
        if grid is None:
            return None
        return pixel_value(grid, dataset.GetRasterBand(plan["band"]), plan["px"], plan["py"], plan)
    except RuntimeError:
        return None
    finally:
        dataset = None


def pixel_grid(dataset):



    transform = dataset.GetGeoTransform(can_return_null=True)
    if transform is None or dataset.GetGCPCount() or dataset.GetMetadata("RPC"):
        return None
    origin_x, width_x, rot_x, origin_y, rot_y, height_y = transform
    if rot_x or rot_y or not width_x or not height_y:
        return None
    return origin_x, width_x, origin_y, height_y, dataset.RasterXSize, dataset.RasterYSize


def pixel_value(grid, band, x: float, y: float, rules: dict):




    origin_x, width_x, origin_y, height_y, columns, rows = grid
    col = int(math.floor((x - origin_x) / width_x))
    row = int(math.floor((y - origin_y) / height_y))
    if not (0 <= col < columns and 0 <= row < rows):
        return False
    data = band.ReadRaster(col, row, 1, 1, buf_type=7)
    if not data:
        return None
    raw = struct.unpack("d", data)[0]
    if raw != raw or (rules["use_nodata"] and rules["nodata"] is not None and raw == rules["nodata"]):
        return False
    user_nodata = rules.get("user_nodata")
    if user_nodata and any(low <= raw <= high for low, high in user_nodata):
        return False
    scale = rules["scale"] if "scale" in rules else band.GetScale()
    offset = rules["offset"] if "offset" in rules else band.GetOffset()
    if (scale not in (None, 1.0)) or (offset not in (None, 0.0)):
        raw = raw * (scale if scale is not None else 1.0) + (offset or 0.0)
    return raw


def _point_plan(args: dict, read) -> dict:

    from qgis.core import QgsCoordinateTransform, QgsPointXY

    layer, error = require_raster(args["layer_name"])
    if error:
        return error





    provider_type = layer.providerType()
    if provider_type == "wms":
        return {
            **tool_error(
                f"Layer '{layer.name()}' is a WMS/WMTS/XYZ tile layer and has no sampleable pixel "
                "values (it serves rendered image tiles, not numeric bands).",
                "INVALID_ARGS",
            ),
            "provider_type": provider_type,
        }

    point = QgsPointXY(float(args["x"]), float(args["y"]))
    crs_id = args.get("crs")
    if crs_id:
        from qgis.core import QgsCoordinateReferenceSystem
        src = QgsCoordinateReferenceSystem(crs_id)
        if not src.isValid():
            return tool_error(f"Invalid coordinate CRS: {crs_id}", "INVALID_ARGS", hint="query_crs_invalid")
        if src.isValid() and src != layer.crs():
            try:
                point = QgsCoordinateTransform(src, layer.crs(), QgsProject.instance()).transform(point)
            except Exception as e:
                return tool_error(f"Coordinate transform failed: {e}", "EXECUTION_FAILED")

    band = int(args.get("band", 1))
    if band < 1 or band > layer.bandCount():
        return tool_error(f"Band {band} is outside the raster's 1..{layer.bandCount()} range.",
                          "INVALID_ARGS", hint="raster_band_numbering")
    if read is not None:

        provider = layer.dataProvider()
        read.update(source=str(layer.source() or ""), band=band, px=point.x(), py=point.y(),
                    use_nodata=bool(provider.sourceHasNoDataValue(band) and provider.useSourceNoDataValue(band)),
                    nodata=float(provider.sourceNoDataValue(band)) if provider.sourceHasNoDataValue(band) else None,
                    user_nodata=[(float(r.min()), float(r.max())) for r in provider.userNoDataValues(band)],
                    answer=_sample_answer(layer, band, point, crs_id, None))
        return read
    try:
        value, ok = layer.dataProvider().sample(point, band)
    except Exception as e:
        return tool_error(f"Sampling failed: {e}", "EXECUTION_FAILED")
    if not ok:
        return tool_error("No data at this location (outside extent or nodata)", "INVALID_ARGS")
    return _sample_answer(layer, band, point, crs_id, value)


def _sample_answer(layer, band: int, point, crs_id, value) -> dict:



    out = {"layer": layer.name(), "band": band, "value": value, "x": point.x(), "y": point.y(),
           "crs": crs_ref(layer.crs()), "coordinates_are": "the sampled point in the layer's own CRS"}
    try:
        out["nodata"] = ground.nodata_of(layer.dataProvider(), band)
    except Exception as exc:  # noqa: BLE001
        log_debug(f"No nodata from the provider: {exc}")
    units = crs_units(layer.crs())
    if units:
        out["crs_units"] = units
    if crs_id and str(crs_id).strip().upper() != str(layer.crs().authid()).upper():
        out["asked_in_crs"] = str(crs_id)
    return out









_REMOTE_STATS_PIXELS_MAX = 60_000_000


def _canvas_window(layer, extent):

    try:
        from qgis.core import QgsCoordinateTransform
        from qgis.utils import iface

        canvas = iface.mapCanvas() if iface is not None else None
        if canvas is None:
            return None
        view = canvas.extent()
        crs = canvas.mapSettings().destinationCrs()
        if crs.isValid() and layer.crs().isValid() and crs != layer.crs():
            view = QgsCoordinateTransform(crs, layer.crs(), QgsProject.instance()).transformBoundingBox(view)
        if view.isNull() or view.isEmpty() or not view.intersects(extent):
            return None
        return view.intersect(extent)
    except Exception:  # noqa: BLE001
        return None


def _measured_window(layer) -> tuple:





    from qgis.core import QgsRectangle

    try:
        full = int(layer.width() or 0) * int(layer.height() or 0)
        px = abs(float(layer.rasterUnitsPerPixelX() or 0))
        py = abs(float(layer.rasterUnitsPerPixelY() or 0))
        extent = QgsRectangle(layer.extent())
    except Exception:  # noqa: BLE001
        return None, ""
    if full <= _REMOTE_STATS_PIXELS_MAX or px <= 0 or py <= 0 or extent.isNull() or not is_remote_raster(layer):
        return None, ""
    window = _canvas_window(layer, extent)
    if window is None or window.isNull() or window.isEmpty():
        window = QgsRectangle(extent)
    pixels = (window.width() / px) * (window.height() / py)
    if pixels > _REMOTE_STATS_PIXELS_MAX:
        share = math.sqrt(_REMOTE_STATS_PIXELS_MAX / pixels)
        centre = window.center()
        half_width, half_height = window.width() * share / 2.0, window.height() * share / 2.0
        window = QgsRectangle(centre.x() - half_width, centre.y() - half_height,
                              centre.x() + half_width, centre.y() + half_height)
    return window, (f"{layer.name()!r} is read over the network and spans {layer.width():,} by "
                    f"{layer.height():,} pixels. Reading all of them for one summary is slow, "
                    "so a window was read instead")





COVERAGE_FULL_PCT = 98.0




_EXACT_STATS_PIXELS_MAX = 250_000_000




_PICTURE_PROVIDERS = ("wms", "arcgismapserver")


def _coverage_note(out: dict, counted: int, mean: float, coverage, provider: str = "gdal") -> None:


    if counted == 0 and provider in _PICTURE_PROVIDERS:
        out["note"] = ("No pixel values to count: this layer is a map service that serves a picture, not the "
                       "values behind it.")
        out["note_hint"] = "band_picture_service"
    elif counted == 0:
        out["note"] = "No valid pixel: every cell of this band is nodata."
        out["note_hint"] = "band_all_nodata"
    elif not math.isfinite(mean):


        for key in ("mean", "sum"):
            value = out.get(key)
            if isinstance(value, float) and not math.isfinite(value):
                out.pop(key)
        out["note"] = (f"{counted:,} cells carry a value, but some hold NaN that the band does not declare as "
                       "nodata, so the mean could not be computed here; min, max and the count stand and the "
                       "raster is not empty.")
        out["note_hint"] = "band_mean_nan"
    elif coverage is not None and coverage < COVERAGE_FULL_PCT:
        out["note"] = (f"{coverage}% of the cells carry a value; the rest is nodata. Every number above "
                       "describes those cells only.")
        out["note_hint"] = "band_partial_coverage"
    else:
        out.pop("note", None)
        out.pop("note_hint", None)


def _exact_band_stats(source: str, band: int, cancelled) -> dict | None:





    try:
        from osgeo import gdal
    except ImportError:
        return None
    with thread_options(gdal, GDAL_PAM_ENABLED="NO"):
        try:
            dataset = gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY)
            if dataset is None or band > dataset.RasterCount:
                return None
            raster_band = dataset.GetRasterBand(band)
            lo, hi, mean, std = raster_band.ComputeStatistics(
                False, callback=lambda *_: 0 if cancelled is not None and cancelled() else 1)
            valid = raster_band.GetMetadataItem("STATISTICS_VALID_PERCENT")
            cells = dataset.RasterXSize * dataset.RasterYSize
            scale, offset = raster_band.GetScale() or 1.0, raster_band.GetOffset() or 0.0
        except (RuntimeError, TypeError, ValueError):
            return None
    if valid is None:
        return None
    lo, hi = sorted((lo * scale + offset, hi * scale + offset))
    counted = int(round(float(valid) / 100.0 * cells))
    mean = mean * scale + offset
    return {"min": lo, "max": hi, "mean": mean, "stddev": std * abs(scale), "range": hi - lo,
            "sum": mean * counted, "pixels_counted": counted, "coverage_pct": round(float(valid), 1)}




_QUANTILE_PIXELS = 4_000_000



_PERCENTILES = (5, 10, 20, 25, 30, 40, 50, 60, 70, 75, 80, 90, 95)


class _Bounds:


    def __init__(self, xmin: float, ymin: float, xmax: float, ymax: float):
        self._box = (xmin, ymin, xmax, ymax)

    def xMinimum(self) -> float:  # noqa: N802
        return self._box[0]

    def yMinimum(self) -> float:  # noqa: N802
        return self._box[1]

    def xMaximum(self) -> float:  # noqa: N802
        return self._box[2]

    def yMaximum(self) -> float:  # noqa: N802
        return self._box[3]


def _as_float(values):


    return values.astype("float64") if values.dtype.kind in "iu" else values


def _band_values(np, array, read, nodata, scale, offset):


    flat = array.ravel()
    is_int = flat.dtype.kind in ("u", "i")
    has_scale = scale not in (None, 1.0)
    has_offset = offset not in (None, 0.0)
    user_nodata = read.get("user_nodata") or ()

    if is_int:
        if nodata is not None:
            valid = flat != nodata
        else:
            valid = None
    else:
        valid = np.isfinite(flat)
        if nodata is not None and math.isfinite(nodata):
            valid &= flat != nodata

    if not user_nodata:
        kept = flat if valid is None else flat[valid]
        if has_scale or has_offset:
            kept = kept.astype(np.float64) * (1.0 if scale is None else scale) + (0.0 if offset is None else offset)
        if valid is None:
            valid = np.ones(flat.shape, dtype=bool)
        return kept, valid

    if valid is None:
        valid = np.ones(flat.shape, dtype=bool)
    values = (flat.astype(np.float64) * (1.0 if scale is None else scale) + (0.0 if offset is None else offset)
              if (has_scale or has_offset) else flat)
    for low, high, include_low, include_high in user_nodata:
        inside = (values >= low) if include_low else (values > low)
        inside &= (values <= high) if include_high else (values < high)
        valid &= ~inside
    return values[valid], valid


def _discrete_band_histogram(np, array, read, nodata, scale, offset):




    dtype = array.dtype
    if dtype not in (np.uint8, np.uint16, np.int16):
        return None
    flat = array.ravel()
    if dtype == np.int16:
        shift = 32768
        counts = np.bincount(flat.astype(np.int32) + shift)
    else:
        shift = 0
        counts = np.bincount(flat)
    if nodata is not None and math.isfinite(nodata):
        nd_i = int(nodata)
        if float(nd_i) == float(nodata):
            bin_i = nd_i + shift
            if 0 <= bin_i < counts.size:
                counts[bin_i] = 0
    nz = np.flatnonzero(counts)
    if not nz.size:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.int64)
    c_nz = counts[nz]
    raw_vals = nz.astype(np.float64) - shift if shift else nz.astype(np.float64)
    sc = 1.0 if scale is None else float(scale)
    off = 0.0 if offset is None else float(offset)
    vals = raw_vals * sc + off if (sc != 1.0 or off != 0.0) else raw_vals
    if sc < 0:
        vals = vals[::-1]
        c_nz = c_nz[::-1]
    user_nodata = read.get("user_nodata") or ()
    if user_nodata:
        keep = np.ones(vals.shape, dtype=bool)
        for low, high, include_low, include_high in user_nodata:
            inside = (vals >= low) if include_low else (vals > low)
            inside &= (vals <= high) if include_high else (vals < high)
            keep &= ~inside
        vals = vals[keep]
        c_nz = c_nz[keep]
    return vals, c_nz


def _histogram_quantiles(np, vals, counts, total: int) -> dict:

    cdf = np.cumsum(counts)
    last = total - 1
    out = {}
    for p in _PERCENTILES:
        pos = (p / 100.0) * last
        lo_i = int(pos)
        hi_i = lo_i + 1 if lo_i < last else lo_i
        v_lo = float(vals[int(np.searchsorted(cdf, lo_i + 1, side="left"))])
        v_hi = float(vals[int(np.searchsorted(cdf, hi_i + 1, side="left"))]) if hi_i != lo_i else v_lo
        out[f"p{p}"] = round(v_lo + (v_hi - v_lo) * (pos - lo_i), 4)
    return out


def _histogram_stats(np, vals, counts, total: int, cells: int) -> dict:

    lo, hi = float(vals[0]), float(vals[-1])
    sm = float(np.dot(vals, counts))
    mean = sm / total
    diff = vals - mean
    std = math.sqrt(float(np.dot(diff * diff, counts)) / total)
    return {
        "min": lo, "max": hi, "mean": mean, "stddev": std, "range": hi - lo,
        "sum": sm, "pixels_counted": total,
        "coverage_pct": round(100.0 * total / cells, 1) if cells else 0.0,
    }


def _class_counts_from_pairs(values, counts, valid_total: int, sampled: int, cells: int, window=None) -> dict:

    out = {"pixels_sampled": sampled,
           "nodata_share_pct": round(100.0 * (1 - valid_total / sampled), 2) if sampled else None}
    factor = cells / float(sampled) if sampled else 1.0
    scale = math.sqrt(factor)
    if scale > 1.0:
        out["class_counts_are_sample"] = True
        out["class_counts_note"] = (
            f"nearest-neighbour sample, decimated by {scale:.1f} in each direction; pixel counts extrapolated, "
            "shares and nodata_share_pct describe sampled cells. Unsampled classes can be absent")
    if len(values) > _CLASS_COUNT_MAX_CLASSES:
        out["class_counts_note"] = f"continuous band: {len(values)} distinct values in the sample, no class table"
        out["class_counts_note_hint"] = "continuous_band_no_classes"
        return out
    total = valid_total or 1
    classes = []
    for value, count in zip(values.tolist(), counts.tolist()):
        row = {"value": value, "share_pct": round(100.0 * count / total, 2), "pixels": int(round(count * factor))}
        classes.append(row)
    classes.sort(key=lambda row: -row["share_pct"])
    out["classes"] = classes
    out["class_counts_note"] = (out.get("class_counts_note", "")
                                + ("; " if out.get("class_counts_note") else "")
                                + "Counts and shares describe grid cells, without an inferred ground area.")
    out["class_counts_note_hint"] = "class_counts_no_ground_area"
    out["classes_order"] = ("largest share first; share_pct is of the valid "
                            + ("sampled cells" if scale > 1.0 else "pixels")
                            + (" inside measured_over, not of the whole raster" if window is not None else ""))
    return out


def _band_quantiles(read: dict, cancelled) -> dict:





    try:
        import numpy as np
        from osgeo import gdal
    except ImportError:
        return {}
    dataset = None
    with thread_options(gdal, GDAL_PAM_ENABLED="NO"):
        try:
            dataset = gdal.OpenEx(read["source"], gdal.OF_RASTER | gdal.OF_READONLY)
            if dataset is None or read["band"] > dataset.RasterCount:
                return {}
            window = _Bounds(*read["window"]) if read.get("window") else None
            xoff, yoff, width, height = _window_pixels(dataset, window)
            step = max(1.0, math.sqrt(width * height / float(_QUANTILE_PIXELS)))
            buf_w, buf_h = max(1, int(width / step)), max(1, int(height / step))
            raster_band = dataset.GetRasterBand(read["band"])
            array = raster_band.ReadAsArray(xoff, yoff, width, height, buf_xsize=buf_w, buf_ysize=buf_h)
            nodata = raster_band.GetNoDataValue() if read.get("source_nodata", True) else None
            scale, offset = raster_band.GetScale(), raster_band.GetOffset()
            transform = dataset.GetGeoTransform()
        except (RuntimeError, TypeError, ValueError, AttributeError, ImportError):


            return {}
        finally:
            dataset = None
    if array is None or (cancelled is not None and cancelled()):
        return {}

    hist = _discrete_band_histogram(np, array, read, nodata, scale, offset)
    if hist is not None:
        h_vals, h_counts = hist
        counted = int(h_counts.sum())
        out = (_class_counts_from_pairs(h_vals, h_counts, counted, int(array.size), width * height, window)
               if read.get("class_counts") else {})
        if not counted:
            if read.get("ranges"):
                out.update(ranges=[], ranges_note=_NO_VALID_PIXEL)
            return out
        if read.get("ranges"):
            factor = (width * height) / float(buf_w * buf_h)
            row_areas = _row_value_areas(np, read, transform, yoff, height, buf_h, factor)
            if row_areas is not None:
                out.update(_range_counts_2d_geo(np, array, read, nodata, scale, offset, factor, row_areas, counted))
            else:
                out.update(_range_counts_from_histogram(np, h_vals, h_counts, counted, read, factor))
        if step > 1.0:
            out["quantiles_are_sample"] = True
        elif (read.get("exact_stats") and window is None
              and buf_w == width and buf_h == height and xoff == 0 and yoff == 0):
            out["_exact_from_quantiles"] = _histogram_stats(np, h_vals, h_counts, counted, int(array.size))
        return {**out, "quantiles": _histogram_quantiles(np, h_vals, h_counts, counted),
                "quantiles_note": (f"Percentiles of {counted:,} valid cells"
                                   + (f", read decimated by {step:.1f} in each direction" if step > 1.0 else "")
                                   + ("; estimates of the full distribution, which can contain unsampled values "
                                      "and classes" if step > 1.0 else "")
                                   + "."),
                "quantiles_note_hint": "class_breaks_from_quantiles"}
    values, valid = _band_values(np, array, read, nodata, scale, offset)
    out = (_class_counts(np, values, array.size, width * height, window)
           if read.get("class_counts") else {})
    if not values.size:
        if read.get("ranges"):
            out.update(ranges=[], ranges_note=_NO_VALID_PIXEL)
        return out
    if read.get("ranges"):
        factor = (width * height) / float(buf_w * buf_h)
        row_areas = _row_value_areas(np, read, transform, yoff, height, buf_h, factor)
        if row_areas is not None:
            out.update(_range_counts_2d_geo(np, array, read, nodata, scale, offset, factor, row_areas,
                                            int(values.size), valid_2d=valid.reshape(array.shape)))
        else:
            out.update(_range_counts(np, values, read, factor, None))
    if step > 1.0:
        out["quantiles_are_sample"] = True
    elif read.get("exact_stats") and window is None and buf_w == width and buf_h == height and xoff == 0 and yoff == 0:


        counted = int(values.size)
        cells = int(array.size)
        lo, hi = float(values.min()), float(values.max())
        sm = float(values.sum(dtype=np.float64))
        mean = sm / counted
        out["_exact_from_quantiles"] = {
            "min": lo, "max": hi, "mean": mean, "stddev": float(values.std(dtype=np.float64)), "range": hi - lo,
            "sum": sm, "pixels_counted": counted,
            "coverage_pct": round(100.0 * counted / cells, 1) if cells else 0.0,
        }
    found = np.percentile(_as_float(values), _PERCENTILES)
    return {**out, "quantiles": {f"p{p}": round(float(v), 4) for p, v in zip(_PERCENTILES, found)},
            "quantiles_note": (f"Percentiles of {int(values.size):,} valid cells"
                               + (f", read decimated by {step:.1f} in each direction" if step > 1.0 else "")
                               + ("; estimates of the full distribution, which can contain unsampled values "
                                  "and classes" if step > 1.0 else "")
                               + "."),
            "quantiles_note_hint": "class_breaks_from_quantiles"}


_NO_VALID_PIXEL = "no valid pixel in the cells read: every one is nodata"

_AUTHALIC_RADIUS_M = 6371007.181


def _row_value_areas(np, read: dict, transform, yoff: int, height: int, buf_h: int, factor: float):

    if read.get("geographic"):
        try:
            _x0, step_x, skew_x, y0, skew_y, step_y = transform
        except (TypeError, ValueError):
            return None
        if not step_x or not step_y or skew_x or skew_y:
            return None
        rows_per_value = height / float(buf_h)
        centre = y0 + step_y * (yoff + (np.arange(buf_h) + 0.5) * rows_per_value)
        half = abs(step_y) / 2.0
        band = np.abs(np.sin(np.radians(np.clip(centre + half, -90, 90)))
                      - np.sin(np.radians(np.clip(centre - half, -90, 90))))
        return _AUTHALIC_RADIUS_M ** 2 * math.radians(abs(step_x)) * band * factor
    return None


def _parse_range_bounds(ranges_arg):
    parsed = []
    for item in ranges_arg:
        try:
            low, high = item
            low = None if low is None else float(low)
            high = None if high is None else float(high)
        except (TypeError, ValueError):
            return None
        parsed.append((low, high))
    return parsed


def _range_counts_footer(read: dict, factor: float, has_areas: bool) -> dict:
    if factor > 1.0:
        note = (f"nearest-neighbour sample: pixel counts extrapolated, each value read stands for {factor:.1f} "
                "pixels; share_pct describes valid sampled cells and can miss unsampled values; "
                "low included, high excluded")
    else:
        note = "every valid pixel read; low included, high excluded"
    advice: dict = {}
    if has_areas:
        note += "; approximate areas on the WGS84 authalic sphere, using each row's latitude"
    elif not read.get("geographic"):
        note += "; no ground area: projected pixel areas can vary across the raster"
        advice = {"ranges_note_hint": "projected_no_ground_area"}
    else:
        note += "; no area: the pixel's ground size is unknown here"
    return {"ranges_note": note, **advice,
            **({"range_counts_are_sample": True} if factor > 1.0 else {})}


def _range_counts_from_histogram(np, h_vals, h_counts, counted: int, read: dict, factor: float) -> dict:

    parsed = _parse_range_bounds(read["ranges"])
    if parsed is None:
        return {"ranges_note": "ranges is a list of [low, high] pairs of numbers (null for no bound)"}
    cdf = np.empty(h_counts.size + 1, dtype=np.int64)
    cdf[0] = 0
    np.cumsum(h_counts, out=cdf[1:])
    n_vals = h_vals.size
    rows = []
    for low, high in parsed:
        lo_i = 0 if low is None else int(np.searchsorted(h_vals, low, side="left"))
        hi_i = n_vals if high is None else int(np.searchsorted(h_vals, high, side="left"))
        count = int(cdf[hi_i] - cdf[lo_i]) if hi_i > lo_i else 0
        rows.append({"low": low, "high": high, "pixels": int(round(count * factor)),
                     "share_pct": round(100.0 * count / counted, 3)})
    return {"ranges": rows, **_range_counts_footer(read, factor, has_areas=False)}


def _range_counts_2d_geo(
    np, array, read: dict, nodata, scale, offset, factor: float, row_areas, counted: int, valid_2d=None,
) -> dict:

    parsed = _parse_range_bounds(read["ranges"])
    if parsed is None:
        return {"ranges_note": "ranges is a list of [low, high] pairs of numbers (null for no bound)"}
    has_scale = scale not in (None, 1.0)
    has_offset = offset not in (None, 0.0)
    if has_scale or has_offset:
        arr2d = array.astype(np.float64) * (1.0 if scale is None else scale) + (0.0 if offset is None else offset)
    else:
        arr2d = array
    if valid_2d is None:
        is_int = array.dtype.kind in ("u", "i")
        if is_int:
            valid_2d = (array != nodata) if nodata is not None else None
        else:
            valid_2d = np.isfinite(array)
            if nodata is not None and math.isfinite(nodata):
                valid_2d &= array != nodata
        user_nodata = read.get("user_nodata") or ()
        if user_nodata:
            if valid_2d is None:
                valid_2d = np.ones(array.shape, dtype=bool)
            for u_lo, u_hi, inc_lo, inc_hi in user_nodata:
                inside = (arr2d >= u_lo) if inc_lo else (arr2d > u_lo)
                inside &= (arr2d <= u_hi) if inc_hi else (arr2d < u_hi)
                valid_2d &= ~inside
    buf = np.empty(arr2d.shape, dtype=bool)
    tmp = np.empty(arr2d.shape, dtype=bool)
    all_valid = valid_2d is None
    rows = []
    for low, high in parsed:
        if low is None and high is None:
            if all_valid:
                rc = np.full(arr2d.shape[0], arr2d.shape[1], dtype=np.int64)
            else:
                rc = np.count_nonzero(valid_2d, axis=1)
        else:
            if low is None:
                np.less(arr2d, high, out=buf)
            elif high is None:
                np.greater_equal(arr2d, low, out=buf)
            else:
                np.greater_equal(arr2d, low, out=buf)
                np.less(arr2d, high, out=tmp)
                np.logical_and(buf, tmp, out=buf)
            if not all_valid:
                np.logical_and(buf, valid_2d, out=buf)
            rc = np.count_nonzero(buf, axis=1)
        count = int(rc.sum())
        rows.append({"low": low, "high": high, "pixels": int(round(count * factor)),
                     "share_pct": round(100.0 * count / counted, 3),
                     "area_km2": round(float(np.dot(rc, row_areas)) / 1e6, 4)})
    return {"ranges": rows, **_range_counts_footer(read, factor, has_areas=True)}


def _range_counts(np, values, read: dict, factor: float, areas=None) -> dict:






    parsed = _parse_range_bounds(read["ranges"])
    if parsed is None:
        return {"ranges_note": "ranges is a list of [low, high] pairs of numbers (null for no bound)"}
    has_areas = bool(getattr(areas, "shape", None))
    buf = np.empty(values.shape, dtype=bool)
    tmp = np.empty(values.shape, dtype=bool)
    rows = []
    for low, high in parsed:
        if low is None and high is None:
            count = int(values.size)
            row = {"low": low, "high": high, "pixels": int(round(count * factor)),
                   "share_pct": round(100.0 * count / values.size, 3)}
            if has_areas:
                row["area_km2"] = round(float(areas.sum()) / 1e6, 4)
        else:
            if low is None:
                np.less(values, high, out=buf)
            elif high is None:
                np.greater_equal(values, low, out=buf)
            else:
                np.greater_equal(values, low, out=buf)
                np.less(values, high, out=tmp)
                np.logical_and(buf, tmp, out=buf)
            count = int(np.count_nonzero(buf))
            row = {"low": low, "high": high, "pixels": int(round(count * factor)),
                   "share_pct": round(100.0 * count / values.size, 3)}
            if has_areas:
                row["area_km2"] = round(float(np.sum(areas, where=buf)) / 1e6, 4)
        rows.append(row)
    return {"ranges": rows, **_range_counts_footer(read, factor, has_areas=has_areas)}


def _get_raster_band_stats(args: dict) -> dict:
    for low, high in args.get("ranges") or ():
        if low is not None and high is not None and float(low) > float(high):
            return tool_error(f"Range [{low}, {high}] has its low above its high, so it holds no value.",
                              "INVALID_ARGS", hint="raster_range_order")
    out = run_on_main_thread(_band_stats_on_main, args, True, timeout=limits.current("CALL_MAX_SECONDS_MAIN"))
    cancelled = net.current_cancel_check()
    sampled = out.pop("_sampled_read", None) if isinstance(out, dict) else None
    if sampled:
        measured = _sampled_band_stats(sampled, cancelled)
        if cancelled is not None and cancelled():
            return tool_error("The run was stopped.", "CANCELLED")
        if measured is None:

            out = run_on_main_thread(_band_stats_on_main, args, False,
                                     timeout=limits.current("CALL_MAX_SECONDS_MAIN"))
        else:
            out.update(measured)
            if not out.get("_exact_source"):
                return out
    source = out.pop("_exact_source", None) if isinstance(out, dict) else None
    quantile_read = out.pop("_quantile_read", None) if isinstance(out, dict) else None
    exact = None
    if quantile_read:
        if source:
            quantile_read["exact_stats"] = True
        q_out = _band_quantiles(quantile_read, cancelled)
        exact = q_out.pop("_exact_from_quantiles", None)
        out.update(q_out)
    if not source:
        return out
    if exact is None:
        exact = _exact_band_stats(source, int(args.get("band", 1)), cancelled)
    if cancelled is not None and cancelled():
        return tool_error("The run was stopped.", "CANCELLED")
    if exact is None:
        return out
    out.update(exact)
    for key in ("sum_is_sample", "sum_note", "sum_note_hint", "extremes_are_sample", "extremes_note",
                "measured_hint"):
        out.pop(key, None)
    out["measured"] = "every pixel"
    _coverage_note(out, exact["pixels_counted"], exact["mean"], exact["coverage_pct"])
    return out







_REMOTE_SAMPLE_PIXELS = 1_000_000


def _sampled_band_stats(read: dict, cancelled) -> dict | None:






    try:
        import numpy as np
        from osgeo import gdal
    except ImportError:
        return None
    dataset = None
    with thread_options(gdal, GDAL_PAM_ENABLED="NO"):
        try:
            dataset = gdal.OpenEx(read["source"], gdal.OF_RASTER | gdal.OF_READONLY)
            if dataset is None or read["band"] > dataset.RasterCount:
                return None
            window = _Bounds(*read["window"]) if read.get("window") else None
            xoff, yoff, width, height = _window_pixels(dataset, window)
            step = max(1.0, math.sqrt(width * height / float(_REMOTE_SAMPLE_PIXELS)))
            buf_w, buf_h = max(1, int(width / step)), max(1, int(height / step))
            raster_band = dataset.GetRasterBand(read["band"])
            array = raster_band.ReadAsArray(xoff, yoff, width, height, buf_xsize=buf_w, buf_ysize=buf_h)
            nodata = raster_band.GetNoDataValue() if read.get("source_nodata", True) else None
            scale, offset = raster_band.GetScale(), raster_band.GetOffset()
            transform = dataset.GetGeoTransform()
        except (RuntimeError, TypeError, ValueError, AttributeError, ImportError):
            return None
        finally:
            dataset = None
    if array is None or (cancelled is not None and cancelled()):
        return None
    hist = _discrete_band_histogram(np, array, read, nodata, scale, offset)
    sampled = int(array.size)
    if hist is not None:
        h_vals, h_counts = hist
        counted = int(h_counts.sum())
        coverage = round(100.0 * counted / sampled, 1) if sampled else None
        full = int(read.get("full") or 0)
        out = {"pixels_counted": counted, "coverage_pct": coverage,
               "measured": (f"approximate: a sample of {sampled:,} cells read at 1/{step:.0f} of the raster's "
                            "resolution"),
               "measured_hint": "zonal_reads_every_pixel"}
        if counted:
            stats_h = _histogram_stats(np, h_vals, h_counts, counted, sampled)
            mean = stats_h["mean"]
            out.update({k: stats_h[k] for k in ("min", "max", "mean", "stddev", "range", "sum")})
            out["quantiles"] = _histogram_quantiles(np, h_vals, h_counts, counted)
            out["quantiles_note"] = f"Percentiles of the {counted:,} valid cells of the same sample."
            out["quantiles_note_hint"] = "class_breaks_from_quantiles"
            if sampled < width * height:
                out["quantiles_are_sample"] = True
                out["quantiles_note"] += (" These estimate the full distribution, which can contain unsampled "
                                          "values and classes.")
        else:
            mean = float("nan")
            out.update({"min": None, "max": None, "mean": None, "stddev": None, "range": None, "sum": None})
        if full > sampled:
            out["sum_is_sample"] = True
            out["sum_note"] = f"Read on {sampled:,} of the raster's {full:,} pixels: sum is not its total."
            out["sum_note_hint"] = "zonal_reads_every_pixel"
            out["extremes_are_sample"] = True
            out["extremes_note"] = (f"min and max are those of the {sampled:,} cells read, not the raster's: its "
                                    "highest and lowest cells can lie between them.")
        _coverage_note(out, counted, mean, coverage, "gdal")
        if read.get("ranges") and counted:
            factor = (width * height) / float(buf_w * buf_h)
            row_areas = _row_value_areas(np, read, transform, yoff, height, buf_h, factor)
            if row_areas is not None:
                out.update(_range_counts_2d_geo(np, array, read, nodata, scale, offset, factor, row_areas, counted))
            else:
                out.update(_range_counts_from_histogram(np, h_vals, h_counts, counted, read, factor))
        elif read.get("ranges"):
            out.update({"ranges": [], "ranges_note": _NO_VALID_PIXEL})
        if read.get("class_counts"):
            out.update(_class_counts_from_pairs(h_vals, h_counts, counted, sampled, width * height, window))
        return out
    values, valid = _band_values(np, array, read, nodata, scale, offset)
    counted = int(values.size)
    coverage = round(100.0 * counted / sampled, 1) if sampled else None
    full = int(read.get("full") or 0)
    out = {"pixels_counted": counted, "coverage_pct": coverage,
           "measured": (f"approximate: a sample of {sampled:,} cells read at 1/{step:.0f} of the raster's "
                        "resolution"),
           "measured_hint": "zonal_reads_every_pixel"}
    if counted:
        lo, hi = float(values.min()), float(values.max())
        sm = float(values.sum(dtype=np.float64))
        mean = sm / counted
        out.update({"min": lo, "max": hi, "mean": mean, "stddev": float(values.std(dtype=np.float64)),
                    "range": hi - lo, "sum": sm})
        found = np.percentile(_as_float(values), _PERCENTILES)
        out["quantiles"] = {f"p{p}": round(float(v), 4) for p, v in zip(_PERCENTILES, found)}
        out["quantiles_note"] = f"Percentiles of the {counted:,} valid cells of the same sample."
        out["quantiles_note_hint"] = "class_breaks_from_quantiles"
        if sampled < width * height:
            out["quantiles_are_sample"] = True
            out["quantiles_note"] += (" These estimate the full distribution, which can contain unsampled "
                                      "values and classes.")
    else:
        mean = float("nan")
        out.update({"min": None, "max": None, "mean": None, "stddev": None, "range": None, "sum": None})
    if full > sampled:
        out["sum_is_sample"] = True
        out["sum_note"] = f"Read on {sampled:,} of the raster's {full:,} pixels: sum is not its total."
        out["sum_note_hint"] = "zonal_reads_every_pixel"
        out["extremes_are_sample"] = True
        out["extremes_note"] = (f"min and max are those of the {sampled:,} cells read, not the raster's: its "
                                "highest and lowest cells can lie between them.")
    _coverage_note(out, counted, mean, coverage, "gdal")
    if read.get("ranges") and counted:
        factor = (width * height) / float(buf_w * buf_h)
        row_areas = _row_value_areas(np, read, transform, yoff, height, buf_h, factor)
        if row_areas is not None:
            out.update(_range_counts_2d_geo(np, array, read, nodata, scale, offset, factor, row_areas,
                                            counted, valid_2d=valid.reshape(array.shape)))
        else:
            out.update(_range_counts(np, values, read, factor, None))
    elif read.get("ranges"):
        out.update({"ranges": [], "ranges_note": _NO_VALID_PIXEL})
    if read.get("class_counts"):
        out.update(_class_counts(np, values, sampled, width * height, window))
    return out


def _sample_plan(args: dict, layer, provider, band: int, window, why: str) -> dict:






    try:
        has_overviews = bool(provider.hasPyramids())
    except Exception:  # noqa: BLE001
        has_overviews = False
    if has_overviews:
        window, why = None, ""
    out = {"layer": layer.name(), "band": band, "band_count": layer.bandCount(), "crs": crs_ref(layer.crs())}
    if window is not None:
        out["measured_over"] = extent_block(window, layer.crs())
        full_extent = layer.extent()
        if not full_extent.isNull() and full_extent.width() > 0 and full_extent.height() > 0:
            out["measured_over"]["share_of_raster_pct"] = round(
                100.0 * (window.width() * window.height()) / (full_extent.width() * full_extent.height()), 2)
        out["window_note"] = f"{why}. Every number above describes that window only, not the whole raster."
        out["window_note_hint"] = "clip_measures_whole_raster"
    grid = ground.pixel_facts(layer)
    if grid:
        out["grid"] = grid
    full = int(layer.width() or 0) * int(layer.height() or 0)
    if (window is None and not is_remote_raster(layer) and full <= _EXACT_STATS_PIXELS_MAX
            and not provider.userNoDataValues(band)
            and (provider.useSourceNoDataValue(band) or not provider.sourceHasNoDataValue(band))):
        out["_exact_source"] = str(layer.source() or "")
    out["_sampled_read"] = {
        "source": str(provider.dataSourceUri() or ""), "band": band,
        "window": (None if window is None else
                   (window.xMinimum(), window.yMinimum(), window.xMaximum(), window.yMaximum())),
        "source_nodata": bool(provider.useSourceNoDataValue(band)),
        "user_nodata": [(r.min(), r.max(), QgsRasterRange.contains(r.min(), [r]), QgsRasterRange.contains(r.max(), [r]))
                        for r in provider.userNoDataValues(band)],
        "full": int(layer.width() or 0) * int(layer.height() or 0),
        "class_counts": bool(args.get("class_counts")),
        "ranges": args.get("ranges") or None,
        "geographic": bool(layer.crs().isGeographic()),
    }
    return out




_LOCAL_SAMPLE_ON_MAIN_MAX = 16_000_000


def _slow_to_sample_here(layer, provider) -> bool:






    try:
        pyramids = provider.hasPyramids()
    except Exception:  # noqa: BLE001
        pyramids = False
    if pyramids:
        return False
    source = str(provider.dataSourceUri() or "").split("|", 1)[0].lower()
    full = int(layer.width() or 0) * int(layer.height() or 0)
    return source.endswith(".vrt") or full > _LOCAL_SAMPLE_ON_MAIN_MAX


def _band_stats_on_main(args: dict, sample_in_worker: bool = False) -> dict:






    layer, error = require_raster(args["layer_name"])
    if error:
        return error

    band = int(args.get("band", 1))
    if band < 1 or band > layer.bandCount():
        return tool_error(f"Band {band} is outside the raster's 1..{layer.bandCount()} range.",
                          "INVALID_ARGS", hint="raster_band_numbering")
    provider = layer.dataProvider()
    window, why = _measured_window(layer)
    if sample_in_worker and str(layer.providerType() or "") == "gdal" and (
            is_remote_raster(layer) or _slow_to_sample_here(layer, provider)):
        return _sample_plan(args, layer, provider, band, window, why)
    try:
        from qgis.core import QgsRectangle

        extent = QgsRectangle() if window is None else window



        stats = provider.bandStatistics(band, extent=extent, sampleSize=250000)
    except Exception:  # nosec B110
        try:

            stats = provider.bandStatistics(band, sampleSize=250000)
        except Exception as e:
            return tool_error(f"Band statistics failed: {e}", "EXECUTION_FAILED")
    out = {
        "layer": layer.name(),
        "band": band,
        "band_count": layer.bandCount(),
        "crs": crs_ref(layer.crs()),
        "min": stats.minimumValue,
        "max": stats.maximumValue,
        "mean": stats.mean,
        "stddev": stats.stdDev,
        "range": stats.range,
        "sum": stats.sum,
    }
    counted = int(getattr(stats, "elementCount", 0) or 0)
    out["pixels_counted"] = counted





    read = int(getattr(stats, "width", 0) or 0) * int(getattr(stats, "height", 0) or 0)
    if read <= 0:
        read = int(layer.width() or 0) * int(layer.height() or 0)
    coverage = round(100.0 * counted / read, 1) if read > 0 and counted <= read else None
    if coverage is not None:
        out["coverage_pct"] = coverage
    full = int(layer.width() or 0) * int(layer.height() or 0)
    if full > read > 0:



        out["sum_is_sample"] = True
        out["sum_note"] = f"Read on {read:,} of the raster's {full:,} pixels: sum is not its total."
        out["sum_note_hint"] = "zonal_reads_every_pixel"




        out["extremes_are_sample"] = True
        out["extremes_note"] = (f"min and max are those of the {read:,} pixels read, not the raster's: its "
                                "highest and lowest cells can lie between them.")
        out["measured"] = f"approximate: QGIS's sample of {read:,} cells"
        if (window is None and full <= _EXACT_STATS_PIXELS_MAX and layer.providerType() == "gdal"
                and not is_remote_raster(layer) and not provider.userNoDataValues(band)
                and (provider.useSourceNoDataValue(band) or not provider.sourceHasNoDataValue(band))):
            out["_exact_source"] = str(layer.source() or "")
    _coverage_note(out, counted, float(stats.mean), coverage, str(layer.providerType() or "").lower())
    if window is not None:
        out["measured_over"] = extent_block(window, layer.crs())
        full_extent = layer.extent()
        if not full_extent.isNull() and full_extent.width() > 0 and full_extent.height() > 0:
            out["measured_over"]["share_of_raster_pct"] = round(
                100.0 * (window.width() * window.height()) / (full_extent.width() * full_extent.height()), 2)
        out["window_note"] = f"{why}. Every number above describes that window only, not the whole raster."
        out["window_note_hint"] = "clip_measures_whole_raster"
    elif read <= 0:


        out["sum_is_sample"] = True
        out["sum_note"] = (f"Read on {counted:,} cells; how many the band holds could not be read here, so "
                           "sum is the sum of those cells and not the band's total.")

    grid = ground.pixel_facts(layer)
    if grid:
        out["grid"] = grid
    if args.get("class_counts") and layer.providerType() != "gdal":
        out["class_counts_note"] = "the source is not a GDAL raster (a tile service or a WMS has no class table)"
    ranges = args.get("ranges")
    if ranges and layer.providerType() != "gdal":
        out["ranges_note"] = "the source is not a GDAL raster (a tile service or a WMS has no pixel values to count)"
    if layer.providerType() == "gdal":

        out["_quantile_read"] = {
            "class_counts": bool(args.get("class_counts")),
            "ranges": ranges or None,
            "geographic": bool(layer.crs().isGeographic()),
            "source": str(provider.dataSourceUri() or ""), "band": band,
            "window": (None if window is None else
                       (window.xMinimum(), window.yMinimum(), window.xMaximum(), window.yMaximum())),
            "source_nodata": bool(provider.useSourceNoDataValue(band)),
            "user_nodata": [(r.min(), r.max(),
                             QgsRasterRange.contains(r.min(), [r]), QgsRasterRange.contains(r.max(), [r]))
                            for r in provider.userNoDataValues(band)],
        }
    return out


_CLASS_COUNT_MAX_CLASSES = 256


def _window_pixels(dataset, window) -> tuple:





    width, height = dataset.RasterXSize, dataset.RasterYSize
    if window is None:
        return 0, 0, width, height
    try:
        origin_x, step_x, _, origin_y, _, step_y = dataset.GetGeoTransform()
        if not step_x or not step_y:
            return 0, 0, width, height
        left = int(max(0, min(width - 1, (window.xMinimum() - origin_x) / step_x)))
        right = int(max(1, min(width, math.ceil((window.xMaximum() - origin_x) / step_x))))
        top = int(max(0, min(height - 1, (window.yMaximum() - origin_y) / step_y)))
        bottom = int(max(1, min(height, math.ceil((window.yMinimum() - origin_y) / step_y))))
    except Exception:  # noqa: BLE001
        return 0, 0, width, height
    if right <= left or bottom <= top:
        return 0, 0, width, height
    return left, top, right - left, bottom - top


def _class_counts(np, valid_values, sampled: int, cells: int, window=None) -> dict:




    values, counts = np.unique(valid_values, return_counts=True)
    return _class_counts_from_pairs(values, counts, int(valid_values.size), sampled, cells, window)


def _get_provider_capabilities(args: dict) -> dict:
    from qgis.core import QgsVectorDataProvider

    layer = resolve_layer(args["layer_name"])
    if not layer:
        return layer_not_found(args["layer_name"])
    if not isinstance(layer, QgsVectorLayer):
        return _not_a_vector_error(layer)

    provider = layer.dataProvider()
    caps = provider.capabilities()
    names = []
    for cap in (
        "AddFeatures", "DeleteFeatures", "ChangeAttributeValues", "ChangeGeometries",
        "AddAttributes", "DeleteAttributes", "RenameAttributes", "CreateSpatialIndex",
        "SelectAtId", "TransactionSupport",
    ):
        flag = getattr(QgsVectorDataProvider, cap, None)
        try:
            if flag is not None and (caps & flag):
                names.append(cap)
        except Exception:  # nosec B112
            continue
    storage = None
    try:
        storage = provider.storageType()
    except Exception:  # nosec B110
        pass
    result = {
        "layer": layer.name(),
        "editable": layer.isEditable(),
        "read_only": layer.readOnly(),
        "storage": storage,
        "capabilities": names,
    }


    facts = vector_write.storage_facts(layer)
    result["path"] = facts["path"]
    result["field_name_limit"] = vector_write.field_name_limit(layer)
    blocked = vector_write.cannot_edit_error(layer, "edit") if not layer.isEditable() else None
    if blocked is not None and blocked.get("reason") != "start_editing_refused":
        result["writable"] = False
        result["not_writable_reason"] = blocked.get("reason")
        result["not_writable_detail"] = blocked.get("_error")
    else:
        result["writable"] = bool(names)
    if result["field_name_limit"]:
        result["note"] = (f"This format keeps field names to {result['field_name_limit']} characters of plain "
                          "ASCII; longer names are shortened when they are written.")
    return result


def _check_geometry_validity(args: dict) -> dict:

    ready = run_on_main_thread(_validity_layer, args, timeout=300)
    return _validity(args, **ready) if "rows" in ready else ready


def _validity_layer(args: dict) -> dict:

    from . import whole_file

    name = args.get("layer_name")
    if not name:


        from qgis.utils import iface
        active = iface.activeLayer() if iface else None
        if not isinstance(active, QgsVectorLayer):
            return tool_error("No layer named and no vector layer is active.", "INVALID_ARGS",
                              hint="no_layer_named")
        layer, name = active, active.name()
    else:
        layer, error = require_vector(name)
        if error:
            return error
    if source_gone(layer):
        return source_gone_error(layer)
    if is_web_vector(layer):
        return tool_error(
            f"Layer {layer.name()!r} is read over the network; copy or clip a local subset before checking "
            "geometry validity.",
            "INVALID_ARGS", hint="remote_vector_check_geometry", layer=layer.name())
    rows, refused = safe_feature_source(layer)
    if refused:
        return refused



    total = None if whole_file.costly(layer) else loaded_feature_count(layer, feature_count_of(layer))
    return {"name": layer.name(), "rows": rows, "total": total}




_VALIDITY_SECONDS = 60.0


def _validity(args: dict, name: str, rows, total: int | None) -> dict:
    from . import whole_file

    limit = min(max(int(args.get("limit", 50) or 50), 1), 500)
    max_checked = 100_000



    budget = VertexBudget(_VALIDITY_SECONDS)
    max_vertices = budget.per_geometry
    cancelled = net.current_cancel_check()
    checked = 0
    invalid = []
    too_large = []
    stopped = None
    complete = False
    for feat in rows.getFeatures(feature_request(attributes=[])):
        if checked >= max_checked or (cancelled is not None and cancelled()):
            break
        stopped = budget.exhausted()
        if stopped:
            break
        checked += 1
        geom = feat.geometry()
        if geom is None or geom.isEmpty():
            continue
        vertices = budget.oversize(geom)
        if vertices:

            too_large.append({"_fid": feat.id(), "vertices": vertices})
            continue
        try:
            if geom.isGeosValid():
                continue
            reasons = _invalid_reasons(geom)
        except Exception:
            reasons = ["invalid geometry"]
        invalid.append({"_fid": feat.id(), "reasons": reasons or ["invalid geometry"]})
        if len(invalid) >= limit:
            break
    else:
        complete = True
    if total is None:
        counted = {"count": checked} if complete else whole_file.read(rows, shapes=False)
        total = counted["count"] if counted else -1


    complete = complete or (total >= 0 and checked >= total)
    out = {
        "layer": name,
        "checked": checked,
        "total": total,
        "invalid_count": len(invalid),
        "invalid": invalid,
        "all_valid": len(invalid) == 0 and complete and not too_large,
        "complete": complete,
        "features_omitted": max(0, total - checked) if total >= 0 else None,
    }
    if too_large:
        out["unchecked_large"] = too_large[:limit]
        out["unchecked_large_count"] = len(too_large)
        out["note"] = (
            f"{len(too_large)} geometr{'y' if len(too_large) == 1 else 'ies'} over {max_vertices:,} "
            f"vertices were counted but not checked: validating one of that size holds QGIS for minutes."
        )
        out["note_hint"] = "large_geometries_unchecked"
    if stopped:
        out["stopped"] = stopped
        out["suggestion"] = (
            f"The check stopped after {checked} of {total} features "
            f"({budget.stop_reason(stopped)} reached)."
        )
        out["suggestion_hint"] = "validity_check_stopped"
    return out


def _invalid_reasons(geom) -> list:







    engine = enum_member(QgsGeometry, "ValidationMethod", "ValidatorGeos", None)
    if engine is None:
        try:
            from qgis.core import Qgis
            engine = enum_member(Qgis, "GeometryValidationEngine", "Geos", None)
        except ImportError:
            engine = None
    reasons = []
    try:
        errors = geom.validateGeometry(engine) if engine is not None else geom.validateGeometry()
    except Exception:  # noqa: BLE001
        return []
    for err in errors:
        reasons.append(err.what())
        if len(reasons) >= 3:
            break
    return reasons
