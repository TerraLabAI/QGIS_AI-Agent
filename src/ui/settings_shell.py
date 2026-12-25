# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import math

from qgis.PyQt.QtCore import QLocale, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import settings_final as final
from . import tokens
from .cards_click import HIDDEN_FROM_AX, LabelButton, PressSurface, RowButtons
from .external_links import open_external_url
from .font_scale import apply_font_scale_to_tree, scale_px_length
from .icons import icon_for, pixmap_for
from .settings_pages import (
    CONTROL_PX,
    DANGER_GHOST_BTN_QSS,
    EDGE,
    FOCUS_RING,
    GHOST_BTN_QSS,
    INPUT_QSS,
    PAGE_TITLE_QSS,
    PRIMARY_BTN_QSS,
    RADIUS_CARD_PX,
    TEXTAREA_QSS,
    Page,
    SettingGroup,
    SettingRow,
    SkeletonRow,
    Switch,
    nav_qss,
)
from .shared import format_reset_date, icon_after_words, released_on
from .style import (
    CARD_PADDING,
    DARK_UI,
    DIALOG_PADDING,
    FONT_BASE,
    FONT_BODY,
    FONT_FIGURE,
    FONT_HINT,
    FONT_TITLE,
    HIT_PX,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_STAGE,
    SPACE_TIGHT,
    WEIGHT_MEDIUM,
    WEIGHT_TITLE,
    keyboard_ring,
)
from .trace_tools import feature_look, tag_tile
from .widgets import ElidedLabel, placeholder_ink, start_at_reading_edge

T = tokens.DARK if DARK_UI else tokens.LIGHT
TAGS = tokens.TAGS_DARK if DARK_UI else tokens.TAGS_LIGHT

_NAV_W, _ITEM_H = 228, 32

_ROW_PAD = (12, 12)

_INFO_PAGES = ("general", "usage", "privacy", "account")



_PEEK_ROOM_PX = 34
_PEEK_PAGES = ("account", "privacy")
_EXTRAS = ("shortcuts", "learn", "contact", "skills", "sources")
_NAV = (("general", "personalization", "tools"),
        ("usage", "account", "privacy"), _EXTRAS)

_FIELD_W = 248

_TEXT_BOX_H = 136

_INK, _INK2, _LINE = T["text_primary"], T["text_secondary"], T["border_default"]
_TITLE_QSS = f"font-size: {FONT_BASE}px; color: {_INK}; background: transparent;"
_VALUE_QSS = f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK}; background: transparent;"
_NOTE_QSS = f"font-size: {FONT_HINT}px; color: {_INK2}; background: transparent;"
_LINK_BTN_QSS = (
    f"QPushButton {{ background: transparent; border: none; color: {_INK2}; font-size: {FONT_HINT}px;"
    " padding: 4px 0; text-align: left; }"
    f"QPushButton:hover {{ color: {_INK}; text-decoration: underline; }}"
)
_UPGRADE_ROW_QSS = (
    f"QAbstractButton#shellUpgrade {{ background: transparent; border-radius: {RADIUS_CONTROL}px; }}"
    f"QAbstractButton#shellUpgrade:hover {{ background: {T['accent_tint']}; }}"
    f"QAbstractButton#shellUpgrade:pressed {{ background: {T['accent_tint_on']}; }}"
)


_CARD_QSS = (f"QFrame#settingsGroup {{ background: {T['surface_raised']};"
             f" border: 1px solid {EDGE}; border-radius: {RADIUS_CARD_PX}px; }}"
             "QFrame#settingsGroup > QFrame#settingsRow { border: none; background: transparent; }")
_INNER_QSS = ("QFrame#settingsGroup { background: transparent; border: none; border-radius: 0; }"
              "QFrame#settingsGroup > QFrame#settingsRow { border: none; background: transparent; }")
_DIVIDER_QSS = (f"QFrame {{ background: {_LINE}; border: none; margin: 0 {_ROW_PAD[0]}px;"
                " min-height: 1px; max-height: 1px; }")


def _count(value: int) -> str:


    return QLocale(QLocale().name()).toString(int(value))


def _tabular(label: QLabel) -> QLabel:


    tag = getattr(QFont, "Tag", None)
    if tag is not None:
        try:
            font = QFont(label.font())
            font.setFeature(tag("tnum"), 1)
            label.setFont(font)
        except (AttributeError, TypeError):
            pass
    return label


def _label(text: str, qss: str, parent: QWidget, wrap: bool = False) -> QLabel:
    label = QLabel(text, parent)
    label.setStyleSheet(qss)
    label.setWordWrap(wrap)
    return label


def _tag(text: str, kind: str, parent: QWidget) -> QLabel:
    bg, ink = TAGS[kind]
    label = QLabel(text, parent)
    label.setStyleSheet(f"background: {bg}; color: {ink}; border-radius: {RADIUS_CHIP}px; padding: 4px 8px;"
                        f" font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM};")
    return label



def _km2_text(value: float) -> str:


    places = 1 if value >= 1 else 2
    floored = math.floor(value * 10 ** places + 1e-9) / 10 ** places
    return f"{floored:.{places}f}".rstrip("0").rstrip(".") or "0"

class _Tile(PressSurface):


    def __init__(self, parent=None):
        super().__init__(parent, Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)



    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setDown(True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self.setDown(False)
        if released_on(self, event):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.setDown(False)
        super().leaveEvent(event)


class ShellMixin:




    def _build_shell(self, info: dict) -> None:
        self._usage_mascot = None
        self._right.setObjectName("settingsRight")
        self._right.setStyleSheet(f"QWidget#settingsRight {{ background: {T['surface_sunk']}; }}")
        self._page_rows: dict[str, int] = {}
        self._shell_subscriber = None
        self._moment = "none"
        self._nav_by_code = False
        self._viewed_page = ""

        built = {
            "general": ("lu.sliders-horizontal", self.tr("General"), self._build_general_page()),
            "personalization": ("lu.wand-sparkles", self.tr("Personalization"), self._build_personalization_page()),
            "usage": ("lu.gauge", self.tr("Usage"), self._build_usage_page()),
            "privacy": ("lu.shield", self.tr("Privacy"), self._build_privacy_page()),
            "account": ("lu.user", self.tr("Account"), self._build_account()),
            "shortcuts": ("lu.keyboard", self.tr("Keyboard shortcuts"), self._build_shortcuts()),
            "learn": ("lu.book-open", self.tr("Learn"), self._build_learn()),
            "tools": ("lu.wrench", self.tr("Tools"), self._build_tools_page()),
        }

        built["learn"][2].siblings.hide()
        for block_index, block in enumerate(_NAV):
            if block_index:
                self._add_separator()
            for key in block:
                if key in ("skills", "sources", "contact"):
                    glyph, label = {"skills": ("lu.scroll-text", self.tr("Skills")),
                                    "sources": ("lu.globe", self.tr("Data sources")),
                                    "contact": ("lu.message-circle", self.tr("Contact us"))}[key]
                    self._add_action(glyph, label, key)
                    self._nav.item(self._nav.count() - 1).setSizeHint(QSize(0, scale_px_length(_ITEM_H)))
                elif key in built:
                    self._add_shell_page(key, *built[key])
        self._account_row = self._page_rows["account"]
        self._nav.currentRowChanged.connect(self._on_shell_nav)

        self._landing_pending = True
        code = str(info.get("error_code") or "").strip().upper()
        if code in ("SIGNED_OUT", "INVALID_KEY"):
            self._land("account")
        else:
            known = self._plan_known_subscriber()
            if known is not None:
                self._land("general" if known else "usage")
            else:

                self._go("usage")
        self.set_account_info(info)
        self._dress()

        self.setFocus()

    @staticmethod
    def _plan_known_subscriber():

        from ..core import plan

        if "memory" not in getattr(plan, "_said", set()):
            return None
        return bool(plan.memory_allowed())

    def _go(self, key: str) -> None:
        row = self._page_rows.get(key)
        if row is None:
            return
        self._nav_by_code = True
        try:
            self._nav.setCurrentRow(row)
        finally:
            self._nav_by_code = False

    def open_on(self, key: str) -> None:


        from ..core.qt_compat import qt_deleted

        if key == "memory":
            self._land("personalization")
            QTimer.singleShot(200, lambda: None if qt_deleted(self) else self.open_memory_notes())
            return
        self._land(key)
        QTimer.singleShot(0, lambda: None if qt_deleted(self) else self._focus_first_card())

    def _focus_first_card(self) -> None:
        from .learn_page import LearnCard

        page = self._pages.currentWidget()
        cards = [card for card in page.findChildren(LearnCard) if card.isVisibleTo(page)] if page else []
        if cards:
            cards[0].setFocus(Qt.FocusReason.TabFocusReason)

    def _land(self, key: str) -> None:
        self._landing_pending = False
        self._go(key)

    def _on_shell_nav(self, _row: int) -> None:
        if not self._nav_by_code:
            self._landing_pending = False
        self._sync_upgrade_item()
        key = self._current_key()
        if key == "tools":
            self._tools_page.refresh()
        if key and key != self._viewed_page:
            self._viewed_page = key

            QTimer.singleShot(0, self._track_page_viewed)

        QTimer.singleShot(0, self._tab_in_reading_order)
        peek = getattr(self, "_privacy_peek", None)
        if peek is not None:
            from ..core.qt_compat import qt_deleted

            if key == "privacy":

                peek.mascot.set_mood("shy")
                peek._set_sink(0.0)
                QTimer.singleShot(250, lambda: None if qt_deleted(peek._anim) else peek.rest_at(0.22))
            else:
                peek.rest_at(0.0)

    def _track_page_viewed(self) -> None:

        from ..core import telemetry
        from ..core import telemetry_events as ev
        from ..core.qt_compat import qt_deleted

        if (qt_deleted(self) or self._viewed_page == ""
                or self._viewed_page == getattr(self, "_tracked_page", "")):
            return
        self._tracked_page = self._viewed_page
        telemetry.track(ev.SETTINGS_PAGE_VIEWED, {"page": self._viewed_page})

    def _current_key(self) -> str:
        row = self._nav.currentRow()
        for key, value in self._page_rows.items():
            if value == row:
                return key
        return ""

    def _sync_context_upsell(self) -> None:

        button = getattr(self, "_context_upsell_btn", None)
        from ..core.qt_compat import qt_deleted

        if button is None or qt_deleted(button):
            return
        self._shell_apply_plan(self._memory_locked())
        button.setText(self._offer_words(getattr(self, "_moment", "none")))

    def _sync_upgrade_item(self) -> None:

        self._sync_context_upsell()
        item = getattr(self, "_upgrade_item", None)
        if item is None:
            return
        moment = getattr(self, "_moment", "none")
        offers = self._shell_subscriber is False and moment not in ("payment_failed", "trial_running", "pro")
        if offers:

            trial = moment == "trial" or (moment == "out" and getattr(self, "trial_offered", False))
            words = self.tr("Try Pro free") if trial else self._offer_words(moment)
            self._upgrade_words.setText(words)
            item.setAccessibleName(words)
        key = self._current_key()
        on_page = key in ("usage", "general", "account") or (key == "personalization" and self._memory_locked())
        item.setVisible(offers and not on_page)

    def _build_shell_sidebar(self) -> QFrame:
        side = QFrame(self)
        side.setObjectName("settingsSidebar")
        side.setStyleSheet(
            f"QFrame#settingsSidebar {{ background: {T['surface_page']}; border: none;"
            f" border-right: 1px solid {_LINE}; }}"
            "QFrame#settingsSidebar QLabel { background: transparent; border: none; }")
        side.setFixedWidth(scale_px_length(_NAV_W))
        col = QVBoxLayout(side)
        col.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        col.setSpacing(SPACE_OUTER)
        self._nav = QListWidget(side)

        self._nav_buttons = RowButtons(self._nav, side, self._nav.setCurrentIndex)
        self._nav.setStyleSheet(
            nav_qss(HIDDEN_FROM_AX).replace(f"padding: {SPACE_TIGHT}px {SPACE_CARD}px; font-size", "padding: 0; "
                                                                                                   "font-size", 1))
        self._nav.setIconSize(QSize(16, 16))
        self._nav.setFrameShape(QFrame.Shape.NoFrame)
        self._nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._nav.setFocusPolicy(Qt.FocusPolicy.TabFocus)


        self._nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._nav.setCursor(Qt.CursorShape.PointingHandCursor)
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        self._page_row = 0
        col.addWidget(self._nav, 1)


        self._upgrade_item = _Tile(side)
        self._upgrade_item.setObjectName("shellUpgrade")
        self._upgrade_item.setStyleSheet(_UPGRADE_ROW_QSS)
        self._upgrade_item.setAccessibleName(self.tr("Upgrade to Pro"))
        self._upgrade_item.clicked.connect(lambda _checked=False: self._on_upgrade("nav"))
        line = QHBoxLayout(self._upgrade_item)
        line.setContentsMargins(SPACE_CARD, SPACE_CARD, SPACE_CARD, SPACE_CARD)
        line.setSpacing(SPACE_CARD)
        glyph = QLabel(self._upgrade_item)
        glyph.setPixmap(pixmap_for(glyph, "lu.zap", 16, QColor(T["accent_text"])))
        line.addWidget(glyph)
        words = self._upgrade_words = QLabel(self.tr("Upgrade to Pro"), self._upgrade_item)
        words.setWordWrap(True)
        words.setStyleSheet(f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {T['accent_text']};")
        line.addWidget(words, 1)
        for child in (glyph, words):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        keep = self._upgrade_item.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self._upgrade_item.setSizePolicy(keep)
        self._upgrade_item.hide()
        col.addWidget(self._upgrade_item)
        from ..core.served_state import get_privacy_url, get_terms_url


        legal = QWidget(side)
        legal_line = QHBoxLayout(legal)
        legal_line.setContentsMargins(SPACE_CARD, 0, SPACE_CARD, 0)
        legal_line.setSpacing(0)
        small = f"font-size: {FONT_HINT}px; color: {_INK2}; background: transparent;"
        for index, (words, url) in enumerate(((self.tr("Terms"), get_terms_url()),
                                              (self.tr("Privacy"), get_privacy_url()))):
            if index:
                legal_line.addWidget(_label("\u00a0\u00b7\u00a0", small, legal))
            link = LabelButton(_label(words, small, legal), legal, Qt.FocusPolicy.TabFocus)
            link.setMinimumHeight(scale_px_length(HIT_PX))
            link.setAccessibleName(words)
            link.clicked.connect(lambda _checked=False, url=url: open_external_url(str(url), parent=self))
            legal_line.addWidget(link)
        legal_line.addStretch(1)
        col.addWidget(legal)
        return side

    def _add_shell_page(self, key: str, glyph: str, label: str, page: QWidget) -> None:
        self._page_rows[key] = self._nav.count()
        page.setObjectName(f"settingsPage_{key}")
        self._add_page(glyph, label, page)
        self._nav.item(self._nav.count() - 1).setSizeHint(QSize(0, scale_px_length(_ITEM_H)))

    def _open_page(self, key: str) -> None:
        row = self._page_rows.get(key)
        if row is not None:
            self._nav.setCurrentRow(row)



    def _dress(self) -> None:


        px, py = _ROW_PAD
        title_qss = PAGE_TITLE_QSS
        for page in self._pages.findChildren(Page):
            page.title_label.setStyleSheet(title_qss)
            page.layout().itemAt(0).layout().setContentsMargins(
                DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING, CARD_PADDING)
            peeks = page.objectName() in (f"settingsPage_{key}" for key in _PEEK_PAGES)
            page.body.setContentsMargins(28, scale_px_length(_PEEK_ROOM_PX) if peeks else 0, 28, DIALOG_PADDING)
            page.body.setSpacing(SPACE_OUTER)
        for group in self._pages.findChildren(QFrame, "settingsGroup"):
            if group.property("shellOwn"):
                continue
            nested = self._inside_group(group)
            group.setStyleSheet(_INNER_QSS if nested else _CARD_QSS)
            col = group.layout()
            if not nested:
                col.setContentsMargins(SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT)
                final.lift(group)
            for i in range(col.count()):
                widget = col.itemAt(i).widget()

                if widget is not None and type(widget) is QFrame and not widget.objectName():
                    widget.setStyleSheet(_DIVIDER_QSS)
        for row in self._pages.findChildren(QFrame, "settingsRow"):
            if row.layout() is not None and not row.property("shellFixedPad"):
                row.layout().setContentsMargins(px, py, px, py)
        for title in self._pages.findChildren(QLabel, "settingsGroupTitle"):
            title.setStyleSheet(f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK}; background: "
                                "transparent;")
            title.setContentsMargins(SPACE_TIGHT, CARD_PADDING, 0, 0)
        for button in self.findChildren(QPushButton):
            if button.property("shellFocus"):
                continue
            button.setProperty("shellFocus", True)

            keyboard_ring(button)
            qss = button.styleSheet()
            if qss and final.UPGRADE_FILL in qss:

                ring = f'QPushButton[ring="true"]:focus {{ border: 2px solid {final.FOCUS_RING_ON_FILL};'
                button.setStyleSheet(qss + ring + " padding: 8px 16px; }")
            elif qss and ":focus" not in qss:
                button.setStyleSheet(qss.replace("border: none;", "border: 1px solid transparent;", 1)
                                     + f'QPushButton[ring="true"]:focus {{ border: 1px solid {FOCUS_RING}; }}')
            if qss in (PRIMARY_BTN_QSS, GHOST_BTN_QSS, DANGER_GHOST_BTN_QSS):
                button.setFixedHeight(scale_px_length(CONTROL_PX))

        for field in self._pages.findChildren(QComboBox) + self._pages.findChildren(QLineEdit):
            field.setFixedHeight(scale_px_length(CONTROL_PX))
        self._row_infos()

        apply_font_scale_to_tree(self)
        self._tab_in_reading_order()

    def _tab_in_reading_order(self) -> None:


        from ..core.qt_compat import qt_deleted

        if qt_deleted(self):
            return
        tab = Qt.FocusPolicy.TabFocus
        for page in self._pages.findChildren(Page):
            stops = []
            for w in page.findChildren(QWidget):
                policy = w.focusPolicy()
                if (policy == tab or policy == Qt.FocusPolicy.StrongFocus or policy == Qt.FocusPolicy.WheelFocus) \
                        and w.isVisibleTo(page) and w.isEnabled() and w.focusProxy() is None:
                    centre = w.mapTo(page, w.rect().center())
                    stops.append((centre.y() // scale_px_length(14), centre.x(), w))
            stops.sort(key=lambda stop: (stop[0], stop[1]))
            for before, after in zip(stops, stops[1:]):
                QWidget.setTabOrder(before[2], after[2])

    def _row_infos(self) -> None:




        cards_with_info = set()
        for key in _INFO_PAGES:
            row_index = self._page_rows.get(key)
            if row_index is None:
                continue
            data = self._nav.item(row_index).data(Qt.ItemDataRole.UserRole)
            page = self._pages.widget(data) if isinstance(data, int) else None
            if page is None:
                continue
            for row in page.findChildren(SettingRow):
                if row.property("keepNote") or hasattr(row, "_final_info"):
                    continue
                words = row.layout().itemAt(0).layout()
                if words is None:
                    continue
                card = row.parentWidget()
                while card is not None and card.objectName() != "settingsGroup":
                    card = card.parentWidget()
                if card is not None and id(card) in cards_with_info:
                    row._final_info = False
                    row._final_watch = final.NoteToInfo(row.note_label, None, row.title_label)
                    continue
                if card is not None and row.note_label.text():
                    cards_with_info.add(id(card))
                info = final.InfoButton(row, row.note_label.text(), row.title_label.text())
                words.removeWidget(row.title_label)
                line = QHBoxLayout()
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(SPACE_CARD)
                line.addWidget(row.title_label)
                line.addWidget(info, 0, Qt.AlignmentFlag.AlignVCenter)
                line.addStretch(1)
                words.insertLayout(0, line)
                row._final_info = info
                row._final_watch = final.NoteToInfo(row.note_label, info)

    def _inside_group(self, widget: QWidget) -> bool:
        parent = widget.parentWidget()
        while parent is not None and parent is not self:
            if parent.objectName() == "settingsGroup":
                return True
            parent = parent.parentWidget()
        return False



    def _btn(self, text: str, qss: str, slot, parent: QWidget) -> QPushButton:
        button = QPushButton(text, parent)
        button.setStyleSheet(qss)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _avatar(self, parent: QWidget, email: str, d: int, account: dict | None = None) -> QLabel:
        d = scale_px_length(d)
        has_initial = bool(email and email != "-")
        avatar = QLabel(email[:1].upper() if has_initial else "", parent)
        avatar.setFixedSize(d, d)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet(f"background: {T['accent_tint_on']}; color: {T['accent_text']};"
                             f" border-radius: {d // 2}px; font-size: {max(13, d * 2 // 5)}px; font-weight: "
                             f"{WEIGHT_MEDIUM};")
        if not has_initial:
            avatar.setPixmap(pixmap_for(avatar, "lu.user", max(14, d // 2), QColor(T["accent_text"])))
        self._avatar_label = avatar
        if account:
            self._show_account_picture(account.get("avatar_url"), d)
        return avatar

    def _row_frame(self, parent: QWidget, vertical: bool = True):
        row = QFrame(parent)
        row.setObjectName("settingsRow")
        row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        lay = QVBoxLayout(row) if vertical else QHBoxLayout(row)
        lay.setSpacing(SPACE_OUTER)
        return row, lay

    def _plan_note(self, plan) -> str:
        if plan.is_subscriber:
            return self.tr("Commercial use included")
        return self.tr("Personal, non-commercial use")

    def _task_definition(self) -> str:
        return self.tr("One task is one message, however many steps it takes. Tasks that fail on our side are given "
                       "back.")

    def _plan_moment(self, plan, left, limit) -> str:

        from ..core.plan_moment import moment
        from ..core.served_state import get_payment_failed

        return moment(getattr(self, "offer_kind", "none"), plan.is_subscriber, left, limit,
                      payment_failed=not plan.is_subscriber and bool(get_payment_failed()),
                      trial_ends_on=plan.trial_ends_on)

    def _offer_words(self, moment: str) -> str:

        from ..core.served_state import offer_text

        if moment == "payment_failed":
            from ..core.served_state import get_payment_failed
            from .quota_card import payment_cta

            issue = get_payment_failed() or {}
            return payment_cta(issue.get("amount", ""), bool(issue.get("declined")))
        if moment == "trial" or (moment == "out" and getattr(self, "trial_offered", False)):
            days = getattr(self, "trial_days", 7)
            if days == 1:
                return offer_text("plan.trial.button.one", self.tr("Try Pro free for 1 day"))
            return offer_text("plan.trial.button", self.tr("Try Pro free for {n} days"),
                              n=_count(days), days=_count(days))
        if moment == "return":
            return offer_text("plan.return.button", self.tr("Come back to Pro"))
        return offer_text("plan.upgrade.button", self.tr("Get Pro"))

    def _price_note(self, moment: str) -> str:

        from ..core.served_state import get_pro_price, get_pro_price_excludes_tax, offer_text

        price = get_pro_price()
        excl = bool(price) and get_pro_price_excludes_tax()
        trial = moment == "trial" or (moment == "out" and getattr(self, "trial_offered", False))
        if trial:
            from ..core.served_state import get_student_offer
            from .quota_card import trial_reassurance

            if (get_student_offer() or {}).get("applied"):
                return trial_reassurance()
            if not price:
                return self.tr("Cancel anytime before it ends.")
            if excl:
                return offer_text("plan.trial.info.excl_vat",
                                  self.tr("Then {price}/month excl. VAT. Cancel anytime."), price=price)
            return offer_text("plan.trial.info", self.tr("Then {price}/month. Cancel anytime."), price=price)
        if moment == "return" and price:
            if excl:
                return offer_text("plan.return.info.excl_vat",
                                  self.tr("{price}/month excl. VAT. Cancel anytime."), price=price)
            return offer_text("plan.return.info", self.tr("{price}/month. Cancel anytime."), price=price)
        return ""

    def _plan_action(self, plan, parent: QWidget, surface: str, moment: str = "none") -> QPushButton:
        if plan.is_subscriber:
            from ..core.served_state import offer_text

            button = self._btn(offer_text("plan.manage.button", self.tr("Manage plan")), GHOST_BTN_QSS,
                               lambda: self._open_dashboard(), parent)
            button.setToolTip(self.tr("Your plan, payment method and invoices, on terra-lab.ai."))
            return button
        return self._btn(self._offer_words(moment), final.UPGRADE_QSS, lambda: self._on_upgrade(surface), parent)



    def _build_usage_page(self) -> Page:
        page = Page(self.tr("Usage"), self.tr("Your plan and the tasks you used this month."), self)
        self._usage_page = page
        self._usage_box = QWidget(page)
        self._usage_col = QVBoxLayout(self._usage_box)
        self._usage_col.setContentsMargins(0, 0, 0, 0)
        self._usage_col.setSpacing(SPACE_OUTER)
        page.add(self._usage_box)
        return page

    def _clear_usage(self) -> None:
        old = getattr(self, "_usage_mascot", None)
        if old is not None:
            old.mascot.hide()
            old.mascot.deleteLater()
            old.deleteLater()
            self._usage_mascot = None
        self._usage_col.setContentsMargins(0, 0, 0, 0)
        while self._usage_col.count():
            item = self._usage_col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _fill_usage(self, plan, plan_name: str, state: str = "loaded") -> None:
        self._clear_usage()
        box = self._usage_box
        if plan is None:
            if state == "signed_out":
                self._usage_col.addWidget(self._signed_out_row(box))
            else:
                group = SettingGroup(box)
                if state == "loading":

                    for spoken in (self.tr("Loading your plan..."), self.tr("Loading your tasks...")):
                        group.add_row(SkeletonRow(group, spoken))
                else:
                    retry = self._btn(self.tr("Retry"), GHOST_BTN_QSS, self.reload_account, group)
                    group.add_row(SettingRow(self.tr("Could not load your usage"),
                                             self.tr("Your tasks are counted on our side; nothing is lost."),
                                             retry, group))
                self._usage_col.addWidget(group)
            self._shell_subscriber = None
            self._moment = "none"
            self._sync_upgrade_item()
            return
        subscriber = plan.is_subscriber
        upgraded = self._shell_subscriber is False and subscriber
        self._shell_subscriber = subscriber
        if self._landing_pending:
            self._land("general" if subscriber else "usage")
        used = max(0, int(plan.used)) if plan.used is not None else None
        limit = plan.limit if plan.limit and plan.limit > 0 else None
        self._usage_card_for(plan, plan_name, used, limit, format_reset_date(plan.reset_iso or ""))
        if upgraded:
            self._celebrate()
        self._sync_upgrade_item()

    def _usage_card_for(self, plan, plan_name, used, limit, reset) -> None:

        box = self._usage_box
        group = SettingGroup(box)
        left = max(0, limit - used) if used is not None and limit is not None else None
        moment = self._moment = self._plan_moment(plan, left, limit)
        tint = {"payment_failed": "danger", "out": "alert"}.get(moment)
        row, col = self._row_frame(group)
        row.setProperty("shellFixedPad", True)
        col.setContentsMargins(SPACE_STAGE, CARD_PADDING, SPACE_STAGE, SPACE_STAGE)
        col.setSpacing(SPACE_OUTER)
        head = QHBoxLayout()
        head.setSpacing(SPACE_CARD)
        head.addWidget(_tag(plan_name, "success" if plan.is_subscriber else "neutral", row), 0,
                       Qt.AlignmentFlag.AlignVCenter)

        about = [self._plan_note(plan) + ".", self._task_definition(), self._price_note(moment)]
        head.addWidget(final.InfoButton(row, " ".join(part for part in about if part), plan_name), 0,
                       Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        action = self._plan_action(plan, row, "usage", moment)
        head.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addLayout(head)
        said = self._moment_lines(plan, moment, left, limit, reset)
        if said is not None:
            lines = QVBoxLayout()
            lines.setSpacing(SPACE_TIGHT)
            head_color = T[tint] if tint else _INK
            lines.addWidget(_tabular(_label(said[0], f"font-size: {FONT_TITLE}px; font-weight: {WEIGHT_TITLE}; color: "
                                                     f"{head_color};"
                                                     " background: transparent; letter-spacing: -0.3px;",
                                            row, wrap=True)))
            if said[1]:
                lines.addWidget(_tabular(_label(said[1], f"font-size: {FONT_BASE}px; color: {_INK2};"
                                                         " background: transparent;", row, wrap=True)))
            col.addLayout(lines)
        bar = None
        if left is not None:
            if said is None:
                figure = QHBoxLayout()
                figure.setSpacing(SPACE_CARD)
                figure.addWidget(_tabular(_label(
                    self.tr("{n} tasks left").format(n=_count(left)) if left != 1
                    else self.tr("1 task left"),
                    f"font-size: {FONT_FIGURE}px; font-weight: {WEIGHT_TITLE}; color: {_INK}; background: transparent;"
                    " letter-spacing: -0.5px;", row)), 0, Qt.AlignmentFlag.AlignBottom)
                figure.addWidget(_tabular(_label(
                    self.tr("of {limit} this month").format(limit=_count(limit)),
                    f"font-size: {FONT_BASE}px; color: {_INK2}; background: transparent;"
                    " padding-bottom: 4px;", row)), 0, Qt.AlignmentFlag.AlignBottom)
                figure.addStretch(1)
                col.addLayout(figure)
            meter = QVBoxLayout()
            meter.setSpacing(SPACE_CARD)
            title = QHBoxLayout()
            title.setSpacing(SPACE_CARD)
            title.addWidget(_label(self.tr("Monthly tasks"), f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; "
                                                             f"color: {_INK};"
                                                             " background: transparent;", row))
            title.addStretch(1)
            meter.addLayout(title)
            small = QHBoxLayout()
            days = final.days_until(plan.reset_iso or "")

            if days is None or moment == "trial_running" or (moment == "out" and left == 0 and reset):
                when = ""
            elif final.reset_is_today(plan.reset_iso or ""):
                when = self.tr("Resets today")
            elif days <= 1:
                when = self.tr("Resets tomorrow")
            else:
                when = self.tr("Resets in {n} days").format(n=_count(days))
            reset_label = _tabular(_label(when, f"font-size: {FONT_HINT}px; color: "
                                                f"{T['alert'] if left == 0 else _INK2};"
                                                " background: transparent;", row))
            reset_label.setToolTip(reset)
            small.addWidget(reset_label)
            small.addStretch(1)
            meter.addLayout(small)
            bar = final.UsageBar(row, left, limit)
            meter.addWidget(bar)
            col.addLayout(meter)
        others = self._other_capabilities(plan, row)
        if others is not None:
            col.addWidget(others)
        group.add_row(row)
        student = None if moment in ("payment_failed", "trial_running") else self._student_row(group)
        if student is not None:
            group.add_row(student)
        yearly = self._yearly_row(group) if moment in ("pro", "trial_running") else None
        if yearly is not None:
            group.add_row(yearly)
        self._usage_col.addWidget(group)
        foot = QWidget(box)
        line = QHBoxLayout(foot)
        line.setContentsMargins(_ROW_PAD[0] + 4, SPACE_TIGHT, 0, 0)
        details = self._btn(self.tr("See usage") + " · terra-lab.ai", _LINK_BTN_QSS,
                            self._open_usage_details, foot)
        details.setIcon(icon_for(self, "lu.external-link", 11, QColor(_INK2)))
        icon_after_words(details)
        line.addWidget(details)
        line.addStretch(1)
        self._usage_col.addWidget(foot)
        self._usage_card = group
        self._usage_col.setContentsMargins(0, scale_px_length(DIALOG_PADDING), 0, 0)
        self._usage_mascot = final.Peek(box, group, self._store, 36, at=0.76)
        self._usage_mascot.mascot.set_mood("sleep" if moment == "out" else final.quota_mood(left, limit))
        self._usage_moments(plan, left, limit, action, bar)
        self._last_usage = (plan.is_subscriber, left)

    def _other_capabilities(self, plan, row) -> QWidget | None:


        rows = []
        limit = getattr(plan, "images_limit", None)
        if limit is not None and limit > 0:
            left = max(0, limit - max(0, int(plan.images_used or 0)))
            rows.append(("generate_image", left, limit,
                         self.tr("{left} of {limit}").format(left=_count(left), limit=_count(limit))))
        km2 = getattr(plan, "detection_limit_km2", None)
        if km2 is not None and km2 > 0:
            left_km2 = max(0.0, km2 - max(0.0, float(plan.detection_used_km2 or 0)))
            rows.append(("segment_objects", left_km2, km2,
                         self.tr("{left} of {limit} km²").format(left=_km2_text(left_km2), limit=_km2_text(km2))))
        if not rows:
            return None
        box = QWidget(row)
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        rule = QFrame(box)
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {T['border_weak']}; border: none;")
        col.addWidget(rule)
        col.addSpacing(SPACE_OUTER)
        col.addWidget(_label(self.tr("Other capabilities"),
                             f"font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; color: {T['text_tertiary']};"
                             " background: transparent;", box))
        for index, (tool, left, limit, text) in enumerate(rows):
            col.addSpacing(SPACE_TIGHT if index == 0 else SPACE_OUTER)
            line = QHBoxLayout()
            line.setSpacing(scale_px_length(8))
            glyph, tone, name = feature_look(tool)
            line.addWidget(tag_tile(box, 20, glyph, tone), 0, Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(_label(name, f"font-size: {FONT_BODY}px; color: {_INK}; background: transparent;", box),
                           0, Qt.AlignmentFlag.AlignVCenter)
            line.addStretch(1)
            line.addWidget(_tabular(_label(text, f"font-size: {FONT_BODY}px; color: {_INK2}; background: transparent;",
                                           box)), 0, Qt.AlignmentFlag.AlignVCenter)
            col.addLayout(line)
            col.addSpacing(SPACE_TIGHT + 2)

            scale = 1 if isinstance(limit, int) else 100
            col.addWidget(final.UsageBar(box, round(left * scale), round(limit * scale), thickness=2))
        return box

    def _moment_lines(self, plan, moment, left, limit, reset) -> tuple[str, str] | None:

        from ..core.served_state import get_payment_failed, offer_text

        if moment == "payment_failed":
            info = get_payment_failed() or {}
            if info.get("declined"):
                return (offer_text("declined.title", self.tr("Card declined")),
                        offer_text("declined.note", self.tr("Your trial did not start. You were not charged.")))
            amount = info.get("amount") or ""
            note = offer_text("payment.note", self.tr("Pro is paused until payment goes through."))
            return (offer_text("plan.failed.title", self.tr("Payment failed")),
                    self.tr("{amount} due.").format(amount=amount) + " " + note if amount else note)
        if moment == "trial_running":
            days = final.days_until(plan.trial_ends_on or "")
            date = format_reset_date(plan.trial_ends_on or "")
            if days is None:
                return None
            title = (offer_text("plan.trialing.title.one", self.tr("Pro trial: 1 day left")) if days <= 1
                     else offer_text("plan.trialing.title.many", self.tr("Pro trial: {n} days left"), n=_count(days)))
            return title, offer_text("plan.trialing.ends", self.tr("Ends on {date}"), date=date) if date else ""
        if moment == "out" and left is not None:
            if left == 0:
                title = (offer_text("plan.out.title", self.tr("Monthly limit reached, resets {date}"), date=reset)
                         if reset else self.tr("You're out of tasks this month"))
            elif left == 1:
                title = offer_text("plan.low.title.one", self.tr("1 task left this month"))
            else:
                title = offer_text("plan.low.title.many", self.tr("{n} tasks left this month"),
                                   n=_count(left))
            return title, self.tr("{used} of {limit} used").format(used=_count(limit - left),
                                                                    limit=_count(limit))
        return None

    def _usage_moments(self, plan, left, limit, action, bar) -> None:



        from ..core.qt_compat import qt_deleted
        from .memory_mascot import HoverWatch

        mark = self._usage_mascot.mascot

        if not plan.is_subscriber and self._moment != "payment_failed":
            def lean():
                mark.hover("hope", action)
                mark.nudge(260)

            self._usage_lean = HoverWatch(action, lean, lambda: mark.hover(None))
        before = getattr(self, "_last_usage", None)
        if before is not None and before[0] == plan.is_subscriber and None not in (before[1], left):
            if left < before[1] and bar is not None:
                mark.look_at(bar)
                mark.react("nod", 0.5)
                QTimer.singleShot(1200, lambda: None if qt_deleted(mark) else mark.look_at(None))
            elif left > before[1]:
                mark.burst("happy", 1400)
                mark.react("stretch", 0.8)
        elif before is None and left is not None and left == limit and not getattr(self, "_fresh_seen", False):
            self._fresh_seen = True
            mark.burst("happy", 1600)
            mark.react("stretch", 0.9)

    def _celebrate(self) -> None:

        if self._usage_mascot is None:
            return
        mark = self._usage_mascot.mascot
        mark.stir()
        mark.burst("happy", 2200)
        mark.react("jump", 1.0)

    def _open_usage_details(self) -> None:
        from ..core.served_state import get_dashboard_url

        if self.receivers(self.usage_details_requested):
            self.usage_details_requested.emit()
        else:
            open_external_url(get_dashboard_url(), parent=self)

    def _build_tools_page(self):
        from .settings_tools import ToolsPage

        self._tools_page = ToolsPage(self, dress=self._dress)
        self._tools_page.example_opened.connect(self._open_example_case)
        self._tools_page.examples_requested.connect(self._open_filtered_examples)
        self._tools_page.prompt_chosen.connect(self._on_library_prompt)
        return self._tools_page



    def _shell_account(self, account: dict, email: str, plan_name: str, plan=None) -> None:


        box = self._account_box
        who = SettingGroup(box)
        row, line = self._row_frame(who, vertical=False)
        line.setSpacing(SPACE_OUTER)
        line.addWidget(self._avatar(row, email, 36, account), 0, Qt.AlignmentFlag.AlignVCenter)
        mail = ElidedLabel(email, row, Qt.TextElideMode.ElideMiddle)
        mail.setStyleSheet(f"font-size: {FONT_BASE}px; color: {_INK}; background: transparent;")
        line.addWidget(mail, 1)
        line.addWidget(self._btn(self.tr("Sign out"), GHOST_BTN_QSS, self._on_sign_out, row), 0,
                       Qt.AlignmentFlag.AlignVCenter)
        who.add_row(row)
        if plan is None:
            go = self._btn(self.tr("See usage"), GHOST_BTN_QSS, lambda: self._open_page("usage"), who)
            note = plan_name
        else:
            used = max(0, int(plan.used)) if plan.used is not None else None
            limit = plan.limit if plan.limit and plan.limit > 0 else None
            left = max(0, limit - used) if used is not None and limit is not None else None
            moment = self._plan_moment(plan, left, limit)
            go = self._plan_action(plan, who, "account", moment)
            price = self._price_note(moment)
            if price:

                pair = QWidget(who)
                both = QHBoxLayout(pair)
                both.setContentsMargins(0, 0, 0, 0)
                both.setSpacing(SPACE_CARD)
                go.setParent(pair)
                both.addWidget(final.InfoButton(pair, price, go.text()), 0, Qt.AlignmentFlag.AlignVCenter)
                both.addWidget(go, 0, Qt.AlignmentFlag.AlignVCenter)
                go = pair
            note = self._plan_line(plan, plan_name, moment)
        plan_row = SettingRow(self.tr("Plan"), note, go, who)
        plan_row.setProperty("keepNote", True)
        who.add_row(plan_row)
        self._account_col.addWidget(who)
        old = getattr(self, "_account_peek", None)
        if old is not None:
            old.mascot.hide()
            old.mascot.deleteLater()
            old.deleteLater()


        self._account_peek = final.Peek(box.parentWidget(), who, self._store, 30, at=0.14, perched=True)

    def _plan_line(self, plan, plan_name: str, moment: str) -> str:

        from ..core.served_state import offer_text

        if moment == "payment_failed":
            return offer_text("plan.failed.title", self.tr("Payment failed"))
        if moment == "trial_running":
            date = format_reset_date(plan.trial_ends_on or "")
            return self.tr("Pro trial, ends {date}").format(date=date) if date else self.tr("Pro trial")


        ends = format_reset_date(plan.ends_on or "") if moment == "pro" else ""
        return f"{plan_name} · " + self.tr("Ends on {date}").format(date=ends) if ends else plan_name

    def _shell_after_account(self) -> None:

        state = self._account_state
        if state != "loaded":
            self._fill_usage(None, "", state)
        signed_out = state == "signed_out"
        danger = getattr(self, "_delete_account_row", None)
        if danger is not None:
            danger.parentWidget().setVisible(not signed_out)

    def _signed_out_row(self, parent: QWidget) -> QWidget:

        group = SettingGroup(parent)
        group.add_row(SettingRow(self.tr("Sign in to see your plan and tasks"),
                                 self.tr("Everything else here works without an account."),
                                 self._btn(self.tr("Sign in"), PRIMARY_BTN_QSS, self._on_sign_in, group), group))
        return group



    def _build_general_page(self) -> Page:

        page = Page(self.tr("General"), self.tr("How it looks and how it reaches you."), self)
        self._answer_rows = self._build_answers(page)
        self._sync_language_combo()

        self._language_combo.setMinimumWidth(scale_px_length(150))
        self._language_combo.setMaximumWidth(scale_px_length(_FIELD_W))
        first = SettingGroup(page)
        first.add_row(self._answer_rows["language"])
        first.add_row(self._answer_rows["style"])
        self._suggest_switch = Switch(first, self._store.suggestions_enabled)
        self._suggest_switch.toggled.connect(self._on_suggest_switch)
        first.add_row(SettingRow(self.tr("Typing suggestions"),
                                 self.tr("Tab accepts the suggestion. Your text and layer names are sent, never "
                                         "stored."),
                                 self._suggest_switch, first))
        page.add(first)
        self._add_notifications(page)
        reset = SettingGroup(page)
        reset.add_row(SettingRow(
            self.tr("Reset settings"),
            self.tr("Language, response style, suggestions and notifications go back to their defaults."),
            self._btn(self.tr("Reset"), GHOST_BTN_QSS, self._on_reset_preferences, reset), reset))
        page.add(reset)
        return page

    def _on_reset_preferences(self) -> None:
        from .confirm_dialog import ask_confirm

        if not ask_confirm(
                self, title=self.tr("Reset settings?"),
                note=self.tr("Language, response style, suggestions and notifications go back to their defaults."),
                confirm_text=self.tr("Reset"), glyph="lu.rotate-ccw",
                object_name="resetSettingsConfirm"):
            return
        self._store.reset_preferences()
        self._sync_language_combo()
        self._style_segments.set_value(self._store.reply_style)
        self._suggest_switch.blockSignals(True)
        self._suggest_switch.setChecked(self._store.suggestions_enabled)
        self._suggest_switch.blockSignals(False)

        self._notify_switch.setChecked(self._store.notify_mode != "off")
        for picker, key in zip(self._sound_rows, ("notify_sound_waiting", "notify_sound_finished")):
            combo = picker.findChild(QComboBox)
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(getattr(self._store, key))))
            combo.blockSignals(False)
        self._sync_sounds_summary()
        self._sync_notify_rows()
        self._show_saved()
        self._emit_profile()

    def _build_privacy_page(self) -> Page:
        page = Page(self.tr("Privacy"), self.tr("What leaves this computer, and for how long."), self)
        group = self._build_privacy_group(page)
        page.add(group)
        self._privacy_peek = final.Peek(group.parentWidget(), group, self._store, 30, at=0.5)
        self._add_data_location(page)
        return page

    def _add_data_location(self, page: Page) -> None:






        from ..core.plan import org_eu_only, org_zero_retention

        page.add_group_title(self.tr("Where your data lives"))
        group = SettingGroup(page)

        def value(text: str, flag: bool = False) -> QWidget:
            box = QWidget(group)
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(SPACE_CARD)
            if flag:
                row.addWidget(final.EuFlag(box), 0, Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(_label(text, _VALUE_QSS, box))
            return box

        hosting = (self.tr("All AI processing stays in the EU.") if org_eu_only() else
                   self.tr("Your conversations, files and account are stored in the EU. "
                           "Some AI processing may take place outside the EU."))
        if org_zero_retention():
            hosting += " " + self.tr(
                "Your organisation keeps no AI Agent chat history at TerraLab: chats stay on this computer.")
        group.add_row(SettingRow(self.tr("Hosting"), hosting,
                                 value(self.tr("European Union"), flag=True), group))
        group.add_row(SettingRow(self.tr("Company"), "", value(self.tr("TerraLab, France")), group))
        group.add_row(SettingRow(
            self.tr("Data questions?"), "",
            self._btn(self.tr("Contact us"), GHOST_BTN_QSS, lambda: self._on_help("contact"), group), group))
        page.add(group)

    def _build_privacy_group(self, page: Page) -> SettingGroup:


        from .settings_retention import RetentionRow

        group = SettingGroup(page)
        self._improve_switch = Switch(group, self._help_improve_on())
        self._improve_switch.toggled.connect(self._on_help_improve_toggled)
        self._improve_row = SettingRow(self.tr("Help improve AI Agent"),
                                       self.tr("Your usage and chats help us fix bugs. Turn it off anytime."),
                                       self._improve_switch, group)
        self._improve_row.setToolTip(self._improve_tip(False))
        group.add_row(self._improve_row)
        self._retention = RetentionRow(self, group)
        group.add_row(self._retention.row)
        divider = group.layout().itemAt(group.layout().count() - 2)
        self._retention.divider = divider.widget() if divider is not None else None
        self._retention.load()
        if self._chat_open:

            self._export_row = SettingRow(
                self.tr("Export this chat"),
                self.tr("Every step with its settings and code, as a Markdown file and a Python script."),
                self._btn(self.tr("Export…"), GHOST_BTN_QSS, self.export_chat_requested.emit, group), group)
            self._export_row.setProperty("keepNote", True)
            group.add_row(self._export_row)
        return group

    def show_chat_exported(self, paths: list, error: str = "") -> None:

        import os

        row = getattr(self, "_export_row", None)
        if row is None:
            return
        if error:
            row.set_note(self.tr("Could not save: {error}").format(error=error))
        elif paths:
            row.set_note(self.tr("Saved: {files}").format(files=", ".join(os.path.basename(p) for p in paths)))

    def _add_notifications(self, page: Page) -> None:

        page.add_group_title(self.tr("Notifications"))
        main = SettingGroup(page)
        self._sound_rows = []
        self._notify_switch = Switch(main, self._store.notify_mode != "off")
        self._notify_switch.toggled.connect(self._on_notify_switch)

        notify_row = SettingRow(self.tr("Desktop notifications"),
                                self.tr("When QGIS is in the background and a run finishes or needs you."),
                                self._notify_switch, main)
        notify_row.setProperty("keepNote", True)
        main.add_row(notify_row)
        self._sounds_group = SettingGroup(page)
        pickers = []
        for key, title, note in (
                ("notify_sound_waiting", self.tr("Needs your answer"), self.tr("Questions and approvals.")),
                ("notify_sound_finished", self.tr("Run finished"), "")):
            picker = self._sound_picker(self._sounds_group, key)
            pickers.append(picker)
            self._sounds_group.add_row(SettingRow(title, note, picker, self._sounds_group))
        sounds_btn = self._btn(self.tr("Change"), GHOST_BTN_QSS, lambda: None, main)

        def _toggle_sounds() -> None:
            showing = self._sounds_group.isHidden()
            self._sounds_group.setVisible(showing)
            sounds_btn.setText(self.tr("Hide") if showing else self.tr("Change"))

        sounds_btn.clicked.connect(_toggle_sounds)
        self._sounds_summary = SettingRow(self.tr("Sounds"), "", sounds_btn, main)
        self._sounds_summary.setProperty("keepNote", True)
        main.add_row(self._sounds_summary)
        self._sync_sounds_summary()
        page.add(main)
        self._sounds_group.hide()
        page.add(self._sounds_group)
        self._notify_peek = final.Peek(main.parentWidget(), main, self._store, 30, at=0.9)
        if self._store.notify_mode == "off":
            self._notify_peek.mascot.set_mood("shy")
            self._notify_peek.rest_at(0.22)
        for picker in pickers:
            for play in picker.findChildren(QAbstractButton):
                play.clicked.connect(lambda _checked=False: self._mascot_hears())
        self._sync_notify_rows()

    def _sync_sounds_summary(self) -> None:
        names = [self._sound_names().get(getattr(self._store, key), getattr(self._store, key))
                 for key in ("notify_sound_waiting", "notify_sound_finished")]
        self._sounds_summary.set_note(self.tr("Needs your answer: {a} · Run finished: {b}").format(
            a=names[0], b=names[1]))

    def _mascot_hears(self) -> None:
        peek = getattr(self, "_notify_peek", None)
        if peek is not None:
            peek.mascot.burst("listen", 1000)
            peek.mascot.react("wiggle", 0.6)

    def _on_notify_switch(self, on: bool) -> None:
        peek = getattr(self, "_notify_peek", None)
        if peek is not None:

            peek.mascot.set_mood("listen" if on else "shy")
            peek.mascot.react("nod" if on else "duck", 0.4)
            peek.rest_at(0.0 if on else 0.22)
        self._on_notify_mode_changed("sound" if on else "off")

    def _build_personalization_page(self) -> Page:


        page = Page(self.tr("Personalization"), self.tr("What the AI agent knows about you and remembers."), self)
        profile = SettingGroup(page)
        self._name_edit = self._shell_line(profile, self._store.profile_name, self.tr("Your first name"))
        self._name_edit.editingFinished.connect(self._on_name_changed)
        profile.add_row(SettingRow(self.tr("Name"), "", self._name_edit, profile))
        self._role_edit = self._shell_line(profile, self._store.profile_role, self.tr("Urban planner"))
        self._role_edit.editingFinished.connect(self._on_role_changed)
        profile.add_row(SettingRow(self.tr("Job"), "", self._role_edit, profile))
        page.add(profile)

        context = SettingGroup(page)
        self._about_edit, self._about_count = self._text_row(
            context, self.tr("About you"),
            self.tr("Urban planner at the city of Lyon, cadastre and PLU layers in EPSG:2154"),
            self._store.profile_about, "about")
        self._instructions_edit, self._instructions_count = self._text_row(
            context, self.tr("Instructions"),
            self.tr("Always answer in French, never delete a layer without asking"),
            self._store.profile_instructions, "instructions")
        page.add(context)
        self._context_group = context
        upsell = SettingGroup(page)
        upsell.add_row(SettingRow(self.tr("About you and Instructions"),
                                  self.tr("Who you are and the rules the AI agent follows. Included in Pro."),
                                  self._btn(self.tr("Get Pro"), final.UPGRADE_QSS,
                                            lambda: self._on_upgrade("personalisation"), upsell), upsell))
        self._context_upsell_btn = upsell.findChildren(QPushButton)[-1]
        page.add(upsell)
        self._context_upsell = upsell
        self._shell_apply_plan(self._memory_locked())
        self._add_memory(page)
        return page

    def _shell_apply_plan(self, locked: bool) -> None:

        self._context_group.setVisible(not locked)
        self._context_upsell.setVisible(locked and getattr(self, "_shell_subscriber", None) is False)

    def _shell_line(self, parent: QWidget, text: str, placeholder: str) -> QLineEdit:
        from ..core.profile import PROFILE_LINE_MAX_CHARS

        edit = QLineEdit(text, parent)
        edit.setStyleSheet(INPUT_QSS)
        edit.setPlaceholderText(placeholder)
        placeholder_ink(edit)
        edit.setMaxLength(PROFILE_LINE_MAX_CHARS)
        edit.setFixedWidth(scale_px_length(_FIELD_W))
        return edit

    def _text_row(self, group: SettingGroup, title: str, placeholder: str, text: str, key: str):


        row = QFrame(group)
        row.setObjectName("settingsRow")
        row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        col = QVBoxLayout(row)
        col.setSpacing(SPACE_CARD)
        col.addWidget(_label(title, _TITLE_QSS, row))
        edit = QPlainTextEdit(row)
        edit.setAccessibleName(title)
        edit.setStyleSheet(TEXTAREA_QSS)
        edit.setPlaceholderText(placeholder)
        placeholder_ink(edit)
        start_at_reading_edge(edit)
        edit.setPlainText(text or "")
        edit.setFixedHeight(scale_px_length(_TEXT_BOX_H))
        edit.setTabChangesFocus(True)
        col.addWidget(edit)
        count = QLabel(row)
        count.setStyleSheet(_NOTE_QSS)
        count.setAlignment(Qt.AlignmentFlag.AlignRight)
        col.addWidget(count)
        self._update_count(edit, count)
        edit.textChanged.connect(lambda: self._on_profile_text_changed(edit, count, key))
        group.add_row(row)
        return edit, count


__all__ = ["ShellMixin"]
