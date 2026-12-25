# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations



HYSTERESIS = 16


def names_given_up(room: int, widths: list, shut: int = 0) -> int:





    for count in range(len(widths)):
        need = sum(short if index < count else full for index, (full, short) in enumerate(widths))
        if need + (HYSTERESIS if count < shut else 0) <= room:
            return count
    return len(widths)
