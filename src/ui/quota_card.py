# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



















from __future__ import annotations

import functools
import html

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.qt_compat import disconnect_quietly
from ..core.quota_view import WARN_AT_RUNS_LEFT
from ..core.served_state import (
    get_contact_url,
    get_more_tasks_offer,
    get_pro_offer,
    get_pro_price,
    get_pro_price_excludes_tax,
    get_pro_runs_per_month,
    get_promo_active,
    get_student_offer,
    offer_text,
)
from ..core.telemetry_errors import report_exception
from .external_links import open_external_url
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .style import (
    _BTN_ICON,
    _BTN_OFFER_PILL,
    ACCENT_INK,
    FONT_BODY,
    FONT_HINT,
    FONT_PROSE,
    HIT_PX,
    INK,
    INK_2,
    INK_3,
    LINE,
    OFFER_PILL_PX,
    RADIUS_PANEL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    SURFACE,
    WEIGHT_MEDIUM,
    keyboard_ring,
)
from .team_questions import TeamQuestions, contact_form_url, open_contact_page
from .tool_describe import group_number



_CARD_QSS = (
    f"QWidget#quotaCard {{ background: {SURFACE}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_PANEL}px; }}"
    "QLabel { background: transparent; border: none; }"
)
_TITLE_QSS = f"font-size: {FONT_PROSE}px; font-weight: {WEIGHT_MEDIUM}; color: {INK};"
_NOTE_QSS = f"font-size: {FONT_BODY}px; color: {INK_2};"
_CAPTION_QSS = f"font-size: {FONT_HINT}px; color: {INK_3};"
_CARD_MARGINS = (16, 12, 12, 16)
_CLOSE_PX = 16

_SEAT_W, _SEAT_H = 36, 46

_BUTTON_PAD = 44
_WARNING_QSS = f"font-size: {FONT_HINT}px; color: {INK}; font-weight: {WEIGHT_MEDIUM}; background: transparent;"


def _link(href: str, text: str) -> str:
    return f'<a href="{href}" style="color: {INK_2}; text-decoration: none;">{html.escape(text)}</a>'


def _note_html(text: str) -> str:

    return html.escape(text).replace("\n", "<br>")


def company_form_url() -> str:

    return contact_form_url(get_contact_url(), "plugin_checkout", "company")


_STUDENT_SEEN: set = set()


def _track_student(event_name: str, surface: str) -> None:
    try:
        from ..core import telemetry
        from ..core import telemetry_events as ev

        telemetry.track(getattr(ev, event_name), {"product": "ai_agent", "surface": surface})
    except Exception:  # nosec B110
        pass


def note_student_offer_shown(surface: str) -> None:

    if surface in _STUDENT_SEEN:
        return
    _STUDENT_SEEN.add(surface)
    _track_student("STUDENT_OFFER_SHOWN", surface)


def open_student_offer(surface: str, parent=None) -> None:

    offer = get_student_offer()
    if not offer or not offer.get("url"):
        return
    _track_student("STUDENT_OFFER_CLICKED", surface)
    open_external_url(offer["url"], parent=parent)


class RunsLeftLine(QWidget):






    requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("runsLeftLine")
        self.where = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)



        self._label = QLabel(self)
        self._label.setTextFormat(Qt.TextFormat.RichText)
        self._label.setWordWrap(True)
        self._label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self._label.linkActivated.connect(self._on_link)
        self._plain = ""
        row.addWidget(self._label, 1)

    def set_balance(self, left: int, limit: int, trial: tuple | None = None) -> None:


        self.where = "warning" if left <= WARN_AT_RUNS_LEFT else ""
        if self.where == "warning":
            count = (offer_text("runs.left.one", self.tr("1 task left")) if left == 1
                     else offer_text("runs.left.many", self.tr("{n} tasks left"), n=group_number(left)))
            link = (trial_short() if trial
                    else offer_text("runs.link.pro", self.tr("Get more with Pro")))
            self._label.setStyleSheet(scale_qss_font_px(_WARNING_QSS))
            text = (f'{html.escape(count)} &middot; <a href="pro" style="color: {ACCENT_INK};'
                    f' text-decoration: none;">{html.escape(link)}</a>')
            self._plain = f"{count} {link}"
            student = get_student_offer()
            if student and student["state"] == "offer":
                text += (f' &middot; <a href="student" style="color: {ACCENT_INK};'
                         f' text-decoration: none;">{html.escape(student["label"])}</a>')
                self._plain += f" {student['label']}"
                note_student_offer_shown("upgrade_line")
            self._label.setText(text)
        else:

            self._label.setText("")
            self._plain = ""
        tip = ""
        if self.where == "warning":
            tip = (trial_promise(*trial) if trial else
                   offer_text("runs.tip.pro", self.tr(
                       "Pro: {n} tasks a month, higher effort levels and Autopilot."),
                       n=group_number(get_pro_runs_per_month())))
        self._label.setToolTip(tip)

    def text(self) -> str:
        return self._plain

    def _on_link(self, href: str) -> None:
        if href == "student":
            open_student_offer("upgrade_line", self.window() or self)
            return
        self.requested.emit(self.where)


def pro_price_per_month() -> str:




    if not get_promo_active():
        return ""
    price = get_pro_price()
    if not price:
        return ""
    if get_pro_price_excludes_tax():
        return offer_text("price.month.excl_vat",
                          QCoreApplication.translate("QuotaCard", "{amount}/month excl. VAT"), amount=price)
    return offer_text("price.month", QCoreApplication.translate("QuotaCard", "{amount}/month"), amount=price)


def payment_cta(amount: str, declined: bool) -> str:

    if declined:
        return offer_text("declined.button", QCoreApplication.translate("QuotaCard", "Try another card"))
    if amount:
        return offer_text("payment.button.amount", QCoreApplication.translate("QuotaCard", "Pay {amount} now"),
                          amount=amount.replace("&", "&&"))
    return offer_text("payment.button", QCoreApplication.translate("QuotaCard", "Pay now"))


def trial_cta(_days: int = 7) -> str:

    return offer_text("trial.button", QCoreApplication.translate("QuotaCard", "Start free trial"))


def trial_short() -> str:

    return offer_text("trial.short", QCoreApplication.translate("QuotaCard", "Free trial"))


def get_pro_label() -> str:

    return offer_text("pro.button", QCoreApplication.translate("QuotaCard", "Get Pro"))


def trial_reassurance() -> str:


    student = get_student_offer()
    if student and student.get("applied"):
        return offer_text("trial.reassure.student", QCoreApplication.translate(
            "QuotaCard",
            "Pay nothing today, then your student price each month. Cancel anytime."))
    price = get_pro_price()
    if not price:
        return offer_text("trial.reassure.local", QCoreApplication.translate(
            "QuotaCard",
            "Pay nothing today, then your local price each month. Cancel anytime."))
    if get_pro_price_excludes_tax():
        return offer_text("trial.reassure.excl_vat", QCoreApplication.translate(
            "QuotaCard",
            "Pay nothing today, then {price}/month excl. VAT. Cancel anytime."),
            price=price)
    return offer_text("trial.reassure.price", QCoreApplication.translate(
        "QuotaCard", "Pay nothing today, then {price}/month. Cancel anytime."),
        price=price)


def trial_promise(days: int, _ends_on: str | None = None) -> str:

    return f"{trial_cta(days)}. {trial_reassurance()}"


def _never_blank(plain: str):







    def decorate(show):
        @functools.wraps(show)
        def shown(self, *args, **kwargs):
            try:
                show(self, *args, **kwargs)
            except Exception as error:  # noqa: BLE001
                report_exception(error, "card_fallback", __name__, slot=show.__name__)
                if not plain:
                    self.clear()
                    return
                self._title.setText(QCoreApplication.translate("QuotaCard", plain))
                self.show()
        return shown
    return decorate


class QuotaCard(QWidget):










    plans_requested = pyqtSignal(str)
    contact_requested = pyqtSignal(str)
    return_closed = pyqtSignal()
    low_closed = pyqtSignal()
    welcome_closed = pyqtSignal()
    start_now_requested = pyqtSignal()

    more_tasks_requested = pyqtSignal(str)
    pay_requested = pyqtSignal()

    moment_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = ""
        self.moment = ""
        self._labels = ("", "")

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE_OUTER)

        self._seat = QWidget(self)
        self._seat.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._seat.setFixedSize(scale_px_length(_SEAT_W), scale_px_length(_SEAT_H))
        self._seat.hide()
        outer.addWidget(self._seat, 0, Qt.AlignmentFlag.AlignBottom)
        self._card = QWidget(self)
        self._card.setObjectName("quotaCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._card.setStyleSheet(_CARD_QSS)
        outer.addWidget(self._card, 1)
        col = QVBoxLayout(self._card)
        col.setContentsMargins(*_CARD_MARGINS)
        col.setSpacing(SPACE_TIGHT)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE_CARD)
        self._title = QLabel(self._card)
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setStyleSheet(scale_qss_font_px(_TITLE_QSS))
        head.addWidget(self._title, 1)
        self._step = QLabel(self._card)
        self._step.setStyleSheet(scale_qss_font_px(_CAPTION_QSS))
        self._step.hide()
        head.addWidget(self._step, 0, Qt.AlignmentFlag.AlignTop)
        self._close = QToolButton(self._card)
        self._close.setIcon(QIcon(pixmap_for(self._close, "close", _CLOSE_PX, QColor(INK_3))))
        self._close.setAutoRaise(True)
        self._close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._close.setFixedSize(scale_px_length(HIT_PX), scale_px_length(HIT_PX))
        self._close.setAccessibleName(self.tr("Close"))
        self._close.setToolTip(self.tr("Close"))
        self._close.setStyleSheet(_BTN_ICON)
        keyboard_ring(self._close)
        self._close.clicked.connect(self._on_close)
        head.addWidget(self._close, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        self._note = QLabel(self._card)
        self._note.setTextFormat(Qt.TextFormat.RichText)
        self._note.setStyleSheet(scale_qss_font_px(_NOTE_QSS))
        self._note.setContentsMargins(0, 0, 0, SPACE_CARD)
        self._note.linkActivated.connect(self._on_link)
        col.addWidget(self._note)

        self._team_q = TeamQuestions("team_card", "", company_form_url, self._card)
        self._team_q.changed.connect(self._team_changed)
        self._team_q.answered.connect(lambda: self.contact_requested.emit(self._where()))
        self._team_q.booked.connect(lambda: self.contact_requested.emit(self._where() + ":book"))
        self._team_q.sent.connect(lambda: self.moment_changed.emit("sent"))
        self._team_q.back_out.connect(lambda: self.plans_requested.emit("checkout_return"))
        self._team_q.hide()
        col.addWidget(self._team_q)
        self._button = QPushButton(self._card)
        self._button.setStyleSheet(_BTN_OFFER_PILL)
        keyboard_ring(self._button)
        self._button.setFixedHeight(scale_px_length(OFFER_PILL_PX))
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.setAutoDefault(False)
        col.addWidget(self._button, 0, Qt.AlignmentFlag.AlignLeft)
        self._caption = QLabel(self._card)
        self._caption.setStyleSheet(scale_qss_font_px(_CAPTION_QSS))
        col.addWidget(self._caption)

        self._links = QLabel(self._card)
        self._links.setStyleSheet(scale_qss_font_px(_CAPTION_QSS))
        self._links.setTextFormat(Qt.TextFormat.RichText)
        self._links.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self._links.linkActivated.connect(self._on_link)
        col.addWidget(self._links)
        for label in (self._title, self._note, self._caption, self._links):
            label.setWordWrap(True)
        for label in (self._title, self._caption):
            label.setTextFormat(Qt.TextFormat.PlainText)

        for label in (self._title, self._caption):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.LinksAccessibleByMouse
                                           | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.hide()

    def seat(self) -> QWidget:

        return self._seat

    def set_seat_shown(self, shown: bool) -> None:

        if self._seat.isHidden() != shown:
            return
        self._seat.setVisible(shown)
        self.layout().activate()

    def focus_widget(self) -> QWidget:

        return self._team_q.focus_widget() if self._team_q.isVisible() else self._button

    def offers(self) -> bool:

        return self.moment in ("low", "wall") or (self.state == "paid_out" and self._button.isVisible())



    @_never_blank("")
    def show_low(self, left: int, reset_text: str = "", trial: tuple | None = None) -> None:



        del reset_text
        self.state = "free_low"
        self._set(offer_text("low.title.one", self.tr("1 task left this month")) if left == 1
                  else offer_text("low.title.many", self.tr("{n} tasks left this month"), n=group_number(left)),
                  offer_text("low.note.trial", self.tr("Try Pro free for a week to get more tasks.")) if trial
                  else offer_text("low.note.return", self.tr("Come back to Pro for {n} tasks a month."),
                                  n=group_number(get_pro_runs_per_month())) if get_pro_offer() == "return"
                  else offer_text("low.note.pro", self.tr("Get Pro for {n} tasks a month."),
                                  n=group_number(get_pro_runs_per_month())),
                  close=True)
        self._offer(trial, wall=False)
        self._moment("low")

    @_never_blank(QT_TRANSLATE_NOOP("QuotaCard", "You used all your tasks this month"))
    def show_exhausted(self, is_subscriber: bool, limit: int, reset_text: str = "",
                       trial: tuple | None = None, account_cap: str | None = None,
                       start_now: bool = False) -> None:










        if is_subscriber:
            self.state = "paid_out"
            if limit and reset_text:
                note = offer_text("spent.note.both", self.tr(
                    "All {n} tasks used. They reset on {date}."), n=group_number(limit), date=reset_text)
            elif reset_text:
                note = offer_text("spent.note.date", self.tr("Your tasks reset on {date}."), date=reset_text)
            else:
                note = offer_text("spent.note.used", self.tr("You used all {n} tasks this month."),
                                  n=group_number(limit)) if limit else ""
            self._set(offer_text("spent.title", self.tr("You used all your tasks this month")), note)
            more = None if start_now else get_more_tasks_offer()
            if start_now:
                self._button_says(offer_text("spent.start", self.tr("Start Pro now")))
                self._route_button(self.start_now_requested.emit)
            elif more:

                self._button_says(more["cta"])
                self._route_button(lambda: self.more_tasks_requested.emit(more["url"]))
                self._caption.setText(more["label"])
                self._caption.show()
            else:
                self._button.hide()
            self._links.setText(_link("write", offer_text("spent.write", self.tr("Contact us for more tasks"))))
            self._links.show()
            self._moment("spent")
            return
        self.state = "free_out"
        if account_cap is not None:
            note = account_cap or (
                offer_text("cap.note.trial", self.tr(
                    "Other accounts on this computer already used the free plan. Try Pro free for a week."))
                if trial else offer_text("cap.note.pro", self.tr(
                    "Other accounts on this computer already used the free plan. Upgrade to Pro to keep going.")))
            self._set(offer_text("cap.title", self.tr("No free tasks left on this computer")), note)
        else:
            self._set(offer_text("wall.title", self.tr("You used your last task")),
                      offer_text("wall.note.date", self.tr("Your tasks reset on {date}."), date=reset_text)
                      if reset_text
                      else offer_text("wall.note.reset", self.tr("Your tasks reset next month.")))
        self._offer(trial, wall=True)
        if account_cap is not None:


            self._caption.hide()
            self._links.setText(_link("cap", self.tr("Shared computer or a mistake? Contact us")))
            self._links.show()
        self._moment("wall")

    @_never_blank(QT_TRANSLATE_NOOP("QuotaCard", "Your Pro payment failed"))
    def show_payment_failed(self, amount: str = "", declined: bool = False) -> None:




        self.state = "payment_failed"
        if declined:
            self._set(offer_text("declined.title", self.tr("Card declined")),
                      offer_text("declined.note", self.tr("Your trial did not start. You were not charged.")))
        else:
            self._set(offer_text("payment.title.amount", self.tr("Payment of {amount} failed"), amount=amount)
                      if amount else offer_text("payment.title", self.tr("Your Pro payment failed")),
                      offer_text("payment.note", self.tr("Pro is paused until payment goes through.")))
        self._button_says(payment_cta(amount, declined))
        self._route_button(self.pay_requested.emit)
        self._links.hide()
        self._moment("payment")

    @_never_blank("")
    def show_checkout_return(self, trial: tuple | None = None) -> None:




        del trial
        if self.state == "checkout_return":
            self._moment("return")
            return
        self.state = "checkout_return"
        self._team_q.first_back = offer_text("return.back", self.tr("Back to Pro"))
        self._team_q.start()
        self._moment("return")

    @_never_blank(QT_TRANSLATE_NOOP("QuotaCard", "Welcome to Pro"))
    def show_pro_welcome(self, limit: int, trial_until: str = "") -> None:


        self.state = "pro_welcome"
        lines = ([offer_text("welcome.runs", self.tr("You now have {n} tasks a month."), n=group_number(limit))]
                 if limit > 0 else [])
        if trial_until:
            lines.append(offer_text("welcome.trial", self.tr("Your free trial runs until {date}."), date=trial_until))
        self._set(offer_text("welcome.title", self.tr("Welcome to Pro")), " ".join(lines))
        self._button_says(offer_text("welcome.ok", self.tr("OK")))
        self._route_button(self.welcome_closed.emit)
        self._links.hide()
        self._moment("welcome")

    def clear(self) -> None:
        self.state = self.moment = ""
        self._team_q.stop()
        self.hide()



    def _set(self, title: str, note: str, close: bool = False) -> None:
        self._title.setText(title)
        self._note.setText(_note_html(note))
        self._note.setVisible(bool(note))
        self._close.setVisible(close)
        self._caption.hide()
        self._step.hide()

        self._team_q.stop()
        self._team_q.hide()



    def _team_changed(self) -> None:



        team = self._team_q
        self._title.setWordWrap(True)
        self._title.setText(team.question() or team.title())
        self._note.clear()
        self._note.hide()
        self._close.setVisible(True)
        step = team.step_label()
        self._step.setText(step)
        self._step.setVisible(bool(step))
        for widget in (self._button, self._caption, self._links):
            widget.hide()
        team.show()

    def _moment(self, moment: str) -> None:
        self.show()
        if moment != self.moment:
            self.moment = moment
            self.moment_changed.emit(moment)

    def _offer(self, trial: tuple | None, wall: bool) -> None:



        where = self._where()
        if trial:
            self._button_says(trial_cta(trial[0]), trial_short())
            self._button.setToolTip(trial_promise(*trial))
            text = offer_text("wall.caption.trial", self.tr("Pay nothing today"))
        else:
            self._button_says(get_pro_label())

            price = get_pro_price() if pro_price_per_month() else ""
            if price and get_pro_price_excludes_tax():
                text = offer_text("wall.caption.price.excl_vat",
                                  self.tr("{price}/month excl. VAT. Cancel anytime."), price=price)
            else:
                text = offer_text("wall.caption.price", self.tr("{price}/month. Cancel anytime."),
                                  price=price) if price else ""
            if not text and get_pro_offer() == "return":
                text = offer_text("wall.caption.return", self.tr("{n} tasks a month. Cancel anytime."),
                                  n=group_number(get_pro_runs_per_month()))
        self._caption.setText(text)
        self._caption.setVisible(wall and bool(text))
        self._route_button(lambda: self.plans_requested.emit(where))
        student = get_student_offer()
        student = not wall and student and student["state"] == "offer"
        if student:
            self._links.setText(_link("student", get_student_offer()["label"]))
            note_student_offer_shown("low_card")
        self._links.setVisible(bool(student))

    def _button_says(self, label: str, short: str = "") -> None:
        self._labels = (label, short or label)
        self._button.setToolTip("")
        self._button.show()
        self._fit_button()

    def _fit_button(self) -> None:


        label, short = self._labels
        if not label:
            return
        self._button.ensurePolished()
        room = self._card.width() - _CARD_MARGINS[0] - _CARD_MARGINS[2]
        need = self._button.fontMetrics().horizontalAdvance(label) + scale_px_length(_BUTTON_PAD)
        self._button.setText(label if room <= 0 or need <= room else short)
        self._button.setAccessibleName(label.replace("&&", "&"))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_button()

    def _where(self) -> str:

        return {"checkout_return": "checkout_return", "free_low": "low_card"}.get(self.state, "exhausted_card")

    def _on_link(self, href: str) -> None:
        if href == "student":
            open_student_offer("low_card", self.window() or self)
        elif href == "plans":
            self.plans_requested.emit("checkout_return")
        elif href in ("write", "cap"):
            self._write()

    def _on_close(self) -> None:
        (self.low_closed if self.state == "free_low" else self.return_closed).emit()

    def _write(self) -> None:

        self.contact_requested.emit(self._where())
        open_contact_page(self, "question")

    def _route_button(self, slot) -> None:
        disconnect_quietly(self._button, "clicked")
        if slot is not None:
            self._button.clicked.connect(slot)
