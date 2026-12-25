# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import os
import time

from qgis.core import (
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsProject,
    QgsRectangle,
    QgsWkbTypes,
)

from ..core.logger import log_debug
from ..core.qt_compat import enum_member
from .project_tools import is_remote_raster

ALGORITHMS = frozenset({"native:zonalstatisticsfb"})
SMALL_PIXELS = 36


NARROW_PIXELS = 3

_MAX_CELLS = 1_024
_MAX_CELLS_A_RUN = 60_000
MAX_ZONES = 1_000

_BUDGET_S = 2.0
_MAX_FEATURES = 20_000

_WEIGHTED = {0: "count", 1: "sum", 2: "mean"}


def report(out: dict, algorithm_id: str, parameters: dict, layer) -> None:






    if str(algorithm_id or "").lower() not in ALGORITHMS:
        return
    try:
        found = refine(parameters if isinstance(parameters, dict) else {}, layer)
    except Exception as error:  # noqa: BLE001
        log_debug(f"zonal_exact: {error!r}")
        found = {"exact": False, "why": "error"}
    if found:
        out["small_zones"] = found


def refine(parameters: dict, layer) -> dict | None:

    if layer is None or not hasattr(layer, "fields"):
        return {"exact": False, "why": "output_not_in_project"}
    raster = _raster(parameters.get("INPUT_RASTER"))
    if raster is None or layer.geometryType() != enum_member(QgsWkbTypes, "GeometryType", "PolygonGeometry"):
        return None
    band = int(parameters.get("RASTER_BAND") or 1)
    codes = [int(code) for code in (parameters.get("STATISTICS") or [0, 1, 2])]
    prefix = str(parameters.get("COLUMN_PREFIX") or "_")
    fields = layer.fields()
    columns = {code: fields.indexOf(prefix + _WEIGHTED[code]) for code in codes if code in _WEIGHTED}
    columns = {code: index for code, index in columns.items() if index >= 0}
    grid = _grid(raster)
    if not columns or grid is None:
        return None
    if layer.featureCount() > _MAX_FEATURES:
        return {"exact": False, "why": "too_many_features"}

    small, too_many = _small_zones(layer, raster, grid)
    if not small:
        return None
    if too_many == "zones":
        return {"exact": False, "why": "too_many_zones", "zones_over": MAX_ZONES}
    if too_many:
        return {"exact": False, "why": "too_many_pixels", "pixels_over": _MAX_CELLS_A_RUN}
    left = {"exact": False, "zones": len(small)}
    provider = raster.dataProvider()
    source = raster.source()
    if (provider.name() != "gdal" or is_remote_raster(raster) or not os.path.isfile(source)
            or source.lower().endswith(".vrt")):

        return {**left, "why": "raster_not_local_file"}
    deadline = time.monotonic() + _BUDGET_S
    changes = {}
    for fid, geometry in small:
        if time.monotonic() > deadline:
            return {**left, "why": "slow_raster"}
        weight, total = _weighted(geometry, provider, band, grid)
        if weight <= 0:
            continue
        values = {0: weight, 1: total, 2: total / weight}
        changes[fid] = {index: values[code] for code, index in columns.items()}
    if changes and not layer.dataProvider().changeAttributeValues(changes):
        return {**left, "why": "write_refused"}
    return {"exact": True, "zones": len(changes), "columns": [fields.at(index).name() for index in columns.values()]}


def _raster(value):

    if hasattr(value, "rasterUnitsPerPixelX"):
        return value
    project = QgsProject.instance()
    layer = project.mapLayer(str(value or ""))
    if layer is None:
        named = project.mapLayersByName(str(value or ""))
        layer = named[0] if len(named) == 1 else None
    return layer if hasattr(layer, "rasterUnitsPerPixelX") else None


def _grid(raster):

    extent, columns, rows = raster.extent(), int(raster.width()), int(raster.height())
    width, height = float(raster.rasterUnitsPerPixelX()), float(raster.rasterUnitsPerPixelY())
    if columns <= 0 or rows <= 0 or width <= 0 or height <= 0:
        return None

    if abs(extent.width() - columns * width) > width * 1e-6 or abs(extent.height() - rows * height) > height * 1e-6:
        return None
    return extent.xMinimum(), extent.yMaximum(), width, height, columns, rows


def _small_zones(layer, raster, grid) -> tuple:


    pixel = grid[2] * grid[3]
    transform = None
    if layer.crs() != raster.crs():
        transform = QgsCoordinateTransform(layer.crs(), raster.crs(), QgsProject.instance())
    found = []
    cells = 0.0
    for feature in layer.getFeatures(QgsFeatureRequest().setNoAttributes()):
        geometry = feature.geometry()
        if geometry is None or geometry.isEmpty():
            continue
        if transform is not None and geometry.transform(transform) != 0:
            continue
        if not is_small(geometry, pixel):
            continue
        box = geometry.boundingBox()
        cells += (box.width() / grid[2] + 1) * (box.height() / grid[3] + 1)
        found.append((feature.id(), geometry))
        if len(found) > MAX_ZONES:
            return found, "zones"
        if cells > _MAX_CELLS_A_RUN:
            return found, "pixels"
    return found, ""


def is_small(geometry, pixel: float) -> bool:


    area = geometry.area()
    if area >= SMALL_PIXELS * pixel and 2 * area >= NARROW_PIXELS * pixel ** 0.5 * geometry.length():
        return False
    box = geometry.boundingBox()
    side = pixel ** 0.5
    return (box.width() / side + 1) * (box.height() / side + 1) <= _MAX_CELLS


def _weighted(geometry, provider, band: int, grid) -> tuple:

    left, top, width, height, columns, rows = grid
    box = geometry.boundingBox()
    first_column = max(0, int((box.xMinimum() - left) // width))
    last_column = min(columns - 1, int((box.xMaximum() - left) // width))
    first_row = max(0, int((top - box.yMaximum()) // height))
    last_row = min(rows - 1, int((top - box.yMinimum()) // height))
    if last_column < first_column or last_row < first_row:
        return 0.0, 0.0
    across, down = last_column - first_column + 1, last_row - first_row + 1
    x0, y0 = left + first_column * width, top - first_row * height
    block = provider.block(band, QgsRectangle(x0, y0 - down * height, x0 + across * width, y0), across, down)
    pixel = width * height
    weight = total = 0.0
    for row in range(down):
        for column in range(across):
            if block.isNoData(row, column):
                continue
            cell = QgsRectangle(x0 + column * width, y0 - (row + 1) * height,
                                x0 + (column + 1) * width, y0 - row * height)

            share = geometry.clipped(cell).area() / pixel
            if share > 0:
                weight += share

                total += share * block.value(row, column)
    return weight, total
