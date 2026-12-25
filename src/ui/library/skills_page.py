# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import os

from qgis.PyQt.QtCore import QCoreApplication, QPoint, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QKeySequence, QTransform
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core import skills
from ...core.output_paths import safe_file_name, standard_folder
from ...core.qt_compat import file_dialog_options
from ...core.telemetry import track_setting
from .. import tokens
from ..confirm_dialog import ask_confirm
from ..font_scale import scale_px_length, scale_qss_font_px
from ..icons import pixmap_for
from ..mention_search import skill_rows
from ..settings_pages import INPUT_QSS, TEXTAREA_QSS, SettingGroup, Switch
from ..settings_tools import _MARK_PX, ToolsPage, _label
from ..shared import PanelMenu, icon_after_words, popup_menu
from ..style import (
    _MENU_QSS,
    DARK_UI,
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    HIT_PX,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
    WEIGHT_MEDIUM,
)
from ..widgets import IconButton, placeholder_ink, reading_alignment, start_at_reading_edge
from . import common as C
from .parts import LibraryPage, PageHeader, primary_button, search_pill
from .parts import label as words_label
from .pressable import Pressable, labels_through

T = tokens.DARK if DARK_UI else tokens.LIGHT
_INK, _INK2, _INK3, _LINE = T["text_primary"], T["text_secondary"], T["text_tertiary"], T["border_default"]
_GLYPH_PX = 14

_BODY_LINES_PX = 120
_LABEL_COLUMN_PX = 96
_STACK_BELOW_PX = 320


def _tr(text: str) -> str:
    return QCoreApplication.translate("SkillsSettingsPage", text)


def _icon(widget: QWidget, glyph: str, ink: str = "") -> QIcon:
    return QIcon(pixmap_for(widget, glyph, _GLYPH_PX, QColor(ink or _INK)))


class _Fields(QWidget):



    def __init__(self, parent: QWidget, rows):
        super().__init__(parent)
        self._rows = []
        for title, field in rows:
            field.setParent(self)
            field.setStyleSheet(INPUT_QSS)
            field.setAccessibleName(title)
            placeholder_ink(field)
            self._rows.append((_label(title, f"font-size: {FONT_BODY}px; color: {_INK2};", self), field))
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(SPACE_OUTER, SPACE_OUTER, SPACE_OUTER, SPACE_OUTER)
        self._grid.setHorizontalSpacing(SPACE_OUTER)
        self._grid.setColumnStretch(1, 1)
        self._stacked: bool | None = None
        self._place(False)

    def _place(self, stacked: bool) -> None:
        if stacked == self._stacked:
            return
        self._stacked = stacked
        for index, (label, field) in enumerate(self._rows):
            self._grid.removeWidget(label)
            self._grid.removeWidget(field)
            if stacked:
                self._grid.addWidget(label, 3 * index, 0, 1, 2)
                self._grid.addWidget(field, 3 * index + 1, 0, 1, 2)
            else:
                self._grid.addWidget(label, index, 0)
                self._grid.addWidget(field, index, 1)
            if index:

                self._grid.setRowMinimumHeight(3 * index - 1, SPACE_CARD if stacked else 0)
        self._grid.setVerticalSpacing(SPACE_TIGHT if stacked else SPACE_CARD)
        self._grid.setColumnMinimumWidth(0, 0 if stacked else scale_px_length(_LABEL_COLUMN_PX))

    def resizeEvent(self, event):  # noqa: N802
        self._place(event.size().width() < scale_px_length(_STACK_BELOW_PX))
        super().resizeEvent(event)


class SkillsPage(LibraryPage):



    chat_requested = pyqtSignal()

    use_requested = pyqtSignal(dict)

    def __init__(self, parent=None, store=None):
        super().__init__(parent)
        self._store = store or skills
        self._open: dict | None = None
        self._stored: dict | None = None
        self._source = "written"
        self._fields: tuple = ()
        self._note = ""
        self._extra: list = []
        self._crumbs.hide()
        self._search = search_pill(self, "skillsSearch", _tr("Search skills"))
        self._search.textChanged.connect(lambda _t: self.paint())
        self._add = primary_button(self, _tr("Add"))
        self._add.setObjectName("skillsAdd")
        self._add.setIcon(_icon(self._add, "lu.chevron-down", T["on_accent"]))
        self._add.clicked.connect(lambda _c=False: self._add_menu(self._add))
        icon_after_words(self._add)
        self._header = PageHeader(self, _tr("Skills"), _tr("Your ways of working, which the AI agent follows."),
                                  self._search, self._add)
        self._top.addWidget(self._header)
        self._page.setSpacing(C.px(4))
        self._page.addStretch(1)
        self.paint()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_column(False)

    def search_field(self):

        return self._search if self._open is None else None

    def clear_search(self) -> bool:

        had = bool(self._search.text())
        self._search.clear()
        return had

    def editing(self) -> bool:
        return self._open is not None

    def may_close(self) -> bool:

        return not self._typed() or ask_confirm(
            self, title=_tr("Leave without saving?"), note=_tr("You lose your changes to this skill."),
            confirm_text=_tr("Leave"), glyph="trash", object_name="leaveSkillConfirm", danger=True)

    def refresh(self) -> None:

        draft = self._store.take_draft()
        if draft is not None:
            self._open, self._stored, self._source = draft, None, "chat"
        if draft is not None or self._open is None:
            self.paint()

    def paint(self) -> None:
        self._clear()
        editing = self._open is not None
        self._header.setVisible(not editing)
        if editing:
            self._paint_editor(self._open)
        else:
            self._paint_home()



    def _hits(self, rows: list, *keys) -> list:
        from ..mention_search import fold

        words = fold(self._search.text()).split()
        return [r for r in rows if all(w in fold(" ".join(str(r.get(k) or "") for k in keys)) for w in words)]

    def _paint_home(self) -> None:
        if self._note:
            self._put(self._line(self._note, T["danger"]))
        searching = bool(self._search.text().strip())
        own = self._store.mine()
        mine = self._hits(own, "name", "when")
        self._search.setVisible(bool(own))
        if mine or not searching:
            self._title(_tr("Your skills"))
        self._many = self._line(_tr("The AI agent reads {count} skills at a time: the first {count} that are on.")
                                .format(count=skills.SENT_MAX), _INK2)
        self._put(self._many)
        self._say_many(own)
        for skill in mine:
            self._put(self._mine_row(skill))
        if mine and not searching:
            self._put(self._line(_tr("Type / in an empty message to use one."), _INK2))
        if not mine and not searching:
            self._put(self._line(_tr("No skill yet. Write how you do a task once: the AI agent follows it."), _INK2))
        if searching and not mine:
            self._put(self._line(_tr("No skill matches this search."), _INK2))

    def _say_many(self, own: list) -> None:
        self._many.setVisible(sum(1 for skill in own if skill["enabled"]) > skills.SENT_MAX
                              and not self._search.text().strip())

    def _line(self, text: str, ink: str) -> QLabel:
        words = words_label(self._body, text, C.BODY_PX, ink, wrap=True)
        words.setContentsMargins(C.px(C.EDGE), SPACE_TIGHT, SPACE_CARD, SPACE_TIGHT)
        return words

    def _row(self, tile: QWidget, name: str, line_text: str) -> tuple:
        row = Pressable(self._body, radius=RADIUS_CONTROL)
        row.setAccessibleName(name)
        row.setAccessibleDescription(line_text)
        line = QHBoxLayout(row)
        line.setContentsMargins(SPACE_CARD, SPACE_CARD, SPACE_TIGHT, SPACE_CARD)
        line.setSpacing(SPACE_OUTER)
        tile.setParent(row)
        line.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(SPACE_TIGHT // 2)
        title = _label(name, self._title_qss(True), row)
        words.addWidget(title)
        if line_text:
            words.addWidget(_label(line_text, f"font-size: {FONT_HINT}px; color: {_INK2};", row))
        line.addLayout(words, 1)
        labels_through(row)
        return row, line, title

    @staticmethod
    def _title_qss(on: bool) -> str:
        return f"font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {_INK if on else _INK2};"

    def _own_tile(self) -> QLabel:
        tile = QLabel(self._body)
        tile.setFixedSize(_MARK_PX, _MARK_PX)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(pixmap_for(tile, "lu.scroll-text", _MARK_PX // 2, QColor(_INK2)))
        tile.setStyleSheet(f"QLabel {{ background: {T['surface_raised']}; border: 1px solid {_LINE};"
                           f" border-radius: {RADIUS_CONTROL}px; }}")
        return tile

    def _switch(self, parent: QWidget, skill: dict, done) -> Switch:

        switch = Switch(parent, skill["enabled"])
        switch.setAccessibleName(_tr("Use this skill"))
        switch.setAccessibleDescription(skill["name"])
        switch.setToolTip(_tr("Use this skill"))

        def flipped(on: bool) -> None:
            if self._store.save({**skill, "enabled": bool(on)}) is None:
                switch.blockSignals(True)
                switch.setChecked(not on)
                switch.blockSignals(False)
                self._say(self._unsaved())
                return
            skill["enabled"] = bool(on)
            done(bool(on))

        switch.toggled.connect(flipped)
        return switch

    def _mine_row(self, skill: dict) -> Pressable:
        row, line, title = self._row(self._own_tile(), skill["name"], skill["when"] or skill["body"].split("\n")[0])

        def ink(on: bool) -> None:
            title.setStyleSheet(self._title_qss(on) + " background: transparent;")

        def flipped(on: bool) -> None:
            ink(on)
            self._say_many(self._store.mine())

        ink(skill["enabled"])
        line.addWidget(self._switch(row, skill, flipped), 0, Qt.AlignmentFlag.AlignVCenter)
        more = IconButton(row, "more", 18, _tr("More"))
        more.setAccessibleName(_tr("More about {name}").format(name=skill["name"]))
        more.clicked.connect(lambda _c=False, s=skill: self._row_menu(more, s))
        line.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        row.clicked.connect(lambda _c=False, s=skill: self._edit(s))
        return row



    def _menu(self, anchor: QWidget, entries: list) -> QMenu:

        menu = PanelMenu(anchor)
        menu.setStyleSheet(scale_qss_font_px(_MENU_QSS))
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            text, name, glyph, slot = entry
            action = menu.addAction(text)
            action.setObjectName(name)
            action.setIcon(_icon(menu, glyph))
            action.triggered.connect(lambda _c=False, run=slot: run())
        popup_menu(menu, anchor.mapToGlobal(QPoint(0, anchor.height() + SPACE_TIGHT)))
        return menu

    def _add_menu(self, anchor: QWidget) -> QMenu:
        return self._menu(anchor, [
            (_tr("Write a skill"), "skillsWrite", "lu.pencil", lambda: self._edit(None)),
            (_tr("Create with the AI agent"), "skillsChat", "lu.message-circle", self.chat_requested.emit),
            (_tr("Import a file…"), "skillsImport", "lu.arrow-up-from-line", self._import)])

    def _row_menu(self, anchor: QWidget, skill: dict) -> QMenu:
        chip = skill_rows([{**skill, "enabled": True}])[0]
        return self._menu(anchor, [(_tr("Use in chat"), "skillUse", "lu.message-circle",
                                    lambda: self.use_requested.emit(chip)),
                                   None,
                                   (_tr("Edit"), "skillEdit", "lu.pencil", lambda: self._edit(skill)),
                                   (_tr("Export…"), "skillExport", "lu.download", lambda: self._export(skill)),
                                   None,
                                   (_tr("Delete"), "skillDelete", "lu.trash-2", lambda: self._delete(skill))])



    def _edit(self, skill: dict | None, source: str = "written") -> None:
        self._note = ""
        self._open = dict(skill) if skill else {"id": "", "name": "", "when": "", "body": "", "enabled": True}
        self._stored = dict(skill) if skill and skill.get("id") else None
        self._source = "edit" if self._stored else source
        self.paint()

    def _close(self) -> None:
        self._open = self._stored = None
        self._fields = ()
        self.paint()

    def leave(self) -> None:

        if self.may_close():
            self._close()

    def _typed(self) -> bool:
        if not self._fields or self._open is None:
            return False
        name, when, body = self._fields
        return (name.text(), when.text(), body.toPlainText()) != (
            self._open["name"], self._open["when"], self._open["body"])

    @staticmethod
    def _unsaved() -> str:
        return _tr("QGIS could not save the skill in its profile folder.")

    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, _tr("Import a skill"), standard_folder("documents"),
                                                    _tr("Skill files (*.md *.txt)"), **file_dialog_options())
        if not path:
            return
        skill, why = skills.read_import(path)
        if skill is None:
            self._note = {"large": _tr("This file is too large to be a skill."),
                          "empty": _tr("This file holds no instructions.")}.get(
                              why, _tr("QGIS could not read this file."))
            self.paint()
            return
        self._edit(skill, "import")

    def _export(self, skill: dict) -> None:
        name = safe_file_name(skill["name"] + ".md", "SKILL.md")
        path, _filter = QFileDialog.getSaveFileName(self, _tr("Export the skill"),
                                                    os.path.join(standard_folder("documents"), name),
                                                    _tr("Skill files (*.md)"), **file_dialog_options())
        if path and not skills.export(skill, path):
            self._say(_tr("QGIS could not write the file. Choose another folder."))

    def _delete(self, skill: dict) -> None:
        if ask_confirm(self, title=_tr("Delete this skill?"), note=skill["name"], confirm_text=_tr("Delete"),
                       glyph="trash", object_name="deleteSkillConfirm", danger=True):
            if self._store.delete(skill["id"]):
                self._close()
            else:
                self._say(_tr("QGIS could not delete the skill. Close the programs that have its file open."))

    def _say(self, text: str) -> None:

        self._note = text
        if self._open is None:
            self.paint()
        else:
            self._trouble.setText(text)
            self._trouble.setVisible(bool(text))



    def _paint_editor(self, skill: dict) -> None:
        bar = QWidget(self._body)
        top = QHBoxLayout(bar)
        top.setContentsMargins(0, 0, 0, C.px(C.SPACE_1))
        top.setSpacing(SPACE_CARD)
        top.addWidget(self._crumb(bar), 0, Qt.AlignmentFlag.AlignLeft)
        top.addStretch(1)
        stored = self._stored
        if stored is not None:
            top.addWidget(self._switch(bar, stored, self._switched), 0, Qt.AlignmentFlag.AlignVCenter)
            more = IconButton(bar, "more", 18, _tr("More"))
            more.clicked.connect(lambda _c=False: self._menu(more, [
                (_tr("Export…"), "skillExport", "lu.download", lambda: self._export(stored)),
                None,
                (_tr("Delete"), "skillDelete", "lu.trash-2", lambda: self._delete(stored))]))
            top.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        save = primary_button(bar, _tr("Save"))
        save.clicked.connect(lambda _c=False: self._save())
        save.setObjectName("skillSave")
        save.setShortcut(QKeySequence("Ctrl+S"))
        save.setToolTip(QKeySequence("Ctrl+S").toString(QKeySequence.SequenceFormat.NativeText))
        top.addWidget(save, 0, Qt.AlignmentFlag.AlignVCenter)
        self._put(bar)

        name = QLineEdit(self._body)
        name.setObjectName("skillName")
        name.setMaxLength(skills.NAME_CHARS)
        name.setPlaceholderText(_tr("Commune report, our template"))
        name.setText(skill["name"])
        name.setCursorPosition(0)
        when = QLineEdit(self._body)
        when.setObjectName("skillWhen")
        when.setMaxLength(skills.WHEN_CHARS)
        when.setPlaceholderText(_tr("When I ask for a commune report"))
        when.setText(skill["when"])
        when.setCursorPosition(0)
        fields = _Fields(self._body, ((_tr("Name"), name), (_tr("When to use"), when)))
        card = SettingGroup(self._body)
        card.setProperty("shellOwn", True)
        ToolsPage._card_look(card)
        fields.setParent(card)
        card.layout().addWidget(fields)
        rule = QFrame(card)
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {_LINE}; border: none;")
        inset = QHBoxLayout()
        inset.setContentsMargins(SPACE_OUTER, 0, SPACE_OUTER, 0)
        inset.addWidget(rule)
        card.layout().addLayout(inset)
        text = QVBoxLayout()
        text.setContentsMargins(SPACE_OUTER, SPACE_OUTER, SPACE_OUTER, SPACE_CARD)
        text.setSpacing(SPACE_CARD)
        text.addWidget(_label(_tr("Instructions"), f"font-size: {FONT_BODY}px; color: {_INK2};", card))
        card.layout().addLayout(text, 1)

        body = QPlainTextEdit(card)
        body.setObjectName("skillBody")
        body.setAccessibleName(_tr("Instructions"))
        body.setPlaceholderText(_tr("Write the instructions…"))
        body.setPlainText(skill["body"])
        body.setMinimumHeight(scale_px_length(_BODY_LINES_PX))
        body.setTabChangesFocus(True)
        body.setFrameShape(QFrame.Shape.NoFrame)
        body.setStyleSheet(TEXTAREA_QSS)

        body.document().setDocumentMargin(0)
        placeholder_ink(body)
        start_at_reading_edge(body)
        text.addWidget(body, 1)
        count = QLabel(card)
        count.setObjectName("skillCount")
        count.setAlignment(reading_alignment(Qt.AlignmentFlag.AlignRight))
        text.addWidget(count)
        self._put(card)

        self._page.setStretchFactor(card, 100)
        self._trouble = self._line(self._note, T["danger"])
        self._put(self._trouble)
        self._trouble.setVisible(bool(self._note))
        self._fields = (name, when, body)

        def sync() -> None:
            text = body.toPlainText().strip()
            over = len(text) > skills.BODY_CHARS
            count.setText(f"{len(text)} / {skills.BODY_CHARS}")
            count.setStyleSheet(scale_qss_font_px(
                f"QLabel#skillCount {{ font-size: {FONT_HINT}px; color: {T['danger'] if over else _INK3};"
                " background: transparent; }"))
            save.setEnabled(bool(name.text().strip() and text) and not over)

        name.textChanged.connect(lambda _t: sync())
        body.textChanged.connect(sync)
        sync()
        (body if skill["name"] else name).setFocus(Qt.FocusReason.OtherFocusReason)

    def _crumb(self, parent: QWidget) -> Pressable:
        crumb = Pressable(parent, radius=RADIUS_CONTROL)
        crumb.setMinimumHeight(scale_px_length(HIT_PX))
        crumb.setAccessibleName(_tr("Back to Skills"))
        line = QHBoxLayout(crumb)
        line.setContentsMargins(SPACE_TIGHT, SPACE_TIGHT // 2, SPACE_CARD, SPACE_TIGHT // 2)
        line.setSpacing(SPACE_TIGHT)
        arrow = QLabel(crumb)
        arrow.setPixmap(pixmap_for(arrow, "lu.chevron-right", _GLYPH_PX, QColor(_INK2))
                        .transformed(QTransform().rotate(180)))
        arrow.setStyleSheet("background: transparent;")
        line.addWidget(arrow)
        line.addWidget(_label(_tr("Skills"), f"font-size: {FONT_BODY}px; color: {_INK2};", crumb))
        labels_through(crumb)
        crumb.clicked.connect(lambda _c=False: self.leave())
        return crumb

    def _switched(self, on: bool) -> None:

        self._open["enabled"] = on
        self._say("")

    def _save(self) -> None:
        name, when, body = self._fields
        free = self._store.free_name(name.text(), self._open["id"])
        if self._store.save({**self._open, "name": free, "when": when.text(), "body": body.toPlainText()}) is None:
            self._say(self._unsaved())
            return

        track_setting("skill_saved", self._source)
        self._note = ""
        self._close()



    def _title(self, text: str) -> None:
        title = words_label(self._body, text, C.SECTION_PX, C.T.text, C.MEDIUM, wrap=True)
        title.setContentsMargins(C.px(C.EDGE), C.px(C.SPACE_2), 0, C.px(C.SPACE_1))
        self._put(title)

    def _put(self, widget: QWidget) -> None:
        self._page.insertWidget(self._page.count() - 1, widget)
        self._extra.append(widget)

    def _clear(self) -> None:
        self._fields = ()
        for widget in self._extra:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._extra = []
