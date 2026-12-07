# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core import notify_sound, telemetry
from ..core.i18n import UI_LANGUAGES
from ..core.profile import (
    PROFILE_LINE_MAX_CHARS,
    PROFILE_MAX_CHARS,
    clear_memory_notes,
    load_memory_notes,
    normalize_reply_style,
    remove_memory_note,
)
from .confirm_dialog import ask_confirm
from .font_scale import apply_font_scale_to_tree, scale_px_length, scale_qss_font_px
from .select_menu import SelectBox
from .settings_pages import (
    DANGER_GHOST_BTN_QSS,
    GHOST_BTN_QSS,
    ROW_NOTE_QSS,
    SCROLL_QSS,
    NoteRow,
    Page,
    Segmented,
    SettingGroup,
    SettingRow,
    Switch,
    combo_qss,
)
from .shared import exec_dialog
from .style import (
    BTN_SMALL_PX,
    DIALOG_PADDING,
    FONT_HEADING,
    PANEL_TEXT,
    SPACE_CARD,
    SPACE_TIGHT,
    SURFACE,
    WEIGHT_TITLE,
    keyboard_ring,
    with_platform_font,
)
from .widgets import IconButton


_COUNT_SHOWN_FROM = PROFILE_MAX_CHARS - 200


class PersonalisationPageMixin:


    def _build_answers(self, page: Page) -> dict:




        group = SettingGroup(page)
        rows = []

        self._language_combo = SelectBox(group)
        self._language_combo.setStyleSheet(combo_qss(self))
        self._language_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self._language_combo.addItem(self.tr("Same as QGIS"), "")
        for code, native in UI_LANGUAGES:
            self._language_combo.addItem(native, code)
        self._language_combo.setMinimumWidth(scale_px_length(180))
        self._language_combo.currentIndexChanged.connect(self._on_language_changed)

        language = SettingRow(self.tr("Language"), self.tr("Applies after restarting QGIS."),
                              self._language_combo, group)
        language.setProperty("keepNote", True)
        rows.append(("language", language))

        self._style_segments = Segmented(
            [("concise", self.tr("Concise")), ("balanced", self.tr("Balanced")),
             ("detailed", self.tr("Detailed"))], self._store.reply_style, group)
        self._style_segments.changed.connect(self._on_style_changed)
        rows.append(("style", SettingRow(self.tr("Response style"), "", self._style_segments, group)))

        group.hide()
        return dict(rows)

    def _sync_language_combo(self) -> None:
        index = max(0, self._language_combo.findData(self._store.ui_language))
        self._language_combo.blockSignals(True)
        self._language_combo.setCurrentIndex(index)
        self._language_combo.blockSignals(False)

    def _on_language_changed(self, index: int) -> None:
        code = str(self._language_combo.itemData(index) or "")
        if code == self._store.ui_language:
            return
        self._store.ui_language = code
        telemetry.track_setting("ui_language", code)
        self._show_saved()

    def _on_style_changed(self, value: str) -> None:
        value = normalize_reply_style(value)
        if value == self._store.reply_style:
            return
        self._store.reply_style = value
        telemetry.track_setting("reply_style", value)
        self._show_saved()
        self._emit_profile()

    def _sound_names(self) -> dict:
        return {"chime": self.tr("Chime"), "marimba": self.tr("Marimba"),
                "bell": self.tr("Bell"), "train": self.tr("Little train")}

    def _sound_picker(self, host: QWidget, key: str) -> QWidget:

        names = self._sound_names()
        picker = QWidget(host)
        line = QHBoxLayout(picker)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_TIGHT)
        combo = SelectBox(picker)
        combo.setStyleSheet(combo_qss(self))
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        for sound in notify_sound.SOUNDS:
            combo.addItem(names.get(sound, sound), sound)
        combo.setCurrentIndex(max(0, combo.findData(getattr(self._store, key))))
        combo.setMinimumWidth(scale_px_length(130))
        combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self._on_sound_picked(k, c))
        line.addWidget(combo)
        play = IconButton(picker, "lu.play", 14, self.tr("Play"))
        play.setFixedSize(scale_px_length(BTN_SMALL_PX), scale_px_length(BTN_SMALL_PX))
        play.clicked.connect(lambda _=False, c=combo: self._preview_sound(str(c.currentData())))
        line.addWidget(play)
        self._sound_rows.append(picker)
        return picker

    def _preview_sound(self, sound: str) -> None:
        notify_sound.play(sound, force=True)

    def _on_sound_picked(self, key: str, combo: QComboBox) -> None:
        sound = str(combo.currentData())
        setattr(self._store, key, sound)
        telemetry.track_setting(key, sound)
        self._preview_sound(sound)
        self._sync_sounds_summary()
        self._show_saved()

    def _on_suggest_switch(self, on: bool) -> None:
        self._store.suggestions_enabled = bool(on)
        telemetry.track_setting("suggestions_enabled", bool(on))
        self._show_saved()

    def _on_notify_mode_changed(self, value: str) -> None:
        if value == self._store.notify_mode:
            return
        self._store.notify_mode = value
        telemetry.track_setting("notify_mode", value)
        self._sync_notify_rows()
        self._show_saved()

    def _sync_notify_rows(self) -> None:
        on = self._store.notify_mode == "sound"
        for widget in self._sound_rows:
            widget.setEnabled(on)

    def _on_name_changed(self) -> None:
        value = " ".join(self._name_edit.text().split())[:PROFILE_LINE_MAX_CHARS]
        if self._name_edit.text() != value:
            self._name_edit.setText(value)
        if value == self._store.profile_name:
            return
        self._store.profile_name = value
        self._show_saved()
        self._emit_profile()

    def _on_role_changed(self) -> None:
        value = " ".join(self._role_edit.text().split())[:PROFILE_LINE_MAX_CHARS]
        if self._role_edit.text() != value:
            self._role_edit.setText(value)
        if value == self._store.profile_role:
            return
        self._store.profile_role = value
        self._show_saved()
        self._emit_profile()

    def _update_count(self, edit: QPlainTextEdit, count: QLabel) -> None:
        used = len(edit.toPlainText())
        count.setText(self.tr("{count} / {limit}").format(count=used, limit=PROFILE_MAX_CHARS))
        count.setVisible(used >= _COUNT_SHOWN_FROM)

    def _on_profile_text_changed(self, edit: QPlainTextEdit, count: QLabel, key: str) -> None:
        text = edit.toPlainText()
        if len(text) > PROFILE_MAX_CHARS:
            edit.blockSignals(True)
            edit.setPlainText(text[:PROFILE_MAX_CHARS])
            cursor = edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            edit.setTextCursor(cursor)
            edit.blockSignals(False)
        self._update_count(edit, count)
        self._save_later(key, lambda: self._save_profile_text(edit, key))

    def _save_profile_text(self, edit: QPlainTextEdit, key: str) -> None:
        try:
            text = edit.toPlainText()[:PROFILE_MAX_CHARS]
        except RuntimeError:
            return
        if key == "about":
            if text == self._store.profile_about:
                return
            self._store.profile_about = text
        else:
            if text == self._store.profile_instructions:
                return
            self._store.profile_instructions = text
        self._show_saved()
        self._emit_profile()

    def _add_memory(self, page: Page) -> None:

        group = SettingGroup(page)
        self._memory_switch = Switch(group, self._store.memory_enabled)
        self._memory_switch.toggled.connect(self._on_memory_toggled)
        group.add_row(SettingRow(self.tr("Memory"), "", self._memory_switch, group))
        manage = QPushButton(self.tr("Manage"), group)
        manage.setObjectName("memoryManage")
        manage.setStyleSheet(GHOST_BTN_QSS)
        manage.setCursor(Qt.CursorShape.PointingHandCursor)
        manage.setAutoDefault(False)
        manage.clicked.connect(self.open_memory_notes)
        self._notes_row = SettingRow(self.tr("Saved notes"), "", manage, group)
        self._notes_row.setProperty("keepNote", True)
        group.add_row(self._notes_row)
        page.add(group)
        self._sync_notes_count()

    def _sync_notes_count(self) -> None:
        count = len(load_memory_notes(self._store))
        self._notes_row.set_note(self.tr("{n} notes").format(n=count) if count != 1 else self.tr("1 note"))

    def open_memory_notes(self) -> None:

        from ..core.qt_compat import qt_deleted

        sheet = _NotesSheet(self)
        try:
            exec_dialog(sheet)
        finally:
            if not qt_deleted(sheet):
                sheet.deleteLater()
        if not qt_deleted(self):
            self._sync_notes_count()

    def _on_remove_note(self, text: str) -> bool:
        if not remove_memory_note(self._store, text):
            return False
        telemetry.track_setting("memory_note", "deleted")
        self._show_saved()
        self._emit_profile()
        return True

    def _on_clear_notes(self, parent: QWidget) -> bool:

        count = len(load_memory_notes(self._store))
        if not count:
            return False
        note = (self.tr("Delete this note? It will not be added back.") if count == 1
                else self.tr("Delete all {n} notes? They will not be added back.").format(n=count))
        if not ask_confirm(
                parent, title=self.tr("Delete all notes?"), note=note,
                confirm_text=self.tr("Delete all"), glyph="trash",
                object_name="clearNotesConfirm", danger=True):
            return False
        clear_memory_notes(self._store)
        telemetry.track_setting("memory_note", "cleared")
        self._show_saved()
        self._emit_profile()
        return True

    def _on_memory_toggled(self, on: bool) -> None:
        self._store.memory_enabled = bool(on)
        telemetry.track_setting("memory_enabled", bool(on))
        self._show_saved()
        self._emit_profile()


class _NotesSheet(QDialog):


    def __init__(self, owner):
        super().__init__(owner)
        with_platform_font(self)
        self._owner = owner
        self.setWindowTitle(self.tr("Saved notes"))
        self.setObjectName("memoryNotes")
        self.setStyleSheet(f"QDialog#memoryNotes {{ background: {SURFACE}; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING)
        col.setSpacing(SPACE_CARD)
        title = QLabel(self.tr("Saved notes"), self)
        title.setStyleSheet(scale_qss_font_px(
            f"font-size: {FONT_HEADING}px; font-weight: {WEIGHT_TITLE}; color: {PANEL_TEXT};"
            " background: transparent;"))
        col.addWidget(title)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(SCROLL_QSS)
        self._list = QWidget(scroll)
        QVBoxLayout(self._list).setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._list)
        col.addWidget(scroll, 1)
        foot = QHBoxLayout()
        self._clear = QPushButton(self.tr("Delete all"), self)
        self._clear.setObjectName("memoryClearNotes")
        self._clear.setStyleSheet(DANGER_GHOST_BTN_QSS)
        keyboard_ring(self._clear)
        self._clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear.setAutoDefault(False)
        self._clear.clicked.connect(self._clear_all)
        foot.addWidget(self._clear)
        foot.addStretch(1)
        done = QPushButton(self.tr("Done"), self)
        done.setStyleSheet(GHOST_BTN_QSS)
        keyboard_ring(done)
        done.setCursor(Qt.CursorShape.PointingHandCursor)
        done.clicked.connect(self.accept)
        foot.addWidget(done)
        col.addLayout(foot)
        self._fill()
        screen = owner.screen().availableGeometry() if owner.screen() else None
        width, height = scale_px_length(520), scale_px_length(440)
        if screen is not None:
            width, height = min(width, screen.width() - 40), min(height, screen.height() - 80)
        self.resize(width, height)
        apply_font_scale_to_tree(self)

    def _fill(self) -> None:
        column = self._list.layout()
        while column.count():
            item = column.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        notes = load_memory_notes(self._owner._store)
        self._clear.setVisible(bool(notes))
        if not notes:
            empty = QLabel(self.tr("No notes yet."), self._list)
            empty.setStyleSheet(ROW_NOTE_QSS)
            column.addWidget(empty)
        else:
            group = SettingGroup(self._list)
            for note in reversed(notes):
                row = NoteRow(note["text"], group, note["id"])
                row.removed.connect(self._remove)
                group.add_row(row)
            column.addWidget(group)
            apply_font_scale_to_tree(group)
        column.addStretch(1)

    def _remove(self, note_id: str) -> None:
        if self._owner._on_remove_note(note_id):
            self._fill()

    def _clear_all(self) -> None:
        if self._owner._on_clear_notes(self):
            self._fill()

    def keyPressEvent(self, event):  # noqa: N802

        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            event.accept()
            return
        super().keyPressEvent(event)
