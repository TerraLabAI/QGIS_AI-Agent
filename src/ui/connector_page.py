# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

































from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, QEvent, QRect, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFontMetrics, QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import source_rows
from ..core.served_state import served_label_map
from .connectors_page import SourceCard, mark_box, short_licence
from .external_links import open_external_url
from .icons import pixmap_for
from .library import common as C
from .library.common import link_html
from .library.parts import (
    Breadcrumb,
    SectionHead,
    edge,
    label,
    primary_button,
    search_pill,
    section_title,
)
from .library.pictures import watch_scroll, wear_square_mark
from .library.pressable import Pressable, labels_through, mouse_through
from .widgets import ElidedLabel, FlowLayout

_BOX_PX, _BOX_RADIUS = 56, 14
_DATASET_H = 54
_DATASET_MARK_PX = 30

_THUMB_W, _THUMB_H, _DATASET_THUMB_H = 72, 40, 60
_DATASETS_PREVIEW = 6
_DATASETS_PAGE = 30
_DATASET_FILTER_WAIT_MS = 120
_MAX_THEME_CHIPS = 5
_SUMMARY_PREVIEW_CHARS = 145
_PROMPTS = 3
_FACT_W = 132

_NARROW_W = 460

_MORE_SOURCES = 2


def _theme_label(key: str) -> str:

    norm = str(key or "").strip().lower()
    text = {
        "boundaries": "Boundaries",
        "addresses_places": "Places & addresses",
        "places_addresses": "Places & addresses",
        "buildings": "Buildings",
        "cadastre_planning": "Cadastre & planning",
        "transport": "Transport",
        "land_cover": "Land cover",
        "imagery": "Imagery",
        "elevation": "Elevation",
        "water": "Water",
        "climate_weather": "Climate & weather",
        "hazards": "Hazards",
        "nature": "Nature",
        "geology_soil": "Geology & soil",
        "population": "Population",
        "economy": "Economy",
        "agriculture": "Agriculture",
        "energy": "Energy & utilities",
        "energy_utilities": "Energy & utilities",
        "health": "Health",
        "basemaps": "Basemaps",
        "other": "Other",
    }.get(norm, norm.replace("_", " ").capitalize())
    return QCoreApplication.translate("ConnectorPage", text)


def _theme_glyph(theme: str, category: str) -> str:

    return {
        "boundaries": "globe",
        "addresses_places": "pin",
        "places_addresses": "pin",
        "buildings": "home",
        "cadastre_planning": "measure",
        "transport": "trending",
        "land_cover": "points",
        "imagery": "satellite",
        "elevation": "terrain",
        "water": "globe",
        "climate_weather": "globe",
        "hazards": "terrain",
        "nature": "points",
        "geology_soil": "terrain",
        "population": "person",
        "economy": "chart",
        "agriculture": "points",
        "energy": "trending",
        "energy_utilities": "trending",
        "health": "person",
        "basemaps": "layers",
    }.get(str(theme or "").strip().lower(), C.category_glyph(category))


def _preview_summary(text: str, limit: int = _SUMMARY_PREVIEW_CHARS) -> tuple:

    first, rest = _first_sentence(text)
    if len(first) <= limit:
        return first, rest
    cut = first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not cut:
        cut = first[:limit]
    return cut + "...", text


def _short_licence_pill(detail: dict) -> str:
    licences = [p.strip() for p in str(detail.get("licence") or "").split(",") if p.strip()]
    if not licences:
        return ""
    first = short_licence(licences[0])
    if not first:
        return ""
    return f"{first} +{len(licences) - 1}" if len(licences) > 1 else first


def _meta_pill(parent: QWidget, icon_name: str, text: str) -> QFrame:
    pill = QFrame(parent)
    pill.setObjectName("sourceMetaPill")
    pill.setStyleSheet(
        f"QFrame#sourceMetaPill {{ background: {C.T.bg}; border: 1px solid {C.T.border};"
        f" border-radius: {C.px(8)}px; }}"
    )
    lay = QHBoxLayout(pill)
    lay.setContentsMargins(C.px(9), C.px(4), C.px(10), C.px(4))
    lay.setSpacing(C.px(6))
    glyph = QLabel(pill)
    glyph.setPixmap(pixmap_for(glyph, C.line_glyph(icon_name), 13, QColor(C.T.text_2)))
    glyph.setStyleSheet("background: transparent;")
    lay.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
    lay.addWidget(label(pill, text, C.SMALL_PX, C.T.text_2), 0, Qt.AlignmentFlag.AlignVCenter)
    return pill


class ConnectorPage(QWidget):


    crumb_requested = pyqtSignal(int)
    prompt_chosen = pyqtSignal(str, object)
    example_opened = pyqtSignal(object)
    examples_requested = pyqtSignal(str)
    connector_opened = pyqtSignal(str)
    section_opened = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._id = ""
        self._coverage = ""
        self._url = ""
        self._name = ""
        self._logo_url = ""
        self._category = ""
        self._chip: dict = {}
        self._tiles: list = []
        self._cases: list = []
        self._examples_host: QWidget | None = None
        self._head_row: QHBoxLayout | None = None
        self._head_words: QVBoxLayout | None = None
        self._head_button: QPushButton | None = None
        self._datasets_title: QLabel | None = None
        self._datasets_host: QWidget | None = None
        self._datasets_filter = None
        self._datasets_filter_wrap: QWidget | None = None
        self._datasets_themes: _ThemeFilterBar | None = None
        self._datasets_more: QWidget | None = None
        self._datasets_more_btn: _Disclosure | None = None
        self._datasets_fewer_btn: _Disclosure | None = None
        self._datasets_limit = _DATASETS_PREVIEW
        self._datasets_theme = ""
        self._datasets: list = []
        self._prompt_rows: list = []
        self._more_cards: list = []
        self._reply = None
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(_DATASET_FILTER_WAIT_MS)
        self._filter_timer.timeout.connect(self._on_filter_ready)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(C.scroll_qss())
        C.keep_gutter(self._scroll)
        self._body = QWidget(self._scroll)
        self._page = QVBoxLayout(self._body)
        self._page.setSpacing(0)
        self._crumbs = Breadcrumb(self._body)
        self._crumbs.crumb.connect(self.crumb_requested.emit)
        self._page.addWidget(self._crumbs)
        self._column = QWidget(self._body)
        self._col = QVBoxLayout(self._column)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        self._page.addWidget(self._column)
        self._page.addStretch(1)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)
        self._scroll.viewport().installEventFilter(self)
        watch_scroll(self, self._scroll.verticalScrollBar())

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._fit()
        return super().eventFilter(obj, event)

    def _viewport_width(self) -> int:



        viewport = self._scroll.viewport().width()
        if not self._scroll.isVisible() or viewport < C.px(200):
            viewport = self.width() - C.px(10)
        return viewport

    def _fit(self) -> None:
        viewport = self._viewport_width()
        room = viewport - 2 * C.px(C.SPACE_4)
        width = max(C.px(240), min(room, C.px(C.COLUMN_W)))
        side = max(C.px(C.SPACE_4), (viewport - width) // 2)

        edge_px = C.px(C.EDGE)
        self._page.setContentsMargins(side - edge_px, 0, side - edge_px,
                                      C.px(C.SPACE_5))
        for row in self._prompt_rows:
            row.set_row_width(width)
        if self._more_cards:
            gap = C.px(C.TILE_GAP)
            card_w = max(1, (width - (_MORE_SOURCES - 1) * gap) // _MORE_SOURCES)
            for card in self._more_cards:
                card.set_card_width(card_w)
        self._place_button(width < C.px(_NARROW_W))

    def _place_button(self, narrow: bool) -> None:

        button, row, words = self._head_button, self._head_row, self._head_words
        if button is None or row is None or words is None:
            return
        under = words.indexOf(button) >= 0
        if narrow == under:
            return
        (words if under else row).removeWidget(button)
        if narrow:
            words.addSpacing(C.px(C.SPACE_2))
            words.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        else:

            last = words.itemAt(words.count() - 1)
            if last is not None and last.spacerItem() is not None:
                words.removeItem(last)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)

    def _clear(self) -> None:
        self._filter_timer.stop()
        self._tiles = []
        self._prompt_rows = []
        self._more_cards = []
        self._cases = []
        self._examples_host = None
        self._datasets_title = None
        self._datasets_host = None
        self._datasets_filter = None
        self._datasets_filter_wrap = None
        self._datasets_themes = None
        self._datasets_more = None
        self._datasets_more_btn = None
        self._datasets_fewer_btn = None
        self._datasets_limit = _DATASETS_PREVIEW
        self._datasets_theme = ""
        self._datasets = []
        self._datasets_state = ""

        source_rows.abort(self._reply)
        self._reply = None
        self._head_row = self._head_words = self._head_button = None
        while self._col.count():
            item = self._col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _gap(self, space: int) -> None:
        self._col.addSpacing(C.px(space))

    def _head(self, detail: dict, subtitle: str, button: QPushButton | None, summary: str = "") -> None:


        name = str(detail.get("name") or detail.get("id") or "")
        self._crumbs.set_trail([self.tr("Data sources"), name])
        card = QFrame(self._column)
        card.setObjectName("sourceHeroCard")
        card.setStyleSheet(
            f"QFrame#sourceHeroCard {{ background: {C.T.panel}; border: 1px solid {C.T.border};"
            f" border-radius: {C.px(C.RADIUS_HERO)}px; }}"
        )
        outer = QVBoxLayout(card)
        outer.setContentsMargins(C.px(18), C.px(16), C.px(18), C.px(16))
        outer.setSpacing(C.px(12))

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(C.px(14))
        row.addWidget(mark_box(card, detail, _BOX_PX, _BOX_RADIUS), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(C.px(3))
        words.addWidget(label(card, name, C.TITLE_PX, C.T.text, C.MEDIUM, wrap=True))
        if subtitle:
            words.addWidget(label(card, subtitle, C.BODY_PX, C.T.text_2, wrap=True))
        row.addLayout(words, 1)
        if button is not None:
            button.setParent(card)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(row)

        pills = QWidget(card)
        pills.setStyleSheet("background: transparent;")
        pills_lay = FlowLayout(pills, C.px(6), C.px(6))
        pills_lay.setContentsMargins(0, 0, 0, 0)
        coverage = str(detail.get("coverage") or "").strip()
        if coverage and len(coverage) <= _COVERAGE_MAX:
            cov_icon = "globe" if coverage.lower() == "worldwide" else "pin"
            pills_lay.addWidget(_meta_pill(pills, cov_icon, coverage))
        count = int(detail.get("datasets") or 0)
        if count > 0:
            ds_text = (self.tr("1 dataset") if count == 1
                       else self.tr("{n} datasets").format(n=C.ui_locale().toString(count)))
            pills_lay.addWidget(_meta_pill(pills, "layers", ds_text))
        lic = _short_licence_pill(detail)
        if lic:
            pills_lay.addWidget(_meta_pill(pills, "book", lic))
        if pills_lay.count():
            outer.addWidget(pills)
        else:
            pills.deleteLater()

        if summary and summary != subtitle:
            divider = QFrame(card)
            divider.setFixedHeight(1)
            divider.setStyleSheet(f"background: {C.T.border}; border: none;")
            outer.addWidget(divider)
            outer.addWidget(self._about(summary, card))

        self._head_row, self._head_words, self._head_button = row, words, button
        self._col.addWidget(edge(card))

    def _site(self, detail: dict) -> str:

        for key in ("homepage", "url"):
            value = str(detail.get(key) or "")
            if value.startswith("https://"):
                return value
        return ""

    def set_trail(self, names: list) -> None:

        self._crumbs.set_trail(names)

    def _chip_for(self, detail: dict) -> dict:
        value = str(detail.get("id") or "")
        if not value or value == "__other__":
            return {}
        return {"kind": "source", "label": str(detail.get("name") or value), "value": value,
                "glyph": str(detail.get("glyph") or "globe")}

    def _try_button(self, first: str) -> QPushButton | None:


        if not self._chip:
            return None
        button = primary_button(self._column, self.tr("Use in chat"))
        button.setToolTip(self.tr("Puts @{name} in the chat box, for a question of your own.")
                          .format(name=self._name))
        button.clicked.connect(lambda _c=False: self.prompt_chosen.emit("", dict(self._chip)))
        return button

    def _prompts_panel(self, prompts: list) -> QFrame:

        panel = QFrame(self._column)
        panel.setObjectName("sourcePrompts")
        panel.setStyleSheet(f"QFrame#sourcePrompts {{ background: {C.T.panel}; border: none;"
                            f" border-radius: {C.px(C.RADIUS_HERO)}px; }}")
        col = QVBoxLayout(panel)
        col.setContentsMargins(C.px(8), C.px(8), C.px(8), C.px(8))
        col.setSpacing(0)
        for text in prompts:
            item = _PromptRow(text, panel)
            item.clicked.connect(lambda _c=False, t=text: self.prompt_chosen.emit(t, dict(self._chip)))
            col.addWidget(item)
            self._prompt_rows.append(item)
        return panel

    def _paragraph(self, text: str) -> QLabel:

        return edge(label(self._column, text, C.BODY_PX, C.T.text_2, wrap=True))

    def _about(self, summary: str, parent: QWidget | None = None) -> QWidget:

        host = parent or self._column
        first, rest = _preview_summary(summary)
        text = QLabel(host)
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.RichText)
        text.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text_2) + " background: transparent;")
        html = f'<div style="line-height: 145%;">{C.escape(first)}</div>'
        if rest:
            more = (f' <a href="more:" style="color: {C.T.text}; text-decoration: none;'
                    f'{C.weight_css(C.MEDIUM)}">{C.escape(self.tr("More"))}</a>')
            html = html.replace("</div>", more + "</div>")
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            text.setOpenExternalLinks(False)

            def unfold(_href: str) -> None:
                text.setText(f'<div style="line-height: 145%;">'
                             f'{C.escape(summary).replace(chr(10), "<br>")}</div>')
                text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self._fit()

            text.linkActivated.connect(unfold)
        text.setText(html)
        return text

    def _tagline(self, detail: dict) -> str:

        tagline = str(detail.get("tagline") or "").strip()
        if tagline:
            return tagline
        return _bare_host(self._site(detail))

    def set_connector(self, detail: dict, cases: list | None = None, more: tuple | None = None) -> None:




        self._clear()
        detail = dict(detail or {})
        self._id = str(detail.get("id") or "")
        self._url = str(detail.get("url") or "")
        self._name = str(detail.get("name") or self._id)
        self._coverage = str(detail.get("coverage") or "")
        self._logo_url = str(detail.get("logo_url") or "")
        self._category = str(detail.get("category") or "")
        self._chip = self._chip_for(detail)
        self._scroll.verticalScrollBar().setValue(0)
        cases = [c for c in (cases or [])
                 if str((list(getattr(c, "connectors", ()) or []) or [""])[0]) == self._id]
        self._cases = cases
        prompts = [] if cases else [
            str(p).strip() for p in (detail.get("prompts") or []) if str(p).strip()][:_PROMPTS]
        first = str(getattr(cases[0], "prompt", "") or "") if cases else (prompts[0] if prompts else "")
        subtitle = self._tagline(detail)
        summary = str(detail.get("summary") or "").strip()
        self._head(detail, subtitle, self._try_button(first), summary=summary)
        self._datasets_section(int(detail.get("datasets") or 0), C.SPACE_4)
        if prompts and self._chip:
            self._gap(C.SPACE_4)
            self._col.addWidget(section_title(self._column, self.tr("Quick start")))
            self._gap(C.px(10) // max(1, C.px(1)))
            self._col.addWidget(self._prompts_panel(prompts))
        facts = self._facts(detail)
        if facts is not None:
            self._gap(C.SPACE_4)
            self._col.addWidget(facts)
        if cases:
            self._gap(C.SPACE_4)
            self._col.addWidget(self._examples_link(len(cases)))
        if more:
            self._more_section(*more)
        self._fit()

    def _more_section(self, key: str, name: str, rows: list) -> None:

        rows = [r for r in rows if str(r.get("id") or "") != self._id][:_MORE_SOURCES]
        if not rows:
            return
        self._gap(C.SPACE_5)
        head = SectionHead(self.tr("More in {shelf}").format(shelf=name), self._column)
        head.setObjectName("connectorMoreIn")
        head.clicked.connect(lambda _c=False, k=key: self.section_opened.emit(k))
        self._col.addWidget(head)
        self._gap(C.SPACE_1)
        host = QWidget(self._column)
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(C.px(C.TILE_GAP))
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for index, row in enumerate(rows):
            card = SourceCard(row, host)
            card.clicked.connect(lambda _c=False, k=card.key: self.connector_opened.emit(k))
            grid.addWidget(card, 0, index)
            self._more_cards.append(card)
        self._col.addWidget(host)

    def _datasets_section(self, count: int, gap: int = C.SPACE_4) -> None:




        if not self._id or not source_rows.available():
            return
        self._gap(gap)
        locale = C.ui_locale()
        title = (self.tr("Datasets ({n})").format(n=locale.toString(int(count)))
                 if count else self.tr("Datasets"))
        head_row = QWidget(self._column)
        head_lay = QHBoxLayout(head_row)
        head_lay.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        head_lay.setSpacing(C.px(C.SPACE_2))
        self._datasets_title = label(head_row, title, C.SECTION_PX, C.T.text, C.MEDIUM)
        head_lay.addWidget(self._datasets_title, 0, Qt.AlignmentFlag.AlignVCenter)
        head_lay.addStretch(1)
        if self._chip:
            head_lay.addWidget(
                label(head_row, self.tr("Click any dataset to load in chat"), C.SMALL_PX, C.T.text_2),
                0, Qt.AlignmentFlag.AlignVCenter,
            )
        self._col.addWidget(head_row)
        self._gap(C.SPACE_1)
        filt = search_pill(self._column, "connectorDatasetFilter", self.tr("Filter datasets..."))
        filt.setMaximumWidth(16777215)
        filt.textChanged.connect(lambda _t: self._filter_timer.start())
        filt_wrap = edge(filt)
        filt_wrap.hide()
        self._datasets_filter = filt
        self._datasets_filter_wrap = filt_wrap
        self._col.addWidget(filt_wrap)
        themes = _ThemeFilterBar(self._column)
        themes.theme_selected.connect(self._on_theme_selected)
        themes.hide()
        self._datasets_themes = themes
        self._col.addWidget(themes)
        self._gap(C.SPACE_1)
        frame = QFrame(self._column)
        frame.setObjectName("connectorDatasetsBox")
        frame.setStyleSheet(
            f"QFrame#connectorDatasetsBox {{ background: transparent; border: 1px solid {C.T.border};"
            f" border-radius: {C.px(C.RADIUS_TILE)}px; }}"
        )
        holder = QVBoxLayout(frame)
        holder.setContentsMargins(0, C.px(2), 0, C.px(2))
        holder.setSpacing(0)
        self._datasets_host = frame
        self._col.addWidget(edge(frame))
        more_wrap = QWidget(self._column)
        more_lay = QHBoxLayout(more_wrap)
        more_lay.setContentsMargins(0, C.px(6), 0, 0)
        more_lay.setSpacing(C.px(C.SPACE_2))
        self._datasets_more_btn = _Disclosure("", more_wrap)
        self._datasets_more_btn.setObjectName("connectorDatasetsMore")
        self._datasets_more_btn.clicked.connect(self._show_more_datasets)
        more_lay.addWidget(self._datasets_more_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._datasets_fewer_btn = _Disclosure(self.tr("Show fewer"), more_wrap)
        self._datasets_fewer_btn.setObjectName("connectorDatasetsFewer")
        self._datasets_fewer_btn.set_open(True)
        self._datasets_fewer_btn.clicked.connect(self._show_fewer_datasets)
        self._datasets_fewer_btn.hide()
        more_lay.addWidget(self._datasets_fewer_btn, 0, Qt.AlignmentFlag.AlignLeft)
        more_lay.addStretch(1)
        more_wrap.hide()
        self._datasets_more = more_wrap
        self._col.addWidget(more_wrap)
        self._datasets_state = "loading"
        self._fetch_datasets()

    def _on_filter_ready(self) -> None:
        self._datasets_limit = _DATASETS_PAGE if self._is_filtering() else _DATASETS_PREVIEW
        self._fill_datasets()

    def _on_theme_selected(self, theme: str) -> None:
        self._datasets_theme = str(theme or "")
        self._datasets_limit = _DATASETS_PAGE if self._is_filtering() else _DATASETS_PREVIEW
        self._fill_datasets()

    def _is_filtering(self) -> bool:
        query = (self._datasets_filter.text().strip()
                 if self._datasets_filter is not None else "")
        return bool(query or self._datasets_theme)

    def _show_more_datasets(self) -> None:
        base = max(self._datasets_limit, _DATASETS_PAGE if self._is_filtering() else _DATASETS_PREVIEW)
        self._datasets_limit = base + _DATASETS_PAGE
        self._fill_datasets()

    def _show_fewer_datasets(self) -> None:
        self._datasets_limit = _DATASETS_PREVIEW
        self._fill_datasets()

    def _fetch_datasets(self) -> None:

        self._datasets_state = "loading"
        self._fill_datasets()
        family = self._id
        self._reply = source_rows.fetch(
            lambda rows, error, f=family: self._on_datasets(f, rows, error), family=family)

    def _empty_datasets_host(self):
        layout = self._datasets_host.layout()
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        return layout

    def _fill_datasets(self) -> None:

        if self._datasets_host is None:
            return
        self._datasets_host.setUpdatesEnabled(False)
        try:
            layout = self._empty_datasets_host()
            if self._datasets_state == "loading":
                for _ in range(3):
                    layout.addWidget(_SkeletonRow(self._datasets_host))
                if self._datasets_more is not None:
                    self._datasets_more.hide()
            elif self._datasets_state == "error":
                line = label(self._datasets_host, "", C.BODY_PX, C.T.text_2)
                line.setTextFormat(Qt.TextFormat.RichText)
                line.setTextInteractionFlags(
                    Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
                line.setText(self.tr("The datasets could not be loaded.") + " "
                             + link_html("retry:", self.tr("Retry")))
                line.linkActivated.connect(lambda _h: self._fetch_datasets())
                layout.addWidget(edge(line))
                if self._datasets_more is not None:
                    self._datasets_more.hide()
            elif not self._datasets:
                text = self._paragraph(self.tr("No dataset listed yet."))
                text.setParent(self._datasets_host)
                layout.addWidget(text)
                if self._datasets_more is not None:
                    self._datasets_more.hide()
            else:
                locale = C.ui_locale()
                total = len(self._datasets)
                query = (self._datasets_filter.text().strip().lower()
                         if self._datasets_filter is not None else "")
                if self._datasets_filter_wrap is not None:
                    show_filter = total > _DATASETS_PREVIEW + 2
                    self._datasets_filter_wrap.setVisible(show_filter)
                    if show_filter and self._datasets_filter is not None:
                        self._datasets_filter.setPlaceholderText(
                            self.tr("Filter {n} datasets...").format(n=locale.toString(total))
                        )
                pool = ([r for r in self._datasets if str(r.get("theme") or "other") == self._datasets_theme]
                        if self._datasets_theme else self._datasets)
                if query:
                    words = query.split()
                    matched = [
                        r for r in pool
                        if all(w in (
                            " ".join(str(r.get(k) or "") for k in
                                     ("title", "publisher", "coverage", "licence", "theme", "explanation"))
                            + " " + _theme_label(str(r.get("theme") or ""))
                        ).lower() for w in words)
                    ]
                else:
                    matched = pool
                if self._datasets_title is not None:
                    if query or self._datasets_theme:
                        self._datasets_title.setText(
                            self.tr("Datasets ({shown} of {total})").format(
                                shown=locale.toString(len(matched)),
                                total=locale.toString(total),
                            )
                        )
                    else:
                        self._datasets_title.setText(
                            self.tr("Datasets ({n})").format(n=locale.toString(total))
                        )
                if not matched:
                    empty_msg = self._paragraph(self.tr("No dataset matches this filter."))
                    empty_msg.setParent(self._datasets_host)
                    layout.addWidget(empty_msg)
                    if self._datasets_more is not None:
                        self._datasets_more.hide()
                else:
                    page = _DATASETS_PAGE if (query or self._datasets_theme) else _DATASETS_PREVIEW
                    limit = max(self._datasets_limit, page)
                    shown = matched[:limit]
                    for idx, row in enumerate(shown):
                        prompt = str(row.get("example") or "").strip()
                        if not prompt and self._chip:
                            ds_title = str(row.get("title") or row.get("id") or "").strip()
                            if ds_title:
                                prompt = self.tr("Load {dataset} for my current map area").format(dataset=ds_title)
                        item = _DatasetRow(
                            row, self._datasets_host, self._coverage,
                            last=(idx == len(shown) - 1), clickable=bool(prompt),
                            source_logo_url=self._logo_url, source_name=self._name,
                            category=self._category, hide_theme=bool(self._datasets_theme),
                        )
                        if prompt:
                            item.clicked.connect(
                                lambda _c=False, e=prompt: self.prompt_chosen.emit(e, dict(self._chip)))
                        layout.addWidget(item)
                    if self._datasets_more is not None and self._datasets_more_btn is not None:
                        remaining = len(matched) - len(shown)
                        can_collapse = (not query and not self._datasets_theme
                                        and len(shown) > _DATASETS_PREVIEW)
                        self._datasets_more.setVisible(remaining > 0 or can_collapse)
                        if remaining > 0:
                            step = min(_DATASETS_PAGE, remaining)
                            self._datasets_more_btn.set_text(
                                self.tr("Show {step} more ({remaining} remaining)").format(
                                    step=locale.toString(step),
                                    remaining=locale.toString(remaining),
                                )
                            )
                            self._datasets_more_btn.set_open(False)
                            self._datasets_more_btn.show()
                        else:
                            self._datasets_more_btn.hide()
                        if self._datasets_fewer_btn is not None:
                            self._datasets_fewer_btn.setVisible(can_collapse)
        finally:
            self._datasets_host.setUpdatesEnabled(True)
        self._fit()

    def _on_datasets(self, family: str, rows: list, error: str) -> None:
        if family != self._id or self._datasets_host is None:
            return
        self._reply = None

        country, _language = source_rows.user_place()
        self._datasets = sorted(rows or [], key=lambda r: source_rows.relevance(r, country)[:2])
        self._datasets_state = "error" if error else "ready"
        self._datasets_theme = ""
        self._datasets_limit = _DATASETS_PREVIEW
        if self._datasets_themes is not None:
            self._datasets_themes.set_datasets(self._datasets)
        self._fill_datasets()

    def _examples_link(self, count: int) -> QWidget:

        text = (self.tr("See 1 example using {source}").format(source=self._name)
                if count == 1
                else self.tr("See %n examples using {source}", "", count).format(source=self._name))
        row = _ExamplesLinkRow(text, self._column)
        row.setObjectName("connectorExamplesLink")
        row.clicked.connect(lambda _c=False, sid=self._id: self.examples_requested.emit(sid))
        self._tiles.append(row)
        return edge(row)

    def _facts(self, detail: dict) -> QWidget | None:


        site = self._site(detail)
        first = [
            (self.tr("Website"), link_html(site, _bare_host(site)) if site else "", True),
        ]
        more = [
            (self.tr("Coverage"), str(detail.get("coverage") or "")
             if len(str(detail.get("coverage") or "")) > _COVERAGE_MAX else "", False),
            (self.tr("Licence"), str(detail.get("licence") or ""), False),
            (self.tr("Attribution"), str(detail.get("attribution") or ""), False),
            (self.tr("Access"), self._status_line(detail), False),
            (self.tr("Good to know"), str(detail.get("caveat") or ""), False),
        ]
        terms = str(detail.get("terms_url") or "")
        if terms.startswith("https://") and terms.rstrip("/") not in {
                self._url.rstrip("/"), site.rstrip("/")}:
            more.append((self.tr("Licence and terms"), link_html(terms, _host(terms)), True))
        first = [r for r in first if str(r[1]).strip()]
        more = [r for r in more if str(r[1]).strip()]
        if not first and not more:
            return None
        card = QFrame(self._column)
        card.setObjectName("sourceDetailsCard")
        card.setStyleSheet(
            f"QFrame#sourceDetailsCard {{ background: {C.T.bg}; border: 1px solid {C.T.border};"
            f" border-radius: {C.px(C.RADIUS_TILE)}px; }}"
        )
        col = QVBoxLayout(card)
        col.setContentsMargins(C.px(16), C.px(4), C.px(16), C.px(4))
        col.setSpacing(0)
        if first:
            col.addWidget(self._fact_table(first, card))
        if more:
            table = self._fact_table(more, card)
            if not first:
                col.addWidget(table)
                return edge(card)
            sep = QFrame(card)
            sep.setFixedHeight(1)
            sep.setStyleSheet(f"background: {C.T.border}; border: none;")
            col.addWidget(sep)
            table.hide()
            toggle = _Disclosure(self.tr("More details"), card, inset=0)
            toggle.setObjectName("connectorMoreDetails")

            def flip() -> None:
                showing = not table.isVisible()
                table.setVisible(showing)
                toggle.set_open(showing)
                self._fit()

            toggle.clicked.connect(flip)
            toggle_wrap = QWidget(card)
            toggle_wrap.setStyleSheet("background: transparent;")
            t_lay = QHBoxLayout(toggle_wrap)
            t_lay.setContentsMargins(0, C.px(6), 0, C.px(6))
            t_lay.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
            t_lay.addStretch(1)
            col.addWidget(toggle_wrap)
            col.addWidget(table)
        return edge(card)

    def _fact_table(self, rows: list, parent: QWidget) -> QWidget:
        host = QWidget(parent)
        host.setStyleSheet("background: transparent;")
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        for index, (name, value, rich) in enumerate(rows):
            if index:
                rule = QFrame(host)
                rule.setFixedHeight(1)
                rule.setStyleSheet(f"background: {C.T.border}; border: none;")
                col.addWidget(rule)
            line = QHBoxLayout()
            line.setContentsMargins(0, C.px(10), 0, C.px(10))
            line.setSpacing(C.px(C.SPACE_2))
            key = label(host, name, C.BODY_PX, C.T.text_2, wrap=True)
            key.setFixedWidth(C.px(_FACT_W))
            line.addWidget(key, 0, Qt.AlignmentFlag.AlignTop)
            text = QLabel(host)
            text.setWordWrap(True)
            text.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text) + " background: transparent;")
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            if rich:
                text.setTextFormat(Qt.TextFormat.RichText)
                text.setText(str(value))
                text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                text.setOpenExternalLinks(False)
                text.linkActivated.connect(self._open_link)
            else:
                text.setText(str(value))
                text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            line.addWidget(text, 1)
            col.addLayout(line)
        return host

    def _open_link(self, href: str) -> None:
        if str(href or "").startswith("https://"):
            open_external_url(str(href), parent=self)

    def _status_line(self, detail: dict) -> str:






        status = str(detail.get("status") or "").strip()
        served = str(detail.get("status_label") or "").strip()
        if served:
            return served[:200]

        served_map = served_label_map("status_labels")
        if status in served_map:
            return served_map[status]
        return {
            "ready": self.tr("Included automatically by AI Agent."),
            "key": self.tr("Uses your own provider account."),
            "community": self.tr("Free, run by volunteers: may be slower or rate-limited."),
        }.get(status, "")

    def tiles(self) -> list:

        return list(self._prompt_rows) + [t for t in self._tiles if not t.isHidden()]

    def connector_id(self) -> str:
        return self._id



_COVERAGE_MAX = 40


def _first_sentence(text: str) -> tuple:

    import re

    text = str(text or "").strip()
    match = re.search(r"[.!?](\s+)(?=[A-Z0-9\u00C0-\u024F])", text)
    if not match or match.end() >= len(text):
        return text, ""
    return text[:match.start() + 1], text[match.end():]


def _host(url: str) -> str:

    try:
        from urllib.parse import urlsplit

        return urlsplit(str(url)).hostname or str(url)
    except ValueError:
        return str(url)


def _bare_host(url: str) -> str:
    host = _host(url) if url else ""
    return host[4:] if host.startswith("www.") else host


class _PromptRow(Pressable):


    def __init__(self, text: str, parent=None):
        super().__init__(parent, radius=C.px(10), hover=lambda: C.T.selected, press=lambda: C.T.press)
        self.setToolTip(self.tr("Puts this request in the chat box, ready to edit."))
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(12), C.px(10), C.px(12), C.px(10))
        row.setSpacing(C.px(C.SPACE_2))
        self._words = label(self, text, C.BODY_PX, C.T.text, wrap=True)
        row.addWidget(self._words, 1)
        arrow = QLabel(self)
        arrow.setPixmap(pixmap_for(arrow, C.line_glyph("chevron_right"), 16, QColor(C.T.text_2)))
        arrow.setStyleSheet("background: transparent;")
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(text)

    def set_row_width(self, width: int) -> None:



        room = max(1, width - 2 * C.px(8) - 2 * C.px(12) - C.px(C.SPACE_2) - C.px(16))
        self._words.ensurePolished()
        metrics = QFontMetrics(self._words.font())
        lines = metrics.boundingRect(QRect(0, 0, room, 100000), int(Qt.TextFlag.TextWordWrap),
                                     self._words.text())
        height = max(metrics.lineSpacing(), lines.height())
        self._words.setFixedHeight(height)
        self.setMinimumHeight(height + 2 * C.px(10))


class _ExamplesLinkRow(Pressable):


    def __init__(self, text: str, parent=None):
        super().__init__(parent, radius=C.px(C.RADIUS_TILE),
                         rest=lambda: C.T.panel, hover=lambda: C.T.hover, press=lambda: C.T.press)
        self.setFixedHeight(C.px(48))
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(14), 0, C.px(14), 0)
        row.setSpacing(C.px(10))
        icon = QLabel(self)
        icon.setPixmap(pixmap_for(icon, C.line_glyph("image"), 16, QColor(C.T.text_2)))
        icon.setStyleSheet("background: transparent;")
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(label(self, text, C.BODY_PX, C.T.text, C.MEDIUM), 1, Qt.AlignmentFlag.AlignVCenter)
        arrow = QLabel(self)
        arrow.setPixmap(pixmap_for(arrow, C.line_glyph("chevron_right"), 16, QColor(C.T.text_2)))
        arrow.setStyleSheet("background: transparent;")
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(text)


class _Disclosure(Pressable):


    def __init__(self, text: str, parent=None, inset: int = C.EDGE):
        super().__init__(parent, radius=C.px(8))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(inset), C.px(4), C.px(inset or C.EDGE), C.px(4))
        row.setSpacing(C.px(4))
        self._label = label(self, text, C.BODY_PX, C.T.text, C.MEDIUM)
        row.addWidget(self._label)
        self._chevron = QLabel(self)
        self._chevron.setStyleSheet("background: transparent;")
        row.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(text)
        self.set_open(False)

    def set_text(self, text: str) -> None:
        self._label.setText(text)
        self.setAccessibleName(text)

    def set_open(self, open_: bool) -> None:
        self._chevron.setPixmap(pixmap_for(self._chevron, C.line_glyph("chevron_down" if open_ else "chevron_right"),
                                           16, QColor(C.T.text_2)))


class _SkeletonRow(QWidget):


    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(C.px(_DATASET_H))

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


class _ThemeFilterBar(QWidget):


    theme_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("connectorThemeBar")
        self._active = ""
        self._buttons: list = []
        self._lay = FlowLayout(self, C.px(6), C.px(6))
        self._lay.setContentsMargins(C.px(C.EDGE), C.px(10), C.px(C.EDGE), C.px(4))

    def set_datasets(self, rows: list) -> None:
        self._active = ""
        self._buttons = []
        while self._lay.count():
            item = self._lay.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        if len(rows) <= _DATASETS_PREVIEW + 2:
            self.hide()
            return
        counts: dict = {}
        for row in rows:
            theme = str(row.get("theme") or "other")
            counts[theme] = counts.get(theme, 0) + 1
        named = [(k, n) for k, n in counts.items() if k != "other"]
        if len(counts) < 2 or not named:
            self.hide()
            return
        ordered = sorted(named, key=lambda pair: (-pair[1], _theme_label(pair[0]).lower()))[:_MAX_THEME_CHIPS]
        pills = [("", self.tr("All"))]
        for key, _n in ordered:
            pills.append((key, _theme_label(key)))
        for key, text in pills:

            btn = QPushButton(text.replace("&", "&&"), self)
            btn.setObjectName(f"datasetTheme_{key or 'all'}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _c=False, k=key: self._on_click(k))
            self._lay.addWidget(btn)
            self._buttons.append((key, btn))
        self._apply_styles()
        self.show()

    def _on_click(self, key: str) -> None:
        next_key = "" if (key and self._active == key) else key
        if next_key == self._active:
            return
        self._active = next_key
        self._apply_styles()
        self.theme_selected.emit(next_key)

    def _apply_styles(self) -> None:
        h = C.px(26)
        radius = h // 2
        pad = C.px(10)
        for key, btn in self._buttons:
            active = key == self._active
            bg = C.T.selected if active else C.T.bg
            fg = C.T.text if active else C.T.text_2
            border = C.T.text if active else C.T.border
            weight = C.weight_css(C.MEDIUM) if active else ""
            btn.setStyleSheet(C.qss(
                f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {border};"
                f" border-radius: {radius}px; padding: 0 {pad}px;"
                f" min-height: {h - 2}px; max-height: {h - 2}px;"
                f" font-size: {C.SMALL_PX}px;{weight} }}"
                f"QPushButton:hover {{ background: {C.T.hover}; color: {C.T.text};"
                f" border-color: {C.T.text_2}; }}"
                f"QPushButton:focus {{ border: 2px solid {C.T.text};"
                f" padding: 0 {max(0, pad - 1)}px; min-height: {h - 4}px; max-height: {h - 4}px;"
                " outline: none; }"
            ))


class _DatasetRow(Pressable):



    def __init__(self, row: dict, parent=None, source_coverage: str = "", last: bool = False,
                 clickable: bool | None = None, source_logo_url: str = "", source_name: str = "",
                 category: str = "", hide_theme: bool = False):
        if clickable is None:
            clickable = bool(str(row.get("example") or "").strip())
        self._last = bool(last)
        super().__init__(parent, radius=C.px(8),
                         hover=(None if clickable else lambda: ""),
                         press=(None if clickable else lambda: ""),
                         focus=(Qt.FocusPolicy.TabFocus if clickable else Qt.FocusPolicy.NoFocus))
        if not clickable:
            self.unsetCursor()

        thumb = str(row.get("thumb_url") or "")
        row_logo = str(row.get("logo_url") or "")
        theme = str(row.get("theme") or "").strip().lower()
        self.setFixedHeight(C.px(_DATASET_THUMB_H if thumb else _DATASET_H))
        line = QHBoxLayout(self)
        line.setContentsMargins(C.px(12), 0, C.px(12), 0)
        line.setSpacing(C.px(12))
        if thumb:
            from .library.pictures import wear_thumbnail

            picture = QLabel(self)
            wear_thumbnail(picture, thumb, C.px(_THUMB_W), C.px(_THUMB_H))
            line.addWidget(picture, 0, Qt.AlignmentFlag.AlignVCenter)
        elif row_logo and row_logo != str(source_logo_url or ""):
            mark = QLabel(self)
            wear_square_mark(
                mark,
                {"logo_url": row_logo, "name": str(row.get("publisher") or row.get("provider") or "")},
                C.accent_of(category),
                C.px(_DATASET_MARK_PX),
                C.px(7),
            )
            mouse_through(mark)
            line.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        else:

            tile = QLabel(self)
            tile_px = C.px(_DATASET_MARK_PX)
            tile.setFixedSize(tile_px, tile_px)
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
            accent = QColor(C.accent_of(category))
            tint = QColor(accent)
            tint.setAlpha(28 if C.T is C.DARK_PALETTE else 18)
            tile.setStyleSheet(
                f"QLabel {{ background: rgba({tint.red()},{tint.green()},{tint.blue()},{tint.alpha()});"
                f" border-radius: {C.px(7)}px; }}"
            )
            tile.setPixmap(pixmap_for(tile, C.line_glyph(_theme_glyph(theme, category)), 15, accent))
            mouse_through(tile)
            line.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        title = str(row.get("title") or row.get("id") or "")
        self.setAccessibleName(title)
        meta_parts: list = []
        if theme and theme != "other" and not hide_theme:
            meta_parts.append(_theme_label(theme))
        publisher = str(row.get("publisher") or "").strip()
        if publisher and publisher.casefold() != str(source_name or "").strip().casefold():
            meta_parts.append(publisher)
        else:
            coverage = str(row.get("coverage") or "").strip()
            same = coverage.casefold() == str(source_coverage or "").strip().casefold()
            if coverage and not same and len(coverage) <= 28:
                meta_parts.append(coverage)
        meta = " · ".join(meta_parts[:2])
        self.setAccessibleDescription(meta)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        text_col.addStretch(1)
        name = ElidedLabel(title, self)
        name.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text, C.MEDIUM))
        text_col.addWidget(name)
        if meta:
            sub = ElidedLabel(meta, self)
            sub.setStyleSheet(C.text_qss(C.SMALL_PX, C.T.text_2))
            text_col.addWidget(sub)
        text_col.addStretch(1)
        line.addLayout(text_col, 1)

        if clickable:
            chevron = QLabel(self)
            chevron.setPixmap(pixmap_for(chevron, C.line_glyph("chevron_right"), 14, QColor(C.T.text_2)))
            chevron.setStyleSheet("background: transparent;")
            line.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
            self.setToolTip(self.tr("Click to load this dataset with AI Agent."))
        labels_through(self)

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self._last:
            return
        painter = QPainter(self)
        try:
            painter.setPen(QColor(C.T.border))
            y = self.height() - 1
            painter.drawLine(C.px(12), y, self.width() - C.px(12), y)
        finally:
            painter.end()


__all__ = ["ConnectorPage"]


