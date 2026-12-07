# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QLabel

from ..core.telemetry_errors import report_exception

STAGE = "card_fallback"


def plain_card(text: str, parent=None) -> QLabel:

    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setContentsMargins(12, 8, 12, 8)
    label.setText(str(text or ""))
    return label


def built_or_plain(build, text: str, where: str, run_id: str = ""):





    try:
        return build()
    except Exception as error:  # noqa: BLE001
        report_exception(error, STAGE, __name__, run_id, slot=where)
        return plain_card(text)
