# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .font_scale import scale_px_length, scale_qss_font_px
from .settings_pages import DANGER_GHOST_BTN_QSS, GHOST_BTN_QSS, INPUT_QSS, MUTED
from .shared import exec_dialog, tr
from .style import FONT_HINT, FONT_PROSE, SPACE_CARD, SPACE_OUTER, SPACE_STAGE, WEIGHT_MEDIUM, with_platform_font
from .widgets import ChatLabel, placeholder_ink


class DeleteAccountDialog(QDialog):


    def __init__(self, email: str, parent=None):
        super().__init__(parent)
        with_platform_font(self)
        self._email = str(email or "").strip()
        self.setWindowTitle(tr("Delete my account"))
        self.setModal(True)
        self.setMinimumWidth(scale_px_length(420))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_STAGE, SPACE_STAGE, SPACE_STAGE, SPACE_STAGE)
        layout.setSpacing(SPACE_OUTER)

        title = QLabel(tr("Delete your TerraLab account"), self)
        title.setStyleSheet(scale_qss_font_px(f"font-size: {FONT_PROSE}px; font-weight: {WEIGHT_MEDIUM};"))
        title.setWordWrap(True)
        layout.addWidget(title)

        body = QLabel(tr(
            "Your account and the data attached to it are erased. Every TerraLab plugin "
            "stops working right away, on this computer and on any other, and a paid "
            "subscription stops renewing.\n\n"
            "The erasure is final once the grace period ends. Until then you can cancel it "
            "by signing in on terra-lab.ai."), self)
        body.setWordWrap(True)
        layout.addWidget(body)


        who = ChatLabel(tr("Signed in as {email}").format(email=self._email), self, wrap=True,
                        selectable=True)
        who.setStyleSheet(f"font-weight: {WEIGHT_MEDIUM};")
        layout.addWidget(who)

        ask = QLabel(tr("Type that address to confirm."), self)
        ask.setWordWrap(True)
        ask.setStyleSheet(scale_qss_font_px(f"font-size: {FONT_HINT}px; color: {MUTED};"))
        layout.addWidget(ask)

        self._line = QLineEdit(self)
        self._line.setStyleSheet(INPUT_QSS)
        self._line.setPlaceholderText(self._email)
        placeholder_ink(self._line)
        self._line.textChanged.connect(self._on_typed)
        layout.addWidget(self._line)

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACE_CARD)
        buttons.addStretch(1)
        cancel = QPushButton(tr("Cancel"), self)
        cancel.setStyleSheet(GHOST_BTN_QSS)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._confirm = QPushButton(tr("Delete my account"), self)
        self._confirm.setStyleSheet(DANGER_GHOST_BTN_QSS)
        self._confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self._confirm.setAutoDefault(False)
        self._confirm.setEnabled(False)
        self._confirm.clicked.connect(self.accept)
        buttons.addWidget(self._confirm)
        layout.addLayout(buttons)

    def _on_typed(self, text: str) -> None:
        self._confirm.setEnabled(text.strip().lower() == self._email.strip().lower())

    def confirmation(self) -> str:

        return self._line.text().strip()


def ask_delete_account(email: str, parent=None) -> str:

    email = str(email or "").strip()
    if not email:
        return ""
    dialog = DeleteAccountDialog(email, parent)
    try:
        if exec_dialog(dialog) != QDialog.DialogCode.Accepted:
            return ""
        typed = dialog.confirmation()
        if typed.lower() != email.lower():
            return ""
        return typed
    finally:


        dialog.deleteLater()
