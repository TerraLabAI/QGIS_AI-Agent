# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import threading
import time

from . import background
from .layer_order import source_gone
from .qt_compat import qt_deleted

SECONDS = 2.0

_SLOW: dict = {}
_SLOW_KEPT = 256
_SLOW_FOR_S = 600.0


class _Late(Exception):
    pass


def read_rows(layer, request, work, seconds: float = SECONDS):





    if layer is None or qt_deleted(layer) or not layer.isValid() or source_gone(layer):
        return None
    if threading.current_thread() is not threading.main_thread() or layer.providerType() == "memory":
        try:
            return _read(layer, request, work)
        except Exception:  # noqa: BLE001
            return None
    evaluates = _evaluates(layer, request)
    key = (layer.id(), layer.source(), evaluates)
    if time.monotonic() - _SLOW.get(key, -_SLOW_FOR_S) < _SLOW_FOR_S:
        return None
    if evaluates and _kills(layer):
        return None
    if evaluates:
        try:
            return _read(layer, request, lambda features: work(_until(features, time.monotonic() + seconds)))
        except _Late:
            _remember(key)
        except Exception:  # noqa: BLE001  # nosec B110
            pass
        return None
    from qgis.core import QgsFeedback

    from .snapshot_features import feature_source

    answer, over, feedback = [], threading.Event(), QgsFeedback()
    if hasattr(request, "setFeedback"):
        request.setFeedback(feedback)

    def reader(source, held):
        try:
            answer.append(_read(source, request, work))
        except Exception:  # noqa: BLE001  # nosec B110
            pass
        finally:
            over.set()

    background.start_kept_thread(reader, feature_source(layer), feedback, name="ai-agent-bounded-read")
    if not over.wait(seconds):
        feedback.cancel()
        _remember(key)
        return None
    return answer[0] if answer else None


def _remember(key) -> None:
    _SLOW.pop(key, None)
    while len(_SLOW) >= _SLOW_KEPT:
        _SLOW.pop(next(iter(_SLOW)), None)
    _SLOW[key] = time.monotonic()


def _evaluates(layer, request) -> bool:

    from qgis.core import QgsFeatureRequest

    from .qt_compat import enum_member
    from .snapshot_features import expression_fields

    fields = layer.fields()
    wanted = set(range(fields.count()))
    if request.flags() & enum_member(QgsFeatureRequest, "Flag", "SubsetOfAttributes"):
        wanted &= set(request.subsetOfAttributes())
    if wanted & set(expression_fields(fields)):
        return True
    joined = (join.joinLayer() for join in layer.vectorJoins()) if wanted else ()
    return any(other is not None and expression_fields(other.fields()) for other in joined)


def _kills(layer) -> bool:


    from qgis.core import Qgis

    from .snapshot_features import expression_fields

    return Qgis.QGIS_VERSION_INT == 40400 and any(
        join.joinLayer() is not None and not join.isUsingMemoryCache()
        and expression_fields(join.joinLayer().fields()) for join in layer.vectorJoins())


def _until(features, deadline: float):
    for feature in features:
        yield feature
        if time.monotonic() > deadline:
            raise _Late


def _read(source, request, work):
    features = source.getFeatures(request)
    try:
        return work(features)
    finally:
        features.close()
