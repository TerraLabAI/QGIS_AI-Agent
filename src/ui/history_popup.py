# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
























from __future__ import annotations

import os
from datetime import datetime

from qgis.PyQt.QtCore import (
    QCoreApplication,
    QDateTime,
    QEvent,
    QLocale,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QBrush, QFont, QKeySequence, QMouseEvent, QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import drafts
from ..core.host_platform import prefers_reduced_motion
from ..core.i18n import layout_direction, words_locale
from ..core.numbers import as_float
from ..core.qt_compat import event_global_pos, one_shot
from ..core.settings import account_tag
from ..core.thread_search import filter_threads
from .card_base import on_screen
from .cards_click import PressSurface
from .confirm_dialog import ask_confirm
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .shared import SEARCH_HISTORY_KEYS, QShortcut, keep_on_screen, released_on, screen_area_at
from .style import (
    CARD_PADDING,
    EASE_ENTER,
    FONT_BASE,
    FONT_HINT,
    FONT_MICRO,
    HOVER_ON,
    INK,
    INK_3,
    LINE,
    LINE_STRONG,
    MOTION_POP_MS,
    RADIUS_CARD,
    RADIUS_CHIP,
    RED,
    SPACE_CARD,
    SURFACE,
    WEIGHT_MEDIUM,
    hover_pill,
    paint_shadow,
    qcolor,
)
from .widgets import IconButton, placeholder_ink, plain_tip



SHEET_MIN_WIDTH = 240
SHEET_MARGIN = 24
SHEET_TOP = 32
SEARCH_ROW_PX = 44
ROW_HEIGHT = 33
_ROW_RADIUS = RADIUS_CHIP
_ROW_PAD_X = 8
_LIST_PAD = 4
_SHADOW = 16
_SEARCH_GLYPH = 14
_MAX_ROWS = 60
_POP_RISE = 4
_BIN_PX = 28


_QUERY_DEBOUNCE_MS = 100
_META_MAX_PX = 96

_SHEET_QSS = scale_qss_font_px(
    f"QFrame#historySheet {{ background: {SURFACE};"
    f" border: 1px solid {LINE_STRONG}; border-radius: {RADIUS_CARD}px; }}"
    f"QLineEdit#historySearch {{ background: transparent; border: none;"
    f" padding: 0; font-size: {FONT_BASE}px; color: {INK};"
    f" selection-background-color: {LINE_STRONG}; }}"
    f"QFrame#historyRule {{ background: {LINE}; border: none; max-height: 1px; min-height: 1px; }}"
    f"QLabel#historySection {{ font-size: {FONT_MICRO}px; font-weight: {WEIGHT_MEDIUM}; color: {INK_3};"
    f" padding: 5px {_ROW_PAD_X}px 6px {_ROW_PAD_X}px; background: transparent; }}"
    f"QLabel#historyEmpty {{ font-size: {FONT_BASE}px; color: {INK_3};"
    " padding: 24px 8px; background: transparent; }"
    f"QLabel#historyTitle {{ font-size: {FONT_BASE}px; color: {INK}; background: transparent; }}"
    f"QLabel#historyMeta {{ font-size: {FONT_HINT}px; color: {INK_3}; background: transparent; }}"
    "QScrollArea#historyScroll { background: transparent; border: none; }"
    "QScrollArea#historyScroll > QWidget > QWidget { background: transparent; }"
    "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }"
    f"QScrollBar::handle:vertical {{ background: {LINE_STRONG};"
    f" border-radius: {RADIUS_CHIP}px; min-height: 24px; }}"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
)


def tr(text: str) -> str:
    return QCoreApplication.translate("HistoryPopup", text)




_CLOCK_SKEW_S = 120


def relative_time(iso: str, now: QDateTime | None = None) -> str:


    if not iso:
        return ""
    stamp = QDateTime.fromString(iso, Qt.DateFormat.ISODate)
    if not stamp.isValid():
        return iso
    stamp = stamp.toLocalTime()
    now = (now or QDateTime.currentDateTime()).toLocalTime()
    seconds = stamp.secsTo(now)
    if seconds < 0:





        if -seconds <= _CLOCK_SKEW_S:
            return tr("Just now")
        return QLocale().toString(stamp.date(), QLocale.FormatType.ShortFormat)
    if seconds < 60:
        return tr("Just now")
    minutes = seconds // 60
    if minutes < 60:
        return tr("{n} min ago").format(n=minutes)
    hours = minutes // 60
    if hours < 24 and stamp.date() == now.date():
        return tr("{n} h ago").format(n=hours)
    days = stamp.date().daysTo(now.date())
    if days <= 1:
        return tr("Yesterday")
    if days < 7:
        return tr("{n} days ago").format(n=days)
    return QLocale().toString(stamp.date(), QLocale.FormatType.ShortFormat)


def row_time(iso: str, now: QDateTime | None = None) -> str:


    if not iso:
        return ""
    stamp = QDateTime.fromString(iso, Qt.DateFormat.ISODate)
    if not stamp.isValid():
        return ""
    stamp = stamp.toLocalTime()
    now = (now or QDateTime.currentDateTime()).toLocalTime()
    locale = QLocale()
    days = stamp.date().daysTo(now.date())
    if days <= 0:
        return locale.toString(stamp.time(), QLocale.FormatType.ShortFormat)
    if days < 7:


        return words_locale().dayName(stamp.date().dayOfWeek(), QLocale.FormatType.ShortFormat)
    return locale.toString(stamp.date(), QLocale.FormatType.ShortFormat)


BAND_TODAY = "today"
BAND_YESTERDAY = "yesterday"
BAND_WEEK = "week"
BAND_MONTH = "month"
BAND_OLDER = "older"


def _local_date(iso: str):





    text = str(iso or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return stamp.date()
    return stamp.astimezone().date()


def date_band(iso: str, now=None) -> str:

    day = _local_date(iso)
    if day is None:
        return BAND_OLDER
    today = _local_date(now) if isinstance(now, str) else (now or datetime.now().astimezone())
    today = today if not hasattr(today, "date") else today.date()
    days = (today - day).days
    if days <= 0:
        return BAND_TODAY
    if days == 1:
        return BAND_YESTERDAY
    if days < 7:
        return BAND_WEEK
    if days < 30:
        return BAND_MONTH
    return BAND_OLDER


def band_label(band: str) -> str:
    return {
        BAND_TODAY: tr("Today"),
        BAND_YESTERDAY: tr("Yesterday"),
        BAND_WEEK: tr("Previous 7 days"),
        BAND_MONTH: tr("Previous 30 days"),
    }.get(band, tr("Older"))


def _same_project(left: str, right: str) -> bool:







    left, right = str(left or ""), str(right or "")
    if not left or not right:
        return left == right
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _project_name(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").split("/")[-1]


def group_threads(items: list, current_project: str, now=None) -> list:




    today = now or datetime.now().astimezone().date()
    bands = {band: [] for band in (BAND_TODAY, BAND_YESTERDAY, BAND_WEEK, BAND_MONTH, BAND_OLDER)}
    others = []
    for item in items:
        if _same_project(str(item.get("project_path") or ""), current_project):
            stamp = str(item.get("updated_at") or item.get("updated_at_iso") or "")
            bands[date_band(stamp, today)].append(item)
        else:
            others.append(item)
    sections = [(band_label(band), rows) for band, rows in bands.items() if rows]
    if others:
        sections.append((tr("Other projects"), others))
    return sections


class _Row(PressSurface):



    delete_clicked = pyqtSignal()

    def __init__(self, title: str, deletable: bool = False, parent=None, meta: str = ""):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(scale_px_length(ROW_HEIGHT))
        self._hover = False
        self._down = False
        self._selected = False

        self._current = False
        self._full_title = title
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        row.setContentsMargins(_ROW_PAD_X, 0, _ROW_PAD_X - 4, 0)
        row.setSpacing(SPACE_CARD)
        self._title = QLabel(self)
        self._title.setObjectName("historyTitle")
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self._title, 1, Qt.AlignmentFlag.AlignVCenter)
        self._full_meta = meta
        self.setAccessibleDescription(meta)
        self._meta = QLabel(self)
        self._meta.setObjectName("historyMeta")
        self._meta.setTextFormat(Qt.TextFormat.PlainText)
        self._meta.setVisible(bool(meta))
        row.addWidget(self._meta, 0, Qt.AlignmentFlag.AlignVCenter)
        self._delete = None
        if deletable:


            self._delete = IconButton(self, "trash", 14, tr("Delete chat"))
            self._delete.setAccessibleName(tr("Delete chat: {title}").format(title=title))
            self._delete.setFixedSize(_BIN_PX, _BIN_PX)
            self._delete.clicked.connect(self.delete_clicked.emit)
            self._delete.hide()
        self._elide()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._sync_delete()
        self.update()

    def set_current(self, current: bool) -> None:

        self._current = bool(current)
        self.setAccessibleDescription(", ".join(
            w for w in ((tr("Open") if self._current else ""), self._full_meta) if w))
        font = self._title.font()
        font.setWeight(QFont.Weight.DemiBold if self._current else QFont.Weight.Normal)
        self._title.setFont(font)
        self._elide()
        self.update()

    def _sync_delete(self) -> None:
        if self._delete is None:
            return
        showing = self._hover or self._selected or self._current
        self._delete.setVisible(showing)
        if showing:
            self._delete.move(self.width() - _BIN_PX - 2, (self.height() - _BIN_PX) // 2)
            self._delete.raise_()

        self._meta.setVisible(bool(self._full_meta) and not showing)
        self._elide()

    def _elide(self) -> None:
        meta_width = 0
        bin_showing = self._delete is not None and self._delete.isVisibleTo(self)
        if bin_showing:
            meta_width = _BIN_PX - 4
        elif self._full_meta:
            meta_width = min(_META_MAX_PX, self._meta.fontMetrics().horizontalAdvance(self._full_meta) + 4)


            self._meta.setText(self._meta.fontMetrics().elidedText(
                self._full_meta, Qt.TextElideMode.ElideMiddle, max(24, meta_width)))
        width = self.width() - 2 * _ROW_PAD_X - meta_width - (8 if meta_width else 0)
        metrics = self._title.fontMetrics()
        self._title.setText(metrics.elidedText(self._full_title, Qt.TextElideMode.ElideRight, max(40, width)))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._sync_delete() if self._delete is not None else self._elide()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self._sync_delete()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self._sync_delete()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802

        if event.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._down = False
        self.update()
        if released_on(self, event):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):  # noqa: N802



        if self._hover or self._selected or self._current:
            painter = QPainter(self)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                ground = qcolor(HOVER_ON) if self._current or self._down else hover_pill()
                painter.setBrush(QBrush(ground))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                        _ROW_RADIUS, _ROW_RADIUS)
            finally:
                painter.end()
        super().paintEvent(event)


class HistoryPopup(QWidget):




    thread_selected = pyqtSignal(str)
    new_thread_requested = pyqtSignal()
    thread_delete_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setLayoutDirection(layout_direction())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("historyPopupHost")
        self._threads: list = []
        self._current_project = ""
        self._current_thread = ""
        self._rows: list = []
        self._built_key = None
        self._drafts: set = set()
        self._selected = -1



        self._limit = _MAX_ROWS
        self._final = QPoint()
        self._toggles: list = []
        self._query_timer = one_shot(self, self._rebuild, _QUERY_DEBOUNCE_MS)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        outer.setSpacing(0)
        self._frame = QFrame(self)
        self._frame.setObjectName("historySheet")
        self._frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._frame.setStyleSheet(_SHEET_QSS)
        outer.addWidget(self._frame)
        col = QVBoxLayout(self._frame)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        head_host = QWidget(self._frame)
        head_host.setFixedHeight(scale_px_length(SEARCH_ROW_PX))
        head = QHBoxLayout(head_host)
        head.setContentsMargins(CARD_PADDING, 0, CARD_PADDING, 0)
        head.setSpacing(SPACE_CARD)
        self._search_glyph = QLabel(head_host)
        self._search_glyph.setFixedSize(_SEARCH_GLYPH, _SEARCH_GLYPH)
        self._search_glyph.setPixmap(pixmap_for(head_host, "search", _SEARCH_GLYPH, qcolor(INK_3)))
        head.addWidget(self._search_glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self._search = QLineEdit(head_host)
        self._search.setObjectName("historySearch")
        self._search.setPlaceholderText(self.tr("Search chats..."))
        placeholder_ink(self._search)
        self._search.setClearButtonEnabled(False)
        self._search.textChanged.connect(self._on_query)
        self._search.installEventFilter(self)
        head.addWidget(self._search, 1, Qt.AlignmentFlag.AlignVCenter)
        col.addWidget(head_host)
        rule = QFrame(self._frame)
        rule.setObjectName("historyRule")
        rule.setFrameShape(QFrame.Shape.NoFrame)
        col.addWidget(rule)

        self._scroll = QScrollArea(self._frame)
        self._scroll.setObjectName("historyScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._content = QWidget(self._scroll)
        self._list = QVBoxLayout(self._content)
        self._list.setContentsMargins(_LIST_PAD, _LIST_PAD, _LIST_PAD, _LIST_PAD)
        self._list.setSpacing(0)
        self._scroll.setWidget(self._content)
        col.addWidget(self._scroll, 1)

        self._pop = QVariantAnimation(self)
        self._pop.setDuration(MOTION_POP_MS)
        self._pop.setEasingCurve(EASE_ENTER)
        self._pop.valueChanged.connect(self._on_pop)
        self._rise = _POP_RISE
        self._search_shortcut = None
        try:
            shortcut = QShortcut(QKeySequence(SEARCH_HISTORY_KEYS), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self.focus_search)
            self._search_shortcut = shortcut
        except (AttributeError, RuntimeError, TypeError):
            self._search_shortcut = None
        self._rebuild()

    def focus_search(self) -> None:

        try:
            self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._search.selectAll()
        except (AttributeError, RuntimeError):
            pass

    def set_threads(self, items, current_project_path: str | None = None) -> None:
        self._threads = [i for i in (items or []) if isinstance(i, dict) and i.get("id")]
        if current_project_path is not None:
            self._current_project = str(current_project_path or "")



        if self.isVisible():
            self._rebuild()

    def set_current_project(self, path: str) -> None:
        self._current_project = str(path or "")
        if self.isVisible():
            self._rebuild()

    def set_current_thread(self, thread_id: str) -> None:
        self._current_thread = str(thread_id or "")
        if self.isVisible():
            self._rebuild()

    def threads(self) -> list:
        return list(self._threads)

    def set_toggles(self, *widgets: QWidget) -> None:

        self._toggles = [w for w in widgets if w is not None]

    def _on_toggle(self, point: QPoint) -> bool:
        return any(w.isVisible() and w.rect().contains(w.mapFromGlobal(point)) for w in self._toggles)

    def mousePressEvent(self, event):  # noqa: N802










        if self._frame.geometry().contains(event.pos()):
            super().mousePressEvent(event)
            return
        point = event_global_pos(event)
        on_toggle = self._on_toggle(point)
        in_margin = self.rect().contains(event.pos())
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, on_toggle)
        event.accept()
        self.close()
        if in_margin and not on_toggle:
            self._hand_press_on(point, event)

    def _hand_press_on(self, point: QPoint, event) -> None:


        window = self.parentWidget().window() if self.parentWidget() is not None else None
        handle = window.windowHandle() if window is not None else None
        local = window.mapFromGlobal(point) if window is not None else QPoint()
        if handle is None or not window.rect().contains(local):
            return
        local = QPointF(local)
        QCoreApplication.sendEvent(handle, QMouseEvent(
            QEvent.Type.MouseButtonPress, local, local, QPointF(point),
            event.button(), event.buttons(), event.modifiers()))

    def show_over(self, panel: QWidget) -> None:

        width = max(SHEET_MIN_WIDTH, panel.width() - SHEET_MARGIN)
        self._search.clear()
        self._limit = _MAX_ROWS
        self._rebuild()
        self.setFixedWidth(width + 2 * _SHADOW)
        self._fit_height(max(160, panel.height() - SHEET_TOP - SHEET_MARGIN))
        origin = panel.mapToGlobal(QPoint(0, 0))
        x = origin.x() + (panel.width() - self.width()) // 2
        y = origin.y() + SHEET_TOP - _SHADOW


        centre = origin + QPoint(panel.width() // 2, SHEET_TOP)
        area = screen_area_at(centre, panel)
        self._final = QPoint(*keep_on_screen(x, y, self.width(), self.height(), area))
        self.move(self._final)
        self.show()
        self._pop_in(panel)
        self._search.setFocus(Qt.FocusReason.PopupFocusReason)

    def show_under(self, button: QWidget, panel: QWidget | None = None) -> None:

        self.show_over(panel or button.window())

    def _fit_height(self, cap: int) -> None:


        self._list.activate()
        rows = self._list.sizeHint().height()
        chrome = scale_px_length(SEARCH_ROW_PX) + 1 + 2
        self.setFixedHeight(min(cap, rows + chrome) + 2 * _SHADOW)

    def _pop_in(self, panel: QWidget) -> None:


        self._pop.stop()
        if not on_screen(panel):
            self.setWindowOpacity(1.0)
            return
        self._rise = 0 if prefers_reduced_motion() else _POP_RISE
        self.setWindowOpacity(0.0)
        self._pop.setStartValue(0.0)
        self._pop.setEndValue(1.0)
        self._pop.start()

    def paintEvent(self, event):  # noqa: N802
        paint_shadow(self, self._frame.geometry(), RADIUS_CARD, "overlay")
        super().paintEvent(event)

    def _on_pop(self, value) -> None:
        progress = as_float(value, 1.0)
        self.setWindowOpacity(progress)
        self.move(QPoint(self._final.x(), self._final.y() + int(self._rise * (1.0 - progress))))

    def hideEvent(self, event):  # noqa: N802
        self._pop.stop()



        self._query_timer.stop()
        super().hideEvent(event)

    def _clear_rows(self) -> None:
        self._rows = []
        self._selected = -1
        self._built_key = None
        while self._list.count():
            item = self._list.takeAt(0)
            widget = item.widget()
            if widget is not None:


                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _on_query(self, _text: str) -> None:


        self._limit = _MAX_ROWS
        self._query_timer.start()

    def _rebuild(self) -> None:
        query = self._search.text().strip()







        self._drafts = drafts.chats_with_drafts(account_tag())
        key = (tuple((str(t.get("id")), str(t.get("title") or ""),
                     str(t.get("project_path") or ""),
                     str(t.get("updated_at") or t.get("updated_at_iso") or ""))
                     for t in self._threads),
               self._current_project, self._current_thread, query, self._limit, frozenset(self._drafts),
               datetime.now().date())
        if key == self._built_key and self._list.count():
            self._select(0 if query and self._rows else -1)
            return
        self._clear_rows()
        self._built_key = key
        threads = filter_threads(self._threads, query)

        if not self._threads:
            self._list.addWidget(self._empty(self.tr("No chats yet")))
        elif not threads:
            self._list.addWidget(self._empty(self.tr("No chats match")))
        elif query:

            for item in threads[:self._limit]:
                self._add_row(self._thread_row(item))
            self._add_more_row(len(threads))
        else:
            shown = 0
            for label, items in group_threads(threads, self._current_project):
                items = items[:max(0, self._limit - shown)]
                if not items:
                    break
                self._list.addWidget(self._section(label))
                for item in items:
                    self._add_row(self._thread_row(item))
                shown += len(items)
            self._add_more_row(len(threads))
        self._list.addStretch(1)
        self._select(0 if query and self._rows else -1)

    def _add_row(self, row: _Row) -> None:
        self._rows.append(row)
        self._list.addWidget(row)

    def _add_more_row(self, total: int) -> None:






        if total <= self._limit:
            return
        row = _Row(self.tr("Show older chats"), False, self._content,
                   meta=QLocale().toString(total - self._limit))
        row.clicked.connect(self._show_more)
        self._add_row(row)

    def _show_more(self) -> None:
        at = self._selected
        self._limit += _MAX_ROWS
        self._rebuild()
        if 0 <= at < len(self._rows):
            self._select(at)

    def _section(self, text: str) -> QLabel:

        label = QLabel(text, self._content)
        label.setObjectName("historySection")
        label.setIndent(0)
        return label

    def _empty(self, text: str) -> QLabel:
        label = QLabel(text, self._content)
        label.setObjectName("historyEmpty")
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        return label

    def _thread_row(self, item: dict) -> _Row:
        thread_id = str(item.get("id") or "")
        title = str(item.get("title") or self.tr("Untitled chat")).strip()
        when = relative_time(str(item.get("updated_at") or item.get("updated_at_iso") or ""))
        path = str(item.get("project_path") or "")
        project = _project_name(path) or self.tr("Unsaved project")



        mine = _same_project(path, self._current_project)
        if self._search.text().strip():
            meta = when if mine else project
        else:
            meta = row_time(str(item.get("updated_at") or item.get("updated_at_iso") or "")) if mine else project
        if thread_id != self._current_thread and thread_id in self._drafts:
            meta = self.tr("Draft") + (" · " + meta if meta else "")
        row = _Row(title, True, self._content, meta=meta)

        row.setToolTip("<br>".join(plain_tip(p) for p in (title, "  ·  ".join(q for q in (when, project) if q)) if p))
        row.set_current(thread_id == self._current_thread)
        row.clicked.connect(lambda _c=False, t=thread_id: self._on_pick(t))
        row.delete_clicked.connect(lambda t=thread_id: self._on_delete(t))
        return row

    def _select(self, index: int) -> None:
        if not self._rows:
            self._selected = -1
            return
        index = max(-1, min(index, len(self._rows) - 1))
        if index != self._selected:
            if 0 <= self._selected < len(self._rows):
                self._rows[self._selected].set_selected(False)
            if index >= 0:
                self._rows[index].set_selected(True)
        self._selected = index
        if index >= 0:
            self._scroll.ensureWidgetVisible(self._rows[index], 0, 4)

    def _move(self, step: int) -> None:
        if not self._rows:
            return
        if self._selected < 0:
            self._select(0 if step > 0 else len(self._rows) - 1)
        else:
            self._select((self._selected + step) % len(self._rows))

    def _activate(self) -> None:
        if 0 <= self._selected < len(self._rows):
            self._rows[self._selected].click()

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if self._query_timer.isActive() and key in (
                    Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._query_timer.stop()
                self._rebuild()
            if key == Qt.Key.Key_Down:
                self._move(1)
                return True
            if key == Qt.Key.Key_Up:
                self._move(-1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate()
                return True
            if key == Qt.Key.Key_Escape:
                if self._search.text():
                    self._search.clear()
                else:
                    self.hide()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def _on_pick(self, thread_id: str) -> None:
        self.hide()
        self.thread_selected.emit(thread_id)

    def _on_delete(self, thread_id: str) -> None:


        title = next((str(t.get("title") or "") for t in self._threads
                      if str(t.get("id") or "") == thread_id), "")
        host = self.parentWidget().window() if self.parentWidget() is not None else None
        self.hide()
        if not ask_confirm(
            host,
            window_title=self.tr("Delete chat"),
            title=self.tr("Delete chat?"),
            points=(("trash", self.tr('This deletes "{title}" and the project versions saved with it. '
                                      "It cannot be undone.").format(title=title or self.tr("Untitled chat"))),),
            cancel_text=self.tr("Cancel"),
            confirm_text=self.tr("Delete chat"),
            glyph="trash",
            accent=RED,
        ):
            self.move(self._final)
            self.setWindowOpacity(1.0)
            self.show()
            self._search.setFocus(Qt.FocusReason.PopupFocusReason)
            return
        self._threads = [t for t in self._threads if str(t.get("id") or "") != thread_id]
        self._rebuild()
        self.thread_delete_requested.emit(thread_id)

    def _on_new_thread(self) -> None:
        self.hide()
        self.new_thread_requested.emit()
