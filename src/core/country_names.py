# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import json
import os
from functools import lru_cache

from .i18n import current_locale


@lru_cache(maxsize=4)
def _country_names(locale: str) -> dict:
    with open(os.path.join(os.path.dirname(__file__), "country_names.json"), encoding="utf-8") as f:
        names = json.load(f)
    spoken = names.get(locale) or names.get(locale[:2]) or names["en"]
    return dict(zip(names["codes"].split(), spoken.split("|")))


def country_name(code: str, locale: str = "") -> str:

    return _country_names(locale or current_locale()).get(str(code).upper()) or str(code)
