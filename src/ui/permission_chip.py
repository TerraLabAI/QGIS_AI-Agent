# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
























from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, QEvent, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.i18n import layout_direction
from ..core.plan import autopilot_open
from ..core.protocol import Approval, Mode
from ..core.served_state import get_pro_offer
from .cards_click import PressSurface
from .confirm_dialog import ask_confirm
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import icon_for, pixmap_for
from .quota_card import get_pro_label, pro_price_per_month, trial_cta, trial_short
from .shared import paint_styled_ground, place_by_box, released_on, round_popup_corners, settle_hover, show_popped
from .style import (
    _BTN_MODE,
    ACCENT,
    ACCENT_INK,
    BTN_SMALL_PX,
    FIELD,
    FONT_BODY,
    FONT_HINT,
    HOVER,
    HOVER_ON,
    INK,
    INK_2,
    LINE_STRONG,
    OFFER_FILL,
    OFFER_FILL_HOVER,
    OFFER_FILL_PRESSED,
    OFFER_SOFT,
    OFFER_SOFT_INK,
    ON_OFFER,
    RADIUS_CARD,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    RED,
    SPACE_CARD,
    SPACE_TIGHT,
    SURFACE,
    TAGS,
    WEIGHT_MEDIUM,
    keyboard_ring,
    repolish,
)
from .widgets import ElidedLabel, paint_keyboard_ring





READ_ONLY = "read_only"
CAREFUL = Approval.CAREFUL
BALANCED = Approval.ASK
ASK = BALANCED
AUTO = Approval.AUTO
MODES = (READ_ONLY, CAREFUL, BALANCED, AUTO)



AUTOPILOT_HARD_GATES = (
    "credits",
    "installs",
    "other_plugins",
    "unknown_sites",
    "write_folder",
    "server_write",
    "no_undo_copy",
    "org_confirms_every_snippet",
)


def autopilot_pickable(paid: bool) -> bool:









    return autopilot_open(paid)


DEFAULT_MODE = BALANCED





MODE_VISUALS = {
    READ_ONLY: ("eye", TAGS["neutral"][1]),
    CAREFUL: ("shield", TAGS["info"][1]),
    BALANCED: ("shield_check", ACCENT_INK),
    AUTO: ("bolt", RED),
}
_TILE_SIZE = 26
_TILE_GLYPH = 15

_ROW_TILE = 24
_ROW_GLYPH = 19
_ROW_PAD_X = 10
_ROW_PAD_Y = 10
_ROW_SPACING = 12
_ROW_GAP = 2
_POPOVER_MARGIN = 6
_WRAP_SLACK = 6
_POPOVER_WIDTH = 320
_POPOVER_MIN_WIDTH = 260
_CHECK_SIZE = 16
_CHEVRON_SIZE = 12
_CTA_PX = 24
_SHIELD_SIZE = 16

_CHIP_GLYPHS = {
    READ_ONLY: "lu.eye",
    CAREFUL: "lu.shield",
    BALANCED: "lu.shield-check",
    AUTO: "lu.zap",
}


def mode_visual(approval: str) -> tuple:

    return MODE_VISUALS.get(normalize_mode(approval), MODE_VISUALS[DEFAULT_MODE])


def paint_tile(tile: QLabel, glyph: str, accent: str, glyph_size: int = _TILE_GLYPH,
               tinted: bool = True) -> None:



    color = QColor(accent if tinted else INK_2)
    tile.setStyleSheet("QLabel { background: transparent; border: none; }")
    tile.setPixmap(pixmap_for(tile, glyph, glyph_size, color))


def glyph_tile(widget, glyph: str, accent: str, size: int = _TILE_SIZE,
               glyph_size: int = _TILE_GLYPH, tinted: bool = True) -> QLabel:

    tile = QLabel(widget)
    tile.setFixedSize(size, size)
    tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
    paint_tile(tile, glyph, accent, glyph_size, tinted)
    return tile


def mode_tile(widget, approval: str, size: int = _TILE_SIZE, glyph_size: int = _TILE_GLYPH,
              tinted: bool = True) -> QLabel:

    glyph, accent = mode_visual(approval)
    return glyph_tile(widget, glyph, accent, size, glyph_size, tinted)


def select_qss(name: str) -> str:




    return _BTN_MODE + scale_qss_font_px(


        f"QToolButton#{name} {{ border-color: transparent; color: {INK_2};"
        f" padding: 0 {_CHEVRON_SIZE + 8}px 0 8px; font-size: {FONT_BODY}px; font-weight: 400; }}"
        f"QToolButton#{name}:hover {{ color: {INK}; }}"
        f'QToolButton#{name}:pressed, QToolButton#{name}[active="true"] {{ color: {INK}; }}'
        f"QToolButton#{name}:disabled {{ color: {INK_2}; background: transparent; }}"
    )


_CHIP_QSS = select_qss("permissionChip")

_POPOVER_QSS = scale_qss_font_px(
    f"QFrame#permissionPopover {{ background: {SURFACE};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CARD}px; }}"
    f"#permissionRow {{ background: transparent; border: none; border-radius: {RADIUS_CONTROL}px; }}"
    f'#permissionRow[current="true"] {{ background: {FIELD}; }}'
    f'#permissionRow[hover="true"] {{ background: {HOVER}; }}'
    f'#permissionRow[held="true"] {{ background: {HOVER_ON}; }}'
    f"QLabel#permissionName {{ font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM};"
    f" color: {INK}; background: transparent; border: none; }}"
    f"QLabel#permissionNote {{ font-size: {FONT_HINT}px; color: {INK_2};"
    " background: transparent; border: none; }"
    f"QLabel#permissionHead {{ font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM};"
    f" color: {INK}; background: transparent; border: none; }}"


    f"QPushButton#permissionTag {{ font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; color: {OFFER_SOFT_INK};"
    f" background: {OFFER_SOFT}; border: none; border-radius: {RADIUS_CHIP}px; padding: 4px 8px; min-height: 16px; }}"
    f"QLabel#permissionPrice {{ font-size: {FONT_HINT}px; color: {INK_2};"
    " background: transparent; border: none; }"
    f"QPushButton#permissionCta {{ background: {OFFER_FILL}; color: {ON_OFFER}; border: none;"
    f" border-radius: {RADIUS_CONTROL}px; padding: 0 8px; font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton#permissionCta:hover {{ background: {OFFER_FILL_HOVER}; }}"
    f"QPushButton#permissionCta:pressed {{ background: {OFFER_FILL_PRESSED}; }}"
    f'QPushButton#permissionCta[ring="true"]:focus {{ border: 2px solid {ACCENT_INK}; padding: 0 6px; outline: none; }}'
    "QLabel { background: transparent; border: none; }"
)


def normalize_mode(approval: str) -> str:
    approval = str(approval or "")
    return approval if approval in MODES else DEFAULT_MODE


def chip_mode_for(mode: str, approval: str) -> str:

    if mode == Mode.ASK:
        return READ_ONLY
    return normalize_mode(approval)


def settings_for_chip(choice: str) -> tuple[str, str]:






    picked = normalize_mode(choice)
    if picked == READ_ONLY:
        return Mode.ASK, ""
    return Mode.AGENT, picked


class _ModeRow(PressSurface):




    picked = pyqtSignal(str)
    locked_picked = pyqtSignal(str)
    unfolded = pyqtSignal()

    def __init__(self, approval: str, name: str, line: str, detail: str, parent=None):
        super().__init__(parent)
        self.approval = approval
        self._line, self._detail = line, detail
        self.setObjectName("permissionRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setProperty("hover", False)
        self.setProperty("current", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(detail)
        self.setAccessibleName(name)

        self.clicked.connect(self._on_clicked)
        row = QHBoxLayout(self)
        row.setContentsMargins(_ROW_PAD_X, _ROW_PAD_Y, _ROW_PAD_X, _ROW_PAD_Y)
        row.setSpacing(_ROW_SPACING)
        self._tile = mode_tile(self, approval, _ROW_TILE, _ROW_GLYPH)
        row.addWidget(self._tile, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(_ROW_GAP)
        self._name = ElidedLabel(name, self)
        self._name.setObjectName("permissionName")
        col.addWidget(self._name)
        self._note = QLabel(line, self)
        self._note.setObjectName("permissionNote")
        self._note.setWordWrap(True)
        col.addWidget(self._note)
        self._price = QLabel(self)
        self._price.setObjectName("permissionPrice")
        self._price.hide()
        col.addWidget(self._price)
        self._cta = QPushButton(self)
        self._cta.setObjectName("permissionCta")
        self._cta.setFixedHeight(scale_px_length(_CTA_PX))
        self._cta.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cta.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        keyboard_ring(self._cta)
        self._cta.clicked.connect(lambda: self.locked_picked.emit(self.approval))
        self._cta.hide()
        col.addWidget(self._cta, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(col, 1)
        self._tag = QPushButton(get_pro_label(), self)
        self._tag.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tag.setObjectName("permissionTag")
        self._tag.hide()
        row.addWidget(self._tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self._check = QLabel(self)
        self._check.setFixedSize(_CHECK_SIZE, _CHECK_SIZE)
        row.addWidget(self._check, 0, Qt.AlignmentFlag.AlignVCenter)
        for label in (self._tile, self._name, self._note, self._price, self._tag, self._check):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._current = False
        self._locked = False
        self._unfolded = False
        self.set_current(False)

    def set_locked(self, locked: bool) -> None:

        self._locked = bool(locked)
        if not self._locked:
            self.fold()
        self._label_tag()
        self._tag.setVisible(self._locked and not self._unfolded)

        price = pro_price_per_month() if self._locked else ""
        self._price.setText(price)
        self._price.setVisible(bool(price))
        self._check.setVisible(not self._locked)
        if self._locked:
            self._check.clear()
        self._describe()

    def _label_tag(self) -> None:

        trial = get_pro_offer() == "trial"
        self._tag.setText(trial_short() if trial else get_pro_label())
        self._cta.setText(trial_cta() if trial else get_pro_label())
        self._describe()

    def _describe(self) -> None:
        state = (self.tr("Locked: {tag}").format(tag=self._tag.text()) if self._locked
                 else self.tr("Selected") if self._current else "")
        self.setAccessibleDescription(", ".join(w for w in (state, self._note.text()) if w))

    def is_locked(self) -> bool:
        return self._locked

    def fold(self) -> None:

        self._unfolded = False
        self._note.setText(self._line)
        self._cta.hide()
        self._tag.setVisible(self._locked)

    def _unfold(self) -> None:


        self._unfolded = True
        self._note.setText(self._detail)
        self._tag.hide()
        self._cta.show()
        self._describe()
        self.unfolded.emit()

    def set_current(self, current: bool) -> None:
        self._current = bool(current)
        self.setProperty("current", self._current)
        repolish(self)
        if self._current:
            self._check.setPixmap(pixmap_for(self, "check", _CHECK_SIZE, QColor(ACCENT_INK)))
        else:
            self._check.clear()
        self._describe()

    def fit_to_width(self, width: int) -> None:







        for widget in (self, self._name, self._note, self._price, self._tag, self._cta):
            widget.ensurePolished()
        room = width - 2 * _POPOVER_MARGIN - 2 * _ROW_PAD_X - _ROW_TILE - _ROW_SPACING
        self._label_tag()
        trailing = (0 if self._unfolded else self._tag.sizeHint().width()) if self._locked else _CHECK_SIZE
        text_width = max(60, room - _ROW_SPACING - trailing)
        metrics = self._note.fontMetrics()
        if metrics.horizontalAdvance(self._note.text()) <= text_width - _WRAP_SLACK:


            note_height = metrics.height()
        else:
            note_height = metrics.boundingRect(
                0, 0, text_width, 0, int(Qt.TextFlag.TextWordWrap), self._note.text()).height()
        self._note.setFixedSize(text_width, note_height)
        price = (_ROW_GAP + self._price.fontMetrics().height()) if self._price.text() else 0
        cta = (_ROW_GAP + 4 + _CTA_PX) if self._unfolded else 0
        text = self._name.sizeHint().height() + _ROW_GAP + note_height + price + cta
        self.setFixedHeight(2 * _ROW_PAD_Y + max(_ROW_TILE, text))

    def enterEvent(self, event):  # noqa: N802
        self.setProperty("hover", True)
        repolish(self)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.setProperty("hover", False)
        repolish(self)
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        self.setProperty("held", True)
        repolish(self)
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        self.setProperty("held", False)
        repolish(self)

        if released_on(self, event):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def pick(self) -> None:

        if not self._locked:
            self.picked.emit(self.approval)
        elif self._unfolded:
            self.locked_picked.emit(self.approval)
        else:
            self._unfold()

    def _on_clicked(self) -> None:
        if not self._locked:
            self.picked.emit(self.approval)
        elif not self._unfolded:
            self._unfold()

    def is_current(self) -> bool:
        return self._current

    def set_keyed(self, keyed: bool) -> None:

        self.setProperty("hover", bool(keyed))
        repolish(self)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        try:
            if event.type() == QEvent.Type.PaletteChange and self._current:
                self._check.setPixmap(pixmap_for(self, "check", _CHECK_SIZE, QColor(ACCENT_INK)))
        except (RuntimeError, AttributeError):
            pass


class PermissionPopover(QFrame):


    picked = pyqtSignal(str)
    upgrade_requested = pyqtSignal()
    resized = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setLayoutDirection(layout_direction())
        round_popup_corners(self)
        self.setObjectName("permissionPopover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_POPOVER_QSS)
        col = QVBoxLayout(self)
        col.setContentsMargins(_POPOVER_MARGIN, _POPOVER_MARGIN, _POPOVER_MARGIN, _POPOVER_MARGIN)
        col.setSpacing(SPACE_TIGHT)


        self._head = QLabel(QCoreApplication.translate(
            "PermissionChip", "AI permissions"), self)
        self._head.setObjectName("permissionHead")
        self._head.setContentsMargins(_ROW_PAD_X, SPACE_CARD, _ROW_PAD_X, SPACE_CARD)
        col.addWidget(self._head)
        self._rows: dict[str, _ModeRow] = {}
        lines = mode_lines()
        for approval, name, note in mode_texts(self):
            row = _ModeRow(approval, name, lines[approval], note, self)
            row.picked.connect(self._on_picked)
            row.locked_picked.connect(self._on_locked)
            row.unfolded.connect(self.resized.emit)
            self._rows[approval] = row
            col.addWidget(row)

    def set_current(self, approval: str) -> None:
        approval = normalize_mode(approval)
        for key, row in self._rows.items():
            row.set_current(key == approval and not row.is_locked())

    def set_paid(self, paid: bool) -> None:

        row = self._rows.get(AUTO)
        if row is not None:
            row.set_locked(not autopilot_pickable(paid))

    def shows_pro_tag(self) -> bool:
        row = self._rows.get(AUTO)
        return row is not None and row.is_locked()

    def fold(self) -> None:
        for row in self._rows.values():
            row.fold()

    def fit(self, width: int) -> None:




        self.ensurePolished()
        self.setFixedWidth(width)
        height = 2 * _POPOVER_MARGIN + self._head.sizeHint().height()
        for row in self._rows.values():
            row.fit_to_width(width)
            height += row.height() + self.layout().spacing()
        self.setFixedHeight(height)

    def paintEvent(self, event):  # noqa: N802
        paint_styled_ground(self)
        super().paintEvent(event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._keyed = None

    def keyPressEvent(self, event):  # noqa: N802

        key = event.key()
        rows = list(self._rows.values())
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            step = 1 if key in (Qt.Key.Key_Down, Qt.Key.Key_Tab) else -1
            keyed = getattr(self, "_keyed", None)
            if keyed is None:

                target = next((i for i, row in enumerate(rows) if row.is_current()), 0)
            else:
                target = (rows.index(keyed) + step) % len(rows)
            self._keyed = rows[target]
            for row in rows:
                row.set_keyed(row is self._keyed)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and getattr(self, "_keyed", None):
            self._keyed.pick()
            return
        super().keyPressEvent(event)

    def _on_picked(self, approval: str) -> None:
        self.hide()
        self.picked.emit(approval)

    def _on_locked(self, _approval: str) -> None:
        self.hide()
        self.upgrade_requested.emit()


def mode_lines() -> dict:


    return {
        READ_ONLY: QCoreApplication.translate("PermissionChip", "Reads and answers only; changes nothing."),
        CAREFUL: QCoreApplication.translate("PermissionChip", "Asks before every change."),
        BALANCED: QCoreApplication.translate("PermissionChip", "Asks only before risky changes."),
        AUTO: QCoreApplication.translate("PermissionChip", "Works on its own and asks only on hard limits."),
    }


def mode_texts(widget: QWidget | None = None) -> tuple:





    return (
        (READ_ONLY, QCoreApplication.translate("PermissionChip", "Read-only"),
         QCoreApplication.translate(
             "PermissionChip",
             "Inspects layers and answers questions without changing your project or files.")),
        (CAREFUL, QCoreApplication.translate("PermissionChip", "Ask first"),
         QCoreApplication.translate("PermissionChip", "Asks your permission for every change.")),
        (BALANCED, QCoreApplication.translate("PermissionChip", "Balanced"),
         QCoreApplication.translate(
             "PermissionChip",
             "Asks before deleting, unbacked overwrites, outside folders, remote edits, installs or unknown sites.")),
        (AUTO, QCoreApplication.translate("PermissionChip", "Autopilot"),
         QCoreApplication.translate(
             "PermissionChip",
             "Works on its own. Still asks about credits, installs, other plugins, unknown sites, "
             "outside folders, remote database edits, unbacked project saves and org-required code checks.")),
    )


class PermissionChip(QToolButton):


    mode_changed = pyqtSignal(str)
    upgrade_requested = pyqtSignal()
    upsell_shown = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("permissionChip")
        self.setStyleSheet(_CHIP_QSS)
        self.setProperty("active", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(_SHIELD_SIZE, _SHIELD_SIZE))
        self.setToolTip(self.tr("What AI Agent may do without asking"))
        self.setAccessibleName(self.tr("Permission mode"))
        self._mode = DEFAULT_MODE
        self._paid = True


        self._compact = False
        self._popover: PermissionPopover | None = None



        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.clicked.connect(self._open)
        self._paint()

    def mode(self) -> str:

        return self._mode if (self._mode != AUTO or autopilot_pickable(self._paid)) else ASK

    def set_mode(self, approval: str) -> None:

        self._mode = normalize_mode(approval)
        self._paint()
        if self._popover is not None:
            self._popover.set_current(self._mode)

    def set_paid(self, paid: bool) -> None:

        self._paid = bool(paid)
        if self._popover is not None:
            self._popover.set_paid(self._paid)
            self._popover.set_current(self._mode)
        self._paint()

    def _names(self) -> dict:
        return {approval: name for approval, name, _note in mode_texts(self)}

    def set_compact(self, compact: bool) -> None:







        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self._paint()

    def width_for(self, compact: bool) -> int:





        if compact:
            return BTN_SMALL_PX
        self.ensurePolished()
        name = self._names().get(self.mode(), "")
        return 6 + _SHIELD_SIZE + self.fontMetrics().horizontalAdvance(name) + 4 + _CHEVRON_SIZE + 10 + 2

    def _chip_visual(self) -> tuple:


        return _CHIP_GLYPHS[self.mode()], INK_2

    def _paint(self) -> None:
        shown = self.mode()
        glyph, accent = self._chip_visual()


        self.setIcon(QIcon() if self._compact
                     else icon_for(self, glyph, _SHIELD_SIZE, QColor(accent)))
        name = self._names().get(shown, "")
        self.setText("" if self._compact else name)
        if self._compact and name:
            self.setToolTip(self.tr("{mode}: what AI Agent may do without asking").format(mode=name))
        else:
            self.setToolTip(self.tr("What AI Agent may do without asking"))
        self.setAccessibleName(self.tr("Permission mode"))
        self.setAccessibleDescription(name)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802




        hint = super().sizeHint()
        return QSize(self.width_for(self._compact), max(hint.height(), BTN_SMALL_PX))

    def minimumSizeHint(self) -> QSize:  # noqa: N802



        return QSize(self.width_for(True), self.sizeHint().height())

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        from qgis.PyQt.QtGui import QPainter

        painter = QPainter(self)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        if self._compact:
            glyph, accent = self._chip_visual()
            painter.drawPixmap((self.width() - _SHIELD_SIZE) // 2, (self.height() - _SHIELD_SIZE) // 2,
                               pixmap_for(self, glyph, _SHIELD_SIZE, QColor(accent)))
        else:
            painter.drawPixmap(self.width() - _CHEVRON_SIZE - 6, (self.height() - _CHEVRON_SIZE) // 2,
                               pixmap_for(self, "chevron_down", _CHEVRON_SIZE))
        painter.end()
        paint_keyboard_ring(self)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        try:
            if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.EnabledChange):
                self._paint()
        except (RuntimeError, AttributeError):
            pass

    def popover(self) -> PermissionPopover:
        if self._popover is None:
            self._popover = PermissionPopover(self)
            self._popover.picked.connect(self._on_picked)
            self._popover.upgrade_requested.connect(self.upgrade_requested.emit)
            self._popover.resized.connect(self._place)
            self._popover.installEventFilter(self)
        self._popover.set_paid(self._paid)
        self._popover.set_current(self._mode)
        return self._popover

    def _open(self) -> None:
        popover = self.popover()
        popover.fold()
        self.setProperty("active", True)
        repolish(self)
        show_popped(popover, self._place())
        if popover.shows_pro_tag():
            self.upsell_shown.emit()

    def _place(self) -> bool:

        popover = self.popover()
        box = self.parentWidget() or self
        popover.fit(max(_POPOVER_MIN_WIDTH, min(_POPOVER_WIDTH, box.width())))
        return place_by_box(popover, box)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._popover and event.type() == QEvent.Type.Hide:
            self.setProperty("active", False)
            settle_hover(self)
        return super().eventFilter(watched, event)

    def _on_picked(self, approval: str) -> None:
        approval = normalize_mode(approval)
        if approval == AUTO and not autopilot_pickable(self._paid):
            self.upgrade_requested.emit()
            return
        if approval == self._mode:
            return
        if approval == AUTO and not self._confirm_autopilot():
            return
        self.set_mode(approval)
        self.mode_changed.emit(approval)

    def _confirm_autopilot(self) -> bool:

        glyph, accent = mode_visual(AUTO)
        return ask_confirm(
            self.window(),
            window_title=self.tr("Autopilot"),
            title=self.tr("Turn on Autopilot?"),
            points=(
                ("lu.navigation", self.tr("Works on its own") + "\n" + self.tr(
                    "Project edits, deletes and allowed local writes run without asking."), accent),
                ("shield_check", self.tr("Still asks for what matters") + "\n" + self.tr(
                    "Credits, installs, other plugins, unknown sites, folders outside your project, "
                    "remote database edits, unbacked project saves and org-required code checks."), ACCENT),
                ("undo", self.tr("Undo is there") + "\n" + self.tr(
                    "It brings your project and backed-up local files back. "
                    "Large files, network shares and remote databases are not covered."), ACCENT_INK),
            ),
            cancel_text=self.tr("Cancel"),
            confirm_text=self.tr("Turn on Autopilot"),
            glyph=glyph,
            accent=accent,
            object_name="autopilotConfirm",
        )
