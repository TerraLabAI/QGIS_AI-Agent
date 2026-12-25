# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import os
import time


SCAN_LIMIT = 200_000


def _input_layers(parameters) -> list:
    from qgis.core import QgsProject, QgsVectorLayer

    found = []
    for value in parameters.values() if isinstance(parameters, dict) else ():
        for item in value if isinstance(value, (list, tuple)) else (value,):
            if isinstance(item, QgsVectorLayer):
                found.append(item)
            elif isinstance(item, str) and item:
                layer = QgsProject.instance().mapLayer(item)
                named = layer if layer is not None else next(iter(QgsProject.instance().mapLayersByName(item)), None)
                if named is None and os.path.isfile(item.split("|", 1)[0]):

                    opened = QgsVectorLayer(item, os.path.basename(item.split("|", 1)[0]), "ogr")
                    named = opened if opened.isValid() else None
                if isinstance(named, QgsVectorLayer):
                    found.append(named)
    return found


def first_invalid(parameters) -> dict:






    from qgis.core import QgsFeatureRequest

    from . import limits
    from .bounded_read import read_rows
    from .layer_order import is_remote_vector

    seconds = float(limits.current("GEOMETRY_CHECK_SECONDS"))
    deadline = time.monotonic() + seconds
    read = 0

    def look(features) -> tuple:

        nonlocal read
        for feature in features:
            read += 1
            if read > SCAN_LIMIT or time.monotonic() > deadline:
                return None, False
            geometry = feature.geometry()
            if not geometry.isNull() and not geometry.isGeosValid():
                return feature.id(), False
        return None, True

    for layer in _input_layers(parameters):
        if is_remote_vector(layer):
            continue
        fid, go_on = read_rows(layer, QgsFeatureRequest().setNoAttributes(), look) or (None, False)
        if fid is not None:
            return {"fid": fid, "layer": layer.name()}
        if not go_on:
            return {}
    return {}


def facts(parameters, context=None) -> dict:





    found = first_invalid(parameters)
    return dict(found, hint="invalid_geometry") if found else {}
