# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import os

from ..core import background, net
from ..core.context_layers import _FAST_COUNT_DRIVERS, reads_whole_file, source_kind
from ..core.feature_requests import feature_request
from .layer_lookup import require_vector, safe_feature_source

_STOP_EVERY = 1024

_LARGE_BYTES = 5 * 1024 * 1024


def costly(layer, filtered: bool = False) -> bool:


    if reads_whole_file(layer):
        return True
    if layer.providerType() != "ogr" or source_kind(layer) != "file":
        return False
    source = layer.source()
    if (layer.dataProvider().storageType() in _FAST_COUNT_DRIVERS and not filtered and not layer.subsetString()
            and "|geometrytype=" not in source.lower()):
        return False
    try:
        return os.path.getsize(source.split("|", 1)[0]) >= _LARGE_BYTES
    except OSError:
        return False


def info_apart(args: dict) -> bool:

    return _named(args) if str(args.get("detail") or "").strip().casefold() == "full" else False


def filter_apart(args: dict) -> bool:

    return _named(args, filtered=bool(str(args.get("filter") or "").strip()))


def _named(args: dict, filtered: bool = False) -> bool:
    layer, error = require_vector(str(args.get("layer_name") or ""))
    return error is None and costly(layer, filtered)


def source(layer):

    return safe_feature_source(layer)[0] if costly(layer) else None


def read(rows, shapes: bool = True) -> dict | None:

    from qgis.core import QgsFeature, QgsRectangle

    stopped = net.current_cancel_check()
    count, extent, first = 0, QgsRectangle(), None
    features = rows.getFeatures(feature_request(attributes=[], geometry=shapes))
    try:
        for count, feature in enumerate(features, start=1):  # noqa: B007
            if shapes and feature.hasGeometry():
                extent.combineExtentWith(feature.geometry().boundingBox())
                first = first or QgsFeature(feature)
            if count % _STOP_EVERY == 0 and stopped is not None and stopped():
                return None
    finally:
        features.close()
    return {"count": count, "extent": extent, "first": first}


def on_main(fn, *args):
    return background.run_on_main_thread(fn, *args, timeout=300)
