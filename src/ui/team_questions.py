# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..api.account import GenericRequestTask, site_url, stored_auth_header
from ..api.terralab_client import TerraLabClient
from ..core.host_platform import contact_versions
from ..core.i18n import contact_language
from ..core.qt_compat import disconnect_quietly
from ..core.served_state import CONTACT_URL, get_contact_url
from .account_avatar import AccountAvatarLoader, cached_avatar_pixmap
from .external_links import open_external_url
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .settings_pages import INPUT_QSS
from .style import (
    _BTN_GHOST,
    _BTN_OFFER_PILL,
    BTN_PX,
    FONT_BODY,
    FONT_HINT,
    GLYPH,
    INK,
    INK_2,
    INK_3,
    INSET,
    LINE,
    OFFER_PILL_PX,
    RADIUS_CONTROL,
    RED,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    WEIGHT_MEDIUM,
    keyboard_ring,
)



_FORM_VALUE = re.compile(r"^[\w .()+-]{1,40}$", re.ASCII)

_TEAM_SIZES = ("1-10", "11-50", "51-250", "250+")
_TEAM_ORGS = (("consulting", "lu.building-2"), ("public", "lu.landmark"),
              ("company", "lu.briefcase-business"), ("ngo_research", "lu.heart-handshake"))
_SALES_PHOTO = "https://terra-lab.ai/images/about/team/gregoire-bruneau.webp"
_PHOTO_PX = 40
_NOTE_QSS = f"font-size: {FONT_BODY}px; color: {INK_2};"
_CAPTION_QSS = f"font-size: {FONT_HINT}px; color: {INK_3};"
_ERROR_QSS = f"font-size: {FONT_HINT}px; color: {RED};"
_CHOICE_QSS = _BTN_GHOST + f"QPushButton {{ text-align: left; padding: 0 {SPACE_CARD}px; }}"


_CHOICE_MIN_PX = 64
_WELL_QSS = (f"QWidget#quotaWell {{ background: {INSET}; border: 1px solid {LINE};"
             f" border-radius: {RADIUS_CONTROL}px; }}")
_WELL_TITLE_QSS = f"font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {INK};"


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
    button.setStyleSheet(_BTN_OFFER_PILL)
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
        self._task = None
        self._size_task = None
        self._gen = 0
        self._counted = False
        self._booking_url = ""
        self._photo_loader = None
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
        self._send = pill_button(self, self.tr("Send"))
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
        return self.tr("Request sent") if self.step == "sent" else self.tr("AI Agent for your team")

    def question(self) -> str:
        return {"sent": self.tr("We reply within one working day."),
                "size": self.tr("How many people work at your company?"),
                "org": self.tr("What kind of organization?"),
                "company": self.tr("Last step: where can we reach you?")}.get(self.step, "")

    def step_label(self) -> str:
        number = {"size": 1, "org": 2, "company": 3}.get(self.step)
        return self.tr("{n}/3").format(n=number) if number else ""



    def start(self) -> None:

        self._team, self._counted, self._booking_url = {}, False, ""
        self.stop()
        self._show("size")

    def stop(self) -> None:

        self._gen += 1
        self._task = None
        self._body.setEnabled(True)
        self._send.setEnabled(True)

    def _show(self, step: str) -> None:
        self.step = step
        self._error.hide()
        while self._body_col.count():
            widget = self._body_col.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._send.hide()
        back = {"size": ("out", self.first_back), "org": ("back", self.tr("Back")),
                "company": ("back", self.tr("Back"))}.get(step)
        if step == "size":
            self._sizes()
        elif step == "org":
            self._orgs()
        elif step == "company":
            self._fields()
            self._send.show()
        else:
            self._booking()
        self._links.setText(link_html(*back) if back and back[1] else "")
        self._links.setVisible(bool(back and back[1]) and self.links_shown)
        self.changed.emit()

    def _sizes(self) -> None:
        names = {"1-10": self.tr("1 to 10"), "11-50": self.tr("11 to 50"),
                 "51-250": self.tr("51 to 250"), "250+": self.tr("250+")}
        for size in _TEAM_SIZES:
            button = ghost_choice(self._body, names[size])
            button.clicked.connect(lambda _checked=False, size=size: self._on_size(size))
            self._body_col.addWidget(button)

    def _orgs(self) -> None:
        names = {"consulting": self.tr("Engineering firm"), "public": self.tr("Public body"),
                 "company": self.tr("Other company"), "ngo_research": self.tr("NGO or research")}
        for org, glyph in _TEAM_ORGS:
            button = ghost_choice(self._body, names[org], glyph)
            button.clicked.connect(lambda _checked=False, org=org: self._on_org(org))
            self._body_col.addWidget(button)

    def _fields(self) -> None:
        for key, label, kind in (("company", self.tr("Your company"), "company"),
                                 ("work_email", self.tr("Work email (optional)"), "email")):
            caption = QLabel(label, self._body)
            caption.setWordWrap(True)
            caption.setStyleSheet(scale_qss_font_px(_NOTE_QSS))
            edit = QLineEdit(self._body)
            edit.setObjectName(f"team_{key}")
            edit.setStyleSheet(scale_qss_font_px(INPUT_QSS))
            edit.setAccessibleName(label)
            edit.setMaxLength(120)
            edit.setText(self._team.get(key) or "")
            if kind == "email":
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
        well.setObjectName("quotaWell")
        well.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        well.setStyleSheet(_WELL_QSS)
        col = QVBoxLayout(well)
        col.setContentsMargins(SPACE_CARD, SPACE_CARD, SPACE_CARD, SPACE_CARD)
        col.setSpacing(SPACE_CARD)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_OUTER)
        photo = QLabel(well)
        side = scale_px_length(_PHOTO_PX)
        photo.setFixedSize(side, side)
        photo.hide()
        row.addWidget(photo, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(SPACE_TIGHT)
        for text, qss in ((self.tr("Free demo or team training, 20 minutes"), _WELL_TITLE_QSS),
                          (self.tr("With Grégoire Bruneau, for everyone interested at your company"), _CAPTION_QSS)):
            label = QLabel(text, well)
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet(scale_qss_font_px(qss))
            words.addWidget(label)
        row.addLayout(words, 1)
        col.addLayout(row)
        if self._booking_url:
            book = pill_button(well, self.tr("Book a time"))
            book.setToolTip(self.tr("Opens in your browser"))
            book.clicked.connect(self._on_book)
            col.addWidget(book, 0, Qt.AlignmentFlag.AlignLeft)
            hint = QLabel(self.tr("Opens in your browser"), well)
            hint.setWordWrap(True)
            hint.setStyleSheet(scale_qss_font_px(_CAPTION_QSS))
            col.addWidget(hint)
        self._body_col.addWidget(well)
        pixmap = cached_avatar_pixmap(_SALES_PHOTO, side)
        if pixmap is not None:
            photo.setPixmap(pixmap)
            photo.show()
            return
        if self._photo_loader is None:
            self._photo_loader = AccountAvatarLoader(self)
        disconnect_quietly(self._photo_loader, "loaded")

        self._photo_loader.loaded.connect(lambda pixmap: (photo.setPixmap(pixmap), photo.show()))
        self._photo_loader.fetch(_SALES_PHOTO, side)



    def _on_size(self, size: str) -> None:


        self._team["size"] = size
        if not self._counted:
            self._counted = True
            self.answered.emit()
        self._post("size", wait=False)
        self._show("org")

    def _on_org(self, org: str) -> None:


        self._team["org"] = org
        size_task, self._size_task = self._size_task, None
        try:
            pending = size_task is not None and size_task.is_active()
        except RuntimeError:
            pending = False
        if not pending:
            self._post("org")
            return
        self._body.setEnabled(False)
        gen = self._gen
        go = lambda *_: gen == self._gen and self._post("org")  # noqa: E731
        size_task.succeeded.connect(go)
        size_task.failed.connect(go)

    def _on_send(self) -> None:
        company, email = self._field("company"), self._field("work_email")
        if company is None or email is None or self._task is not None:
            return
        self._team["company"] = company.text().strip()
        self._team["work_email"] = email.text().strip()
        if not self._team["company"]:
            self._show_error(self.tr("Enter your company's name."))
            company.setFocus()
            return
        self._post("company")

    def _post(self, step: str, wait: bool = True) -> None:



        auth = stored_auth_header()
        if not auth:
            if wait:
                self._fall_back("signed_out")
            return
        answers = {"step": step, "size": self._team.get("size")}
        if step != "size":
            answers["org"] = self._team.get("org")
        if step == "company":
            answers["company"] = self._team.get("company") or ""
            if self._team.get("work_email"):
                answers["work_email"] = self._team["work_email"]
        answers.update(plugin="ai-agent", locale=contact_language(), **contact_versions())
        if self._entry != "team_card":
            answers["entry"] = self._entry
        client = TerraLabClient()

        task = GenericRequestTask(self.tr("Sending your team request"),
                                  lambda: {"answer": client.post_team_request(auth, answers)})
        from qgis.core import QgsApplication

        if not wait:
            self._size_task = task
            QgsApplication.taskManager().addTask(task)
            return
        gen = self._gen
        task.succeeded.connect(lambda result: self._answered(gen, step, result))
        task.failed.connect(lambda *_: self._answered(gen, step, None))
        self._task = task
        self._body.setEnabled(False)
        self._send.setEnabled(False)
        self._error.hide()
        QgsApplication.taskManager().addTask(task)

    def _answered(self, gen: int, step: str, result) -> None:
        if gen != self._gen:
            return
        self._task = None
        self._body.setEnabled(True)
        self._send.setEnabled(True)
        answer = result.get("answer") if isinstance(result, dict) else None
        if not isinstance(answer, dict):
            self._fall_back("network")
            return
        code = answer.get("code") if answer.get("error") else ""
        if code == "BAD_REQUEST" and step == "company" and answer.get("field") in ("company", "work_email"):
            self._show_error(self.tr("Enter your company's name.") if answer["field"] == "company"
                             else self.tr("This email address is not valid."))
            return
        if code == "SEND_FAILED":

            self._show_error(self.tr("Your request did not go through. Try again."))
            return
        if code or answer.get("ok") is not True:
            self._fall_back(str(code or "other"))
            return
        if answer.get("done"):
            url = answer.get("booking_url")
            self._booking_url = url if isinstance(url, str) and url.startswith("https://") else ""
            self._show("sent")
            self.sent.emit()
        elif step == "org" and answer.get("needs_company"):
            self._show("company")
        else:
            self._fall_back("other")

    def _show_error(self, text: str) -> None:
        self._error.setText(text)
        self._error.show()

    def _fall_back(self, why: str) -> None:

        self._show_error(self.tr("We opened our contact form in your browser."))
        open_external_url(self._fallback_url(), parent=self.window() or self)
        self.fell_back.emit(why)

    def _on_book(self) -> None:
        self.booked.emit()
        open_external_url(self._booking_url, parent=self.window() or self)

    def go_back(self) -> None:

        self._on_link("out" if self.step == "size" else "back")

    def _on_link(self, href: str) -> None:
        if href == "out":
            self.stop()
            self.back_out.emit()
            return

        for key in ("company", "work_email"):
            edit = self._field(key)
            if edit is not None:
                self._team[key] = edit.text().strip()
        self.stop()
        self._show({"company": "org"}.get(self.step, "size"))
