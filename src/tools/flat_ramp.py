# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations


def classify_flat(shader) -> bool:

    value = shader.minimumValue()
    if value != shader.maximumValue():
        return False
    ramp = shader.sourceColorRamp()
    if ramp is not None and ramp.count() > 1:
        item = type(shader).ColorRampItem(value, ramp.color(ramp.value(0)), f"{value:g}")
        shader.setColorRampItemList([item])
    return True
