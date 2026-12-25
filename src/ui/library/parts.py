# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..icons import icon_for, pixmap_for
from ..shared import tr
from ..widgets import ElidedLabel, FlowLayout, placeholder_ink
from . import common as C
from .pressable import Pressable, labels_through, mouse_through

_LABEL_W = 168


def search_pill(parent: QWidget, name: str, placeholder: str) -> QLineEdit:
    field = QLineEdit(parent)
    field.setObjectName(name)
    field.setPlaceholderText(placeholder)
    field.setAccessibleName(placeholder)
    placeholder_ink(field, C.T.text_2)
    field.setClearButtonEnabled(True)
    glyph = QLabel(field)
    glyph.setObjectName("searchGlyph")
    glyph.setPixmap(pixmap_for(glyph, C.line_glyph("search"), 16, QColor(C.T.text_2)))
    glyph.setStyleSheet("background: transparent;")
    glyph.setFixedSize(16, 16)
    mouse_through(glyph)
    field.setStyleSheet(C.search_qss(name))
    field.setFixedHeight(C.px(C.SEARCH_H))
    field.setMinimumWidth(C.px(120))
    glyph.move(C.px(13), (field.height() - glyph.height()) // 2)
    return field


def primary_button(parent: QWidget, text: str) -> QPushButton:
    button = QPushButton(text, parent)
    button.setStyleSheet(C.primary_qss())
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setAutoDefault(False)
    return button


def secondary_button(parent: QWidget, text: str) -> QPushButton:

    button = QPushButton(text, parent)
    button.setStyleSheet(C.secondary_qss())
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setAutoDefault(False)
    return button


def label(parent: QWidget, text: str, size: int = C.BODY_PX, colour: str = "",
          weight: int = 400, wrap: bool = False) -> QLabel:
    widget = QLabel(str(text or ""), parent)
    widget.setStyleSheet(C.text_qss(size, colour, weight))
    widget.setWordWrap(wrap)
    if wrap:
        widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def paragraph(parent: QWidget, text: str, colour: str = "", size: int = C.READ_PX,
              rich: bool = False) -> QLabel:



    body = str(text or "") if rich else C.escape(text).replace("\n", "<br>")
    widget = QLabel(parent)
    widget.setTextFormat(Qt.TextFormat.RichText)
    widget.setWordWrap(True)
    widget.setStyleSheet(C.text_qss(size, colour or C.T.text))
    widget.setText(f'<div style="line-height: {C.LINE_HEIGHT}%;">{body}</div>')
    widget.setMaximumWidth(C.px(C.MEASURE_W))
    widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def edge(widget: QWidget) -> QWidget:

    widget.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
    return widget


class PageHeader(QWidget):


    def __init__(self, parent=None, title: str = "", subtitle: str = "",
                 search: QLineEdit | None = None, action: QWidget | None = None,
                 under: QWidget | None = None):
        super().__init__(parent)
        self._compact = False
        words = QVBoxLayout(self)
        words.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        words.setSpacing(C.px(6))
        self.title = label(self, title, C.TITLE_PX, C.T.text, C.MEDIUM, wrap=True)
        head = QHBoxLayout()
        head.setSpacing(C.px(C.SPACE_2))
        head.addWidget(self.title, 1)
        self._meta = label(self, "", C.BODY_PX, C.T.text_2)
        self._meta.hide()
        head.addWidget(self._meta, 0, Qt.AlignmentFlag.AlignVCenter)
        words.addLayout(head)
        self.subtitle = label(self, subtitle, C.BODY_PX, C.T.text_2, wrap=True)
        self.subtitle.setVisible(bool(subtitle) and not self._compact)
        words.addWidget(self.subtitle)
        if search is not None:
            words.addSpacing(C.px(10))
            tools = QHBoxLayout()
            tools.setSpacing(C.px(C.SPACE_1))
            tools.addWidget(search, 1)
            if action is not None:
                tools.addWidget(action, 0, Qt.AlignmentFlag.AlignLeft)
            words.addLayout(tools)
        if under is not None:
            words.addSpacing(C.px(6))
            words.addWidget(under)

    def set_compact(self, compact: bool) -> None:
        self._compact = compact
        self.subtitle.setVisible(bool(self.subtitle.text()) and not compact)

    def set_meta(self, text: str) -> None:
        self._meta.setText(text)
        self._fit_meta()

    def _fit_meta(self) -> None:
        if self._meta.text():
            self.title.ensurePolished()
            needed = self.title.fontMetrics().horizontalAdvance(self.title.text()) + self._meta.sizeHint().width()
            self._meta.setVisible(self.width() >= needed + C.px(C.SPACE_5))
        else:
            self._meta.hide()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_meta()

    def set_text(self, title: str, subtitle: str = "") -> None:
        self.title.setText(str(title or ""))
        self.subtitle.setText(str(subtitle or ""))
        self.subtitle.setVisible(bool(subtitle) and not self._compact)


_CRUMB_W = 200


class Breadcrumb(QWidget):


    crumb = pyqtSignal(int)
    back_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        line = QHBoxLayout(self)
        line.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        line.setSpacing(C.px(8))
        self._back = QPushButton(self)
        self._back.setAutoDefault(False)
        self._back.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back.setFixedSize(C.px(32), C.px(32))
        self._back.setIcon(icon_for(self._back, "chevron_left", 16, QColor(C.T.text)))
        self._back.setStyleSheet(
            f"QPushButton {{ border: 1px solid {C.T.border}; border-radius: {C.px(8)}px; background: {C.T.bg}; }}"
            f"QPushButton:hover {{ background: {C.T.hover}; }}"
            f"QPushButton:focus {{ border: 2px solid {C.T.text}; outline: none; }}")
        self._back.clicked.connect(self.back_requested.emit)
        line.addWidget(self._back)
        trail = QWidget(self)
        trail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line.addWidget(trail, 1)
        self._links = []
        self._row = QHBoxLayout(trail)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(C.px(4))


        self.setFixedHeight(C.px(C.TOP_BAR_H))

    def set_trail(self, names: list) -> None:
        self._links = []
        while self._row.count():
            item = self._row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        names = [str(n or "") for n in names if str(n or "")]
        self._back.setVisible(len(names) > 1)
        if len(names) > 1:
            back = tr("Back")
            self._back.setAccessibleName(back)
            self._back.setToolTip(back)
        first = max(0, len(names) - 3)
        for index, name in enumerate(names[first:], start=first):
            if index == len(names) - 1:
                tail = ElidedLabel(name, self)
                tail.setToolTip(name)
                tail.setStyleSheet(C.text_qss(C.BODY_PX, C.T.text))
                tail.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                self._row.addWidget(tail, 1, Qt.AlignmentFlag.AlignVCenter)
                continue
            link = QPushButton(self._elided(name, len(names) - first), self)
            link.setAccessibleName(name)
            if link.text() != name:
                link.setToolTip(name)
            link.setCursor(Qt.CursorShape.PointingHandCursor)
            link.setAutoDefault(False)
            link.setMinimumHeight(C.px(24))
            link.setStyleSheet(C.qss(
                f"QPushButton {{ background: transparent; border: none; padding: 2px 6px;"
                f" margin-left: -4px; font-size: {C.BODY_PX}px; color: {C.T.text_2};"
                f" border-radius: 6px; }}"
                f"QPushButton:hover {{ color: {C.T.text}; background: {C.T.hover}; }}"
                f"QPushButton:focus {{ border: 2px solid {C.T.text}; padding: 0px 4px; outline: none; }}"))
            link.clicked.connect(lambda _c=False, i=index: self.crumb.emit(i))
            self._row.addWidget(link, 0, Qt.AlignmentFlag.AlignVCenter)
            chevron = QLabel(self)
            chevron.setPixmap(pixmap_for(chevron, C.line_glyph("chevron_right"), 14, QColor(C.T.text_2)))
            chevron.setStyleSheet("background: transparent;")
            self._row.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
            self._links.append((link, chevron))
        if not names:
            self._row.addStretch(1)
        self._fit_links()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_links()

    def _fit_links(self) -> None:

        room = self.width() - self._back.width() - C.px(2 * C.EDGE + 8 + 100)
        for link, chevron in reversed(self._links):
            room -= link.sizeHint().width() + chevron.sizeHint().width() + 2 * self._row.spacing()
            link.setVisible(room >= 0)
            chevron.setVisible(room >= 0)

    def _elided(self, name: str, count: int) -> str:

        font = QFont(self.font())
        font.setPixelSize(C.px(C.BODY_PX))
        limit = _CRUMB_W if count < 3 else 126
        return QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, C.px(limit))


class LibraryPage(QWidget):


    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._top = QVBoxLayout()
        self._top.setSpacing(0)
        outer.addLayout(self._top)
        self._tools = QHBoxLayout()
        self._tools.setSpacing(C.px(C.SPACE_1))
        self._crumbs = Breadcrumb(self)
        self._tools.addWidget(self._crumbs, 1)
        self._top.addLayout(self._tools)
        self._divider = QFrame(self)
        self._divider.setFixedHeight(1)
        outer.addWidget(self._divider)
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("libraryScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(C.scroll_qss())
        C.keep_gutter(self._scroll)
        self._body = QWidget(self._scroll)
        self._page = QVBoxLayout(self._body)
        self._page.setSpacing(0)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)
        self._scroll.viewport().installEventFilter(self)
        self._scroll.verticalScrollBar().valueChanged.connect(self._show_divider)
        self._divided = False

    def _show_divider(self, value: int) -> None:
        if bool(value) != self._divided:
            self._divided = bool(value)
            self._divider.setStyleSheet(f"background: {C.T.border};" if value else "")

    def _pin_action(self, button: QPushButton) -> None:
        self._tools.setContentsMargins(0, 0, C.px(C.EDGE), 0)
        self._tools.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

    def _fit_column(self, subpage: bool | None = None) -> int:
        viewport = self._scroll.viewport().width()
        if not self._scroll.isVisible() or viewport < C.px(200):
            viewport = max(1, self.width() - 10)
        width, side = C.column(viewport)
        top = bottom = 0
        if subpage is not None:
            compact = self.height() < C.px(620)
            self._header.set_compact(compact)

            top = C.px(12 if compact else 24)
            if subpage:
                top = self._crumbs.height() if self._crumbs.isHidden() else 0
            bottom = C.px(10 if compact else 14)
        self._top.setContentsMargins(side, top, max(0, self.width() - viewport) + side, bottom)
        self._page.setContentsMargins(side, C.px(8), side, C.px(C.SPACE_5))
        return width


class SectionHead(QWidget):


    clicked = pyqtSignal()

    def __init__(self, text: str, parent=None, more: str = ""):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(C.px(C.EDGE), 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(label(self, text, C.SECTION_PX, C.T.text, C.MEDIUM, wrap=True), 1,
                      Qt.AlignmentFlag.AlignVCenter)
        words = more or tr_see_all()
        link = Pressable(self, radius=C.px(8))
        link.setObjectName("seeAll")
        link.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        line = QHBoxLayout(link)
        line.setContentsMargins(C.px(8), C.px(4), C.px(4), C.px(4))
        line.setSpacing(C.px(2))
        self._title = text
        self._link = link
        self._more_label = label(link, words, C.BODY_PX, C.T.text_2)
        line.addWidget(self._more_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._chevron = QLabel(link)
        self._chevron.setStyleSheet("background: transparent;")
        self.set_open(False)
        line.addWidget(self._chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        labels_through(link)
        link.clicked.connect(self.clicked.emit)
        link.setAccessibleName(f"{text}: {words}")
        row.addWidget(link, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_open(self, open_: bool, text: str = "") -> None:

        self._chevron.setPixmap(pixmap_for(self._chevron, C.line_glyph("chevron_down" if open_ else "chevron_right"),
                                           14, QColor(C.T.text_2)))
        if text:
            self._more_label.setText(text)
            self._link.setAccessibleName(f"{self._title}: {text}")


def tr_see_all() -> str:
    return QCoreApplication.translate("SectionHead", "See all")


def section_title(parent: QWidget, text: str) -> QLabel:

    return edge(label(parent, text, C.SECTION_PX, C.T.text, C.MEDIUM, wrap=True))


class InfoTable(QFrame):


    link_activated = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("infoTable")
        self.setStyleSheet(
            f"QFrame#infoTable {{ background: transparent; border: 1px solid {C.T.border};"
            f" border-radius: {C.px(C.RADIUS_TILE)}px; }}"
            f"QFrame#infoRule {{ background: {C.T.border}; border: none; }}")
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        self._rows = 0

    def rows(self) -> int:
        return self._rows

    def add(self, name: str, value, rich: bool = False) -> None:

        if self._rows:
            rule = QFrame(self)
            rule.setObjectName("infoRule")
            rule.setFixedHeight(1)
            self._col.addWidget(rule)
        row = QWidget(self)
        row.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(C.px(16), C.px(12), C.px(16), C.px(12))
        lay.setSpacing(C.px(C.SPACE_2))
        key = label(row, name, C.READ_PX, C.T.text_2, wrap=True)
        key.setFixedWidth(C.px(_LABEL_W))
        lay.addWidget(key, 0, Qt.AlignmentFlag.AlignTop)
        if isinstance(value, QWidget):
            value.setParent(row)
            lay.addWidget(value, 1)
        else:
            text = paragraph(row, str(value or ""), rich=rich)
            text.setMaximumWidth(16777215)
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            if rich:
                text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                text.setOpenExternalLinks(False)
                text.linkActivated.connect(self.link_activated.emit)
            lay.addWidget(text, 1)
        self._col.addWidget(row)
        self._rows += 1


class EmptyState(QWidget):





    def __init__(self, parent: QWidget, query: str, line: str, actions: list):
        super().__init__(parent)

        self.setObjectName("libEmptyState")
        col = QVBoxLayout(self)
        col.setContentsMargins(C.px(16), C.px(40), C.px(16), C.px(40))
        col.setSpacing(C.px(8))
        title = label(self, tr("No results for “{q}”").format(q=query), C.SECTION_PX,
                      C.T.text, C.MEDIUM, wrap=True)
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(title)
        hint = label(self, line, C.BODY_PX, C.T.text_2, wrap=True)
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(hint)
        col.addSpacing(C.px(8))
        actions_host = QWidget(self)
        row = FlowLayout(actions_host, C.px(8), C.px(8), centred=True)
        self.buttons: list = []
        for index, (text, callback) in enumerate(actions):
            last = index == len(actions) - 1
            button = (primary_button if last else secondary_button)(actions_host, text)
            button.clicked.connect(lambda _c=False, f=callback: f())
            row.addWidget(button)
            self.buttons.append(button)
        col.addWidget(actions_host)
