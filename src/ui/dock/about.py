# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..external_links import open_external_url
from ..font_scale import scale_qss_font_px, widget_pixel_ratio
from ..shared import (
    PLUGIN_ICON_PATH,
    PRODUCT_NAME,
)
from ..style import (
    _BTN_PRIMARY_WIDE,
    _UPDATE_CARD_STYLE,
    _UPDATE_LATER_STYLE,
    _UPDATE_NOTE_STYLE,
    _UPDATE_TITLE_STYLE,
    BTN_PRIMARY_WIDE_PX,
    CARD_PADDING,
    FONT_BODY,
    FONT_HEADING,
    FONT_HINT,
    INK,
    INK_2,
    INK_3,
    LINE,
    PAGE,
    RADIUS_CARD,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    SURFACE,
    WEIGHT_TITLE,
    keyboard_ring,
)


class UpdateBanner(QWidget):




    update_clicked = pyqtSignal(str)
    download_clicked = pyqtSignal(str)
    dismissed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.version = ""
        self._download = False



        policy = self.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, 0)
        outer.setSpacing(0)
        self._card = QWidget(self)
        self._card.setObjectName("updateCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._card.setStyleSheet(_UPDATE_CARD_STYLE)
        policy = self._card.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self._card.setSizePolicy(policy)
        card = QVBoxLayout(self._card)
        card.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        card.setSpacing(SPACE_CARD)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_OUTER)
        icon_label = QLabel(self._card)
        icon_label.setFixedSize(36, 36)



        ratio = widget_pixel_ratio(icon_label)
        side = max(1, int(round(36 * ratio)))
        pixmap = QPixmap(PLUGIN_ICON_PATH)
        if not pixmap.isNull():
            pixmap = pixmap.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            icon_label.setPixmap(pixmap)
        head.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(SPACE_TIGHT)
        self._title = QLabel("", self._card)
        self._title.setWordWrap(True)
        self._title.setStyleSheet(_UPDATE_TITLE_STYLE)
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self._title)
        self._note = QLabel("", self._card)
        self._note.setWordWrap(True)





        policy = self._note.sizePolicy()
        policy.setHeightForWidth(True)
        self._note.setSizePolicy(policy)
        self._note.setStyleSheet(_UPDATE_NOTE_STYLE)


        self._note.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self._note)
        head.addLayout(words, 1)
        card.addLayout(head)

        self._update_btn = QPushButton(self.tr("Update now"), self._card)
        self._update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_btn.setStyleSheet(_BTN_PRIMARY_WIDE)
        keyboard_ring(self._update_btn)
        self._update_btn.setFixedHeight(BTN_PRIMARY_WIDE_PX)
        self._update_btn.setAutoDefault(False)
        self._update_btn.clicked.connect(self._on_update)
        card.addWidget(self._update_btn)

        later_row = QHBoxLayout()
        later_row.setContentsMargins(0, 0, 0, 0)
        later_row.addStretch()
        self._later_btn = QPushButton(self.tr("Later"), self._card)
        self._later_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._later_btn.setStyleSheet(_UPDATE_LATER_STYLE)
        self._later_btn.setAutoDefault(False)
        self._later_btn.clicked.connect(self._on_later)
        later_row.addWidget(self._later_btn)
        later_row.addStretch()
        card.addLayout(later_row)
        outer.addWidget(self._card)
        self.hide()

    def offer(self, version: str, note: str = "") -> None:

        self.version = version or ""
        self._download = False
        self._update_btn.setText(self.tr("Update now"))
        self._title.setText(self.tr("{product} {version} is out").format(
            product=PRODUCT_NAME, version=self.version))
        self._note.setText(note or "")
        self._note.setVisible(bool(note))
        self.setVisible(bool(self.version))

    def offer_download(self, version: str) -> None:


        self.offer(version, self.tr("No plugin repository is on in this QGIS. Download the ZIP, then Plugins > Manage "
                                    "and Install Plugins > Install from ZIP."))
        self._download = True
        self._update_btn.setText(self.tr("Download"))

    def _on_update(self) -> None:
        if self._download:
            from ...core.plugin_release import PLUGIN_PAGE_URL

            open_external_url(PLUGIN_PAGE_URL, parent=self)
            self.download_clicked.emit(self.version)
            return
        self.update_clicked.emit(self.version)

    def set_busy(self, busy: bool) -> None:

        self._update_btn.setText(self.tr("Updating\u2026") if busy else self.tr("Update now"))
        self._update_btn.setEnabled(not busy)
        self._later_btn.setEnabled(not busy)

    def _on_later(self) -> None:
        self.hide()
        self.dismissed.emit(self.version)


CONTACT_QSS = scale_qss_font_px(
    f"QDialog#feedbackDialog {{ background: {PAGE}; }}"
    f"QLabel#ctTitle {{ font-size: {FONT_HEADING}px; font-weight: {WEIGHT_TITLE}; color: {INK}; background: "
    f"transparent; }}"
    f"QLabel#ctSub {{ font-size: {FONT_BODY}px; color: {INK_2}; background: transparent; }}"
    f"QFrame#ctCard {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; }}"
    f"QLabel#ctNote {{ font-size: {FONT_HINT}px; color: {INK_3}; background: transparent; }}"
)
