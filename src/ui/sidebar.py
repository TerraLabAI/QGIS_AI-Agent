# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




















from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QRect, Qt, QVariantAnimation, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import drafts
from ..core.settings import account_tag
from .card_base import reduced_motion
from .cards_click import PressSurface
from .confirm_dialog import ask_confirm
from .font_scale import scale_px_length, scale_qss_font_px
from .history_popup import group_threads
from .icons import icon_for, pixmap_for
from .shared import CHAT_PANEL_OBJECT, released_on
from .style import (
    _BTN_ICON,
    ACCENT_INK,
    BTN_PX,
    EASE_ENTER,
    FONT_BASE,
    FONT_MICRO,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    LINE,
    LINE_STRONG,
    MOTION_HOVER_MS,
    MOTION_MOVE_MS,
    PAGE,
    RADIUS_CHIP,
    RADIUS_CONTROL,
    RED,
    SPACE_TIGHT,
    WEIGHT_MEDIUM,
    accent_color,
    keyboard_ring,
    qcolor,
    repolish,
)
from .widgets import ElidedLabel, IconButton, paint_keyboard_ring, plain_tip

EXPANDED_WIDTH = 240
COLLAPSED_WIDTH = 36


WIDE_PANEL_PX = 640
ROW_PX = 32


MAX_RECENT_ROWS = 24
_TOP_PX = 40
_GLYPH = 18
_GLYPH_SLOT = 20
_PAD = 8
_GAP = 8
_BIN_PX = 26
_SLIDE_MS = MOTION_MOVE_MS


_COPY_HIDE_PX = 120

_QSS = scale_qss_font_px(
    f"QWidget#sidebar {{ background: {PAGE}; border-right: 1px solid {LINE}; }}"
    f"QLabel#sidebarWorkspace {{ font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {INK};"
    " background: transparent; border: none; }"
    f"QLabel#sidebarNav {{ font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {INK_2};"
    " background: transparent; border: none; }"
    f"QLabel#sidebarRecent {{ font-size: {FONT_BASE}px; color: {INK_2};"
    " background: transparent; border: none; }"
    f'QLabel#sidebarRecent[on="true"] {{ color: {INK}; }}'
    f"QLabel#sidebarUpgrade {{ font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; color: {ACCENT_INK};"
    " background: transparent; border: none; }"
    f"QLabel#sidebarMicro {{ font-size: {FONT_MICRO}px; font-weight: {WEIGHT_MEDIUM}; color: {INK_3};"
    " padding: 8px 8px 4px 8px; background: transparent; border: none; }"
    f"QLabel#sidebarDraft {{ font-size: {FONT_MICRO}px; font-weight: {WEIGHT_MEDIUM}; color: {INK_3};"
    " padding: 0; background: transparent; border: none; }"
    f"QFrame#sidebarGlide {{ background: {HOVER_ON}; border: none;"
    f" border-radius: {RADIUS_CONTROL}px; }}"
    f"QFrame#sidebarRule {{ background: {LINE}; border: none; max-height: 1px; min-height: 1px; }}"
    "QScrollArea#sidebarScroll { background: transparent; border: none; }"
    "QScrollArea#sidebarScroll > QWidget > QWidget { background: transparent; }"
    "QScrollBar:vertical { background: transparent; width: 6px; margin: 2px 1px; }"
    f"QScrollBar::handle:vertical {{ background: {LINE_STRONG}; border-radius: {RADIUS_CHIP}px; min-height: 24px; }}"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
)


def _project_name(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").split("/")[-1]


class _Row(PressSurface):







    hovered = pyqtSignal(object)
    delete_clicked = pyqtSignal()

    def __init__(self, glyph: str, text: str, role: str = "sidebarNav", parent=None, color=None,
                 deletable: bool = False):

        super().__init__(parent, Qt.FocusPolicy.StrongFocus)
        self._glyph_name = glyph
        self._color = color
        self._on = False
        self._hover = False
        self._copy_visible = True
        self.setFixedHeight(scale_px_length(ROW_PX))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(text)
        row = QHBoxLayout(self)
        row.setContentsMargins(_PAD, 0, _PAD, 0)
        row.setSpacing(_GAP)
        self._row_layout = row
        self._glyph = QLabel(self)
        self._glyph.setFixedSize(_GLYPH_SLOT, _GLYPH_SLOT)
        self._glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not glyph:
            self._glyph.hide()
        row.addWidget(self._glyph, 0, Qt.AlignmentFlag.AlignVCenter)


        self._text = ElidedLabel(text, self)
        self._text.setObjectName(role)
        self._text.setTextFormat(Qt.TextFormat.PlainText)
        self._text.setProperty("on", False)
        self._text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self._text, 1, Qt.AlignmentFlag.AlignVCenter)

        self._draft = QLabel(self.tr("Draft"), self)
        self._draft.setObjectName("sidebarDraft")
        self._draft.hide()
        row.addWidget(self._draft, 0, Qt.AlignmentFlag.AlignVCenter)
        self._draft_on = False
        self._delete = None
        if deletable:
            self._delete = IconButton(self, "trash", 14, self.tr("Delete chat"))
            self._delete.setAccessibleName(self.tr("Delete chat: {title}").format(title=text))
            self._delete.setFixedSize(_BIN_PX, _BIN_PX)
            self._delete.clicked.connect(self.delete_clicked.emit)
            self._delete.hide()
        self.setToolTip(plain_tip(text))
        self._paint_glyph()

    def _paint_glyph(self) -> None:
        if not self._glyph_name:
            self._glyph.clear()
            return
        color = self._color if self._color is not None else qcolor(INK_2)
        self._glyph.setPixmap(pixmap_for(self, self._glyph_name, _GLYPH, color))

    def _sync_delete(self) -> None:
        if self._delete is None:
            return
        showing = self._hover and self._copy_visible
        self._delete.setVisible(showing)
        if showing:
            self._delete.move(self.width() - _BIN_PX - 2, (self.height() - _BIN_PX) // 2)
            self._delete.raise_()
        right = (_BIN_PX + 4) if showing else _PAD
        self._row_layout.setContentsMargins(_PAD, 0, right, 0)
        self._draft.setVisible(self._copy_visible and self._draft_on and not showing)

    def set_copy_visible(self, visible: bool) -> None:
        self._copy_visible = bool(visible)
        self._text.setVisible(self._copy_visible)
        self._draft.setVisible(self._copy_visible and self._draft_on)
        self._sync_delete()

    def set_draft(self, on: bool) -> None:
        self._draft_on = bool(on)
        self._draft.setVisible(self._draft_on and self._copy_visible and not (
            self._delete is not None and self._delete.isVisibleTo(self)))
        self._describe()

    def _describe(self) -> None:
        words = ([self.tr("Open")] if self._on else []) + ([self.tr("Draft")] if self._draft_on else [])
        self.setAccessibleDescription(", ".join(words))

    def set_on(self, on: bool) -> None:

        self._on = bool(on)
        self._describe()
        self._text.setProperty("on", self._on)
        repolish(self._text)
        self.update()

    def set_text(self, text: str) -> None:
        self._text.setText(text)
        self.setToolTip(plain_tip(text))
        self.setAccessibleName(text)
        if self._delete is not None:
            self._delete.setAccessibleName(self.tr("Delete chat: {title}").format(title=text))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._sync_delete()

    def enterEvent(self, event):  # noqa: N802
        super().enterEvent(event)
        self._hover = True
        self.hovered.emit(self)
        self._sync_delete()
        if self._text.objectName() == "sidebarRecent" and not self._on:
            self._text.setProperty("on", True)
            repolish(self._text)

    def leaveEvent(self, event):  # noqa: N802
        super().leaveEvent(event)
        self._hover = False
        self._sync_delete()
        if self._text.objectName() == "sidebarRecent" and not self._on:
            self._text.setProperty("on", False)
            repolish(self._text)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if released_on(self, event):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        if self._on:
            from qgis.PyQt.QtCore import QRectF
            from qgis.PyQt.QtGui import QPainter

            painter = QPainter(self)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor(HOVER_ON))
                painter.drawRoundedRect(QRectF(self.rect()), RADIUS_CONTROL, RADIUS_CONTROL)
            finally:
                painter.end()
        super().paintEvent(event)
        paint_keyboard_ring(self, RADIUS_CONTROL)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        try:
            if event.type() == QEvent.Type.PaletteChange:
                self._paint_glyph()
        except (RuntimeError, AttributeError):
            pass


class _GlideHost(QWidget):


    def __init__(self, parent=None):
        super().__init__(parent)
        self._glide = QFrame(self)
        self._glide.setObjectName("sidebarGlide")
        self._glide.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._glide.hide()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(MOTION_HOVER_MS)
        self._anim.setEasingCurve(EASE_ENTER)
        self._anim.valueChanged.connect(self._on_frame)
        self._target = None
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def glide_to(self, row: QWidget) -> None:

        target = QRect(row.geometry())
        if not self._glide.isVisible() or reduced_motion(self):
            self._anim.stop()
            self._glide.setGeometry(target)
            self._glide.show()
            self._glide.lower()
            return
        self._anim.stop()
        self._anim.setStartValue(self._glide.geometry())
        self._anim.setEndValue(target)
        self._anim.start()

    def _on_frame(self, value) -> None:
        try:
            self._glide.setGeometry(value)
        except TypeError:
            pass

    def leaveEvent(self, event):  # noqa: N802
        super().leaveEvent(event)
        self._anim.stop()
        self._glide.hide()


class ChatSidebar(QWidget):




    new_thread_requested = pyqtSignal()
    search_requested = pyqtSignal()
    thread_selected = pyqtSignal(str)
    thread_delete_requested = pyqtSignal(str)
    upgrade_requested = pyqtSignal()
    upgrade_shown = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_QSS)
        self._collapsed = False
        self._open = False
        self._threads: list = []
        self._ordered_threads: list = []
        self._current_project = ""
        self._current_thread = ""
        self._recent_rows: list = []
        self._section_labels: list = []
        self._shown_threads: list = []
        self._copy: list = []
        self.setFixedWidth(EXPANDED_WIDTH)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(_SLIDE_MS)
        self._slide.setEasingCurve(EASE_ENTER)
        self._slide.valueChanged.connect(self._on_slide)

        col = QVBoxLayout(self)
        col.setContentsMargins(_PAD, _PAD, _PAD, _PAD)
        col.setSpacing(0)
        self._col = col


        top = QWidget(self)
        top.setFixedHeight(_TOP_PX)
        head = QHBoxLayout(top)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(0)

        self._mark = QWidget(top)
        self._mark.setFixedSize(_PAD, ROW_PX)
        head.addWidget(self._mark, 0, Qt.AlignmentFlag.AlignVCenter)


        self._workspace = ElidedLabel(self.tr("AI Agent"), top, Qt.TextElideMode.ElideMiddle)
        self._workspace.setObjectName("sidebarWorkspace")
        self._workspace.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        head.addWidget(self._workspace, 1, Qt.AlignmentFlag.AlignVCenter)
        head.addSpacing(_GAP)
        self._fold_btn = self._icon_button(top, "sidebar", self.tr("Collapse the sidebar"))
        self._fold_btn.clicked.connect(self.collapse)
        head.addWidget(self._fold_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._expand_btn = self._icon_button(top, "sidebar", self.tr("Expand the sidebar"))
        self._expand_btn.setFixedSize(COLLAPSED_WIDTH, COLLAPSED_WIDTH)
        self._expand_btn.clicked.connect(self.expand)
        self._expand_btn.hide()
        head.addWidget(self._expand_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addWidget(top)
        col.addSpacing(_PAD)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("sidebarScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._host = _GlideHost(self._scroll)
        self._rows = QVBoxLayout(self._host)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(SPACE_TIGHT)
        self._nav_row("new_chat", self.tr("New chat"), self.new_thread_requested)
        self._nav_row("search", self.tr("Search chats"), self.search_requested)
        self._rows.addSpacing(_PAD)
        self._recents_label = QLabel(self.tr("Recents"), self._host)
        self._recents_label.setObjectName("sidebarMicro")
        self._rows.addWidget(self._recents_label)
        self._copy.append(self._recents_label)
        self._recents_at = self._rows.count()
        self._rows.addStretch(1)
        self._scroll.setWidget(self._host)
        col.addWidget(self._scroll, 1)

        self._rule = QFrame(self)
        self._rule.setObjectName("sidebarRule")
        self._rule.setFrameShape(QFrame.Shape.NoFrame)
        col.addWidget(self._rule)
        col.addSpacing(_PAD)
        self._upgrade_row = _Row("gem", self.tr("Get Pro"), "sidebarUpgrade", self, accent_color())
        self._upgrade_row.clicked.connect(self.upgrade_requested.emit)
        self._copy.append(self._upgrade_row)
        col.addWidget(self._upgrade_row)
        self.set_paid(True)

    def _icon_button(self, parent, glyph: str, tooltip: str) -> QToolButton:
        button = QToolButton(parent)
        button.setStyleSheet(_BTN_ICON)
        button.setFixedSize(BTN_PX, BTN_PX)
        button.setIcon(icon_for(button, glyph, _GLYPH, qcolor(INK_3)))
        button.setIconSize(self._glyph_size())
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        keyboard_ring(button)
        button.setAutoRaise(True)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        return button

    @staticmethod
    def _glyph_size():
        from qgis.PyQt.QtCore import QSize

        return QSize(_GLYPH, _GLYPH)

    def _nav_row(self, glyph: str, text: str, signal) -> _Row:
        row = _Row(glyph, text, "sidebarNav", self._host)
        row.clicked.connect(signal.emit)
        row.hovered.connect(self._host.glide_to)
        self._rows.addWidget(row)
        self._copy.append(row)
        return row

    def set_project(self, path: str) -> None:

        self._current_project = str(path or "")
        name = _project_name(path)
        self._workspace.setText(name or self.tr("Unsaved project"))

        self._workspace.parentWidget().setToolTip(plain_tip(str(path or "")))

    def set_threads(self, items, current_project_path: str | None = None) -> None:
        threads = [i for i in (items or []) if isinstance(i, dict) and i.get("id")]
        if current_project_path is not None:
            self.set_project(current_project_path)



        threads = threads[:MAX_RECENT_ROWS]
        sections = group_threads(threads, self._current_project)
        ordered = [item for _label, rows in sections for item in rows]
        shown = [(
            str(i.get("id") or ""),
            str(i.get("title") or ""),
            str(i.get("updated_at") or i.get("updated_at_iso") or ""),
            str(i.get("project_path") or ""),
        ) for i in ordered]
        if shown == self._shown_threads and len(self._recent_rows) == len(shown):
            self._threads = threads
            self._ordered_threads = ordered
            self.set_current_thread(self._current_thread)
            return
        self._threads = threads
        self._ordered_threads = ordered
        same_layout = (
            [(i[0], i[2], i[3]) for i in shown] == [(i[0], i[2], i[3]) for i in self._shown_threads]
            and len(self._recent_rows) == len(shown)
        )
        self._shown_threads = shown
        if same_layout:


            for row, item in zip(self._recent_rows, ordered):
                row.set_text(str(item.get("title") or self.tr("Untitled chat")).strip())
            self.set_current_thread(self._current_thread)
            return
        self._rebuild(sections)

    def set_current_thread(self, thread_id: str) -> None:
        self._current_thread = str(thread_id or "")
        with_drafts = drafts.chats_with_drafts(account_tag())
        for row, item in zip(self._recent_rows, self._ordered_threads):
            thread = str(item.get("id") or "")
            row.set_on(thread == self._current_thread)

            row.set_draft(thread in with_drafts and thread != self._current_thread)

    def set_paid(self, paid: bool) -> None:

        self._rule.setVisible(not paid)
        self._upgrade_row.setVisible(not paid)
        self._note_upgrade_shown()

    def _note_upgrade_shown(self) -> None:
        if self.isVisible() and not self._upgrade_row.isHidden():
            self.upgrade_shown.emit()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._note_upgrade_shown()

    def threads(self) -> list:
        return list(self._threads)

    def _rebuild(self, sections: list | None = None) -> None:
        for widget in (*self._recent_rows, *self._section_labels):
            self._rows.removeWidget(widget)
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self._recent_rows = []
        self._section_labels = []
        if sections is None:
            sections = group_threads(self._threads, self._current_project)
        self._ordered_threads = [item for _label, rows in sections for item in rows]
        at = self._recents_at
        for label, items in sections:
            head = QLabel(label, self._host)
            head.setObjectName("sidebarMicro")
            head.setVisible(not self._collapsed)
            self._rows.insertWidget(at, head)
            self._section_labels.append(head)
            at += 1
            for item in items:
                thread_id = str(item.get("id") or "")
                title = str(item.get("title") or self.tr("Untitled chat")).strip()
                row = _Row("", title, "sidebarRecent", self._host, deletable=True)
                row.clicked.connect(lambda _c=False, t=thread_id: self.thread_selected.emit(t))
                row.delete_clicked.connect(lambda t=thread_id: self._on_delete(t))
                row.hovered.connect(self._host.glide_to)
                row.set_on(thread_id == self._current_thread)
                row.set_copy_visible(not self._collapsed)
                row.setVisible(not self._collapsed)
                self._rows.insertWidget(at, row)
                self._recent_rows.append(row)
                at += 1
        self.set_current_thread(self._current_thread)
        self._recents_label.setVisible(False)

    def _on_delete(self, thread_id: str) -> None:

        title = next((str(t.get("title") or "") for t in self._threads
                      if str(t.get("id") or "") == thread_id), "")
        host = self.window()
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
            danger=True,
        ):
            return
        self._threads = [t for t in self._threads if str(t.get("id") or "") != thread_id]
        sections = group_threads(self._threads, self._current_project)
        self._shown_threads = [(
            str(i.get("id") or ""),
            str(i.get("title") or ""),
            str(i.get("updated_at") or i.get("updated_at_iso") or ""),
            str(i.get("project_path") or ""),
        ) for _label, rows in sections for i in rows]
        self._rebuild(sections)
        self.thread_delete_requested.emit(thread_id)

    def host_is_wide(self) -> bool:

        host = self.parentWidget()
        while host is not None and host.objectName() != CHAT_PANEL_OBJECT:
            host = host.parentWidget()
        width = host.width() if host is not None else 0
        return width > WIDE_PANEL_PX

    def is_open(self) -> bool:

        return self._open

    def toggle(self) -> None:
        self._open = not self._open
        self.setVisible(self._open)

    def sync_visible(self, allowed: bool) -> None:

        self.setVisible(self._open and bool(allowed))

    def collapse(self) -> None:
        self._set_collapsed(True)

    def expand(self) -> None:
        self._set_collapsed(False)

    def _set_collapsed(self, collapsed: bool) -> None:
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        target = COLLAPSED_WIDTH if collapsed else EXPANDED_WIDTH
        self._slide.stop()
        if reduced_motion(self):
            self._apply_width(target)
        else:
            self._slide.setStartValue(self.width())
            self._slide.setEndValue(target)
            self._slide.start()

    def _on_slide(self, value) -> None:
        try:
            self._apply_width(int(value))
        except (TypeError, ValueError):
            pass

    def _apply_width(self, width: int) -> None:

        self.setFixedWidth(width)
        show_copy = width >= _COPY_HIDE_PX
        margin = _PAD if show_copy else 0
        self._col.setContentsMargins(margin, _PAD, margin, _PAD)
        for widget in self._copy:
            if isinstance(widget, _Row):
                widget.set_copy_visible(show_copy)
            else:
                widget.setVisible(False)
        for head in self._section_labels:
            head.setVisible(show_copy)
        for row in self._recent_rows:
            row.set_copy_visible(show_copy)
            row.setVisible(show_copy)
        self._workspace.setVisible(show_copy)
        self._mark.setVisible(show_copy)
        self._fold_btn.setVisible(show_copy)
        self._expand_btn.setVisible(not show_copy)

    def hideEvent(self, event):  # noqa: N802
        self._slide.stop()
        self._host._anim.stop()
        super().hideEvent(event)


def install_sidebar(panel) -> ChatSidebar:







    sidebar = ChatSidebar(panel)
    column = panel._col
    index = column.indexOf(panel.message_list)
    thread = QWidget(panel)
    thread_col = QVBoxLayout(thread)
    thread_col.setContentsMargins(0, 0, 0, 0)
    thread_col.setSpacing(0)
    column.removeWidget(panel.message_list)
    column.removeWidget(panel.empty_state)
    thread_col.addWidget(panel.message_list, 1)
    thread_col.addWidget(panel.empty_state, 1)
    host = QWidget(panel)
    host.setObjectName("threadHost")
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    row.addWidget(sidebar, 0)
    row.addWidget(thread, 1)
    column.insertWidget(max(0, index), host, 1)



    panel._thread_host = host
    sidebar.hide()
    return sidebar
