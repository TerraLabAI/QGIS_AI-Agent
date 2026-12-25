# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import os
import time

from qgis.PyQt.QtCore import (
    QT_TRANSLATE_NOOP,
    QAbstractAnimation,
    QCoreApplication,
    QEasingCurve,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import openui, trace
from ..core.i18n import layout_direction
from ..core.qt_compat import one_shot
from .answer_copy import copy_answer
from .attach_card import AttachCard
from .attachments import attachment_caption, attachment_kind, card_art, is_picture, tile_pixmap
from .blocks import BlockPlaceholder, BlockView
from .file_links import FileLinkBudget, linkify_paths
from .file_preview import can_open, open_file_preview
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import icon_for
from .image_preview import ClickableThumb, open_image_preview
from .layer_card import LayerCard
from .layer_icons import follows_layers
from .layer_links import LAYER_URL, follow_layer_links
from .loader import GAP_PX, DotsLoader, ShimmerLabel, format_elapsed, quiet_label
from .markdown_view import MarkdownView, TableView, split_tables
from .popover_rows import _POPOVER_QSS
from .selection_line import sent_selection_row
from .shared import (
    AGENT_ACTION,
    paint_styled_ground,
    place_by_box,
    round_popup_corners,
    sent_time,
    show_popped,
)
from .source_marks import SourcesButton
from .style import (
    _BTN_PRIMARY,
    _BTN_QUIET,
    ACCENT_INK,
    BTN_SMALL_PX,
    FONT_BODY,
    GLYPH_SMALL,
    GREEN,
    HIT_PX,
    HOVER,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    LINE,
    LINE_STRONG,
    MOTION_FADE_MS,
    RADIUS_CARD,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    RED,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_STAGE,
    SPACE_TIGHT,
    SURFACE,
    WEIGHT_MEDIUM,
    keyboard_ring,
    medium_font_weight,
    qcolor,
)
from .widgets import ChatLabel, FlowLayout, IconButton

_USER_BUBBLE_SHARE = 0.85




USER_PILL_RADIUS = 18
_BUBBLE_PAD_X = 10
_BUBBLE_PAD_Y = 6






_STREAM_INTERVAL_MS = 40
_STREAM_INTERVAL_MAX_MS = 250
_STREAM_DUTY = 4


_STREAM_STATS: dict = {}
_FRAME_MS = 16.7


def take_stream_stats(run_id: str):
    return _STREAM_STATS.pop(run_id, None)


_AGENT_MAX_WIDTH = 720
_IMAGE_THUMB_HEIGHT = 72

SOURCE_PAGE_SCHEME = "library-source:"


def _tag(text: str, parent=None) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName("tag")
    return label


class UserBubble(QWidget):












    layer_clicked = pyqtSignal(str)
    source_clicked = pyqtSignal(str)

    def __init__(self, text: str, chips=None, attachments=None, parent=None, selection=None, sent_at: str = ""):
        super().__init__(parent)
        self._text = text or ""
        self.run_id = ""
        self._chips = [c for c in (chips or []) if isinstance(c, dict)]
        self._attachments = [a for a in (attachments or []) if isinstance(a, dict)]
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE_TIGHT)
        if isinstance(selection, dict) and selection.get("count"):

            outer.addWidget(sent_selection_row(self, selection))

        pictures = [a for a in self._attachments if is_picture(a)]
        files = [a for a in self._attachments if a not in pictures]
        self._tags_host = None
        self._tags_flow = None
        if self._chips or files or pictures:
            self._tags_host = QWidget(self)
            self._tags_flow = FlowLayout(self._tags_host, 4, 4)
            for chip in self._chips:
                card = LayerCard(chip, self._tags_host, closable=False)
                card.set_quiet_hover()
                card.layer_clicked.connect(self.layer_clicked.emit)
                card.source_clicked.connect(self.source_clicked.emit)
                self._tags_flow.addWidget(card)
            for item in files:
                art, glyph, color = card_art(self._tags_host, item)
                clickable = can_open(item)
                card = AttachCard(self._attachment_text(item), attachment_kind(item),
                                  art, self._tags_host, glyph=glyph, tile_color=color,
                                  clickable=clickable, tooltip=attachment_caption(item))
                if clickable:
                    card.set_quiet_hover()
                    card.opened.connect(lambda item=item, host=self: open_file_preview(item, host))
                self._tags_flow.addWidget(card)
            for picture in pictures:
                pixmap = tile_pixmap(picture, self._tags_host, _IMAGE_THUMB_HEIGHT)
                if pixmap is None:
                    self._tags_flow.addWidget(_tag(self._attachment_text(picture), self._tags_host))
                    continue
                thumb = ClickableThumb(self._tags_host)
                thumb.setPixmap(pixmap)
                thumb.setToolTip(self.tr("{name}. Click to open.").format(name=self._attachment_text(picture)))
                thumb.clicked.connect(lambda _checked=False, item=picture, host=self: open_image_preview(item, host))
                self._tags_flow.addWidget(thumb)
            tags_row = QHBoxLayout()
            tags_row.setContentsMargins(0, 0, 0, 0)
            tags_row.setSpacing(0)
            tags_row.addStretch(1)
            tags_row.addWidget(self._tags_host)
            outer.addLayout(tags_row)

        self._frame = QFrame(self)
        self._frame.setObjectName("userBubble")
        col = QVBoxLayout(self._frame)
        col.setContentsMargins(_BUBBLE_PAD_X, _BUBBLE_PAD_Y, _BUBBLE_PAD_X, _BUBBLE_PAD_Y)
        col.setSpacing(SPACE_TIGHT)
        self._view = MarkdownView(self._frame)
        self._view.set_plain_text(self._text)
        self._view.chip_open_data_links()
        self._view.chip_private_links()
        self._link_mentions()
        self._view.link_activated.connect(self._on_link)
        self._view.height_changed.connect(self._on_text_height)
        col.addWidget(self._view)
        when = sent_time(sent_at)
        self._frame.setToolTip(when)
        self._view.setToolTip(when)
        self._pin_floor(self._view.height())
        self._frame.setVisible(bool(self._text.strip()) or self._tags_host is None)
        text_row = QHBoxLayout()
        text_row.setContentsMargins(0, 0, 0, 0)
        text_row.setSpacing(0)
        text_row.addStretch(1)
        text_row.addWidget(self._frame)
        outer.addLayout(text_row)




        self._ideal = self._view.ideal_width() + 4

    def _link_mentions(self) -> None:


        sources = [(str(c.get("label") or ""), str(c.get("value") or "")) for c in self._chips
                   if str(c.get("kind") or "") == "source" and c.get("value") and c.get("label")]
        if not sources:
            return
        from qgis.PyQt.QtGui import QTextCharFormat

        document = self._view.document()
        for label, value in sources:
            cursor = document.find("@" + label)
            while not cursor.isNull():
                link = QTextCharFormat()
                link.setAnchor(True)
                link.setAnchorHref(SOURCE_PAGE_SCHEME + value)
                link.setForeground(qcolor(ACCENT_INK))
                link.setFontWeight(medium_font_weight())
                cursor.mergeCharFormat(link)
                cursor = document.find("@" + label, cursor.position())

    def _on_link(self, href: str) -> None:
        href = str(href or "")
        if href.startswith(SOURCE_PAGE_SCHEME):

            cursor = self._view.textCursor()
            cursor.clearSelection()
            self._view.setTextCursor(cursor)
            self._view.clearFocus()
            self.source_clicked.emit(href[len(SOURCE_PAGE_SCHEME):])


    @staticmethod
    def _attachment_text(attachment) -> str:
        if isinstance(attachment, dict):
            name = attachment.get("name") or os.path.basename(str(attachment.get("path") or ""))
            return str(name)
        return os.path.basename(str(attachment))

    def text(self) -> str:
        return self._text


    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _pin_floor(self, text_height: int) -> None:















        self._frame.setMinimumHeight(max(USER_PILL_RADIUS * 2,
                                         int(text_height) + 2 * _BUBBLE_PAD_Y))

    def _on_text_height(self, height: int) -> None:








        self._pin_floor(height)
        self.updateGeometry()
        QTimer.singleShot(0, self._settle)

    def _settle(self) -> None:
        try:
            self.updateGeometry()
            layout = self.layout()
        except RuntimeError:
            return
        if layout is not None:
            layout.activate()

    def minimumSizeHint(self):  # noqa: N802












        return QSize(60, super().minimumSizeHint().height())

    def _tags_row_width(self) -> int:

        flow = self._tags_flow
        if flow is None:
            return 0
        total = 0
        for index in range(flow.count()):
            item = flow.itemAt(index)
            if item is None:
                continue
            if total:
                total += 4
            total += item.sizeHint().width()
        return total

    def _fit(self) -> None:


        available = self.width()
        if available < 60:
            return
        cap = int(available * _USER_BUBBLE_SHARE)
        want = self._ideal + 2 * _BUBBLE_PAD_X + 2
        self._frame.setFixedWidth(max(60, min(cap, want)))
        if self._tags_host is not None:
            width = max(60, min(cap, self._tags_row_width()))
            self._tags_host.setFixedWidth(width)
            self._tags_host.setFixedHeight(max(0, self._tags_flow.heightForWidth(width)))


class _Thumb(IconButton):



    def __init__(self, parent, name: str, tooltip: str, tone: str):
        super().__init__(parent, None, 14, tooltip)
        self.setFixedSize(HIT_PX, HIT_PX)
        self._name, self._tone, self._tooltip = name, tone, tooltip
        self.set_icon(self._name, 14, QColor(INK_3))

    def show_chosen(self, chosen: bool) -> None:
        if chosen:
            self.set_icon(self._name + "-solid", 14, QColor(self._tone))
        else:
            self.set_icon(self._name, 14, QColor(INK_3))
        self.setToolTip(QCoreApplication.translate("AgentBubble", "Remove rating") if chosen else self._tooltip)

    def set_tooltip(self, tooltip: str) -> None:
        self._tooltip = tooltip
        self.setToolTip(tooltip)



_REASONS = (
    ("wrong_result", QT_TRANSLATE_NOOP("RatingCard", "Wrong result")),
    ("not_what_i_asked", QT_TRANSLATE_NOOP("RatingCard", "Not what I asked")),
    ("too_slow", QT_TRANSLATE_NOOP("RatingCard", "Too slow")),
)
_COPIED_MS = 1500
_THANKS_MS = 1800

_CARD = scale_qss_font_px(
    f"QFrame#ratingCard {{ background: {SURFACE}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_CARD}px; }}"
    f"QLabel#ratingQuestion {{ color: {INK}; font-size: {FONT_BODY}px; font-weight: 600; }}"
    f"QLabel#ratingThanks {{ color: {INK_2}; font-size: {FONT_BODY}px; }}"
    f"QPushButton#ratingReason {{ background: transparent; color: {INK_2}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_CHIP}px; padding: 4px 8px; min-height: {HIT_PX - 8}px;"
    f" font-size: {FONT_BODY}px; }}"
    f"QPushButton#ratingReason:hover {{ background: {HOVER}; color: {INK}; }}"
    f"QPushButton#ratingReason:checked {{ background: {HOVER_ON}; color: {INK};"
    f" border-color: {LINE_STRONG}; }}"
    f'QPushButton#ratingReason[ring="true"]:focus {{ border: 2px solid {ACCENT_INK};'
    " padding: 3px 7px; outline: none; }"
)

_CARD_FLAT = (_CARD.replace(f"border: 1px solid {LINE};", "border: none;", 1)
              .replace(f"background: {SURFACE};", "background: transparent;", 1))



_BTN_MEMORY = _BTN_QUIET.replace(f"font-weight: {WEIGHT_MEDIUM};", "font-weight: normal;", 1)
_MEMORY_SHEET_QSS = (
    f"QFrame#memorySheet {{ background: {SURFACE};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CARD}px; }}"
    f"QLabel#memoryText {{ font-size: {FONT_BODY}px; color: {INK}; background: transparent; }}"
    f'QLabel#memoryText[undone="true"] {{ color: {INK_3}; }}'
    f"QFrame#memoryRule {{ background: {LINE}; border: none; min-height: 1px; max-height: 1px; }}"
)
_MEMORY_SHEET_WIDTH = 340
_MEMORY_SHEET_MIN = 220


class _MemorySheet(QFrame):


    def __init__(self, owner: MemoryButton):
        super().__init__(owner, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setLayoutDirection(layout_direction())
        round_popup_corners(self)
        self.setObjectName("memorySheet")
        self.setStyleSheet(_POPOVER_QSS + scale_qss_font_px(_MEMORY_SHEET_QSS))
        self._owner = owner
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT)
        self._col.setSpacing(0)

    def rebuild(self) -> None:
        while self._col.count():
            item = self._col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for entry in self._owner.entries():
            row = QWidget(self)
            line = QHBoxLayout(row)
            line.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT)
            line.setSpacing(SPACE_CARD)
            text = ChatLabel(entry["undone"] if entry["done"] else entry["text"], row, wrap=True)
            text.setObjectName("memoryText")
            text.setProperty("undone", "true" if entry["done"] else "false")
            line.addWidget(text, 1)
            if entry["key"] and not entry["done"]:
                undo = QPushButton(self.tr("Undo"), row)
                undo.setObjectName("memoryUndo")
                undo.setProperty(AGENT_ACTION, "memory_undo")
                undo.setStyleSheet(_BTN_QUIET)
                undo.setCursor(Qt.CursorShape.PointingHandCursor)
                keyboard_ring(undo)
                undo.clicked.connect(lambda _checked=False, key=entry["key"]: self._owner.undo(key))
                line.addWidget(undo, 0, Qt.AlignmentFlag.AlignTop)
            self._col.addWidget(row)
        rule = QFrame(self)
        rule.setObjectName("memoryRule")
        self._col.addWidget(rule)
        manage = QPushButton(self.tr("Manage memory"), self)
        manage.setObjectName("memoryManage")
        manage.setProperty(AGENT_ACTION, "memory_manage")
        manage.setStyleSheet(_BTN_QUIET + "QPushButton { text-align: left; }")
        manage.setIcon(icon_for(manage, "lu.cog", GLYPH_SMALL, QColor(INK_2)))
        manage.setIconSize(QSize(GLYPH_SMALL, GLYPH_SMALL))
        manage.setCursor(Qt.CursorShape.PointingHandCursor)
        keyboard_ring(manage)
        manage.clicked.connect(self._on_manage)
        self._col.addWidget(manage)

        for index in range(self._col.count()):
            self._col.itemAt(index).widget().show()

    def _on_manage(self) -> None:
        self.hide()
        self._owner.manage_requested.emit()

    def refit(self, room: int) -> None:

        self.rebuild()
        self.setFixedWidth(max(_MEMORY_SHEET_MIN, min(_MEMORY_SHEET_WIDTH, room)))
        self.ensurePolished()
        self._col.activate()

        self.setFixedHeight(self._col.totalHeightForWidth(self.width()) if self._col.hasHeightForWidth()
                            else self._col.totalSizeHint().height())

    def open_under(self, box: QWidget, room: int) -> None:
        self.refit(room)
        show_popped(self, place_by_box(self, box))
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def paintEvent(self, event):  # noqa: N802
        paint_styled_ground(self)
        super().paintEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


class MemoryButton(QPushButton):








    undo_requested = pyqtSignal(str)
    manage_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("answerMemory")
        self.setProperty(AGENT_ACTION, "memory")
        self.setStyleSheet(_BTN_MEMORY)
        keyboard_ring(self)
        self.setIcon(icon_for(self, "lu.bookmark", GLYPH_SMALL, QColor(INK_2)))
        self.setIconSize(QSize(GLYPH_SMALL, GLYPH_SMALL))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._entries: list[dict] = []
        self._sheet: _MemorySheet | None = None
        self._words = ""
        self._narrow = False
        self.clicked.connect(self._open)

    def entries(self) -> list:
        return list(self._entries)

    def add(self, text: str, key: str, undone: str) -> None:
        self._entries.append({"text": text, "key": str(key or ""), "undone": undone, "done": False})
        self._sync()

    def undo(self, key: str) -> None:
        entry = next((e for e in self._entries if e["key"] == key and not e["done"]), None)
        if entry is None:
            return
        entry["done"] = True
        self._sync()
        self.undo_requested.emit(key)
        if self._sheet is not None and self._sheet.isVisible():
            self._sheet.refit(self._room())

    def words(self) -> str:

        return self._words

    def show_words(self, shown: bool) -> None:

        self._narrow = not shown
        self.setText(self._words if shown else "")
        self.setToolTip("" if shown else self._words)

    def _sync(self) -> None:
        left = any(not e["done"] for e in self._entries)
        self._words = self.tr("Memory updated") if left or not self._entries else self._entries[-1]["undone"]
        self.show_words(not self._narrow)

    def _room(self) -> int:
        holder = self.parentWidget()
        while holder is not None and not isinstance(holder, AgentBubble):
            holder = holder.parentWidget()
        return (holder or self).width()

    def _open(self) -> None:
        if self._sheet is None:
            self._sheet = _MemorySheet(self)
        self._sheet.open_under(self, self._room())


class RatingCard(QFrame):












    sent = pyqtSignal(str, str)
    dismissed = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ratingCard")
        self.setStyleSheet(_CARD)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        col = QVBoxLayout(self)
        col.setContentsMargins(SPACE_STAGE, SPACE_STAGE, SPACE_STAGE, SPACE_STAGE)
        col.setSpacing(SPACE_OUTER)
        self._body = QWidget(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, SPACE_TIGHT, 0)
        body.setSpacing(SPACE_OUTER)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_TIGHT)
        self._question = question = QLabel(self.tr("What went wrong?"), self)
        question.setObjectName("ratingQuestion")
        question.setWordWrap(True)
        head.addWidget(question, 1)
        self._close = IconButton(self, "lu.x", 14, self.tr("Close"))
        self._close.setFixedSize(HIT_PX, HIT_PX)
        self._close.setProperty(AGENT_ACTION, "rating_close")
        self._close.clicked.connect(self.dismiss)
        head.addWidget(self._close, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        self._reasons: dict[str, QPushButton] = {}
        self._chips = QWidget(self._body)
        flow = FlowLayout(self._chips, SPACE_CARD, SPACE_CARD)
        for code, label in _REASONS:
            chip = QPushButton(QCoreApplication.translate("RatingCard", label), self._chips)
            chip.setObjectName("ratingReason")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setProperty(AGENT_ACTION, "rating_reason_" + code)
            keyboard_ring(chip)
            chip.toggled.connect(lambda on, c=code: self._on_reason(c, on))
            flow.addWidget(chip)
            self._reasons[code] = chip
        body.addWidget(self._chips)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(SPACE_OUTER)
        foot.addStretch(1)
        self._send = QPushButton(self.tr("Send"), self._body)
        self._send.setStyleSheet(_BTN_PRIMARY)
        keyboard_ring(self._send)
        self._send.setFixedHeight(scale_px_length(BTN_SMALL_PX))
        self._send.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send.setProperty(AGENT_ACTION, "rating_send")
        self._send.clicked.connect(self._on_send)
        foot.addWidget(self._send, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(foot)
        col.addWidget(self._body)

        self._thanks = QLabel(self.tr("Thanks for the feedback"), self)
        self._thanks.setObjectName("ratingThanks")
        self._thanks.hide()
        col.addWidget(self._thanks)
        self._busy = False
        self._fade = None
        self._fade_timer = None
        self._sync()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._chips.setFixedHeight(self._chips.layout().heightForWidth(max(60, self._chips.width())))

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)

    def reason_code(self) -> str:
        return next((code for code, chip in self._reasons.items() if chip.isChecked()), "")

    def _on_reason(self, code: str, on: bool) -> None:

        if on:
            for other, chip in self._reasons.items():
                if other != code and chip.isChecked():
                    chip.setChecked(False)
        self._sync()

    def _sync(self) -> None:
        self._send.setEnabled(not self._busy and bool(self.reason_code()))

    def _on_send(self) -> None:
        if self._busy or not self.reason_code():
            return
        self._busy = True
        self._body.setEnabled(False)
        self._sync()
        self.sent.emit(self.reason_code(), "")

    def dismiss(self) -> None:
        if not self._busy:
            self.dismissed.emit()

    def done(self, ok: bool) -> None:

        if not self._busy:
            return
        try:
            self._busy = False
            if not ok:
                self._body.setEnabled(True)
                self._sync()
                return
            self._body.hide()
            self._close.hide()
            self._question.hide()
            self.setStyleSheet(_CARD_FLAT)
            self.layout().setContentsMargins(0, SPACE_TIGHT, 0, 0)
            self._thanks.show()
            self._fade_timer = one_shot(self, self._fade_out, _THANKS_MS)
            self._fade_timer.start()
        except RuntimeError:
            pass

    def _fade_out(self) -> None:
        try:
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
            fade = QPropertyAnimation(effect, b"opacity", self)
            fade.setDuration(MOTION_FADE_MS)
            fade.setEasingCurve(QEasingCurve.Type.OutQuint)
            fade.setStartValue(1.0)
            fade.setEndValue(0.0)
            fade.finished.connect(self.finished.emit)
            self._fade = fade
            fade.start()
        except RuntimeError:
            pass

    def cleanup(self) -> None:
        timer, self._fade_timer = self._fade_timer, None
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
        fade, self._fade = self._fade, None
        if fade is not None:
            try:
                fade.stop()
            except RuntimeError:
                pass
        try:
            self.setGraphicsEffect(None)
        except RuntimeError:
            pass


class AgentBubble(QWidget):
















    link_activated = pyqtSignal(str)


    restore_clicked = pyqtSignal()


    rated = pyqtSignal(str)
    rating_words = pyqtSignal(str, str, str)
    copied = pyqtSignal()
    ask_answered = pyqtSignal(str)

    report_clicked = pyqtSignal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(2, 2, 2, 2)
        self._col.setSpacing(0)
        self._view = MarkdownView(self)
        self._view.link_activated.connect(self.link_activated.emit)
        self._view.height_changed.connect(self._on_text_height)
        self._col.addWidget(self._view)


        self._parts = QWidget(self)
        self._parts_col = QVBoxLayout(self._parts)
        self._parts_col.setContentsMargins(0, 0, 0, 0)
        self._parts_col.setSpacing(0)
        self._parts.hide()
        self._part_widgets: list = []
        self._col.addWidget(self._parts)
        self._actions = QWidget(self)
        actions = QHBoxLayout(self._actions)
        actions.setContentsMargins(0, SPACE_OUTER, 0, 0)
        actions.setSpacing(4)


        self._copy = IconButton(self._actions, None, 14, self.tr("Copy answer"))
        self._copy.setFixedSize(HIT_PX, HIT_PX)
        self._copy.setProperty(AGENT_ACTION, "copy_answer")
        self._copy.set_icon("lu.copy", 14, QColor(INK_3))
        self._copy.clicked.connect(self._on_copy)
        self._copy.hide()
        self._copy_timer = one_shot(self, self._reset_copy, _COPIED_MS)
        actions.addWidget(self._copy, 0, Qt.AlignmentFlag.AlignVCenter)
        self._thumbs = {
            "up": _Thumb(self._actions, "lu.thumbs-up", self.tr("Good answer"), GREEN),
            "down": _Thumb(self._actions, "lu.thumbs-down", self.tr("Bad answer"), RED),
        }
        for rating, thumb in self._thumbs.items():
            thumb.setProperty(AGENT_ACTION, "rate_" + rating)
            thumb.clicked.connect(lambda _=False, r=rating: self._on_thumb(r))
            thumb.hide()
            actions.addWidget(thumb, 0, Qt.AlignmentFlag.AlignVCenter)

        self._ask = QLabel(self.tr("Did this do what you wanted?"), self._actions)
        self._ask.setStyleSheet(scale_qss_font_px(
            f"background: {HOVER}; color: {INK}; font-size: {FONT_BODY}px;"
            f" border-radius: {RADIUS_CONTROL}px; padding: 4px {SPACE_OUTER}px;"))
        self._ask.hide()
        self._asking = False
        actions.addWidget(self._ask, 0, Qt.AlignmentFlag.AlignVCenter)

        self._memory: MemoryButton | None = None
        self._sources = SourcesButton(self._actions)
        self._sources.hide()
        actions.addWidget(self._sources, 0, Qt.AlignmentFlag.AlignVCenter)



        self._report = QPushButton(self.tr("Make a report"), self._actions)
        self._report.setObjectName("answerReport")
        self._report.setProperty(AGENT_ACTION, "report")
        self._report.setStyleSheet(_BTN_QUIET)
        keyboard_ring(self._report)
        self._report.setIcon(icon_for(self._report, "lu.file-text", 14, QColor(INK_2)))
        self._report.setIconSize(QSize(14, 14))
        self._report.setToolTip(
            self.tr("Write the request for an HTML report of this analysis, with its maps and charts"))
        self._report.setCursor(Qt.CursorShape.PointingHandCursor)
        self._report.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._report.clicked.connect(self._on_report)
        self._report.hide()
        actions.addWidget(self._report, 0, Qt.AlignmentFlag.AlignVCenter)
        actions.addStretch(1)




        self._restore = QPushButton(self._actions)
        self._restore.setObjectName("answerRestore")
        self._restore.setProperty(AGENT_ACTION, "restore")
        self._restore.setStyleSheet(_BTN_QUIET)
        keyboard_ring(self._restore)
        self._restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self._restore.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._restore.clicked.connect(self.restore_clicked.emit)
        self._restore.hide()
        self._restore_mode = ""
        self._restore_tip = ""
        self._report_offered = False
        self._later = 0
        actions.addWidget(self._restore, 0, Qt.AlignmentFlag.AlignVCenter)
        self._rating = ""
        self._words: RatingCard | None = None

        self._actions.setMinimumWidth(1)
        self._actions.hide()
        follows_layers(self)
        self._col.addWidget(self._actions)
        self._fade = None
        self._text = ""
        self._written: str | None = None
        self.run_id = ""
        self._pending: list[str] = []
        self._finished = False
        self._linked = False
        self._stream_first = None
        self._followed = ""
        self._timer = one_shot(self, self._flush_pending, _STREAM_INTERVAL_MS)
        self._interval_ms = _STREAM_INTERVAL_MS
        self._drawn_at = 0.0
        if text:
            self.set_text(text)

    def append_token(self, text: str) -> None:




        if not text or self._finished:
            return
        self._pending.append(text)
        if self._timer.isActive():
            return
        waited_ms = (time.perf_counter() - self._drawn_at) * 1000.0
        if waited_ms >= self._interval_ms:
            self._flush_pending()
        else:
            self._timer.start(max(1, int(self._interval_ms - waited_ms)))

    def flush(self) -> None:

        self._timer.stop()
        self._flush_pending(final=True)

    def end_text(self) -> None:


        self._timer.stop()
        self._flush_pending(final=True)

    def finish_streaming(self) -> None:


        self._timer.stop()
        self._finished = True
        self._flush_pending(final=True)
        self._sync_actions()

    def is_finished(self) -> bool:
        return self._finished

    def set_text(self, text: str) -> None:
        self._timer.stop()
        self._pending = []
        self._text = text or ""
        self._written = None
        self._render()

    def set_linked_text(self, text: str) -> None:


        written = self._raw_text()
        self.set_text(text)
        self._written = written

    def _render(self, streaming: bool = False, gone=frozenset()) -> None:









        started = time.perf_counter()
        parts = openui.split(self._text) if openui.FENCE_TAG in self._text else [("md", self._text)]
        if "|" in self._text:

            parts = [cut for part in parts for cut in (split_tables(part[1]) if part[0] == "md" else [part])]
        if not streaming:

            parts = [(p[0], p[1], True) if p[0] == "block" else p for p in parts]
        first = parts[0][1] if parts[0][0] == "md" else ""
        budget = None if streaming else FileLinkBudget()
        if streaming:
            if first != self._stream_first:
                self._view.stream_markdown(first)
                self._stream_first = first
        else:

            self._stream_first = None
            self._followed = follow_layer_links(self._text, gone)
            self._view.set_markdown(linkify_paths(follow_layer_links(first, gone), budget))
        self._view.setVisible(bool(first.strip()) or len(parts) == 1)
        self._render_parts(parts[1:] if parts[0][0] == "md" else parts, streaming, gone, budget)
        self._linked = not streaming
        if streaming:
            spent_ms = (time.perf_counter() - started) * 1000.0
            self._interval_ms = int(min(_STREAM_INTERVAL_MAX_MS, max(_STREAM_INTERVAL_MS, spent_ms * _STREAM_DUTY)))
            if self.run_id:
                stats = _STREAM_STATS.setdefault(self.run_id, [0, 0, 0.0, time.perf_counter()])
                stats[0] += 1
                stats[1] += spent_ms > _FRAME_MS
                stats[2] = max(stats[2], spent_ms)
        self._drawn_at = time.perf_counter()
        trace.mark("render", s=time.perf_counter() - started, chars=len(self._text), streaming=streaming)

    def _render_parts(self, parts: list, streaming: bool, gone, budget) -> None:




        keep = 0
        for index, part in enumerate(parts):
            if index >= len(self._part_widgets):
                break
            signature, _widget = self._part_widgets[index]
            if part[0] != signature[0]:
                break

            if part[0] == "block" and (part[2] or signature[2]) and part[1:] != signature[1:]:
                break
            keep = index + 1
        for _signature, widget in self._part_widgets[keep:]:
            self._parts_col.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        del self._part_widgets[keep:]
        for index, part in enumerate(parts):
            if streaming and part[0] == "table" and index == len(parts) - 1:

                rows = part[1][:part[1].rfind("\n") + 1]
                part = ("table", rows or part[1])
            if index < keep:
                previous, widget = self._part_widgets[index]
                if streaming and not self._linked and previous == part:
                    continue
                self._part_widgets[index] = (part, widget)
            else:
                widget = self._part_widget(part)
                self._parts_col.addWidget(widget)
                self._part_widgets.append((part, widget))
            if part[0] == "md":
                if not part[1].strip():
                    pass
                elif streaming:
                    widget.stream_markdown(part[1])
                else:
                    widget.set_markdown(linkify_paths(follow_layer_links(part[1], gone), budget))
                widget.setVisible(bool(part[1].strip()))
            elif part[0] == "table":
                if streaming:
                    widget.set_markdown(part[1], final=False)
                else:
                    widget.set_markdown(linkify_paths(follow_layer_links(part[1], gone), budget))
        self._parts.setVisible(bool(parts))
        if keep < len(parts):
            self._on_text_height(0)

    def _part_widget(self, part: tuple) -> QWidget:
        if part[0] in ("md", "table"):
            view = (TableView if part[0] == "table" else MarkdownView)(self._parts)
            view.link_activated.connect(self.link_activated.emit)
            view.height_changed.connect(self._on_text_height)
            return view
        if not part[2]:
            return BlockPlaceholder(self._parts)
        block = openui.parse(part[1])
        if block is not None:
            view = BlockView(block, self._parts)
            view.link_activated.connect(self.link_activated.emit)
            return view
        view = MarkdownView(self._parts)
        view.set_plain_text(part[1])
        view.height_changed.connect(self._on_text_height)
        return view

    def text(self) -> str:
        return self._text + "".join(self._pending)

    def _raw_text(self) -> str:

        return self.text() if self._written is None else self._written


    def follow_project(self, gone=frozenset()) -> None:



        if not self._linked or LAYER_URL not in self._text:
            return
        if follow_layer_links(self._text, gone) != self._followed:
            self._render(gone=gone)


    def _flush_pending(self, final: bool = False) -> None:


        if self._pending:
            self._text += "".join(self._pending)
            self._pending = []
        elif not final or self._linked:
            return
        self._render(streaming=not final and not self._finished)

    def set_sources(self, items) -> None:

        self._sources.set_sources(items)
        self._sources.setVisible(bool(self._sources.sources()))
        self._sync_actions()

    def sources(self) -> list:
        return self._sources.sources()

    def set_wordless(self, wordless: bool) -> None:


        self._view.setVisible(not wordless)
        self._on_text_height(0)

    def set_restore(self, mode: str, tooltip: str = "", later: int = 0) -> None:







        mode = mode if mode in ("undo", "redo") else ""
        self._later = max(0, int(later or 0)) if mode == "undo" else 0
        if mode:
            label = self.tr("Redo changes") if mode == "redo" else self.tr("Undo changes")
            glyph = "lu.redo-2" if mode == "redo" else "lu.undo-2"
            self._restore.setText(label)
            self._restore.setIcon(icon_for(self._restore, glyph, 14, QColor(INK_2)))
            self._restore.setIconSize(QSize(14, 14))
            self._restore.setToolTip(tooltip)
            self._restore_tip = tooltip
            self._restore.setAccessibleName(label)
            self._restore.setAccessibleDescription(tooltip)
        self._restore_mode = mode
        self._sync_actions()

    def memory(self) -> MemoryButton:

        if self._memory is None:
            self._memory = MemoryButton(self._actions)
            row = self._actions.layout()
            row.insertWidget(row.indexOf(self._restore), self._memory, 0, Qt.AlignmentFlag.AlignVCenter)
        self._sync_actions()
        return self._memory

    def set_report_offer(self, shown: bool) -> None:
        if bool(shown) == self._report_offered:
            return
        self._report_offered = bool(shown)
        self._sync_actions()

    def _on_report(self) -> None:
        self.set_report_offer(False)
        self.report_clicked.emit()

    def restore_mode(self) -> str:
        return self._restore_mode

    def set_changes(self, row: QWidget, animate: bool = True) -> None:



        holder = QWidget(self)
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, SPACE_OUTER, 0, 0)
        box.setSpacing(0)
        box.addWidget(row)
        row.destroyed.connect(holder.deleteLater)
        self._col.insertWidget(self._col.indexOf(self._actions), holder)
        row.show()
        if animate:
            self._fade_up(row)
        self._on_text_height(0)

    def _sync_actions(self) -> None:

        has_sources = bool(self._sources.sources())
        rateable = self._finished and bool(self._text.strip()) and bool(self.run_id)
        copyable = self._finished and bool(self._text.strip())
        self._copy.setVisible(copyable)
        for thumb in self._thumbs.values():
            thumb.setVisible(rateable)
        shown = (has_sources or bool(self._restore_mode) or self._report_offered or copyable
                 or self._memory is not None)
        self._fit_actions()
        if shown != (not self._actions.isHidden()):
            self._actions.setVisible(shown)
            self._on_text_height(0)

    def _fit_actions(self) -> None:




        margins = self._col.contentsMargins()
        room = self.width() - margins.left() - margins.right()
        spacing = self._actions.layout().spacing()
        wanted = [
            (self._report, self._report_offered),
            (self._sources, bool(self._sources.sources())),
            (self._restore, bool(self._restore_mode)),
        ]
        restore_text = "" if not self._restore_mode else (
            self.tr("Redo changes") if self._restore_mode == "redo" else self.tr("Undo changes"))
        if self._restore.text() != restore_text:
            self._restore.setText(restore_text)
            self._restore.setToolTip(self._restore_tip)

        def width(widgets) -> int:
            parts = [w.sizeHint().width() for w in widgets]
            return sum(parts) + spacing * max(0, len(parts) - 1)

        memory = [self._memory] if self._memory is not None else []
        if memory:
            self._memory.show_words(True)
        kept = (memory + [w for w, on in wanted if on] + ([self._ask] if self._asking else [])
                + [t for t in (self._copy, *self._thumbs.values()) if not t.isHidden()])
        for widget, on in wanted[:2]:
            if on and width(kept) > room:
                kept.remove(widget)
        if self._restore in kept and width(kept) > room:
            self._restore.setText("")
            self._restore.setToolTip("\n".join(t for t in (restore_text, self._restore_tip) if t))
        if memory and width(kept) > room:
            self._memory.show_words(False)
        if self._ask in kept and width(kept) > room:
            kept.remove(self._ask)
        for widget, _on in wanted:
            widget.setVisible(widget in kept)
        self._ask.setVisible(self._ask in kept)

    def _on_copy(self) -> None:
        if not copy_answer(self._raw_text()):
            return
        self._copy.set_icon("lu.check", 14, QColor(GREEN))
        self._copy.setToolTip(self.tr("Copied"))
        self._copy_timer.start()
        self.copied.emit()

    def _reset_copy(self) -> None:
        self._copy.set_icon("lu.copy", 14, QColor(INK_3))
        self._copy.setToolTip(self.tr("Copy answer"))

    def set_rating(self, rating: str) -> None:

        rating = rating if rating in ("up", "down") else ""
        self._rating = rating
        for name, thumb in self._thumbs.items():
            thumb.show_chosen(name == rating)
        self._sync_actions()

    def ask(self) -> str:



        if self._rating:
            return "rated"
        if not (self._finished and self._text.strip() and self.run_id):
            return "gone"
        self._asking = True
        self._sync_actions()
        if self._ask.isHidden():
            self._asking = False
            return "narrow"
        self._thumbs["up"].set_tooltip(self.tr("Yes"))
        self._thumbs["down"].set_tooltip(self.tr("No"))
        return ""

    def end_ask(self) -> None:

        if not self._asking:
            return
        self._asking = False
        self._thumbs["up"].set_tooltip(self.tr("Good answer"))
        self._thumbs["down"].set_tooltip(self.tr("Bad answer"))
        self._fit_actions()

    def _on_thumb(self, rating: str) -> None:



        rating = "" if rating == self._rating else rating
        if self._asking and rating:

            self.end_ask()
            self.ask_answered.emit("yes" if rating == "up" else "no")
        self.set_rating(rating)
        self.rated.emit(rating)
        self._close_words()
        if rating != "down":
            return
        card = RatingCard(self)
        card.sent.connect(lambda code, text, r=rating: self.rating_words.emit(r, code, text))
        card.dismissed.connect(self._close_words)
        card.finished.connect(self._close_words)
        self._words = card
        self._col.addWidget(card)
        card.show()
        self._fade_up(card)

        self._on_text_height(0)

    def _close_words(self) -> None:
        card, self._words = self._words, None
        if card is None:
            return
        try:
            card.cleanup()
            card.hide()
            self._col.removeWidget(card)
            card.deleteLater()
        except RuntimeError:
            return
        self._on_text_height(0)

    def words_done(self, ok: bool) -> None:
        if self._words is not None:
            self._words.done(ok)
            self._on_text_height(0)

    def _fade_up(self, widget: QWidget) -> None:



        self._stop_fade()
        try:
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            fade = QPropertyAnimation(effect, b"opacity", widget)
            fade.setDuration(MOTION_FADE_MS)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(QEasingCurve.Type.OutQuint)
            fade.finished.connect(lambda: self._drop_effect(widget))






            fade.setProperty("faded_widget", widget)
            self._fade = fade
            fade.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        except (RuntimeError, AttributeError, TypeError):
            self._drop_effect(widget)

    def _stop_fade(self) -> None:

        fade, self._fade = self._fade, None
        if fade is None:
            return
        try:
            widget = fade.property("faded_widget")
        except (RuntimeError, AttributeError):
            widget = None
        try:
            fade.stop()
        except (RuntimeError, AttributeError):
            pass
        if widget is not None:
            self._drop_effect(widget)

    @staticmethod
    def _drop_effect(widget: QWidget) -> None:
        try:
            widget.setGraphicsEffect(None)
        except (RuntimeError, AttributeError):
            pass

    def cleanup(self) -> None:

        self._timer.stop()
        self._stop_fade()
        if self._words is not None:
            self._words.cleanup()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        extra = max(0, self.width() - 4 - _AGENT_MAX_WIDTH)
        margins = self._col.contentsMargins()
        if margins.right() != 2 + extra:
            self._col.setContentsMargins(2, 2, 2 + extra, 2)
        if not self._actions.isHidden():
            self._fit_actions()

    def _on_text_height(self, _height: int) -> None:









        self.updateGeometry()
        QTimer.singleShot(0, self._settle)

    def _settle(self) -> None:
        try:
            self.updateGeometry()
            layout = self.layout()
        except RuntimeError:
            return
        if layout is not None:
            layout.activate()


class StatusLine(QLabel):












    CLOCK_AFTER_S = 5.0

    def __init__(self, text: str = "", parent=None, reduced_motion=None):
        super().__init__(parent)
        self._reduced_motion = reduced_motion
        row = QHBoxLayout(self)

        row.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        row.setSpacing(GAP_PX)
        self.setMinimumHeight(BTN_SMALL_PX)
        self._dots = DotsLoader(self)
        row.addWidget(self._dots, 0, Qt.AlignmentFlag.AlignVCenter)
        self._label = ShimmerLabel("", self)
        self._label.setObjectName("statusText")
        row.addWidget(self._label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._time = quiet_label(self)
        row.addWidget(self._time, 0, Qt.AlignmentFlag.AlignVCenter)
        self._quiet = quiet_label(self)
        row.addWidget(self._quiet, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)
        self._clock_from = None
        self._clock = QTimer(self)
        self._clock.setInterval(250)
        self._clock.timeout.connect(self._tick_clock)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.set_text(text)
        self.start()

    def set_quiet(self, text: str) -> None:

        if text == self._quiet.text() and self._quiet.isVisibleTo(self) == bool(text):
            return
        self._quiet.setText(text)
        self._quiet.setVisible(bool(text) and self._clock_from is None)
        base = self._label.text()
        self.setAccessibleName(f"{base} · {text}" if text else base)
        self.updateGeometry()

    def set_clock(self, started: float | None) -> None:



        self._clock_from = started
        if started is None:
            self._clock.stop()
            self._time.hide()
            return
        self._tick_clock()
        self._clock.start()

    def _tick_clock(self) -> None:
        if self._clock_from is None:
            return
        spent = time.monotonic() - self._clock_from
        if spent >= self.CLOCK_AFTER_S:
            self._time.setText(format_elapsed(spent))
            self._time.show()

    def set_text(self, text: str) -> None:


        text = (text or "").rstrip(". \u2026")
        self._label.setText(text or self.tr("Thinking"))
        self.setAccessibleName(self._label.text())

    def text(self) -> str:
        return self._label.text()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QWidget.sizeHint(self)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QWidget.minimumSizeHint(self)

    def start(self) -> None:
        motion = not (callable(self._reduced_motion) and self._reduced_motion())
        for part in (self._dots, self._label):
            part.set_motion(motion)
            part.start()
        if self._clock_from is not None:
            self._clock.start()

    def stop(self) -> None:
        self._dots.stop()
        self._label.stop()
        self._clock.stop()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.start()

    def cleanup(self) -> None:

        self.stop()
