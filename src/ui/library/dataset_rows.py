# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from ..icons import pixmap_for
from ..widgets import plain_tip
from . import common as C
from .parts import label
from .pictures import wear_square_mark, wear_thumbnail
from .pressable import Pressable, labels_through

_HIT_MARK_PX = 36
_HIT_H = 64
_THUMB_W, _THUMB_H = 80, 45


class DatasetHit(Pressable):


    def __init__(self, row: dict, family: dict, accent: str, parent=None):
        super().__init__(parent, radius=C.RADIUS_TILE)
        self.family = str(row.get("family") or "")
        self.key = self.family
        self._title = str(row.get("title") or row.get("id") or "")
        self._note = str(family.get("name") or row.get("provider") or "")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(C.px(_HIT_H + 4))
        line = QHBoxLayout(self)
        line.setContentsMargins(C.px(12), 0, C.px(10), 0)
        line.setSpacing(C.px(12))
        mark = QLabel(self)

        look = dict(family)
        if row.get("logo_url"):
            look["logo_url"] = row["logo_url"]
        wear_square_mark(mark, look, accent, C.px(_HIT_MARK_PX))
        line.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        text.addStretch(1)
        self._name = label(self, self._title, C.NAME_PX, C.T.text, C.MEDIUM)
        self._name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text.addWidget(self._name)
        self._sub = label(self, self._note, C.BODY_PX, C.T.text_2)
        self._sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text.addWidget(self._sub)
        text.addStretch(1)
        line.addLayout(text, 1)
        self._has_thumb = bool(str(row.get("thumb_url") or ""))
        if self._has_thumb:
            picture = QLabel(self)
            wear_thumbnail(picture, str(row["thumb_url"]), C.px(_THUMB_W), C.px(_THUMB_H))
            line.addWidget(picture, 0, Qt.AlignmentFlag.AlignVCenter)
        chevron = QLabel(self)
        chevron.setPixmap(pixmap_for(chevron, C.line_glyph("chevron_right"), 14, QColor(C.T.text_2)))
        chevron.setStyleSheet("background: transparent;")
        line.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(self._title)
        self._laid = -1

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(C.T.border), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                    C.px(C.RADIUS_TILE), C.px(C.RADIUS_TILE))
        finally:
            painter.end()

    def set_card_width(self, width: int) -> None:
        width = max(1, int(width))
        self.setFixedWidth(width)
        if width == self._laid:
            return
        self._laid = width
        thumb_w = (C.px(_THUMB_W) + C.px(12)) if self._has_thumb else 0
        room = max(1, width - C.px(_HIT_MARK_PX) - C.px(12) - C.px(22) - C.px(24) - thumb_w)
        self._name.ensurePolished()
        self._sub.ensurePolished()
        self._name.setText(self._name.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, room))
        self._sub.setText(self._sub.fontMetrics().elidedText(self._note, Qt.TextElideMode.ElideRight, room))

        trimmed = self._name.text() != self._title or self._sub.text() != self._note
        self.setToolTip("<br>".join(plain_tip(t) for t in (self._title, self._note) if t) if trimmed else "")
