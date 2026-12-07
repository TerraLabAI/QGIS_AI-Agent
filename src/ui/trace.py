# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





































from __future__ import annotations

from qgis.PyQt.QtCore import (
    QAbstractAnimation,
    QEvent,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QPainter
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from . import card_base
from .cards_tool import ToolCard
from .font_scale import scale_qss_font_px
from .icons import pixmap_for
from .loader import DotsLoader, ElapsedClock, ShimmerLabel, quiet_label
from .style import (
    EASE_ENTER,
    FONT_BASE,
    FONT_BODY,
    GREEN,
    INK_2,
    INK_3,
    LINE,
    MOTION_FOLD_MS,
    RADIUS_CONTROL,
    RED,
    ROW_PX,
    SPACE_CARD,
    SPACE_TIGHT,
    qcolor,
)
from .trace_rows import _HINT_QSS, Chevron, HoverRow, fade_up
from .trace_tools import ActivityRow
from .widgets import ChatLabel, ElidedLabel, plain_tip




_FOLD_MS = MOTION_FOLD_MS
_UNBOUNDED = 16777215
_SPARK_PX = 14
_CHEVRON_PX = 12
_HEAD_MARGINS = (SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
_HEAD_GAP = SPACE_CARD
_BODY_INDENT = 24

_RAIL_X = 15
_BODY_PAD_Y = SPACE_TIGHT


_LIVE_ROWS = 4

_TRACE_TITLE_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_BASE}px; color: {INK_2};"
    " background: transparent; border: none; }"
)
_NOTE_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_BODY}px; color: {INK_2}; background: transparent; border: none; }}"
)


class _Body(QWidget):








    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = QWidget(self)
        self.rows.installEventFilter(self)

    def _rows_height(self, width: int) -> int:
        if self.rows.hasHeightForWidth() and width > 0:
            return max(0, self.rows.heightForWidth(width))
        return max(0, self.rows.sizeHint().height())

    def sizeHint(self):  # noqa: N802
        hint = self.rows.sizeHint()
        return QSize(hint.width(), self._rows_height(self.width() or hint.width()))

    def minimumSizeHint(self):  # noqa: N802
        return QSize(self.rows.minimumSizeHint().width(),
                     self._rows_height(self.width() or self.rows.sizeHint().width()))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._rows_height(width)

    def refit(self) -> None:

        self.rows.setGeometry(0, 0, self.width(), self._rows_height(self.width()))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.refit()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refit()

    def eventFilter(self, obj, event):  # noqa: N802


        if obj is self.rows and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
            self.refit()
        return False

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
            self.refit()
        return super().event(event)

    def paintEvent(self, event):  # noqa: N802
        try:
            painter = QPainter(self)
            painter.fillRect(_RAIL_X, _BODY_PAD_Y, 1,
                             max(0, self.rows.height() - 2 * _BODY_PAD_Y), qcolor(LINE))
            painter.end()
        except Exception:  # noqa: BLE001
            return


class RunTrace(QWidget):


    toggled = pyqtSignal(bool)

    def __init__(self, run_id: str, parent=None, started: float | None = None,
                 reduced_motion=None):
        super().__init__(parent)
        self.run_id = run_id
        self.tools: list[ToolCard] = []


        self.status = "running"
        self.duration_s: float | None = None
        self._live = started is not None
        self._reduced_motion = reduced_motion
        self._latest = ""
        self._note = ""
        self._expanded = True
        self._manual: bool | None = None
        self._show_all = False
        self._roll_anim: QVariantAnimation | None = None
        self._view_held = None
        self._anims: set = set()
        self.setObjectName("runTrace")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self._head = HoverRow(self, radius=RADIUS_CONTROL)
        self._head.setMinimumHeight(ROW_PX)
        head = QHBoxLayout(self._head)
        head.setContentsMargins(*_HEAD_MARGINS)
        head.setSpacing(_HEAD_GAP)
        self._icon = QLabel(self._head)
        self._icon.setFixedSize(_SPARK_PX + 2, _SPARK_PX + 2)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self._dots = DotsLoader(self._head)
        head.addWidget(self._dots, 0, Qt.AlignmentFlag.AlignVCenter)

        self._live_text = ShimmerLabel("", self._head)
        self._live_text.setObjectName("traceLive")
        head.addWidget(self._live_text, 0, Qt.AlignmentFlag.AlignVCenter)




        self._title = ElidedLabel("", self._head, Qt.TextElideMode.ElideMiddle)
        self._title.setObjectName("traceTitle")
        self._title.setStyleSheet(_TRACE_TITLE_QSS)
        self._title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._title.hide()
        head.addWidget(self._title, 0, Qt.AlignmentFlag.AlignVCenter)


        self._title_outcome = QLabel("", self._head)
        self._title_outcome.setObjectName("traceTitleOutcome")
        self._title_outcome.setStyleSheet(_HINT_QSS)
        self._title_outcome.hide()
        head.addWidget(self._title_outcome, 0, Qt.AlignmentFlag.AlignVCenter)


        self._clock = ElapsedClock(started, self._head)
        self._clock.hide()
        self._quiet = quiet_label(self._head)
        head.addWidget(self._quiet, 0, Qt.AlignmentFlag.AlignVCenter)
        self._chevron = Chevron(_CHEVRON_PX, self._head)
        head.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        self._head.clicked.connect(self._on_head_clicked)
        self._head.hovered.connect(self._chevron.set_hot)
        col.addWidget(self._head)
        self._head.installEventFilter(self)

        self._body = _Body(self)
        self._rows = self._body.rows
        self._body_col = QVBoxLayout(self._rows)
        self._body_col.setContentsMargins(_BODY_INDENT, _BODY_PAD_Y, 0, _BODY_PAD_Y)
        self._body_col.setSpacing(SPACE_TIGHT)
        self._earlier = HoverRow(self._rows, radius=RADIUS_CONTROL)
        self._earlier.setObjectName("traceEarlier")
        self._earlier.setCursor(Qt.CursorShape.PointingHandCursor)
        self._earlier.setFixedHeight(ROW_PX)
        earlier = QHBoxLayout(self._earlier)
        earlier.setContentsMargins(SPACE_CARD, 0, SPACE_CARD, 0)
        earlier.setSpacing(SPACE_CARD)
        earlier_icon = QLabel(self._earlier)
        earlier_icon.setFixedSize(_SPARK_PX + 2, _SPARK_PX + 2)
        earlier_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        earlier_icon.setPixmap(pixmap_for(earlier_icon, "lu.chevrons-up-down", 12, qcolor(INK_3)))
        earlier.addWidget(earlier_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self._earlier_label = QLabel(self._earlier)
        self._earlier_label.setStyleSheet(_NOTE_QSS)
        earlier.addWidget(self._earlier_label)
        earlier.addStretch(1)
        self._earlier.clicked.connect(self._on_earlier_clicked)
        self._earlier.hide()
        self._body_col.addWidget(self._earlier)
        col.addWidget(self._body)

        if not self._live:
            self._clock.stop()
            self._clock.hide()
        self._sync_head()
        self.set_expanded(False)

    def add_tool(self, card: ToolCard) -> None:


        self.tools.append(card)
        last = self._last_row()
        key = card.stack_key()
        for earlier in self.rows():



            if not earlier.follows_job():
                earlier.end_job()
        if key and isinstance(last, ActivityRow) and last.key == key:
            last.add(card)
            row = last
        else:
            row = ActivityRow(card, self._rows)
            row.on_job_end = self._on_job_end
            self._place(row)

        self._latest = ""
        self._sync_head()
        self._grew()

    def set_activity(self, text: str, progress=None) -> None:


        text = " ".join(str(text or "").split()).rstrip(". …")


        if text and "{" not in text:
            self._latest = text
            self._sync_head()
        rows = self.rows()
        if rows:
            rows[-1].set_job_status(text, progress)

    def _last_row(self):

        lines = self._lines()
        return lines[-1] if lines else None

    def _place(self, widget: QWidget) -> None:
        widget.setParent(self._rows)
        self._body_col.addWidget(widget)
        self._fade_up(widget)

    def add_note(self, text: str, failed: bool = False) -> None:

        row = QWidget(self._rows)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(SPACE_CARD, SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        lay.setSpacing(_HEAD_GAP)
        icon = QLabel(row)
        icon.setFixedSize(_SPARK_PX + 2, _SPARK_PX + 2)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(pixmap_for(row, "dash", 11, qcolor(RED) if failed else qcolor(INK_3)))
        lay.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        label = ChatLabel(text, row, wrap=True)
        label.setObjectName("thought")
        label.setStyleSheet(_NOTE_QSS)
        lay.addWidget(label, 1)
        self._place(row)
        self._grew()

    def last_tool(self) -> ToolCard | None:
        return self.tools[-1] if self.tools else None

    def rows(self) -> list:

        return [widget for widget in self._lines() if isinstance(widget, ActivityRow)]

    def ended_well(self) -> bool:


        return any(row.ended_well() for row in self.rows())

    def is_empty(self) -> bool:

        return not self.tools and not self._lines()

    def is_live(self) -> bool:
        return self.status == "running"

    def _lines(self) -> list:


        found = []
        for i in range(self._body_col.count()):
            widget = self._body_col.itemAt(i).widget()
            if widget is not None and widget is not self._earlier:
                found.append(widget)
        return found

    def _grew(self) -> None:


        self._trim()
        if self.status == "running" and self._live and self._manual is None and not self._expanded:
            self.set_expanded(True)

    def _trim(self) -> None:



        live = self.status == "running" and self._live and not self._show_all
        lines = self._lines()

        hidden = len(lines) - _LIVE_ROWS if live and len(lines) > _LIVE_ROWS + 1 else 0
        for i, widget in enumerate(lines):
            widget.setVisible(i >= hidden)
        if hidden:


            self._earlier_label.setText(
                self.tr("%n earlier actions", "", hidden))
        self._earlier.setVisible(bool(hidden))

    def _on_earlier_clicked(self) -> None:
        self._show_all = True
        self._trim()

    def _on_head_clicked(self) -> None:
        self._manual = not self._expanded
        if self._view_held is None:
            view = self.parentWidget()
            while view is not None and not hasattr(view, "hold_view"):
                view = view.parentWidget()
            if view is not None:
                view.hold_view()
                self._view_held = view
        self.set_expanded(self._manual)
        if self._roll_anim is None:
            self._let_view_go()

    def _let_view_go(self) -> None:

        view, self._view_held = self._view_held, None
        if view is None:
            return

        def _go():
            try:
                view.release_view()
            except RuntimeError:
                pass

        QTimer.singleShot(0, _go)

    def hold(self, anim) -> None:

        self._anims.add(anim)

    def release(self, anim) -> None:
        self._anims.discard(anim)

    def _fade_up(self, widget: QWidget) -> None:




        if self.isVisible() and self._expanded and self._roll_anim is None:
            fade_up(widget, self)

    def set_note(self, text: str) -> None:

        if text != self._note:
            self._note = text
            self._sync_head()

    def set_quiet(self, text: str) -> None:


        text = text if self.status == "running" else ""


        if text and self._latest and self.tools and all(c.ok is not None or c.ended for c in self.tools):
            self._latest = ""
            self._sync_head()
        if text == self._quiet.text() and self._quiet.isVisibleTo(self._head) == bool(text):
            return
        self._quiet.setText(text)
        self._quiet.setVisible(bool(text))
        self.updateGeometry()

    def running_title(self) -> str:


        if self._note:
            return self._note
        if self._latest:
            return self._latest
        active = any(c.ok is None and not c.ended for c in self.tools)
        return self.tr("Working") if active else self.tr("Thinking")

    def _sync_head(self) -> None:
        live = self.status == "running"


        rows = self.rows()
        blocked = not live and any(row.blocked() for row in rows) and self.status != "failed"
        if self.status == "failed":
            self._icon.setPixmap(pixmap_for(self, "lu.x", _SPARK_PX, qcolor(RED)))
        elif blocked:

            self._icon.setPixmap(pixmap_for(self, "lock", _SPARK_PX, qcolor(INK_2)))
        elif self.status in ("cancelled", "interrupted"):
            self._icon.setPixmap(pixmap_for(self, "lu.minus", _SPARK_PX, qcolor(INK_3)))
        elif not live and rows and all(row.declined() for row in rows):

            self._icon.setPixmap(pixmap_for(self, "lu.minus", _SPARK_PX, qcolor(INK_3)))
        else:
            self._icon.setPixmap(pixmap_for(self, "lu.circle-check", _SPARK_PX, qcolor(GREEN)))
        dots = live and self._live
        self._icon.setVisible(not dots)
        self._dots.setVisible(dots)
        if dots:
            self._dots.set_motion(not (callable(self._reduced_motion) and self._reduced_motion()))
            self._dots.start()
        else:
            self._dots.stop()
        if live:
            self._live_text.setText(self.running_title())
            motion = not (callable(self._reduced_motion) and self._reduced_motion())
            self._live_text.set_motion(motion)
            self._live_text.start()
        else:
            self._live_text.stop()
            line = self.head_line()


            self._title.set_elide_mode(Qt.TextElideMode.ElideRight)
            self._title.setText(line)
        last = rows[-1].cards[-1] if not live and len(rows) == 1 and rows[0].cards else None
        denied = last is not None and str(getattr(last, "ended", "") or "") == "denied" \
            and self.status not in ("failed", "cancelled", "interrupted")
        said = self.tr("denied") if denied else self.tr("blocked") if blocked else ""
        self._title_outcome.setText(said)
        self._title_outcome.setVisible(bool(said))
        self._live_text.setVisible(live)
        self._title.setVisible(not live)
        if not live:
            self._quiet.hide()

    def eventFilter(self, watched, event):  # noqa: N802

        if watched is self._head and event.type() == QEvent.Type.ToolTip:
            live = self._live_text.isVisible()
            words = self.running_title() if live else self._title.full_text()
            label = self._live_text if live else self._title
            cut = label.is_cut() if live else \
                label.fontMetrics().horizontalAdvance(words) > label.contentsRect().width()
            if not live and not self._expanded and len(self.rows()) > 1:
                steps = [r.described() or r.intent() for r in self.rows()[:8]]
                tip = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps) if s)
                if len(self.rows()) > 8:
                    tip += "\n" + self.tr("+{n} more").format(n=len(self.rows()) - 8)
                if tip:
                    QToolTip.showText(event.globalPos(), plain_tip(tip), self._head)
                    return True
            if words and cut:
                QToolTip.showText(event.globalPos(), plain_tip(words), self._head)
            else:
                QToolTip.hideText()
            return True
        return super().eventFilter(watched, event)

    def head_line(self) -> str:



        if self.status == "failed":
            return self.tr("Failed")
        if self.status == "cancelled":
            return self.tr("Stopped")
        if self.status == "waiting":

            return self.tr("Waiting for you")
        if self.status == "interrupted":


            return self.tr("QGIS closed before this finished")
        rows = self.rows()
        if len(rows) == 1:


            said = rows[0].described()
            return said if said and rows[0].repeats == 1 else rows[0].intent()
        if rows:
            return self.tr("{n} steps").format(n=len(rows))
        return self.tr("Thought")

    def close(self) -> None:



        if self.status != "running":
            return
        self.status = "closed"
        for row in self.rows():
            if not row.follows_job():
                row.end_job()
        self.duration_s = self._clock.elapsed() if self._live else None
        self._clock.freeze(self.duration_s)
        self._sync_head()
        self._trim()
        self._auto_fold()

    def finish(self, status: str, duration_s=None, stored: bool = False) -> None:








        if self.status != "running":
            return
        was_live = self.status == "running"
        self.status = status or "done"
        for row in self.rows():
            if not row.follows_job():
                row.end_job()
        if was_live:
            if self.status in ("failed", "cancelled") and duration_s is not None and not stored:


                self.duration_s = duration_s
            elif self._live and not stored:
                self.duration_s = self._clock.elapsed()
            elif duration_s is not None:
                self.duration_s = duration_s
            self._clock.freeze(self.duration_s)



        self._sync_head()
        self._trim()
        self._auto_fold()

    def _on_job_end(self) -> None:

        if self.status != "running":
            self._auto_fold()

    def _auto_fold(self) -> None:


        if self._manual is not True and not any(row.follows_job() for row in self.rows()):
            self.set_expanded(False)

    def reveal_failure(self) -> bool:






        rows = self.rows()
        last_ok = max((i for i, row in enumerate(rows) if row.ended_well()), default=-1)
        failed = [row for row in rows[last_ok + 1:] if row.failed()]
        if not failed:
            return False
        failed[-1].set_open(True)
        self.set_expanded(True)
        return True

    def toggle(self) -> None:
        self._on_head_clicked()

    def set_expanded(self, expanded: bool) -> None:








        expanded = bool(expanded)
        was, self._expanded = self._expanded, expanded
        if was == expanded or card_base.reduced_motion(self):
            if was != expanded:
                self._stop_roll()
            self._chevron.set_open(expanded)
            self._body.setVisible(expanded)
            self._body.setMaximumHeight(_UNBOUNDED if expanded else 0)
            self.toggled.emit(expanded)
            return
        self._chevron.set_open(expanded, _FOLD_MS)
        self._roll(expanded)
        self.toggled.emit(expanded)

    def _roll(self, open_it: bool) -> None:











        target = self._body.heightForWidth(self._body.width() or self.width())
        start = self._body.height() if self._body.isVisible() else 0







        self._stop_roll(settle=False)
        if open_it:
            self._body.setMaximumHeight(start)
            self._body.setVisible(True)
        roll = QVariantAnimation(self)
        roll.setDuration(_FOLD_MS)
        roll.setEasingCurve(EASE_ENTER)
        roll.setStartValue(float(start))
        roll.setEndValue(float(target if open_it else 0))

        def _step(value):
            try:
                self._body.setMaximumHeight(max(0, int(value)))
            except RuntimeError:
                pass

        def _ended():


            if self._roll_anim is roll:
                self._roll_anim = None
            self._roll_done(open_it)

        roll.valueChanged.connect(_step)
        roll.finished.connect(_ended)
        self._roll_anim = roll
        roll.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _stop_roll(self, settle: bool = True) -> None:



        roll = self._roll_anim
        self._roll_anim = None
        if roll is None:
            return
        try:
            roll.stop()
        except (RuntimeError, AttributeError):
            pass


        if settle:
            self._roll_done(self._expanded)

    def cleanup(self) -> None:

        self._stop_roll()
        for anim in list(self._anims):
            try:
                anim.stop()
            except (RuntimeError, AttributeError):
                pass
        self._anims.clear()
        self._chevron.cleanup()
        self._live_text.stop()
        self._dots.stop()
        self._clock.stop()
        for row in self.rows():
            row.cleanup()

    def _roll_done(self, open_it: bool) -> None:
        self._let_view_go()
        try:
            self._body.setVisible(open_it)

            self._body.setMaximumHeight(_UNBOUNDED if open_it else 0)
        except RuntimeError:
            pass

    def is_expanded(self) -> bool:
        return self._expanded

