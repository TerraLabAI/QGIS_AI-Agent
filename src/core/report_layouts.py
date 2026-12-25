# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations


def report_layouts(section, *, include_disabled: bool = False, depth: int = 0):

    for role in ("header", "body", "footer"):
        getter = getattr(section, role, None)
        if getter is None:
            continue
        layout = getter()
        enabled = getattr(section, role + "Enabled", None)
        if layout is not None and (include_disabled or enabled is None or enabled()):
            yield depth, role, layout
    for child in section.childSections():
        yield from report_layouts(child, include_disabled=include_disabled, depth=depth + 1)
