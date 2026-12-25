# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

from dataclasses import dataclass

from qgis.PyQt.QtCore import QCoreApplication, QEvent, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ...core import source_rows
from ...core.served_state import watch_library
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
from .cards import is_try_shortcut
from .detail import ExampleDetail
from .home import ExamplesHome
from .own_layers import OWN_KEY, attached, fitting, project_layers, sentence
from .pictures import example_files
from .rail import LibraryRail

_GRID_PAGE, _DETAIL_PAGE, _SOURCES_PAGE, _SOURCE_PAGE, _SECTION_PAGE, _SKILLS_PAGE = 0, 1, 2, 3, 4, 5

HOME_KEY = "__examples__"
SOURCES_KEY = "__sources__"

SKILLS_KEY = "__skills__"


def _place_home(place: str) -> tuple:

    if place == SOURCES_KEY:
        return _SOURCES_PAGE, tr("Data sources")
    if place == SKILLS_KEY:
        return _SKILLS_PAGE, tr("Skills")
    return _GRID_PAGE, tr("Examples")




_SHELF_PREFIX = "__shelf__:"


@dataclass(frozen=True)
class _Visit:
    scroll: int = 0
    query: str = ""
    group: str = ""
    subset: tuple | None = None
    datasets: tuple | None = None
    selection: tuple | None = None
    reveal: bool = False


def _identity(tile) -> tuple:
    if hasattr(tile, "case"):
        return type(tile), tile.case.slug
    if hasattr(tile, "key"):
        return type(tile), tile.key
    return type(tile), tile.accessibleName()


class ExamplesDialog(QDialog):



    prompt_chosen = pyqtSignal(str, object)
    example_chosen = pyqtSignal(str)

    def __init__(self, parent=None, opened_from: str = "composer", place: str = HOME_KEY):
        super().__init__(parent)
        self.setObjectName("AIAgentExamplesDialog")
        self._place = place if place in (SOURCES_KEY, SKILLS_KEY) else HOME_KEY
        self._home_page, title = _place_home(self._place)
        self.setWindowTitle(title)
        if self._place != SKILLS_KEY:
            try:
                from ...core import telemetry
                from ...core import telemetry_events as ev

                telemetry.track(ev.LIBRARY_OPENED, {
                    "source": str(opened_from or "composer"),
                    "place": "sources" if self._place == SOURCES_KEY else "examples"})
            except Exception:  # nosec B110
                pass
        self.setModal(True)
        self.setStyleSheet(C.page_qss("AIAgentExamplesDialog"))
        with_platform_font(self)
        size_to_screen(self, "library", base=(C.px(C.DIALOG_W), C.px(C.DIALOG_H)),
                       share=(0.75, 0.85), cap=(C.px(1600), C.px(1100)),
                       minimum=(C.px(760), C.px(480)))

        self._cases = use_cases()

        self._layers = project_layers()
        self._group_rows, self._looks = self._groups_shown()
        self._focus = -1
        self._focus_tiles: list = []
        self._restore_timer = QTimer(self)
        self._restore_timer.setSingleShot(True)
        self._restore_timer.timeout.connect(self._restore_position)
        self._visit = None
        self._history: list = []
        self._crumb_actions: list = []
        self._state = (_GRID_PAGE, None)
        self._connectors = sources_by_id()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._root = root
        self._rail = self._build_rail()
        root.addWidget(self._rail)

        right = QWidget(self)
        self._right = right
        col = QVBoxLayout(right)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self._pages = QStackedWidget(right)
        self._home = ExamplesHome(self._cases, self._group_rows, right, self._layers)
        self._home.case_opened.connect(self.open_case)
        self._home.try_requested.connect(self._use_example)
        self._home.query_changed.connect(self._on_query)
        self._home.group_requested.connect(self._on_rail)
        self._home.ask_requested.connect(self._on_ask)
        self._pages.addWidget(self._home)
        self._detail = ExampleDetail(right, self._layers)
        self._detail.crumb_requested.connect(self._on_crumb)
        self._detail.prompt_chosen.connect(self._use_example)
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
        self._pages.addWidget(QWidget(right))
        self._skills = None
        for page in (self._home, self._source, self._detail):
            page._crumbs.back_requested.connect(self._back_key)
        self._source.datasets_ready.connect(self._resume_visit)
        self._source.batch_requested.connect(self._select_batch)
        col.addWidget(self._pages, 1)
        root.addWidget(right, 1)

        self._rail.set_current(self._place)
        self._painted = False
        apply_font_scale_to_tree(self)
        self._home.search_field().installEventFilter(self)
        if self._place == HOME_KEY:
            self._home.search_field().setFocus()
        else:
            self._on_rail(self._place)

        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.activated.connect(self._focus_search)
        back = QShortcut(QKeySequence(QKeySequence.StandardKey.Back), self)
        back.activated.connect(self._back_key)



        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.timeout.connect(self._on_library_changed)
        self._unwatch = watch_library(self._refresh.start)
        self.destroyed.connect(self._unwatch)

    def _groups_shown(self, cases=None) -> tuple:


        groups, looks = list(use_case_groups()), dict(use_case_group_looks())
        if any(case.listed and fitting(case, self._layers) for case in cases or self._cases):
            groups.insert(0, (OWN_KEY, tr("On your layers")))
            looks[OWN_KEY] = ("lu.layers", C.accent_of("national"))
        return groups, looks

    def _build_rail(self) -> LibraryRail:
        places = [
            (HOME_KEY, "image", tr("Examples")),
            (SOURCES_KEY, "globe", tr("Data sources")),
            (SKILLS_KEY, "lu.scroll-text", tr("Skills")),
        ]
        rail = LibraryRail(places, self._place, self, quiet=(SKILLS_KEY,))
        rail.set_groups(HOME_KEY, self._group_rows, self._looks)
        self._rail = rail
        rail.selected.connect(self._on_rail)
        self._set_shelves()
        rail.set_place(self._place)
        return rail

    def switch_place(self, place: str) -> None:

        place = place if place in (SOURCES_KEY, SKILLS_KEY) else HOME_KEY
        if place == self._place:
            return
        self._enter(place)
        self._history = []
        self._on_rail(place)

    def _enter(self, place: str) -> None:

        if place == self._place:
            return
        self._place = place
        self._home_page, title = _place_home(place)
        self.setWindowTitle(title)
        self._rail.set_place(place)

    def eventFilter(self, watched, event):  # noqa: N802




        if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Escape, Qt.Key.Key_Enter, Qt.Key.Key_Return):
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
            keys.reveal(field)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._rail.fit_width(event.size().width())

    def showEvent(self, event):  # noqa: N802


        super().showEvent(event)
        if not self._painted:
            self._painted = True
            self._home.repaint_tiles()

    def _on_query(self, query: str) -> None:
        self._drop_focus()
        if self._pages.currentIndex() == _GRID_PAGE:
            self._rail.set_current(HOME_KEY if query else (self._home.group() or HOME_KEY))

    def _remember(self) -> None:

        if self.isVisible():
            self._history.append((*self._state, self._snapshot()))

    def _go(self, page: int, payload=None) -> None:
        self._restore_timer.stop()
        self._visit = None
        self._state = (page, payload)

        self._drop_focus()
        self._pages.setCurrentIndex(page)
        if page == _GRID_PAGE:
            self._enter(HOME_KEY)
            self._home.search_field().setFocus()
        elif page in (_SOURCE_PAGE, _SOURCES_PAGE, _SECTION_PAGE):
            self._enter(SOURCES_KEY)
            if page != _SOURCE_PAGE:
                self._sources_page().focus_search()
        elif page == _SKILLS_PAGE:
            self._enter(SKILLS_KEY)
            self._focus_search()
        elif page == _DETAIL_PAGE:
            from_gallery = self._history and self._history[-1][0] == _GRID_PAGE
            self._enter(HOME_KEY if from_gallery or payload.listed else SOURCES_KEY)
        self._mark_rail()
        self._paint_trail()

    def _scroll_bar(self):
        area = getattr(self._pages.currentWidget(), "_scroll", None)
        return area.verticalScrollBar() if area is not None else None

    def _snapshot(self) -> _Visit:
        bar = self._scroll_bar()
        field = self._search_field()
        page = self._pages.currentIndex()
        selection = None
        tiles = self._tiles()
        if self.focusWidget() in tiles:
            selection = _identity(self.focusWidget())
        elif 0 <= self._focus < len(tiles) and self._focus_tiles == tiles:
            selection = _identity(tiles[self._focus])
        return _Visit(bar.value() if bar is not None else 0,
                      field.text() if field is not None else "",
                      self._home.group() if page == _GRID_PAGE else "",
                      self._home.active_filter() if page == _GRID_PAGE else None,
                      self._source.dataset_view() if page == _SOURCE_PAGE else None, selection)

    def _restore(self, page: int, payload, snap: _Visit) -> None:

        query = snap.query
        if page == _DETAIL_PAGE and payload is not None:
            self._show_case(payload)
        elif page == _SOURCE_PAGE and payload is not None:
            self._show_source(payload, snap.datasets)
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
            self._home.set_view(snap.group, snap.subset, query)
        self._go(page, payload)
        self._visit = snap
        self._resume_visit()

    def _select_batch(self, tile) -> None:
        self._drop_focus()
        self._visit = _Visit(scroll=self._scroll_bar().value(), selection=_identity(tile), reveal=True)
        self._resume_visit()

    def _resume_visit(self) -> None:
        if self._visit is not None:
            self._restore_timer.start(0)

    def _restore_position(self) -> None:

        visit = self._visit
        if visit is None:
            return
        self._scroll_bar().setValue(visit.scroll)
        if self._pages.currentWidget() is self._source and self._source.loading_datasets():
            return
        self._visit = None
        if visit.selection is not None:
            self._select_result(visit.selection, visit.reveal)

    def _name_of(self, page: int, payload, snap: _Visit) -> str:
        if page == _DETAIL_PAGE:
            return str(getattr(payload, "title", "") or "")
        if page == _SOURCE_PAGE:
            if self._is_other(str(payload)):
                from ..connectors_page import other_row

                return str(other_row()["name"])
            return str((self._connectors.get(str(payload)) or {}).get("name") or payload)
        if snap.query.strip():
            return tr("Results for \u201c{query}\u201d").format(query=snap.query.strip())
        if page == _SOURCES_PAGE:
            return tr("Data sources")
        if page == _SECTION_PAGE:
            return next((text for key, text in shelves(list(self._connectors.values()))
                         if key == payload), str(payload or ""))
        if snap.subset is not None:
            return tr("Examples")
        return self._group_label(snap.group) if snap.group else tr("Examples")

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
            [(self._name_of(_SOURCE_PAGE, source, _Visit()), ("source", source))] if source else [])

    def _paint_trail(self) -> None:

        page, payload = self._state
        if page not in (_DETAIL_PAGE, _SOURCE_PAGE, _SECTION_PAGE):
            return
        path = [*self._history, (page, payload, _Visit())]
        first = path[0]
        crumbs = self._roots(first[0], first[2].group if first[0] == _GRID_PAGE else first[1])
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
            self._go(_SOURCE_PAGE, str(target))
        else:
            self._on_rail(str(target))

    def _back_key(self) -> None:

        if self._editing_skill():
            self._skills.leave()
        elif self._can_go_back():
            self._back()

    def _can_go_back(self) -> bool:
        page = self._pages.currentIndex()
        return bool(self._history or page != self._home_page
                    or (page == _GRID_PAGE and (self._home.group() or self._home.active_filter())))

    def _on_filter_text(self, _text: str) -> None:
        if self.sender() is self._search_field():
            self._drop_focus()
            self._mark_rail()

    def _mark_rail(self) -> None:

        page, payload = self._state
        if page == _GRID_PAGE:
            self._rail.set_current(HOME_KEY if self._home.query() else (self._home.group() or HOME_KEY))
        elif page in (_SOURCES_PAGE, _SKILLS_PAGE):
            self._rail.set_current(SOURCES_KEY if page == _SOURCES_PAGE else SKILLS_KEY)
        elif page == _SECTION_PAGE:
            self._rail.set_current(SOURCES_KEY if self._section.search_field().text().strip()
                                   else _SHELF_PREFIX + str(payload or ""))
        elif page == _SOURCE_PAGE:
            self._rail.set_current(self._category_key(str(payload or "")))
        elif self._place == HOME_KEY:
            group = str(getattr(payload, "group", "") or "")
            if self._history and self._history[-1][0] == _GRID_PAGE:
                visit = self._history[-1][2]
                if visit.query or visit.subset:
                    group = ""
            self._rail.set_current(group or HOME_KEY)
        else:
            self._rail.set_current(self._category_key(self._source_of(payload)))

    def _category_key(self, source: str) -> str:
        category = str((self._connectors.get(source) or {}).get("category") or "")
        key = _SHELF_PREFIX + category
        rail_keys = self._rail.keys()
        return key if category and key in rail_keys else SOURCES_KEY

    def _on_library_changed(self) -> None:
        cases = use_cases()
        groups, looks = self._groups_shown(cases)
        groups_changed = groups != self._group_rows or looks != self._looks
        if groups_changed:
            self._group_rows, self._looks = groups, looks
            self._rail.set_groups(HOME_KEY, groups, looks)
        if groups_changed or cases != self._cases:
            self._cases = cases
            self._home.set_examples(cases, groups)
        sources = sources_by_id()
        if sources != self._connectors:
            self._connectors = sources
            self._set_shelves()
        self._paint_directory()
        if self._skills is not None:
            self._skills.refresh()
        page, payload = self._state
        if page == _SECTION_PAGE:
            self._show_section(str(payload or ""))
        elif page == _SOURCE_PAGE:
            self._restore(page, payload, self._snapshot())
        self._mark_rail()
        self._paint_trail()

    def done(self, result: int) -> None:  # noqa: N802
        self._refresh.stop()
        self._restore_timer.stop()
        self._visit = None
        self._unwatch()
        for directory in (self._directory, self._section):
            if directory is not None:
                directory.cancel_search()
        self._source.cancel_fetch()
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

        if key in (HOME_KEY, SOURCES_KEY, SKILLS_KEY) and key != self._place:
            self.switch_place(key)
            return
        self._history = []
        if key == SKILLS_KEY:
            self._to_skills()
            return
        if key == SOURCES_KEY:
            self._to_directory()
            return
        if key.startswith(_SHELF_PREFIX):
            self._enter(SOURCES_KEY)
            self._open_section(key[len(_SHELF_PREFIX):], push=False)
            return
        self._enter(HOME_KEY)
        self._home.set_view("" if key == HOME_KEY else key)
        self._drop_focus()
        self._go(_GRID_PAGE)

    def _to_skills(self) -> None:
        if self._skills is None:
            from .skills_page import SkillsPage

            self._skills = SkillsPage(self._right)

            self._skills.chat_requested.connect(lambda: self._on_source_prompt(
                QCoreApplication.translate("SettingsDialog", "Write a skill for "), {}))
            self._skills.use_requested.connect(lambda chip: self._on_source_prompt("", chip))
            field = self._skills.search_field()
            field.installEventFilter(self)
            old = self._pages.widget(_SKILLS_PAGE)
            self._pages.insertWidget(_SKILLS_PAGE, self._skills)
            self._pages.removeWidget(old)
            old.deleteLater()
            apply_font_scale_to_tree(self._skills)
            try:
                from ...core import telemetry
                from ...core import telemetry_events as ev

                telemetry.track(ev.SETTINGS_PAGE_VIEWED, {"page": "skills"})
            except Exception:  # nosec B110
                pass
        self._skills.refresh()
        self._go(_SKILLS_PAGE)

    def _editing_skill(self) -> bool:
        return self._pages.currentIndex() == _SKILLS_PAGE and self._skills.editing()

    def reject(self) -> None:

        if self._skills is None or self._skills.may_close():
            super().reject()

    def _to_directory(self) -> None:
        self._ensure_directory()
        self._paint_directory()
        self._directory.clear_search()
        self._history = []
        self._go(_SOURCES_PAGE)
        bar = self._scroll_bar()
        if bar is not None:
            bar.setValue(0)

    def _open_section(self, key: str, push: bool = True) -> None:

        if push:
            self._remember()
        self._show_section(key)
        self._section.clear_search()
        self._go(_SECTION_PAGE, key)

    def _source_of(self, case) -> str:
        return next((str(k) for k in (case.connectors or ()) if str(k) in self._connectors), "")

    def _group_label(self, key: str) -> str:
        return next((text for k, text in self._group_rows if k == key), key)

    def open_filtered_examples(self, title: str, cases: list, root: str = "") -> None:

        if not cases:
            return
        self._remember()
        self._enter(HOME_KEY)
        self._home.set_view(active_filter=(title, cases, root))
        self._go(_GRID_PAGE, payload=("filter", str(title or "")))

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
        self._remember()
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
        if self._state == (_SOURCE_PAGE, str(key)):
            return
        self._remember()
        self._show_source(str(key))
        self._go(_SOURCE_PAGE, str(key))

    @staticmethod
    def _is_other(key: str) -> bool:


        return key == source_rows.OTHER and source_rows.available()

    def _show_source(self, key: str, view: tuple | None = None) -> None:
        row = self._connectors.get(key)
        if row is None and self._is_other(key):
            from ..connectors_page import other_row

            row = other_row()
        if row is not None:
            self._source.set_connector(row, cases_of(key, self._cases), self._shelf_of(row), view)
            field = self._source.search_field(include_hidden=True)
            if field is not None:
                field.installEventFilter(self)

    def _shelf_of(self, row: dict) -> tuple | None:

        shelf = str(row.get("category") or "")
        sources = list(self._connectors.values())
        name = next((text for key, text in shelves(sources) if key == shelf), "")
        if not shelf or not name:
            return None
        return shelf, name, section_rows(sources, shelf)

    def _build_sources_page(self, slot: int) -> ConnectorsPage:
        page = ConnectorsPage(self._right)
        page._crumbs.back_requested.connect(self._back_key)
        page.connector_opened.connect(self.open_connector)
        page.results_updated.connect(self._restore_result_focus)
        page.section_opened.connect(self._open_section)
        page.crumb_requested.connect(self._on_crumb)
        page.ask_requested.connect(self._on_ask)
        page.prompt_chosen.connect(self._on_source_prompt)
        page.search_field().installEventFilter(self)
        page.search_field().textChanged.connect(self._on_filter_text)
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

    def _use_example(self, case, layer=None) -> None:






        wanted = attached(case, layer)
        attach = example_files(wanted)
        if len(attach) != len(wanted):
            self._detail.copy_failed()
            return
        text, marks = sentence(case, layer)
        extras = {key: value for key, value in (("attach", attach), ("marks", marks)) if value}
        try:
            from ...core import telemetry
            from ...core import telemetry_events as ev

            telemetry.track(ev.EXAMPLE_CHOSEN, {"slug": case.slug, "on": "layer" if layer else "sample"})
        except Exception:  # nosec B110
            pass
        self.accept()
        self.example_chosen.emit(case.slug)
        self.prompt_chosen.emit(text, extras)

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
        if page == _SOURCE_PAGE:
            return self._source.search_field()
        if page == _SKILLS_PAGE:
            return self._skills.search_field()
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

    def _restore_result_focus(self) -> None:

        if self.sender() is not self._pages.currentWidget() or not 0 <= self._focus < len(self._focus_tiles):
            return
        self._select_result(_identity(self._focus_tiles[self._focus]))

    def _select_result(self, identity: tuple, reveal: bool = True) -> None:
        self._drop_focus()
        tiles = self._tiles()
        for index, tile in enumerate(tiles):
            if _identity(tile) == identity:
                self._focus_tiles = tiles
                self._ring(index, reveal)
                return
        field = self._search_field()
        if field is not None:
            field.setFocus()

    def _ring(self, index: int, reveal: bool = True) -> None:
        if 0 <= self._focus < len(self._focus_tiles):
            self._focus_tiles[self._focus].set_focused(False)
        self._focus = index
        tile = self._focus_tiles[index]
        tile.set_focused(True)
        if reveal:
            keys.reveal(tile)
        self.setFocus(Qt.FocusReason.OtherFocusReason)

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
        field = self._search_field()
        if self._pages.currentWidget() is self._source and field is not None:
            first = self._source.first_dataset()
            if self._focus < 0 and self.focusWidget() is field:
                if first is None:
                    return True
                index = tiles.index(first)
            elif key == keys.UP and self._focus >= 0 and tiles[self._focus] is first:
                index = -1
        if index < 0:
            self._drop_focus()
            if field is not None:
                field.setFocus()
                keys.reveal(field)
        else:
            self._ring(index)
        return True

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        page = self._pages.currentIndex()
        field = self._search_field()
        if page == _DETAIL_PAGE and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._detail.try_focused_action(event.isAutoRepeat()):
                return
        if field is not None and self.focusWidget() is field:
            if page in (_GRID_PAGE, _SOURCE_PAGE) and key in (keys.DOWN, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._pages.currentWidget().flush_search()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                tiles = self._tiles()
                if tiles and field.text().strip() and not event.isAutoRepeat():
                    tiles[0].click()
                return
        tiles = self._tiles()
        ringed = 0 <= self._focus < len(tiles) and tiles == self._focus_tiles
        if page == _GRID_PAGE and ringed and is_try_shortcut(event):
            if not event.isAutoRepeat():
                tiles[self._focus].try_in_chat()
            return
        if key in keys.ARROWS and page != _DETAIL_PAGE:
            if self._arrow(key):
                return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and ringed:
            if not event.isAutoRepeat():
                tiles[self._focus].click()
            return
        text = event.text()
        if ringed and field is not None and text and text.isprintable() and not text.isspace():
            self._drop_focus()
            field.setFocus()
            keys.reveal(field)
            field.insert(text)
            return
        if key == Qt.Key.Key_Backspace:
            self._back_key()
            return
        if key == Qt.Key.Key_Escape:
            if self._editing_skill():
                self._skills.leave()
            elif field is not None and self._pages.currentWidget().clear_search():
                self._focus_search()
            elif self._can_go_back():
                self._back()
            else:
                self.reject()
            return
        super().keyPressEvent(event)
