# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

from qgis.PyQt.QtCore import QAbstractAnimation, QPropertyAnimation, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPainter, QPen
from qgis.PyQt.QtWidgets import QGraphicsOpacityEffect, QWidget

from ..core.host_platform import prefers_reduced_motion
from .font_scale import scale_point_size, widget_pixel_ratio
from .icons import ink_of, render_pixmap
from .style import EASE_ENTER, FONT_BODY, FONT_HEADING, MOTION_FADE_MS, PAGE, RADIUS_PANEL, accent_color, qcolor

_INSET = 12
_GLYPH = 32
_GLYPH_GAP = 12
_LINE_GAP = 4
_GROUND_ALPHA = 225
_FIELD_ALPHA = 26
_BORDER_ALPHA = 150
_MUTED_ALPHA = 165
_FADE_MS = MOTION_FADE_MS


class DropOverlay(QWidget):


    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("dropOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAcceptDrops(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._title = self.tr("Drop to add to the chat")
        self._subtitle = self.tr("Photos, files, or a layer of this project")
        self._glyph = "layers"
        self._fade_anim = None
        self.hide()

    def show_over(self, host: QWidget, glyph: str = "layers") -> None:

        self._glyph = glyph or "layers"
        self.setGeometry(host.rect())
        self.raise_()
        if not self.isVisible():
            self.show()
            if not prefers_reduced_motion():
                self._fade_in()
        self.update()

    def _fade_in(self) -> None:
        try:
            self.stop_animations()
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.0)
            self.setGraphicsEffect(effect)
            fade = QPropertyAnimation(effect, b"opacity", self)
            fade.setDuration(_FADE_MS)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(EASE_ENTER)
            fade.finished.connect(self._clear_effect)


            self._fade_anim = fade
            fade.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        except (RuntimeError, AttributeError, TypeError):
            self.setGraphicsEffect(None)

    def _clear_effect(self) -> None:
        self._fade_anim = None
        self.setGraphicsEffect(None)

    def stop_animations(self) -> None:

        fade = getattr(self, "_fade_anim", None)
        self._fade_anim = None
        if fade is not None:
            try:
                fade.stop()
            except (RuntimeError, AttributeError):
                pass
        self.setGraphicsEffect(None)

    def hideEvent(self, event):  # noqa: N802
        self.stop_animations()
        super().hideEvent(event)

    def sync_geometry(self, host: QWidget) -> None:
        if self.isVisible():
            self.setGeometry(host.rect())

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            ink = ink_of(self)
            ground = QColor(qcolor(PAGE))
            ground.setAlpha(_GROUND_ALPHA)
            painter.fillRect(self.rect(), ground)

            field = QRectF(self.rect()).adjusted(_INSET, _INSET, -_INSET, -_INSET)
            accent = accent_color()
            tint = QColor(accent)
            tint.setAlpha(_FIELD_ALPHA)
            border = QColor(accent)
            border.setAlpha(_BORDER_ALPHA)
            pen = QPen(border, 1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(tint)
            painter.drawRoundedRect(field, RADIUS_PANEL, RADIUS_PANEL)

            title_font = QFont(self.font())
            title_font.setPixelSize(scale_point_size(FONT_HEADING))
            title_font.setWeight(QFont.Weight.DemiBold)
            body_font = QFont(self.font())
            body_font.setPixelSize(scale_point_size(FONT_BODY))
            text_box = field.adjusted(12, 0, -12, 0)
            text_w = max(40, int(text_box.width()))
            wrap_flags = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap)
            painter.setFont(title_font)
            title_h = painter.fontMetrics().boundingRect(0, 0, text_w, 1000, wrap_flags, self._title).height()
            painter.setFont(body_font)
            body_h = painter.fontMetrics().boundingRect(0, 0, text_w, 1000, wrap_flags, self._subtitle).height()

            total = _GLYPH + _GLYPH_GAP + title_h + _LINE_GAP + body_h
            top = field.center().y() - total / 2
            ratio = widget_pixel_ratio(self)
            glyph = render_pixmap(self._glyph, accent, _GLYPH, ratio)
            painter.drawPixmap(int(field.center().x() - _GLYPH / 2), int(top), glyph)

            y = top + _GLYPH + _GLYPH_GAP
            painter.setFont(title_font)
            painter.setPen(ink)
            painter.drawText(QRectF(text_box.left(), y, text_box.width(), title_h + 2),
                             wrap_flags, self._title)
            y += title_h + _LINE_GAP
            muted = QColor(ink)
            muted.setAlpha(_MUTED_ALPHA)
            painter.setFont(body_font)
            painter.setPen(muted)
            painter.drawText(QRectF(text_box.left(), y, text_box.width(), body_h + 2),
                             wrap_flags, self._subtitle)
        finally:
            painter.end()
