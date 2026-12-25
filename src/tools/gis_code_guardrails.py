# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import contextlib
import re
from typing import Any

from ..core.context_layers import count_is_cheap
from . import postconditions, processing_crs_checks

_MAX_LAYERS_CHECKED = 20
_MAX_WARNINGS = 8

_METRIC_CODE_RE = re.compile(
    r"(\.buffer\s*\(|\.area\s*\(|\.length\s*\(|\.distance\s*\(|"
    r"QgsDistanceArea|measureArea|measureLength|"
    r"native:buffer|qgis:buffer|native:dissolve|native:voronoipolygons|"
    r"native:creategrid|native:shortestpath|qgis:heatmapkerneldensityestimation|"
    r"gdal:slope|gdal:aspect|gdal:hillshade|gdal:viewshed|gdal:grid|"
    r"grass:r\.slope|wbt:slope)",
    re.IGNORECASE,
)


def _affected_layers(noted: dict[str, Any], project: Any) -> tuple[list[Any], set[str]]:

    layers: list[Any] = []
    seen: set[str] = set()
    crs_changed_ids: set[str] = set()

    def _add(layer: Any, *, crs_changed: bool = False) -> None:
        if layer is None or len(layers) >= _MAX_LAYERS_CHECKED:
            return
        try:
            lid = str(layer.id() or "")
        except Exception:  # noqa: BLE001
            return
        if not lid:
            return
        if crs_changed:
            crs_changed_ids.add(lid)
        if lid not in seen:
            seen.add(lid)
            layers.append(layer)

    for entry in noted.get("added") or ():
        if isinstance(entry, dict) and entry.get("id"):
            with contextlib.suppress(Exception):
                _add(project.mapLayer(str(entry["id"])))

    for name in noted.get("edited") or ():
        if isinstance(name, str) and name:
            with contextlib.suppress(Exception):
                for lyr in project.mapLayersByName(name) or ():
                    _add(lyr)

    crs_map = noted.get("crs")
    if isinstance(crs_map, dict):
        for name in crs_map:
            if isinstance(name, str) and name:
                with contextlib.suppress(Exception):
                    for lyr in project.mapLayersByName(name) or ():
                        _add(lyr, crs_changed=True)

    features_map = noted.get("features")
    if isinstance(features_map, dict):
        for name in features_map:
            if isinstance(name, str) and name:
                with contextlib.suppress(Exception):
                    for lyr in project.mapLayersByName(name) or ():
                        _add(lyr)

    return layers, crs_changed_ids


def _append_unique(bucket: list[str], message: str) -> None:
    text = str(message or "").strip()
    if text and text not in bucket and len(bucket) < _MAX_WARNINGS:
        bucket.append(text)


def check_code_layer_guardrails(
    noted: dict[str, Any] | None,
    project: Any,
    *,
    code: str = "",
) -> tuple[list[str], list[str]]:





    if not isinstance(noted, dict) or not noted or project is None:
        return [], []

    layers, crs_changed_ids = _affected_layers(noted, project)
    if not layers:
        return [], []

    metric_code = bool(code and _METRIC_CODE_RE.search(code))
    crs_warnings: list[str] = []
    gis_warnings: list[str] = []

    for layer in layers:

        valid = None
        with contextlib.suppress(Exception):
            name = str(layer.name() or layer.id() or "layer")
            lid = str(layer.id() or "")
            valid = bool(layer.isValid()) if hasattr(layer, "isValid") else True
        if valid is None:
            continue
        if not valid:
            _append_unique(gis_warnings, f"Layer '{name}' is invalid (broken datasource or provider).")
            continue


        try:
            crs = layer.crs() if hasattr(layer, "crs") else None
        except Exception:  # noqa: BLE001
            crs = None

        if crs is None or not getattr(crs, "isValid", lambda: False)():
            _append_unique(
                crs_warnings,
                f"Layer '{name}' has no valid CRS: assign or reproject it before spatial analysis.",
            )
        else:
            with contextlib.suppress(Exception):
                plausibility = processing_crs_checks.crs_plausibility(layer, crs)
                if isinstance(plausibility, dict) and plausibility.get("_error"):
                    _append_unique(crs_warnings, str(plausibility["_error"]))

            try:
                needs_metric, scale = processing_crs_checks.requires_local_metric_crs(layer)
            except Exception:  # noqa: BLE001
                needs_metric, scale = False, None

            if needs_metric and (metric_code or lid in crs_changed_ids):
                authid = str(getattr(crs, "authid", lambda: "")() or "unknown CRS")
                try:
                    suggested = processing_crs_checks._suggest_metric_crs(layer)
                except Exception:  # noqa: BLE001
                    suggested = "a local metric CRS"
                if scale is not None:
                    _append_unique(
                        crs_warnings,
                        f"Layer '{name}' uses distorted CRS {authid} (1 unit = {scale:.4g} m on the ground): "
                        f"reproject to {suggested} for accurate distances, areas or terrain.",
                    )
                else:
                    _append_unique(
                        crs_warnings,
                        f"Layer '{name}' is in geographic CRS {authid} (degrees): "
                        f"reproject to {suggested} before metric operations such as buffers, areas or slopes.",
                    )


        with contextlib.suppress(Exception):
            if hasattr(layer, "featureCount") and count_is_cheap(layer):
                count = int(layer.featureCount())
                if count == 0:
                    _append_unique(gis_warnings, f"Layer '{name}' has 0 features.")


        try:
            sampled = postconditions.sampled_invalid_geometries(layer)
        except Exception:  # noqa: BLE001
            sampled = None
        if isinstance(sampled, dict):
            invalid_count = int(sampled.get("invalid") or 0)
            checked_count = int(sampled.get("sampled") or 0)
            no_geom = int(sampled.get("no_geometry") or 0)
            if invalid_count > 0:
                fids = sampled.get("invalid_fids") or []
                fid_note = f" (sample FIDs: {', '.join(str(f) for f in fids[:5])})" if fids else ""
                _append_unique(
                    gis_warnings,
                    f"Layer '{name}' has {invalid_count} invalid geometry(ies) out of "
                    f"{checked_count} sampled{fid_note}: run Fix geometries before spatial overlays.",
                )
            elif no_geom > 0 and checked_count == 0:
                _append_unique(
                    gis_warnings,
                    f"Layer '{name}' has {no_geom} sampled feature(s) with null or empty geometry.",
                )

    return crs_warnings, gis_warnings
