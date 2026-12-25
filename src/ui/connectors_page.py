# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, QEvent, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..core import catalog, source_rows
from ..core.country_names import country_name
from ..core.numbers import as_int
from ..core.served_state import get_connectors
from .library import common as C
from .library.cards import has_picture
from .library.dataset_card import DatasetEntry, OneOpen, dataset_prompt
from .library.dataset_rows import CatalogRow, DatasetHit, PublisherRow, SkeletonRow, dataset_error, dataset_heading
from .library.parts import (
    EmptyState,
    LibraryPage,
    PageHeader,
    SectionHead,
    edge,
    label,
    search_pill,
    secondary_button,
    section_title,
)
from .library.pictures import watch_scroll, wear_square_mark
from .library.pressable import mouse_through
from .library.source_filters import PUBLISHER, FilterBar
from .mention_search import fold
from .shared import tr

LOCAL_KEY = "__local__"
POPULAR_KEY = "__popular__"
NATIONAL_KEY = "national"


_CATEGORY_ORDER = ("worldwide", "national", "imagery", "terrain", "nature", "people", "catalogs")


def _category_fallback(key: str) -> str:
    return {
        "worldwide": _tr("Worldwide"),
        "national": _tr("By country"),
        "imagery": _tr("Satellite & imagery"),
        "terrain": _tr("Elevation & terrain"),
        "nature": _tr("Nature & climate"),
        "people": _tr("Population & census"),
        "catalogs": _tr("Open catalogs"),
    }.get(key, key.replace("_", " ").capitalize())



_TOPIC_SYNONYMS = {
    "buildings": ("building", "buildings", "footprint", "bd topo", "overture", "batiment"),
    "satellite": ("satellite", "sentinel", "imagery", "ortho", "landsat", "aerial", "stac"),
    "elevation": ("elevation", "dem", "mnt", "lidar", "terrain", "slope", "hillshade", "bathymetry"),
    "parcels": ("parcel", "parcels", "cadastre", "cadastral", "plu", "zoning", "urbanisme", "land use"),
    "roads": ("road", "roads", "street", "transport", "highway", "network", "transit"),
    "water": ("water", "hydro", "hydrology", "hydrography", "river", "flood", "watershed", "ocean", "marine", "eau"),
    "nature": ("nature", "forest", "biodiversity", "protected", "natura", "habitat", "ecology", "park", "wetland"),
    "hazards": ("hazard", "hazards", "flood", "wildfire", "fire", "seismic", "earthquake", "landslide", "risk"),
    "population": ("population", "census", "demographics", "worldpop", "inhabitants", "people"),
}

_COLUMNS = 2
_COLUMN_MIN_W = 300
_SECTION_COUNT = 6
REGIONS = ("europe", "americas", "asia_pacific", "africa_middle_east")
OTHER_KEY = source_rows.OTHER
_SEARCH_WAIT_MS = 300
_MATCH_PREVIEW = 4


def _see_all(count: int) -> str:
    return tr("See all ({n})").format(n=C.ui_locale().toString(count))


def _tr(text: str, n: int = -1) -> str:
    return QCoreApplication.translate("ConnectorsPage", text, "", n)


def other_row() -> dict:

    count = source_rows.other_count()
    return {"id": OTHER_KEY, "name": _tr("More sources"), "glyph": "globe",
            "tagline": _tr("%n datasets from other providers", count),
            "datasets": count, "countries": ["global"]}


def sources_by_id() -> dict:



    return {str(r.get("id")): r for r in get_connectors() if r.get("id")}


def cases_of(key: str, cases) -> list:


    mine = [c for c in cases or [] if key in (getattr(c, "connectors", ()) or ())]
    return sorted(mine, key=lambda c: (getattr(c, "listed", True), not has_picture(c)))


def local_sources(sources) -> list:

    country, language = source_rows.user_place()
    if not country:
        return []
    code = str(country).upper()
    hits = []
    for row in sources or []:
        if str(row.get("category") or "") != NATIONAL_KEY:
            continue
        c_one = str(row.get("country") or "").upper()
        c_many = {str(c).upper() for c in (row.get("countries") or [])
                  if str(c) and str(c).lower() != "global"}
        if c_one == code or code in c_many:
            hits.append(row)
    return sorted(
        hits,
        key=lambda r: (0 if _popular(r) else 1, _popular(r), source_rows.relevance(r, code, language)),
    )


def shelves(sources) -> list:







    order: list = []
    labels: dict = {}
    for row in sources or []:
        key = str(row.get("category") or "")
        if key and key not in labels:
            order.append(key)
            labels[key] = str(row.get("category_label") or "").strip() or _category_fallback(key)
    served = [key for key in catalog.shelf_order() if key in labels]
    if served:
        order = served + [key for key in order if key not in served]
    else:

        order = ([key for key in _CATEGORY_ORDER if key in labels]
                 + [key for key in order if key not in _CATEGORY_ORDER])
    out = []
    if local_sources(sources):
        code, _lang = source_rows.user_place()
        out.append((LOCAL_KEY, _tr("In {country}").format(country=country_name(code))))
    if any(_popular(r) for r in sources or []):
        out.append((POPULAR_KEY, _tr("Popular")))
    return out + [(key, labels[key]) for key in order]


def _popular(row: dict) -> int:
    return as_int(row.get("popular") or 0, 0)


def _by_relevance(rows: list) -> list:
    country, language = source_rows.user_place()
    return sorted(rows, key=lambda r: source_rows.relevance(r, country, language))


def section_rows(sources, key: str) -> list:

    if key == LOCAL_KEY:
        return local_sources(sources)
    if key == POPULAR_KEY:
        return sorted((r for r in sources if _popular(r)), key=_popular)
    return _by_relevance([r for r in sources if str(r.get("category") or "") == key])


def home_sections(sources) -> list:

    shown: set = set()
    out = []
    for key, text in shelves(sources):
        rows = [r for r in section_rows(sources, key) if str(r.get("id")) not in shown]
        rows = rows[:_SECTION_COUNT]
        shown.update(str(r.get("id")) for r in rows)
        if rows:
            out.append((key, text, rows))
    return out


def _region_label(key: str, served: str) -> str:
    if served:
        return served
    return {"europe": _tr("Europe"), "americas": _tr("Americas"),
            "asia_pacific": _tr("Asia and Pacific"),
            "africa_middle_east": _tr("Africa and Middle East")}.get(key, key)


def countries_line(row: dict) -> str:

    codes = [str(c) for c in (row.get("countries") or []) if str(c) and str(c).lower() != "global"]
    code = str(row.get("country") or "")
    if not codes and code:
        codes = [code]
    names = sorted({country_name(c) for c in codes}, key=fold)
    if code and country_name(code) in names:
        names.remove(country_name(code))
        names.insert(0, country_name(code))
    return ", ".join(names) or str(row.get("coverage") or "").strip()


def country_groups(rows: list) -> list:






    has_regions = any(str(r.get("region") or "") for r in rows)
    country, _language = source_rows.user_place()
    mine = next((str(r.get("region") or "") for r in rows
                 if country and str(r.get("country") or "").upper() == country), "")
    order = ([mine] if mine else []) + [k for k in REGIONS if k != mine]
    buckets: dict = {}
    labels: dict = {}
    for row in rows:
        region = str(row.get("region") or "") if has_regions else ""
        labels.setdefault(region, _region_label(region, str(row.get("region_label") or "")))
        buckets.setdefault(region, []).append(row)
    keys = [k for k in order if k in buckets] + sorted(k for k in buckets if k not in order)
    out = []
    for region in keys:
        members = sorted(buckets[region], key=lambda r: (fold(countries_line(r)), fold(str(r.get("name") or ""))))
        out.append((labels.get(region, "") if has_regions else "", members))
    return out





_COUNTRY_SPLIT_MIN = 6
_GROUP_ORDER = ("national", "regional", "local")


def _spans_countries(row: dict) -> bool:



    named = [c for c in (row.get("countries") or []) if str(c).lower() != "global"]
    return not str(row.get("country") or "") or len(named) >= 3


def country_blocks(members: list) -> list:




    several = [r for r in members if _spans_countries(r)]
    by_country: dict = {}
    for row in members:
        code = str(row.get("country") or "").upper()
        if code and not _spans_countries(row):
            by_country.setdefault(code, []).append(row)
    by_name = lambda r: fold(str(r.get("name") or ""))  # noqa: E731
    blocks: list = []
    if several:
        blocks.append(("", [("", sorted(several, key=by_name))]))
    for code in sorted(by_country, key=lambda c: fold(country_name(c))):
        rows = by_country[code]
        kinds = {str(r.get("group") or "") for r in rows}
        if len(rows) >= _COUNTRY_SPLIT_MIN and len(kinds) >= 2:
            keys = [k for k in _GROUP_ORDER if k in kinds] + sorted(kinds - set(_GROUP_ORDER))
            groups = []
            for key in keys:
                part = sorted((r for r in rows if str(r.get("group") or "") == key), key=by_name)
                groups.append((str(part[0].get("group_label") or ""), part))
        else:
            groups = [("", sorted(rows, key=by_name))]
        blocks.append((country_name(code), groups))
    return blocks



_LICENCE_MAX = 16


def short_licence(text: str) -> str:


    text = str(text or "").strip().split(",")[0].strip()
    if not text or len(text) > _LICENCE_MAX or text.endswith(("...", "\u2026")):
        return ""
    return text


def mark_box(parent: QWidget, row: dict, box: int = C.MARK_PX, radius: int = 8) -> QLabel:




    mark = QLabel(parent)
    wear_square_mark(mark, row, C.accent_of(row.get("category")), C.px(box), C.px(radius))
    mouse_through(mark)
    return mark


def _card_meta(row: dict) -> str:

    count = as_int(row.get("datasets") or 0, 0)
    return _datasets_count(count) if count > 0 else short_licence(row.get("licence"))


class SourceCard(CatalogRow):


    def __init__(self, row: dict, parent=None, note: str | None = None, words: tuple = (),
                 hide_country: str = ""):
        tagline = str(row.get("tagline") or "").strip()
        coverage = str(row.get("coverage") or "").strip()
        meta = _card_meta(row)
        default = tagline or coverage or meta
        if hide_country and default.casefold() == hide_country.casefold():
            default = meta or default
        key = str(row.get("id") or "")
        super().__init__(str(row.get("name") or key), default if note is None else str(note),
                         row, C.accent_of(row.get("category")), parent, words=words)
        self.key = key


def _datasets_count(count: int) -> str:
    return _tr("1 dataset") if count == 1 else _tr("{n} datasets").format(n=C.ui_locale().toString(count))


def _empty(host: QWidget) -> None:
    while host.layout().count():
        widget = host.layout().takeAt(0).widget()
        if widget is not None:


            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def dataset_priority(row: dict, query: str) -> int:

    if fold(str(row.get("id") or "")) == query:
        return 0
    return 1 if fold(str(row.get("title") or "")) == query else 2


class ConnectorsPage(LibraryPage):


    connector_opened = pyqtSignal(str)
    results_updated = pyqtSignal()
    section_opened = pyqtSignal(str)
    crumb_requested = pyqtSignal(int)
    ask_requested = pyqtSignal(str)
    prompt_chosen = pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sources: list = []
        self._cases: list = []
        self._section = ""
        self._cards: list = []
        self._grids: list = []
        self._cols = _COLUMNS
        self._painted = False
        self._hits_pending = False
        self._hits_failed = False
        self._all_sources = False
        self._hits: list = []
        self._hits_reply = None
        self._search_revision = 0
        self._hits_timer = QTimer(self)
        self._hits_timer.setSingleShot(True)
        self._hits_timer.setInterval(_SEARCH_WAIT_MS)
        self._hits_timer.timeout.connect(self._ask_hits)
        self._one_open = OneOpen()

        self._found: dict = {}
        self._found_rows: list = []
        self._publishers: list = []
        self._all_publishers = False
        self._more_reply = None
        self._publishers_holder = self._entries_host = self._end = None

        body = self._body
        self._crumbs.crumb.connect(self.crumb_requested.emit)
        self._crumbs.hide()
        self._search = search_pill(self, "connectorSearch", self.tr("Search sources, datasets or a country"))
        self._search.textChanged.connect(self._on_search)
        self._filters = FilterBar(self)
        self._filters.changed.connect(self._on_search)
        self._header = PageHeader(self, self.tr("Data sources"), "", self._search, under=self._filters)
        self._top.addWidget(self._header)
        self._list = QWidget(body)
        self._list_col = QVBoxLayout(self._list)
        self._list_col.setContentsMargins(0, 0, 0, 0)
        self._list_col.setSpacing(C.px(C.SPACE_4))
        self._page.addWidget(self._list)
        self._page.addStretch(1)
        watch_scroll(self, self._scroll.verticalScrollBar())

    def set_data(self, sources, cases=(), section: str = "") -> None:


        rows = [dict(r) for r in list(sources or [])[:500]
                if isinstance(r, dict) and r.get("id")]
        cases = list(cases or [])
        section = str(section or "")
        changed = (not self._painted or rows != self._sources or cases != self._cases
                   or section != self._section)
        self._sources, self._cases, self._section = rows, cases, section
        if changed:
            self._paint()

    def section(self) -> str:
        return self._section

    def section_label(self) -> str:
        return next((text for key, text in shelves(self._sources) if key == self._section),
                    self._section)

    def set_trail(self, names: list) -> None:
        self._crumbs.set_trail(names)

    def _subtitle(self) -> str:
        if not self._section or self._query():
            return _tr("AI Agent accesses these sources automatically")
        count = len(section_rows(self._sources, self._section))
        return self.tr("1 source") if count == 1 else self.tr("%n sources", "", count)

    def _stats(self) -> str:

        rows = self._sources
        if not rows:
            return ""
        publishers, total = source_rows.totals()
        if publishers and total:
            locale = C.ui_locale()
            return self.tr("{publishers} publishers, {datasets} datasets").format(
                publishers=locale.toString(publishers), datasets=locale.toString(total))
        datasets = sum(int(r.get("datasets") or 0) for r in rows)
        locale = C.ui_locale()
        parts = [
            self.tr("1 source") if len(rows) == 1 else self.tr("%n sources", "", len(rows)),
        ]
        if datasets > 0:
            parts.append(
                self.tr("1 dataset") if datasets == 1
                else self.tr("{n} datasets").format(n=locale.toString(int(datasets)))
            )
        return " · ".join(parts)

    def cancel_search(self) -> None:
        self._search_revision += 1
        self._hits_timer.stop()
        for reply in (self._hits_reply, self._more_reply):
            source_rows.abort(reply)
        self._hits_reply = self._more_reply = None

    def _on_search(self, _text: str = "") -> None:
        self.cancel_search()
        self._hits = []
        self._hits_failed = False
        self._all_sources = False
        self._found, self._found_rows, self._publishers, self._all_publishers = {}, [], [], False
        filtered = self._filters.active()
        self._hits_pending = filtered or len(self._query()) >= 2 and source_rows.available()
        self._paint()
        if self._hits_pending and self._query():
            self._hits_timer.start()
        elif self._hits_pending:
            self._ask_hits()

    def _ask_hits(self) -> None:
        if self._filters.active():
            self._ask_filtered()
            return
        query = self._query()
        if not source_rows.available():
            self._on_hits(query, [], "unavailable", self._search_revision)
            return
        country, _language = source_rows.user_place()
        revision = self._search_revision

        def received(rows: list, error: str) -> None:
            if revision != self._search_revision:
                return


            if country and not rows and not error:
                self._hits_reply = source_rows.fetch(
                    lambda found, err: self._on_hits(query, found, err, revision), query=query)
            else:
                self._on_hits(query, rows, error, revision)

        self._hits_reply = source_rows.fetch(received, query=query, country=country)

    def _on_hits(self, query: str, rows: list, error: str, revision: int) -> None:
        if revision != self._search_revision or query != self._query():
            return
        self._hits_reply = None
        self._hits_pending = False
        self._hits_failed = bool(error)
        country, language = source_rows.user_place()
        wanted = fold(query)
        self._hits = [] if error else sorted(rows or [], key=lambda row: (
            dataset_priority(row, wanted), *source_rows.relevance(row, country, language)[:2]))
        self._paint(keep_scroll=True)
        self.results_updated.emit()

    def _ask_filtered(self) -> None:

        filters, query, revision = self._filters.values(), self._query(), self._search_revision
        after = len(self._found_rows)

        def received(doc: dict, error: str) -> None:
            if revision != self._search_revision:
                return
            self._hits_reply = None
            self._hits_pending, self._hits_failed = False, bool(error)
            fresh = []
            if not error:
                known = {str(row.get("id")) for row in self._found_rows}
                fresh = [row for row in doc["rows"] if str(row.get("id")) not in known]
                self._found_rows += fresh
                if not after:
                    self._found, self._publishers = doc, list(doc.get("publishers") or [])
                    if not query:
                        self._filters.keep_offers(filters, doc)
                elif not fresh:
                    self._found["total"] = after
                self._found["notice"] = str(doc.get("notice") or "")
            if after:
                self._entries(fresh, self._entries_host)
                self._end_of_datasets()
                self._fit()
            else:
                self._paint()
            self.results_updated.emit()

        self._hits_reply = source_rows.browse(received, filters, after, query)

    def _more_datasets(self) -> None:
        if self._hits_reply is None:
            self._ask_filtered()

    def _more_publishers(self) -> None:
        if self._more_reply is not None:
            return
        revision = self._search_revision

        def received(doc: dict, error: str) -> None:
            if revision != self._search_revision:
                return
            self._more_reply = None
            if not error:
                known = {publisher.get("name") for publisher in self._publishers}
                fresh = [p for p in doc.get("publishers") or [] if p.get("name") not in known]
                self._publishers += fresh
                if not fresh:
                    self._found["publishers_total"] = len(self._publishers)
                self._fill_publishers()

        self._more_reply = source_rows.offers(received, self._filters.values(), after=len(self._publishers))

    def _toggle_publishers(self) -> None:
        self._all_publishers = not self._all_publishers
        self._fill_publishers()

    def _query(self) -> str:
        return " ".join(self._search.text().lower().split())

    def _search_rows(self, query: str, hits: list) -> list:




        words = fold(query).split()
        best_hit: dict = {}
        for hit in hits:
            family = str(hit.get("family") or "")
            if family and family not in best_hit:
                best_hit[family] = str(hit.get("title") or "")

        def has(text) -> bool:
            text = fold(str(text or ""))
            return all(w in text for w in words)

        ranked = []
        for row in _by_relevance(self._sources):
            key = str(row.get("id") or "")
            if has(row.get("name")):
                ranked.append((0, row, None))
            elif has(row.get("tagline")):
                ranked.append((1, row, None))
            elif key in best_hit:
                ranked.append((2, row, best_hit[key]))
            elif self._matches(row, query):
                ranked.append((3, row, None))
        ranked.sort(key=lambda item: item[0])
        return [(row, note) for _rank, row, note in ranked]

    @staticmethod
    def _matches(row: dict, query: str) -> bool:
        if not query:
            return True
        hay = " ".join(str(row.get(key) or "") for key in
                       ("id", "name", "tagline", "category", "category_label", "summary", "licence",
                        "coverage", "region_label"))
        hay += " " + " ".join(str(k) for k in (row.get("kinds") or []))
        for code in [*(row.get("countries") or []), row.get("country")]:
            hay += f" {country_name(code)} {country_name(code, 'en')}" if code else ""
        hay = fold(hay)
        for word in fold(query).split():
            alts = _TOPIC_SYNONYMS.get(word)
            if alts:
                if not any(fold(alt) in hay for alt in alts):
                    return False
            elif word not in hay:
                return False
        return True

    def clear_search(self) -> bool:

        if not self._search.text():
            return self._filters.clear()
        self._search.clear()
        return True

    def search_field(self):
        return self._search

    def focus_search(self) -> None:
        self._search.setFocus()

    def cards(self) -> list:
        return list(self._cards)

    def _toggle_sources(self) -> None:
        self._all_sources = not self._all_sources
        self._paint()
        self._search.setFocus()

    def _paint(self, keep_scroll: bool = False) -> None:

        position = self._scroll.verticalScrollBar().value() if keep_scroll else 0
        self._list.setUpdatesEnabled(False)
        try:
            self._clear()
            self._painted = True
            query = self._query()
            filtered = self._filters.active()
            section = self._section and not query and not filtered
            self._crumbs.setVisible(bool(section))
            self._filters.setVisible(source_rows.browsable() and (filtered or not section))
            self._header.set_text(self.section_label() if section else self.tr("Data sources"),
                                  self._subtitle() if self._sources else "")
            self._header.set_meta("" if section else self._stats())
            hits = self._hits
            if filtered:
                self._paint_filtered()
            elif query:
                found = self._search_rows(query, hits)
                if self._hits_failed:
                    self._list_col.addWidget(dataset_error(self._list, self._on_search))
                if found:
                    holder = self._holder()
                    if len(found) > _MATCH_PREVIEW:
                        more = _see_all(len(found))
                        head = SectionHead(self.tr("Sources"), holder, more)
                        head.setObjectName("searchSources")
                        head.clicked.connect(self._toggle_sources)
                        if self._all_sources:
                            head.set_open(True, QCoreApplication.translate("ConnectorPage", "Show fewer"))
                        else:
                            found = found[:_MATCH_PREVIEW]
                        holder.layout().addWidget(head)
                    else:
                        holder.layout().addWidget(section_title(holder, self.tr("Sources")))
                    host = QWidget(holder)
                    grid = self._grid_layout(host)
                    for index, (row, note) in enumerate(found):
                        self._add_card(grid, host, row, index, note, tuple(query.split()))
                    self._grids.append((grid, [grid.itemAt(i).widget()
                                               for i in range(grid.count())]))
                    holder.layout().addWidget(host)
                if self._hits_pending:
                    self._list_col.addWidget(SkeletonRow(self._list))
                elif hits:
                    self._hit_group(hits)
                elif not found and not self._hits_failed:
                    self._no_hit(self._search.text().strip())
            elif not self._sources:
                self._empty(self.tr("The list arrives when the panel connects."))
            elif self._section == NATIONAL_KEY:
                self._paint_countries(section_rows(self._sources, NATIONAL_KEY))
            elif self._section:
                self._list_col.addWidget(self._grid(
                    section_rows(self._sources, self._section), self._list))
            else:
                for key, text, rows in home_sections(self._sources):
                    self._home_section(key, text, rows)

                if source_rows.other_count() > 0 and not source_rows.browsable():
                    holder = self._holder()
                    holder.layout().addWidget(section_title(holder, self.tr("More sources")))
                    holder.layout().addWidget(self._grid([other_row()], holder))
        finally:
            self._list.setUpdatesEnabled(True)
        self._fit()
        self._scroll.verticalScrollBar().setValue(position)

    def _paint_filtered(self) -> None:

        if self._hits_failed and not self._found_rows:
            self._list_col.addWidget(dataset_error(self._list, self._on_search))
            return
        if not self._found:
            for _ in range(4):
                self._list_col.addWidget(SkeletonRow(self._list))
            return
        if self._publishers and not self._query() and not self._filters.values()[PUBLISHER]:
            self._publishers_holder = self._holder()
            self._fill_publishers(fit=False)
        if not self._found_rows and not self._found["notice"]:
            self._no_hit(self._search.text().strip())
            return
        holder = self._holder()
        holder.layout().addWidget(section_title(holder, _datasets_count(as_int(self._found.get("total"), 0))))
        self._entries_host = QWidget(holder)
        holder.layout().addWidget(self._entries_host)
        self._entries(self._found_rows, self._entries_host)
        self._end = QWidget(holder)
        QVBoxLayout(self._end).setContentsMargins(0, 0, 0, 0)
        holder.layout().addWidget(self._end)
        self._end_of_datasets()

    def _end_of_datasets(self) -> None:

        _empty(self._end)
        if self._found["notice"]:
            self._end.layout().addWidget(
                edge(label(self._end, self._found["notice"], C.BODY_PX, C.T.text_2, wrap=True)))
        elif self._hits_failed:
            self._end.layout().addWidget(dataset_error(self._end, self._more_datasets))
        elif len(self._found_rows) < as_int(self._found.get("total"), 0):
            self._show_more(self._end, self._more_datasets)
        self._end.setVisible(self._end.layout().count() > 0)

    def _fill_publishers(self, fit: bool = True) -> None:

        holder = self._publishers_holder
        _empty(holder)
        self._grids = []
        self._cards = [card for card in self._cards if not isinstance(card, PublisherRow)]
        total = as_int(self._found.get("publishers_total"), len(self._publishers))
        shown = self._publishers
        if total > _MATCH_PREVIEW:
            head = SectionHead(self.tr("Publishers"), holder, _see_all(total))
            head.clicked.connect(self._toggle_publishers)
            if self._all_publishers:
                head.set_open(True, QCoreApplication.translate("ConnectorPage", "Show fewer"))
            else:
                shown = shown[:_MATCH_PREVIEW]
            holder.layout().addWidget(head)
        else:
            holder.layout().addWidget(section_title(holder, self.tr("Publishers")))
        host = QWidget(holder)
        grid = self._grid_layout(host)
        rows = [PublisherRow(p, _datasets_count(as_int(p.get("n"), 0)), host) for p in shown]
        for index, row in enumerate(rows):
            row.clicked.connect(lambda _c=False, name=row.key[1]: self._filter_publisher(name))
            grid.addWidget(row, index // self._cols, index % self._cols)
        self._cards = rows + self._cards
        self._grids.append((grid, rows))
        holder.layout().addWidget(host)
        if self._all_publishers and len(shown) < total:
            self._show_more(holder, self._more_publishers)
        if fit:
            self._fit()
            self.results_updated.emit()

    def _filter_publisher(self, name: str) -> None:
        self._filters.set(PUBLISHER, name)

    def _show_more(self, holder: QWidget, action) -> None:
        line = QWidget(holder)
        row = QHBoxLayout(line)
        row.setContentsMargins(C.px(C.EDGE), C.px(4), C.px(C.EDGE), 0)
        button = secondary_button(line, self.tr("Show more"))
        button.clicked.connect(lambda _c=False: action())
        row.addWidget(button)
        row.addStretch(1)
        holder.layout().addWidget(line)

    def _entries(self, rows: list, host: QWidget) -> QWidget:

        by_id = {str(r.get("id")): r for r in self._sources}
        column = host.layout()
        if column is None:
            column = QVBoxLayout(host)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(C.px(C.LIST_GAP))
        for row in rows:
            family = by_id.get(str(row.get("family") or "")) or {}
            hit = DatasetHit(row, family, C.accent_of(family.get("category")), host)
            entry = DatasetEntry(row, hit, C.px(C.EDGE + C.MARK_PX + 12), self._one_open, host)
            entry.used.connect(lambda r, f=family: self._on_dataset_used(r, f))
            column.addWidget(entry)
            self._cards.append(hit)
        return host

    def _holder(self) -> QWidget:
        holder = QWidget(self._list)
        col = QVBoxLayout(holder)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(C.px(C.SPACE_1))
        self._list_col.addWidget(holder)
        return holder

    def _home_section(self, key: str, text: str, rows: list) -> None:

        holder = self._holder()
        total = len(section_rows(self._sources, key))
        if total > len(rows) or key == NATIONAL_KEY:
            more = _see_all(total) if total > len(rows) else ""
            head = SectionHead(text, holder, more=more)
            head.setObjectName("sourcesSection")
            head.clicked.connect(lambda _c=False, k=key: self.section_opened.emit(k))
            holder.layout().addWidget(head)
        else:
            holder.layout().addWidget(section_title(holder, text))
        hide_country = country_name(source_rows.user_place()[0], "en") if key == LOCAL_KEY else ""
        holder.layout().addWidget(self._grid(rows, holder, hide_country=hide_country))

    def _paint_countries(self, rows: list) -> None:



        for region, members in country_groups(rows):
            holder = self._holder()
            if region:
                holder.layout().addWidget(section_title(holder, region))
            for country, groups in country_blocks(members):
                if country:
                    holder.layout().addWidget(edge(label(holder, country, C.NAME_PX, C.T.text, C.MEDIUM)))
                for text, group_rows in groups:
                    if text:
                        holder.layout().addWidget(edge(label(holder, text, C.BODY_PX, C.T.text_2, C.MEDIUM)))
                    host = QWidget(holder)
                    grid = self._grid_layout(host)
                    for index, row in enumerate(group_rows):
                        self._add_card(grid, host, row, index, None if country else countries_line(row))
                    self._grids.append((grid, [grid.itemAt(i).widget() for i in range(grid.count())]))
                    holder.layout().addWidget(host)

    def _add_card(self, grid, host, row: dict, index: int, note=None, words: tuple = (),
                  hide_country: str = "") -> None:
        key = str(row.get("id") or "")
        card = SourceCard(row, host, note, words, hide_country=hide_country)
        card.clicked.connect(lambda _c=False, k=key: self.connector_opened.emit(k))
        grid.addWidget(card, index // self._cols, index % self._cols)
        self._cards.append(card)

    def _empty(self, text: str) -> None:
        empty = QLabel(text, self._list)
        empty.setObjectName("libEmpty")
        empty.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text_2) + "padding: 40px 16px;")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        self._list_col.addWidget(empty)

    def _no_hit(self, query: str) -> None:
        actions = [(self.tr("Clear search"), self._clear_and_focus)]
        if self.receivers(self.ask_requested) > 0:
            actions.append((self.tr("Try in chat"), lambda q=query: self.ask_requested.emit(q)))
        self._list_col.addWidget(EmptyState(
            self._list, query, self.tr("No source matches. AI Agent may still find the data."), actions))

    def _clear_and_focus(self) -> None:
        self.clear_search()
        self._search.setFocus()

    def _hit_group(self, hits: list) -> None:

        holder = self._holder()
        head, _title = dataset_heading(holder, self.tr("Datasets"))
        holder.layout().addWidget(head)
        holder.layout().addWidget(self._entries(hits, QWidget(holder)))

    def _on_dataset_used(self, row: dict, family: dict) -> None:
        chip = ({"kind": "source", "label": str(family.get("name") or family["id"]),
                 "value": str(family["id"]), "glyph": str(family.get("glyph") or "globe")} if family else {})
        self.prompt_chosen.emit(dataset_prompt(row), chip)

    @staticmethod
    def _grid_layout(host: QWidget) -> QGridLayout:
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(C.px(C.TILE_GAP))
        grid.setVerticalSpacing(C.px(C.LIST_GAP))
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return grid

    def _grid(self, rows: list, parent: QWidget, hide_country: str = "") -> QWidget:
        host = QWidget(parent)
        grid = self._grid_layout(host)
        for index, row in enumerate(rows):
            self._add_card(grid, host, row, index, hide_country=hide_country)
        self._grids.append((grid, [grid.itemAt(i).widget() for i in range(grid.count())]))
        return host

    def _clear(self) -> None:
        self._one_open = OneOpen()
        self._cards = []
        self._grids = []
        _empty(self._list)

    def _fit(self) -> None:
        width = self._fit_column(bool(self._section))
        edge_px = C.px(C.EDGE)
        gap = C.px(C.TILE_GAP)
        inner = width + 2 * edge_px
        cols = _COLUMNS if (inner - gap) // _COLUMNS >= C.px(_COLUMN_MIN_W) else 1
        if cols != self._cols:
            self._cols = cols
            for grid, widgets in self._grids:
                for widget in widgets:
                    grid.removeWidget(widget)
                for index, widget in enumerate(widgets):
                    grid.addWidget(widget, index // cols, index % cols, Qt.AlignmentFlag.AlignTop)
        card_w = max(1, (inner - (cols - 1) * gap) // cols)
        for card in self._cards:
            card.set_card_width(inner if isinstance(card, DatasetHit) else card_w)

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._fit()
        return super().eventFilter(obj, event)
