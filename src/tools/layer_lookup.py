# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import difflib
import threading

from ..core import background, ground
from ..core.context_layers import crs_units
from ..core.crs_ref import crs_ref
from ..core.snapshot_features import expression_fields, feature_source
from ..core.tool_registry import tool_error
from ._compat import is_raster, is_vector
from ._layers import invalid_layer_error, layer_not_found, resolve_layer, unreadable_error


def safe_feature_source(layer):






    from qgis.core import Qgis

    from ..core import layer_order
    from ..core.qt_compat import qt_deleted
    from ._layers import SOURCE_GONE_NOTE

    if layer is None or qt_deleted(layer) or not layer.isValid() or layer_order.source_gone(layer):
        here = layer is not None and not qt_deleted(layer)
        invalid = unreadable_error(layer) if here else None
        if invalid is not None:
            return None, invalid
        name = layer.name() if here else "layer"
        return None, tool_error(
            f"Layer {name!r} has no readable data source ({SOURCE_GONE_NOTE}).",
            "INVALID_ARGS", hint="layer_source_gone", layer=name)
    unreadable = unreadable_error(layer)
    if unreadable is not None:
        return None, unreadable
    if Qgis.QGIS_VERSION_INT == _ONE_READ_QGIS and expression_fields(layer.fields()):
        return _SourcePerRead(layer), None
    return feature_source(layer), None





_ONE_READ_QGIS = 40400


def cached_where_direct_kills(join):



    from qgis.core import Qgis

    if Qgis.QGIS_VERSION_INT == _ONE_READ_QGIS and not join.isUsingMemoryCache():
        layer = join.joinLayer()
        if layer is not None and expression_fields(layer.fields()):
            join.setUsingMemoryCache(True)
    return join


def cache_joins_to(layer) -> None:


    from qgis.core import Qgis, QgsProject, QgsVectorLayer, QgsVectorLayerJoinInfo

    if Qgis.QGIS_VERSION_INT != _ONE_READ_QGIS:
        return
    for other in QgsProject.instance().mapLayers().values():
        if not isinstance(other, QgsVectorLayer):
            continue
        for join in other.vectorJoins():
            if join.joinLayerId() == layer.id() and not join.isUsingMemoryCache():
                cached = QgsVectorLayerJoinInfo(join)
                cached.setUsingMemoryCache(True)
                other.removeJoin(layer.id())
                other.addJoin(cached)



_SPARE_SOURCES = 3


class _SourcePerRead:



    def __init__(self, layer):
        self._layer = layer
        self._virtual = set(expression_fields(layer.fields()))
        self._lock = threading.Lock()
        self._plain = feature_source(layer)
        self._spare = [feature_source(layer) for _ in range(_SPARE_SOURCES)]
        self._spent = []

    def __getattr__(self, name):
        return getattr(self._plain, name)

    def getFeatures(self, request=None):  # noqa: N802
        if request is None:
            return self._fresh().getFeatures()
        return (self._fresh() if self._evaluates(request) else self._plain).getFeatures(request)

    def _evaluates(self, request) -> bool:

        from qgis.core import QgsFeatureRequest

        from ..core.qt_compat import enum_member
        if not request.flags() & enum_member(QgsFeatureRequest, "Flag", "SubsetOfAttributes"):
            return True
        if self._virtual.intersection(request.subsetOfAttributes()) or request.orderBy().list():
            return True
        expression = request.filterExpression()
        return expression is not None and bool(expression.expression())

    def _fresh(self):
        with self._lock:
            source = self._spare.pop() if self._spare else None
        if source is None:
            source = background.run_on_main_thread(self._build, timeout=30)
        with self._lock:
            self._spent.append(source)
        return source

    def _build(self):
        from ..core import layer_order
        from ..core.qt_compat import qt_deleted
        layer = self._layer
        if qt_deleted(layer) or not layer.isValid() or layer_order.source_gone(layer):
            raise RuntimeError("The layer left the project while it was read.")
        return feature_source(layer)


def require_vector(name_or_id: str, role: str = "", hint: str = "layer_not_vector"):







    return _require(name_or_id, role, is_vector, "vector", hint)


def require_raster(name_or_id: str, role: str = "", hint: str = "layer_not_raster"):

    return _require(name_or_id, role, is_raster, "raster", hint)


def _require(name_or_id, role: str, fits, wanted: str, hint: str):
    layer = resolve_layer(str(name_or_id or ""))
    if layer is None:
        error = layer_not_found(str(name_or_id or ""))
        if role:
            error["_error"] = f"{role}: {error.get('_error', '')}"
        return None, error
    if not fits(layer):
        kind = type(layer).__name__.replace("Qgs", "").replace("Layer", "").lower() or "other"
        lead = f"{role} " if role else "Layer "
        return None, tool_error(f"{lead}{layer.name()!r} is a {kind} layer, not a {wanted} layer.",
                                "INVALID_ARGS", hint=hint, layer=layer.name(), kind=kind)
    error = invalid_layer_error(layer)
    return (None, error) if error else (layer, None)


def extent_block(extent, crs) -> dict:















    block = {"xmin": extent.xMinimum(), "ymin": extent.yMinimum(),
             "xmax": extent.xMaximum(), "ymax": extent.yMaximum(),
             "crs": crs_ref(crs)}
    if crs is None or not crs.isValid():
        return block
    try:
        block["units"] = crs_units(crs)

        digits = 6 if crs.isGeographic() else 2
        width, height = extent.width(), extent.height()
        block["width"] = round(width, digits)
        block["height"] = round(height, digits)
        centre = extent.center()
        scale = ground.metres_per_unit(crs, centre.x(), centre.y())
    except Exception:  # noqa: BLE001
        return block
    if ground.distorted(scale):
        block["ground_width_m"] = round(width * scale, 1)
        block["ground_height_m"] = round(height * scale, 1)
    return block


def _field_not_found_error(layer, field_name: str) -> dict:




    all_fields = [f.name() for f in layer.fields()]
    suggestions = difflib.get_close_matches(field_name, all_fields, n=3, cutoff=0.5)
    msg = f"The layer {layer.name()!r} has no field {field_name!r}."
    if suggestions:
        msg += f" Did you mean: {', '.join(repr(s) for s in suggestions)}?"
    elif all_fields:
        msg += f" Available: {', '.join(repr(n) for n in all_fields[:12])}"
    if suggestions:
        coded = {"hint": "field_closest", "closest": suggestions[0]}
    elif all_fields:
        coded = {"hint": "field_not_on_layer"}
    else:
        coded = {"hint": "layer_no_fields"}
    return tool_error(msg, "INVALID_ARGS", **coded, _suggestions=suggestions, fields=all_fields)


def _duplicate_layer_names(project) -> set[str]:

    seen: dict[str, int] = {}
    for layer in project.mapLayers().values():
        name = layer.name()
        seen[name] = seen.get(name, 0) + 1
    return {name for name, count in seen.items() if count > 1}


def _geometry_type_name(layer) -> str:
    geom = layer.geometryType()
    return geom.name if hasattr(geom, "name") else str(geom)


def _is_qgis_null(value) -> bool:






    try:
        from qgis.core import NULL
        if value is NULL:
            return True
        return bool(value == NULL)
    except Exception:  # nosec B110
        return False


def _jsonable_value(value):

    try:
        from qgis.core import QgsGeometry
        if isinstance(value, QgsGeometry):
            return value.asWkt(precision=6)
    except Exception:  # nosec B110
        pass
    if value is None or _is_qgis_null(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable_value(v) for v in value]
    if type(value).__name__ in ("QDate", "QDateTime", "QTime"):
        from ..core.serialization import qt_temporal_text

        return qt_temporal_text(value)
    return str(value)
