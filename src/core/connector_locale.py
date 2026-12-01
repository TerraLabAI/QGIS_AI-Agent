# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

from .i18n import qgis_locale_names


def _split(name: str) -> tuple[str, str]:

    parts = str(name or "").replace("-", "_").split("_")
    language = parts[0].lower() if parts and parts[0] else ""
    region = parts[-1].upper() if len(parts) > 1 and len(parts[-1]) == 2 else ""
    return language, region


_cached_locale: tuple[str, str] | None = None


def system_locale() -> tuple[str, str]:














    global _cached_locale
    if _cached_locale is not None:
        return _cached_locale
    chosen, machine = qgis_locale_names()
    picked_language, picked_region = _split(chosen)
    machine_language, machine_region = _split(machine)



    _cached_locale = (picked_language or machine_language,
                      picked_region or machine_region)
    return _cached_locale
