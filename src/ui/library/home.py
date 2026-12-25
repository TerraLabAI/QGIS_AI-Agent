# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QGridLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..shared import tr
from ..use_cases import match_cases
from . import common as C
from . import keys
from .cards import ExampleTile
from .own_layers import OWN_KEY, fitting
from .parts import (
    EmptyState,
    LibraryPage,
    PageHeader,
    SectionHead,
    search_pill,
    section_title,
)
from .pictures import watch_scroll



_SEARCH_DEBOUNCE_MS = 120



_SHELF_TILES = 6
_MAX_COLUMNS = 3
_MIN_TILE = 224


class Gallery(QWidget):


    def __init__(self, cases: list, opener, parent, title: str = "", see_all=None, own=None, total: int = 0):


        super().__init__(parent)
        self._tiles: list = []
        self._shelf = see_all is not None
        self._columns = 0
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(C.px(C.SPACE_2))
        total = max(total, len(cases))
        if see_all and total > _MAX_COLUMNS:
            head = SectionHead(title, self, tr("See all ({n})").format(n=C.ui_locale().toString(total)))
            head.clicked.connect(see_all)
            col.addWidget(head)
        elif title:
            col.addWidget(section_title(self, title))
        self._grid = QGridLayout()
        self._grid.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        self._grid.setHorizontalSpacing(C.px(C.TILE_GAP))
        self._grid.setVerticalSpacing(C.px(12))
        self._grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        col.addLayout(self._grid)
        for case in cases[:_SHELF_TILES] if see_all else cases:
            tile = ExampleTile(case, self, own=(own or {}).get(case.slug))
            tile.clicked.connect(lambda _c=False, c=case: opener(c))
            self._tiles.append(tile)

    @property
    def tiles(self) -> list:

        return self._tiles[:self._shown()]

    def _shown(self) -> int:
        if not self._shelf:
            return len(self._tiles)
        columns = max(1, self._columns)
        shown = min(len(self._tiles), max(4, 2 * columns))
        return shown if shown < columns else shown - shown % columns

    def set_width(self, width: int) -> None:
        gap = C.px(C.TILE_GAP)
        columns = max(1, min(_MAX_COLUMNS, (width + gap) // (C.px(_MIN_TILE) + gap)))
        tile_w = max(1, (width - (columns - 1) * gap) // columns)
        if columns != self._columns:
            while self._grid.count():
                self._grid.takeAt(0)
            self._columns = columns
            for index, tile in enumerate(self._tiles):
                shown = index < self._shown()
                if shown:
                    self._grid.addWidget(tile, index // columns, index % columns)
                tile.setVisible(shown)
        for tile in self.tiles:
            tile.set_tile_width(tile_w)


class ExamplesHome(LibraryPage):


    case_opened = pyqtSignal(object)
    try_requested = pyqtSignal(object, object)
    query_changed = pyqtSignal(str)
    ask_requested = pyqtSignal(str)
    group_requested = pyqtSignal(str)

    def __init__(self, cases: list, groups: list, parent=None, layers=()):
        super().__init__(parent)
        self._cases = list(cases)
        self._layers = list(layers)
        self._groups = list(groups)
        self._group = ""
        self._filter: tuple | None = None
        self._galleries: list[Gallery] = []

        self._crumbs.crumb.connect(lambda _i: self.group_requested.emit(""))
        self._crumbs.hide()
        self._search = search_pill(self, "librarySearch", tr("Search examples"))
        self._header = PageHeader(self, tr("Examples"), "", self._search)
        self._top.addWidget(self._header)
        self._content = QWidget(self._body)
        self._content_col = QVBoxLayout(self._content)
        self._content_col.setContentsMargins(0, 0, 0, 0)
        self._content_col.setSpacing(C.px(C.SPACE_3))
        self._page.addWidget(self._content)
        self._page.addStretch(1)
        watch_scroll(self, self._scroll.verticalScrollBar())

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(_SEARCH_DEBOUNCE_MS)
        self._debounce.timeout.connect(self.repaint_tiles)
        self._search.textChanged.connect(self._debounce.start)
        self._built_width = 0

    def search_field(self):
        return self._search

    def query(self) -> str:
        return self._search.text().strip()

    def group(self) -> str:
        return self._group

    def active_filter(self) -> tuple | None:
        return self._filter

    def set_examples(self, cases: list, groups: list) -> None:
        self._cases, self._groups = cases, groups
        self.set_view(self._group, self._filter, self._search.text())

    def set_view(self, group: str = "", active_filter: tuple | None = None, query: str = "") -> None:

        self._group = group if group and self._cases_of(group) else ""
        self._filter = None
        if active_filter is not None:
            title, subset, root = active_filter
            by_slug = {case.slug: case for case in self._cases}
            current = [by_slug[c.slug] for c in subset if c.slug in by_slug]
            if current:
                self._filter = (title, current, root)
        if self._search.text() != query:
            blocked = self._search.blockSignals(True)
            self._search.setText(query)
            self._search.blockSignals(blocked)
        self._debounce.stop()
        self.repaint_tiles()

    def flush_search(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
            self.repaint_tiles()

    def clear_search(self) -> bool:
        if not self._search.text():
            return False
        self._search.clear()
        self.flush_search()
        return True

    def tiles(self) -> list:
        return [tile for gallery in self._galleries for tile in gallery.tiles]

    def reveal(self, tile) -> None:
        keys.reveal(tile)

    def _cases_of(self, key: str) -> list:
        if key == OWN_KEY:
            return sorted((c for c in self._cases if c.listed and fitting(c, self._layers)),
                          key=lambda c: c.layer.rank)
        return [c for c in self._cases if c.group == key and c.listed]

    def _own(self, cases: list) -> dict:
        return {c.slug: fitting(c, self._layers)[0] for c in cases}

    def _label_of(self, key: str) -> str:
        return next((text for k, text in self._groups if k == key), key)

    def repaint_tiles(self) -> None:
        self._clear()
        query = self.query()
        self._crumbs.setVisible(bool(self._group or self._filter) and not query)
        if self._group and not query:
            self._crumbs.set_trail([tr("Examples"), self._label_of(self._group)])
        elif self._filter is not None and not query:
            f_title, _f_cases, f_root = self._filter
            self._crumbs.set_trail([f_root or tr("Examples"), f_title])
        self.query_changed.emit(query)
        if query:
            hits = match_cases(self._cases, query)
            self._header.set_text(tr("Examples"), self._home_line())
            if hits:
                title = tr("1 result") if len(hits) == 1 else tr("%n results", "", len(hits))
                self._grid(title, hits)
            else:
                self._content_col.addWidget(self._no_hit(query))
        elif self._filter is not None:
            f_title, f_cases, _f_root = self._filter
            count = tr("1 example") if len(f_cases) == 1 else tr("%n examples", "", len(f_cases))
            self._header.set_text(f_title, count)
            self._grid("", f_cases)
        elif self._group:
            cases = self._cases_of(self._group)
            count = tr("1 example") if len(cases) == 1 else tr("%n examples", "", len(cases))
            self._header.set_text(self._label_of(self._group), count)
            self._grid("", cases, own=self._own(cases) if self._group == OWN_KEY else None)
        else:
            self._header.set_text(tr("Examples"), self._home_line())
            above: set = set()
            for key, text in self._groups:
                cases = self._cases_of(key)
                if not cases:
                    continue
                own = self._own(cases) if key == OWN_KEY else None

                rest = [c for c in cases if c.slug not in above] or cases
                self._grid(text, rest, lambda k=key: self.group_requested.emit(k), own, len(cases))
                if own is not None:
                    above = {c.slug for c in cases[:_SHELF_TILES]}
            if not self._galleries:
                empty = QLabel(tr("No examples match"), self._content)
                empty.setObjectName("libEmpty")
                empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self._content_col.addWidget(empty)
        self._built_width = 0
        self._fit()
        self._scroll.verticalScrollBar().setValue(0)

    def _no_hit(self, query: str) -> QWidget:
        actions = [(tr("Clear search"), self._clear_and_focus)]
        first = next((key for key, _ in self._groups if key != OWN_KEY and self._cases_of(key)), "")
        if first:
            actions.append((tr("Browse {group}").format(group=self._label_of(first)),
                            lambda k=first: self.group_requested.emit(k)))
        actions.append((tr("Try in chat"), lambda q=query: self.ask_requested.emit(q)))
        return EmptyState(self._content, query,
                          tr("No example matches. The AI agent may still do it."), actions)

    def _clear_and_focus(self) -> None:
        self.clear_search()
        self._search.setFocus()

    def _home_line(self) -> str:
        return tr("Pick one: its sentence goes into your chat.")

    def _grid(self, title: str, cases: list, see_all=None, own=None, total: int = 0) -> None:
        gallery = Gallery(cases, self.case_opened.emit, self._content, title, see_all, own, total)
        for tile in gallery.findChildren(ExampleTile):
            tile.try_requested.connect(self.try_requested.emit)
        self._content_col.addWidget(gallery)
        self._galleries.append(gallery)

    def _clear(self) -> None:
        self._galleries = []
        while self._content_col.count():
            item = self._content_col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _fit(self) -> None:
        width = self._fit_column(bool(self._group or self._filter))
        if width != self._built_width:
            self._built_width = width
            for gallery in self._galleries:
                gallery.set_width(width)

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self._scroll.viewport():
            self._fit()
        return super().eventFilter(watched, event)
