# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















from __future__ import annotations

import re
import time

from qgis.PyQt.QtCore import (
    QAbstractAnimation,
    QEvent,
    QRectF,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.numbers import as_int
from ..core.qt_compat import one_shot
from . import option_picture
from .card_base import _UNBOUNDED_PX, _Card, plain_label, reduced_motion
from .card_controls import (
    _ASK_CARD_QSS,
    _ASK_DONE_QSS,
    _ASK_LABEL_QSS,
    _ASK_MARGINS,
    _BTN_GHOST_PILL,
    _BTN_PRIMARY_PILL,
    _OPTION_ROW_QSS,
    _OPTION_TEXT_QSS,
    _ROW_PX,
    AnswerFooter,
    FoldMixin,
    _GlyphButton,
    _Mark,
    _pill,
    ask_head,
)
from .cards_click import _ClickRow
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import icon_for
from .style import (
    ACCENT,
    ACCENT_BORDER,
    ACCENT_INK,
    ACCENT_TINT,
    CARD_PADDING,
    EASE_ENTER,
    FIELD,
    FONT_BASE,
    FONT_HINT,
    HAIRLINE,
    HIT_PX,
    HOVER,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    LINE_INPUT,
    MOTION_MOVE_MS,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    USER_PILL_LINE,
    qcolor,
    repolish,
)
from .widgets import ElidedLabel, placeholder_ink




_FREE_TEXT_QSS = scale_qss_font_px(
    f"QLineEdit {{ background: transparent; border: 1px solid {LINE_INPUT};"
    f" border-radius: {RADIUS_CONTROL}px; padding: 4px 8px 4px 4px;"
    f" color: {INK}; font-size: {FONT_BASE}px; }}"
    f"QLineEdit:focus {{ border-color: {ACCENT}; }}"
)



_RECOMMENDED_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_HINT}px; color: {ACCENT_INK}; background: {ACCENT_TINT}; border: none;"
    f" border-radius: {RADIUS_CHIP}px; padding: 4px 8px; }}"
)
_ROW_STATES_QSS = (

    "QWidget#{name} { border: 1px solid " + HAIRLINE + "; }"
    'QWidget#{name}[on="true"] { border-color: ' + ACCENT_BORDER + "; }"
    "QWidget#{name}:hover { background: " + HOVER + "; }"

    'QWidget#{name}[keyed="true"] { background: ' + HOVER + "; }"
    'QWidget#{name}[on="true"] { background: ' + ACCENT_TINT + "; }"
    'QWidget#{name}[down="true"] { background: ' + HOVER_ON + "; }"
)


_CONTINUE_DISABLED_QSS = f"QPushButton:disabled {{ background: {HOVER_ON}; color: {INK_3}; }}"



_COMPACT_ROW_PX = 32
_ROW_GAP_PX = SPACE_CARD


_HEADER_CHARS = 12


def short_header(text) -> str:


    text = " ".join(str(text or "").split())
    if len(text) <= _HEADER_CHARS:
        return text
    cut = text[:_HEADER_CHARS - 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut).rstrip(" ,;:-") + "\u2026"


_HEADER_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_HINT}px; color: {INK_2}; background: {HOVER}; border: none;"
    f" border-radius: {RADIUS_CHIP}px; padding: 4px 8px; }}"
)


_TAIL_NOTE = re.compile(r"^(.{2,}?)\s+\(([^()]{3,})\)$")
_ICON_PX = 16


def _layer_icon(name: str):

    try:
        from qgis.core import QgsIconUtils, QgsProject

        found = QgsProject.instance().mapLayersByName(name)
        if len(found) != 1:
            return None
        pixmap = QgsIconUtils.iconForLayer(found[0]).pixmap(_ICON_PX, _ICON_PX)
    except Exception:  # noqa: BLE001
        return None
    return None if pixmap.isNull() else pixmap




_SLIDE_PX = 24
_SLIDE_MS = MOTION_MOVE_MS
_ADVANCE_MS = 320






_SUMMARY_RADIUS = 18
_SUMMARY_QSS = scale_qss_font_px(
    f"QFrame#roundSummary {{ background: {FIELD}; border: 1px solid {USER_PILL_LINE};"
    f" border-radius: {_SUMMARY_RADIUS}px; }}"
    f"QFrame#roundSummary QLabel {{ background: transparent; border: none; font-size: {FONT_BASE}px; }}"
    f"QFrame#roundSummary QLabel#summaryHead {{ color: {INK_3}; font-size: {FONT_HINT}px; }}"
    f"QFrame#roundSummary QLabel#summaryAnswer {{ color: {INK}; }}"
    f'QFrame#roundSummary QLabel#summaryAnswer[skipped="true"] {{ color: {INK_3}; }}'
)
_SUMMARY_SHARE = 0.85


class _RoundSummary(QWidget):




    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("roundSummaryRow")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addStretch(1)
        self._frame = QFrame(self)
        self._frame.setObjectName("roundSummary")
        self._frame.setStyleSheet(_SUMMARY_QSS)



        self._frame.setMinimumHeight(2 * _SUMMARY_RADIUS)
        self._lines = QVBoxLayout(self._frame)
        self._lines.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, SPACE_CARD)
        self._lines.setSpacing(SPACE_CARD)
        row.addWidget(self._frame)
        self._items: list = []

    def add_line(self, head: str, answer: str) -> None:

        self._items.append((head, answer))
        block = QVBoxLayout()
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACE_TIGHT)
        label = ElidedLabel(head, self._frame)
        label.setObjectName("summaryHead")
        label.setMaximumWidth(scale_px_length(280))
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        block.addWidget(label)
        text = plain_label(answer or self.tr("Skipped"), self._frame)
        text.setObjectName("summaryAnswer")
        text.setProperty("skipped", not answer)
        text.setWordWrap(True)
        block.addWidget(text)
        self._lines.addLayout(block)

    def lines(self) -> list:
        return list(self._items)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self.width() >= 60:
            self._frame.setMaximumWidth(int(self.width() * _SUMMARY_SHARE))


def _tr_option(text: str) -> str:

    from qgis.PyQt.QtCore import QCoreApplication

    return QCoreApplication.translate("QuestionCard", text)


def _as_options(options) -> list:




    if isinstance(options, (str, bytes)) or not hasattr(options, "__iter__"):
        return []
    return [str(o) for o in (options or [])]


class _Steps(QWidget):



    _BAR_W, _BAR_H, _GAP = 14, 4, 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current = 0
        self._done: list = [False]
        self.setFixedHeight(18)

    def set_state(self, current: int, done: list) -> None:
        self._current, self._done = current, list(done) or [False]
        count = len(self._done)
        self.setFixedWidth(count * self._BAR_W + (count - 1) * self._GAP)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        top = (self.height() - self._BAR_H) / 2
        for i, done in enumerate(self._done):
            colour = INK if i == self._current else ACCENT if done else HAIRLINE
            painter.setBrush(qcolor(colour))
            painter.drawRoundedRect(QRectF(i * (self._BAR_W + self._GAP), top, self._BAR_W, self._BAR_H), 2, 2)
        painter.end()


class _OptionRow(_ClickRow):




    _serial = 0
    enter = pyqtSignal()
    step = pyqtSignal(int)

    def __init__(self, text: str, parent=None, kind: str = "radio", why: str = "",
                 detail: str = "", recommended: bool = False, picture: str = ""):
        super().__init__(parent)
        _OptionRow._serial += 1
        self.setObjectName(f"optionRow{_OptionRow._serial}")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet((_OPTION_ROW_QSS + _ROW_STATES_QSS).replace("{name}", self.objectName()))
        self.setMinimumHeight(scale_px_length(_COMPACT_ROW_PX))
        self.setProperty("on", False)
        self.setProperty("rec", bool(recommended))
        self.setProperty("down", False)
        self.option_text = text




        self.setAccessibleName(" · ".join(part for part in (
            text, self.tr("Recommended") if recommended else "", detail, why) if part))
        self.setAccessibleDescription(
            _tr_option("Checkbox") if kind == "check" else _tr_option("Radio button"))

        settings = option_picture.settings_for(picture) if picture else None
        row = QHBoxLayout(self)
        row.setContentsMargins(CARD_PADDING, SPACE_CARD, SPACE_CARD if settings is not None else CARD_PADDING,
                               SPACE_CARD)
        row.setSpacing(SPACE_CARD)
        self.mark = _Mark(kind, self)


        row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter if settings is not None
                      else Qt.AlignmentFlag.AlignTop)
        lines = QVBoxLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(0)
        shown = text
        note = _TAIL_NOTE.match(text) if not detail else None
        if note:
            shown, detail = note.group(1), note.group(2)
        label = plain_label(shown, self)
        label.setObjectName("optionText")
        label.setStyleSheet(_OPTION_TEXT_QSS)
        label.setWordWrap(True)


        named = QHBoxLayout()
        named.setContentsMargins(0, 0, 0, 0)
        named.setSpacing(SPACE_CARD)
        icon = _layer_icon(text) if settings is None else None
        if icon is not None:
            lead = QLabel(self)
            lead.setFixedSize(_ICON_PX, _ICON_PX)
            lead.setPixmap(icon)
            named.addWidget(lead, 0, Qt.AlignmentFlag.AlignTop)
        named.addWidget(label, 1)
        if recommended:


            tag = QLabel(self.tr("Recommended"), self)
            tag.setObjectName("optionRecommended")
            tag.setStyleSheet(_RECOMMENDED_QSS)
            tag.setTextFormat(Qt.TextFormat.PlainText)
            tag.setToolTip(why)
            self.setToolTip(why)
            named.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            self._tag, self._tag_beside = tag, True
        self._label, self._named, self._lines = label, named, lines
        self._has_icon = icon is not None
        lines.addLayout(named)
        if detail:
            line = plain_label(detail, self)
            line.setObjectName("optionDetail")
            line.setStyleSheet(_ASK_LABEL_QSS)
            line.setWordWrap(True)
            lines.addWidget(line)
        self.picture = None
        if settings is not None:
            row.addLayout(lines, 1)
            self.picture = option_picture.OptionPicture(settings, self)
            row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            row.addLayout(lines, 1)

    _tag = None

    def resizeEvent(self, event):  # noqa: N802



        super().resizeEvent(event)
        tag = self._tag
        if tag is None:
            return
        self._label.ensurePolished()
        tag.ensurePolished()
        margins = self.layout().contentsMargins()
        spacing = self._named.spacing()
        room = (self.width() - margins.left() - margins.right() - self.mark.width()
                - self.layout().spacing())
        if self._has_icon:
            room -= _ICON_PX + spacing
        if self.picture is not None:
            room -= self.picture.width() + self.layout().spacing()
        words = self._label.fontMetrics().horizontalAdvance(self._label.text())
        beside = words + spacing + tag.sizeHint().width() + 2 <= room
        if beside == self._tag_beside:
            return
        self._tag_beside = beside
        (self._lines if beside else self._named).removeWidget(tag)
        tag.setStyleSheet(_RECOMMENDED_QSS + ("" if beside else "QLabel { margin-top: 4px; }"))
        if beside:
            self._named.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
        else:
            self._lines.addWidget(tag, 0, Qt.AlignmentFlag.AlignLeft)

    def set_checked(self, on: bool) -> None:
        self.mark.set_checked(on)


        base = self.accessibleDescription().split(" · ")[0]
        self.setAccessibleDescription(
            f"{base} · {_tr_option('selected') if on else _tr_option('not selected')}")
        if bool(self.property("on")) != bool(on):
            self.setProperty("on", bool(on))
            repolish(self)

    def is_checked(self) -> bool:
        return self.mark.is_checked()

    def _set_down(self, down: bool) -> None:
        if bool(self.property("down")) != bool(down):
            self.setProperty("down", bool(down))
            repolish(self)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._set_down(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._set_down(False)
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._set_down(False)
        super().leaveEvent(event)

    def _set_keyed(self, keyed: bool) -> None:
        if bool(self.property("keyed")) != keyed:
            self.setProperty("keyed", keyed)
            repolish(self)

    def focusInEvent(self, event):  # noqa: N802


        self._set_keyed(event.reason() in (Qt.FocusReason.TabFocusReason,
                                           Qt.FocusReason.BacktabFocusReason))
        super().focusInEvent(event)

    def focusOutEvent(self, event):  # noqa: N802
        self._set_keyed(False)
        super().focusOutEvent(event)

    def keyPressEvent(self, event):  # noqa: N802


        key = event.key()
        if key == Qt.Key.Key_Space:
            self.click()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):

            if not event.isAutoRepeat():
                self.enter.emit()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.step.emit(-1 if key == Qt.Key.Key_Up else 1)
        else:
            event.ignore()
            return
        event.accept()


class _FreeTextRow(QWidget):




    def __init__(self, placeholder: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.edit = QLineEdit(self)
        self.edit.setObjectName("questionFreeText")
        self.edit.setStyleSheet(_FREE_TEXT_QSS)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(False)
        self.edit.setMinimumHeight(scale_px_length(_ROW_PX + 4))
        try:
            pencil = icon_for(self.edit, "pencil", 14, qcolor(INK_3))
            self.edit.addAction(pencil, QLineEdit.ActionPosition.LeadingPosition)
        except (RuntimeError, AttributeError, TypeError):
            pass
        placeholder_ink(self.edit)
        lay.addWidget(self.edit, 1)


class _CurrentStack(QWidget):






    def __init__(self, parent=None):
        super().__init__(parent)
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(0)
        self._pages: list = []
        self._index = -1

    def addWidget(self, page) -> None:  # noqa: N802
        self._pages.append(page)
        self._box.addWidget(page)
        if self._index < 0:
            self._index = 0
        page.setVisible(len(self._pages) - 1 == self._index)

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if not (0 <= index < len(self._pages)):
            return
        self._index = index
        for i, page in enumerate(self._pages):
            page.setVisible(i == index)
        self.updateGeometry()

    def currentWidget(self):  # noqa: N802
        return self._pages[self._index] if 0 <= self._index < len(self._pages) else None


class _Page(QWidget):




    changed = pyqtSignal()
    proceed = pyqtSignal()
    picked = pyqtSignal()
    submitted = pyqtSignal(str, str)

    def __init__(self, tool_call_id: str, question: str, options, allow_free_text: bool,
                 recommended: int = -1, why: str = "",
                 multiple: bool = False, parent=None, details=None, header: str = "", pictures=None):
        super().__init__(parent)
        self.tool_call_id = tool_call_id
        self.header = short_header(header)

        self.skipped = False


        self.seen = False
        self.question = (question or "").strip()
        self.options = _as_options(options)
        self.multiple = bool(multiple)
        details = _as_options(details)
        self.details = (details + [""] * len(self.options))[:len(self.options)]
        pictures = _as_options(pictures)
        self.pictures = (pictures + [""] * len(self.options))[:len(self.options)]
        self.answer: str | None = None
        index = as_int(recommended, -1)
        self.recommended = index if 0 <= index < len(self.options) else -1
        self.why = " ".join((why or "").split())
        self._rows: list = []
        self._free: _FreeTextRow | None = None

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)


        above = QHBoxLayout()
        above.setContentsMargins(0, 0, 0, 0)
        above.setSpacing(SPACE_CARD)
        if self.header:
            label = plain_label(self.header, self)
            label.setObjectName("questionHeader")
            label.setStyleSheet(_HEADER_QSS)
            above.addWidget(label)
        if self.multiple and self.options:
            hint = ElidedLabel(self.tr("Select all that apply"), self)
            hint.setObjectName("questionHint")
            hint.setStyleSheet(_ASK_LABEL_QSS)
            above.addWidget(hint, 1)
        else:
            above.addStretch(1)
        if above.count() > 1:
            col.addLayout(above)
        self.head = ask_head(self, self.question)
        col.addWidget(self.head)
        if self.options:
            col.addWidget(self._build_options())

            col.addSpacing(SPACE_TIGHT)


        self._free = _FreeTextRow(self.tr("Write my own answer…") if self.options
                                  else self.tr("Type your answer"), self)
        self._free.edit.textEdited.connect(self._on_typed)



        self._free.edit.installEventFilter(self)
        col.addWidget(self._free)
        col.addStretch(1)

    def _build_options(self) -> QWidget:
        host = QWidget(self)
        rows = QVBoxLayout(host)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(_ROW_GAP_PX)
        kind = "check" if self.multiple else "radio"
        for i, option in enumerate(self.options):
            row = _OptionRow(option, host, kind, self.why if i == self.recommended else "",
                             self.details[i], i == self.recommended, self.pictures[i])
            row.clicked.connect(lambda _checked=False, i=i: self.pick(i))
            row.enter.connect(lambda i=i: self._enter_on(i))
            row.step.connect(lambda d, i=i: self._focus_row(i + d))
            rows.addWidget(row)
            self._rows.append(row)
        return host

    def pick(self, index: int) -> None:

        if self.answer is not None or not (0 <= index < len(self._rows)):
            return
        if self.multiple:
            self._rows[index].set_checked(not self._rows[index].is_checked())
        else:
            for i, row in enumerate(self._rows):
                row.set_checked(i == index)
        if self._free is not None:
            self._free.edit.clear()
        self.skipped = False
        self.changed.emit()
        if not self.multiple:
            self.picked.emit()

    def _on_typed(self, text: str) -> None:
        if text:
            self.skipped = False
            for row in self._rows:
                row.set_checked(False)
        self.changed.emit()

    def eventFilter(self, obj, event):  # noqa: N802
        if self._free is not None and obj is self._free.edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.isAutoRepeat():
                    self._on_return()
                return True
            if key == Qt.Key.Key_Up and self._rows:
                self._focus_row(len(self._rows) - 1)
                return True
        return super().eventFilter(obj, event)

    def _focus_row(self, index: int) -> None:

        if 0 <= index < len(self._rows):
            self._rows[index].setFocus(Qt.FocusReason.TabFocusReason)
        elif index >= len(self._rows) and self._free is not None:
            self._free.edit.setFocus(Qt.FocusReason.TabFocusReason)

    def _enter_on(self, index: int) -> None:

        if self.answer is not None:
            return
        if not (0 <= index < len(self._rows)):
            return
        typed = self._free.edit.text().strip() if self._free is not None else ""
        if self.multiple:
            nothing_yet = not any(row.is_checked() for row in self._rows)
        else:
            nothing_yet = not self._rows[index].is_checked()
        if nothing_yet and not typed:
            self.pick(index)
        if self.is_answerable():
            self.proceed.emit()

    def _on_return(self) -> None:
        if self.answer is not None:
            return
        if not self.is_answerable() and self.recommended >= 0:
            for i, row in enumerate(self._rows):
                row.set_checked(i == self.recommended)
            self.skipped = False
            self.changed.emit()
        if self.is_answerable():
            self.proceed.emit()

    def answer_text(self) -> str:


        typed = self._free.edit.text().strip() if self._free is not None else ""
        if typed:
            return typed
        chosen = [row.option_text for row in self._rows if row.is_checked()]
        return ", ".join(chosen)

    def is_answerable(self) -> bool:
        return self.answer is None and bool(self.answer_text())

    def focus(self) -> None:
        if self._free is not None:
            self._free.edit.setFocus()

    def submit(self, answer: str) -> None:

        if self.answer is not None:
            return
        self.settle(answer)
        self.submitted.emit(self.tool_call_id, answer)

    def settle(self, answer: str) -> None:


        if self.answer is not None:
            return
        self.answer = answer or ""
        self.setEnabled(False)

    def summary_head(self) -> str:

        return self.header or self.question

class QuestionCard(_Card, FoldMixin):











    answered = pyqtSignal(str, str)

    def __init__(self, tool_call_id: str, question: str, options=None,
                 allow_free_text: bool = True, parent=None, recommended: int = -1,
                 why: str = "", multiple: bool = False, details=None,
                 header: str = "", pictures=None):
        super().__init__(None, parent, frame_qss=_ASK_CARD_QSS)
        self.set_margins(*_ASK_MARGINS)
        self._col.setSpacing(SPACE_CARD)


        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tool_call_id = tool_call_id
        self.question = (question or "").strip()




        if isinstance(options, (str, bytes)) or not hasattr(options, "__iter__"):
            options = []
        self.options = [str(o) for o in (options or [])]
        self._pages: list = []
        self._current = 0
        self._folding = False
        self._sending = False
        self._slide: QVariantAnimation | None = None
        self._seat_inset = 0
        self._advance = one_shot(self, self._auto_advance, _ADVANCE_MS)
        self._keyed_at = -1.0

        self._body = QWidget(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE_OUTER)
        self._stack = _CurrentStack(self._body)
        body.addWidget(self._stack)
        body.addWidget(self._build_footer())
        self._col.addWidget(self._body)

        self._done = QWidget(self)
        self._done_col = QVBoxLayout(self._done)
        self._done_col.setContentsMargins(0, 0, 0, 0)
        self._done_col.setSpacing(SPACE_TIGHT)
        self._done.hide()
        self._col.addWidget(self._done)

        self.add_page(tool_call_id, self.question, self.options, allow_free_text,
                      recommended=recommended, why=why, multiple=multiple,
                      details=details, header=header, pictures=pictures)

    def seat(self) -> QWidget:

        return self._pages[self._current].head if self._pages and self._body.isVisible() else None

    def set_seat_inset(self, px: int) -> None:

        self._seat_inset = int(px)
        for page in self._pages:
            page.head.layout().setContentsMargins(0, 0, self._seat_inset, 0)

    def option_rows(self) -> list:
        return [row for page in self._pages for row in page._rows]

    def _build_footer(self) -> QWidget:
        footer = AnswerFooter(self._body)
        self._pager = QWidget(footer)
        pager = QHBoxLayout(self._pager)
        pager.setContentsMargins(0, 0, 0, 0)
        pager.setSpacing(SPACE_TIGHT)
        self._prev_btn = _GlyphButton("chevron_up", 14, HIT_PX, self._pager, self.tr("Previous question"),
                                      focusable=True)
        self._prev_btn.clicked.connect(lambda: self._go(self._current - 1))
        self._counter = _Steps(self._pager)
        self._next_btn = _GlyphButton("chevron_down", 14, HIT_PX, self._pager, self.tr("Next question"),
                                      focusable=True)
        self._next_btn.clicked.connect(lambda: self._go(self._current + 1))
        pager.addWidget(self._prev_btn)
        pager.addWidget(self._counter)
        pager.addWidget(self._next_btn)
        self._pager.hide()




        skip = _pill(self._button(self.tr("Skip"), _BTN_GHOST_PILL, self._skip))
        self._continue_btn = _pill(self._button(self.tr("Continue"), _BTN_PRIMARY_PILL + _CONTINUE_DISABLED_QSS,
                                                self._continue))
        footer.set_widgets(self._pager, [skip, self._continue_btn])
        return footer

    def add_page(self, tool_call_id: str, question: str, options=None,
                 allow_free_text: bool = True, recommended: int = -1, why: str = "",
                 multiple: bool = False, details=None,
                 header: str = "", pictures=None) -> None:





        if self._page(tool_call_id) is not None:
            return
        page = _Page(tool_call_id, question, options, allow_free_text, recommended, why,
                     multiple, self._stack, details, header, pictures)
        page.changed.connect(self._refresh)
        page.proceed.connect(self._continue)
        page.picked.connect(self._advance.start)
        page.submitted.connect(self._on_submitted)
        self._pages.append(page)
        page.head.layout().setContentsMargins(0, 0, self._seat_inset, 0)
        page.seen = len(self._pages) - 1 == self._current
        self._stack.addWidget(page)


        for widget in [self, *self.findChildren(QWidget)]:
            if widget is self or widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
                widget.installEventFilter(self)
        self._fit_policies()
        self._pager.setVisible(len(self._pages) > 1)
        self._refresh()

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            self._keyed_at = time.monotonic()
        elif kind == QEvent.Type.MouseButtonPress:
            self._keyed_at = -1.0
        return False

    def _page(self, tool_call_id: str = ""):
        for page in self._pages:
            if page.tool_call_id == tool_call_id:
                return page
        return None

    def _current_page(self):
        return self._pages[self._current] if 0 <= self._current < len(self._pages) else None

    def _go(self, index: int) -> None:
        if not (0 <= index < len(self._pages)):
            return
        self._advance.stop()
        before, direction = self._stack.height(), (1 if index > self._current else -1)
        self._current = index
        self._pages[index].seen = True
        self._stack.setCurrentIndex(index)
        self._fit_policies()
        self._refresh()
        self._slide_to(before, direction)

    def _fit_policies(self) -> None:

        self._stack.updateGeometry()
        self.updateGeometry()

    def _slide_to(self, before: int, direction: int) -> None:

        if self._slide is not None:
            self._slide.stop()
            self._slide_done()
        page = self._current_page()


        keyed = time.monotonic() - self._keyed_at < 1.0
        if page is None or before <= 0 or reduced_motion(self) or keyed:
            return
        width = self._stack.width()
        target = page.heightForWidth(width) if page.hasHeightForWidth() else -1
        target = target if target > 0 else page.sizeHint().height()
        slide = QVariantAnimation(self)
        slide.setDuration(_SLIDE_MS)
        slide.setEasingCurve(EASE_ENTER)
        slide.setStartValue(0.0)
        slide.setEndValue(1.0)

        def step(value, page=page):
            try:
                t = float(value)
                self._stack.setFixedHeight(int(before + (target - before) * t))
                page.move(0, int(direction * _SLIDE_PX * (1.0 - t)))
            except (RuntimeError, TypeError):
                pass

        slide.valueChanged.connect(step)
        slide.finished.connect(self._slide_done)
        self._slide = slide
        step(0.0)
        slide.start(QAbstractAnimation.DeletionPolicy.KeepWhenStopped)

    def _slide_done(self) -> None:
        self._slide = None
        try:
            self._stack.setMinimumHeight(0)
            self._stack.setMaximumHeight(_UNBOUNDED_PX)
            self._stack.updateGeometry()
            page = self._current_page()
            if page is not None:
                page.move(0, 0)
        except RuntimeError:
            pass

    def _next_open(self) -> int:


        order = list(range(self._current + 1, len(self._pages))) + list(range(0, self._current + 1))
        for i in order:
            if self._pages[i].answer is None:
                return i
        return -1

    def _refresh(self) -> None:


        page = self._current_page()
        count = len(self._pages)
        self._counter.set_state(self._current, [p.answer is not None or p.skipped or p.is_answerable()
                                                for p in self._pages])
        self._counter.setToolTip(self.tr("Question {n} of {count}").format(n=self._current + 1, count=count))
        self._counter.setAccessibleName(self._counter.toolTip())
        self._prev_btn.setEnabled(self._current > 0)
        self._next_btn.setEnabled(self._current < count - 1)
        self._next_btn.set_ring(self._current < count - 1 and page is not None
                                and (page.is_answerable() or page.answer is not None))
        last = self._current >= count - 1
        self._continue_btn.setText(self.tr("Send") if last else self.tr("Continue"))
        self._continue_btn.setEnabled(page is not None and page.is_answerable())

    @property
    def answer(self):

        return self._pages[0].answer if self._pages else None

    @property
    def recommended(self) -> int:
        return self._pages[0].recommended if self._pages else -1

    @property
    def why(self) -> str:
        return self._pages[0].why if self._pages else ""

    def is_open(self) -> bool:

        return any(page.answer is None for page in self._pages)

    def open_page_id(self) -> str:


        page = self._current_page()
        if page is None or page.answer is not None:
            index = self._next_open()
            page = self._pages[index] if index >= 0 else None
        return page.tool_call_id if page is not None else ""

    def is_answered(self, tool_call_id: str) -> bool:
        page = self._page(tool_call_id)
        return page is not None and page.answer is not None

    def focus(self) -> None:
        page = self._current_page()
        if page is not None and page._free is not None:
            page.focus()
        else:
            self.setFocus()

    def keyPressEvent(self, event):  # noqa: N802


        page = self._current_page()
        key = event.key()
        if page is not None and page.answer is None:
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                page.pick(key - Qt.Key.Key_1)
                return
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and page._rows:
                page._focus_row(0 if key == Qt.Key.Key_Down else len(page._rows) - 1)
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.isAutoRepeat():
                    page._on_return()
                return
        super().keyPressEvent(event)

    def _continue(self) -> None:

        page = self._current_page()
        if page is None or not page.is_answerable():
            return
        self._move_on()

    def _skip(self) -> None:
        page = self._current_page()
        if page is None or page.answer is not None:
            return
        page.skipped = True
        self._move_on()

    def _auto_advance(self) -> None:


        page = self._current_page()
        if page is not None and page.is_answerable() and self._current < len(self._pages) - 1:
            self._go(self._current + 1)
            self.focus()

    def _move_on(self) -> None:
        self._advance.stop()
        if self._current < len(self._pages) - 1:
            self._go(self._current + 1)
            self.focus()
            return
        self._send()

    def _send(self) -> None:



        for i, page in enumerate(self._pages):
            if page.answer is None and (not page.seen or (not page.skipped and not page.is_answerable())):
                self._go(i)
                self.focus()
                return
        self._sending = True
        try:
            for page in list(self._pages):
                if page.answer is None:
                    page.submit("" if page.skipped else page.answer_text())
        finally:
            self._sending = False
        self._after_answer()

    def _on_submitted(self, tool_call_id: str, answer: str) -> None:
        self.answered.emit(tool_call_id, answer)
        self._after_answer()

    def _after_answer(self) -> None:

        if self._sending:
            return
        following = self._next_open()
        if following >= 0:
            self._go(following)



            self.focus()
            return
        self._refresh()
        self._fold()

    def collapse(self, answer: str, tool_call_id: str = "") -> None:


        page = self._page(tool_call_id) if tool_call_id else self._current_page()
        if page is None:
            return
        page.settle(answer)
        self._after_answer()

    def _fold(self) -> None:


        if self._folding or self._done.isVisible():
            return
        self._folding = True


        self._summary = _RoundSummary(self._done)
        for page in self._pages:
            self._summary.add_line(page.summary_head(), page.answer or "")
        self._done_col.addWidget(self._summary)
        self._body.setEnabled(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fold_body(self._body, self._show_done)

    def _show_done(self) -> None:





        body, self._body = self._body, None
        self._done.show()
        if body is not None:
            body.hide()
            body.setParent(None)
            body.deleteLater()
        self.set_frame(_ASK_DONE_QSS)
        self.set_margins(0, 0, 0, 0)
        self.setMaximumWidth(_UNBOUNDED_PX)

    def add_answered(self, question: str, answer: str, header: str = "") -> None:


        summary = getattr(self, "_summary", None)
        if summary is None:
            return
        head = short_header(header) or (question or "").strip()
        summary.add_line(head, answer or "")

