# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import sys as _sys
from dataclasses import dataclass

from qgis.PyQt.QtCore import QT_VERSION_STR as _QT_VERSION

from ...core.host_platform import IS_WINDOWS
from ...core.served_state import get_connectors
from ..font_scale import scale_px_length, scale_qss_font_px
from ..style import DARK

_QT5 = str(_QT_VERSION).startswith("5.")
_MAC = _sys.platform == "darwin"


@dataclass(frozen=True)
class Palette:
    bg: str
    rail: str
    text: str
    text_2: str
    hover: str
    selected: str
    press: str
    border: str
    tile: str
    shimmer: str
    bubble: str
    primary: str
    on_primary: str
    primary_hover: str
    shade: float
    mark_bg: str = "#fcfcfc"
    hairline: str = "#e5e5e5"
    panel: str = "#f7f7f7"


LIGHT = Palette(
    bg="#ffffff", rail="#f5f6f8", text="#0d0d0d", text_2="#5d5d5d",
    hover="#f3f3f3", selected="#ececec", press="#e3e3e3", border="#e5e5e5",
    tile="#f3f3f3", shimmer="#fafafa", bubble="#f4f5f7",
    primary="#0d0d0d", on_primary="#ffffff", primary_hover="#2f2f2f", shade=0.08,
)
DARK_PALETTE = Palette(
    bg="#1c1d1f", rail="#17181a", text="#f2f3f4", text_2="#b0b4ba",
    hover="#292b2e", selected="#34363a", press="#3d4045", border="#35373b",
    tile="#27292c", shimmer="#313338", bubble="#27292c",
    primary="#ffffff", on_primary="#0d0d0d", primary_hover="#dcdcdc", shade=0.16,

    mark_bg="#f4f4f4", hairline="#35373b", panel="#242629",
)




CATEGORY_GLYPHS = {
    "worldwide": "globe",
    "imagery": "satellite",
    "terrain": "terrain",
    "nature": "points",
    "people": "person",
    "national": "pin",
    "catalogs": "book",
}


def category_glyph(category: str) -> str:
    return CATEGORY_GLYPHS.get(str(category or ""), "layers")






LINE_GLYPHS = {
    "home": "lu.house", "image": "lu.image", "globe": "lu.globe", "search": "lu.search",
    "trending": "lu.trending-up", "sparkles": "lu.trending-up", "layers": "lu.layers",
    "chart": "lu.chart-column", "satellite": "lu.satellite", "terrain": "lu.mountain",
    "measure": "lu.ruler", "layout": "lu.printer", "points": "lu.leaf", "person": "lu.user",
    "pin": "lu.map-pin", "book": "lu.book-open", "external": "lu.external-link",
    "chevron_right": "lu.chevron-right", "chevron_down": "lu.chevron-down",
    "chevron_up": "lu.chevron-up",
    "copy": "lu.copy", "check": "lu.check", "expand": "lu.maximize-2", "close": "lu.x",
}


def line_glyph(name: str) -> str:

    return LINE_GLYPHS.get(str(name or ""), str(name or ""))


def palette(dark: bool | None = None) -> Palette:
    return DARK_PALETTE if (DARK if dark is None else dark) else LIGHT




T = palette()

SPACE_1, SPACE_2, SPACE_3, SPACE_4, SPACE_5 = 8, 16, 24, 32, 40


EDGE = 8
TITLE_PX, SECTION_PX, NAME_PX, BODY_PX = 26, 18, 15, 14
READ_PX, CAPTION_PX, SMALL_PX = NAME_PX, NAME_PX, BODY_PX
LINE_HEIGHT, MEASURE_W = 150, 680
TOP_BAR_H = 48
LIST_GAP = 4
ROW_HEIGHT = 64
MARK_PX = 36


MEDIUM = 600 if IS_WINDOWS else 500


def weight_css(weight: int) -> str:








    weight = int(weight)
    if weight == 400:
        return ""
    if not _QT5:
        return f" font-weight: {weight};"
    qt = {500: 57, 600: 63, 700: 75}.get(weight, max(1, weight // 8))
    family = ' font-family: "Helvetica Neue", "Segoe UI";' if _MAC and weight == 500 else ""
    return f"{family} font-weight: {qt * 8};"
RADIUS_TILE, RADIUS_HERO, RADIUS_ROW = 12, 16, 10

DIALOG_W, DIALOG_H = 1080, 720
RAIL_W = 222


COLUMN_W = 880
TILE_MIN_W = 200
TILE_GAP = 20

TILE_TEXT_H = 104


def px(value: int) -> int:
    return scale_px_length(int(value))


def qss(text: str) -> str:

    return scale_qss_font_px(text)


def text_qss(size: int = BODY_PX, colour: str = "", weight: int = 400) -> str:
    colour = colour or T.text
    bold = weight_css(weight)
    return qss(f"font-size: {size}px; color: {colour};{bold} background: transparent;")


def scroll_qss() -> str:
    return (
        "QScrollArea { background: transparent; border: none; }"
        "QScrollArea > QWidget > QWidget { background: transparent; }"
        "QScrollBar:vertical { background: transparent; border: none; width: 10px; margin: 0; }"
        "QScrollBar:horizontal { background: transparent; border: none; height: 0; margin: 0; }"
        "QScrollBar::handle:vertical { background: rgba(128,128,128,0.35); border: none;"
        " border-radius: 3px; min-height: 32px; margin: 2px 3px; }"
        "QScrollBar::handle:vertical:hover { background: rgba(128,128,128,0.6); }"
        "QScrollBar::handle:vertical:disabled { background: transparent; }"
        "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none;"
        " background: transparent; }"
        "QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }"
    )


def keep_gutter(area) -> None:


    from qgis.PyQt.QtCore import Qt

    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)


def ui_locale():

    from ...core.i18n import words_locale

    return words_locale()


def column(viewport: int) -> tuple[int, int]:

    padding = px(SPACE_4 if viewport >= px(580) else SPACE_2)
    width = max(px(TILE_MIN_W), min(viewport - 2 * padding, px(COLUMN_W)))
    return width, max(padding, (viewport - width) // 2) - px(EDGE)


SEARCH_H = 40
BUTTON_H = 36


def search_qss(name: str) -> str:
    return qss(
        f"QLineEdit#{name} {{ background: {T.bubble}; border: 1px solid {T.border};"
        f" border-radius: {px(RADIUS_ROW)}px; padding: 0 {px(12)}px 0 {px(38)}px;"
        f" font-size: {BODY_PX}px; color: {T.text}; selection-background-color: {T.primary};"
        f" selection-color: {T.on_primary}; }}"
        f"QLineEdit#{name}:focus {{ border-color: {T.text_2}; }}"
    )


def _button_qss(primary: bool) -> str:
    bg, ink = (T.primary, T.on_primary) if primary else (T.bg, T.text)
    edge = bg if primary else T.border
    hover = T.primary_hover if primary else T.hover
    pressed = T.text_2 if primary else T.press
    return qss(
        f"QPushButton {{ background: {bg}; color: {ink}; border: 1px solid {edge};"
        f" border-radius: {px(RADIUS_ROW)}px; padding: 0 {px(14)}px;"
        f" min-height: {px(BUTTON_H) - 2}px; max-height: {px(BUTTON_H) - 2}px;"
        f" font-size: {BODY_PX}px;{weight_css(MEDIUM)} }}"
        f"QPushButton:hover {{ background: {hover}; }}"
        f"QPushButton:pressed {{ background: {pressed}; }}"
        f"QPushButton:focus {{ border-color: {T.text_2}; outline: none; }}"
        f"QPushButton:disabled {{ background: {T.bubble}; color: {T.text_2}; border-color: {T.border}; }}"
    )


def primary_qss() -> str:
    return _button_qss(True)


def secondary_qss() -> str:
    return _button_qss(False)


def page_qss(name: str) -> str:

    return qss(
        f"QDialog#{name} {{ background: {T.bg}; }}"
        f"QLabel#libEmpty {{ font-size: {BODY_PX}px; color: {T.text_2};"
        " padding: 40px 16px; background: transparent; }"
        f"QToolTip {{ color: {T.text}; background: {T.bg}; border: 1px solid {T.border}; }}"
    ) + scroll_qss()


def link_html(href: str, text: str) -> str:

    return (f'<a href="{escape(href)}" style="color: {T.text}; text-decoration: underline;">'
            f"{escape(text)}</a>")


def escape(text: str) -> str:
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))




CATEGORY_ACCENTS = {
    "worldwide": "#3E86D6",
    "national": "#7C6CD0",
    "imagery": "#2F8FB5",
    "terrain": "#8D6E63",
    "nature": "#B5654A",
    "people": "#C96A8C",
    "catalogs": "#C98A2E",
}
_DEFAULT_ACCENT = "#3E86D6"


def accent_of(category: str) -> str:
    return CATEGORY_ACCENTS.get(str(category or ""), _DEFAULT_ACCENT)


def source_rows(case) -> list:







    wanted = [str(i) for i in getattr(case, "connectors", ()) or [] if str(i)]
    if not wanted:
        return []
    known = {str(row.get("id")): row for row in (get_connectors() or []) if isinstance(row, dict)}
    rows = []
    for key in wanted:
        row = known.get(key)
        if row is not None:
            rows.append({**row, "_accent": accent_of(row.get("category"))})
    return rows
