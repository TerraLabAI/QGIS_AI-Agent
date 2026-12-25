# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsPointXY, QgsProject

from .logger import log_warning


_WATCHED = "terralab/tile_scale_watched"
_LIMITED = "terralab/tile_scale_limited"
_WIDEST_SCALE = 8_000_000
_QGIS_DEFAULT_SCALE = 100_000_000
_connected = False
_covers: dict = {}


def _covers_globe(crs) -> bool:

    key = crs.toWkt()
    if key not in _covers:
        to_crs = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs, QgsProject.instance())
        try:
            for lon in range(-180, 180, 15):
                for lat in range(-80, 81, 20):
                    to_crs.transform(QgsPointXY(lon, lat))
            _covers[key] = True
        except QgsCsException:
            _covers[key] = False
    return _covers[key]


def _fit(layer, crs) -> None:
    limited = bool(layer.customProperty(_LIMITED))
    if crs.isValid() and not _covers_globe(crs):
        if not limited and not layer.hasScaleBasedVisibility():
            layer.setMinimumScale(_WIDEST_SCALE)
            layer.setScaleBasedVisibility(True)
            layer.setCustomProperty(_LIMITED, True)
    elif limited:
        layer.setScaleBasedVisibility(False)
        layer.setMinimumScale(_QGIS_DEFAULT_SCALE)
        layer.removeCustomProperty(_LIMITED)


def watch(layer) -> int:

    layer.setCustomProperty(_WATCHED, True)
    _fit(layer, QgsProject.instance().crs())
    return _WIDEST_SCALE if layer.customProperty(_LIMITED) else 0


def _on_crs_changed() -> None:
    try:
        project = QgsProject.instance()
        for layer in project.mapLayers().values():
            if layer.customProperty(_WATCHED):
                _fit(layer, project.crs())
    except Exception as exc:  # noqa: BLE001
        log_warning(f"vector tile scale limit not updated: {exc}")


def install() -> None:
    global _connected
    if not _connected:
        QgsProject.instance().crsChanged.connect(_on_crs_changed)
        _connected = True


def shutdown() -> None:
    global _connected
    if _connected:
        _connected = False
        QgsProject.instance().crsChanged.disconnect(_on_crs_changed)
