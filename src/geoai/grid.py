# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import math
from dataclasses import dataclass

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)

from ..core import tool_rules
from ..core.tool_registry import ServedValueMissing


def _geoai() -> dict:
    return tool_rules.section("geoai")


def _shapes() -> tuple:
    raw = _geoai().get("grid_shapes")
    if isinstance(raw, list) and raw:
        return tuple((str(r[0]), int(r[1]), int(r[2])) for r in raw)
    raise ServedValueMissing("tool_rules.geoai.grid_shapes")


def _num(key: str, default: float | None = None) -> float:

    val = _geoai().get(key)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if default is None:
        raise ServedValueMissing(f"tool_rules.geoai.{key}")
    return default


@dataclass(frozen=True)
class ImageGrid:
    extent: tuple
    crs_authid: str
    crs_wkt: str
    width: int
    height: int
    ratio: str
    rings: tuple = ()

    @property
    def rectangle(self) -> QgsRectangle:
        return QgsRectangle(*self.extent)

    @property
    def crs(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem.fromWkt(self.crs_wkt)

    def scaled(self, long_side: int) -> tuple:

        factor = long_side / max(self.width, self.height)
        return max(1, round(self.width * factor)), max(1, round(self.height * factor))

    def sent_size(self) -> tuple:

        _ratio, w, h = _nearest_shape(self.width, self.height)
        align = int(_num("align_px"))
        max_side = int(_num("max_side"))
        sent_budget = _num("sent_budget", float(max(w, h)))
        cell_w, cell_h = w // 2 // align, h // 2 // align
        common = math.gcd(cell_w, cell_h) or 1
        unit_w, unit_h = cell_w // common * align, cell_h // common * align
        most = max_side // max(1, max(unit_w, unit_h))
        n = min(most, max(1, round(math.sqrt(sent_budget ** 2 / max(1, unit_w * unit_h)))))
        return unit_w * n, unit_h * n

    def bbox_wgs84(self) -> dict:
        to_wgs = QgsCoordinateTransform(self.crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        wgs = to_wgs.transformBoundingBox(self.rectangle)
        return {"west": wgs.xMinimum(), "south": wgs.yMinimum(), "east": wgs.xMaximum(), "north": wgs.yMaximum()}

    def ground_resolution_m(self) -> float | None:
        measure = QgsDistanceArea()
        measure.setSourceCrs(self.crs, QgsProject.instance().transformContext())
        measure.setEllipsoid("WGS84")
        xmin, ymin, xmax, ymax = self.extent
        mid = (ymin + ymax) / 2
        try:
            metres = measure.measureLine(QgsPointXY(xmin, mid), QgsPointXY(xmax, mid))
        except Exception:  # noqa: BLE001
            return None
        return round(metres / self.width, 3) if metres and math.isfinite(metres) else None


def _nearest_shape(width: float, height: float) -> tuple:
    wanted = math.log(width / height)
    return min(_shapes(), key=lambda s: abs(math.log(s[1] / s[2]) - wanted))


def _with_context(box: QgsRectangle, crs) -> QgsRectangle:

    context = _num("context_margin")
    min_frame_m = _num("min_frame_m")
    long_side = max(box.width(), box.height())
    side = long_side * (1 + 2 * context)
    measure = QgsDistanceArea()
    measure.setSourceCrs(crs, QgsProject.instance().transformContext())
    measure.setEllipsoid("WGS84")
    mid = box.center()
    try:
        if box.width() >= box.height():
            p1, p2 = QgsPointXY(mid.x() - long_side / 2, mid.y()), QgsPointXY(mid.x() + long_side / 2, mid.y())
        else:
            p1, p2 = QgsPointXY(mid.x(), mid.y() - long_side / 2), QgsPointXY(mid.x(), mid.y() + long_side / 2)
        metres = measure.measureLine(p1, p2)
    except Exception:  # noqa: BLE001
        metres = 0.0
    if metres and metres * (1 + 2 * context) < min_frame_m:
        side = long_side * min_frame_m / metres
    grow = (side - long_side) / 2
    return QgsRectangle(box.xMinimum() - grow, box.yMinimum() - grow, box.xMaximum() + grow, box.yMaximum() + grow)


def _widened(box: QgsRectangle, ratio: tuple) -> QgsRectangle:
    target = ratio[0] / ratio[1]
    width, height = box.width(), box.height()
    if width / height > target:
        height = width / target
    else:
        width = height * target
    centre = box.center()
    return QgsRectangle(centre.x() - width / 2, centre.y() - height / 2,
                        centre.x() + width / 2, centre.y() + height / 2)


def _pixel_rings(geometry: QgsGeometry, extent: tuple, width: int, height: int) -> tuple:
    xmin, ymin, xmax, ymax = extent
    sx, sy = width / (xmax - xmin), height / (ymax - ymin)
    parts = geometry.asMultiPolygon() if geometry.isMultipart() else [geometry.asPolygon()]
    return tuple(tuple(((p.x() - xmin) * sx, (ymax - p.y()) * sy) for p in ring)
                 for polygon in parts for ring in polygon)


def around(box: QgsRectangle, crs, outline: QgsGeometry | None = None) -> ImageGrid | None:



    if box.isEmpty() or box.width() <= 0 or box.height() <= 0:
        return None
    if outline is not None:
        box = _with_context(box, crs)
    ratio, width, height = _nearest_shape(box.width(), box.height())

    widened = _widened(box, (width, height))
    extent = (widened.xMinimum(), widened.yMinimum(), widened.xMaximum(), widened.yMaximum())
    rings = _pixel_rings(outline, extent, width, height) if outline is not None else ()
    return ImageGrid(extent, crs.authid(), crs.toWkt(), width, height, ratio, rings)


def of_result(layer, outline: QgsGeometry | None = None) -> ImageGrid:


    rect = layer.extent()
    width, height = layer.width(), layer.height()
    if rect.isNull() or rect.isEmpty() or width <= 0 or height <= 0:
        raise ValueError(f"Layer '{layer.name()}' has an empty extent or pixel size ({width}x{height}).")
    extent = (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
    ratio = _nearest_shape(width, height)[0]
    rings = _pixel_rings(outline, extent, width, height) if outline is not None else ()
    return ImageGrid(extent, layer.crs().authid(), layer.crs().toWkt(), width, height, ratio, rings)
