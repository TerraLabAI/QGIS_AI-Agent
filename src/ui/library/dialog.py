# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















































from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ...core import source_rows
from ...core.served_state import watch_connectors
from ..connector_page import ConnectorPage
from ..connectors_page import (
    LOCAL_KEY,
    POPULAR_KEY,
    ConnectorsPage,
    cases_of,
    section_rows,
    shelves,
    sources_by_id,
)
from ..font_scale import apply_font_scale_to_tree
from ..shared import QShortcut, size_to_screen, tr
from ..style import with_platform_font
from ..use_cases import use_case_group_looks, use_case_groups, use_cases
from . import common as C
from . import keys
from .detail import ExampleDetail
from .home import ExamplesHome
from .pictures import example_files
from .rail import LibraryRail

_GRID_PAGE, _DETAIL_PAGE, _SOURCES_PAGE, _SOURCE_PAGE, _SECTION_PAGE = 0, 1, 2, 3, 4

HOME_KEY = "__examples__"
SOURCES_KEY = "__sources__"


_SHELF_PREFIX = "__shelf__:"

class ExamplesDialog(QDialog):



    prompt_chosen = pyqtSignal(str, object)
    example_chosen = pyqtSignal(str)

    def __init__(self, parent=None, opened_from: str = "composer", place: str = HOME_KEY):
        super().__init__(parent)
        self.setObjectName("AIAgentExamplesDialog")

        self._place = SOURCES_KEY if place == SOURCES_KEY else HOME_KEY
        self._home_page = _SOURCES_PAGE if self._place == SOURCES_KEY else _GRID_PAGE
        self.setWindowTitle(tr("Data sources") if self._place == SOURCES_KEY else tr("Examples"))
        try:
            from ...core import telemetry
            from ...core import telemetry_events as ev

            telemetry.track(ev.LIBRARY_OPENED, {"source": str(opened_from or "composer")})
        except Exception:  # nosec B110
            pass
        self.setModal(True)
        self.setStyleSheet(C.page_qss("AIAgentExamplesDialog"))
        with_platform_font(self)
        size_to_screen(self, "library", base=(C.px(C.DIALOG_W), C.px(C.DIALOG_H)),
                       share=(0.75, 0.85), cap=(C.px(1600), C.px(1100)),
                       minimum=(C.px(760), C.px(480)))

        self._cases = list(use_cases())
        self._group_rows = list(use_case_groups())
        self._groups = [key for key, _ in self._group_rows]
        self._looks = use_case_group_looks()
        self._focus = -1
        self._focus_tiles: list = []


        self._history: list = []
        self._crumb_actions: list = []
        self._state = (_GRID_PAGE, None)
        self._connectors = sources_by_id()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._root = root
        self._rail = self._build_rail()
        self._unwatch = watch_connectors(self._on_sources_changed)
        root.addWidget(self._rail)

        right = QWidget(self)
        self._right = right
        col = QVBoxLayout(right)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self._pages = QStackedWidget(right)
        self._home = ExamplesHome(self._cases, self._group_rows, right, self._looks)
        self._home.case_opened.connect(self.open_case)
        self._home.query_changed.connect(self._on_query)
        self._home.group_requested.connect(self._on_rail)
        self._home.ask_requested.connect(self._on_ask)
        self._pages.addWidget(self._home)
        self._detail = ExampleDetail(right)
        self._detail.crumb_requested.connect(self._on_crumb)
        self._detail.prompt_chosen.connect(self._on_prompt)
        self._detail.connector_requested.connect(self.open_connector)
        self._pages.addWidget(self._detail)


        self._directory: ConnectorsPage | None = None
        self._section: ConnectorsPage | None = None
        self._source = ConnectorPage(right)
        self._source.crumb_requested.connect(self._on_crumb)
        self._source.prompt_chosen.connect(self._on_source_prompt)
        self._source.example_opened.connect(self.open_case)
        self._source.examples_requested.connect(self.open_source_examples)
        self._source.connector_opened.connect(self.open_connector)
        self._source.section_opened.connect(self._open_section)
        self._pages.addWidget(QWidget(right))
        self._pages.addWidget(self._source)
        self._pages.addWidget(QWidget(right))
        col.addWidget(self._pages, 1)
        root.addWidget(right, 1)

        self._rail.set_current(self._place)
        self._painted = False
        apply_font_scale_to_tree(self)
        self._home.search_field().installEventFilter(self)
        if self._place == SOURCES_KEY:
            self.open_sources()
        else:
            self._home.search_field().setFocus()

        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.activated.connect(self._focus_search)
        back = QShortcut(QKeySequence(QKeySequence.StandardKey.Back), self)
        back.activated.connect(self._back_key)

    def _build_rail(self) -> LibraryRail:

        places = [
            (HOME_KEY, "image", tr("Examples")),
            (SOURCES_KEY, "globe", tr("Data")),
        ]
        active = places[1] if self._place == SOURCES_KEY else places[0]
        initial = self._group_rows if self._place == HOME_KEY else []
        rail = LibraryRail(active, initial, self, self._looks if initial else {}, places=places)
        if self._place == SOURCES_KEY:
            rail.set_groups(HOME_KEY, self._group_rows, self._looks)
        rail.selected.connect(self._on_rail)
        self._rail = rail
        self._set_shelves()
        rail.set_place(self._place)
        return rail

    def switch_place(self, place: str) -> None:

        place = SOURCES_KEY if place == SOURCES_KEY else HOME_KEY
        if place == self._place:
            return
        self._place = place
        self._home_page = _SOURCES_PAGE if place == SOURCES_KEY else _GRID_PAGE
        self.setWindowTitle(tr("Data sources") if place == SOURCES_KEY else tr("Examples"))
        self._rail.set_place(place)
        self._history = []
        self._on_rail(place)

    def eventFilter(self, watched, event):  # noqa: N802




        if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Escape):
            self.keyPressEvent(event)
            return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):  # noqa: N802


        if event.button() == Qt.MouseButton.BackButton:
            self._back_key()
            event.accept()
            return
        super().mousePressEvent(event)

    def _focus_search(self) -> None:
        field = self._search_field()
        if field is not None:
            self._drop_focus()
            field.setFocus()
            field.selectAll()

    def showEvent(self, event):  # noqa: N802


        super().showEvent(event)
        if not self._painted:
            self._painted = True
            self._home.repaint_tiles()

    def _on_query(self, query: str) -> None:
        self._drop_focus()
        if self._pages.currentIndex() == _GRID_PAGE:
            self._rail.set_current("" if query else (self._home.group() or HOME_KEY))

    def _go(self, page: int, payload=None, push: bool = True) -> None:

        if push and self._state != (page, payload):
            self._history.append((*self._state, self._snapshot()))
        self._state = (page, payload)

        self._drop_focus()
        self._pages.setCurrentIndex(page)
        if page == _GRID_PAGE:
            self._home.search_field().setFocus()
        self._mark_rail()
        self._paint_trail()

    def _scroll_bar(self):
        area = getattr(self._pages.currentWidget(), "_scroll", None)
        return area.verticalScrollBar() if area is not None else None

    def _snapshot(self) -> tuple:

        bar = self._scroll_bar()
        field = self._search_field()
        page = self._pages.currentIndex()
        return (bar.value() if bar is not None else 0,
                field.text() if field is not None else "",
                self._home.group() if page == _GRID_PAGE else "",
                self._home.active_filter() if page == _GRID_PAGE else None)

    def _restore(self, page: int, payload, snap: tuple) -> None:

        scroll, query, group = snap[:3]
        active_filter = snap[3] if len(snap) > 3 else None
        if page == _DETAIL_PAGE and payload is not None:
            self._show_case(payload)
        elif page == _SOURCE_PAGE and payload is not None:
            self._show_source(payload)
        elif page == _SOURCES_PAGE:
            self._ensure_directory()
            self._paint_directory()
            if self._directory.search_field().text() != query:
                self._directory.search_field().setText(query)
        elif page == _SECTION_PAGE:
            self._show_section(str(payload or ""))
            if self._section.search_field().text() != query:
                self._section.search_field().setText(query)
        elif page == _GRID_PAGE:
            field = self._home.search_field()
            if active_filter is not None:
                self._home.set_filter(*active_filter)
            else:
                self._home.set_group(group)
            if query:
                field.blockSignals(True)
                field.setText(query)
                field.blockSignals(False)
                self._home.repaint_tiles()
        self._go(page, payload, push=False)
        bar = self._scroll_bar()
        if bar is not None:
            from ...core.qt_compat import qt_deleted



            QTimer.singleShot(0, lambda b=bar, s=scroll: None if qt_deleted(b) else b.setValue(min(s, b.maximum())))

    def _name_of(self, page: int, payload, snap: tuple) -> str:
        if page == _DETAIL_PAGE:
            return str(getattr(payload, "title", "") or "")
        if page == _SOURCE_PAGE:
            if self._is_other(str(payload)):
                from ..connectors_page import other_row

                return str(other_row()["name"])
            return str((self._connectors.get(str(payload)) or {}).get("name") or payload)
        if page == _SOURCES_PAGE:
            return tr("Data sources")
        if page == _SECTION_PAGE:
            return next((text for key, text in shelves(list(self._connectors.values()))
                         if key == payload), str(payload or ""))
        if snap and len(snap) > 3 and snap[3] is not None:
            return str(snap[3][0] or tr("Examples"))
        if snap and snap[1].strip():
            return tr("Results for \u201c{query}\u201d").format(query=snap[1].strip())
        return self._group_label(snap[2]) if (snap and snap[2]) else tr("Examples")

    def _roots(self, page: int, payload) -> list:



        if page in (_SOURCE_PAGE, _SECTION_PAGE):
            return [(tr("Data sources"), ("rail", SOURCES_KEY))]
        if page == _GRID_PAGE and payload:
            return [(tr("Examples"), ("rail", HOME_KEY))]
        if page != _DETAIL_PAGE or payload is None:
            return []
        if getattr(payload, "listed", True):
            group = str(getattr(payload, "group", "") or "")
            return [(tr("Examples"), ("rail", HOME_KEY))] + (
                [(self._group_label(group), ("rail", group))] if group else [])
        source = self._source_of(payload)
        return [(tr("Data sources"), ("rail", SOURCES_KEY))] + (
            [(self._name_of(_SOURCE_PAGE, source, ()), ("source", source))] if source else [])

    def _paint_trail(self) -> None:

        page, payload = self._state
        if page not in (_DETAIL_PAGE, _SOURCE_PAGE, _SECTION_PAGE):
            return
        path = [*self._history, (page, payload, ("", "", ""))]
        first = path[0]
        crumbs = self._roots(first[0], first[2][2] if first[0] == _GRID_PAGE else first[1])
        crumbs += [(self._name_of(*entry), ("back", index)) for index, entry in enumerate(path)]
        self._crumb_actions = [action for _name, action in crumbs]
        names = [name for name, _action in crumbs]
        {_DETAIL_PAGE: self._detail, _SOURCE_PAGE: self._source,
         _SECTION_PAGE: self._section}[page].set_trail(names)

    def _on_crumb(self, index: int) -> None:


        if not 0 <= index < len(self._crumb_actions):
            return
        kind, target = self._crumb_actions[index]
        if kind == "back":
            if target >= len(self._history):
                return
            del self._history[target + 1:]
            self._restore(*self._history.pop())
        elif kind == "source":
            self._history = []
            self._show_source(str(target))
            self._go(_SOURCE_PAGE, str(target), push=False)
        else:
            self._on_rail(str(target))

    def _back_key(self) -> None:

        if self._history or self._pages.currentIndex() != self._home_page:
            self._back()

    def _mark_rail(self) -> None:


        page, payload = self._state
        if page == _GRID_PAGE:
            self._rail.set_current("" if self._home.query() else (self._home.group() or HOME_KEY))
        elif page == _SOURCES_PAGE:
            self._rail.set_current(SOURCES_KEY)
        elif page == _SECTION_PAGE:
            self._rail.set_current(_SHELF_PREFIX + str(payload or ""))
        elif page == _SOURCE_PAGE:
            self._rail.set_current(self._category_key(str(payload or "")))
        elif getattr(payload, "listed", True):
            self._rail.set_current(str(getattr(payload, "group", "") or HOME_KEY))
        else:
            self._rail.set_current(self._category_key(self._source_of(payload)))

    def _category_key(self, source: str) -> str:
        category = str((self._connectors.get(source) or {}).get("category") or "")
        key = _SHELF_PREFIX + category
        rail_keys = self._rail.keys()
        return key if category and key in rail_keys else SOURCES_KEY

    def _on_sources_changed(self) -> None:


        self._connectors = sources_by_id()
        self._set_shelves()
        if self._directory is not None:
            self._paint_directory()
        if self._section is not None and self._state[0] == _SECTION_PAGE:
            self._show_section(str(self._state[1] or ""))
        self._mark_rail()

    def done(self, result: int) -> None:  # noqa: N802
        self._unwatch()
        super().done(result)

    def _back(self) -> None:



        if self._history:
            self._restore(*self._history.pop())
        elif len(self._crumb_actions) > 1 and self._pages.currentIndex() in (
                _DETAIL_PAGE, _SOURCE_PAGE, _SECTION_PAGE):
            self._on_crumb(len(self._crumb_actions) - 2)
        else:
            self._on_rail(self._place)

    def _set_shelves(self) -> None:

        rows = list(self._connectors.values())
        groups, looks = [], {}
        for key, text in shelves(rows):
            rail_key = _SHELF_PREFIX + key
            groups.append((rail_key, text))
            if key == LOCAL_KEY:
                glyph, accent = "pin", C.accent_of("national")
            elif key == POPULAR_KEY:
                glyph, accent = "trending", C.accent_of(key)
            else:
                glyph, accent = C.category_glyph(key), C.accent_of(key)
            looks[rail_key] = (glyph, accent)
        self._rail.set_groups(SOURCES_KEY, groups, looks)

    def _on_rail(self, key: str) -> None:

        if key in (HOME_KEY, SOURCES_KEY) and key != self._place:
            self.switch_place(key)
            return
        self._history = []
        if key == SOURCES_KEY:
            self._to_directory()
            self._directory.focus_search()
            return
        if key.startswith(_SHELF_PREFIX):
            if self._place != SOURCES_KEY:
                self._place = SOURCES_KEY
                self._home_page = _SOURCES_PAGE
                self.setWindowTitle(tr("Data sources"))
                self._rail.set_place(SOURCES_KEY)
            self._open_section(key[len(_SHELF_PREFIX):], push=False)
            return
        if self._place != HOME_KEY:
            self._place = HOME_KEY
            self._home_page = _GRID_PAGE
            self.setWindowTitle(tr("Examples"))
            self._rail.set_place(HOME_KEY)
        self._home.set_group("" if key == HOME_KEY else key)
        self._drop_focus()
        self._go(_GRID_PAGE, push=False)

    def _to_directory(self) -> None:
        self._ensure_directory()
        self._paint_directory()
        self._directory.clear_search()
        self._history = []
        self._go(_SOURCES_PAGE, push=False)
        bar = self._scroll_bar()
        if bar is not None:
            bar.setValue(0)

    def _open_section(self, key: str, push: bool = True) -> None:

        self._show_section(key)
        self._section.clear_search()
        self._go(_SECTION_PAGE, key, push=push)
        self._section.focus_search()

    def _source_of(self, case) -> str:
        return next((str(k) for k in (case.connectors or ()) if str(k) in self._connectors), "")

    def _group_label(self, key: str) -> str:
        return next((text for k, text in self._group_rows if k == key), key)

    def open_filtered_examples(self, title: str, cases: list, root: str = "") -> None:

        if not cases:
            return
        self._place = HOME_KEY
        self._home_page = _GRID_PAGE
        self.setWindowTitle(tr("Examples"))
        self._rail.set_place(HOME_KEY)
        self._home.set_filter(title, cases, root=root)
        self._go(_GRID_PAGE, payload=("filter", str(title or "")), push=self.isVisible())

    def open_source_examples(self, source_id: str) -> None:

        source = self._connectors.get(str(source_id)) or {}
        name = str(source.get("name") or source_id)
        mine = [c for c in cases_of(str(source_id), self._cases)
                if str((list(getattr(c, "connectors", ()) or []) or [""])[0]) == str(source_id)]
        if not mine:
            return
        self.open_filtered_examples(name, mine, root=tr("Examples"))

    def open_sources(self) -> None:


        self._on_rail(SOURCES_KEY)

    def open_case(self, case) -> None:
        where = self._tile_place()
        self._show_case(case)
        self._go(_DETAIL_PAGE, case)
        try:
            from ...core import telemetry
            from ...core import telemetry_events as ev

            telemetry.track(ev.EXAMPLE_VIEWED, {"slug": str(case.slug or ""), "from": where})
        except Exception:  # nosec B110
            pass

    def _tile_place(self) -> str:

        page = self._pages.currentIndex()
        if page in (_SOURCE_PAGE, _SOURCES_PAGE, _SECTION_PAGE):
            return "source"
        if self._home.query():
            return "search"
        return "group" if self._home.group() else "home"

    def _show_case(self, case) -> None:
        if not case.listed:
            source = self._connectors.get(self._source_of(case)) or {}
            self._detail.set_case(case, str(source.get("name") or ""), root=tr("Data sources"))
            return
        self._detail.set_case(case, self._group_label(str(getattr(case, "group", ""))))

    def open_connector(self, key: str) -> None:





        if str(key) not in self._connectors and not self._is_other(str(key)):
            return
        self._show_source(str(key))

        self._go(_SOURCE_PAGE, str(key), push=self.isVisible())

    @staticmethod
    def _is_other(key: str) -> bool:


        return key == source_rows.OTHER and source_rows.available()

    def _show_source(self, key: str) -> None:
        row = self._connectors.get(key)
        if row is None and self._is_other(key):
            from ..connectors_page import other_row

            row = other_row()
        if row is not None:
            self._source.set_connector(row, cases_of(key, self._cases), self._shelf_of(row))

    def _shelf_of(self, row: dict) -> tuple | None:

        shelf = str(row.get("category") or "")
        sources = list(self._connectors.values())
        name = next((text for key, text in shelves(sources) if key == shelf), "")
        if not shelf or not name:
            return None
        return shelf, name, section_rows(sources, shelf)

    def _build_sources_page(self, slot: int) -> ConnectorsPage:
        page = ConnectorsPage(self._right)
        page.connector_opened.connect(self.open_connector)
        page.section_opened.connect(self._open_section)
        page.crumb_requested.connect(self._on_crumb)
        page.ask_requested.connect(self._on_ask)
        page.prompt_chosen.connect(self._on_source_prompt)
        page.search_field().installEventFilter(self)
        old = self._pages.widget(slot)
        self._pages.insertWidget(slot, page)
        self._pages.removeWidget(old)
        old.deleteLater()
        apply_font_scale_to_tree(page)
        return page

    def _ensure_directory(self) -> None:
        if self._directory is None:
            self._directory = self._build_sources_page(_SOURCES_PAGE)

    def _paint_directory(self) -> None:
        if self._directory is not None:
            self._directory.set_data(list(self._connectors.values()), self._cases)

    def _show_section(self, key: str) -> None:
        if self._section is None:
            self._section = self._build_sources_page(_SECTION_PAGE)
        self._section.set_data(list(self._connectors.values()), self._cases, section=key or POPULAR_KEY)

    def _on_prompt(self, text: str) -> None:






        case = self._detail.case
        attach = example_files(case) if case is not None else []
        self.accept()
        if case is not None:
            self.example_chosen.emit(case.slug)
        self.prompt_chosen.emit(str(text), {"attach": attach} if attach else {})

    def _on_ask(self, query: str) -> None:


        self.accept()
        self.prompt_chosen.emit(str(query or ""), {})

    def _on_source_prompt(self, text: str, chip) -> None:

        self.accept()
        self.prompt_chosen.emit(str(text or ""), dict(chip) if isinstance(chip, dict) else {})

    def _tiles(self) -> list:

        page = self._pages.currentIndex()
        if page == _GRID_PAGE:
            return self._home.tiles()
        if page in (_SOURCES_PAGE, _SECTION_PAGE) and self._sources_page() is not None:
            return self._sources_page().cards()
        if page == _SOURCE_PAGE:
            return self._source.tiles()
        return []

    def _search_field(self):
        page = self._pages.currentIndex()
        if page == _GRID_PAGE:
            return self._home.search_field()
        if page in (_SOURCES_PAGE, _SECTION_PAGE) and self._sources_page() is not None:
            return self._sources_page().search_field()
        return None

    def _sources_page(self) -> ConnectorsPage | None:

        return self._section if self._pages.currentIndex() == _SECTION_PAGE else self._directory

    def _drop_focus(self) -> None:
        for tile in self._focus_tiles:
            try:
                tile.set_focused(False)
            except RuntimeError:
                pass
        self._focus, self._focus_tiles = -1, []

    def _arrow(self, key) -> bool:

        tiles = self._tiles()
        if not tiles:
            return False
        if tiles != self._focus_tiles:
            self._drop_focus()
            self._focus_tiles = list(tiles)
        if self._focus < 0 and key != keys.DOWN and key != keys.RIGHT:
            return key == keys.UP
        index = keys.step(tiles, self._focus, key)
        if index < 0:
            self._drop_focus()
            field = self._search_field()
            if field is not None:
                field.setFocus()
            return True
        if 0 <= self._focus < len(tiles):
            tiles[self._focus].set_focused(False)
        self._focus = index
        tiles[index].set_focused(True)
        keys.reveal(tiles[index])


        self.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        page = self._pages.currentIndex()
        tiles = self._tiles()
        ringed = 0 <= self._focus < len(tiles) and tiles == self._focus_tiles
        if key in keys.ARROWS and page != _DETAIL_PAGE:
            if self._arrow(key):
                return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and ringed:
            tiles[self._focus].click()
            return
        text = event.text()
        field = self._search_field()
        if ringed and field is not None and text and text.isprintable() and not text.isspace():
            self._drop_focus()
            field.setFocus()
            field.insert(text)
            return
        if page != _GRID_PAGE:
            if key == Qt.Key.Key_Backspace:
                self._back_key()
                return
            if key == Qt.Key.Key_Escape:
                if page in (_SOURCES_PAGE, _SECTION_PAGE) and self._sources_page() is not None \
                        and self._sources_page().clear_search():
                    return
                if page == _SOURCES_PAGE and not self._history:
                    if self._place == SOURCES_KEY:
                        self.reject()
                    else:
                        self._on_rail(HOME_KEY)
                else:
                    self._back()
                return
            super().keyPressEvent(event)
            return
        if key == Qt.Key.Key_Backspace and self._history:
            self._back_key()
            return
        if key == Qt.Key.Key_Escape:
            if self._home.clear_search():
                return
            self.reject()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if tiles and self._home.query():
                self.open_case(tiles[0].case)
            return
        super().keyPressEvent(event)
