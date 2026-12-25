# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
























from __future__ import annotations

import bisect
import math
import re
import time

from qgis.PyQt.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QUrl, pyqtSignal
from qgis.PyQt.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QFontInfo,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextDocumentFragment,
    QTextFormat,
    QTextImageFormat,
    QTextLength,
    QTextObjectInterface,
    QTextOption,
    QTextTableFormat,
)
from qgis.PyQt.QtWidgets import QFrame, QMessageBox, QSizePolicy, QTextBrowser, QTextEdit

from ..core.i18n import RTL_LETTER, reads_right_to_left
from ..core.links import URL_STOP, open_data_chip, open_data_hosts, open_data_label
from ..core.qt_compat import qt_deleted
from .file_links import SOURCE_SCHEME
from .font_scale import scale_px_length, widget_pixel_ratio
from .icons import pixmap_for
from .shared import exec_dialog, qt_enum_int, resolve_qt_enum, tr, utf16_len
from .source_marks import MARK_PX, connector_row, family_pixmap, item_mark_pixmap, source_host, source_mark_pixmap
from .style import (
    FIELD,
    FONT_HINT,
    FONT_PROSE,
    HIT_PX,
    INK_2,
    INK_3,
    INSET,
    LINE_SOFT,
    LINE_STRONG,
    MONO_FAMILY,
    OVERLAY,
    PAGE,
    RED,
    accent_color,
    qcolor,
)



_CODE_BG = QColor(*OVERLAY["code_bg"])
_CODE_BLOCK_BG = QColor(*OVERLAY["code_block_bg"])
_CODE_BLOCK_BORDER = QColor(*OVERLAY["code_block_border"])
_QUOTE_BAR = QColor(*OVERLAY["quote_bar"])
_RULE = QColor(*OVERLAY["rule"])


_NUMERIC_CELL = re.compile(
    "^[~\u2248<>+\\-\u2212]?\\s?[$\u20ac\u00a3]?\\s?\\d[\\d\\s.,\u00a0\u202f']*"
    "(?:\\s?[%\u2030]|\\s?[A-Za-z\u00b5\u00b0\u00b2\u00b3/]{1,6})?$")


def _format_property(name: str):

    value = getattr(QTextFormat, name, None)
    if value is None:
        value = getattr(getattr(QTextFormat, "Property", None), name, None)
    return value


_BLOCK_CODE_LANGUAGE = _format_property("BlockCodeLanguage")
_BLOCK_CODE_FENCE = _format_property("BlockCodeFence")
_BLOCK_QUOTE_LEVEL = _format_property("BlockQuoteLevel")
_HR_WIDTH = _format_property("BlockTrailingHorizontalRulerWidth")
_FONT_SIZE_ADJUSTMENT = _format_property("FontSizeAdjustment")
_FONT_PIXEL_SIZE = _format_property("FontPixelSize")


def _markdown_features():


    scope = getattr(QTextDocument, "MarkdownFeature", QTextDocument)
    github = getattr(scope, "MarkdownDialectGitHub", None)
    no_html = getattr(scope, "MarkdownNoHTML", None)
    if github is None or no_html is None:
        return None
    try:
        flags = github | no_html

        wrap = getattr(QTextDocument, "MarkdownFeatures", None)
        return wrap(flags) if wrap is not None else flags
    except TypeError:
        return None


def _probe_markdown_features(flags):


    if flags is None:
        return None
    try:
        from qgis.PyQt.QtGui import QTextDocument
        QTextDocument().setMarkdown("probe", flags)
        return flags
    except TypeError:
        return None


_MARKDOWN_FEATURES = _probe_markdown_features(_markdown_features())






_BODY_PX = FONT_PROSE



_LINE_HEIGHT_PERCENT = 155


_PARAGRAPH_GAP = 12
_ITEM_GAP = 4
_LIST_INDENT = 20
_CODE_PAD = 10

_CODE_HEAD = 32
_CODE_RADIUS = 8
CODE_GLYPH_PX = 14
_CODE_FONT_SCALE = 0.92
_QUOTE_INDENT = 14
_QUOTE_BAR_WIDTH = 3

_HEADINGS = {
    1: (3, True, 14, 6),
    2: (1, True, 12, 5),
    3: (0, False, 10, 4),
}
_TABLE_CELL_PAD = 5

_NARROW_TEXT_PX = 270
_WORDS_MIN_PX = 80



_TABLE_COLUMN_CAP = 190
_TABLE_FADE_PX = 36
_TABLE_BAR_PX = 4
_RULE_HEIGHT = 12






GONE_SCHEME = "gone:"
_CHIP_PAD = "\u00a0"

PRIVATE_LINK_SCHEME = "private-link:"
_PLAIN_URL = re.compile(r"https?://[^" + URL_STOP + r"]+", re.IGNORECASE)



_PRIVATE_PLACES = ((".amazonaws.com", "Amazon S3"), (".blob.core.windows.net", "Azure"),
                   (".storage.googleapis.com", "Google Cloud"), ("storage.googleapis.com", "Google Cloud"),
                   (".sharepoint.com", "SharePoint"), ("1drv.ms", "OneDrive"), ("onedrive.live.com", "OneDrive"),
                   ("dropbox.com", "Dropbox"), ("drive.google.com", "Google Drive"),
                   ("docs.google.com", "Google Drive"), ("drive.usercontent.google.com", "Google Drive"))


def _private_place(url: str) -> str:
    host = source_host(url).lower()
    for suffix, name in _PRIVATE_PLACES:
        if host == suffix.lstrip(".") or host.endswith(suffix if suffix.startswith(".") else "." + suffix):
            return name
    return host



_UNSPOKEN = re.compile("[\u200b\ufffc]")


class _MarkOnlyImages(QObject, QTextObjectInterface):









    def __init__(self, parent=None):
        super().__init__(parent)

    @staticmethod
    def _is_mark(fmt) -> bool:
        return fmt.toImageFormat().name().startswith("source-mark:")

    def intrinsicSize(self, doc, pos_in_document, fmt):  # noqa: N802
        image = fmt.toImageFormat()
        if not self._is_mark(fmt):
            return QSizeF(0, 0)
        return QSizeF(image.width(), image.height())

    def drawObject(self, painter, rect, doc, pos_in_document, fmt):  # noqa: N802
        if not self._is_mark(fmt):
            return
        pixmap = doc.resource(resolve_qt_enum(QTextDocument, "ResourceType", "ImageResource"),
                              QUrl(fmt.toImageFormat().name()))
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))


class MarkdownView(QTextBrowser):


    link_activated = pyqtSignal(str)





    height_changed = pyqtSignal(int)

    def __init__(self, parent=None, mono: bool = False, px: int | None = None):
        super().__init__(parent)
        self._mono = mono
        self._px = int(px) if px else _BODY_PX


        self._stream = None
        self._holding = False
        self.setObjectName("monoText" if mono else "chatText")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._on_anchor)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)


        self.setCursorWidth(0)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)

        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        doc = self.document()

        self._images = _MarkOnlyImages(self)
        doc.documentLayout().registerHandler(
            resolve_qt_enum(QTextFormat, "ObjectTypes", "ImageObject"), self._images)


        doc.setUndoRedoEnabled(False)
        doc.setDocumentMargin(6 if mono else 2)
        doc.setIndentWidth(_LIST_INDENT)





        self._code_copy = None
        self._panels: tuple = ([], [], [], [])
        self._panels_key: tuple | None = None
        self._code_names: list = []
        if mono:
            doc.setDefaultFont(_fixed_font())
        else:
            self._apply_body_font()
        doc.documentLayout().documentSizeChanged.connect(self._on_document_size)
        doc.contentsChanged.connect(self._sync_height)
        self._sync_height()

    def set_markdown(self, text: str) -> None:




        text = text or ""
        if self._stream is not None and text.startswith(self._stream.text):
            if text != self._stream.text:
                self.stream_markdown(text)
        else:
            self._set_whole(text)
        self._name_from_text()

    def _name_from_text(self) -> None:



        self.setAccessibleName(_UNSPOKEN.sub("", self.document().toPlainText()).strip())

    def _set_whole(self, text: str) -> None:
        cursor_state = self._cursor_state()
        self._stream = None
        doc = self.document()


        held, self._holding = self._holding, True
        try:
            _import_markdown(doc, text or "")
            self._decorate(rtl=bool(RTL_LETTER.search(text or "")) and None)
        finally:
            self._holding = held
        self._sync_height()
        self._restore_cursor(cursor_state)

    def set_plain_text(self, text: str) -> None:
        self._stream = None
        self.document().setPlainText(text or "")
        self._sync_height()
        self._name_from_text()

    def chip_open_data_links(self) -> None:




        doc = self.document()
        text = doc.toPlainText()
        found = []
        for match in _PLAIN_URL.finditer(text):
            url = match.group(0).rstrip(".,;:!?)'\"")
            chip = open_data_chip(url).replace(" ", _CHIP_PAD)
            if chip:

                found.append((utf16_len(text[:match.start()]), utf16_len(url), url, chip))
        if not found:
            return
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        sources = []
        shift = 0
        for start, length, url, chip in found:
            fmt = QTextCharFormat()
            fmt.setAnchor(True)
            fmt.setAnchorHref(SOURCE_SCHEME + url)
            cursor.setPosition(start + shift)
            cursor.setPosition(start + shift + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(chip, fmt)
            sources.append((start + shift, utf16_len(chip), SOURCE_SCHEME + url))
            shift += utf16_len(chip) - length
        cursor.endEditBlock()
        self._insert_source_chips(sources)
        self._sync_height()

    def chip_private_links(self) -> None:



        from ..core import link_vault
        from .icons import pixmap_for

        doc = self.document()
        text = doc.toPlainText()
        found = link_vault.secret_links(text)
        if not found or self._mono:
            return
        image_kind = resolve_qt_enum(QTextDocument, "ResourceType", "ImageResource")
        doc.addResource(image_kind, QUrl("source-mark:private-link-lock"),
                        pixmap_for(self, "lock", MARK_PX, qcolor(INK_2)))
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()

        for index, (start, end, url) in reversed(list(enumerate(found))):
            ends = link_vault.expires_at(url)
            gone = ends is not None and ends <= time.time()
            parts = [link_vault.file_name(url), _private_place(url)]
            if gone:
                parts.append(tr("expired"))

            label = " \u00b7 ".join(p for p in parts if p).replace(" ", _CHIP_PAD).replace("-", "\u2011")
            href = f"{PRIVATE_LINK_SCHEME}{index}"
            chip = QTextCharFormat()
            chip.setAnchor(True)
            chip.setAnchorHref(href)
            chip.setFontUnderline(False)
            chip.setForeground(QBrush(qcolor(RED if gone else INK_2)))
            chip.setBackground(QBrush(qcolor(FIELD)))
            _set_family(chip, MONO_FAMILY.split(",")[0].strip().strip("'"))
            _set_pixel_size(chip, FONT_HINT)
            mark = QTextImageFormat()
            mark.setName("source-mark:private-link-lock")
            mark.setWidth(MARK_PX)
            mark.setHeight(MARK_PX)
            mark.setAnchor(True)
            mark.setAnchorHref(href)
            mark.setVerticalAlignment(resolve_qt_enum(QTextCharFormat, "VerticalAlignment", "AlignMiddle"))
            first, last = utf16_len(text[:start]), utf16_len(text[:end])
            cursor.setPosition(first)
            cursor.setPosition(last, QTextCursor.MoveMode.KeepAnchor)


            cursor.insertText(_CHIP_PAD + label + _CHIP_PAD, chip)
            cursor.insertImage(mark)
            cursor.insertText(_CHIP_PAD, chip)
        cursor.endEditBlock()
        self._sync_height()

    def stream_markdown(self, text: str) -> None:













        text = text or ""
        state = self._stream
        if state is not None and text == state.text:
            return
        if state is None or not text.startswith(state.text):
            state = _Stream()
            rtl_hint = bool(RTL_LETTER.search(text))
        else:
            rtl_hint = state.has_rtl or bool(RTL_LETTER.search(text[len(state.text):]))
        state.text = text
        state.has_rtl = rtl_hint
        state.cuts.feed(text)
        if state.cuts.pending_ref_def(text):
            state.cuts.stuck = True
        closed = state.cuts.last()
        if state.broken or state.cuts.stuck or closed <= 0:
            self._set_whole(text)
            state.stable = 0
            self._stream = state
            return
        cursor_state = self._cursor_state()
        doc = self.document()
        rtl_flag = None if rtl_hint else False


        self._holding = True
        try:
            if state.stable <= 0:
                _import_markdown(doc, text[:closed])
                self._decorate(rtl=rtl_flag)
                state.close_at(closed, doc)
            state.broken = not self._stream_into(state, closed, rtl=rtl_flag)
        finally:
            self._holding = False
        if state.broken:
            self._set_whole(text)
            state.stable = 0
        self._stream = state
        self._sync_height()
        self._restore_cursor(cursor_state)

    def _stream_into(self, state, closed: int, rtl: bool | None = None) -> bool:




        cursor = QTextCursor(self.document())
        cursor.setPosition(state.stable_pos)
        kept_block, kept_chars = cursor.blockFormat(), cursor.blockCharFormat()
        cursor.movePosition(_END, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()



        cursor.setBlockFormat(kept_block)
        cursor.setBlockCharFormat(kept_chars)
        if closed > state.stable:
            if not self._append_after_context(state, state.stable, closed):
                return False
            self._decorate(state.stable_pos + 1, rtl=rtl)
            state.close_at(closed, self.document())
        if not self._append_after_context(state, closed, len(state.text)):
            return False
        self._decorate(state.stable_pos + 1, rtl=rtl)
        return True

    def _append_after_context(self, state, begin: int, end: int) -> bool:


        start, _ = state.context
        context = state.text[start:begin]


        font = self.document().defaultFont()
        if state.context_mark is None:
            alone = QTextDocument()
            alone.setDefaultFont(font)
            _import_markdown(alone, context)
            last = alone.lastBlock()
            state.context_mark = (alone.characterCount() - 1, last.blockNumber(), last.text())
        mark, number, last_text = state.context_mark
        scratch = QTextDocument()
        scratch.setDefaultFont(font)
        _import_markdown(scratch, context + state.text[begin:end])
        block = scratch.findBlock(mark)
        if (not block.isValid() or block.blockNumber() != number or block.text() != last_text
                or block.position() + block.length() - 1 != mark):
            return False
        selection = QTextCursor(scratch)
        selection.setPosition(mark)
        selection.movePosition(_END, QTextCursor.MoveMode.KeepAnchor)
        if selection.hasSelection():
            cursor = QTextCursor(self.document())
            cursor.movePosition(_END)
            cursor.insertFragment(QTextDocumentFragment(selection))
        return True

    def text(self) -> str:
        return self.document().toPlainText()

    def ideal_width(self) -> int:

        doc = self.document().clone(self)
        try:
            doc.setTextWidth(-1)
            width = int(math.ceil(doc.idealWidth()))
        finally:
            doc.deleteLater()
        return width

    def _decorate(
        self,
        start: int = 0,
        rtl: bool | None = None,
        style_tables: bool = True,
        target_doc: QTextDocument | None = None,
    ) -> None:


















        doc = target_doc if target_doc is not None else self.document()



        if rtl is None:
            rtl = reads_right_to_left(doc.toPlainText())
        anchors, inline_code, code_spans, code_blocks = [], [], [], []
        prose, headings, quotes = [], [], []
        empties, rules, sources, gone = [], [], [], []
        table_probe = QTextCursor(doc)
        block = doc.begin()
        if start > 0:
            block = doc.findBlock(start)
            if not block.isValid():
                block = doc.lastBlock()
            for _ in range(2):
                if block.previous().isValid():
                    block = block.previous()
        while block.isValid():
            block_format = block.blockFormat()
            is_code_block = _is_code_block(block, table_probe)
            level = block_format.headingLevel() if hasattr(block_format, "headingLevel") else 0
            fresh = block.position() >= start
            if is_code_block:
                code_blocks.append(block.position())
                if fresh:
                    code_spans.append((block.position(), max(0, block.length() - 1)))
            elif _is_rule(block):
                rules.append(block.position())
            elif _is_filler(block):
                empties.append(block.position())
            else:
                is_item = block.textList() is not None

                table_probe.setPosition(block.position())
                is_last = not block.next().isValid() or table_probe.currentTable() is not None
                prose.append((block.position(), is_item, is_last,
                              rtl and bool(RTL_LETTER.search(block.text()))))
                if level:
                    headings.append((block.position(), max(0, block.length() - 1), level, fresh))
                if _BLOCK_QUOTE_LEVEL is not None and block_format.hasProperty(_BLOCK_QUOTE_LEVEL):
                    quotes.append(block.position())
            it = block.begin() if fresh else block.end()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid():
                    fmt = fragment.charFormat()
                    span = (fragment.position(), fragment.length())
                    if fmt.isAnchor():
                        href = fmt.anchorHref()
                        if href.startswith(SOURCE_SCHEME):
                            sources.append((fragment.position(), fragment.length(), href))
                        elif href.startswith(GONE_SCHEME):
                            gone.append(span)
                        else:
                            anchors.append(span)
                    elif fmt.fontFixedPitch() and not is_code_block:
                        inline_code.append(span)
                it += 1
            block = block.next()
        base_px = self._body_px()
        natural = QFontMetricsF(doc.defaultFont()).lineSpacing() or float(base_px)
        line_percent = max(100, int(round(_LINE_HEIGHT_PERCENT * base_px / natural)))
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for position, is_item, is_last, right_to_left in prose:
            fmt = QTextBlockFormat()
            if right_to_left:
                fmt.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            fmt.setLineHeight(line_percent, _proportional_height())
            fmt.setTopMargin(0)
            fmt.setBottomMargin(0 if is_last else (_ITEM_GAP if is_item else _PARAGRAPH_GAP))
            cursor.setPosition(position)
            cursor.mergeBlockFormat(fmt)
        for position, length, level, fresh in headings:
            delta, bold, above, below = _HEADINGS.get(level, _HEADINGS[3])
            block_fmt = QTextBlockFormat()
            block_fmt.setLineHeight(130, _proportional_height())
            block_fmt.setTopMargin(0 if position == 0 else above)
            block_fmt.setBottomMargin(below)
            cursor.setPosition(position)
            cursor.mergeBlockFormat(block_fmt)
            if not fresh:


                continue
            char_fmt = QTextCharFormat()
            if _FONT_SIZE_ADJUSTMENT is not None:
                char_fmt.setProperty(_FONT_SIZE_ADJUSTMENT, 0)
            _set_pixel_size(char_fmt, base_px + delta)
            char_fmt.setFontWeight(_weight(bold))
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(char_fmt)
        for position in quotes:
            fmt = QTextBlockFormat()
            fmt.setLeftMargin(_QUOTE_INDENT)
            fmt.setRightMargin(0)
            cursor.setPosition(position)
            cursor.mergeBlockFormat(fmt)


        for position in empties:
            fmt = QTextBlockFormat()
            fmt.setLineHeight(0, _fixed_height())
            fmt.setTopMargin(0)
            fmt.setBottomMargin(0)
            cursor.setPosition(position)
            cursor.mergeBlockFormat(fmt)
        for position in rules:
            fmt = QTextBlockFormat()
            fmt.setLineHeight(_RULE_HEIGHT, _fixed_height())
            fmt.setTopMargin(0)
            fmt.setBottomMargin(_PARAGRAPH_GAP)
            if _HR_WIDTH is not None:
                fmt.setProperty(_HR_WIDTH, QTextLength(resolve_qt_enum(QTextLength, "Type", "FixedLength"), 0))
            cursor.setPosition(position)
            cursor.mergeBlockFormat(fmt)



        link_format = QTextCharFormat()
        link_format.setForeground(QBrush(accent_color()))
        link_format.setFontUnderline(False)
        for position, length in anchors:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(link_format)


        gone_format = QTextCharFormat()
        gone_format.setAnchor(False)
        gone_format.setAnchorHref("")
        gone_format.setFontUnderline(False)
        gone_format.setForeground(QBrush(qcolor(INK_3)))
        for position, length in gone:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(gone_format)
        mono_px = max(9, int(round(base_px * _CODE_FONT_SCALE)))
        code_format = QTextCharFormat()
        code_format.setBackground(QBrush(_CODE_BG))
        _set_family(code_format, _fixed_font().family())
        _set_pixel_size(code_format, mono_px)
        for position, length in inline_code:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(code_format)
        block_code_format = QTextCharFormat()
        _set_family(block_code_format, _fixed_font().family())
        _set_pixel_size(block_code_format, mono_px)
        for position, length in code_spans:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(block_code_format)
        for position in code_blocks:
            block_format = QTextBlockFormat()
            block_format.setLeftMargin(_CODE_PAD)
            block_format.setRightMargin(_CODE_PAD)
            block_format.setLineHeight(130, _proportional_height())
            if _is_fenced(doc.findBlock(position).blockFormat()):


                block_format.setNonBreakableLines(False)


            current = doc.findBlock(position)
            first = not _is_code_block(current.previous())
            last = not _is_code_block(current.next())


            above = _PARAGRAPH_GAP if position else 0
            block_format.setTopMargin(_CODE_HEAD + above if first else 0)
            block_format.setBottomMargin(_CODE_PAD + _PARAGRAPH_GAP if last else 0)
            cursor.setPosition(position)
            cursor.mergeBlockFormat(block_format)
        cursor.endEditBlock()
        if style_tables:
            self._decorate_tables(start)
        self._insert_source_chips(sources, target_doc=target_doc)

    def _insert_source_chips(self, sources: list, target_doc: QTextDocument | None = None) -> None:







        if not sources or self._mono:
            return
        doc = target_doc if target_doc is not None else self.document()
        resource_doc = self.document()
        ratio = widget_pixel_ratio(self)
        image_kind = resolve_qt_enum(QTextDocument, "ResourceType", "ImageResource")
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for position, length, href in sorted(sources, reverse=True):
            url = href[len(SOURCE_SCHEME):]
            host = source_host(url)
            chip = QTextCharFormat()
            chip.setAnchor(True)
            chip.setAnchorHref(href)
            chip.setFontUnderline(False)
            chip.setForeground(QBrush(qcolor(INK_2)))
            chip.setBackground(QBrush(qcolor(FIELD)))
            _set_family(chip, MONO_FAMILY.split(",")[0].strip().strip("'"))
            _set_pixel_size(chip, FONT_HINT)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(chip)
            cursor.setPosition(position + length)
            cursor.insertText(_CHIP_PAD, chip)
            name = f"source-mark:{host}"



            family = {} if open_data_label(url) else connector_row(host=host)
            if open_data_label(url):
                pixmap = item_mark_pixmap({"url": url, "key": host, "glyph": ""}, MARK_PX, ratio)
            elif family:
                pixmap = family_pixmap(family, MARK_PX, ratio)
            else:
                pixmap = source_mark_pixmap(host, MARK_PX, ratio)
            if resource_doc is not doc:
                resource_doc.addResource(image_kind, QUrl(name), pixmap)
            doc.addResource(image_kind, QUrl(name), pixmap)
            mark = QTextImageFormat()
            mark.setName(name)
            mark.setWidth(MARK_PX)
            mark.setHeight(MARK_PX)
            mark.setAnchor(True)
            mark.setAnchorHref(href)
            mark.setVerticalAlignment(resolve_qt_enum(QTextCharFormat, "VerticalAlignment", "AlignMiddle"))
            cursor.setPosition(position)
            cursor.insertText(_CHIP_PAD, chip)
            cursor.insertImage(mark)
            cursor.insertText(_CHIP_PAD, chip)
        cursor.endEditBlock()

    def _decorate_tables(self, start: int = 0) -> None:




        doc = self.document()
        tables = [frame for frame in _frames(doc.rootFrame())
                  if hasattr(frame, "columns") and frame.lastPosition() >= start]
        if not tables:
            return


        edit = QTextCursor(doc)
        edit.beginEditBlock()
        try:
            for frame in tables:
                fmt = QTextTableFormat(frame.format())
                fmt.setBorder(0)
                fmt.setCellPadding(_TABLE_CELL_PAD)
                fmt.setCellSpacing(0)
                fmt.setTopMargin(2)
                fmt.setBottomMargin(_PARAGRAPH_GAP)
                fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
                frame.setFormat(fmt)
                _style_table(frame, self._whole_numbers())
        finally:
            edit.endEditBlock()

    def _whole_numbers(self):

        return

    def _body_px(self) -> int:
        px = self.document().defaultFont().pixelSize()
        if px <= 0:
            px = self.fontMetrics().height() - 3
        return max(10, px)

    def _apply_body_font(self) -> None:



        font = QFont(self.font())
        px = font.pixelSize()
        if px <= 0:


            px = QFontInfo(font).pixelSize()
        font.setPixelSize(max(px, self._px))
        self.document().setDefaultFont(font)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and not self._mono:
            self._apply_body_font()
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.PaletteChange):



            self._stream = None

    def paintEvent(self, event):  # noqa: N802


        if not self._mono:
            code, quotes, rules, rows = self._panel_rects()
            if code or quotes or rules or rows:
                painter = QPainter(self.viewport())
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.setPen(QPen(_CODE_BLOCK_BORDER, 1))
                    painter.setBrush(QBrush(_CODE_BLOCK_BG))
                    for rect in code:
                        painter.drawRoundedRect(rect, _CODE_RADIUS, _CODE_RADIUS)
                    self._paint_code_heads(painter, code)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(_QUOTE_BAR))
                    for rect in quotes:
                        painter.drawRoundedRect(rect, 1.5, 1.5)
                    painter.setBrush(QBrush(_RULE))
                    for rect in rules:
                        painter.drawRect(rect)
                    painter.setBrush(QBrush(qcolor(LINE_SOFT)))
                    for rect in rows:
                        painter.drawRect(rect)
                finally:
                    painter.end()
        super().paintEvent(event)

    def _paint_code_heads(self, painter: QPainter, code: list) -> None:


        if not code:
            return
        font = QFont(self.font())
        font.setPixelSize(scale_px_length(FONT_HINT))
        painter.setFont(font)
        painter.setPen(qcolor(INK_2))
        glyph = pixmap_for(self, "lu.copy", CODE_GLYPH_PX, qcolor(INK_3))
        covered = self._code_copy.geometry() if self._code_copy is not None and self._code_copy.isVisible() else None
        for rect, name in zip(code, self._code_names):
            seat = copy_seat(rect, _CODE_HEAD)
            words = QRectF(rect.left() + _CODE_PAD, rect.top(), seat.left() - rect.left() - _CODE_PAD, _CODE_HEAD)
            painter.drawText(words, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), name)
            if covered is None or not covered.intersects(seat):
                painter.drawPixmap(seat.x() + (seat.width() - CODE_GLYPH_PX) // 2,
                                   seat.y() + (seat.height() - CODE_GLYPH_PX) // 2, glyph)

    def _cursor_state(self) -> tuple[int, int, int, int]:

        cursor = self.textCursor()
        return (cursor.anchor(), cursor.position(), self.horizontalScrollBar().value(),
                self.verticalScrollBar().value())

    def _restore_cursor(self, state: tuple[int, int, int, int]) -> None:







        anchor, position, horizontal, vertical = state
        maximum = max(0, self.document().characterCount() - 1)
        cursor = QTextCursor(self.document())
        cursor.setPosition(min(anchor, maximum))
        cursor.setPosition(min(position, maximum), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        self.horizontalScrollBar().setValue(horizontal)
        self.verticalScrollBar().setValue(vertical)

    def _panel_rects(self) -> tuple:


        doc = self.document()
        layout = doc.documentLayout()
        width = self.viewport().width()
        try:
            key = (doc.revision(), width, layout.documentSize().height())
        except Exception:  # noqa: BLE001
            key = None
        if key is not None and key == self._panels_key:
            return self._panels
        margin = doc.documentMargin()
        code, quotes, rules, names = [], [], [], []
        code_run = quote_run = None
        table_probe = QTextCursor(doc)
        block = doc.begin()
        is_code = _is_code_block(block, table_probe) if block.isValid() else False
        while block.isValid():
            fmt = block.blockFormat()
            nxt = block.next()
            next_is_code = _is_code_block(nxt, table_probe) if nxt.isValid() else False
            is_quote = (not is_code and _BLOCK_QUOTE_LEVEL is not None
                        and fmt.hasProperty(_BLOCK_QUOTE_LEVEL))
            rect = layout.blockBoundingRect(block)
            if is_code:
                if code_run is None:
                    names.append(code_name(fmt.property(_BLOCK_CODE_LANGUAGE) if _BLOCK_CODE_LANGUAGE else ""))
                top = rect.top() - (_CODE_HEAD if code_run is None else 0)
                bottom = rect.bottom() + (fmt.bottomMargin() - _PARAGRAPH_GAP
                                          if not next_is_code else 0)
                code_run = (top, bottom) if code_run is None else (code_run[0], bottom)
                if not next_is_code:
                    code.append(QRectF(margin + 0.5, code_run[0] + 0.5,
                                       max(1, width - 2 * margin - 1), code_run[1] - code_run[0]))
                    code_run = None
            elif _is_rule(block):
                y = rect.top() + rect.height() / 2.0
                rules.append(QRectF(margin, y, max(1, width - 2 * margin), 1))
            elif is_quote:
                quote_run = (rect.top(), rect.bottom()) if quote_run is None else (quote_run[0], rect.bottom())
                if not (nxt.isValid() and _BLOCK_QUOTE_LEVEL is not None
                        and nxt.blockFormat().hasProperty(_BLOCK_QUOTE_LEVEL)):
                    quotes.append(QRectF(margin + 2, quote_run[0], _QUOTE_BAR_WIDTH,
                                         quote_run[1] - quote_run[0]))
                    quote_run = None
            block = nxt
            is_code = next_is_code
        row_lines = _row_lines(doc) if doc.rootFrame().childFrames() else []
        self._panels = (code, quotes, rules, row_lines)
        self._code_names = names
        self._panels_key = key
        return self._panels

    def _code_text(self, index: int) -> str:

        lines: list[str] = []
        table_probe = QTextCursor(self.document())
        block, seen, inside = self.document().begin(), -1, False
        while block.isValid():
            is_code = _is_code_block(block, table_probe)
            if is_code and not inside:
                seen += 1
            elif inside and not is_code and seen == index:
                break
            if is_code and seen == index:
                lines.append(block.text().replace("\u2028", "\n"))
            inside = is_code
            block = block.next()
        return "\n".join(lines)

    def _place_code_copy(self, pos) -> None:

        code = [] if self._mono else self._panel_rects()[0]
        found = next((i for i, rect in enumerate(code) if rect.contains(QPointF(pos))), None)
        if found is None:
            self._hide_code_copy()
            return
        if self._code_copy is None:
            from .code_copy import CodeCopyButton
            self._code_copy = CodeCopyButton(self.viewport())
        self._code_copy.show_on(copy_seat(code[found], _CODE_HEAD), self._code_text(found))
        self.viewport().update()

    def _hide_code_copy(self) -> None:
        if self._code_copy is not None and not self._code_copy.isHidden():
            self._code_copy.hide()
            self.viewport().update()

    def mouseMoveEvent(self, event):  # noqa: N802
        super().mouseMoveEvent(event)
        if event.buttons() != Qt.MouseButton.NoButton:
            self._hide_code_copy()
            return
        self._place_code_copy(event.position() if hasattr(event, "position") else event.pos())

    def leaveEvent(self, event):  # noqa: N802
        self._hide_code_copy()
        super().leaveEvent(event)

    def _on_document_size(self, _size) -> None:
        self._sync_height()

    def _sync_height(self) -> None:
        if self._holding:
            return
        self._hide_code_copy()
        doc = self.document()
        margin = int(2 * doc.documentMargin())
        one_line = self.fontMetrics().lineSpacing() + margin
        height = int(math.ceil(doc.size().height())) + 2 * self.frameWidth()

        if _is_code_block(doc.lastBlock()):
            height += int(doc.lastBlock().blockFormat().bottomMargin())
        height = max(height, one_line)
        if height != self.height() or self.maximumHeight() != height:
            self.setFixedHeight(height)
            self.height_changed.emit(height)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._sync_height()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, self.height())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(super().sizeHint().width(), self.height())

    def wheelEvent(self, event):  # noqa: N802
        event.ignore()

    def event(self, event):  # noqa: N802

        if event.type() == QEvent.Type.ToolTip:
            event.ignore()
            return True
        return super().event(event)

    def _anchor_text(self, href: str) -> str:

        words = []
        block = self.document().begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.isValid() and fragment.charFormat().anchorHref() == href:
                    words.append(fragment.text())
                iterator += 1
            block = block.next()
        return "".join(words)

    def _confirmed(self, url: QUrl) -> bool:




        host = url.host().lower()
        shown = self._anchor_text(url.toString()[:4096]).lower()
        bare = host[4:] if host.startswith("www.") else host
        words = (word.strip(".-") for word in re.findall(r"[a-z0-9.-]+", shown))
        if (any(word == bare or word.endswith("." + bare) for word in words) or host in open_data_hosts()
                or host == "terra-lab.ai" or host.endswith(".terra-lab.ai")):
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(tr("Open this link?"))
        box.setText(tr("This link opens a page on {host}.").format(host=bare))
        box.setInformativeText(url.toString()[:2048])
        go = box.addButton(tr("Open"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        exec_dialog(box)
        if qt_deleted(box) or qt_deleted(self):
            return False
        return box.clickedButton() is go

    def _on_anchor(self, url: QUrl) -> None:
        href = url.toString()[:4096]
        self.link_activated.emit(href)
        if href.startswith(SOURCE_SCHEME):
            url = QUrl(href[len(SOURCE_SCHEME):])
        if url.scheme() in ("http", "https", "mailto") and not url.userInfo():

            if url.scheme() == "mailto" or bool(url.host()):





                from .external_links import open_email, open_external_url

                if url.scheme() == "mailto":
                    open_email(url.toString(), url.path(), self)
                elif href.startswith(SOURCE_SCHEME) or self._confirmed(url):
                    open_external_url(url.toString(), self)


class TableView(MarkdownView):









    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._header_md = ""
        self._columns: list = []
        self._col_line: list[float] = []
        self._col_word: list[float] = []
        self._col_numeric: list[bool] = []
        self._col_has_body: list[bool] = []
        self._col_max_num: list[float] = []
        self._table_whole: bool = False
        self._need = 0
        self._fits = 0
        self._wide = False
        self._hover = False
        self._drag = None
        self.horizontalScrollBar().valueChanged.connect(lambda _value: self.viewport().update())

    def set_markdown(self, text: str, final: bool = True) -> None:

        text = text or ""
        if text == self._source:
            if final:
                self._name_from_text()
            return
        if not final and self._try_append_rows(text):
            return
        self._source = text
        lines = text.splitlines()
        self._header_md = "\n".join(lines[:2]) if len(lines) >= 2 and _TABLE_RULE.match(lines[1]) else ""
        cursor_state = self._cursor_state()
        doc = self.document()


        scratch = QTextDocument()
        scratch.setDefaultFont(doc.defaultFont())
        _import_markdown(scratch, text)
        rtl_hint = None if RTL_LETTER.search(text) else False
        held, self._holding = self._holding, True
        try:
            self._decorate(rtl=rtl_hint, style_tables=False, target_doc=scratch)
            self._build_table_state(scratch)
            cursor = QTextCursor(doc)
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertFragment(QTextDocumentFragment(scratch))
        finally:
            self._holding = held
        self._sync_height()
        self._restore_cursor(cursor_state)
        if final:
            self._name_from_text()

    def _try_append_rows(self, text: str) -> bool:

        if (not self._source or not self._header_md or not self._source.endswith("\n")
                or not text.startswith(self._source)):
            return False
        tail = text[len(self._source):]
        if not tail.strip() or not tail.endswith("\n"):
            return False
        table = self._table()
        if table is None or table.rows() < 1 or len(self._col_line) != table.columns():
            return False
        tail_lines = [line for line in tail.splitlines() if line.strip()]
        if not tail_lines:
            return False
        doc = self.document()
        scratch = QTextDocument()
        scratch.setDefaultFont(doc.defaultFont())
        _import_markdown(scratch, self._header_md + "\n" + tail)
        scratch_tables = [frame for frame in _frames(scratch.rootFrame()) if hasattr(frame, "columns")]
        if len(scratch_tables) != 1:
            return False
        stable = scratch_tables[0]
        cols = table.columns()
        added = stable.rows() - 1
        if stable.columns() != cols or added != len(tail_lines) or added < 1:
            return False
        old_rows = table.rows()
        old_cols = list(self._columns)
        old_wide = self._wide
        old_numeric = list(self._col_numeric)
        old_whole = self._table_whole
        cursor_state = self._cursor_state()
        base = doc.defaultFont()
        rtl_hint = None if RTL_LETTER.search(tail) else False
        held, self._holding = self._holding, True
        try:
            cursor = QTextCursor(doc)
            cursor.beginEditBlock()
            try:
                table.appendRows(added)
                for row_offset in range(added):
                    for col in range(cols):
                        dst_cursor = _cell_cursor(table.cellAt(old_rows + row_offset, col))
                        src_cursor = _cell_cursor(stable.cellAt(1 + row_offset, col))
                        dst_cursor.insertFragment(QTextDocumentFragment(src_cursor))
                start_pos = table.cellAt(old_rows, 0).firstCursorPosition().position()
                self._decorate(start=start_pos, rtl=rtl_hint, style_tables=False)
                metrics_cache: dict = {}
                for col in range(cols):
                    for row in range(old_rows, old_rows + added):
                        line, word, cell_text = _cell_widths(table.cellAt(row, col), base, metrics_cache)
                        if line > self._col_line[col]:
                            self._col_line[col] = line
                        if word > self._col_word[col]:
                            self._col_word[col] = word
                        if cell_text:
                            if not self._col_has_body[col]:
                                self._col_has_body[col] = True
                                self._col_numeric[col] = bool(_NUMERIC_CELL.match(cell_text))
                            elif self._col_numeric[col] and not _NUMERIC_CELL.match(cell_text):
                                self._col_numeric[col] = False
                            if line > self._col_max_num[col]:
                                self._col_max_num[col] = line
                self._columns_from_stats()
                wide = self._fits > self.viewport().width()
                self._wide = wide
                whole = self._effective_whole(wide)
                self._table_whole = whole
                _apply_table_constraints(table, self, wide)
                changed_cols = [col for col in range(cols)
                                if self._col_numeric[col] != old_numeric[col]
                                or (whole != old_whole and self._col_numeric[col])]
                if changed_cols:
                    _style_table_range(table, 0, old_rows, self._col_numeric, whole, cols_filter=changed_cols)
                _style_table_range(table, old_rows, old_rows + added, self._col_numeric, whole)
                if wide and (not old_wide or self._columns != old_cols):
                    self.horizontalScrollBar().setValue(self.horizontalScrollBar().value())
            finally:
                cursor.endEditBlock()
        finally:
            self._holding = held
        self._source = text
        self._sync_height()
        self._restore_cursor(cursor_state)
        self.viewport().update()
        return True

    def _effective_whole(self, wide: bool) -> bool:
        if wide:
            return True
        numbers_px = sum(
            self._col_max_num[col] + 2 * _TABLE_CELL_PAD + 2
            for col, is_num in enumerate(self._col_numeric)
            if is_num and self._col_has_body[col]
        )
        return numbers_px + _WORDS_MIN_PX * self._col_numeric.count(False) <= _NARROW_TEXT_PX

    def _columns_from_stats(self) -> None:
        cols = len(self._col_line)
        pad = 2 * _TABLE_CELL_PAD + 2
        margin = int(2 * self.document().documentMargin())
        need = fits = margin
        columns = []
        for col in range(cols):
            line = self._col_line[col]
            word = self._col_word[col]
            is_num = self._col_numeric[col] and self._col_has_body[col]
            if is_num:
                width = least = max(word, self._col_max_num[col])
            else:
                least = max(word, min(line, _WORDS_MIN_PX))
                width = max(min(line, _TABLE_COLUMN_CAP), least)
            col_px = int(math.ceil(width)) + pad
            columns.append(col_px)
            need += col_px
            fits += int(math.ceil(least)) + pad
        self._columns, self._need, self._fits = columns, need, fits

    def _build_table_state(self, target_doc=None) -> None:
        doc = target_doc if target_doc is not None else self.document()
        table = next((frame for frame in _frames(doc.rootFrame()) if hasattr(frame, "columns")), None)
        self._columns, self._need, self._fits = [], 0, 0
        self._col_line, self._col_word, self._col_numeric, self._col_has_body, self._col_max_num = [], [], [], [], []
        if table is None or table.rows() < 1:
            self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
            return
        rows, cols = table.rows(), table.columns()
        _style_table_header(table)
        base = doc.defaultFont()
        metrics_cache: dict = {}
        self._col_line = [0.0] * cols
        self._col_word = [0.0] * cols
        self._col_has_body = [False] * cols
        self._col_numeric = [True] * cols
        self._col_max_num = [0.0] * cols
        sample_rows = min(rows, _TABLE_MEASURE_ROW_CAP)
        for col in range(cols):
            for row in range(sample_rows):
                line, word, cell_text = _cell_widths(table.cellAt(row, col), base, metrics_cache)
                if line > self._col_line[col]:
                    self._col_line[col] = line
                if word > self._col_word[col]:
                    self._col_word[col] = word
                if row >= 1 and cell_text:
                    self._col_has_body[col] = True
                    if self._col_numeric[col] and not _NUMERIC_CELL.match(cell_text):
                        self._col_numeric[col] = False
                    if line > self._col_max_num[col]:
                        self._col_max_num[col] = line
        for col in range(cols):
            if not self._col_has_body[col]:
                self._col_numeric[col] = False
        self._columns_from_stats()
        wide = self._fits > self.viewport().width()
        self._wide = wide
        whole = self._effective_whole(wide)
        self._table_whole = whole
        _apply_table_constraints(table, self, wide)
        _style_table_range(table, 0, rows, self._col_numeric, whole)

    def _whole_numbers(self):

        return True if self._wide else None

    def _table(self):
        return next((frame for frame in _frames(self.document().rootFrame()) if hasattr(frame, "columns")), None)

    def _measure(self) -> None:
        table = self._table()
        self._columns, self._need, self._fits = [], 0, 0
        if table is None or table.rows() < 1:
            return
        base = self.document().defaultFont()
        pad = 2 * _TABLE_CELL_PAD + 2
        margin = int(2 * self.document().documentMargin())
        need = fits = margin
        metrics_cache: dict = {}
        sample_rows = min(table.rows(), _TABLE_MEASURE_ROW_CAP)
        for col in range(table.columns()):
            cells = [_cell_widths(table.cellAt(row, col), base, metrics_cache) for row in range(sample_rows)]
            line = max(cell[0] for cell in cells)
            word = max(cell[1] for cell in cells)
            body = [cell for cell in cells[1:] if cell[2]]
            if body and all(_NUMERIC_CELL.match(cell[2]) for cell in body):
                width = least = max(word, max(cell[0] for cell in body))
            else:

                least = max(word, min(line, _WORDS_MIN_PX))
                width = max(min(line, _TABLE_COLUMN_CAP), least)
            self._columns.append(int(math.ceil(width)) + pad)
            need += self._columns[-1]
            fits += int(math.ceil(least)) + pad
        self._need, self._fits = need, fits

    def _fit(self, force: bool = False) -> None:
        table = self._table()
        if table is None:
            self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
            return
        wide = self._fits > self.viewport().width()
        if wide == self._wide and not force:
            return
        restyle = wide != self._wide or not force
        self._wide = wide
        held, self._holding = self._holding, True
        try:
            edit = QTextCursor(self.document())
            edit.beginEditBlock()
            _apply_table_constraints(table, self, wide)
            if restyle:
                _style_table(table, whole_numbers=True if wide else None)
            edit.endEditBlock()
        finally:
            self._holding = held
        self._sync_height()
        self.viewport().update()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def wheelEvent(self, event):  # noqa: N802
        delta = event.angleDelta()
        step = delta.x() if abs(delta.x()) > abs(delta.y()) else (
            delta.y() if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0)
        if not self._wide or not step:
            event.ignore()
            return
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - int(step / 2))
        event.accept()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self.viewport().update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.viewport().update()
        super().leaveEvent(event)

    def _thumb(self):

        table = self._table()
        bar = self.horizontalScrollBar()
        if not self._wide or table is None or bar.maximum() <= 0:
            return None
        box = self.document().documentLayout().frameBoundingRect(table)
        width = self.viewport().width()
        margin = self.document().documentMargin()
        track = QRectF(margin, box.bottom() - _PARAGRAPH_GAP + 4 - self.verticalScrollBar().value(),
                       max(1.0, width - 2 * margin), _TABLE_BAR_PX)
        size = max(24.0, track.width() * width / float(width + bar.maximum()))
        left = track.left() + (track.width() - size) * bar.value() / float(bar.maximum())
        return track, QRectF(left, track.top(), size, _TABLE_BAR_PX)

    def _on_bar(self, pos) -> bool:
        thumb = self._thumb()
        return thumb is not None and thumb[0].adjusted(0, -5, 0, 5).contains(QPointF(pos))

    def _drag_to(self, x: float) -> None:
        track, thumb = self._thumb()
        room = track.width() - thumb.width()
        bar = self.horizontalScrollBar()
        if room > 0:
            bar.setValue(int(round((x - self._drag - track.left()) / room * bar.maximum())))

    def mousePressEvent(self, event):  # noqa: N802
        pos = event.position() if hasattr(event, "position") else event.pos()
        if event.button() == Qt.MouseButton.LeftButton and self._on_bar(pos):
            thumb = self._thumb()[1]

            self._drag = pos.x() - thumb.left() if thumb.left() <= pos.x() <= thumb.right() else thumb.width() / 2
            self._drag_to(pos.x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag is not None:
            pos = event.position() if hasattr(event, "position") else event.pos()
            self._drag_to(pos.x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _panel_rects(self) -> tuple:
        code, quotes, rules, rows = super()._panel_rects()
        shift = self.horizontalScrollBar().value()
        return code, quotes, rules, [rect.translated(-shift, 0) for rect in rows] if shift else rows

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        thumb = self._thumb()
        if thumb is None:
            return
        track, handle = thumb
        bar = self.horizontalScrollBar()
        width = self.viewport().width()
        painter = QPainter(self.viewport())
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            ground = qcolor(PAGE)
            clear = QColor(ground)
            clear.setAlpha(0)
            table = self._table()
            box = self.document().documentLayout().frameBoundingRect(table)
            top = box.top() + table.format().topMargin() - self.verticalScrollBar().value()
            band = QRectF(0, top, width, track.top() - 4 - top)
            for shown, x0, x1 in ((bar.value() < bar.maximum(), width - _TABLE_FADE_PX, width),
                                  (bar.value() > 0, _TABLE_FADE_PX, 0)):
                if shown:
                    fade = QLinearGradient(QPointF(x0, 0), QPointF(x1, 0))
                    fade.setColorAt(0, clear)
                    fade.setColorAt(1, ground)
                    painter.fillRect(QRectF(min(x0, x1), band.top(), _TABLE_FADE_PX, band.height()), QBrush(fade))
            if self._hover or self._drag is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(qcolor(INK_3 if self._drag is not None else LINE_STRONG)))
                painter.drawRoundedRect(handle, _TABLE_BAR_PX / 2, _TABLE_BAR_PX / 2)
        finally:
            painter.end()


def _line_height_type(name: str, fallback: int) -> int:






    return qt_enum_int(QTextBlockFormat, "LineHeightTypes", name, fallback)


def _proportional_height() -> int:
    return _line_height_type("ProportionalHeight", 1)


def _fixed_height() -> int:
    return _line_height_type("FixedHeight", 2)


def _weight(bold: bool):

    if bold:
        return resolve_qt_enum(QFont, "Weight", "Bold")
    return resolve_qt_enum(QFont, "Weight", "DemiBold")


def _fixed_font() -> QFont:
    fixed = resolve_qt_enum(QFontDatabase, "SystemFont", "FixedFont")
    return QFontDatabase.systemFont(fixed)


def _set_pixel_size(fmt: QTextCharFormat, px: int) -> None:

    if _FONT_PIXEL_SIZE is not None:
        fmt.setProperty(_FONT_PIXEL_SIZE, int(px))
    else:
        fmt.setFontPointSize(int(px) * 0.75)


def _set_family(fmt: QTextCharFormat, family: str) -> None:
    fmt.setFontFamilies([family])


_CODE_NAMES = {
    "py": "Python", "python": "Python", "python3": "Python", "pyqgis": "PyQGIS", "sql": "SQL", "json": "JSON",
    "geojson": "GeoJSON", "xml": "XML", "html": "HTML", "css": "CSS", "csv": "CSV", "wkt": "WKT", "r": "R",
    "yaml": "YAML", "yml": "YAML", "js": "JavaScript", "javascript": "JavaScript", "bash": "Bash", "sh": "Shell",
    "powershell": "PowerShell", "text": "", "txt": "", "plaintext": "",
}


def code_name(language) -> str:

    tag = str(language or "").strip()
    return _CODE_NAMES.get(tag.lower(), tag[:1].upper() + tag[1:])


def copy_seat(rect: QRectF, head: int) -> QRect:

    return QRect(int(rect.right()) - HIT_PX - 4, int(rect.top()) + (head - HIT_PX) // 2, HIT_PX, HIT_PX)


def _is_fenced(fmt) -> bool:

    return any(tag is not None and fmt.hasProperty(tag) for tag in (_BLOCK_CODE_LANGUAGE, _BLOCK_CODE_FENCE))


def _is_code_block(block, table_probe: QTextCursor | None = None) -> bool:


    if not block.isValid():
        return False
    fmt = block.blockFormat()
    tagged = bool(fmt.nonBreakableLines() or _is_fenced(fmt))

    if tagged:
        if table_probe is not None:
            table_probe.setPosition(block.position())
            in_table = table_probe.currentTable() is not None
        else:
            in_table = QTextCursor(block).currentTable() is not None
        if in_table:
            return False
    if tagged and not block.text():
        nxt = block.next()
        if not nxt.isValid():
            return False
        nxt_fmt = nxt.blockFormat()
        return bool(nxt_fmt.nonBreakableLines() or _is_fenced(nxt_fmt))
    return tagged


def _is_rule(block) -> bool:



    return _HR_WIDTH is not None and block.blockFormat().hasProperty(_HR_WIDTH)


def _is_filler(block) -> bool:


    return not block.text() and block.textList() is None and not _is_rule(block)


def _apply_table_constraints(table, view: TableView, wide: bool) -> None:
    fmt = QTextTableFormat(table.format())
    fmt.setBorder(0)
    fmt.setCellPadding(_TABLE_CELL_PAD)
    fmt.setCellSpacing(0)
    fmt.setTopMargin(2)
    fmt.setBottomMargin(_PARAGRAPH_GAP)
    if wide:
        fmt.setColumnWidthConstraints(
            [QTextLength(QTextLength.Type.FixedLength, width) for width in view._columns])
        fmt.setWidth(QTextLength(QTextLength.Type.FixedLength,
                                 view._need - 2 * view.document().documentMargin()))
        view.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth)
        if view.lineWrapColumnOrWidth() != view._need:
            view.setLineWrapColumnOrWidth(view._need)
    else:
        fmt.setColumnWidthConstraints([])
        fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        view.horizontalScrollBar().setValue(0)
    table.setFormat(fmt)


def _style_table_header(table) -> None:
    cols = table.columns()
    if table.rows() <= 0 or cols <= 0:
        return
    head_chars = QTextCharFormat()
    _set_pixel_size(head_chars, FONT_HINT)
    head_chars.setFontWeight(_weight(False))
    head_chars.setForeground(QBrush(qcolor(INK_2)))
    for col in range(cols):
        cell = table.cellAt(0, col)
        cell_format = cell.format()
        cell_format.setBackground(QBrush(qcolor(INSET)))
        cell.setFormat(cell_format)
        _cell_cursor(cell).mergeCharFormat(head_chars)


def _style_table_range(
    table,
    start_row: int,
    end_row: int,
    numeric: list[bool],
    whole: bool,
    cols_filter=None,
) -> None:
    right = resolve_qt_enum(Qt, "AlignmentFlag", "AlignRight")
    left = resolve_qt_enum(Qt, "AlignmentFlag", "AlignLeft")
    figures = QTextCharFormat()
    tabular = _tabular_figures(figures)
    cols = cols_filter if cols_filter is not None else range(table.columns())
    for col in cols:
        is_num = numeric[col]
        body_fmt = QTextBlockFormat()
        body_fmt.setAlignment(right if is_num else left)
        body_fmt.setNonBreakableLines(bool(whole and is_num))
        for row in range(start_row, end_row):
            cell = table.cellAt(row, col)
            cursor = _cell_cursor(cell)
            if row == 0:
                hf = QTextBlockFormat()
                hf.setAlignment(right if is_num else left)
                cursor.mergeBlockFormat(hf)
                continue
            if is_num and tabular:
                cursor.mergeCharFormat(figures)
            cursor.mergeBlockFormat(body_fmt)


def _style_table(table, whole_numbers: bool | None = None) -> None:



    rows, cols = table.rows(), table.columns()
    if rows <= 0 or cols <= 0:
        return
    numeric = []
    max_num = []
    metrics = QFontMetricsF(table.document().defaultFont())
    for col in range(cols):
        body = [_cell_text(table.cellAt(row, col)) for row in range(1, rows)]
        non_empty = [text for text in body if text]
        is_num = bool(non_empty) and all(_NUMERIC_CELL.match(text) for text in non_empty)
        numeric.append(is_num)
        max_num.append(max((metrics.horizontalAdvance(t) for t in non_empty), default=0.0) if is_num else 0.0)
    _style_table_header(table)
    numbers_px = sum(max_num[col] + 2 * _TABLE_CELL_PAD + 2 for col in range(cols) if numeric[col])
    whole = numbers_px + _WORDS_MIN_PX * numeric.count(False) <= _NARROW_TEXT_PX
    if whole_numbers is not None:
        whole = whole_numbers
    right = resolve_qt_enum(Qt, "AlignmentFlag", "AlignRight")
    for col in range(cols):
        if numeric[col]:
            header_cursor = _cell_cursor(table.cellAt(0, col))
            hf = QTextBlockFormat()
            hf.setAlignment(right)
            header_cursor.mergeBlockFormat(hf)
    _style_table_range(table, 1, rows, numeric, whole)


def _cell_cursor(cell) -> QTextCursor:
    cursor = cell.firstCursorPosition()
    cursor.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
    return cursor


def _cell_text(cell) -> str:
    return _cell_cursor(cell).selectedText().strip()


_WORD = re.compile(r"[^\s-]+-?")


def _cell_widths(cell, base: QFont, metrics_cache: dict | None = None) -> tuple:



    line = word = 0.0
    texts = []
    block = cell.firstCursorPosition().block()
    last = cell.lastCursorPosition().block().blockNumber()
    while block.isValid() and block.blockNumber() <= last:
        width = 0.0
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid():
                fmt = fragment.charFormat()
                text = fragment.text()
                texts.append(text)
                if fmt.isImageFormat():
                    width += fmt.toImageFormat().width() * len(text)
                else:

                    resolved = fmt.font().resolve(base)
                    if metrics_cache is not None:
                        key = (resolved.family(), resolved.pixelSize(), resolved.pointSizeF(),
                               resolved.weight(), resolved.italic())
                        metrics = metrics_cache.get(key)
                        if metrics is None:
                            metrics = QFontMetricsF(resolved)
                            metrics_cache[key] = metrics
                    else:
                        metrics = QFontMetricsF(resolved)
                    width += metrics.horizontalAdvance(text)
                    word = max([word] + [metrics.horizontalAdvance(w) for w in _WORD.findall(text)])
            it += 1
        line = max(line, width)
        texts.append(" ")
        block = block.next()
    return line, word, "".join(texts).strip()


def _tabular_figures(fmt: QTextCharFormat) -> bool:


    tag = getattr(QFont, "Tag", None)
    font = QFont()
    if tag is None or not hasattr(font, "setFeature"):
        return False
    try:
        font.setFeature(tag("tnum"), 1)
        fmt.setFont(font, QTextCharFormat.FontPropertiesInheritanceBehavior.FontPropertiesSpecifiedOnly)
    except (TypeError, AttributeError, ValueError):
        return False
    return True


def _row_lines(doc) -> list:

    layout = doc.documentLayout()
    lines = []
    for table in _frames(doc.rootFrame()):
        if not hasattr(table, "columns") or table.rows() < 2:
            continue
        box = layout.frameBoundingRect(table)
        for row in range(1, table.rows()):
            top = min(layout.blockBoundingRect(table.cellAt(row, col).firstCursorPosition().block()).top()
                      for col in range(table.columns()))
            lines.append(QRectF(box.left(), top - _TABLE_CELL_PAD - 0.5, max(1.0, box.width()), 1))
    return lines


def _frames(frame):

    for child in frame.childFrames():
        yield child
        yield from _frames(child)


_MAX_MARKDOWN_CHARS = 256 * 1024
_TABLE_MEASURE_ROW_CAP = 500


def _import_markdown(doc, text: str) -> None:

    if len(text) > _MAX_MARKDOWN_CHARS:
        doc.setPlainText(text[:_MAX_MARKDOWN_CHARS] + "\n...")
        return
    if _MARKDOWN_FEATURES is None:
        doc.setMarkdown(soft_breaks(text))
    else:
        doc.setMarkdown(soft_breaks(text), _MARKDOWN_FEATURES)


_END = resolve_qt_enum(QTextCursor, "MoveOperation", "End")
_FENCE_LINE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
_ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_TABLE_RULE = re.compile(r"^ {0,3}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")




_LINK_REF_DEF = re.compile(r"^ {0,3}\[[^\[\]]+\]:\s*\S")



def split_tables(text: str) -> list:





    lines = (text or "").split("\n")
    parts: list = []
    prose: list = []
    fence = None
    i = 0
    while i < len(lines):
        line = lines[i]
        match = _FENCE_LINE.match(line)
        if fence is not None:
            if match and match.group(2)[0] == fence[0] and len(match.group(2)) >= len(fence) \
                    and not match.group(3).strip():
                fence = None
        elif match:
            fence = match.group(2)
        elif ("|" in line and line[:1].strip() and i + 1 < len(lines) and "-" in lines[i + 1]
              and _TABLE_RULE.match(lines[i + 1])
              and (not prose or not prose[-1].strip() or _ATX_HEADING.match(prose[-1]))):
            end = i + 2
            while end < len(lines) and lines[end].strip():
                end += 1
            if prose:
                parts.append(("md", "\n".join(prose)))
                prose = []
            parts.append(("table", "\n".join(lines[i:end])))
            i = end
            continue
        if prose or line.strip() or not parts or parts[-1][0] != "table":


            prose.append(line)
        i += 1
    if prose or not parts:
        parts.append(("md", "\n".join(prose)))
    return parts

class _Stream:



    def __init__(self):
        self.text = ""
        self.has_rtl = False
        self.cuts = _StreamCuts()
        self.stable = 0
        self.stable_pos = 0
        self.context = (0, 0)
        self.context_mark = None
        self.broken = False

    def close_at(self, offset: int, doc) -> None:
        self.context = (self.cuts.before(offset), offset)
        self.context_mark = None
        self.stable = offset
        self.stable_pos = doc.characterCount() - 1


class _StreamCuts:

















    def __init__(self):
        self.offsets: list[int] = []
        self.stuck = False
        self._read = 0
        self._prev = "start"
        self._fence = None
        self._toggle = False
        self._list = False
        self._pipe = False
        self._table = False

    def last(self) -> int:
        return self.offsets[-1] if self.offsets else 0

    def before(self, offset: int) -> int:
        index = bisect.bisect_left(self.offsets, offset)
        return self.offsets[index - 1] if index > 0 else 0

    def pending_ref_def(self, text: str) -> bool:





        return self._fence is None and bool(_LINK_REF_DEF.match(text[self._read:]))

    def feed(self, text: str) -> None:
        pos = self._read
        while not self.stuck:
            end = text.find("\n", pos)
            if end < 0:
                break
            self._line(text[pos:end], pos)
            pos = end + 1
        self._read = pos

    def _line(self, line: str, offset: int) -> None:
        stripped = line.strip()
        toggles = stripped.startswith("```") or stripped.startswith("~~~")
        if self._fence is not None:
            marker, length, indent = self._fence
            if toggles:
                self._toggle = not self._toggle
            match = _FENCE_LINE.match(line)
            if (match and match.group(2)[0] == marker and len(match.group(2)) >= length
                    and not match.group(3).strip()):
                self._fence = None



                self._prev = "fence_close" if not indent and not self._list else "text"
            elif stripped and len(line) - len(line.lstrip(" ")) < indent:
                self.stuck = True
            return
        if stripped and not self._toggle and line[0] not in " \t" and (
                (self._prev == "blank" and not (self._list and _LIST_ITEM.match(line)))
                or self._prev in ("heading", "fence_close")
                or (self._prev == "text" and not self._table and line[0] == "#"
                    and _ATX_HEADING.match(line))):
            self.offsets.append(offset)
            self._list = False
        if toggles:
            self._toggle = not self._toggle
        if not stripped:
            self._prev = "blank"
            self._pipe = self._table = False
            return
        if _LINK_REF_DEF.match(line):
            self.stuck = True
            return
        match = _FENCE_LINE.match(line)
        if match and not (match.group(2)[0] == "`" and "`" in match.group(3)):
            if self._table:
                self.stuck = True
                return
            self._fence = (match.group(2)[0], len(match.group(2)), len(match.group(1)))
            self._prev = "fence_open"
            return
        if _ATX_HEADING.match(line):
            if self._table:
                self.stuck = True
                return
            self._prev = "heading" if line[0] == "#" else "text"
            return
        if self._pipe and _TABLE_RULE.match(line):
            self._table = True
        if "|" in line:
            self._pipe = True
        if _LIST_ITEM.match(line):
            self._list = True
        self._prev = "text"


_LIST_OR_HEADING = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|#{1,6}\s|>|\|)")


def soft_breaks(text: str) -> str:






    out, in_fence = [], False
    lines = text.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            out.append(line)
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        joinable = (not in_fence and stripped and nxt.strip()
                    and not _LIST_OR_HEADING.match(line)
                    and not _LIST_OR_HEADING.match(nxt)
                    and not line.endswith("  ") and not line.endswith("\\"))
        out.append(line + "  " if joinable else line)
    return "\n".join(out)
