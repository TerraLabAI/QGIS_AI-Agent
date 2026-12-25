# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from . import common as C

THEME_NAMES = {
    "boundaries": QT_TRANSLATE_NOOP("ConnectorPage", "Boundaries"),
    "addresses_places": QT_TRANSLATE_NOOP("ConnectorPage", "Places & addresses"),
    "places_addresses": QT_TRANSLATE_NOOP("ConnectorPage", "Places & addresses"),
    "buildings": QT_TRANSLATE_NOOP("ConnectorPage", "Buildings"),
    "cadastre_planning": QT_TRANSLATE_NOOP("ConnectorPage", "Cadastre & planning"),
    "transport": QT_TRANSLATE_NOOP("ConnectorPage", "Transport"),
    "land_cover": QT_TRANSLATE_NOOP("ConnectorPage", "Land cover"),
    "imagery": QT_TRANSLATE_NOOP("ConnectorPage", "Imagery"),
    "elevation": QT_TRANSLATE_NOOP("ConnectorPage", "Elevation"),
    "water": QT_TRANSLATE_NOOP("ConnectorPage", "Water"),
    "climate_weather": QT_TRANSLATE_NOOP("ConnectorPage", "Climate & weather"),
    "hazards": QT_TRANSLATE_NOOP("ConnectorPage", "Hazards"),
    "nature": QT_TRANSLATE_NOOP("ConnectorPage", "Nature"),
    "geology_soil": QT_TRANSLATE_NOOP("ConnectorPage", "Geology & soil"),
    "population": QT_TRANSLATE_NOOP("ConnectorPage", "Population"),
    "economy": QT_TRANSLATE_NOOP("ConnectorPage", "Economy"),
    "agriculture": QT_TRANSLATE_NOOP("ConnectorPage", "Agriculture"),
    "energy": QT_TRANSLATE_NOOP("ConnectorPage", "Energy & utilities"),
    "energy_utilities": QT_TRANSLATE_NOOP("ConnectorPage", "Energy & utilities"),
    "health": QT_TRANSLATE_NOOP("ConnectorPage", "Health"),
    "basemaps": QT_TRANSLATE_NOOP("ConnectorPage", "Basemaps"),
    "other": QT_TRANSLATE_NOOP("ConnectorPage", "Other"),
}


def theme_label(key: str) -> str:

    norm = str(key or "").strip().lower()
    text = THEME_NAMES.get(norm, norm.replace("_", " ").capitalize())
    return QCoreApplication.translate("ConnectorPage", text)


def theme_glyph(theme: str, category: str) -> str:

    return {
        "boundaries": "lu.square-dashed",
        "addresses_places": "pin",
        "places_addresses": "pin",
        "buildings": "home",
        "cadastre_planning": "measure",
        "transport": "lu.route",
        "land_cover": "lu.grid-3x3",
        "imagery": "satellite",
        "elevation": "terrain",
        "water": "lu.droplets",
        "climate_weather": "lu.cloud-sun",
        "hazards": "lu.triangle-alert",
        "nature": "points",
        "geology_soil": "layers",
        "population": "lu.users",
        "economy": "chart",
        "agriculture": "lu.wheat",
        "energy": "lu.zap",
        "energy_utilities": "lu.zap",
        "health": "lu.heart-pulse",
        "basemaps": "lu.map",
        "other": "" if category else "lu.shapes",
    }.get(str(theme or "").strip().lower(), "") or C.category_glyph(category)
