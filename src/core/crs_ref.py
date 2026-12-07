# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

_PROJ_TAIL = (" +no_defs", " +type=crs")
_PROJ_PATHS_SYNCED = False


def ensure_osr_proj_paths(osr) -> None:







    global _PROJ_PATHS_SYNCED
    if _PROJ_PATHS_SYNCED:
        return
    _PROJ_PATHS_SYNCED = True
    try:
        from qgis.core import QgsProjUtils

        qgis_paths = [str(p) for p in (QgsProjUtils.searchPaths() or ()) if p]
        if not qgis_paths or not hasattr(osr, "SetPROJSearchPaths"):
            return
        existing = [str(p) for p in (osr.GetPROJSearchPaths() or ()) if p] if hasattr(osr, "GetPROJSearchPaths") else []
        merged = list(dict.fromkeys(existing + qgis_paths))
        if merged != existing:
            osr.SetPROJSearchPaths(merged)
    except Exception as exc:  # noqa: BLE001
        from .logger import log_warning

        log_warning(f"GDAL keeps its own PROJ search paths: {exc}")


def osr_wgs84(osr):

    ensure_osr_proj_paths(osr)
    srs = osr.SpatialReference()
    srs.SetWellKnownGeogCS("WGS84")
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def crs_ref(crs) -> str:

    try:
        if crs is None or not crs.isValid():
            return ""
        authid = str(crs.authid() or "")
        if authid:
            return authid
        proj = str(crs.toProj() or "").strip()
        for tail in _PROJ_TAIL:
            proj = proj.replace(tail, "")
        if proj:
            return f"PROJ:{proj}"
        return str(crs.description() or "") or "custom CRS"
    except (AttributeError, RuntimeError, TypeError):
        return ""
