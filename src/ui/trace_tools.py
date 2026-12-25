# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





































from __future__ import annotations

import json
import re
import time

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QEvent, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QIcon, QPainter
from qgis.PyQt.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.layer_release import task_state
from ..core.logger import log_warning
from ..core.qt_compat import disconnect_quietly, qt_deleted
from ..core.tool_registry import spec
from . import map_preview, tokens
from .card_base import local_decimal
from .cards_click import LabelButton, PressSurface
from .cards_tool import ToolCard
from .font_scale import scale_qss_font_px, widget_pixel_ratio
from .icons import pixmap_for
from .source_marks import _clipped as clipped_mark
from .source_marks import family_pixmap, source_host, source_mark_pixmap
from .style import (
    ACCENT,
    ACCENT_INK,
    DARK_UI,
    FIELD,
    FONT_HINT,
    HIT_PX,
    HOVER,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    INSET,
    LINE,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    keyboard_ring,
    qcolor,
)
from .tool_describe import (
    _with_layer_names,
    call_subject,
    count_text,
    describe_tool_call,
    group_number,
    is_background_job,
    result_facts,
)
from .tool_describe import source_text as _source_text
from .tool_details import _KEY_QSS, _VALUE_QSS, SEARCH_TOOLS, asked_rows, is_search_tool, search_results
from .tool_details import _rule as details_rule
from .trace_rows import (
    _HINT_QSS,
    _LABEL_QSS,
    _ROW_GAP,
    _ROW_PAD_X,
    _ROW_PAD_Y,
    _SECOND_QSS,
    _VERB_QSS,
    GLYPH_PX,
    GLYPH_SLOT_PX,
    ROW_MIN_PX,
    Chevron,
    HoverRow,
    _row_layout,
)
from .widgets import ChatLabel, ElidedLabel, Spinner, paint_keyboard_ring, plain_tip

_RESULT_MARK_PX = 14
_RESULT_HOST_MAX_PX = 130
_RESULT_ARROW_PX = 12

_RESULT_LIST_QSS = (f"QFrame#resultList {{ background: {INSET}; border: 1px solid {LINE};"
                    f" border-radius: {RADIUS_CONTROL}px; }}")
_RESULTS_SHOWN = 5
_CHEVRON_PX = 12
_LOCATE_PX = HIT_PX

_PEEK_DELAY_MS = 120
_LOCATE_QSS = (f"QToolButton {{ border: none; border-radius: {RADIUS_CHIP}px; background: transparent; padding: 0; }}"
               f"QToolButton:hover {{ background: {HOVER}; }}"
               f"QToolButton:pressed {{ background: {HOVER_ON}; }}"
               f'QToolButton[ring="true"]:focus {{ border: 2px solid {ACCENT_INK}; outline: none; }}')
_TRIES_BTN_QSS = scale_qss_font_px(
    "QPushButton { background: transparent; border: none;"
    f" color: {INK_2}; font-size: {FONT_HINT}px; font-weight: 400; padding: 4px 8px;"
    f" border-radius: {RADIUS_CONTROL}px; min-height: {HIT_PX - 8}px; }}"
    f"QPushButton:hover {{ color: {INK}; background: {HOVER}; }}"
    f"QPushButton:pressed {{ color: {INK}; background: {HOVER_ON}; }}"
    f'QPushButton[ring="true"]:focus {{ border: 2px solid {ACCENT_INK}; padding: 2px 6px; outline: none; }}'
)

_VERB_MIN_PX = 130
_QWIDGETSIZE_MAX = (1 << 24) - 1
_OUTCOME_MIN_PX = 90

_VERB_WHOLE_OUTCOME_PX = 56

_SOURCE_MIN_PX = 56



_PERCENT_RE = re.compile(r"(\d{1,3}(?:[.,]\d)?)\s?%")
_JOB_LOOK_MS = 2000


_CALL_CLOCK_FROM_S = 3
_CALL_TICK_MS = 1000
_CALL_BAR_PX = 4
_CALL_BAR_W = 44
_SERVER_FRESH_S = 5.0


def progress_words(percent=None, eta_s=None, done_bytes=None, total_bytes=None) -> str:


    def tr(text):
        return QCoreApplication.translate("ActivityRow", text)

    def mb(size) -> str:
        size /= 1024 * 1024
        return local_decimal(size, 1 if size < 10 else 0)

    parts = []
    if isinstance(done_bytes, (int, float)) and done_bytes > 0:
        if isinstance(total_bytes, (int, float)) and total_bytes >= done_bytes:
            parts.append(tr("{done} of {total} MB").format(done=mb(done_bytes), total=mb(total_bytes)))
        else:
            parts.append(tr("{done} MB").format(done=mb(done_bytes)))
    elif isinstance(percent, (int, float)) and not isinstance(percent, bool) and 0 <= percent <= 100:
        parts.append(f"{int(percent)}\u202f%")
    if isinstance(eta_s, (int, float)) and not isinstance(eta_s, bool) and eta_s > 0:
        if eta_s < 60:
            parts.append(tr("about {n} s left").format(n=int(max(10, round(eta_s / 10.0) * 10))))
        else:
            parts.append(tr("about {n} min left").format(n=int(round(eta_s / 60.0))))
    return " \u00b7 ".join(parts)


def stage_words(stage: str, done=None, total=None) -> str:


    def tr(text):
        return QCoreApplication.translate("ActivityRow", text)

    kind = str(stage or "").partition(":")[0]
    if str(stage or "").startswith(("found:", "read:")):



        found, _sep, rest = stage[len(kind) + 1:].partition(":")
        left, _sep, subject = rest.partition(":")
        if kind == "read":
            line = tr("{n} features read").format(n=local_decimal(int(found), 0) if found.isdigit() else found)
        else:
            line = tr("{n} {subject} found").format(subject=subject, n=found) if subject \
                else tr("{n} objects found").format(n=found)
        if kind == "found" and isinstance(done, int) and total == 100:
            line = tr("{words} · {percent} %").format(words=line, percent=done)
        seconds = int(left) if left.isdigit() else 0
        if seconds >= 60:
            line += " \u00b7 " + tr("about {n} min left").format(n=round(seconds / 60))
        elif seconds > 0:
            line += " \u00b7 " + tr("about {n} s left").format(n=max(10, round(seconds / 10) * 10))
        return line
    words = {"place": tr("Finding the place"), "query": tr("Querying the source"),
             "clip": tr("Cutting to the area"), "layer": tr("Adding the layer"),
             "render": tr("Drawing the area"), "upload": tr("Sending the area"),
             "generate": tr("Generating the image"), "georeference": tr("Placing it on the map"),
             }.get(str(stage or ""), "")
    if words and total == 100 and isinstance(done, int) and 0 <= done <= 100:

        return tr("{words} · {percent} %").format(words=words, percent=done)
    if words and isinstance(done, int) and isinstance(total, int) and 0 <= done <= total and total > 1:
        words = tr("{words} · {done} of {total}").format(words=words, done=done, total=total)
    return words


def _task_id_of(card) -> str:

    try:
        value = json.loads(str(getattr(card, "detail", "") or ""))
    except (TypeError, ValueError):
        return ""
    return str(value.get("task_id") or "") if isinstance(value, dict) else ""


def _task_state(task_id: str):

    if not task_id:
        return None
    return task_state(task_id)


MEASURE_HEAD_RE = re.compile(r"^.*?\d[\d.,]*(?:\u00a0\S+)?")

def _same_subject(chip: str, subject: str) -> bool:


    chip = " ".join(chip.replace("...", "\u2026").split()).lower()
    subject = " ".join(subject.replace("...", "\u2026").split()).lower()
    if not chip or not subject:
        return False
    if chip == subject:
        return True
    head_a, head_b = chip.split("\u2026", 1)[0].strip(), subject.split("\u2026", 1)[0].strip()
    return bool(head_a and head_b and (head_a.startswith(head_b) or head_b.startswith(head_a)))


def secondary_of(card: ToolCard) -> str:



    source = card.source_text() if callable(getattr(card, "source_text", None)) else ""
    head = card.head_text() if callable(getattr(card, "head_text", None)) else ""
    if source:



        return "" if source.lower() in head.lower() else source
    subject = card.subject_text() if callable(getattr(card, "subject_text", None)) else ""
    if not subject and getattr(card, "connector", None) is not None:
        subject, _ = call_subject(card.name, card.args)
    chip = str(card.chip_text() or "")
    label = str(card.label_text() if callable(getattr(card, "label_text", None)) else "")
    text = subject or chip
    if text and label and _same_subject(text, label):
        return ""
    return text





_TAGS = tokens.TAGS_DARK if DARK_UI else tokens.TAGS_LIGHT


def tag_tile(parent, side: int, glyph: str, tone: str) -> QLabel:

    ground, ink = _TAGS.get(tone) or _TAGS["neutral"]
    tile = QLabel(parent)
    tile.setFixedSize(side, side)
    tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tile.setPixmap(pixmap_for(tile, glyph, side // 2, QColor(ink)))
    tile.setStyleSheet(f"background: {ground}; border-radius: {side // 4}px;")
    return tile


def _pt(text: str) -> str:
    return QCoreApplication.translate("PermissionCard", text)


def settings_line(applied) -> str:


    if not isinstance(applied, dict):
        return ""

    def number(key) -> float:
        value = applied.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    def text(value: float) -> str:
        return f"{value:g}"

    parts = []
    if "confidence" in applied:
        parts.append(_pt("confidence {n}").format(n=text(number("confidence"))))
    low, high = number("min_size_m2"), number("max_size_m2")
    if low > 0 and high > 0:
        parts.append(_pt("{low} to {high} m²").format(low=text(low), high=text(high)))
    elif low > 0:
        parts.append(_pt("from {n} m²").format(n=text(low)))
    elif high > 0:
        parts.append(_pt("up to {n} m²").format(n=text(high)))
    if number("simplify_m") > 0:
        parts.append(_pt("simplified {n} m").format(n=text(number("simplify_m"))))
    if applied.get("right_angles") is True:
        parts.append(_pt("right angles"))
    if number("fill_holes_m2") > 0:
        parts.append(_pt("holes under {n} m² filled").format(n=text(number("fill_holes_m2"))))
    if number("expand_m") > 0:
        parts.append(_pt("grown {n} m").format(n=text(number("expand_m"))))
    elif number("expand_m") < 0:
        parts.append(_pt("shrunk {n} m").format(n=text(-number("expand_m"))))
    return _pt("Settings: {settings}").format(settings=" · ".join(parts)) if parts else ""




AI_FEATURES = {
    "generate_image": ("lu.wand-sparkles", "purple", QT_TRANSLATE_NOOP("PermissionCard", "AI image generation")),
    "segment_objects": ("lu.scan-search", "info", QT_TRANSLATE_NOOP("PermissionCard", "AI object detection")),
}


def feature_look(name: str) -> tuple[str, str, str]:

    glyph, tone, title = AI_FEATURES[name]
    row = featured_row(name) or {}
    return str(row.get("glyph") or glyph), str(row.get("tone") or tone), _pt(title)


def featured_row(name: str) -> dict | None:

    from ..core.catalog import capabilities

    name = str(name or "")
    return next((row for row in capabilities() if name and name in (row.get("tools") or ())), None)


def featured_fact(card: ToolCard, short: bool = False) -> str:


    facts = dict(result_facts(card.summary)["facts"])
    try:
        detail = json.loads(card.detail or "{}")
    except (TypeError, ValueError):
        detail = {}
    if isinstance(detail, dict):
        facts.update({k: str(v) for k, v in detail.items() if isinstance(v, (int, float, str))})
    parts = []
    objects = as_count(facts.get("objects"))
    if objects is not None:
        parts.append(QCoreApplication.translate("ActivityRow", "1 object") if objects == 1 else
                     QCoreApplication.translate("ActivityRow", "{n} objects").format(n=group_number(objects)))
    try:
        km2 = float(str(facts.get("area_km2") or "").replace(",", "."))
    except ValueError:
        km2 = 0.0
    if km2 > 0:
        parts.append(QCoreApplication.translate("ActivityRow", "{n} km²").format(
            n=local_decimal(km2, 1 if km2 >= 1 else 2)))
    return " \u00b7 ".join(parts[:1] if short else parts)


def as_count(value) -> int | None:
    try:
        return int(str(value).replace(",", "").replace(" ", "")) if value not in (None, "") else None
    except ValueError:
        return None



class _RowSpinner(Spinner):









    def __init__(self, diameter: int, color, parent=None):
        super().__init__(diameter, color=color, parent=parent)

        self.setFixedSize(GLYPH_SLOT_PX, GLYPH_SLOT_PX)
        self._held = False
        self._still = None

    def start(self) -> None:
        self._held = False
        super().start()
        self.update()

    def stop(self) -> None:


        self._held = self._held or self._wanted
        super().stop()
        self.update()

    def finish(self) -> None:

        self._held = False
        super().stop()

    def paintEvent(self, event):  # noqa: N802
        if not self._held:
            super().paintEvent(event)
            return
        try:
            if self._still is None:
                self._still = pixmap_for(self, "clock", GLYPH_PX, qcolor(INK_3))
            painter = QPainter(self)
            painter.drawPixmap((self.width() - GLYPH_PX) // 2, (self.height() - GLYPH_PX) // 2, self._still)
            painter.end()
        except Exception:  # noqa: BLE001
            return


class _MoreRow(LabelButton):


    def __init__(self, text: str, on_click, parent=None):
        super().__init__(QLabel(text), parent)
        self.setAccessibleName(text)
        self.clicked.connect(on_click)


class _ResultRow(PressSurface):



    def __init__(self, name: str, host: str, family: dict | None = None, parent=None, link: str = ""):
        super().__init__(parent)


        if not link and host and "." in host and not any(c.isspace() for c in host):
            link = "https://" + host
        self._link = link
        self.setObjectName("resultRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if link:
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            self.setToolTip(link)
            self.setStyleSheet(f"QWidget#resultRow:hover {{ background: {HOVER}; border-radius: {RADIUS_CHIP}px; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_CARD, 0, SPACE_CARD, 0)
        row.setSpacing(SPACE_CARD)
        self._mark = QLabel(self)
        self._mark.setFixedSize(GLYPH_SLOT_PX, GLYPH_SLOT_PX)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._key = host or name
        self._family = family or {}
        self._logo_url = str(self._family.get("logo_url") or "")
        self._paint_mark()
        if self._logo_url:

            from .library.pictures import store

            store().ready.connect(self._on_logo_ready)
        row.addWidget(self._mark, 0, Qt.AlignmentFlag.AlignVCenter)

        title = ElidedLabel(name, self)
        title.setObjectName("resultName")
        title.setStyleSheet(_LABEL_QSS)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(title, 1, Qt.AlignmentFlag.AlignVCenter)
        self._domain = None
        if host:
            self._domain = domain = ElidedLabel(host, self)
            domain.setObjectName("resultHost")
            domain.setStyleSheet(_HINT_QSS)
            domain.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            domain.setMaximumWidth(_RESULT_HOST_MAX_PX)
            row.addWidget(domain, 0, Qt.AlignmentFlag.AlignVCenter)

        self._arrow = QLabel(self)
        self._arrow.setFixedSize(_RESULT_ARROW_PX, _RESULT_ARROW_PX)
        if link:
            self._arrow.setPixmap(pixmap_for(self, "external", _RESULT_ARROW_PX, qcolor(INK_3)))
        row.addWidget(self._arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setFixedHeight(28)
        self.setAccessibleName(" ".join(part for part in (name, host) if part))
        if link:

            for child in self.findChildren(QLabel):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.clicked.connect(self._open_link)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self._domain is not None:


            self._domain.setMaximumWidth(min(_RESULT_HOST_MAX_PX, self.width() // 3))

    def _paint_mark(self) -> None:
        ratio = widget_pixel_ratio(self)


        if self._family.get("id"):
            self._mark.setPixmap(family_pixmap(self._family, _RESULT_MARK_PX, ratio))
            return
        if self._family.get("glyph"):
            self._mark.setPixmap(pixmap_for(self, self._family["glyph"], _RESULT_MARK_PX, qcolor(INK_2)))
            return
        if self._logo_url:

            from .library.pictures import store
            from .logo_tile import logo_pixmap

            path = store().want_file(self._logo_url)
            chip = logo_pixmap(path, _RESULT_MARK_PX, ratio) if path else None
            if chip is not None:
                self._mark.setPixmap(clipped_mark(chip, _RESULT_MARK_PX, ratio, True))
                return
        self._mark.setPixmap(source_mark_pixmap(self._key, _RESULT_MARK_PX, ratio))

    def _on_logo_ready(self, url: str) -> None:
        if url == self._logo_url:
            self._paint_mark()

    def mousePressEvent(self, event) -> None:
        if self._link and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._link and event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.pos()):
            event.accept()
            self.click()
            return
        super().mouseReleaseEvent(event)

    def _open_link(self) -> None:
        from .external_links import open_external_url

        open_external_url(self._link, parent=self.window())

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self._link:
            paint_keyboard_ring(self, RADIUS_CHIP)


class ActivityRow(QWidget):


    def __init__(self, card: ToolCard, parent=None):
        super().__init__(parent)
        self.cards: list[ToolCard] = []
        self.key = card.stack_key()
        self._open = False
        self._opens = False
        self._results: list[tuple[str, str, dict, str]] = []
        self._results_open = False
        self._icon_logo = ""
        self._logo_hooked = False




        self._job_over = False
        self._progress_text = ""
        self._job_percent = None
        self._server_at = 0.0
        self._job_looked = False
        self.on_job_end = None
        self._job_timer = QTimer(self)
        self._job_timer.setInterval(_JOB_LOOK_MS)
        self._job_timer.timeout.connect(self._look_at_job)
        self._call_stage = ""
        self._call_source = ""
        self._call_count = (None, None, False)
        self._call_started = 0.0
        self._call_tick = QTimer(self)
        self._call_tick.setInterval(_CALL_TICK_MS)
        self._call_tick.timeout.connect(self._on_call_tick)
        self._second_is_source = False


        self._sources = None
        self._source_thumbs = None
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self._head = HoverRow(self)
        self._head.setFixedHeight(ROW_MIN_PX)
        row = _row_layout(self._head)
        self._icon = QLabel(self._head)
        self._icon.setFixedSize(GLYPH_SLOT_PX, GLYPH_SLOT_PX)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self._spinner = _RowSpinner(GLYPH_PX, INK_3, self._head)
        row.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignVCenter)




        self._label = ElidedLabel("", self._head, Qt.TextElideMode.ElideRight)
        self._label.setObjectName("activityLabel")
        self._label.setStyleSheet(_VERB_QSS)
        self._label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        row.addWidget(self._label, 0, Qt.AlignmentFlag.AlignVCenter)



        self._secondary = ElidedLabel("", self._head, Qt.TextElideMode.ElideRight)
        self._secondary.setObjectName("activitySubject")
        self._secondary.setStyleSheet(_HINT_QSS)
        self._secondary.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        row.addWidget(self._secondary, 0, Qt.AlignmentFlag.AlignVCenter)
        self._count = QLabel(self._head)
        self._count.setObjectName("activityCount")
        self._count.setStyleSheet(_HINT_QSS)
        self._count.hide()
        row.addWidget(self._count, 0, Qt.AlignmentFlag.AlignVCenter)
        self._head_row = row

        row.addStretch(1)


        self._outcome = ElidedLabel("", self._head)
        self._outcome.setObjectName("activityOutcome")
        self._outcome.setStyleSheet(_HINT_QSS)
        self._outcome.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self._outcome.hide()
        row.addWidget(self._outcome, 0, Qt.AlignmentFlag.AlignVCenter)


        self._locate = QToolButton(self._head)
        self._locate.setObjectName("activityShowOnMap")
        self._locate.setToolTip(self.tr("Show on map"))
        self._locate.setAutoRaise(True)
        self._locate.setCursor(Qt.CursorShape.PointingHandCursor)
        self._locate.setFixedSize(_LOCATE_PX, _LOCATE_PX)
        self._locate.setIcon(QIcon(pixmap_for(self._locate, "lu.locate-fixed", GLYPH_PX, qcolor(INK_3))))
        self._locate.setStyleSheet(_LOCATE_QSS)
        keyboard_ring(self._locate)
        self._locate.clicked.connect(self._show_on_map)
        self._locate.hide()
        row.addWidget(self._locate, 0, Qt.AlignmentFlag.AlignVCenter)
        self._target = None
        self._peek = None
        self._peek_timer = QTimer(self)
        self._peek_timer.setSingleShot(True)
        self._peek_timer.setInterval(_PEEK_DELAY_MS)
        self._peek_timer.timeout.connect(self._peek_now)
        self._chevron = Chevron(_CHEVRON_PX, self._head)
        self._chevron.hide()
        row.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        self._head.hovered.connect(self._on_hover)
        self._head.clicked.connect(self.toggle)
        self._head.installEventFilter(self)
        col.addWidget(self._head)




        self._sub = QWidget(self)
        sub = QHBoxLayout(self._sub)
        sub.setContentsMargins(_ROW_PAD_X + GLYPH_SLOT_PX + _ROW_GAP, 0, _ROW_PAD_X, _ROW_PAD_Y)
        sub.setSpacing(_ROW_GAP)
        self._bar = QProgressBar(self._sub)
        self._bar.setObjectName("activityProgress")
        self._bar.setRange(0, 1000)
        self._bar.setTextVisible(False)
        self._bar.setFixedSize(_CALL_BAR_W, _CALL_BAR_PX)
        self._bar.setStyleSheet(
            f"QProgressBar {{ background: {FIELD}; border: none; border-radius: {_CALL_BAR_PX // 2}px;"
            f" height: {_CALL_BAR_PX}px; }}"
            f"QProgressBar::chunk {{ background: {ACCENT}; border-radius: {_CALL_BAR_PX // 2}px; }}")
        self._bar.hide()
        sub.addWidget(self._bar, 0, Qt.AlignmentFlag.AlignVCenter)

        self._sub_label = ElidedLabel("", self._sub, Qt.TextElideMode.ElideMiddle)
        self._sub_label.setObjectName("activityProgressText")
        self._sub_label.setStyleSheet(_HINT_QSS)
        sub.addWidget(self._sub_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self._sub.hide()
        col.addWidget(self._sub)



        self._body = QWidget(self)
        self._body_col = QVBoxLayout(self._body)
        self._body_col.setContentsMargins(0, SPACE_TIGHT, 0, SPACE_TIGHT)
        self._body_col.setSpacing(SPACE_TIGHT)
        self._results_host = QFrame(self._body)
        self._results_host.setObjectName("resultList")
        self._results_host.setStyleSheet(_RESULT_LIST_QSS)
        self._results_col = QVBoxLayout(self._results_host)
        self._results_col.setContentsMargins(SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT, SPACE_TIGHT)
        self._results_col.setSpacing(0)
        self._results_host.hide()
        self._body_col.addWidget(self._results_host)



        self._tries_shown = False
        self._tries_count = 0
        self._tries_btn = QPushButton("", self._body)
        self._tries_btn.setObjectName("activityTries")
        self._tries_btn.setStyleSheet(_TRIES_BTN_QSS)
        keyboard_ring(self._tries_btn)
        self._tries_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tries_btn.setAutoDefault(False)
        self._tries_btn.clicked.connect(self._toggle_tries)
        self._tries_btn.hide()
        self._body_col.addWidget(self._tries_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._body.hide()
        col.addWidget(self._body)
        self.add(card)

    def add(self, card: ToolCard) -> None:

        card.set_bare(True)
        card.setParent(self._body)
        card.hide()
        self._body_col.insertWidget(self._body_col.indexOf(self._tries_btn), card)
        self.cards.append(card)
        self._job_over = False
        self._job_looked = False
        self._progress_text = ""
        self._job_percent = None
        card.state_changed.connect(self.refresh)
        card.expanded_changed.connect(self._on_card_expanded)
        self.refresh()

    def _on_card_expanded(self, card: ToolCard, expanded: bool) -> None:
        self._sync_card(card, expanded)
        self._sync_open()

    def _sync_card(self, card: ToolCard, expanded: bool) -> None:


        recovered = bool(getattr(card, "recovered", False))
        card.setVisible(bool(expanded) and card.opens() and (self._tries_shown or not recovered))
        show_tries = getattr(card, "show_tries", None)
        if callable(show_tries):
            show_tries(bool(expanded) and self._tries_shown)

    def _toggle_tries(self) -> None:
        self._tries_shown = not self._tries_shown
        self._sync_tries_button()
        for card in self.cards:
            self._sync_card(card, card.is_expanded())

    def _sync_tries_button(self) -> None:
        n = self._tries_count
        if self._tries_shown:
            text = self.tr("Hide the try that did not work") if n == 1 \
                else self.tr("Hide the {n} tries that did not work").format(n=n)
        else:
            text = self.tr("Show the try that did not work") if n == 1 \
                else self.tr("Show the {n} tries that did not work").format(n=n)
        self._tries_btn.setText(text)
        self._tries_btn.setVisible(n > 0)

    @staticmethod
    def _tries_of(card) -> list:

        tries = getattr(card, "_tries", None)
        if isinstance(tries, list):
            return [bool(worked) for worked, _ in tries]
        if card.ok is None or getattr(card, "ended", "") in ("denied", "stopped", "unfinished"):
            return []
        return [bool(card.ok)]

    def _sync_retries(self) -> tuple[int, int]:




        flags = [self._tries_of(card) for card in self.cards]
        seq = [worked for tries in flags for worked in tries]
        last_ok = max((i for i, worked in enumerate(seq) if worked), default=-1)
        recovered_total = sum(1 for worked in seq[:max(last_ok, 0)] if not worked)
        trailing = sum(1 for worked in seq[last_ok + 1:] if not worked)
        failed_before = False
        for index, card in enumerate(self.cards):
            later_worked = any(any(tries) for tries in flags[index + 1:])
            recovered = card.ok is False and later_worked
            after_failure = card.ok is True and failed_before
            setter = getattr(card, "set_retry_state", None)
            if callable(setter):
                setter(recovered, after_failure)
            failed_before = failed_before or not all(flags[index])
        return recovered_total, trailing

    @property
    def repeats(self) -> int:
        return sum(int(getattr(card, "repeats", 1) or 1) for card in self.cards)

    def label(self) -> str:
        return self._label.full_text()

    def secondary(self) -> str:
        return self._secondary.full_text()

    def _fit_verb(self) -> None:



















        label_whole = self._label.sizeHint().width()
        if self._source_thumbs is not None:

            self._source_thumbs.hide()
            if self._secondary.isVisibleTo(self._head):
                free = self._text_room() - label_whole - self._secondary.sizeHint().width() \
                    - (self._outcome.sizeHint().width() if self._outcome.isVisibleTo(self._head) else 0)
                self._source_thumbs.setVisible(
                    free >= self._source_thumbs.sizeHint().width() + self._head.layout().spacing())
        verb_min = min(_VERB_MIN_PX, label_whole)
        measure = MEASURE_HEAD_RE.match(self._label.full_text())
        if getattr(self, "_featured", None) is not None:
            verb_min = label_whole
        elif getattr(self, "_outcome_whole", False):
            verb_min = min(_VERB_WHOLE_OUTCOME_PX, label_whole)
        elif measure:
            head = self._label.fontMetrics().horizontalAdvance(measure.group(0) + "\u2026")
            verb_min = min(max(verb_min, head), label_whole)
        shown = self._outcome.isVisibleTo(self._head)
        outcome_min = getattr(self, "_outcome_floor", 0) if shown else 0
        outcome_whole = self._outcome.sizeHint().width() if shown else 0
        room = self._text_room()
        second_min = 0
        second_max = _QWIDGETSIZE_MAX
        if self._secondary.isVisibleTo(self._head):
            whole = self._secondary.sizeHint().width()
            if self._second_is_source:
                keep = max(0, min(whole, room - outcome_whole - min(_VERB_MIN_PX, label_whole)))
                keep = max(0, min(keep, room - verb_min - outcome_min))
                if keep < min(whole, _SOURCE_MIN_PX):


                    keep = 0
                second_min = second_max = keep
            else:
                keep = max(0, room - label_whole - outcome_whole)
                if keep < min(whole, _SOURCE_MIN_PX):


                    keep = 0
                second_max = keep
        over = verb_min + second_min + outcome_min - room
        if over > 0:
            cut = min(verb_min, over)
            verb_min -= cut
            outcome_min = max(0, outcome_min - (over - cut))
        self._label.setMinimumWidth(verb_min)
        self._secondary.setMinimumWidth(second_min)
        self._secondary.setMaximumWidth(second_max)
        self._outcome.setMinimumWidth(outcome_min)

    def _text_room(self) -> int:



        lay = self._head.layout()
        margins = lay.contentsMargins()
        fixed = 0
        shown = 0
        for widget in (self._icon, self._spinner, self._count, self._locate, self._chevron,
                       self._source_thumbs, self._label, self._secondary, self._outcome):
            if widget is None or not widget.isVisibleTo(self._head):
                continue
            shown += 1
            if widget in (self._label, self._secondary, self._outcome):
                continue
            if widget.minimumWidth() == widget.maximumWidth():
                fixed += widget.minimumWidth()
            else:
                fixed += widget.sizeHint().width()
        gaps = max(0, shown - 1) * max(0, lay.spacing())
        return max(0, self._head.width() - margins.left() - margins.right() - fixed - gaps)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_verb()

    def line(self) -> str:




        label = self.label()
        n = self.repeats
        if n > 1:
            return f"{label} \u00d7 {n}".strip()
        last = self.cards[-1]
        if callable(getattr(last, "source_text", None)) and last.source_text():
            return label
        second = self.secondary()
        if label and second and second.lower().startswith(label.lower()):
            return second
        return " ".join(part for part in (label, second) if part).strip()

    def intent(self) -> str:


        label = self.label()
        return f"{label} \u00d7 {self.repeats}" if self.repeats > 1 else label

    def job_live(self) -> bool:


        last = self.cards[-1]
        return not self._job_over and last.ok is True and \
            is_background_job(last.summary, getattr(last, "detail", ""))

    def set_job_status(self, text: str, progress=None) -> None:


        if not self.job_live():
            return
        progress = progress if isinstance(progress, dict) else {}
        percent = progress.get("percent")
        if percent is None:
            found = _PERCENT_RE.findall(str(text or ""))
            try:
                percent = int(float(found[-1].replace(",", "."))) if found else None
            except ValueError:
                percent = None
        self._server_at = time.monotonic()
        self._job_percent = percent
        self._set_progress(progress_words(percent, progress.get("eta_s")))

    def set_call_progress(self, done, total=None, stage: str = "") -> None:




        if not self._calling():
            if stage and not stage.startswith("wait:") and self.job_live():
                self._server_at = time.monotonic()
                if total == 100 and isinstance(done, (int, float)):
                    self._job_percent = done
                self._set_progress(stage_words(stage, done, total))
            return
        if stage.startswith("wait:"):

            self._call_source = stage[5:]
        elif stage:
            self._call_stage = stage
            self._call_count = (done, total, False)
        else:
            self._call_count = (done, total, True)
        self._show_call()

    def _calling(self) -> bool:
        return any(card.ok is None and not getattr(card, "ended", "") for card in self.cards)

    def _call_words(self) -> str:
        done, total, is_bytes = self._call_count
        if is_bytes:
            size = progress_words(done_bytes=done, total_bytes=total)
            known = isinstance(total, (int, float)) and total >= (done or 0) > 0

            words = (size if known else self.tr("Downloading {size}").format(size=size)) if size \
                else stage_words(self._call_stage)
        else:
            words = stage_words(self._call_stage, done, total)
        spent = time.monotonic() - self._call_started if self._call_started else 0.0
        if not words and spent >= _CALL_CLOCK_FROM_S and self._call_source:
            words = self.tr("Waiting for {host}").format(host=self._call_source)
        return words

    def _show_call(self) -> None:

        self._progress_text = self._call_words()
        self._sync_sub(True)

    def _sync_sub(self, running: bool) -> None:

        text = self._progress_text if running else self._settings_text()
        share = None
        if running and self._calling():
            done, total, _ = self._call_count
            if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
                share = done / total
        elif running and isinstance(self._job_percent, (int, float)):
            share = self._job_percent / 100.0
        if share is not None:
            self._bar.setValue(int(1000 * min(1.0, max(0.0, share))))
        self._bar.setVisible(share is not None)
        if self._sub_label.text() != text:
            self._sub_label.setText(text)
        self._sub.setVisible(bool(text) or share is not None)

    def _settings_text(self) -> str:


        last = self.cards[-1] if self.cards else None
        if last is None or last.name != "segment_objects" or last.ok is not True:
            return ""
        try:
            detail = json.loads(str(getattr(last, "detail", "") or "{}"))
        except (TypeError, ValueError):
            return ""
        if not isinstance(detail, dict):
            return ""
        diagnostics = detail.get("diagnostics") if isinstance(detail.get("diagnostics"), dict) else {}
        return settings_line(diagnostics.get("applied") or detail.get("settings"))

    def _on_call_tick(self) -> None:
        if not self._calling():
            self._call_tick.stop()
            return
        self._show_call()

    def _set_progress(self, text: str) -> None:
        if text != self._progress_text:
            self._progress_text = text
            self.refresh()

    def _look_at_job(self) -> None:


        if not self.job_live():
            self._job_timer.stop()
            return
        state = _task_state(_task_id_of(self.cards[-1]))
        if state is None:


            self._job_timer.stop()
            return
        if state[0] != "running":
            self.end_job()
            return
        percent = state[1]
        if percent != self._job_percent and time.monotonic() - self._server_at > _SERVER_FRESH_S:
            self._job_percent = percent
            self._set_progress(progress_words(percent))

    def follows_job(self) -> bool:

        return self._job_timer.isActive()

    def end_job(self) -> None:

        if self._job_over:
            return
        self._job_over = True
        self._job_timer.stop()
        if self.cards[-1].ok is True and is_background_job(
                self.cards[-1].summary, getattr(self.cards[-1], "detail", "")):
            self.refresh()
        if callable(self.on_job_end):
            self.on_job_end()

    def refresh(self) -> None:
        first = self.cards[0]
        last = self.cards[-1]
        calling = any(card.ok is None and not getattr(card, "ended", "") for card in self.cards)
        job = not calling and self.job_live()
        running = calling or job
        if not running:
            self._progress_text = ""
        if calling and not self._call_started:
            self._call_started = time.monotonic()
            self._call_tick.start()
        elif not calling and self._call_started:
            self._call_started = 0.0
            self._call_stage = ""
            self._call_source = ""
            self._call_count = (None, None, False)
            self._call_tick.stop()
        if job and not self._job_timer.isActive() and not self._job_looked and _task_id_of(last):
            self._job_looked = True
            self._job_timer.start()
        self._spinner.setVisible(running)
        self._icon.setVisible(not running)
        if running:
            if not self._spinner._held:
                self._spinner.start()
        else:
            self._spinner.finish()
        head = first.head_text() if callable(getattr(first, "head_text", None)) else ""
        self._featured = featured_row(first.name)
        self._label.setText(self._featured["name"] if self._featured else
                            head or describe_tool_call(first.name, first.args))
        second = secondary_of(last)
        self._second_is_source = bool(second) and callable(getattr(last, "source_text", None)) \
            and second == last.source_text()
        if self._sources is None and getattr(self, "_sources_for", None) is not first:
            self._sources_for = first
            self._show_sources(first)
        if self._sources is not None:
            second = self._sources.count_text()
            self._second_is_source = False
        self._secondary.setText(second)


        self._secondary.setVisible(bool(second) and not running)
        ended = "" if running else str(getattr(last, "ended", "") or "")


        failures = 0 if running else self.failures()
        recovered, trailing = self._sync_retries()
        failed = not running and last.ok is False and ended not in ("denied", "stopped") \
            and failures >= self.repeats
        self._tries_count = 0 if calling else recovered
        self._sync_tries_button()
        declined = failed or ended in ("denied", "stopped")
        self._label.setStyleSheet(_SECOND_QSS if declined else _VERB_QSS)
        colour = first.glyph_colour() if callable(getattr(first, "glyph_colour", None)) \
            else qcolor(INK_2)
        if declined:


            mark = ("lock" if self.blocked() else "lu.x") if failed else "lu.minus"
            self._icon.setPixmap(pixmap_for(self, mark, GLYPH_PX, qcolor(INK_3)))
        else:
            logo = self._logo_url(first)
            if logo != self._icon_logo:
                self._icon_logo = logo
                if logo and not self._logo_hooked:
                    from .library.pictures import store

                    store().ready.connect(self._on_logo_ready)
                    self._logo_hooked = True
            self._paint_icon(first, colour)
        self._paint_featured(declined)
        n = self.repeats
        self._count.setText(f"\u00d7 {n}")
        self._count.setVisible(n > 1)
        self._results = [] if calling else self._search_results(last)
        self._sync_results()


        self._sync_outcome(running, failed, ended, trailing if trailing and not failed else 0)
        self._fit_verb()
        self._opens = not calling and (
            self._sources is not None or bool(self._results) or self._tries_count > 0
            or any(card.opens() and not getattr(card, "recovered", False) for card in self.cards))
        self._head.setCursor(Qt.CursorShape.PointingHandCursor if self._opens
                             else Qt.CursorShape.ArrowCursor)
        if not self._opens and self._open:
            self.set_open(False)
        for card in self.cards:


            self._sync_card(card, card.is_expanded())
        self._sync_open()

    def _show_sources(self, card: ToolCard) -> None:
        from ..geoai import refs

        if not refs.wanted(card.name, card.args):
            return
        self._sources = refs.Sources(card.args, self)
        self._source_thumbs = refs.LineThumbs(self._sources, self._head)
        self._source_thumbs.hide()
        self._head_row.insertWidget(self._head_row.indexOf(self._count) + 1, self._source_thumbs, 0,
                                    Qt.AlignmentFlag.AlignVCenter)
        self._body_col.insertWidget(0, refs.SourceList(self._sources, self._body))

    def _paint_featured(self, declined: bool) -> None:

        row = getattr(self, "_featured", None)
        if row is None or declined:
            return
        _ground, ink = _TAGS.get(row.get("tone") or "") or _TAGS["neutral"]
        self._icon.setPixmap(pixmap_for(self, row.get("glyph") or "lu.sparkles", GLYPH_PX, qcolor(ink)))

    def eventFilter(self, watched, event):  # noqa: N802


        if watched is self._head and event.type() == QEvent.Type.ToolTip:
            words = self.whole_line()
            if words and (self._cut() or getattr(self, "_featured", None) is not None):
                QToolTip.showText(event.globalPos(), plain_tip(words), self._head)
            else:
                QToolTip.hideText()
            return True
        return super().eventFilter(watched, event)

    def whole_line(self) -> str:
        outcome = self._outcome.full_text() if self._outcome.isVisibleTo(self._head) else ""
        if getattr(self, "_featured", None) is not None:
            outcome = getattr(self, "_featured_full", "") or outcome
        parts = [self._label.full_text(), self._secondary.full_text(), outcome]
        return " \u00b7 ".join(p for p in parts if p)

    def _cut(self) -> bool:
        for label in (self._label, self._secondary, self._outcome):
            text = label.full_text()
            if not text or (label is not self._label and not label.isVisibleTo(self._head)):
                if text and label is self._secondary:
                    return True
                continue
            if label.fontMetrics().horizontalAdvance(text) > label.contentsRect().width():
                return True
        return False

    @staticmethod
    def _logo_url(card: ToolCard) -> str:

        connector = getattr(card, "connector", None)
        url = str(connector.get("logo_url") or "") if isinstance(connector, dict) else ""
        return url if url.startswith("https://") else ""

    def _paint_icon(self, card: ToolCard, colour) -> None:


        connector = getattr(card, "connector", None)
        if isinstance(connector, dict) and connector.get("id"):
            self._icon.setPixmap(family_pixmap(connector, GLYPH_SLOT_PX, widget_pixel_ratio(self), False))
            return
        self._icon.setPixmap(pixmap_for(self, str(card.glyph or "lu.cog"), GLYPH_PX, colour))

    def _on_logo_ready(self, url: str) -> None:
        if url and url == self._icon_logo and self.cards and self._icon.isVisible():
            self.refresh()

    @staticmethod
    def _search_results(card: ToolCard) -> list:
        if card.name == "fetch_text" and card.ok:

            link = str((card.args or {}).get("url") or "") if isinstance(card.args, dict) else ""
            if not link.startswith(("https://", "http://")):
                return []
            try:
                title = str((json.loads(card.detail or "{}") or {}).get("title") or "")
            except (ValueError, AttributeError):
                title = ""
            host = source_host(link)
            return [(" ".join(title.split()) or host, host if title else "", {}, link)]
        if not is_search_tool(card.name) or not card.ok:
            return []

        connector = getattr(card, "connector", None)
        own = connector if isinstance(connector, dict) and connector.get("id") else {}
        return [(name, host, family or own, link) for name, host, family, link in search_results(card.detail)]

    def _sync_results(self) -> None:
        while self._results_col.count():
            item = self._results_col.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        asked = asked_rows(self.cards[-1].name, self.cards[-1].args) \
            if self._results and is_search_tool(self.cards[-1].name) else []
        if asked:

            head = QWidget(self._results_host)
            grid = QGridLayout(head)
            grid.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_CARD)
            grid.setHorizontalSpacing(SPACE_OUTER)
            grid.setVerticalSpacing(SPACE_TIGHT)
            grid.setColumnStretch(1, 1)
            for index, (label, value, key) in enumerate(asked):
                name = QLabel(label, head)
                name.setStyleSheet(_KEY_QSS)
                name.setIndent(0)
                name.setToolTip(key)
                text = ChatLabel(value, head, wrap=True, selectable=True)
                text.setStyleSheet(_VALUE_QSS)
                text.setIndent(0)
                grid.addWidget(name, index, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(text, index, 1)
            self._results_col.addWidget(head)
            rule = QWidget(self._results_host)
            inset = QVBoxLayout(rule)
            inset.setContentsMargins(SPACE_CARD, 0, SPACE_CARD, SPACE_TIGHT)
            inset.addWidget(details_rule(rule))
            self._results_col.addWidget(rule)
        shown = self._results if self._results_open else self._results[:_RESULTS_SHOWN]
        for name, host, family, link in shown:
            self._results_col.addWidget(_ResultRow(name, host, family, self._results_host, link))
        more = len(self._results) - _RESULTS_SHOWN
        if more > 0:
            text = self.tr("Show less") if self._results_open else self.tr("+{n} more").format(n=more)
            label = _MoreRow(text, self._toggle_results, self._results_host)
            label.setObjectName("resultMore")
            label.setStyleSheet(_HINT_QSS)
            label.setContentsMargins(SPACE_CARD, 0, SPACE_CARD, 0)
            label.setFixedHeight(24)
            self._results_col.addWidget(label)
        self._results_host.setVisible(bool(self._results))

    def _toggle_results(self) -> None:
        self._results_open = not self._results_open

        QTimer.singleShot(0, lambda: None if qt_deleted(self) else self._sync_results())

    def _sync_outcome(self, running: bool, failed: bool, ended: str = "", some_failed: int = 0) -> None:

        text = ""
        if failed and self.blocked():
            text = self.tr("Blocked to protect your credentials")
        elif failed:
            text = self.tr("did not work")
        elif ended == "denied":
            text = self.tr("denied")
        elif ended == "stopped":
            text = self.tr("stopped")
        elif running:
            text = ""
        elif some_failed:
            text = self.tr("{failed} of {total} did not work").format(
                failed=some_failed, total=self.repeats)
        elif self._results and is_search_tool(self.cards[-1].name):
            count = len(self._results)
            text = self.tr("1 result") if count == 1 else self.tr("{n} results").format(n=count)
        elif getattr(self, "_featured", None) is not None:
            text = featured_fact(self.cards[-1], short=True)
            self._featured_full = featured_fact(self.cards[-1])
        else:
            last = self.cards[-1]
            facts = result_facts(last.summary)
            if facts["count"] is not None:
                text = count_text(last.summary, getattr(last, "detail", ""))
            elif facts["layer"] and not self._reads_only(last) and self._made_layer(last, facts["layer"]):
                text = f"\u2192 {facts['layer']}"
        self._outcome.setText(text)


        self._outcome_whole = bool(text) and (running or (failed and self.blocked())
                                              or getattr(self, "_featured", None) is not None)
        whole = self._outcome.sizeHint().width()

        self._outcome_floor = (whole if self._outcome_whole else min(_OUTCOME_MIN_PX, whole)) if text else 0
        self._outcome.setMinimumWidth(self._outcome_floor)
        self._outcome.setVisible(bool(text))
        self._sync_sub(running)

    @staticmethod
    def _reads_only(card: ToolCard) -> bool:



        declared = spec(str(card.name or ""))
        return (declared.danger if declared is not None else getattr(card, "danger", "")) == "read"

    @staticmethod
    def _made_layer(card: ToolCard, layer: str) -> bool:



        wanted = " ".join(str(layer).split()).lower()
        args = card.args if isinstance(card.args, dict) else {}
        args = {k: v for k, v in args.items() if k != "output_name"}
        values = list(_with_layer_names(args).values()) + list(args.values())
        params = args.get("parameters")
        if isinstance(params, dict):
            values += [v for k, v in params.items() if str(k).upper() != "OUTPUT"]
        for value in values:


            if isinstance(value, str) and wanted and " ".join(value.split()).lower().startswith(wanted):
                return False
        return True

    def failures(self) -> int:

        total = 0
        for card in self.cards:
            count = getattr(card, "failures", None)
            if not isinstance(count, int):
                count = int(getattr(card, "repeats", 1) or 1) if card.ok is False \
                    and getattr(card, "ended", "") not in ("denied", "stopped") else 0
            total += count
        return total

    def _on_hover(self, hot: bool) -> None:
        self._chevron.set_hot(hot)
        self._chevron.setVisible(self._opens and (hot or self._open))
        self._target = self._map_target() if hot else None
        self._locate.setVisible(self._target is not None)
        if self._target is not None:
            self._peek_timer.start()
        else:
            self._peek_timer.stop()
            if self._peek is not None:
                self._peek.hide()
        self._fit_verb()

    def _map_target(self):

        try:
            for card in reversed(self.cards):
                if card.ok is not True:
                    continue
                target = map_preview.call_target(card.name, card.args, getattr(card, "map_result", None))
                if target is not None:
                    return target
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Show on map: no target for the line: {exc}")
        return None

    def _peek_now(self) -> None:
        if self._target is None or not self._head.is_hot():
            return
        if self._peek is None:
            self._peek = map_preview.Outline("peek")
        try:
            self._peek.show(self._target)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Show on map: outline failed: {exc}")

    def _show_on_map(self) -> None:
        target = self._target or self._map_target()
        try:
            map_preview.show_on_map(target)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Show on map failed: {exc}")

    def opens(self) -> bool:
        return self._opens

    def toggle(self) -> None:
        if self._opens:
            self.set_open(not self._open)

    def set_open(self, open_: bool) -> None:
        open_ = bool(open_) and self._opens
        for card in self.cards:
            card.set_expanded(open_)
        self._sync_open()

    def _sync_open(self) -> None:


        self._open = self._opens and any(card.is_expanded() for card in self.cards)
        self._body.setVisible(self._open)
        self._chevron.set_open(self._open, 0)
        self._chevron.setVisible(self._opens and (self._open or self._head.is_hot()))
        self._fit_verb()

    def is_open(self) -> bool:
        return self._open

    def ended_well(self) -> bool:


        return bool(self.cards) and self.cards[-1].ok is True

    def described(self) -> str:


        last = self.cards[-1] if self.cards else None
        if last is None or not _source_text(last.name, last.args)[0]:
            return ""
        return self.secondary()

    def declined(self) -> bool:

        return bool(self.cards) and all(str(getattr(card, "ended", "") or "") in ("denied", "stopped")
                                        for card in self.cards)

    def blocked(self) -> bool:

        return bool(self.cards) and bool(getattr(self.cards[-1], "blocked", False))

    def failed(self) -> bool:

        if not self.cards:
            return False
        last = self.cards[-1]
        return last.ok is False and getattr(last, "ended", "") not in ("denied", "stopped")

    def cleanup(self) -> None:
        self._spinner.finish()
        self._peek_timer.stop()
        if self._peek is not None:
            self._peek.hide()
        if self._logo_hooked:
            from .library.pictures import store

            disconnect_quietly(store(), "ready", self._on_logo_ready)
        self._chevron.cleanup()
        for card in self.cards:



            for signal in (card.state_changed, card.expanded_changed):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            cleanup = getattr(card, "cleanup", None)
            if callable(cleanup):
                cleanup()



__all__ = ["SEARCH_TOOLS", "ActivityRow", "is_search_tool",
           "search_results", "secondary_of"]
