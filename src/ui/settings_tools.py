# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import os

from qgis.PyQt.QtCore import QCoreApplication, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QTransform
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import catalog
from . import tokens
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import has_glyph, pixmap_for
from .library.pressable import Pressable, labels_through
from .mention_search import fold
from .settings_pages import INPUT_QSS, PRIMARY_BTN_QSS, Page, SettingGroup, SkeletonRow
from .style import (
    BTN_SMALL_PX,
    DARK_UI,
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    FONT_TITLE,
    HIT_PX,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    WEIGHT_MEDIUM,
    WEIGHT_TITLE,
    keyboard_ring,
)
from .trace_tools import tag_tile
from .widgets import ElidedLabel, placeholder_ink

T = tokens.DARK if DARK_UI else tokens.LIGHT
_TAGS = tokens.TAGS_DARK if DARK_UI else tokens.TAGS_LIGHT
_INK, _INK2, _INK3, _LINE = T["text_primary"], T["text_secondary"], T["text_tertiary"], T["border_default"]
_MARK_PX, _PLUGIN_PX = 36, 36

_THEMES = {"terrain": "lu.mountain", "imagery": "lu.satellite", "networks": "lu.route",
           "analysis": "lu.chart-scatter", "data": "lu.file-down"}


def _theme_title(key: str) -> str:
    return {
        "terrain": QCoreApplication.translate("ToolsPage", "Terrain and hydrology"),
        "imagery": QCoreApplication.translate("ToolsPage", "Imagery and land cover"),
        "networks": QCoreApplication.translate("ToolsPage", "Networks and movement"),
        "analysis": QCoreApplication.translate("ToolsPage", "Spatial analysis"),
        "data": QCoreApplication.translate("ToolsPage", "Data and export"),
    }.get(key, key)


def _qgis_major() -> str:
    from qgis.core import Qgis

    return str(Qgis.QGIS_VERSION_INT // 10000)


def _open_in_manager(row: dict) -> None:

    from .cross_plugin_discovery import open_plugin_manager_later

    folder = str(row.get("folder") or "")
    served = str(row.get("url") or "")
    url = served if served.startswith("https://plugins.qgis.org/") else f"https://plugins.qgis.org/plugins/{folder}/"

    open_plugin_manager_later(folder or str(row.get("name") or ""), url)


def _label(text: str, qss: str, parent: QWidget, wrap: bool = False) -> QLabel:


    if wrap:
        label = QLabel(text, parent)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setMinimumWidth(1)
    else:
        label = ElidedLabel(text, parent)
    label.setStyleSheet(qss + " background: transparent;")
    return label


def _qgis_logo() -> str:
    from qgis.core import QgsApplication

    return os.path.join(QgsApplication.iconsPath(), "qgis-icon-512x512.png")


def _mark(parent: QWidget, side: int, glyph: str = "", tone: str = "", logo: str = "") -> QLabel:

    from .logo_tile import logo_pixmap

    chip = logo_pixmap(logo, side, parent.devicePixelRatioF()) if logo else None
    if chip is None:
        return tag_tile(parent, side, glyph if has_glyph(glyph) else "lu.puzzle", tone)
    mark = QLabel(parent)
    mark.setFixedSize(side, side)
    mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
    mark.setPixmap(chip)
    mark.setStyleSheet("background: transparent;")
    return mark


def _hairline(parent: QWidget, inset: int) -> QFrame:

    line = QFrame(parent)
    line.setObjectName("toolsHairline")
    line.setFixedHeight(1)
    line.setStyleSheet(f"QFrame#toolsHairline {{ background: {_LINE}; border: none; margin-left: {inset}px;"
                       f" margin-right: 12px; }}")
    return line


def _row_body(host: QWidget, mark: QWidget, title: str, line: str, chevron: bool,
              badge: str = "") -> None:
    row = QHBoxLayout(host)
    row.setContentsMargins(10, 10, 12, 10)
    row.setSpacing(12)
    row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
    words = QVBoxLayout()
    words.setContentsMargins(0, 0, 0, 0)
    words.setSpacing(2)
    words.addWidget(_label(title, f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK};", host))
    if line:
        words.addWidget(_label(line, f"font-size: {FONT_HINT}px; color: {_INK2};", host, wrap=True))
    row.addLayout(words, 1)
    if badge:
        pill = QLabel(badge, host)
        pill.setStyleSheet(scale_qss_font_px(
            f"QLabel {{ background: {T['accent_tint']}; color: {T['accent_text']}; border: none;"
            f" border-radius: 6px; padding: 2px 8px; font-size: {FONT_HINT}px;"
            f" font-weight: {WEIGHT_MEDIUM}; }}"))
        row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
    if chevron:
        arrow = QLabel(host)
        arrow.setPixmap(pixmap_for(arrow, "lu.chevron-right", 14, QColor(_INK3)))
        arrow.setStyleSheet("background: transparent;")
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)


class _Row(Pressable):


    def __init__(self, title: str, line: str, parent: QWidget, mark: QWidget, badge: str = ""):
        super().__init__(parent, radius=8)
        self.setAccessibleName(title)
        self.setAccessibleDescription(line)
        mark.setParent(self)
        _row_body(self, mark, title, line, chevron=True, badge=badge)
        labels_through(self)


def _starter_prompts(family_id: str) -> list:

    tr = lambda text: QCoreApplication.translate("ToolsPage", text)  # noqa: E731
    return {
        "images": [
            tr("Show how this area would look with a new urban park and trees"),
            tr("Retouch this aerial view to remove clouds and sharpen roads"),
        ],
        "objects": [
            tr("Detect all buildings visible in my current map view"),
            tr("Find solar panels across the visible area"),
        ],
    }.get(str(family_id or ""), [])


def _output_summary(family_id: str) -> str:
    tr = lambda text: QCoreApplication.translate("ToolsPage", text)  # noqa: E731
    return {
        "images": tr("Georeferenced raster (undoable)"),
        "objects": tr("Vector layer (undoable)"),
        "qgis": tr("QGIS layers and styles (undoable)"),
    }.get(str(family_id or ""), tr("Runs inside your QGIS project"))


class ToolsPage(Page):


    example_opened = pyqtSignal(object)
    examples_requested = pyqtSignal(str, list)
    prompt_chosen = pyqtSignal(str, object)

    def __init__(self, parent=None, dress=None):
        super().__init__(QCoreApplication.translate("ToolsPage", "Tools"),
                         QCoreApplication.translate("ToolsPage", "What AI Agent can use in QGIS."), parent)
        self._dress = None
        self._open = ""
        self._drawn: list = []
        self._plugins: list | None = None
        self._offered: list | None = None
        self._search = QLineEdit(self)
        self._search.setPlaceholderText(self.tr("Search tools"))
        self._search.setAccessibleName(self.tr("Search tools"))
        self._search.setClearButtonEnabled(True)
        self._search.setStyleSheet(INPUT_QSS)
        placeholder_ink(self._search)
        self._search.textChanged.connect(lambda _t: self.paint())
        self.add(self._search)
        self.paint()
        self._dress = dress

    def refresh(self) -> None:

        self._plugins = None
        self._offered = None
        self.paint()

    def open_family(self, key: str) -> None:
        self._open = key
        self.paint()

    def paint(self) -> None:

        self._drawn = [{"id": "", "name": "", "line": "", "about": "", "glyph": "", "mark": "", "tone": "",
                        **row, "includes": [p for p in row.get("includes") or [] if isinstance(p, dict)],
                        "examples": list(row.get("examples") or [])}
                       for row in catalog.capabilities() if isinstance(row, dict)]
        self._clear()
        family = next((row for row in self._drawn if row["id"] == self._open), None)
        self._search.setVisible(family is None)
        self.title_label.setVisible(family is None)
        self.title_label.setText(self.tr("Tools"))
        if family is not None:
            self._paint_family(family)
        else:
            self._paint_home()
        if self._dress is not None:
            self._dress()



    def _plugin_rows(self) -> list:
        if self._plugins is None:
            from ..core.qgis_plugins import drivable_plugins

            self._plugins = sorted(drivable_plugins(), key=lambda r: fold(str(r.get("name") or "")))
        return self._plugins

    def _offered_rows(self) -> list:

        if self._offered is None:
            from ..core.qgis_plugins import installed_plugins, plugin_logo
            from ..core.served_state import get_hidden_plugins, get_qgis_plugins

            here = set(installed_plugins() or {}) | set(get_hidden_plugins() or ())
            major = _qgis_major()
            self._offered = sorted(
                ({**r, "icon": plugin_logo(str(r.get("folder") or ""))} for r in get_qgis_plugins()
                 if r.get("theme") in _THEMES and major in (r.get("proven") or ())
                 and not here & {str(f) for f in [r.get("folder"), *(r.get("folders") or ())] if f}),
                key=lambda r: fold(str(r.get("name") or "")))
        return self._offered

    def _paint_home(self) -> None:
        words = fold(self._search.text()).split()

        def hit(*texts) -> bool:
            blob = fold(" ".join(str(t or "") for t in texts))
            return all(w in blob for w in words)

        built = [row for row in self._drawn
                 if hit(row["name"], row["line"], row["about"], *(i.get("name") for i in row["includes"]))]
        plugins = [row for row in self._plugin_rows()
                   if hit(row.get("name"), row.get("summary"), row.get("description"))]
        if not self._drawn and not words:
            group = SettingGroup(self._body)
            group.add_row(SkeletonRow(group, spoken=self.tr("Loading what AI Agent can do...")))
            self._put(group)
        elif built:
            self._title(self.tr("Built in"))
            self._put(self._card([self._built_row(row) for row in built], _MARK_PX))
        if plugins:
            self._title(self.tr("Your QGIS plugins"))
            self._put(self._card([self._plugin_row(row) for row in plugins], _PLUGIN_PX))
        offered = [row for row in self._offered_rows()
                   if hit(row.get("name"), row.get("does"), row.get("summary"), _theme_title(row.get("theme")))]
        if offered:
            self._title(self.tr("More plugins AI Agent can use"))
            self._put(self._card([self._offered_row(row) for row in offered], _PLUGIN_PX))
        if words and not built and not plugins and not offered:
            self._put(_label(self.tr("No tool matches this search."),
                             f"font-size: {FONT_BODY}px; color: {_INK2};", self._body, wrap=True))

    def _built_row(self, row: dict) -> QWidget:
        mark = _mark(self._body, _MARK_PX, row["glyph"], row["tone"], _qgis_logo() if row["mark"] == "qgis" else "")
        item = _Row(row["name"], row["line"], self._body, mark, badge=self.tr("Ready"))
        item.clicked.connect(lambda _c=False, key=row["id"]: self.open_family(key))
        return item

    def _plugin_row(self, row: dict) -> QWidget:


        line = str(row.get("does") or row.get("summary") or row.get("description") or "").strip().split("\n")[0]
        name = str(row.get("name") or row.get("folder") or "")
        item = self._credited(row, line, self.tr("Open {} in the QGIS Plugin Manager").format(name))
        out = QLabel(item)
        out.setPixmap(pixmap_for(out, "lu.chevron-right", 14, QColor(_INK3)))
        out.setStyleSheet("background: transparent;")
        item.layout().addWidget(out, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(item)
        return item

    def _offered_row(self, row: dict) -> QWidget:

        name = str(row.get("name") or row.get("folder") or "")
        item = self._credited(row, str(row.get("does") or row.get("summary") or ""),
                              self.tr("Install {} from the QGIS Plugin Manager").format(name))
        item.setAccessibleName(self.tr("Install {}").format(name))
        install = QLabel(self.tr("Install"), item)
        install.setAlignment(Qt.AlignmentFlag.AlignCenter)
        install.setFixedHeight(scale_px_length(BTN_SMALL_PX))
        install.setStyleSheet(scale_qss_font_px(
            f"QLabel {{ background: {T['surface_raised']}; color: {_INK};"
            f" border: 1px solid {T['border_strong']}; border-radius: {RADIUS_CONTROL}px;"
            f" padding: 0 {SPACE_CARD + SPACE_TIGHT}px; font-size: {FONT_BODY}px;"
            f" font-weight: {WEIGHT_MEDIUM}; }}"))
        item.layout().addWidget(install, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(item)
        return item

    def _credited(self, row: dict, line: str, tip: str) -> Pressable:


        folder = str(row.get("folder") or "")
        name = str(row.get("name") or folder)
        item = Pressable(self._body, radius=8)
        item.setAccessibleName(name)
        item.setAccessibleDescription(line)
        item.setToolTip(tip)
        box = QHBoxLayout(item)
        box.setContentsMargins(10, 10, 12, 10)
        box.setSpacing(12)
        box.addWidget(_mark(item, _PLUGIN_PX, _THEMES.get(str(row.get("theme") or ""), ""), "neutral",
                            str(row.get("icon") or "")),
                      0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        words.addWidget(_label(name, f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK};", item))
        if line:
            words.addWidget(_label(line, f"font-size: {FONT_HINT}px; color: {_INK2};", item, wrap=True))
        box.addLayout(words, 1)
        item.clicked.connect(lambda _c=False, r=row: _open_in_manager(r))
        return item

    def _card(self, rows: list, mark_px: int) -> SettingGroup:
        group = SettingGroup(self._body)
        group.setProperty("shellOwn", True)
        self._card_look(group)
        col = group.layout()
        for index, item in enumerate(rows):
            if index:
                col.addWidget(_hairline(group, 10 + mark_px + 12))
            item.setParent(group)
            col.addWidget(item)
        return group



    def _paint_family(self, family: dict) -> None:

        crumb = Pressable(self._body, radius=6)
        crumb.setMinimumHeight(scale_px_length(HIT_PX))
        crumb.setAccessibleName(self.tr("Back to Tools"))
        line = QHBoxLayout(crumb)
        line.setContentsMargins(4, 2, 8, 2)
        line.setSpacing(4)
        arrow = QLabel(crumb)
        arrow.setPixmap(pixmap_for(arrow, "lu.chevron-right", 13, QColor(_INK2)).transformed(QTransform().rotate(180)))
        arrow.setStyleSheet("background: transparent;")
        line.addWidget(arrow)
        line.addWidget(_label(self.tr("Tools"), f"font-size: {FONT_BODY}px; color: {_INK2};", crumb))
        labels_through(crumb)
        crumb.clicked.connect(lambda _c=False: self.open_family(""))
        holder = QWidget(self._body)
        hold = QHBoxLayout(holder)
        hold.setContentsMargins(0, 0, 0, 0)
        hold.addWidget(crumb)
        hold.addStretch(1)
        self._put(holder)

        from .use_cases import use_cases

        by_id = {case.slug: case for case in use_cases()}
        cases = [by_id[key] for key in family["examples"] if key in by_id]
        starters = _starter_prompts(family["id"])
        default_prompt = (cases[0].prompt if cases else (starters[0] if starters else ""))


        hero = SettingGroup(self._body)
        hero.setProperty("shellOwn", True)
        self._card_look(hero)
        hero.layout().setContentsMargins(0, 0, 0, 0)
        hero.layout().setSpacing(0)

        top_wrap = QWidget(hero)
        top = QHBoxLayout(top_wrap)
        top.setContentsMargins(16, 16, 16, 14)
        top.setSpacing(14)
        top.addWidget(
            _mark(top_wrap, 52, family["glyph"], family["tone"],
                  _qgis_logo() if family["mark"] == "qgis" else ""),
            0, Qt.AlignmentFlag.AlignTop,
        )
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(4)
        title_line = QHBoxLayout()
        title_line.setContentsMargins(0, 0, 0, 0)
        title_line.setSpacing(8)
        title_lbl = _label(
            family["name"],
            f"font-size: {FONT_TITLE}px; font-weight: {WEIGHT_TITLE}; color: {_INK};",
            top_wrap,
        )
        title_line.addWidget(title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        badge = QLabel(self.tr("Built in"), top_wrap)
        badge.setStyleSheet(scale_qss_font_px(
            f"QLabel {{ background: {T['accent_tint']}; color: {T['accent_text']}; border: none;"
            f" border-radius: 6px; padding: 2px 8px; font-size: {FONT_HINT}px;"
            f" font-weight: {WEIGHT_MEDIUM}; }}"))
        title_line.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        title_line.addStretch(1)
        words.addLayout(title_line)
        if family["line"]:
            words.addWidget(_label(family["line"], f"font-size: {FONT_BODY}px; color: {_INK2};", top_wrap, wrap=True))
        top.addLayout(words, 1)

        tool_chip = ({"kind": "tool", "label": family["name"], "value": family["id"],
                      "glyph": family.get("glyph") or "lu.sparkles",
                      "tone": family.get("tone") or ""}
                     if family["id"] != "qgis" and family.get("tools") else {})
        try_btn = QPushButton(self.tr("Try in chat"), top_wrap)
        try_btn.setStyleSheet(PRIMARY_BTN_QSS)
        try_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        try_btn.setAutoDefault(False)
        keyboard_ring(try_btn)
        try_btn.clicked.connect(lambda _c=False, p=default_prompt, c=tool_chip: self.prompt_chosen.emit(p, dict(c)))
        top.addWidget(try_btn, 0, Qt.AlignmentFlag.AlignTop)
        hero.layout().addWidget(top_wrap)

        if family["about"]:
            hero.layout().addWidget(_hairline(hero, 16))
            about_wrap = QWidget(hero)
            about_lay = QVBoxLayout(about_wrap)
            about_lay.setContentsMargins(16, 12, 16, 14)
            about_lay.setSpacing(0)
            about_lay.addWidget(_label(
                family["about"],
                f"font-size: {FONT_BODY}px; color: {_INK2};",
                about_wrap, wrap=True,
            ))
            hero.layout().addWidget(about_wrap)
        self._put(hero)

        if family["includes"]:
            self._title(self.tr("Includes"))
            group = SettingGroup(self._body)
            group.setProperty("shellOwn", True)
            self._card_look(group)
            group.layout().setContentsMargins(14, 12, 14, 12)
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(10)
            for index, part in enumerate(family["includes"]):
                cell = QWidget(group)
                c = QHBoxLayout(cell)
                c.setContentsMargins(0, 0, 0, 0)
                c.setSpacing(10)
                tile = QLabel(cell)
                tile.setFixedSize(scale_px_length(28), scale_px_length(28))
                tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
                tile.setStyleSheet(f"background: {T['surface_field']}; border-radius: 7px;")
                tile.setPixmap(pixmap_for(
                    tile, part.get("glyph") if has_glyph(part.get("glyph") or "") else "lu.dot",
                    15, QColor(_INK2),
                ))
                c.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
                c.addWidget(_label(str(part.get("name") or ""), f"font-size: {FONT_BODY}px; color: {_INK};", cell), 1)
                grid.addWidget(cell, index // 2, index % 2)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            group.layout().addLayout(grid)
            self._put(group)


        self._title(self.tr("How it works"))
        facts = SettingGroup(self._body)
        facts.setProperty("shellOwn", True)
        self._card_look(facts)
        facts.layout().setContentsMargins(0, 0, 0, 0)
        facts.layout().setSpacing(0)
        trigger_line = (self.tr("Just ask in chat, or type @{name}").format(name=family["name"])
                        if tool_chip else self.tr("Just ask in chat"))
        fact_rows = [
            (self.tr("Setup"), self.tr("Included, ready to use")),
            (self.tr("How to trigger"), trigger_line),
            (self.tr("Output"), _output_summary(family["id"])),
        ]
        for idx, (k_txt, v_txt) in enumerate(fact_rows):
            if idx:
                facts.layout().addWidget(_hairline(facts, 16))
            frow = QWidget(facts)
            flay = QHBoxLayout(frow)
            flay.setContentsMargins(16, 11, 16, 11)
            flay.setSpacing(SPACE_OUTER)
            flay.addWidget(_label(k_txt, f"font-size: {FONT_BODY}px; color: {_INK2};", frow), 0)
            flay.addStretch(1)
            v_lbl = _label(v_txt, f"font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK};",
                           frow, wrap=True)
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            flay.addWidget(v_lbl, 2)
            facts.layout().addWidget(frow)
        self._put(facts)

        if starters and not cases:
            self._title(self.tr("Try asking"))
            prompt_rows = []
            for text in starters:
                prow = Pressable(self._body, radius=8)
                prow.setAccessibleName(text)
                prow.setToolTip(self.tr("Puts this prompt in the chat box, ready to run."))
                pl = QHBoxLayout(prow)
                pl.setContentsMargins(14, 11, 12, 11)
                pl.setSpacing(10)
                ico = QLabel(prow)
                ico.setPixmap(pixmap_for(ico, "lu.message-circle", 15, QColor(_INK2)))
                ico.setStyleSheet("background: transparent;")
                pl.addWidget(ico, 0, Qt.AlignmentFlag.AlignVCenter)
                pl.addWidget(_label(text, f"font-size: {FONT_BODY}px; color: {_INK};", prow, wrap=True), 1)
                chev = QLabel(prow)
                chev.setPixmap(pixmap_for(chev, "lu.chevron-right", 14, QColor(_INK3)))
                chev.setStyleSheet("background: transparent;")
                pl.addWidget(chev, 0, Qt.AlignmentFlag.AlignVCenter)
                labels_through(prow)
                prow.clicked.connect(lambda _c=False, p=text, c=tool_chip: self.prompt_chosen.emit(p, dict(c)))
                prompt_rows.append(prow)
            self._put(self._card(prompt_rows, 15))

        if not cases:
            return


        count_line = (self.tr("1 example in Library") if len(cases) == 1
                      else self.tr("%n examples in Library", "", len(cases)))
        link = _Row(
            self.tr("See examples with {name}").format(name=family["name"]),
            count_line,
            self._body,
            tag_tile(self._body, _PLUGIN_PX, "lu.image", family["tone"] or "neutral"),
        )
        link.clicked.connect(lambda _c=False, n=family["name"], cs=cases: self.examples_requested.emit(n, cs))
        self._put(self._card([link], _PLUGIN_PX))



    @staticmethod
    def _card_look(group: SettingGroup) -> None:
        group.setStyleSheet(f"QFrame#settingsGroup {{ background: {T['surface_raised']}; border: 1px solid {_LINE};"
                            " border-radius: 12px; }")
        group.layout().setContentsMargins(4, 4, 4, 4)
        from . import settings_final

        settings_final.lift(group)

    def _title(self, text: str) -> None:
        title = self.add_group_title(text)
        self._extra.append(title)

    def _put(self, widget: QWidget) -> None:
        self.add(widget)
        self._extra.append(widget)

    def _clear(self) -> None:
        for widget in getattr(self, "_extra", []):
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._extra = []
