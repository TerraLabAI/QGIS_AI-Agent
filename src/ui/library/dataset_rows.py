# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtGui import QColor, QPainter
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...core import source_rows
from ..icons import pixmap_for
from ..widgets import plain_tip
from . import common as C
from .common import escape, link_html
from .dataset_card import shown_title
from .parts import edge, label
from .pictures import mark_logo, mark_urls, wear_square_mark, wear_thumbnail
from .pressable import Pressable, labels_through
from .themes import theme_glyph, theme_label

_THUMB_W, _THUMB_H = 80, 45


DATASET_H = 54


class SkeletonRow(QWidget):


    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(C.px(DATASET_H))

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.T.tile))
            bar = C.px(12)
            painter.drawRoundedRect(C.px(C.EDGE), (self.height() - bar) // 2,
                                    int(self.width() * 0.5), bar, bar // 2, bar // 2)
        finally:
            painter.end()


def dataset_heading(parent: QWidget, title: str) -> tuple:
    host = QWidget(parent)
    row = QHBoxLayout(host)
    row.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
    row.setSpacing(C.px(C.SPACE_2))
    heading = label(host, title, C.SECTION_PX, C.T.text, C.MEDIUM)
    row.addWidget(heading)
    return host, heading


def dataset_error(parent: QWidget, retry) -> QWidget:
    message = QCoreApplication.translate("ConnectorPage", "The datasets could not be loaded.")
    action = QCoreApplication.translate("ConnectorPage", "Retry")
    line = label(parent, "", C.BODY_PX, C.T.text_2, wrap=True)
    line.setTextFormat(Qt.TextFormat.RichText)
    line.setTextInteractionFlags(
        Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
    line.setText(escape(message) + " " + link_html("retry:", action))
    line.linkActivated.connect(lambda _href: retry())
    return edge(line)


def _strong(text: str, words: tuple) -> str:

    import re

    pattern = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)),
                         re.IGNORECASE)
    out, last = [], 0
    for hit in pattern.finditer(text):
        out.append(escape(text[last:hit.start()]))
        out.append(f'<span style="color: {C.T.text};{C.weight_css(C.MEDIUM)}">'
                   f"{escape(hit.group(0))}</span>")
        last = hit.end()
    out.append(escape(text[last:]))
    return "".join(out)


def chevron(parent: QWidget, name: str) -> QLabel:
    mark = QLabel(parent)
    mark.setStyleSheet("background: transparent;")
    point_chevron(mark, name)
    return mark


def point_chevron(mark: QLabel, name: str) -> None:
    mark.setPixmap(pixmap_for(mark, C.line_glyph(name), 14, QColor(C.T.text_2)))


class CatalogRow(Pressable):


    def __init__(self, title: str, note: str, provider: dict, accent: str, parent=None,
                 words: tuple = (), thumb: str = ""):
        super().__init__(parent, radius=C.px(C.RADIUS_ROW))
        self._title = title
        self._note = note
        self._words = tuple(w for w in words if w)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(C.px(C.ROW_HEIGHT))
        line = QHBoxLayout(self)
        line.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        line.setSpacing(C.px(12))
        mark = QLabel(self)
        wear_square_mark(mark, provider, accent, C.px(C.MARK_PX))
        line.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(C.px(3))
        text.addStretch(1)
        self._name = label(self, "", C.NAME_PX, C.T.text, C.MEDIUM)
        self._sub = label(self, "", C.BODY_PX, C.T.text_2)
        for widget in (self._name, self._sub):
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            text.addWidget(widget)
        if self._words:
            self._sub.setTextFormat(Qt.TextFormat.RichText)
        self._sub.setVisible(bool(note))
        text.addStretch(1)
        line.addLayout(text, 1)
        self._thumb = None
        if thumb:
            self._thumb = QLabel(self)
            wear_thumbnail(self._thumb, thumb, C.px(_THUMB_W), C.px(_THUMB_H))
            line.addWidget(self._thumb, 0, Qt.AlignmentFlag.AlignVCenter)
        self._chevron = chevron(self, "chevron_right")
        line.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(title)
        self.setAccessibleDescription(note)
        self._laid = -1

    def set_card_width(self, width: int) -> None:
        width = max(1, int(width))
        if width == self._laid:
            return
        self._laid = width
        self.setFixedWidth(width)
        room = width - C.px(C.MARK_PX) - 2 * C.px(12) - 2 * C.px(C.EDGE) - 14
        if self._thumb is not None:
            show = room >= C.px(280)
            self._thumb.setVisible(show)
            if show:
                room -= C.px(_THUMB_W) + C.px(12)
        trimmed = False
        for widget, value in ((self._name, self._title), (self._sub, self._note)):
            widget.ensurePolished()
            shown = widget.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, max(1, room))
            trimmed |= shown != value
            widget.setText(_strong(shown, self._words) if widget is self._sub and self._words else shown)
        self.setToolTip("<br>".join(plain_tip(t) for t in (self._title, self._note) if t) if trimmed else "")


class DatasetHit(CatalogRow):


    def __init__(self, row: dict, family: dict, accent: str, parent=None):
        theme = str(row.get("theme") or "")
        shared = family.get("id") == source_rows.OTHER or not family


        publisher = str(row.get("publisher") or "")
        source = publisher or str("" if shared else family.get("name") or "") or str(row.get("provider") or "")
        if mark_logo(row):
            provider = {**family, "logo_url": row["logo_url"]}
            if publisher:
                provider = {"logo_url": row["logo_url"], "tile_glyph": theme_glyph(theme, "")}
        elif shared or publisher or not mark_urls(family):
            provider = {"tile_glyph": theme_glyph(theme, "")}
        else:
            provider = dict(family)
        note = " · ".join(part for part in (source, "" if theme in ("", "other") else theme_label(theme)) if part)
        super().__init__(shown_title(row), note, provider, accent, parent, thumb=str(row.get("thumb_url") or ""))
        self.set_open(False)
        self.family = str(row.get("family") or "")
        self.key = (self.family, str(row.get("id") or row.get("title") or ""))

    def set_open(self, open_: bool) -> None:
        point_chevron(self._chevron, "chevron_up" if open_ else "chevron_down")


class PublisherRow(CatalogRow):


    def __init__(self, publisher: dict, note: str, parent=None):
        name = str(publisher.get("name") or "")
        super().__init__(name, note, {"name": name, "logo_url": str(publisher.get("logo_url") or ""),
                                      "tile_glyph": "lu.building-2"}, C.accent_of("national"), parent)
        self.key = ("publisher", name)
