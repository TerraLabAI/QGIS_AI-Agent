# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import os

from qgis.PyQt.QtCore import QCoreApplication, QEvent, QSize, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QGuiApplication
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..file_kinds import IMAGE_EXTS
from ..file_preview import tile_art
from ..icons import icon_for
from ..layer_icons import layer_icon
from ..select_menu import SelectBox
from ..settings_pages import combo_qss
from ..shared import tr
from ..widgets import ElidedLabel, FlowLayout
from . import common as C
from .common import escape, link_html, source_rows
from .own_layers import PROJECT, attached, fitting, sentence
from .parts import InfoTable, LibraryPage, PageHeader, label, primary_button, secondary_button, section_title
from .pictures import PictureView, cached_on_disk, store, wear_square_mark
from .pressable import Pressable, labels_through
from .slider import SliderView


class SourceChip(Pressable):


    def __init__(self, row: dict, parent=None):
        super().__init__(parent, radius=C.px(14))
        self.key = str(row.get("id") or "")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(C.px(4), C.px(2), C.px(10), C.px(2))
        lay.setSpacing(C.px(8))
        mark = QLabel(self)
        wear_square_mark(mark, row, str(row.get("_accent") or "#5d5d5d"), C.px(20), C.px(5), 2)
        lay.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        name = ElidedLabel(str(row.get("name") or self.key), self)
        name.setStyleSheet(C.text_qss())
        lay.addWidget(name, 1, Qt.AlignmentFlag.AlignVCenter)
        labels_through(self)
        self.setAccessibleName(str(row.get("name") or self.key))
        self.setFixedHeight(C.px(28))



_ATTACH_W = 120
_FILE_GLYPH = 28
_PICK_W = 280


def is_picture(url: str) -> bool:
    return os.path.splitext(str(url).split("?")[0])[1].lower() in IMAGE_EXTS


class FileTile(QLabel):


    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        art, colour = tile_art(self, url.rsplit("/", 1)[-1], C.px(_FILE_GLYPH))
        self.setPixmap(art)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"background: {colour}; border-radius: {C.px(8)}px;")


class PromptCard(QFrame):





    picked = pyqtSignal(object)

    def __init__(self, case, parent=None, layers=()):
        super().__init__(parent)
        self._case = case
        self._layers = list(layers)
        self.setObjectName("promptCard")
        self.setStyleSheet(
            f"QFrame#promptCard {{ background: {C.T.panel}; border: 1px solid {C.T.border};"
            f" border-radius: {C.px(C.RADIUS_HERO)}px; }}")
        self._prompt = ""
        col = QVBoxLayout(self)
        col.setContentsMargins(C.px(C.SPACE_2 + 2), C.px(C.SPACE_2), C.px(C.SPACE_2 + 2), C.px(C.SPACE_2))
        col.setSpacing(C.px(C.SPACE_1))
        row = QHBoxLayout()
        row.setSpacing(C.px(C.SPACE_1))
        head = tr("Run on") if self._layers else tr("What you type")
        row.addWidget(label(self, head, C.SMALL_PX, C.T.text_2, C.MEDIUM), 0)
        if self._layers:
            row.addWidget(self._picker(head), 0)
        row.addStretch(1)
        col.addLayout(row)
        self._text = label(self, "", C.READ_PX, C.T.text, wrap=True)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self._text)
        self._files = QVBoxLayout()
        self._files.setContentsMargins(0, 0, 0, 0)
        col.addLayout(self._files)
        self._copy = secondary_button(self, f" {tr('Copy')}")
        self._copy.setIcon(icon_for(self._copy, C.line_glyph("copy"), 14, QColor(C.T.text)))
        self._copy.setIconSize(QSize(14, 14))
        self._copy.setToolTip(tr("Copy prompt to clipboard"))
        self._copy.clicked.connect(self._on_copy)
        self._copy_reset = QTimer(self)
        self._copy_reset.setSingleShot(True)
        self._copy_reset.setInterval(1600)
        self._copy_reset.timeout.connect(self._reset_copy)
        row.addWidget(self._copy, 0, Qt.AlignmentFlag.AlignVCenter)
        self.show_on(self._layers[0] if self._layers else None)

    def _picker(self, name: str) -> SelectBox:
        box = SelectBox(self)
        box.setAccessibleName(name)
        box.setStyleSheet(combo_qss(box))
        box.setMaximumWidth(C.px(_PICK_W))
        box.setSizeAdjustPolicy(SelectBox.SizeAdjustPolicy.AdjustToContents)
        for layer in self._layers:
            if layer is PROJECT:
                box.addItem(icon_for(box, "lu.layers", 14, QColor(C.T.text)), tr("Your project"))
            else:
                box.addItem(layer_icon(layer.id), layer.name)
        box.addItem(icon_for(box, "lu.image", 14, QColor(C.T.text)), tr("The example's data"))
        box.currentIndexChanged.connect(self._on_picked)
        return box

    def _on_picked(self, index: int) -> None:
        layer = self._layers[index] if 0 <= index < len(self._layers) else None
        self.show_on(layer)
        self.picked.emit(layer)

    def show_on(self, layer) -> None:

        self._prompt, marks = sentence(self._case, layer)
        name = f"@{layer.name}" if marks else ""
        body = escape(self._prompt)
        if name:
            body = body.replace(escape(name), f'<span style="{C.weight_css(C.MEDIUM)}">{escape(name)}</span>', 1)
        self._text.setTextFormat(Qt.TextFormat.RichText)
        self._text.setText(body)
        while self._files.count():
            widget = self._files.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        files = attached(self._case, layer)
        if files:
            self._files.addWidget(self._attached(files))

    def _on_copy(self) -> None:
        clip = QGuiApplication.clipboard()
        if clip is not None:
            clip.setText(self._prompt)
        self._copy.setText(f" {tr('Copied')}")
        self._copy.setIcon(icon_for(self._copy, C.line_glyph("check"), 14, QColor(C.T.text)))
        self._copy_reset.start()

    def _reset_copy(self) -> None:
        self._copy.setText(f" {tr('Copy')}")
        self._copy.setIcon(icon_for(self._copy, C.line_glyph("copy"), 14, QColor(C.T.text)))

    def _attached(self, attach) -> QWidget:

        host = QWidget(self)
        lay = FlowLayout(host, C.px(C.SPACE_1), C.px(C.SPACE_1))
        for sample in attach:
            item = QWidget(host)
            item.setToolTip(sample.licence or sample.name)
            box = QVBoxLayout(item)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(C.px(4))

            if is_picture(sample.url):
                picture = PictureView(sample.url, parent=item, radius=C.px(8), label=sample.name)
            else:
                picture = FileTile(sample.url, item)
            picture.setFixedSize(C.px(_ATTACH_W), round(C.px(_ATTACH_W) * 9 / 16))
            box.addWidget(picture)
            name = ElidedLabel(sample.name, item)
            name.setStyleSheet(C.text_qss(C.SMALL_PX, C.T.text_2))
            name.setFixedWidth(C.px(_ATTACH_W))
            box.addWidget(name)
            lay.addWidget(item)
        return host


class ExampleDetail(LibraryPage):


    crumb_requested = pyqtSignal(int)

    prompt_chosen = pyqtSignal(object, object)
    connector_requested = pyqtSignal(str)

    def __init__(self, parent=None, layers=()):
        super().__init__(parent)
        self.case = None
        self._layers = list(layers)
        self._layer = None
        self._hero = None
        self._uses = None
        self._crumbs.crumb.connect(self.crumb_requested.emit)
        self._column = QWidget(self._body)
        self._col = QVBoxLayout(self._column)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        self._page.addWidget(self._column)
        self._page.addStretch(1)

        self._use = primary_button(self, tr("Try in chat"))
        self._pin_action(self._use)
        self._use.clicked.connect(self._use_prompt)
        self._attachments = ()
        self._copy_failed = False
        store().ready.connect(self._on_picture)

    def try_focused_action(self, repeated: bool) -> bool:
        if self.window().focusWidget() is not self._use:
            return False
        if not repeated:
            self._use.click()
        return True

    def _on_picture(self, url: str) -> None:
        if url in self._attachments:
            self._sync_use()

    def _sync_use(self) -> None:
        pictures = store()
        failed = self._copy_failed or any(pictures.failed(url) for url in self._attachments)

        ready = all(pictures.picture(url) is not None if is_picture(url) else bool(pictures.want_file(url))
                    for url in self._attachments)
        self._use.setEnabled(ready or failed)
        if failed:
            self._use.setText(QCoreApplication.translate("ConnectorPage", "Retry"))
        else:
            self._use.setText(tr("Try in chat") + ("" if ready else "…"))
        self._error.setVisible(failed)

    def copy_failed(self) -> None:
        self._copy_failed = True
        self._sync_use()
        self._scroll.ensureWidgetVisible(self._error)

    def _use_prompt(self) -> None:
        pictures = store()
        if any(pictures.failed(url) or not cached_on_disk(url) for url in self._attachments):
            self._copy_failed = False
            for url in self._attachments:
                pictures.retry(url)
            self._sync_use()
            return
        if self.case is not None:
            self.prompt_chosen.emit(self.case, self._layer)

    def _run_on(self, layer) -> None:
        self._layer = layer
        files = attached(self.case, layer)
        self._attachments = tuple(s.url for s in files)
        self._copy_failed = False
        self._error.setText(tr("Failed") + " · " + ", ".join(s.name for s in files))
        if self._uses is not None:

            self._uses.setVisible(layer is None)
        self._sync_use()

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self._scroll.viewport():
            self._centre()
        return super().eventFilter(watched, event)

    def _centre(self) -> None:

        width = self._fit_column()
        if self._hero is not None:
            self._hero.setFixedHeight(self._hero.heightForWidth(width))

    def _clear(self) -> None:
        self._hero = None
        self._uses = None
        self._attachments = ()
        self._use.hide()
        while self._col.count():
            item = self._col.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def set_trail(self, names: list) -> None:

        self._crumbs.set_trail(names)

    def set_case(self, case, group_label: str = "", root: str = "") -> None:



        self.case = case
        self._clear()
        if case is None:
            return
        self._crumbs.set_trail([root or tr("Examples"), group_label or str(case.group or "")])
        self._scroll.verticalScrollBar().setValue(0)
        self._col.addWidget(PageHeader(self._column, str(case.title or ""), str(case.outcome or "")))
        self._col.addSpacing(C.px(C.SPACE_3))

        small = case.pair(small=True)
        self._hero = SliderView(case.image, parent=self._column, radius=C.RADIUS_HERO,
                                label=str(case.title or ""), label_px=20, pair=case.pair(),
                                split=case.split,
                                fallback=small if small[0] else (case.image_small,))
        self._hero.setAccessibleName(str(case.outcome or ""))
        self._col.addWidget(self._edged(self._hero))
        self._col.addSpacing(C.px(C.SPACE_2))
        sources = source_rows(case)
        mine = fitting(case, self._layers)
        card = PromptCard(case, self._column, layers=mine)
        self._error = label(card, "", C.SMALL_PX, C.T.text, wrap=True)
        card.layout().addWidget(self._error)
        card.picked.connect(self._run_on)
        self._run_on(mine[0] if mine else None)
        self._use.show()
        self._col.addWidget(self._edged(card))
        if sources:
            self._col.addSpacing(C.px(C.SPACE_1))
            self._uses = self._edged(self._source_chips(sources))
            self._uses.setVisible(self._layer is None)
            self._col.addWidget(self._uses)
        information = self._information(case)
        if information.rows():
            self._col.addSpacing(C.px(C.SPACE_5))
            self._col.addWidget(section_title(self._column, tr("Information")))
            self._col.addSpacing(C.px(12))
            self._col.addWidget(self._edged(information))
        else:

            information.setParent(None)
            information.deleteLater()
        self._centre()
        self._use.setFocus()
        self._hero.play_intro()

    def _edged(self, widget: QWidget) -> QWidget:

        holder = QWidget(self._column)
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(C.px(C.EDGE), 0, C.px(C.EDGE), 0)
        lay.setSpacing(0)
        widget.setParent(holder)
        lay.addWidget(widget)
        return holder

    def _information(self, case) -> InfoTable:
        table = InfoTable(self._column)
        table.link_activated.connect(self._on_link)
        samples = tuple(getattr(case, "samples", ()) or ())
        if samples:
            parts = []
            for sample in samples:
                bit = link_html(sample.url, sample.name)
                if sample.licence:
                    bit += f' <span style="color: {C.T.text_2};">{escape(sample.licence)}</span>'
                parts.append(bit)
            table.add(tr("Sample file"), "<br>".join(parts), rich=True)
        steps = [str(s) for s in (getattr(case, "steps", ()) or ()) if str(s)]
        if steps:
            table.add(tr("Steps"), "<br>".join(
                f'<span style="color: {C.T.text_2};">{n}.</span>&nbsp; {escape(step)}'
                for n, step in enumerate(steps, 1)), rich=True)
        caveat = str(getattr(case, "caveat", "") or "")
        if caveat:
            table.add(tr("Good to know"), caveat)
        return table

    def _source_chips(self, rows: list) -> QWidget:
        host = QWidget(self._column)
        lay = FlowLayout(host, C.px(4), C.px(4))
        lay.setContentsMargins(0, 0, 0, 0)
        uses = label(host, tr("Uses"), C.BODY_PX, C.T.text_2)
        uses.setFixedHeight(C.px(28))
        lay.addWidget(uses)
        for row in rows:
            chip = SourceChip(row, host)
            chip.clicked.connect(lambda _c=False, k=chip.key: self.connector_requested.emit(k))
            lay.addWidget(chip)
        return host

    def _on_link(self, href: str) -> None:
        href = str(href or "")
        if href.startswith("https://"):
            from ..external_links import open_external_url

            open_external_url(href, parent=self)
