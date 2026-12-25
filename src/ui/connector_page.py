# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QRect, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFontMetrics, QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import source_rows
from ..core.served_state import served_label_map
from .connectors_page import SourceCard, dataset_priority, mark_box, short_licence
from .external_links import open_external_url
from .icons import pixmap_for
from .library import common as C
from .library.common import link_html
from .library.dataset_card import DatasetEntry, OneOpen, dataset_prompt, shown_title
from .library.dataset_rows import (
    DATASET_H,
    SkeletonRow,
    chevron,
    dataset_error,
    dataset_heading,
    point_chevron,
)
from .library.parts import (
    LibraryPage,
    SectionHead,
    edge,
    label,
    primary_button,
    search_pill,
    section_title,
)
from .library.pictures import mark_logo, watch_scroll, wear_square_mark, wear_thumbnail
from .library.pressable import Pressable, labels_through, mouse_through
from .library.themes import theme_glyph, theme_label
from .mention_search import fold
from .widgets import ElidedLabel, FlowLayout

_BOX_PX, _BOX_RADIUS = 56, 14
_DATASET_MARK_PX = 30

_THUMB_W, _THUMB_H, _DATASET_THUMB_H = 72, 40, 60
_DATASETS_PREVIEW = 6
_DATASETS_PAGE = 30
_DATASET_FILTER_WAIT_MS = 120
_MAX_THEME_CHIPS = 5
_SUMMARY_PREVIEW_CHARS = 145
_PROMPTS = 3
_FACT_W = 132

_MORE_SOURCES = 2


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


def _matching_datasets(rows: list, query: str, documents: dict[int, str]) -> list:

    query = fold(query.strip())
    if not query:
        return rows
    words = query.split()
    matches = []
    for row in rows:
        hay = documents.get(id(row))
        if hay is None:
            text = " ".join(str(row.get(k) or "") for k in (
                "id", "title", "publisher", "provider", "coverage", "licence", "theme", "explanation",
            ))
            hay = fold(text + " " + theme_label(str(row.get("theme") or "")))
            documents[id(row)] = hay
        if all(word in hay for word in words):
            matches.append(row)
    return sorted(matches, key=lambda row: dataset_priority(row, query))


class ConnectorPage(LibraryPage):


    crumb_requested = pyqtSignal(int)
    prompt_chosen = pyqtSignal(str, object)
    example_opened = pyqtSignal(object)
    examples_requested = pyqtSignal(str)
    connector_opened = pyqtSignal(str)
    section_opened = pyqtSignal(str)
    datasets_ready = pyqtSignal()
    batch_requested = pyqtSignal(object)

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
        self._use = primary_button(self, self.tr("Use in chat"))
        self._use.clicked.connect(lambda _c=False: self.prompt_chosen.emit("", dict(self._chip)))
        self._pin_action(self._use)
        self._datasets_title: QLabel | None = None
        self._datasets_host: QWidget | None = None
        self._dataset_rows: list = []
        self._datasets_filter = None
        self._datasets_filter_wrap: QWidget | None = None
        self._datasets_themes: _ThemeFilterBar | None = None
        self._datasets_more: QWidget | None = None
        self._datasets_more_btn: _Disclosure | None = None
        self._datasets_fewer_btn: _Disclosure | None = None
        self._dataset_matches = []
        self._one_open = OneOpen()
        self._datasets_theme = ""
        self._datasets: list = []
        self._dataset_text: dict[int, str] = {}
        self._prompt_rows: list = []
        self._more_cards: list = []
        self._reply = None
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(_DATASET_FILTER_WAIT_MS)
        self._filter_timer.timeout.connect(self._on_filter_ready)

        self._crumbs.crumb.connect(self.crumb_requested.emit)
        self._column = QWidget(self._body)
        self._col = QVBoxLayout(self._column)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        self._page.addWidget(self._column)
        self._page.addStretch(1)
        watch_scroll(self, self._scroll.verticalScrollBar())

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._fit()
        return super().eventFilter(obj, event)

    def _fit(self) -> None:
        width = self._fit_column()
        for row in self._prompt_rows:
            row.set_row_width(width)
        if self._more_cards:
            gap = C.px(C.TILE_GAP)
            cols = _MORE_SOURCES if width >= C.px(620) else 1
            card_w = (width + 2 * C.px(C.EDGE) - (cols - 1) * gap) // cols
            for index, card in enumerate(self._more_cards):
                grid = card.parentWidget().layout()
                if grid.getItemPosition(grid.indexOf(card))[:2] != divmod(index, cols):
                    grid.removeWidget(card)
                    grid.addWidget(card, *divmod(index, cols))
                card.set_card_width(card_w)

    def _clear(self) -> None:
        self._filter_timer.stop()
        self._tiles = []
        self._dataset_rows = []
        self._prompt_rows = []
        self._more_cards = []
        self._cases = []
        self._datasets_title = None
        self._datasets_host = None
        self._datasets_filter = None
        self._datasets_filter_wrap = None
        self._datasets_themes = None
        self._datasets_more = None
        self._datasets_more_btn = None
        self._datasets_fewer_btn = None
        self._dataset_matches = []
        self._datasets_theme = ""
        self._datasets = []
        self._dataset_text.clear()
        self._datasets_state = ""

        self.cancel_fetch()
        while self._col.count():
            item = self._col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _gap(self, space: int) -> None:
        self._col.addSpacing(C.px(space))

    def _head(self, detail: dict, subtitle: str, summary: str = "") -> None:
        self._use.setVisible(bool(self._chip))
        self._use.setToolTip(self.tr("Puts @{name} in the chat box, for a question of your own.")
                             .format(name=self._name))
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

    def dataset_view(self) -> tuple:
        query = self._datasets_filter.text() if self._datasets_filter is not None else ""
        shown = self._datasets_host.layout().count() if self._dataset_matches else 0
        return query, self._datasets_theme, shown

    def set_connector(self, detail: dict, cases: list | None = None, more: tuple | None = None,
                      view: tuple | None = None) -> None:




        self._clear()
        detail = dict(detail or {})
        self._id = str(detail.get("id") or "")
        self._url = str(detail.get("url") or "")
        self._name = str(detail.get("name") or self._id)
        self._coverage = str(detail.get("coverage") or "")
        self._logo_url = mark_logo(detail)
        self._category = str(detail.get("category") or "")
        self._chip = self._chip_for(detail)
        self._scroll.verticalScrollBar().setValue(0)
        cases = [c for c in (cases or [])
                 if str((list(getattr(c, "connectors", ()) or []) or [""])[0]) == self._id]
        self._cases = cases
        prompts = [] if cases else [
            str(p).strip() for p in (detail.get("prompts") or []) if str(p).strip()][:_PROMPTS]
        subtitle = self._tagline(detail)
        summary = str(detail.get("summary") or "").strip()
        self._head(detail, subtitle, summary=summary)
        if cases:
            self._gap(C.SPACE_2)
            self._col.addWidget(self._examples_link(len(cases)))
        query, self._datasets_theme, self._restore_count = view or ("", "", 0)
        self._datasets_section(int(detail.get("datasets") or 0), query)
        if prompts and self._chip:
            self._gap(C.SPACE_4)
            self._col.addWidget(section_title(self._column, self.tr("Quick start")))
            self._gap(10)
            self._col.addWidget(self._prompts_panel(prompts))
        facts = self._facts(detail)
        if facts is not None:
            self._gap(C.SPACE_4)
            self._col.addWidget(facts)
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

    def _datasets_section(self, count: int, query: str) -> None:




        if not self._id or not source_rows.available():
            return
        self._gap(C.SPACE_3)
        locale = C.ui_locale()
        title = (self.tr("Datasets ({n})").format(n=locale.toString(int(count)))
                 if count else self.tr("Datasets"))
        head, self._datasets_title = dataset_heading(self._column, title)
        self._col.addWidget(head)
        self._gap(C.SPACE_1)
        filt = search_pill(self._column, "connectorDatasetFilter", self.tr("Filter datasets..."))
        filt.setText(query)
        filt.textChanged.connect(lambda _t: self._filter_timer.start())
        filt_wrap = QWidget(self._column)
        filter_line = QHBoxLayout(filt_wrap)
        filter_line.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        filter_line.addWidget(filt)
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
        self._fill_datasets()

    def _on_theme_selected(self, theme: str) -> None:
        self._datasets_theme = str(theme or "")
        self._fill_datasets()

    def _is_filtering(self) -> bool:
        query = (self._datasets_filter.text().strip()
                 if self._datasets_filter is not None else "")
        return bool(query or self._datasets_theme)

    def _show_more_datasets(self) -> None:
        if self._filter_timer.isActive():
            self.flush_search()
        elif self._datasets_host is not None and self._dataset_matches:
            index = len(self._dataset_rows)
            keyboard = self._datasets_more_btn.has_selection()
            self._append_datasets(_DATASETS_PAGE)
            self._fit()
            if keyboard and index < len(self._dataset_rows):
                self.batch_requested.emit(self._dataset_rows[index])

    def _show_fewer_datasets(self) -> None:
        keyboard = self._datasets_fewer_btn.has_selection()
        self._fill_datasets()
        if keyboard and self._dataset_rows:
            self.batch_requested.emit(self._dataset_rows[-1])

    def cancel_fetch(self) -> None:
        source_rows.abort(self._reply)
        self._reply = None

    def loading_datasets(self) -> bool:
        return self._datasets_host is not None and self._datasets_state == "loading"

    def _fetch_datasets(self) -> None:
        self._datasets_state = "loading"
        self._fill_datasets()
        family = self._id
        self._reply = source_rows.fetch(
            lambda rows, error, f=family: self._on_datasets(f, rows, error), family=family)

    def _empty_datasets_host(self):
        self._dataset_matches = []
        self._dataset_rows = []
        self._one_open = OneOpen()
        layout = self._datasets_host.layout()
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        return layout

    def _fill_datasets(self, restore_count: int = 0) -> None:

        if self._datasets_host is None:
            return
        self._filter_timer.stop()
        self._datasets_host.setUpdatesEnabled(False)
        try:
            layout = self._empty_datasets_host()
            if self._datasets_state == "loading":
                for _ in range(3):
                    layout.addWidget(SkeletonRow(self._datasets_host))
                if self._datasets_more is not None:
                    self._datasets_more.hide()
            elif self._datasets_state == "error":
                layout.addWidget(dataset_error(self._datasets_host, self._fetch_datasets))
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
                matched = _matching_datasets(pool, query, self._dataset_text)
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
                    self._dataset_matches = matched
                    batch = _DATASETS_PAGE if self._is_filtering() else _DATASETS_PREVIEW
                    self._append_datasets(max(batch, restore_count))
        finally:
            self._datasets_host.setUpdatesEnabled(True)
        self._fit()

    def _append_datasets(self, count: int) -> None:
        layout = self._datasets_host.layout()
        start = layout.count()
        end = min(start + count, len(self._dataset_matches))
        if start >= end:
            return
        if start:
            layout.itemAt(start - 1).widget().button.show_divider()
        locale = C.ui_locale()
        for idx in range(start, end):
            row = self._dataset_matches[idx]
            item = _DatasetRow(
                row, self._datasets_host, self._coverage, last=(idx == end - 1),
                source_logo_url=self._logo_url, source_name=self._name,
                category=self._category, hide_theme=bool(self._datasets_theme),
            )
            self._dataset_rows.append(item)
            entry = DatasetEntry(row, item, C.px(12 + _DATASET_MARK_PX + 12), self._one_open, self._datasets_host)
            entry.used.connect(lambda r: self.prompt_chosen.emit(dataset_prompt(r), dict(self._chip)))
            layout.addWidget(entry)
        if self._datasets_more is not None and self._datasets_more_btn is not None:
            remaining = len(self._dataset_matches) - end
            can_collapse = not self._is_filtering() and end > _DATASETS_PREVIEW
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

    def _on_datasets(self, family: str, rows: list, error: str) -> None:
        if family != self._id or self._datasets_host is None:
            return
        self._reply = None

        country, _language = source_rows.user_place()
        self._dataset_text.clear()
        self._datasets = sorted(rows or [], key=lambda r: source_rows.relevance(r, country)[:2])
        self._datasets_state = "error" if error else "ready"
        if not error and self._datasets_themes is not None:
            self._datasets_theme = self._datasets_themes.set_datasets(self._datasets, self._datasets_theme)
            if len(self._datasets) <= _DATASETS_PREVIEW + 2:
                self._datasets_filter.clear()
        self._fill_datasets(self._restore_count)
        self.datasets_ready.emit()

    def _examples_link(self, count: int) -> QWidget:

        text = (self.tr("See 1 example using {source}").format(source=self._name)
                if count == 1
                else self.tr("See %n examples using {source}", "", count).format(source=self._name))
        row = _ExamplesLinkRow(text, self._cases, self._column)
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

    def search_field(self, include_hidden: bool = False):
        if include_hidden or (self._datasets_filter_wrap is not None and not self._datasets_filter_wrap.isHidden()):
            return self._datasets_filter
        return None

    def flush_search(self) -> None:
        if self._filter_timer.isActive():
            self._filter_timer.stop()
            self._on_filter_ready()

    def clear_search(self) -> bool:
        if self._datasets_filter is None or not self._datasets_filter.text():
            return False
        self._datasets_filter.clear()
        self.flush_search()
        return True

    def first_dataset(self):
        return self._dataset_rows[0] if self._dataset_rows else None

    def tiles(self) -> list:
        datasets = list(self._dataset_rows)
        if self._datasets_more is not None and not self._datasets_more.isHidden():
            datasets.extend(b for b in (self._datasets_more_btn, self._datasets_fewer_btn)
                            if b is not None and not b.isHidden())
        if self._is_filtering():
            return datasets
        examples = [tile for tile in self._tiles if not tile.isHidden()]
        return examples + datasets + self._prompt_rows + self._more_cards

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


    def __init__(self, text: str, cases: list, parent=None):
        super().__init__(parent, radius=C.px(C.RADIUS_TILE),
                         rest=lambda: C.T.panel, hover=lambda: C.T.hover, press=lambda: C.T.press)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(10), C.px(10), C.px(14), C.px(10))
        row.setSpacing(C.px(12))
        self._previews = []
        pictures = QHBoxLayout()
        pictures.setSpacing(C.px(4))
        for case in cases[:3]:
            url = case.preview()
            if url:
                picture = QLabel(self)
                picture.setFixedSize(C.px(72), C.px(40))
                wear_thumbnail(picture, url, picture.width(), picture.height())
                pictures.addWidget(picture)
                self._previews.append(picture)
        if self._previews:
            row.addLayout(pictures)
        row.addWidget(label(self, text, C.BODY_PX, C.T.text, C.MEDIUM, wrap=True), 1)
        arrow = QLabel(self)
        arrow.setPixmap(pixmap_for(arrow, C.line_glyph("chevron_right"), 16, QColor(C.T.text_2)))
        arrow.setStyleSheet("background: transparent;")
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(text)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        for index, picture in enumerate(self._previews):
            picture.setVisible(self.width() >= C.px(320 + index * 138))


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

    def has_selection(self) -> bool:
        return self._focused or self.window().focusWidget() is self

    def set_text(self, text: str) -> None:
        self._label.setText(text)
        self.setAccessibleName(text)

    def set_open(self, open_: bool) -> None:
        self._chevron.setPixmap(pixmap_for(self._chevron, C.line_glyph("chevron_down" if open_ else "chevron_right"),
                                           16, QColor(C.T.text_2)))


class _ThemeFilterBar(QWidget):


    theme_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("connectorThemeBar")
        self._active = ""
        self._buttons: list = []
        self._lay = FlowLayout(self, C.px(6), C.px(6))
        self._lay.setContentsMargins(C.px(C.EDGE), C.px(10), C.px(C.EDGE), C.px(4))

    def set_datasets(self, rows: list, active: str) -> str:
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
            return ""
        counts: dict = {}
        for row in rows:
            theme = str(row.get("theme") or "other")
            counts[theme] = counts.get(theme, 0) + 1
        named = [(k, n) for k, n in counts.items() if k != "other"]
        if len(counts) < 2 or not named:
            self.hide()
            return ""
        ordered = sorted(named, key=lambda pair: (-pair[1], theme_label(pair[0]).lower()))[:_MAX_THEME_CHIPS]
        pills = [("", self.tr("All"))]
        for key, _n in ordered:
            pills.append((key, theme_label(key)))
        for key, text in pills:

            btn = QPushButton(text.replace("&", "&&"), self)
            btn.setObjectName(f"datasetTheme_{key or 'all'}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _c=False, k=key: self._on_click(k))
            self._lay.addWidget(btn)
            self._buttons.append((key, btn))
        if any(key == active for key, _btn in self._buttons):
            self._active = active
        self._apply_styles()
        self.show()
        return self._active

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
                 source_logo_url: str = "", source_name: str = "",
                 category: str = "", hide_theme: bool = False):
        self._last = bool(last)
        self._open = False
        super().__init__(parent, radius=C.px(8))

        thumb = str(row.get("thumb_url") or "")
        row_logo = mark_logo(row)
        theme = str(row.get("theme") or "").strip().lower()
        self.setFixedHeight(C.px(_DATASET_THUMB_H if thumb else DATASET_H))
        line = QHBoxLayout(self)
        line.setContentsMargins(C.px(12), 0, C.px(12), 0)
        line.setSpacing(C.px(12))
        if thumb:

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
            tile.setPixmap(pixmap_for(tile, C.line_glyph(theme_glyph(theme, category)), 15, accent))
            mouse_through(tile)
            line.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        title = shown_title(row)
        self.key = str(row.get("id") or title)
        self.setAccessibleName(title)
        meta_parts: list = []
        if theme and theme != "other" and not hide_theme:
            meta_parts.append(theme_label(theme))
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

        self._chevron = chevron(self, "chevron_down")
        line.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)

    def set_open(self, open_: bool) -> None:
        self._open = open_
        point_chevron(self._chevron, "chevron_up" if open_ else "chevron_down")
        self.update()

    def show_divider(self) -> None:
        self._last = False
        self.update()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self._last or self._open:
            return
        painter = QPainter(self)
        try:
            painter.setPen(QColor(C.T.border))
            y = self.height() - 1
            painter.drawLine(C.px(12), y, self.width() - C.px(12), y)
        finally:
            painter.end()


__all__ = ["ConnectorPage"]


