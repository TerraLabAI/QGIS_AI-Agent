# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















LIGHT = {
    "text_primary": "#1f2124",
    "text_secondary": "#5b5f66",
    "text_tertiary": "#696d73",
    "text_hover": "#33363b",
    "surface_page": "#f7f8fa",
    "surface_canvas": "#eef0f3",
    "surface_raised": "#ffffff",
    "surface_sunk": "#f4f6f8",
    "surface_field": "#eef0f3",
    "surface_hover": "#eff1f4",
    "surface_pressed": "#e2e5ea",
    "surface_stripe": "rgba(73, 73, 73, 0.075)",
    "surface_stripe_bg": "#f5f5f5",
    "border_default": "#e2e5ea",
    "border_strong": "#cdd2d9",
    "border_weak": "#eef0f3",
    "border_input": "#80868f",
    "accent": "#2e7d32",
    "accent_hover": "#2e7d32",
    "accent_text": "#4d7c0f",
    "accent_tint": "rgba(67, 160, 71, 0.10)",
    "accent_tint_on": "rgba(67, 160, 71, 0.20)",
    "accent_fill_hover": "#1b5e20",
    "accent_fill_pressed": "#0f3d13",
    "accent_border": "rgba(67, 160, 71, 0.45)",
    "accent_border_soft": "rgba(67, 160, 71, 0.24)",
    "offer_fill": "#2e7d32",
    "offer_fill_hover": "#1b5e20",
    "offer_fill_pressed": "#0f3d13",
    "on_offer": "#ffffff",
    "on_accent": "#ffffff",
    "on_accent_disabled": "#0f3d13",
    "success": "#147a3d",
    "success_tint": "#e8f5ed",
    "alert": "#b35200",
    "alert_tint": "#fdf1e5",
    "danger": "#c9353a",
    "danger_tint": "#fcecec",
    "tooltip_bg": "#25272b",
    "tooltip_text": "#f6f7f8",
    "tooltip_muted": "#a5a8ad",
    "tooltip_border": "#3a3c40",
    "shadow_alpha": 0.10,
}

DARK = {
    "text_primary": "#f2f3f4",
    "text_secondary": "#a5a8ad",
    "text_tertiary": "#8f939a",
    "text_hover": "#d7dade",
    "surface_page": "#17181a",
    "surface_canvas": "#1c1d1f",
    "surface_raised": "#232427",
    "surface_sunk": "#1f2022",
    "surface_field": "#2b2c2f",
    "surface_hover": "#2a2b2e",
    "surface_pressed": "#313236",
    "surface_stripe": "rgba(255, 255, 255, 0.055)",
    "surface_stripe_bg": "#1b1c1e",
    "border_default": "#2e3033",
    "border_strong": "#3a3c40",
    "border_weak": "#27282b",
    "border_input": "#7a7d83",
    "accent": "#2e7d32",
    "accent_hover": "#2e7d32",
    "accent_text": "#66bb6a",
    "accent_tint": "rgba(67, 160, 71, 0.16)",
    "accent_tint_on": "rgba(67, 160, 71, 0.26)",
    "accent_fill_hover": "#1b5e20",
    "accent_fill_pressed": "#0f3d13",
    "accent_border": "rgba(67, 160, 71, 0.45)",
    "accent_border_soft": "rgba(67, 160, 71, 0.24)",
    "offer_fill": "#2e7d32",
    "offer_fill_hover": "#1b5e20",
    "offer_fill_pressed": "#0f3d13",
    "on_offer": "#ffffff",
    "on_accent": "#ffffff",
    "on_accent_disabled": "#e8f5e9",
    "success": "#3cbb72",
    "success_tint": "rgba(60, 187, 114, 0.14)",
    "alert": "#f68f3c",
    "alert_tint": "rgba(246, 143, 60, 0.14)",
    "danger": "#ee5c61",
    "danger_tint": "rgba(238, 92, 97, 0.14)",
    "tooltip_bg": "#111214",
    "tooltip_text": "#f2f3f4",
    "tooltip_muted": "#a5a8ad",
    "tooltip_border": "#2e3033",
    "shadow_alpha": 0.34,
}


TAGS_LIGHT = {
    "neutral": ("#eef0f3", "#5b5f66"),
    "info": ("#e7f0fd", "#1f5fbf"),
    "success": ("#e6f4ea", "#1e7e3e"),
    "alert": ("#fdf3d8", "#946200"),
    "danger": ("#fdecec", "#c4302b"),
    "purple": ("#f0eafc", "#6b3fc4"),
}
TAGS_DARK = {
    "neutral": ("#2b2c2f", "#a5a8ad"),
    "info": ("rgba(90, 150, 240, 0.20)", "#8db7f5"),
    "success": ("rgba(60, 187, 114, 0.18)", "#6fd29a"),
    "alert": ("rgba(230, 180, 60, 0.18)", "#e8c26a"),
    "danger": ("rgba(238, 92, 97, 0.18)", "#f28b8f"),
    "purple": ("rgba(160, 120, 240, 0.20)", "#bea2f5"),
}



OVERLAY = {
    "code_bg": (128, 128, 128, 31),
    "code_block_bg": (128, 128, 128, 26),
    "code_block_border": (128, 128, 128, 50),
    "quote_bar": (128, 128, 128, 110),
    "rule": (128, 128, 128, 70),
    "table_line": (128, 128, 128, 60),
}






RADIUS_CHIP = 4
RADIUS_CONTROL = 8
RADIUS_CARD = 12
RADIUS_SHEET = 16




SPACE_TIGHT = 4
SPACE_CARD = 8
SPACE_OUTER = 12
SPACE_STAGE = 16
CARD_PADDING = 12
DIALOG_PADDING = 24



FONT_PROSE = 14
FONT_BASE = 13
FONT_BODY = 12
FONT_HINT = 11
FONT_MICRO = 10
LETTER_SPACING = -0.14





MOTION_HOVER_MS = 120
MOTION_FADE_MS = 150
MOTION_POP_MS = 160
MOTION_EXIT_MS = 120
MOTION_MOVE_MS = 240
MOTION_FOLD_MS = 300




EASE_ENTER = "OutQuint"
EASE_MOVE = "InOutQuart"




HEIGHT_BUTTON = 32
HEIGHT_BUTTON_SMALL = 28
HEIGHT_BUTTON_WIDE = 36
HEIGHT_ROW = 28
HEIGHT_CHIP = 24
HEIGHT_HIT = 24
HEIGHT_HEADER = 36
HEIGHT_ICON_BUTTON = 28


GLYPH = 16
GLYPH_ROW = 18
GLYPH_SMALL = 14



RADIUS_PILL = 16




DOCK_MARGIN = 12
DOCK_MARGIN_EMPTY = 16
DOCK_MIN_WIDTH = 320
MARK_HEADER = 24
MARK_HEADER_GAP = 8
MASCOT_HOME = 40
MASCOT_HOME_GAP = 16



FONT_HEADING = 17
FONT_TITLE = 21
FONT_FIGURE = 32


WEIGHT_MEDIUM = 500
WEIGHT_MEDIUM_WINDOWS_QT6 = 600
WEIGHT_TITLE = 600


MONO_FAMILY = "Consolas, 'DejaVu Sans Mono', Menlo, monospace"



MENU_PADDING = 4
MENU_ITEM_PADDING = (4, 8)



SHADOW = {
    "card": (6, 2, 0.06, 0.20),
    "raised": (10, 2, 0.08, 0.22),
    "overlay": (28, 8, 0.10, 0.34),
    "lift": (24, 3, 0.10, 0.40),
}
