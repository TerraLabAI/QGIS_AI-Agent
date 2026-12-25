# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations


def interpolation_sources(value):

    for row in value if isinstance(value, (list, tuple)) else (value,):
        if isinstance(row, (list, tuple)) and row:
            yield row[0]
        elif isinstance(row, str):
            for record in row.split("::|::"):
                yield record.partition("::~::")[0]
        else:
            yield row


def parameter_sources(parameters):
    for key, value in parameters.items():
        if key == "INTERPOLATION_DATA":
            yield from interpolation_sources(value)
        elif isinstance(value, (list, tuple)):
            yield from value
        else:
            yield value
