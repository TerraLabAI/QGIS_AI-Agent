# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .font_scale import scale_px_length, scale_qss_font_px, widget_pixel_ratio
from .shared import PLUGIN_ICON_PATH, PRODUCT_NAME
from .style import (
    _BTN_PRIMARY_WIDE,
    ACCENT_BORDER_SOFT,
    ACCENT_INK,
    ACCENT_TINT,
    BTN_PRIMARY_WIDE_PX,
    DIALOG_PADDING,
    FONT_BODY,
    FONT_HEADING,
    FONT_HINT,
    INK,
    INK_2,
    INK_3,
    LINE,
    RADIUS_CARD,
    RADIUS_CHIP,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_STAGE,
    SPACE_TIGHT,
    SURFACE,
    WEIGHT_MEDIUM,
    WEIGHT_TITLE,
    keyboard_ring,
)

_CARD_MAX_W = 380
_ICON_PX = 44

_QSS = scale_qss_font_px(
    f"QFrame#updateGateCard {{ background: {SURFACE}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_CARD + 4}px; }}"
    f"QWidget#updateGateBadge {{ background: {ACCENT_TINT}; border: 1px solid {ACCENT_BORDER_SOFT};"


    f" border-radius: {RADIUS_CHIP}px; }}"
    f"QLabel#updateGateBadgeText {{ font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; color: {ACCENT_INK};"
    " background: transparent; border: none; }"
    f"QLabel#updateGateTitle {{ font-size: {FONT_HEADING}px; font-weight: {WEIGHT_TITLE}; color: {INK};"
    " background: transparent; border: none; }"
    f"QLabel#updateGateBody {{ font-size: {FONT_BODY}px; color: {INK_2};"
    " background: transparent; border: none; }"
    f"QLabel#updateGateNote {{ font-size: {FONT_BODY}px; color: {INK};"
    " background: transparent; border: none; }"
    f"QLabel#updateGateHint {{ font-size: {FONT_HINT}px; color: {INK_3};"
    " background: transparent; border: none; }"
)


class UpdateGate(QWidget):


    update_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.version = ""
        self.setStyleSheet(_QSS)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }"
                             "QScrollArea > QWidget > QWidget { background: transparent; }")
        body_host = QWidget(scroll)
        outer = QVBoxLayout(body_host)
        outer.setContentsMargins(SPACE_STAGE, DIALOG_PADDING, SPACE_STAGE, DIALOG_PADDING)
        outer.setSpacing(0)
        outer.addStretch(1)
        self._outer = outer

        self._card = QFrame(body_host)
        self._card.setObjectName("updateGateCard")
        self._card.setMaximumWidth(_CARD_MAX_W)
        col = QVBoxLayout(self._card)
        col.setContentsMargins(DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING)
        col.setSpacing(SPACE_OUTER)

        icon_row = QHBoxLayout()
        icon_row.setContentsMargins(0, 0, 0, 0)
        icon_row.setSpacing(SPACE_OUTER)
        icon = QLabel(self._card)
        icon.setFixedSize(_ICON_PX, _ICON_PX)




        ratio = widget_pixel_ratio(icon)
        pixmap = QPixmap(PLUGIN_ICON_PATH)
        if not pixmap.isNull():
            pixmap = pixmap.scaled(
                max(1, int(round(_ICON_PX * ratio))), max(1, int(round(_ICON_PX * ratio))),
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            icon.setPixmap(pixmap)
        icon_row.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        badge = QWidget(self._card)
        badge.setObjectName("updateGateBadge")
        badge.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        badge_row = QHBoxLayout(badge)
        badge_row.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        badge_row.setSpacing(0)
        badge_text = QLabel(self.tr("Update required"), badge)
        badge_text.setObjectName("updateGateBadgeText")
        badge_row.addWidget(badge_text)
        icon_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        icon_row.addStretch(1)
        col.addLayout(icon_row)

        self._title = QLabel("", self._card)
        self._title.setObjectName("updateGateTitle")
        self._title.setWordWrap(True)
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        col.addWidget(self._title)



        self._note = QLabel("", self._card)
        self._note.setObjectName("updateGateNote")
        self._note.setWordWrap(True)
        self._note.setTextFormat(Qt.TextFormat.PlainText)
        self._note.hide()
        col.addWidget(self._note)

        self._body = body = QLabel(self.tr("Update to keep using {product}. One click; the plugin reloads itself.")
                                   .format(product=PRODUCT_NAME), self._card)
        body.setObjectName("updateGateBody")
        body.setWordWrap(True)
        col.addWidget(body)

        col.addSpacing(SPACE_TIGHT)
        self._button = QPushButton(self.tr("Update now"), self._card)
        self._button.setObjectName("updateGateButton")
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.setStyleSheet(_BTN_PRIMARY_WIDE)
        keyboard_ring(self._button)
        self._button.setFixedHeight(scale_px_length(BTN_PRIMARY_WIDE_PX))
        self._button.setAutoDefault(False)
        self._button.clicked.connect(self._on_update)
        col.addWidget(self._button)

        hint = QLabel("", self._card)
        hint.setObjectName("updateGateHint")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._hint = hint
        col.addWidget(hint)

        outer.addWidget(self._card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)
        scroll.setWidget(body_host)
        root.addWidget(scroll)
        self.hide()

    def offer(self, version: str, note: str = "", installed: str = "") -> None:

        self.version = str(version or "")
        self._title.setText(self.tr("{product} {version} is out").format(
            product=PRODUCT_NAME, version=self.version))
        self._note.setText(str(note or ""))
        self._note.setVisible(bool(note))
        self._body.show()
        self._button.setText(self.tr("Update now"))
        if installed:
            self._hint.setText(self.tr("You have {installed}.").format(installed=installed))
        self._hint.setVisible(bool(installed))
        self.setVisible(bool(self.version))

    def refuse(self, sentence: str) -> None:



        self.version = ""
        self._title.setText(self.tr("Update {product} to continue").format(product=PRODUCT_NAME))
        self._note.setText(str(sentence or ""))
        self._note.setVisible(bool(sentence))
        self._button.setText(self.tr("Open Plugin Manager"))
        for part in (self._body, self._hint):
            part.hide()
        self.show()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        margins = self._outer.contentsMargins()
        room = max(200, self.width() - margins.left() - margins.right())
        self._card.setFixedWidth(min(_CARD_MAX_W, room))

    def _on_update(self) -> None:
        self.update_clicked.emit(self.version)

    def set_busy(self, busy: bool) -> None:

        self._button.setText(self.tr("Updating\u2026") if busy else self.tr("Update now"))
        self._button.setEnabled(not busy)
