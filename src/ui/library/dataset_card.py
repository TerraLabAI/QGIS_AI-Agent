# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...core import source_rows
from ...core.country_names import country_name
from ...core.numbers import as_int
from ..external_links import open_external_url
from ..icons import pixmap_for
from ..widgets import FlowLayout, plain_tip
from . import common as C
from . import keys
from .parts import label
from .pressable import Pressable, labels_through
from .source_filters import COUNTRY, value_name

_FACT_MAX_W = 240


def _tr(text: str) -> str:
    return QCoreApplication.translate("DatasetCard", text)


def shown_title(row: dict) -> str:

    title = str(row.get("title") or row.get("id") or "").strip()
    english = str(row.get("title_en") or "").strip()
    country, _language = source_rows.user_place()
    if english and country not in {str(c).upper() for c in row.get("countries") or []}:
        return english
    return title


def dataset_prompt(row: dict) -> str:

    title = str(row.get("title") or row.get("id") or "").strip()
    return str(row.get("example") or "").strip() or QCoreApplication.translate(
        "ConnectorPage", "Load {dataset} for my current map area").format(dataset=title)


def shown_date(text) -> str:

    text = str(text or "").strip()
    return text[:4] if text.endswith("-01-01") else text


def _content(row: dict) -> str:
    kind = str(row.get("geometry") or "").lower()
    count = as_int(row.get("features") or 0, 0)
    counted = {"polygons": _tr("{n} polygons"), "lines": _tr("{n} lines"), "points": _tr("{n} points")}
    if count > 1 and kind in counted:
        return counted[kind].format(n=C.ui_locale().toString(count))
    return {"polygons": _tr("Polygons"), "lines": _tr("Lines"), "points": _tr("Points"),
            "raster": _tr("Raster"), "image": _tr("Map image")}.get(kind, "")


def _covers(row: dict) -> str:

    where, codes = str(row.get("coverage") or "").strip(), row.get("countries") or []
    if where.casefold() == "worldwide":
        return value_name(COUNTRY, "global")
    return country_name(codes[0]) if len(codes) == 1 and where == country_name(codes[0], "en") else where


def facts(row: dict) -> list:

    pairs = ((_tr("Content"), _content(row)), (_tr("Covers"), _covers(row)),
             (_tr("Date"), shown_date(row.get("data_date"))), (_tr("Licence"), str(row.get("licence") or "").strip()))
    return [(name, value) for name, value in pairs if value]


def _fact(parent: QWidget, name: str, value: str) -> QWidget:
    host = QWidget(parent)
    col = QVBoxLayout(host)
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(C.px(2))
    col.addWidget(label(host, name, C.SMALL_PX, C.T.text_2))
    text = label(host, "", C.BODY_PX, C.T.text)
    text.setTextFormat(Qt.TextFormat.PlainText)
    text.ensurePolished()
    shown = text.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, C.px(_FACT_MAX_W))
    text.setText(shown)
    if shown != value:
        text.setToolTip(plain_tip(value))
    col.addWidget(text)
    host.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return host


class _Action(Pressable):


    def __init__(self, text: str, parent: QWidget, filled: bool = False, glyph: str = ""):
        height = C.px(32)
        colours = ({"rest": lambda: C.T.primary, "hover": lambda: C.T.primary_hover, "press": lambda: C.T.text_2}
                   if filled else {})
        super().__init__(parent, radius=height // 2, **colours)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(14), 0, C.px(14), 0)
        row.setSpacing(C.px(6))
        row.addWidget(label(self, text, C.BODY_PX, C.T.on_primary if filled else C.T.text, C.MEDIUM))
        if glyph:
            mark = QLabel(self)
            mark.setPixmap(pixmap_for(mark, C.line_glyph(glyph), 14, QColor(C.T.text_2)))
            mark.setStyleSheet("background: transparent;")
            row.addWidget(mark)
        labels_through(self)
        self.setAccessibleName(text)


class DatasetCard(QFrame):
    used = pyqtSignal()

    def __init__(self, row: dict, parent: QWidget, usable: bool = True):
        super().__init__(parent)
        self.setObjectName("datasetCard")
        self.setStyleSheet(f"QFrame#datasetCard {{ background: {C.T.panel}; border: none;"
                           f" border-radius: {C.px(C.RADIUS_TILE)}px; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(C.px(16), C.px(16), C.px(16), C.px(16))
        col.setSpacing(C.px(12))
        title = str(row.get("title") or "").strip()
        about = str(row.get("about") or row.get("explanation") or "").strip()
        opens = title.rstrip("…").casefold()[:40]
        if title and title != shown_title(row) and not about.casefold().startswith(opens):
            col.addWidget(label(self, title, C.SMALL_PX, C.T.text_2, wrap=True))
        if about and about.casefold() not in (title.casefold(), shown_title(row).casefold()):
            col.addWidget(label(self, about, C.BODY_PX, C.T.text, wrap=True))
        known = facts(row)
        if known:
            host = QWidget(self)
            flow = FlowLayout(host, C.px(C.SPACE_3), C.px(12))
            for name, value in known:
                flow.addWidget(_fact(host, name, value))
            col.addWidget(host)
        self.use = None
        page = str(row.get("page_url") or "")
        page = page if page.startswith("https://") else ""
        if usable or page:
            host = QWidget(self)
            flow = FlowLayout(host, C.px(4), C.px(4))
            if usable:
                self.use = _Action(_tr("Use in chat"), host, filled=True)
                self.use.clicked.connect(lambda _c=False: self.used.emit())
                flow.addWidget(self.use)
            if page:
                link = _Action(_tr("Publisher's page"), host, glyph="external")
                link.setToolTip(plain_tip(page))
                link.clicked.connect(lambda _c=False: open_external_url(page, parent=self))
                flow.addWidget(link)
            col.addWidget(host)


class OneOpen:


    entry = None


class DatasetEntry(QWidget):


    used = pyqtSignal(object)

    def __init__(self, row: dict, button: Pressable, inset: int, group: OneOpen, parent: QWidget, usable: bool = True):
        super().__init__(parent)
        self._row, self._usable, self._group = row, usable, group
        self.button = button
        self.card: DatasetCard | None = None
        self._wrap: QWidget | None = None
        self._to_reveal = self._from_keys = False
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        self._col.addWidget(button)
        self._inset = inset
        button.clicked.connect(self._toggle)

    def _toggle(self, _checked: bool = False) -> None:
        opened = self.card is not None
        if not opened and self._group.entry is not None:
            self._group.entry.fold()
        if opened:
            self.fold()
            return
        self.card = DatasetCard(self._row, self, self._usable)
        self.card.used.connect(lambda: self.used.emit(self._row))
        self._wrap = QWidget(self)
        around = QVBoxLayout(self._wrap)
        around.setContentsMargins(self._inset, C.px(4), C.px(C.EDGE), C.px(12))
        around.addWidget(self.card)
        self._col.addWidget(self._wrap)
        self._group.entry = self
        self.button.set_open(True)
        self._from_keys = self.button.has_ring()
        self._to_reveal = True

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self._to_reveal:
            self._to_reveal = False
            QTimer.singleShot(0, self._reveal)

    def _reveal(self) -> None:
        if self.card is None:
            return
        keys.reveal(self)
        if self._from_keys and self.card.use is not None:
            self.card.use.setFocus(Qt.FocusReason.TabFocusReason)

    def fold(self) -> None:
        if self.card is None:
            return
        if self._wrap.isAncestorOf(self.window().focusWidget() or self):
            self.button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._wrap.hide()
        self._wrap.setParent(None)
        self._wrap.deleteLater()
        self.card = self._wrap = None
        if self._group.entry is self:
            self._group.entry = None
        self.button.set_open(False)
