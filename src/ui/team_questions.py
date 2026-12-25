# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from qgis.PyQt.QtCore import QPointF, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..api.account import GenericRequestTask, auth_key_mark, openable_https, site_url, stored_auth_header
from ..api.terralab_client import TerraLabClient
from ..core.host_platform import contact_versions
from ..core.i18n import contact_language
from ..core.served_state import CONTACT_URL, get_contact_url
from ..core.task_start import add_task
from .external_links import open_external_url
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .settings_pages import INPUT_QSS
from .style import (
    _BTN_GHOST,
    _BTN_OFFER_PILL,
    ACCENT_BORDER,
    BTN_PX,
    FONT_BODY,
    FONT_HINT,
    GLYPH,
    INK_2,
    INK_3,
    OFFER_PILL_PX,
    ON_ACCENT_DISABLED,
    RED,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    keyboard_ring,
)



_FORM_VALUE = re.compile(r"^[\w .()+-]{1,40}$", re.ASCII)

_TEAM_NEEDS = (("training", "lu.book-open"), ("price", "lu.file-text"),
               ("security", "lu.shield-check"), ("volume", "lu.trending-up"))
_TEAM_SEATS = ("1", "2-5", "6-20", "20+")

_TEAM_ORGS = (("consulting", "lu.building-2"), ("public", "lu.landmark"),
              ("ngo_research", "lu.heart-handshake"), ("company", "lu.briefcase-business"))


_HOST_PX = 64
_NOTE_QSS = f"font-size: {FONT_BODY}px; color: {INK_2};"
_CAPTION_QSS = f"font-size: {FONT_HINT}px; color: {INK_3};"
_ERROR_QSS = f"font-size: {FONT_HINT}px; color: {RED};"
_CHOICE_QSS = _BTN_GHOST + f"QPushButton {{ text-align: left; padding: 0 {SPACE_CARD}px; }}"
_PILL_WAITS_QSS = f"QPushButton:disabled {{ background: {ACCENT_BORDER}; color: {ON_ACCENT_DISABLED}; }}"


_CHOICE_MIN_PX = 64


def _apple(side: int) -> QPixmap:


    ratio = 2
    out = QPixmap(side * ratio, side * ratio)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(side * ratio / 100.0, side * ratio / 100.0)
        body = QPainterPath()
        body.moveTo(50, 27)
        body.cubicTo(40, 17, 10, 19, 10, 52)
        body.cubicTo(10, 79, 29, 97, 42, 95)
        body.cubicTo(46, 94, 48, 92, 50, 92)
        body.cubicTo(52, 92, 54, 94, 58, 95)
        body.cubicTo(71, 97, 90, 79, 90, 52)
        body.cubicTo(90, 19, 60, 17, 50, 27)
        body.closeSubpath()
        stem = QPen(QColor("#6b4a2b"), 4.2)
        stem.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(stem)
        p.drawLine(QPointF(50, 28), QPointF(53, 9))
        p.setPen(Qt.PenStyle.NoPen)
        leaf = QPainterPath()
        leaf.moveTo(53, 17)
        leaf.cubicTo(58, 6, 72, 4, 78, 9)
        leaf.cubicTo(73, 19, 60, 22, 53, 17)
        p.fillPath(leaf, QColor("#4fae4a"))
        p.fillPath(body, QColor("#c8343b"))
        p.save()
        p.setClipPath(body)
        p.translate(-5, -6)
        p.fillPath(body, QColor("#e5484d"))
        p.restore()
        p.setBrush(QColor("#ff9aa2"))
        p.setOpacity(0.55)
        for cx in (27, 73):
            p.drawEllipse(QPointF(cx, 72), 6.5, 3.6)
        p.setOpacity(1.0)
        navy = QColor("#1e487b")
        for cx in (37, 63):
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(cx, 58), 7.6, 9.0)
            p.setBrush(navy)
            p.drawEllipse(QPointF(cx + 0.6, 59.2), 4.3, 5.1)
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(cx - 0.8, 57.0), 1.7, 1.7)
        frame = QPen(navy, 2.6)
        frame.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(frame)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for cx in (37, 63):
            p.drawEllipse(QPointF(cx, 58), 11.5, 11.5)
        p.drawArc(QRectF(47, 53, 6, 6), 0, 180 * 16)
        p.drawLine(QPointF(25.5, 56), QPointF(18, 53))
        p.drawLine(QPointF(74.5, 56), QPointF(82, 53))
    finally:
        p.end()
    out.setDevicePixelRatio(float(ratio))
    return out

def contact_form_url(base: str, source: str, topic: str) -> str:



    found = contact_versions()
    ours = {"from": source, "topic": topic, "plugin": "ai-agent", "v": found.get("plugin_version", ""),
            "qgis": found.get("qgis_version", ""), "os": found.get("os", "")}
    parts = urlsplit(site_url(base) or CONTACT_URL)
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ours]
    added = [(k, v) for k, v in ours.items() if _FORM_VALUE.match(v or "")]
    return urlunsplit(parts._replace(query=urlencode(kept + added)))


def open_contact_page(parent: QWidget, topic: str = "") -> None:

    open_external_url(contact_form_url(get_contact_url(), "plugin", topic), parent=parent)


def ghost_choice(parent: QWidget, text: str, glyph: str = "") -> QPushButton:

    button = QPushButton(text, parent)
    button.setStyleSheet(scale_qss_font_px(_CHOICE_QSS))
    button.setMinimumWidth(scale_px_length(_CHOICE_MIN_PX))
    keyboard_ring(button)
    button.setFixedHeight(scale_px_length(BTN_PX))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setAutoDefault(False)
    button.setAccessibleName(text)
    if glyph:
        button.setIcon(QIcon(pixmap_for(button, glyph, GLYPH, QColor(INK_2))))
    return button


def pill_button(parent: QWidget, text: str) -> QPushButton:
    button = QPushButton(text, parent)
    button.setStyleSheet(_BTN_OFFER_PILL + _PILL_WAITS_QSS)
    keyboard_ring(button)
    button.setFixedHeight(scale_px_length(OFFER_PILL_PX))
    button.setMinimumWidth(scale_px_length(_CHOICE_MIN_PX))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setAutoDefault(False)
    return button


def link_html(href: str, text: str) -> str:
    return f'<a href="{href}" style="color: {INK_2}; text-decoration: none;">{html.escape(text)}</a>'


class TeamQuestions(QWidget):










    changed = pyqtSignal()
    answered = pyqtSignal()
    sent = pyqtSignal()
    back_out = pyqtSignal()
    booked = pyqtSignal()
    fell_back = pyqtSignal(str)

    def __init__(self, entry: str, first_back: str, fallback_url, parent=None):



        super().__init__(parent)
        self._entry = entry
        self.first_back = first_back

        self.links_shown = True
        self._fallback_url = fallback_url
        self.step = ""


        self._team: dict = {}
        self._account_mark = ""
        self._task = None
        self._size_task = None
        self._gen = 0
        self._counted = False
        self._booking_url = ""

        self._booking_due = False
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_TIGHT)
        self._body = QWidget(self)
        self._body_col = QVBoxLayout(self._body)
        self._body_col.setContentsMargins(0, SPACE_TIGHT, 0, SPACE_TIGHT)
        self._body_col.setSpacing(SPACE_TIGHT)
        col.addWidget(self._body)
        self._error = QLabel(self)
        self._error.setWordWrap(True)
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        self._error.setStyleSheet(scale_qss_font_px(_ERROR_QSS))
        self._error.hide()
        col.addWidget(self._error)
        self._send = pill_button(self, self.tr("Continue"))
        self._send.clicked.connect(self._on_send)
        self._send.hide()
        col.addWidget(self._send, 0, Qt.AlignmentFlag.AlignLeft)
        self._links = QLabel(self)
        self._links.setWordWrap(True)
        self._links.setStyleSheet(scale_qss_font_px(_CAPTION_QSS))
        self._links.setTextFormat(Qt.TextFormat.RichText)
        self._links.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self._links.linkActivated.connect(self._on_link)
        col.addWidget(self._links)



    def title(self) -> str:
        return self.tr("Choose your slot") if self.step == "book" else self.tr("AI Agent for your team")

    def question(self) -> str:
        return {"book": self._offer(),
                "need": self.tr("Using AI Agent at work? We set it up with you and your team. "
                                "What do you need?"),
                "seats": self.tr("How many people use or could use QGIS at your organization?"),
                "org": self.tr("What kind of organization?"),
                "contact": self.tr("Your work email or your organization's website, so we know who we are "
                                   "talking to.")}.get(self.step, "")

    def _offer(self) -> str:


        return {"training": self.tr("Let's find a time to train your team on AI Agent."),
                "price": self.tr("Let's sort out your quote or invoice together."),
                "security": self.tr("Let's go through security and what happens to your data."),
                "volume": self.tr("Let's work out how many tasks your team needs."),
                }.get(self._team.get("want"), self.tr("Let's set up AI Agent for your team."))

    def step_label(self) -> str:

        number = {"need": 1, "seats": 2, "org": 3}.get(self.step)
        return self.tr("{n}/3").format(n=number) if number else ""



    def start(self) -> None:

        self.stop()
        self._account_mark = auth_key_mark(stored_auth_header())
        self._show("need")

    def stop(self, *, going_back: bool = False) -> None:

        self._gen += 1
        self._size_task = self._task = None
        self._booking_due = False
        self._body.setEnabled(True)
        self._send.setEnabled(True)
        if not going_back:
            self._team, self._counted, self._booking_url = {}, False, ""
            self._account_mark = ""
            for field in self._body.findChildren(QLineEdit):
                field.clear()

    def _same_account(self, auth: dict) -> bool:
        if auth_key_mark(auth) == self._account_mark:
            return True
        self.start()
        return False

    def _show(self, step: str) -> None:
        self.step = step
        self._error.hide()
        while self._body_col.count():
            widget = self._body_col.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._send.hide()
        back = {"need": ("out", self.first_back), "seats": ("back", self.tr("Back")),
                "org": ("back", self.tr("Back")), "contact": ("back", self.tr("Back"))}.get(step)
        if step == "need":
            self._needs()
        elif step == "seats":
            self._seats()
        elif step == "org":
            self._orgs()
        elif step == "contact":
            self._fields()
            self._send.show()
        else:
            self._booking()
        self._links.setText(link_html(*back) if back and back[1] else "")
        self._links.setVisible(bool(back and back[1]) and self.links_shown)
        self.changed.emit()

    def _needs(self) -> None:
        names = {"training": self.tr("Train the team"), "price": self.tr("Pay by invoice or quote"),
                 "security": self.tr("Security and data use"), "volume": self.tr("More tasks for the team")}
        for need, glyph in _TEAM_NEEDS:
            button = ghost_choice(self._body, names[need], glyph)
            button.clicked.connect(lambda _checked=False, need=need: self._on_need(need))
            self._body_col.addWidget(button)

    def _seats(self) -> None:
        names = {"1": self.tr("Just me"), "2-5": self.tr("2 to 5"), "6-20": self.tr("6 to 20"),
                 "20+": self.tr("More than 20")}
        for seats in _TEAM_SEATS:
            button = ghost_choice(self._body, names[seats])
            button.clicked.connect(lambda _checked=False, seats=seats: self._on_seats(seats))
            self._body_col.addWidget(button)

    def _orgs(self) -> None:
        names = {"consulting": self.tr("Engineering firm"), "public": self.tr("Public body"),
                 "company": self.tr("Other company"), "ngo_research": self.tr("NGO or research")}
        for org, glyph in _TEAM_ORGS:
            button = ghost_choice(self._body, names[org], glyph)
            button.clicked.connect(lambda _checked=False, org=org: self._on_org(org))
            self._body_col.addWidget(button)

    def _fields(self) -> None:
        label = self.tr("Work email or website")
        caption = QLabel(label, self._body)
        caption.setWordWrap(True)
        caption.setStyleSheet(scale_qss_font_px(_NOTE_QSS))
        edit = QLineEdit(self._body)
        edit.setObjectName("team_contact")
        edit.setStyleSheet(scale_qss_font_px(INPUT_QSS))
        edit.setAccessibleName(label)
        edit.setPlaceholderText(self.tr("name@company.com or company.com"))
        edit.setMaxLength(120)
        edit.setText(self._team.get("contact") or "")
        edit.setInputMethodHints(Qt.InputMethodHint.ImhEmailCharactersOnly)
        edit.returnPressed.connect(self._on_send)
        self._body_col.addWidget(caption)
        self._body_col.addWidget(edit)

    def _field(self, key: str):
        return self._body.findChild(QLineEdit, f"team_{key}")

    def focus_widget(self) -> QWidget:
        return self._body

    def _booking(self) -> None:


        well = QWidget(self._body)
        col = QVBoxLayout(well)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_OUTER)
        photo = QLabel(well)
        photo.setPixmap(_apple(scale_px_length(_HOST_PX)))
        row.addWidget(photo, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(SPACE_TIGHT)
        for text, qss in ((self.tr("Pick a time to talk it through on video with someone from our team."), _NOTE_QSS),):
            label = QLabel(text, well)
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet(scale_qss_font_px(qss))
            words.addWidget(label)


        if self._booking_url or self._booking_due:
            book = pill_button(well, self.tr("Choose a time"))
            book.setObjectName("team_book")
            book.setEnabled(bool(self._booking_url))
            book.setToolTip(self.tr("Opens in your browser"))
            book.clicked.connect(self._on_book)
            words.addSpacing(SPACE_TIGHT)
            words.addWidget(book, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(words, 1)
        col.addLayout(row)
        self._body_col.addWidget(well)



    def _on_need(self, need: str) -> None:


        self._team["want"] = need
        if not self._counted:
            self._counted = True
            self.answered.emit()
        gen = self._gen
        self._post("need", wait=False)
        if gen == self._gen:
            self._show("seats")

    def _on_seats(self, seats: str) -> None:
        self._team["seats"] = seats
        gen = self._gen
        self._post("seats", wait=False)
        if gen == self._gen:
            self._show("org")

    def _on_org(self, org: str) -> None:



        if not self._same_account(stored_auth_header()):
            return
        self._team["org"] = org
        self._booking_due = True
        self._show("book")
        size_task, self._size_task = self._size_task, None
        try:
            pending = size_task is not None and size_task.is_active()
        except RuntimeError:
            pending = False
        if not pending:
            self._post("org")
            return
        gen = self._gen
        go = lambda *_: gen == self._gen and self._post("org")  # noqa: E731
        size_task.succeeded.connect(go)
        size_task.failed.connect(go)

    def _on_send(self) -> None:
        contact = self._field("contact")
        if contact is None or self._task is not None:
            return
        self._team["contact"] = contact.text().strip()
        if not self._team["contact"]:
            self._show_error(self.tr("Enter your work email or your organization's website."))
            contact.setFocus()
            return
        self._post("contact")

    def _post(self, step: str, wait: bool = True) -> None:



        auth = stored_auth_header()
        if not self._same_account(auth):
            return
        if not auth:
            if wait:
                self._fall_back("signed_out")
            return
        answers = {"step": step, "want": self._team.get("want")}
        if step != "need":
            answers["seats"] = self._team.get("seats")
        if step in ("org", "contact"):
            answers["org"] = self._team.get("org")
        if step == "contact":
            answers["contact"] = self._team.get("contact") or ""
        answers.update(plugin="ai-agent", locale=contact_language(), **contact_versions())
        if self._entry != "team_card":
            answers["entry"] = self._entry
        client = TerraLabClient()

        task = GenericRequestTask(self.tr("Sending your team request"),
                                  lambda: {"answer": client.post_team_request(auth, answers)})

        if not wait:
            self._size_task = task
            add_task(task)
            return
        gen = self._gen
        task.succeeded.connect(lambda result: self._answered(gen, step, result))
        task.failed.connect(lambda *_: self._answered(gen, step, None))
        self._task = task

        self._body.setEnabled(self.step == "book")
        self._send.setEnabled(False)
        self._error.hide()
        add_task(task)

    def _answered(self, gen: int, step: str, result) -> None:
        if gen != self._gen or not self._same_account(stored_auth_header()):
            return
        self._task = None
        self._body.setEnabled(True)
        self._send.setEnabled(True)
        answer = result.get("answer") if isinstance(result, dict) else None
        if not isinstance(answer, dict):
            self._fall_back("network")
            return
        code = answer.get("code") if answer.get("error") else ""
        if code == "BAD_REQUEST" and step == "contact" and answer.get("field") == "contact":
            self._show_error(self.tr("We could not find this work email or website. Check it, or use the "
                                     "address you use at work."))
            field = self._field("contact")
            if field is not None:
                field.setFocus()
                field.selectAll()
            return
        if code == "SEND_FAILED":

            self._leave_booking()
            self._show_error(self.tr("Your request did not go through. Try again."))
            return
        if code or answer.get("ok") is not True:
            self._fall_back(str(code or "other"))
            return
        if answer.get("done"):
            url = answer.get("booking_url")
            self._booking_url = url if openable_https(url) else ""
            self._booking_due = False
            book = self._body.findChild(QPushButton, "team_book")
            if self.step == "book" and book is not None and self._booking_url:
                book.setEnabled(True)
            else:
                self._show("book")
            self.sent.emit()
        elif step == "org" and answer.get("needs_contact"):
            self._booking_due = False
            self._show("contact")
        else:
            self._fall_back("other")

    def _leave_booking(self) -> None:

        if self._booking_due:
            self._booking_due = False
            self._show("org")

    def _show_error(self, text: str) -> None:
        self._error.setText(text)
        self._error.show()

    def _fall_back(self, why: str) -> None:

        self._leave_booking()
        opened = open_external_url(self._fallback_url(), parent=self.window() or self)
        self._show_error(self.tr("We opened our contact form in your browser.") if opened else
                         self.tr("Your request did not go through. Try again."))
        self.fell_back.emit(why)

    def _on_book(self) -> None:
        if not self._booking_url or not self._same_account(stored_auth_header()):
            return
        self.booked.emit()

        open_external_url(self._booking_url, parent=self.window() or self, private_query=True)


    def _on_link(self, href: str) -> None:
        if href == "out":
            self.stop()
            self.back_out.emit()
            return

        edit = self._field("contact")
        if edit is not None:
            self._team["contact"] = edit.text().strip()
        self.stop(going_back=True)
        self._show({"contact": "org", "org": "seats"}.get(self.step, "need"))
