# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, QEvent, QPoint, QRectF, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from ...core import source_rows
from ...core.country_names import country_name
from ...core.qt_compat import event_global_pos
from ..icons import pixmap_for
from ..mention_search import fold
from ..shared import keep_on_screen, screen_area_at, settle_hover, show_popped
from ..style import paint_shadow
from ..widgets import ElidedLabel, FlowLayout, plain_tip
from . import common as C
from . import keys
from .parts import label, search_pill
from .pictures import wear_square_mark
from .pressable import Pressable, labels_through
from .themes import theme_glyph, theme_label

COUNTRY, THEME, PUBLISHER = "country", "theme", "publisher"
_GLYPHS = {COUNTRY: "pin", THEME: "layers", PUBLISHER: "lu.building-2"}
_PILL_H, _PILL_TEXT_W = 32, 220
_SHADOW = 16
_LIST_W, _ROW_H, _MAX_ROWS = 320, 36, 9
_FIND_WAIT_MS = 250


def _tr(text: str) -> str:
    return QCoreApplication.translate("SourceFilters", text)


def filter_name(kind: str) -> str:
    return {COUNTRY: _tr("Country"), THEME: _tr("Theme"), PUBLISHER: _tr("Publisher")}[kind]


def value_name(kind: str, value: str) -> str:

    if kind == THEME:
        return theme_label(value)
    if kind == COUNTRY:
        return {"global": _tr("Worldwide"), "EUROPE": _tr("Europe")}.get(value) or country_name(value)
    return value


class _Pill(Pressable):


    cleared = pyqtSignal()

    def __init__(self, kind: str, parent: QWidget):
        height = C.px(_PILL_H)
        super().__init__(parent, radius=height // 2)
        self.kind, self.value = kind, ""
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(12), 0, C.px(4), 0)
        row.setSpacing(C.px(6))
        self._glyph = QLabel(self)
        self._glyph.setStyleSheet("background: transparent;")
        row.addWidget(self._glyph)
        self._words = label(self, "")
        self._words.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self._words)
        self._end = Pressable(self, radius=C.px(12), focus=Qt.FocusPolicy.NoFocus)
        self._end.setFixedSize(C.px(24), C.px(24))
        inside = QHBoxLayout(self._end)
        inside.setContentsMargins(0, 0, 0, 0)
        self._mark = QLabel(self._end)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mark.setStyleSheet("background: transparent;")
        inside.addWidget(self._mark)
        self._end.clicked.connect(lambda _c=False: self.cleared.emit() if self.value else self.click())
        row.addWidget(self._end)
        labels_through(self)
        self.set_value("")

    def set_value(self, value: str) -> None:
        self.value = value
        on = bool(value)
        self._rest = (lambda: C.T.selected) if on else None
        ink = C.T.text if on else C.T.text_2
        full = value_name(self.kind, value) if on else filter_name(self.kind)
        self._words.setStyleSheet(C.text_qss(C.BODY_PX, ink, C.MEDIUM if on else 400))
        self._words.ensurePolished()
        shown = self._words.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, C.px(_PILL_TEXT_W))
        self._words.setText(shown)
        self.setToolTip(plain_tip(full) if shown != full else "")
        self._glyph.setPixmap(pixmap_for(self._glyph, C.line_glyph(_GLYPHS[self.kind]), 14, QColor(ink)))
        self._mark.setPixmap(pixmap_for(self._mark, C.line_glyph("close" if on else "chevron_down"), 14, QColor(ink)))
        self.setAccessibleName(f"{filter_name(self.kind)}: {full}" if on else full)
        self._end.setAccessibleName(_tr("Remove this filter") if on else full)
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.has_ring():
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(C.T.text if self.value else C.T.border), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            radius = self.height() / 2.0 - 0.5
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        finally:
            painter.end()


class _Choice(Pressable):


    def __init__(self, kind: str, value: str, count: int, on: bool, logo_url: str, parent: QWidget):
        super().__init__(parent, radius=C.px(8), focus=Qt.FocusPolicy.NoFocus)
        self.value = value
        self.name = value_name(kind, value)
        self.setFixedHeight(C.px(_ROW_H))
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(8), 0, C.px(8), 0)
        row.setSpacing(C.px(8))
        if kind != COUNTRY:
            mark = QLabel(self)
            if kind == PUBLISHER:
                wear_square_mark(mark, {"name": value, "logo_url": logo_url, "tile_glyph": _GLYPHS[PUBLISHER]},
                                 C.accent_of("national"), C.px(24), C.px(6), 2.0)
            else:
                mark.setPixmap(pixmap_for(mark, C.line_glyph(theme_glyph(value, "")), 16, QColor(C.T.text_2)))
                mark.setStyleSheet("background: transparent;")
            row.addWidget(mark)
        words = ElidedLabel(self.name, self)
        words.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text, C.MEDIUM if on else 400))
        row.addWidget(words, 1)
        number = C.ui_locale().toString(int(count))
        row.addWidget(label(self, number, C.SMALL_PX, C.T.text_2))
        if on:
            check = QLabel(self)
            check.setPixmap(pixmap_for(check, C.line_glyph("check"), 14, QColor(C.T.text)))
            check.setStyleSheet("background: transparent;")
            row.addWidget(check)
        labels_through(self)
        self.setAccessibleName(f"{self.name}, {number}")

    def background(self):
        return super().background() or (QColor(C.T.hover) if self._focused else None)

    def _draw_ring(self) -> bool:
        return False


class _PickList(QWidget):


    picked = pyqtSignal(str)
    find_changed = pyqtSignal(str)

    def __init__(self, pill: _Pill):
        super().__init__(pill, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setLayoutDirection(pill.layoutDirection())
        self._pill = pill
        self._values: list = []
        self._rows: list = []
        self._at = -1
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        self._card = QFrame(self)
        self._card.setObjectName("filterCard")
        self._card.setStyleSheet(f"QFrame#filterCard {{ background: {C.T.bg}; border: 1px solid {C.T.border};"
                                 f" border-radius: {C.px(C.RADIUS_TILE)}px; }}")
        outer.addWidget(self._card)
        col = QVBoxLayout(self._card)
        col.setContentsMargins(C.px(8), C.px(8), C.px(8), C.px(8))
        col.setSpacing(C.px(8))
        words = {COUNTRY: _tr("Search a country"), THEME: _tr("Search a theme"),
                 PUBLISHER: _tr("Search a publisher")}[pill.kind]
        self._field: QLineEdit = search_pill(self._card, "filterSearch", words)
        self._field.installEventFilter(self)
        self._field.textChanged.connect(self._on_text)
        col.addWidget(self._field)
        self._scroll = QScrollArea(self._card)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(C.scroll_qss())
        self._body = QWidget(self._scroll)
        self._list = QVBoxLayout(self._body)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(0)
        self._scroll.setWidget(self._body)
        self._scroll.setFixedHeight(C.px(_ROW_H) * _MAX_ROWS)
        col.addWidget(self._scroll)
        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(_FIND_WAIT_MS)
        self._wait.timeout.connect(lambda: self.find_changed.emit(self._field.text().strip()))
        self._note(_tr("Loading..."))

    def find(self) -> str:
        return self._field.text().strip()

    def set_values(self, values: list) -> None:

        self._values = values
        self._fill()

    def fail(self) -> None:
        self._values = []
        self._note(_tr("The list could not be loaded. Close it and try again."))

    def _on_text(self, _text: str) -> None:
        if self._pill.kind == PUBLISHER:
            self._wait.start()
        else:
            self._fill()

    def _empty(self) -> None:
        self._rows, self._at = [], -1
        while self._list.count():
            widget = self._list.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _note(self, text: str) -> None:
        self._empty()
        note = label(self._body, text, C.BODY_PX, C.T.text_2, wrap=True)
        note.setContentsMargins(C.px(8), C.px(8), C.px(8), C.px(8))
        self._list.addWidget(note)
        self._list.addStretch(1)

    def _fill(self) -> None:
        words = fold(self.find()).split() if self._pill.kind != PUBLISHER else []
        kept = [v for v in self._values
                if all(word in fold(value_name(self._pill.kind, v[0])) for word in words)]
        if not kept:
            self._note(_tr("Nothing found."))
            return
        self._empty()
        for value, count, logo_url in kept:
            row = _Choice(self._pill.kind, value, count, value == self._pill.value, logo_url, self._body)
            row.clicked.connect(lambda _c=False, v=value: self._pick(v))
            self._list.addWidget(row)
            self._rows.append(row)
        self._list.addStretch(1)
        self._scroll.verticalScrollBar().setValue(0)
        self._move_to(0 if self.find() else -1)

    def _move_to(self, index: int) -> None:
        if 0 <= self._at < len(self._rows):
            self._rows[self._at].set_focused(False)
        self._at = index if 0 <= index < len(self._rows) else -1
        if self._at >= 0:
            self._rows[self._at].set_focused(True)
            keys.reveal(self._rows[self._at])

    def _pick(self, value: str) -> None:
        self.hide()
        self.picked.emit(value)

    def open_under(self) -> None:
        pill = self._pill
        self._card.setFixedWidth(C.px(_LIST_W))
        self.adjustSize()
        at = pill.mapToGlobal(QPoint(0, 0))
        area = screen_area_at(at, pill)
        height = self.height() - 2 * _SHADOW
        y, below = at.y() + pill.height() + C.px(4), True
        if area is not None and y + height > area.bottom() and at.y() - C.px(4) - height >= area.top():
            y, below = at.y() - C.px(4) - height, False
        self.move(*keep_on_screen(at.x() - _SHADOW, y - _SHADOW, self.width(), self.height(), area))
        show_popped(self, below)
        self._field.setFocus(Qt.FocusReason.PopupFocusReason)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (keys.DOWN, keys.UP):
                last = len(self._rows) - 1
                self._move_to(min(last, self._at + 1) if key == keys.DOWN else max(0, self._at - 1))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if 0 <= self._at < len(self._rows):
                    self._pick(self._rows[self._at].value)
                return True
            if key == Qt.Key.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):  # noqa: N802


        pill = self._pill
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay,
                          pill.rect().contains(pill.mapFromGlobal(event_global_pos(event))))
        super().mousePressEvent(event)

    def paintEvent(self, event):  # noqa: N802
        paint_shadow(self, self._card.geometry(), C.px(C.RADIUS_TILE), "overlay")
        super().paintEvent(event)

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._wait.stop()
        settle_hover(self._pill)


class FilterBar(QWidget):


    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._flow = FlowLayout(self, C.px(8), C.px(8))
        self._flow.setContentsMargins(0, 0, 0, 0)
        self._pills = {}
        self._offers: dict = {}
        self._list: _PickList | None = None
        self._reply = None
        for kind in (COUNTRY, THEME, PUBLISHER):
            pill = _Pill(kind, self)
            pill.clicked.connect(lambda _c=False, k=kind: self._open(k))
            pill.cleared.connect(lambda k=kind: self.set(k, ""))
            self._flow.addWidget(pill)
            self._pills[kind] = pill

    def values(self) -> dict:
        return {kind: pill.value for kind, pill in self._pills.items()}

    def active(self) -> bool:
        return any(pill.value for pill in self._pills.values())

    def set(self, kind: str, value: str) -> None:
        if self._pills[kind].value == value:
            return
        self._pills[kind].set_value(value)
        self._flow.invalidate()
        self.updateGeometry()
        self.changed.emit()

    def clear(self) -> bool:

        if not self.active():
            return False
        for pill in self._pills.values():
            pill.set_value("")
        self._flow.invalidate()
        self.updateGeometry()
        self.changed.emit()
        return True

    def keep_offers(self, filters: dict, doc: dict) -> None:

        if isinstance(doc.get("countries"), list) and isinstance(doc.get("publishers"), list):
            self._offers = {"for": dict(filters), "doc": doc}

    def _open(self, kind: str) -> None:
        if self._list is not None:
            self._list.hide()
            self._list.deleteLater()
        self._list = popup = _PickList(self._pills[kind])
        popup.picked.connect(lambda value, k=kind: self.set(k, value))
        popup.find_changed.connect(lambda _text, k=kind: self._ask(k))
        if self._offers.get("for") == self.values():
            popup.set_values(_offered(kind, self._offers["doc"]))
        else:
            self._ask(kind)
        popup.open_under()

    def _ask(self, kind: str) -> None:
        source_rows.abort(self._reply)
        popup, filters, find = self._list, self.values(), self._list.find() if kind == PUBLISHER else ""

        def received(doc: dict, error: str) -> None:
            self._reply = None
            if popup is not self._list:
                return
            if error:
                popup.fail()
                return
            if not find:
                self.keep_offers(filters, doc)
            popup.set_values(_offered(kind, doc))

        self._reply = source_rows.offers(received, filters, find)


def _offered(kind: str, doc: dict) -> list:

    if kind == PUBLISHER:
        return [(str(p.get("name") or ""), int(p.get("n") or 0), str(p.get("logo_url") or ""))
                for p in doc.get("publishers") or [] if isinstance(p, dict) and p.get("name")]
    pairs = [(str(pair[0]), int(pair[1]), "") for pair in doc.get("countries" if kind == COUNTRY else "themes") or []
             if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]]
    mine, _language = source_rows.user_place()
    return sorted(pairs, key=lambda pair: pair[0] != mine if kind == COUNTRY else pair[0] == "other")
