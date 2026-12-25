# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















from __future__ import annotations

from qgis.PyQt.QtCore import QT_VERSION_STR, QEasingCurve

from ..core.host_platform import IS_WINDOWS
from ..core.i18n import layout_direction
from ..core.qt_compat import qt_deleted
from . import tokens
from .font_scale import scale_qss_font_px
from .shared import CHAT_PANEL_OBJECT, TURN_DIVIDER_OBJECT





WEIGHT_MEDIUM = (tokens.WEIGHT_MEDIUM_WINDOWS_QT6 if IS_WINDOWS and not QT_VERSION_STR.startswith("5.")
                 else tokens.WEIGHT_MEDIUM)
WEIGHT_TITLE = tokens.WEIGHT_TITLE


def medium_font_weight():

    from qgis.PyQt.QtGui import QFont

    return QFont.Weight.DemiBold if WEIGHT_MEDIUM == 600 else QFont.Weight.Medium


def _dark_ui() -> bool:

    try:
        from qgis.PyQt.QtGui import QPalette
        from qgis.PyQt.QtWidgets import QApplication

        app = QApplication.instance()
        palette = app.palette() if app is not None else QPalette()
        return palette.color(QPalette.ColorRole.Window).lightness() < 128
    except Exception:  # noqa: BLE001
        return False



DARK_UI = _dark_ui()


def is_dark() -> bool:

    return DARK_UI










_SITE_NAMES = {
    "page": "surface_page", "canvas": "surface_canvas", "surface": "surface_raised",
    "inset": "surface_sunk", "hover": "surface_hover", "hover_2": "surface_pressed",
    "field": "surface_field", "ink": "text_primary", "ink_2": "text_secondary",
    "ink_3": "text_tertiary", "ink_hover": "text_hover", "line": "border_default",
    "line_strong": "border_strong", "line_soft": "border_weak", "stripe": "surface_stripe",
    "stripe_bg": "surface_stripe_bg", "green": "success", "green_tint": "success_tint",
    "orange": "alert", "orange_tint": "alert_tint", "red": "danger", "red_tint": "danger_tint",
    "tooltip_bg": "tooltip_bg", "tooltip_fg": "tooltip_text", "tooltip_muted": "tooltip_muted",
    "tooltip_border": "tooltip_border", "accent_ink": "accent_text", "accent_tint": "accent_tint",
    "accent_tint_on": "accent_tint_on", "shadow_alpha": "shadow_alpha",
    "line_input": "border_input", "on_accent_disabled": "on_accent_disabled",
}
_LIGHT = {name: tokens.LIGHT[role] for name, role in _SITE_NAMES.items()}
_DARK = {name: tokens.DARK[role] for name, role in _SITE_NAMES.items()}

DARK = is_dark()
T = _DARK if DARK else _LIGHT

PAGE = T["page"]
CANVAS = T["canvas"]
SURFACE = T["surface"]
INSET = T["inset"]
HOVER = T["hover"]
HOVER_ON = T["hover_2"]
FIELD = T["field"]
INK = T["ink"]
INK_2 = T["ink_2"]
INK_3 = T["ink_3"]


INK_HOVER = T["ink_hover"]
LINE = T["line"]
LINE_STRONG = T["line_strong"]
LINE_SOFT = T["line_soft"]

LINE_INPUT = T["line_input"]
GREEN = T["green"]
GREEN_TINT = T["green_tint"]
ORANGE = T["orange"]
ORANGE_TINT = T["orange_tint"]
RED = T["red"]
RED_TINT = T["red_tint"]
TOOLTIP_BG = T["tooltip_bg"]
TOOLTIP_FG = T["tooltip_fg"]
TOOLTIP_MUTED = T["tooltip_muted"]
TOOLTIP_BORDER = T["tooltip_border"]





_FILE_BADGES_LIGHT = {
    "pdf": ("#fdecec", "#c4302b"),
    "table": ("#e6f4ea", "#1e7e3e"),
    "text": ("#fdf3d8", "#946200"),
    "vector": ("#e7f0fd", "#1f5fbf"),
    "raster": ("#f0eafc", "#6b3fc4"),
    "image": ("#e0f4f3", "#0f7b75"),
    "web": ("#fdeee2", "#ad4f00"),
    "other": ("#eef0f3", "#5b5f66"),
}
_FILE_BADGES_DARK = {
    "pdf": ("rgba(238, 92, 97, 0.18)", "#f28b8f"),
    "table": ("rgba(60, 187, 114, 0.18)", "#6fd29a"),
    "text": ("rgba(230, 180, 60, 0.18)", "#e8c26a"),
    "vector": ("rgba(90, 150, 240, 0.20)", "#8db7f5"),
    "raster": ("rgba(160, 120, 240, 0.20)", "#bea2f5"),
    "image": ("rgba(60, 190, 180, 0.18)", "#6fd3cb"),
    "web": ("rgba(246, 143, 60, 0.18)", "#f6a865"),
    "other": ("#2b2c2f", "#a5a8ad"),
}
FILE_BADGES = _FILE_BADGES_DARK if DARK else _FILE_BADGES_LIGHT

TAGS = tokens.TAGS_DARK if DARK else tokens.TAGS_LIGHT

OVERLAY = tokens.OVERLAY






FONT_PROSE = tokens.FONT_PROSE
FONT_BASE = tokens.FONT_BASE
FONT_BODY = tokens.FONT_BODY
FONT_HINT = tokens.FONT_HINT
FONT_MICRO = tokens.FONT_MICRO
LETTER_SPACING = tokens.LETTER_SPACING



SPACE_OUTER = tokens.SPACE_OUTER
SPACE_CARD = tokens.SPACE_CARD
SPACE_TIGHT = tokens.SPACE_TIGHT
SPACE_STAGE = tokens.SPACE_STAGE
CARD_PADDING = tokens.CARD_PADDING
DIALOG_PADDING = tokens.DIALOG_PADDING
DOCK_MARGIN = tokens.DOCK_MARGIN
DOCK_MARGIN_EMPTY = tokens.DOCK_MARGIN_EMPTY
FONT_HEADING = tokens.FONT_HEADING
FONT_TITLE = tokens.FONT_TITLE
FONT_FIGURE = tokens.FONT_FIGURE
GLYPH = tokens.GLYPH
GLYPH_ROW = tokens.GLYPH_ROW
GLYPH_SMALL = tokens.GLYPH_SMALL




RADIUS_CHIP = tokens.RADIUS_CHIP
RADIUS_CONTROL = tokens.RADIUS_CONTROL
RADIUS_ROW = RADIUS_CONTROL
RADIUS_CARD = tokens.RADIUS_CARD
RADIUS_PANEL = RADIUS_SHEET = tokens.RADIUS_SHEET
RADIUS_COMPOSER = 24
RADIUS_PILL = tokens.RADIUS_PILL



BTN_PX = tokens.HEIGHT_BUTTON
BTN_SMALL_PX = tokens.HEIGHT_BUTTON_SMALL
ROW_PX = tokens.HEIGHT_ROW
CHIP_PX = tokens.HEIGHT_CHIP
HIT_PX = tokens.HEIGHT_HIT
ICON_BTN_PX = tokens.HEIGHT_ICON_BUTTON
HEADER_PX = tokens.HEIGHT_HEADER




MOTION_HOVER_MS = tokens.MOTION_HOVER_MS
MOTION_FOLD_MS = tokens.MOTION_FOLD_MS
MOTION_FADE_MS = tokens.MOTION_FADE_MS
MOTION_POP_MS = tokens.MOTION_POP_MS
MOTION_EXIT_MS = tokens.MOTION_EXIT_MS
MOTION_MOVE_MS = tokens.MOTION_MOVE_MS
EASE_ENTER = getattr(QEasingCurve.Type, tokens.EASE_ENTER)
EASE_MOVE = getattr(QEasingCurve.Type, tokens.EASE_MOVE)

MIN_PANEL_WIDTH = tokens.DOCK_MIN_WIDTH




MUTED = INK_2
HAIRLINE = LINE
HAIRLINE_STRONG = LINE_STRONG
TINT = FIELD
TINT_HOVER = HOVER
TINT_ON = HOVER_ON






_THEME = tokens.DARK if DARK else tokens.LIGHT
ACCENT = _THEME["accent"]



ACCENT_HOVER = _THEME["accent_fill_hover"]
ACCENT_DARK = _THEME["accent_fill_pressed"]
ACCENT_TINT = _THEME["accent_tint"]
ACCENT_TINT_ON = _THEME["accent_tint_on"]
ACCENT_BORDER_SOFT = _THEME["accent_border_soft"]
ACCENT_BORDER = _THEME["accent_border"]



ACCENT_INK = T["accent_ink"]


ON_ACCENT = _THEME["on_accent"]

EU_FLAG_BLUE, EU_FLAG_GOLD = "#003399", "#FFCC00"

ON_ACCENT_DISABLED = _THEME["on_accent_disabled"]



MONO_FAMILY = tokens.MONO_FAMILY




_WINDOWS_CJK_FACES = {
    "zh_TW": ("Microsoft JhengHei UI", "Microsoft YaHei UI", "Yu Gothic UI", "Malgun Gothic"),
    "zh": ("Microsoft YaHei UI", "Microsoft JhengHei UI", "Yu Gothic UI", "Malgun Gothic"),
    "ja": ("Yu Gothic UI", "Meiryo UI", "Microsoft YaHei UI", "Malgun Gothic"),
    "ko": ("Malgun Gothic", "Microsoft YaHei UI", "Yu Gothic UI"),
}

_WINDOWS_LOGICAL_FACES = frozenset({"ms shell dlg 2", "ms shell dlg"})


def platform_font_qss() -> str:















    if not IS_WINDOWS:
        return ""
    try:
        from qgis.PyQt.QtWidgets import QApplication

        from ..core.i18n import current_locale

        app_face = QApplication.font().family()
        locale = current_locale().replace("-", "_")
    except Exception:  # noqa: BLE001
        app_face, locale = "", ""
    first = "Segoe UI" if not app_face or app_face.lower() in _WINDOWS_LOGICAL_FACES else app_face
    key = "zh_TW" if locale.startswith(("zh_TW", "zh_HK", "zh_MO", "zh_Hant")) else locale.split("_")[0]
    faces = dict.fromkeys((first, *_WINDOWS_CJK_FACES.get(key, _WINDOWS_CJK_FACES["zh"])))
    names = ", ".join("'" + face.replace("'", "") + "'" for face in faces)
    return f'QWidget {{ font-family: {names}; }} *[mono="true"] {{ font-family: {MONO_FAMILY}; }}'


def with_platform_font(widget) -> None:





    widget.setLayoutDirection(layout_direction())
    rule = platform_font_qss()



    if widget.isWindow():
        rule += f"QDialog {{ background: {PAGE}; }}"
    if rule and rule not in widget.styleSheet():
        widget.setStyleSheet(rule + widget.styleSheet())



USER_PILL_FILL = FIELD if DARK else "#e8ebef"









_BTN_ICON = (
    f"QToolButton {{ background: transparent; border: none; padding: {SPACE_TIGHT}px;"
    f" border-radius: {RADIUS_CONTROL}px; }}"
    f"QToolButton:hover {{ background: {HOVER}; }}"
    f"QToolButton:pressed {{ background: {HOVER_ON}; }}"
    f'QToolButton[active="true"] {{ background: {ACCENT_TINT}; }}'
    "QToolButton:disabled { background: transparent; }"
    "QToolButton::menu-indicator { image: none; width: 0; }"
)







_BTN_SEND = (
    f"QToolButton {{ background: {ACCENT}; border: none; border-radius: {BTN_PX // 2}px;"
    " padding: 0; }"
    f"QToolButton:hover {{ background: {ACCENT_HOVER}; }}"
    f"QToolButton:pressed {{ background: {ACCENT_DARK}; }}"
    f"QToolButton:disabled {{ background: {LINE_STRONG}; }}"



    f'QToolButton[offline="true"] {{ background: {ACCENT_BORDER}; }}'
    f'QToolButton[offline="true"]:hover {{ background: {ACCENT}; }}'
    f'QToolButton[offline="true"]:pressed {{ background: {ACCENT_DARK}; }}'


    f'QToolButton[running="true"] {{ background: {FIELD}; }}'
    f'QToolButton[running="true"]:hover {{ background: {HOVER_ON}; }}'
    f'QToolButton[running="true"]:pressed {{ background: {LINE_STRONG}; }}'


    f'QToolButton[queue="true"] {{ background: {SURFACE}; border: 1px solid {LINE_STRONG}; }}'
    f'QToolButton[queue="true"]:hover {{ background: {HOVER}; }}'
    f'QToolButton[queue="true"]:pressed {{ background: {HOVER_ON}; }}'
    f'QToolButton[queue="true"]:disabled {{ background: {SURFACE}; border: 1px solid {LINE}; }}'
)




_BTN_MODE = (
    f"QToolButton {{ background: transparent; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_CONTROL}px; padding: {SPACE_TIGHT}px {SPACE_CARD}px; font-size: {FONT_BODY}px;"
    f" font-weight: {WEIGHT_MEDIUM}; color: {INK}; }}"
    f"QToolButton:hover {{ background: {HOVER}; border-color: {LINE_STRONG}; }}"
    f'QToolButton:pressed, QToolButton[active="true"] {{ background: {HOVER_ON};'
    f" border-color: {LINE_STRONG}; }}"
    "QToolButton::menu-indicator { image: none; width: 0; }"
)




_BTN_SCROLL_PILL = (
    f"QToolButton#scrollPill {{ background: {SURFACE}; border: 1px solid {LINE_STRONG};"
    f" border-radius: {ICON_BTN_PX // 2}px; padding: 0; }}"
    f"QToolButton#scrollPill:hover {{ background: {HOVER}; border-color: {INK_3}; }}"
    f"QToolButton#scrollPill:pressed {{ background: {HOVER_ON}; }}"
)

_BTN_CHIP_CLOSE = (
    "QToolButton { background: transparent; border: none; padding: 0;"
    f" border-radius: {RADIUS_CHIP}px; }}"
    f"QToolButton:hover {{ background: {HOVER_ON}; }}"
    f"QToolButton:pressed {{ background: {LINE_STRONG}; }}"
)

_BTN_THUMB_CLOSE = (
    "QToolButton { background: rgba(0, 0, 0, 0.62); border: 1px solid rgba(255, 255, 255, 0.75);"
    " border-radius: 9px; padding: 0; }"
    "QToolButton:hover { background: rgba(0, 0, 0, 0.88); }"
    "QToolButton:pressed { background: rgb(0, 0, 0); }"
)







BTN_PILL_PX = BTN_PX
BTN_PRIMARY_WIDE_PX = tokens.HEIGHT_BUTTON_WIDE





def _focus_ring(colour: str, padding: str) -> str:
    return (f'QPushButton[ring="true"]:focus, QToolButton[ring="true"]:focus'
            f' {{ border: 2px solid {colour}; padding: {padding}; outline: none; }}')


_KBD_RING_FILTER = "_kbdRingFilter"


def track_keyboard_focus(widget) -> None:


    from qgis.PyQt.QtCore import QEvent, QObject, Qt

    if widget is None or widget.findChild(QObject, _KBD_RING_FILTER, Qt.FindChildOption.FindDirectChildrenOnly):
        return
    kbd_reasons = (
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
    )

    class _RingFilter(QObject):
        def eventFilter(self, obj, event):  # noqa: N802
            etype = event.type()
            if etype == QEvent.Type.FocusIn:
                reason = getattr(event, "reason", None)
                want = reason is not None and reason() in kbd_reasons
            elif etype in (QEvent.Type.FocusOut, QEvent.Type.MouseButtonPress):
                want = False
            else:
                return False
            if qt_deleted(obj):
                return True
            if bool(obj.property("ring")) != want:
                obj.setProperty("ring", want)
                repolish(obj)

                return qt_deleted(obj)
            return False

    widget.setProperty("ring", False)
    flt = _RingFilter(widget)
    flt.setObjectName(_KBD_RING_FILTER)
    widget.installEventFilter(flt)


def is_keyboard_focused(widget) -> bool:

    if widget is None:
        return False
    track_keyboard_focus(widget)
    return bool(widget.hasFocus() and widget.property("ring"))


def keyboard_ring(button) -> None:

    from qgis.PyQt.QtCore import Qt

    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    track_keyboard_focus(button)


_BTN_PRIMARY = (
    f"QPushButton {{ background: {ACCENT}; color: {ON_ACCENT};"
    f" border: none; border-radius: {RADIUS_CONTROL}px; padding: 0 12px;"
    f" font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton:hover {{ background: {ACCENT_HOVER}; }}"
    f"QPushButton:pressed {{ background: {ACCENT_DARK}; }}"
    f"QPushButton:disabled {{ background: {ACCENT_BORDER}; color: {ON_ACCENT_DISABLED}; }}"
    + _focus_ring(INK, "0 10px")
)


OFFER_FILL = _THEME["offer_fill"]
OFFER_FILL_HOVER = _THEME["offer_fill_hover"]

OFFER_FILL_PRESSED = _THEME["offer_fill_pressed"]
ON_OFFER = _THEME["on_offer"]
_BTN_PRIMARY_WIDE = (
    f"QPushButton {{ background: {OFFER_FILL}; color: {ON_OFFER};"
    f" border: none; border-radius: {RADIUS_CONTROL}px;"
    f" padding: 0 16px; font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton:hover {{ background: {OFFER_FILL_HOVER}; }}"
    f"QPushButton:pressed {{ background: {OFFER_FILL_PRESSED}; }}"
    f"QPushButton:disabled {{ background: {ACCENT_BORDER}; color: {ON_ACCENT_DISABLED}; }}"
    + _focus_ring(INK, "0 14px")
)
_BTN_GHOST = (
    f"QPushButton {{ background: {SURFACE}; color: {INK};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CONTROL}px;"
    f" padding: 0 12px; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton:hover {{ background: {HOVER}; }}"
    f"QPushButton:pressed {{ background: {HOVER_ON}; }}"
    f"QPushButton:disabled {{ color: {INK_3}; border-color: {LINE}; }}"
    + _focus_ring(ACCENT_INK, "0 11px")
)
_BTN_DANGER_GHOST = (
    f"QPushButton {{ background: {SURFACE}; color: {RED};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CONTROL}px;"
    f" padding: 0 12px; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton:hover {{ background: {RED_TINT}; }}"
    f"QPushButton:pressed {{ background: {RED_TINT}; border-color: {RED}; }}"
    f"QPushButton:disabled {{ color: {INK_3}; border-color: {LINE}; }}"
    + _focus_ring(RED, "0 11px")
)
_BTN_QUIET = (
    "QPushButton { background: transparent; border: none;"
    f" color: {INK_2}; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; padding: 4px 8px;"
    f" border-radius: {RADIUS_CONTROL}px; }}"
    f"QPushButton:hover {{ color: {INK}; background: {HOVER}; }}"
    f"QPushButton:pressed {{ color: {INK}; background: {HOVER_ON}; }}"
    f"QPushButton:disabled {{ color: {INK_3}; }}"
    + _focus_ring(ACCENT_INK, "2px 6px")
)


OFFER_SOFT = ACCENT_TINT_ON
OFFER_SOFT_INK = ACCENT_INK if DARK else OFFER_FILL_HOVER

OFFER_PILL_PX = BTN_PX
_BTN_OFFER_PILL = (
    f"QPushButton {{ background: {OFFER_FILL}; color: {ON_OFFER}; border: none;"
    f" border-radius: {RADIUS_CONTROL}px; padding: 0 16px;"
    f" font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton:hover {{ background: {OFFER_FILL_HOVER}; }}"
    f"QPushButton:pressed {{ background: {OFFER_FILL_PRESSED}; }}"
    + _focus_ring(INK, "0 14px")
)

PRO_PILL_PX = ICON_BTN_PX




_BTN_PRO_PILL = (
    f"QPushButton#hdrProPill {{ background: {OFFER_FILL};"
    f" color: {ON_OFFER}; border: none;"
    f" border-radius: {RADIUS_CONTROL}px; padding: 0 12px; font-size: {FONT_BODY}px;"
    f" font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton#hdrProPill:hover {{ background: {OFFER_FILL_HOVER}; }}"
    f"QPushButton#hdrProPill:pressed {{ background: {OFFER_FILL_PRESSED}; }}"
    f'QPushButton#hdrProPill[ring="true"]:focus {{ border: 2px solid {INK}; padding: 0 10px; }}'
    f'QPushButton#hdrProPill[compact="true"] {{ padding: 0 8px; font-size: {FONT_HINT}px; }}'
    f'QPushButton#hdrProPill[compact="true"][ring="true"]:focus {{ padding: 0 6px; }}'
)



PANEL_TEXT = INK
ERROR_TEXT = RED
WARNING_TEXT = ORANGE




_CARD_QSS = (
    "QWidget#{name} {{ background-color: " + SURFACE + ";"
    " border: 1px solid " + LINE + ";"
    " border-radius: " + str(RADIUS_CARD) + "px; }}"
)

_CARD_MARGINS = (CARD_PADDING,) * 4

_CARD_CHILD_BTN_RESET_QSS = "QPushButton { border: none; }"


def _msg_card_qss(name: str, kind: str) -> str:


    return (
        _CARD_QSS.format(name=name)
        + "QLabel { background: transparent; border: none; color: " + INK + "; }"
    )



_MSG_TINTS = {
    "neutral": FIELD, "info": FIELD, "armed": FIELD, "premium": FIELD,
    "success": GREEN_TINT, "warning": ORANGE_TINT, "error": RED_TINT, "error_transient": RED_TINT,
}


def _msg_label_qss(kind: str) -> str:

    text = RED if kind.startswith("error") else INK
    return scale_qss_font_px(
        f"QLabel {{ background-color: {_MSG_TINTS[kind]}; border: none;"
        f" border-radius: {RADIUS_CARD}px; padding: {SPACE_CARD}px {CARD_PADDING}px;"
        f" font-size: {FONT_BODY}px; color: {text}; }}"
    )



_UPDATE_CARD_STYLE = _CARD_QSS.format(name="updateCard") + "QLabel { background: transparent; border: none; }"
_UPDATE_TITLE_STYLE = scale_qss_font_px(
    f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {INK}; background: transparent;")
_UPDATE_NOTE_STYLE = scale_qss_font_px(f"font-size: {FONT_HINT}px; color: {INK_2}; background: transparent;")
_UPDATE_LATER_STYLE = scale_qss_font_px(_BTN_QUIET)




for _qss_name in ("_BTN_MODE", "_BTN_PRIMARY", "_BTN_PRIMARY_WIDE", "_BTN_GHOST",
                  "_BTN_DANGER_GHOST", "_BTN_QUIET", "_BTN_PRO_PILL", "_BTN_OFFER_PILL"):
    globals()[_qss_name] = scale_qss_font_px(globals()[_qss_name])
del _qss_name





_MENU_QSS = (
    f"QMenu {{ background: {SURFACE}; border: 1px solid {LINE_STRONG};"
    f" border-radius: {RADIUS_CARD}px; padding: {tokens.MENU_PADDING}px; }}"
    f"QMenu::item {{ background: transparent; padding: {tokens.MENU_ITEM_PADDING[0]}px {tokens.MENU_ITEM_PADDING[1]}px;"
    f" min-height: {ROW_PX - 2 * tokens.MENU_ITEM_PADDING[0]}px;"
    f" border-radius: {RADIUS_CHIP}px; color: {INK_2}; font-size: {FONT_BODY}px; }}"
    f"QMenu::item:selected {{ background: {HOVER}; color: {INK}; }}"
    f"QMenu::item:disabled {{ color: {INK_3}; }}"
    f"QMenu::separator {{ height: 1px; background: {LINE};"
    " margin: 4px 8px; }"
)




_HEADER_QSS = scale_qss_font_px(

    f"QWidget#hdr {{ background: {PAGE};"
    f" border-bottom: 1px solid {LINE}; }}"
    f"QLabel#hdrTitle {{ font-size: {FONT_BODY}px; font-weight: 600;"
    f" color: {INK}; background: transparent; border: none; }}"
    f"QLabel#hdrByline {{ font-size: {FONT_MICRO}px;"
    f" color: {MUTED}; background: transparent; border: none; }}"
    "QLabel { background: transparent; border: none; }"
    + _MENU_QSS
)


def panel_qss() -> str:








    bubble = (


        f"QFrame#userBubble {{ background: {USER_PILL_FILL};"
        f" border: none; border-radius: {RADIUS_PILL}px; }}"
        f"QFrame#userBubble QLabel#tag {{ background: {HOVER_ON}; border: none;"
        f" border-radius: {RADIUS_CHIP}px; padding: 1px 6px; font-size: {FONT_HINT}px; color: {INK}; }}"
    )
    return scale_qss_font_px(
        f"QWidget#{CHAT_PANEL_OBJECT} {{ background: {PAGE}; }}"


        "QWidget#messageContent { background: transparent; }"


        "QTextBrowser#chatText { background: transparent; border: none;"
        f" font-size: {FONT_BASE}px; color: {INK}; }}"
        + bubble
        + f"QTextBrowser#monoText {{ background: {FIELD};"
        f" border: 1px solid {LINE}; border-radius: {RADIUS_CHIP}px;"
        f" font-family: {MONO_FAMILY}; font-size: {FONT_HINT}px;"
        f" color: {INK_2}; }}"


        f"QLabel#statusText {{ font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM};"
        f" color: {INK_2}; background: transparent; border: none; }}"
        f"QLabel#statusTime {{ font-size: {FONT_HINT}px;"
        f" color: {INK_3}; background: transparent; border: none; }}"


        f"QFrame#composer {{ background: {SURFACE}; border: 1px solid {LINE};"
        f" border-radius: {RADIUS_COMPOSER}px; }}"
        f'QFrame#composer[focused="true"] {{ border: 1px solid {solid_over(ACCENT_BORDER, SURFACE)}; }}'
        "QPlainTextEdit#composerInput { background: transparent; border: none;"
        f" font-size: {FONT_BASE}px; color: {INK}; }}"



        f"QFrame#attachTile {{ background: transparent; border: none; border-radius: {RADIUS_CARD}px; }}"
        "QWidget#attachCardHost, QFrame#attachCardTag { background: transparent; border: none; }"
        f"QFrame#attachCard {{ background: {SURFACE}; border: 1px solid {LINE};"
        f" border-radius: {RADIUS_CARD}px; }}"
        f'QFrame#attachCard[clickable="true"]:hover {{ border-color: {LINE_STRONG};'
        f" background: {HOVER}; }}"
        f"QLabel#attachGlyph {{ background: {FIELD}; border: none; border-radius: {RADIUS_CONTROL}px; }}"
        f"QLabel#attachName {{ font-size: {FONT_PROSE}px; font-weight: {WEIGHT_MEDIUM};"
        f" color: {INK}; background: transparent; border: none; }}"
        f"QLabel#attachKind {{ font-size: {FONT_BASE}px; color: {INK_2};"
        " background: transparent; border: none; }"




        f"QFrame#fileGroup {{ background: transparent; border: 1px solid {LINE};"
        f" border-radius: {RADIUS_CARD}px; }}"
        "QWidget#fileRowHost { background: transparent; border: none; }"
        f"QFrame#fileRow {{ background: transparent; border: none; border-radius: {RADIUS_CHIP}px; }}"
        f"QFrame#fileRow:hover {{ background: {HOVER}; }}"
        'QFrame#fileRow[gone="true"]:hover { background: transparent; }'
        f"QLabel#fileName {{ font-size: {FONT_BODY}px; color: {INK};"
        " background: transparent; border: none; }"
        f'QLabel#fileName[gone="true"] {{ color: {INK_3}; }}'
        f"QLabel#fileKind {{ font-size: {FONT_HINT}px; color: {INK_3};"
        " background: transparent; border: none; }"


        f"QFrame#transformRow {{ background: transparent; border: 1px solid {LINE};"
        f" border-radius: {RADIUS_CARD}px; }}"
        f"QLabel#transformTitle {{ font-size: {FONT_HINT}px; color: {INK};"
        " background: transparent; border: none; }"
        f"QLabel#transformHint {{ font-size: {FONT_HINT}px; color: {INK_3};"
        " background: transparent; border: none; }"
        f"QLabel#transformLink {{ font-size: {FONT_HINT}px; color: {INK_2};"
        " background: transparent; border: none; }"
        f"QLabel#hdrTitle {{ font-size: {FONT_BASE}px; font-weight: 600;"
        f" color: {INK}; background: transparent; }}"
        f"QLabel#cardTitle {{ font-size: {FONT_BASE}px; font-weight: 600;"
        f" color: {INK}; background: transparent; border: none; }}"
        f"QLabel#cardText {{ font-size: {FONT_BODY}px; color: {INK};"
        " background: transparent; border: none; }"
        f"QLabel#hint {{ font-size: {FONT_HINT}px; color: {INK_2};"
        " background: transparent; border: none; }"
        f"QLabel#micro {{ font-size: {FONT_MICRO}px; font-weight: {WEIGHT_MEDIUM}; color: {INK_3};"
        " background: transparent; border: none; }"
        f"QLabel#mono {{ font-family: {MONO_FAMILY}; font-size: {FONT_HINT}px;"
        f" color: {INK_2}; background: transparent; border: none; }}"


        f"QLabel#planStep {{ font-size: {FONT_BODY}px; color: {INK_2};"
        " background: transparent; border: none; }"
        f'QLabel#planStep[state="active"] {{ color: {INK}; font-weight: {WEIGHT_MEDIUM}; }}'
        f'QLabel#planStep[state="done"] {{ color: {INK}; }}'
        f"QLabel#toolLine {{ font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {INK};"
        " background: transparent; border: none; }"
        f'QLabel#toolLine[failed="true"] {{ color: {INK_2}; }}'
        f"QLabel#traceHead {{ font-size: {FONT_BASE}px; color: {INK_2};"
        " background: transparent; border: none; }"
        f"QFrame#{TURN_DIVIDER_OBJECT} {{ background: {LINE_SOFT}; border: none; }}"



        f"QFrame#compactionRule {{ background: {LINE}; border: none; }}"
        f"QLabel#compactionLabel {{ font-size: {FONT_HINT}px; color: {INK_2};"
        " background: transparent; border: none; }"
        f"QLabel#decisionLine {{ font-size: {FONT_HINT}px; color: {INK_2};"
        " background: transparent; border: none; }"
        + _MENU_QSS
    )





_SCROLL_AREA_QSS = (
    "QScrollArea { background: transparent; border: none; }"
    "QScrollBar:vertical { background: transparent; width: 8px;"
    " margin: 0; border: none; }"
    f"QScrollBar::handle:vertical {{ background: {LINE_STRONG};"
    " border-radius: 4px; min-height: 24px; }"
    f"QScrollBar::handle:vertical:hover {{ background: {INK_3}; }}"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {"
    " height: 0px; width: 0px; border: none; background: none; }"
    "QScrollBar::up-arrow:vertical, QScrollBar::down-arrow:vertical {"
    " height: 0px; width: 0px; image: none; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {"
    " background: transparent; }"
)









COMPLETER_POPUP_RADIUS = RADIUS_CARD
_COMPLETER_POPUP_QSS = scale_qss_font_px(
    f"QListView#qt_rubberband {{ background: {SURFACE}; color: {INK};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {COMPLETER_POPUP_RADIUS}px;"
    f" padding: 6px; font-size: {FONT_BASE}px; outline: none; }}"
    "QListView#qt_rubberband::item { border: none; background: transparent; }"
    "QListView#qt_rubberband::item:selected { background: transparent; }"
    "QListView#qt_rubberband QScrollBar:vertical { background: transparent;"
    " width: 8px; margin: 0; border: none; }"
    "QListView#qt_rubberband QScrollBar::handle:vertical {"
    f" background: {LINE_STRONG}; border-radius: 4px; min-height: 24px; }}"
    "QListView#qt_rubberband QScrollBar::handle:vertical:hover {"
    f" background: {INK_3}; }}"
    "QListView#qt_rubberband QScrollBar::add-line:vertical,"
    " QListView#qt_rubberband QScrollBar::sub-line:vertical {"
    " height: 0px; width: 0px; border: none; background: none; }"
    "QListView#qt_rubberband QScrollBar::up-arrow:vertical,"
    " QListView#qt_rubberband QScrollBar::down-arrow:vertical {"
    " height: 0px; width: 0px; image: none; }"
    "QListView#qt_rubberband QScrollBar::add-page:vertical,"
    " QListView#qt_rubberband QScrollBar::sub-page:vertical { background: transparent; }"
    "QListView#qt_rubberband QScrollBar:horizontal { height: 0px; }"
)


def repolish(widget) -> None:

    try:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
    except (RuntimeError, AttributeError):
        pass


def accent_ink() -> str:





    return ACCENT_INK


def accent_color():

    from qgis.PyQt.QtGui import QColor

    return QColor(accent_ink())







def solid_over(token: str, ground: str) -> str:





    over, under = qcolor(token), qcolor(ground)
    alpha = over.alphaF()
    mixed = (round(a * alpha + b * (1 - alpha)) for a, b in zip(over.getRgb()[:3], under.getRgb()[:3]))
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def qcolor(token: str):






    from qgis.PyQt.QtGui import QColor

    text = str(token or "").strip()
    if text.startswith("rgba(") or text.startswith("rgb("):
        parts = [p.strip() for p in text[text.index("(") + 1:text.rindex(")")].split(",")]
        try:
            r, g, b = (int(float(p)) for p in parts[:3])
            alpha = float(parts[3]) if len(parts) > 3 else 1.0
        except (ValueError, IndexError):
            return QColor()
        color = QColor(r, g, b)
        color.setAlphaF(max(0.0, min(1.0, alpha)))
        return color
    return QColor(text)


def hover_pill():

    return qcolor(HOVER)


def _shadow_level(level: str) -> tuple:

    return {
        "card": (6, 2, 0.20 if DARK else 0.06),
        "raised": (10, 2, 0.22 if DARK else 0.08),
        "overlay": (28, 8, 0.34 if DARK else 0.10),

        "lift": (24, 3, 0.40 if DARK else 0.10),
    }.get(level, (28, 8, 0.34 if DARK else 0.10))


_SHADOW_PIXMAPS: dict = {}
_SHADOW_PIXMAPS_KEPT = 8


def _shadow_pixmap(width: int, height: int, radius: float, level: str, ratio: float):

    key = (width, height, radius, level, ratio)
    cached = _SHADOW_PIXMAPS.pop(key, None)
    if cached is None:
        from qgis.PyQt.QtCore import QRectF, Qt
        from qgis.PyQt.QtGui import QColor, QImage, QPainter, QPixmap
        from qgis.PyQt.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene

        blur, _offset, alpha = _shadow_level(level)
        pad = blur * ratio
        size_w, size_h = int(round(width * ratio + 2 * pad)), int(round(height * ratio + 2 * pad))
        shape = QImage(size_w, size_h, QImage.Format.Format_ARGB32_Premultiplied)
        shape.fill(Qt.GlobalColor.transparent)
        painter = QPainter(shape)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            color = QColor(0, 0, 0)
            color.setAlphaF(alpha)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(pad, pad, width * ratio, height * ratio),
                                    radius * ratio, radius * ratio)
        finally:
            painter.end()
        scene = QGraphicsScene()
        scene.setSceneRect(0, 0, size_w, size_h)
        item = QGraphicsPixmapItem(QPixmap.fromImage(shape))
        effect = QGraphicsBlurEffect()
        effect.setBlurRadius(blur * ratio)
        item.setGraphicsEffect(effect)
        scene.addItem(item)
        out = QImage(size_w, size_h, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        try:
            scene.render(painter, QRectF(0, 0, size_w, size_h), QRectF(0, 0, size_w, size_h))
        finally:
            painter.end()
        cached = QPixmap.fromImage(out)
        cached.setDevicePixelRatio(ratio)
        while len(_SHADOW_PIXMAPS) >= _SHADOW_PIXMAPS_KEPT:
            _SHADOW_PIXMAPS.pop(next(iter(_SHADOW_PIXMAPS)))
    _SHADOW_PIXMAPS[key] = cached
    return cached


def paint_shadow(host, rect, radius: float, level: str = "overlay") -> None:








    from qgis.PyQt.QtGui import QPainter

    ratio_of = getattr(host, "devicePixelRatioF", None) or host.devicePixelRatio
    ratio = max(1.0, float(ratio_of()))
    try:
        pixmap = _shadow_pixmap(rect.width(), rect.height(), float(radius), level, ratio)
    except Exception:  # noqa: BLE001
        return
    blur, offset, _alpha = _shadow_level(level)
    painter = QPainter(host)
    try:
        painter.drawPixmap(rect.x() - blur, rect.y() - blur + offset, pixmap)
    finally:
        painter.end()



def lay_shadow(card, level: str = "lift", radius: float = RADIUS_CARD):








    from qgis.PyQt.QtCore import QEvent, QObject, QRect, Qt
    from qgis.PyQt.QtWidgets import QWidget

    host = card.parentWidget()
    if host is None:
        return None
    blur, offset, _alpha = _shadow_level(level)

    class _Plate(QWidget):
        def paintEvent(self, _event):  # noqa: N802
            if not qt_deleted(card) and card.parentWidget() is host and card.isVisible():
                paint_shadow(self, QRect(blur, blur, card.width(), card.height()), radius, level)

    class _Follow(QObject):
        def eventFilter(self, _watched, event):  # noqa: N802
            if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show,
                                QEvent.Type.Hide, QEvent.Type.ParentChange, QEvent.Type.ZOrderChange):
                _sync()
            return False

    plate = _Plate(host)
    plate.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    plate.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    follow = _Follow(plate)

    def _sync() -> None:
        try:
            if card.parentWidget() is not host:
                plate.hide()
                return
            plate.setGeometry(card.geometry().adjusted(-blur, -blur, blur, blur + offset))
            plate.setVisible(card.isVisibleTo(host))
            plate.stackUnder(card)
        except RuntimeError:
            pass

    card.installEventFilter(follow)
    card.destroyed.connect(plate.hide)
    card.destroyed.connect(plate.deleteLater)
    _sync()
    return plate

__all__ = [
    "ACCENT",
    "ACCENT_BORDER",
    "ACCENT_BORDER_SOFT",
    "ACCENT_DARK",
    "ACCENT_HOVER",
    "ACCENT_INK",
    "ACCENT_TINT",
    "ACCENT_TINT_ON",
    "BTN_PILL_PX",
    "BTN_PRIMARY_WIDE_PX",
    "BTN_PX",
    "BTN_SMALL_PX",
    "CANVAS",
    "CHIP_PX",
    "COMPLETER_POPUP_RADIUS",
    "DARK",
    "FIELD",
    "FONT_BASE",
    "FONT_BODY",
    "FONT_HINT",
    "FONT_MICRO",
    "FONT_PROSE",
    "GREEN",
    "GREEN_TINT",
    "HAIRLINE",
    "HAIRLINE_STRONG",
    "HIT_PX",
    "HOVER",
    "HOVER_ON",
    "INK",
    "INK_2",
    "INK_3",
    "INK_HOVER",
    "INSET",
    "LETTER_SPACING",
    "LINE",
    "LINE_SOFT",
    "LINE_STRONG",
    "MIN_PANEL_WIDTH",
    "MONO_FAMILY",
    "EASE_ENTER",
    "EASE_MOVE",
    "MOTION_FADE_MS",
    "MOTION_FOLD_MS",
    "MOTION_EXIT_MS",
    "MOTION_HOVER_MS",
    "MOTION_MOVE_MS",
    "MOTION_POP_MS",
    "MUTED",
    "ON_ACCENT",
    "ORANGE",
    "ORANGE_TINT",
    "PAGE",
    "PRO_PILL_PX",
    "RADIUS_CARD",
    "RADIUS_CHIP",
    "RADIUS_COMPOSER",
    "RADIUS_CONTROL",
    "RADIUS_PANEL",
    "RADIUS_ROW",
    "RED",
    "RED_TINT",
    "ROW_PX",
    "SPACE_CARD",
    "SPACE_OUTER",
    "SPACE_STAGE",
    "SPACE_TIGHT",
    "SURFACE",
    "T",
    "TINT",
    "TINT_HOVER",
    "TINT_ON",
    "TOOLTIP_BG",
    "TOOLTIP_BORDER",
    "TOOLTIP_FG",
    "TOOLTIP_MUTED",
    "USER_PILL_FILL",
    "_BTN_CHIP_CLOSE",
    "_BTN_DANGER_GHOST",
    "_BTN_GHOST",
    "_BTN_ICON",
    "_BTN_MODE",
    "_BTN_PRIMARY",
    "_BTN_PRIMARY_WIDE",
    "_BTN_PRO_PILL",
    "_BTN_QUIET",
    "_BTN_SCROLL_PILL",
    "_BTN_SEND",
    "_BTN_THUMB_CLOSE",
    "_CARD_QSS",
    "_COMPLETER_POPUP_QSS",
    "_HEADER_QSS",
    "_MENU_QSS",
    "_SCROLL_AREA_QSS",
    "WEIGHT_MEDIUM",
    "accent_color",
    "accent_ink",
    "hover_pill",
    "is_dark",
    "is_keyboard_focused",
    "keyboard_ring",
    "track_keyboard_focus",
    "medium_font_weight",
    "lay_shadow",
    "paint_shadow",
    "panel_qss",
    "qcolor",
    "repolish",
]
