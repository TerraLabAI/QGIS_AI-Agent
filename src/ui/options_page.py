# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

from qgis.gui import QgsOptionsPageWidget, QgsOptionsWidgetFactory
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon, QKeySequence
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..core.logger import log_warning
from .shared import toggle_panel_key_text
from .style import CARD_PADDING, SPACE_OUTER


def tr(text: str) -> str:
    return QCoreApplication.translate("AIAgentOptionsPage", text)


class AIAgentOptionsPage(QgsOptionsPageWidget):
    def __init__(self, parent, open_panel, open_settings):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        layout.setSpacing(SPACE_OUTER)
        intro = QLabel(tr("Your AI agent inside QGIS: it loads data, styles layers, runs analyses and builds layouts. "
                          "It asks before risky changes; every run can be undone."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        hints = QLabel(tr('Open the panel with {key}, or type "ai" and a question in the locator ({locator}). '
                          "Right-click a layer, a feature or the map to ask about it.").format(
            key=toggle_panel_key_text(),
            locator=QKeySequence("Ctrl+K").toString(QKeySequence.SequenceFormat.NativeText)))
        hints.setWordWrap(True)
        layout.addWidget(hints)
        buttons = QHBoxLayout()
        panel_button = QPushButton(tr("Open AI Agent"))
        panel_button.setAutoDefault(False)
        panel_button.clicked.connect(lambda _checked=False: open_panel())
        settings_button = QPushButton(tr("AI Agent settings..."))
        settings_button.setAutoDefault(False)
        settings_button.clicked.connect(lambda _checked=False: open_settings())
        buttons.addWidget(panel_button)
        buttons.addWidget(settings_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addStretch(1)

    def apply(self):  # noqa: D102
        return None


class AIAgentOptionsFactory(QgsOptionsWidgetFactory):
    def __init__(self, icon: QIcon, open_panel, open_settings):
        super().__init__(tr("AI Agent"), icon)
        self._open_panel = open_panel
        self._open_settings = open_settings

    def createWidget(self, parent):
        return AIAgentOptionsPage(parent, self._open_panel, self._open_settings)


def register(iface, icon: QIcon, open_panel, open_settings):

    if not hasattr(iface, "registerOptionsWidgetFactory"):
        return None
    factory = AIAgentOptionsFactory(icon, open_panel, open_settings)
    try:
        iface.registerOptionsWidgetFactory(factory)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Options page unavailable: {exc}")
        return None
    return factory


def deregister(iface, factory) -> None:
    if factory is None:
        return
    try:
        iface.unregisterOptionsWidgetFactory(factory)
    except Exception:  # nosec B110
        pass
