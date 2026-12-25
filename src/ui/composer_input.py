# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







































from __future__ import annotations

import re
import sys

from qgis.PyQt.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
    QTextLayout,
    QTextOption,
)
from qgis.PyQt.QtWidgets import QDockWidget, QFrame, QPlainTextEdit, QWidget

from ..core import skills
from . import tokens
from .icons import has_glyph, icon_for
from .layer_icons import follows_layers, layer_name
from .mention_search import (
    FILES,
    LAYER,
    PLUGIN,
    SKILL,
    SKILL_GLYPH,
    SOURCE,
    TOOL,
    layer_rows,
    sheet_rows,
    skill_rows,
    source_rows,
    tool_rows,
)
from .mention_sheet import MentionSheet, popup_keys
from .shared import utf16_len
from .slash_commands import COMMAND, slash_rows, slash_word
from .style import (
    _SCROLL_AREA_QSS,
    ACCENT_INK,
    ACCENT_TINT,
    DARK_UI,
    HOVER,
    INK,
    INK_3,
    LINE_STRONG,
    RED,
    RED_TINT,
    accent_color,
    medium_font_weight,
    qcolor,
)
from .widgets import placeholder_ink

_KEY = "Tab"








_PASTE_SEPARATORS = str.maketrans({"\u2029": "\n", "\u2028": "\n", "\u00a0": " "})
_PASTE_NEWLINES = re.compile(r"\r\n?")
_PASTE_BULLETS = re.compile(r"^[ \t]*[•‣▪○◦⁃⁌⁍∙][ \t]*", re.MULTILINE)
_PASTE_TRAILING_SPACE = re.compile(r"[ \t]+$", re.MULTILINE)
_PASTE_BLANK_RUN = re.compile(r"\n{3,}")

MIN_LINES = 1



MAX_LINES = 8
MAX_SHARE = 0.4




_CHIP_KIND = QTextFormat.Property.UserProperty + 1
_CHIP_VALUE = QTextFormat.Property.UserProperty + 2
_CHIP_LABEL = QTextFormat.Property.UserProperty + 3
_CHIP_GLYPH_NAME = QTextFormat.Property.UserProperty + 4
_CHIP_TONE = QTextFormat.Property.UserProperty + 5

_CHIP_PAD_LEFT = 5
_CHIP_PAD_RIGHT = 6
_CHIP_PAD_Y = 1.0
_CHIP_RADIUS = 7.0
_CHIP_GLYPH = 13


def _chip_palette(kind: str, tone: str = "", stale: bool = False) -> tuple[QColor, QColor, QColor]:

    border_alpha = 52 if DARK_UI else 32
    if stale:
        ink = qcolor(RED)
        border = QColor(ink)
        border.setAlpha(68 if DARK_UI else 48)
        return qcolor(RED_TINT), border, ink
    tags = tokens.TAGS_DARK if DARK_UI else tokens.TAGS_LIGHT
    if kind == TOOL:
        ground, fg = tags.get(tone or "purple") or tags["purple"]
        ink = qcolor(fg)
        border = QColor(ink)
        border.setAlpha(border_alpha)
        return qcolor(ground), border, ink
    if kind == SOURCE:
        ground, fg = tags["info"]
        ink = qcolor(fg)
        border = QColor(ink)
        border.setAlpha(border_alpha)
        return qcolor(ground), border, ink
    if kind == PLUGIN:
        ground, fg = tags["neutral"]
        ink = qcolor(fg)
        border = QColor(ink)
        border.setAlpha(46 if DARK_UI else 30)
        return qcolor(ground), border, ink
    ink = qcolor(ACCENT_INK)
    border = QColor(ink)
    border.setAlpha(border_alpha)
    return qcolor(ACCENT_TINT), border, ink



_CHIP_GLYPH_ROOM = _CHIP_GLYPH + 5

EMPTY_CHAT_LINES = 1





_SPREADSHEET_FORMATS = ('value="Csv"', 'value="XML Spreadsheet"', 'value="Biff')


def _before_cursor(cursor: QTextCursor) -> str:
    before = QTextCursor(cursor)
    before.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
    return before.selectedText()


def _chips_in(document, text: str, offset: int = 0) -> list[tuple]:

    cursor = QTextCursor(document)
    spans: list[tuple] = []
    pos = 0
    while True:
        at = text.find("@", pos)
        if at < 0:
            break
        offset += utf16_len(text[pos:at])
        cursor.setPosition(offset + 1)
        fmt = cursor.charFormat()
        value = str(fmt.property(_CHIP_VALUE) or "")
        start = offset
        offset += 1
        pos = at + 1
        if not value:
            continue
        while pos < len(text):
            units = 2 if ord(text[pos]) > 0xffff else 1
            cursor.setPosition(offset + units)
            if str(cursor.charFormat().property(_CHIP_VALUE) or "") != value:
                break
            offset += units
            pos += 1
        spans.append((start, offset, str(fmt.property(_CHIP_KIND) or ""), value,
                      str(fmt.property(_CHIP_LABEL) or ""), str(fmt.property(_CHIP_GLYPH_NAME) or ""),
                      str(fmt.property(_CHIP_TONE) or "")))
    return spans


class _StaleMarks(QSyntaxHighlighter):




    def __init__(self, box: ComposerInput):
        super().__init__(box.document())
        self._box = box
        self._ink = QTextCharFormat()
        self._ink.setForeground(qcolor(RED))

    def highlightBlock(self, text):  # noqa: N802
        stale = self._box._stale
        if not stale or "@" not in text:
            return
        block = self.currentBlock()
        for start, end, _kind, value, label, _glyph, _tone in _chips_in(block.document(), text, block.position()):
            if (value, label) not in stale:
                continue
            at = start - block.position()

            mark = QTextCursor(block.document())
            mark.setPosition(start + 1)
            skip = 1 if mark.charFormat().foreground().color().alpha() == 0 else 0
            self.setFormat(at + skip, end - start - skip, self._ink)


def _is_spreadsheet_copy(source) -> bool:

    try:
        if not source.hasText() or not source.text().strip():
            return False
        return any(mark in fmt for fmt in source.formats() for mark in _SPREADSHEET_FORMATS)
    except (AttributeError, RuntimeError, TypeError):
        return False


class ComposerInput(QPlainTextEdit):






    submitted = pyqtSignal()
    mentions_changed = pyqtSignal()
    command_picked = pyqtSignal(str)
    stale_changed = pyqtSignal()
    files_requested = pyqtSignal()
    recall_requested = pyqtSignal()
    height_changed = pyqtSignal()
    image_pasted = pyqtSignal(object)
    paths_pasted = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("composerInput")
        self.setAccessibleName(self.tr("Message AI Agent"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(False)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(4)



        self._min_lines = MIN_LINES

        self._ghost = ""
        self._ghost_key_hot = False
        self._ghost_cache: tuple = ((), None)


        self._send_on_modifier = False
        self._provider = None
        self._command_provider = None
        self._slash: tuple | None = None


        self._anchor: QWidget | None = None


        self._mode = "@"


        self._spans: list[tuple] = []
        self._has_chips = False

        self._stale: dict[tuple, str | None] = {}
        self._stale_marks = _StaleMarks(self)
        follows_layers(self)
        self._plugins: list | None = None
        self._tools: list | None = None
        self._local_country: str | None = None






        self._candidates: list | None = None
        self._sheet_candidates: list | None = None
        self._visible_ids: set | None = None
        self._sheet = MentionSheet(self)
        self._sheet.picked.connect(self._insert_mention)

        self._height_host: QWidget | None = None


        self.paste_taker = None
        self.undo_paste = None
        self._raw_paste = False

        self.textChanged.connect(self._sync_height)
        self.textChanged.connect(self._sync_spans)
        self._sync_height()

    def set_mention_provider(self, provider) -> None:

        self._provider = provider if callable(provider) else None
        self._candidates = None
        self._sheet_candidates = None
        self._visible_ids = None

    def set_command_provider(self, provider) -> None:

        self._command_provider = provider if callable(provider) else None

    def set_sheet_anchor(self, widget: QWidget | None) -> None:

        self._anchor = widget


    def sheet(self) -> MentionSheet:
        return self._sheet

    def _connectors(self) -> list:

        try:
            from ..core.served_state import get_connectors

            return get_connectors()
        except Exception:  # noqa: BLE001
            return []

    def _plugin_candidates(self) -> list:











        if self._plugins is not None:
            return self._plugins
        try:
            from ..core.qgis_plugins import drivable_plugins

            self._plugins = drivable_plugins()
        except Exception:  # noqa: BLE001
            self._plugins = []
        return self._plugins

    def _visible_layer_ids(self) -> set:

        try:
            from qgis.core import QgsProject

            root = QgsProject.instance().layerTreeRoot()
            return {str(node.layerId()) for node in root.findLayers() if node.isVisible()}
        except Exception:  # noqa: BLE001
            return set()

    def _visible_once(self) -> set:

        if self._visible_ids is None:
            self._visible_ids = self._visible_layer_ids()
        return self._visible_ids

    def _tool_candidates(self) -> list:

        if self._tools is not None:
            return self._tools
        try:
            from ..core import catalog

            self._tools = catalog.capabilities()
        except Exception:  # noqa: BLE001
            self._tools = []
        return self._tools

    def _local_country_once(self) -> str:
        if self._local_country is not None:
            return self._local_country
        try:
            from ..core.source_rows import user_place

            self._local_country = str(user_place()[0] or "")
        except Exception:  # noqa: BLE001
            self._local_country = ""
        return self._local_country

    def _refresh_mentions(self, word: str = "") -> None:

        if self._candidates is None:
            self._candidates = self._ask(self._provider) if self._provider is not None else []
        items = self._candidates
        if self._mode == LAYER:
            self._sheet.set_rows(layer_rows(word, items, self._visible_once()))
            return
        if self._sheet_candidates is None:
            connectors = self._connectors() if self._provider is not None else []
            self._sheet_candidates = [*items, *skill_rows(self._ask(skills.mine)),
                                    *source_rows(connectors, self._local_country_once()),
                                    *tool_rows(self._tool_candidates())]
        rows = sheet_rows(word, self._sheet_candidates, None, self._plugin_candidates() if word else [],
                          {"layers": self.tr("Layers"),
                           "skills": self.tr("Skills"),
                           "tools": self.tr("Tools"),
                           "sources": self.tr("Data sources"),
                           "plugins": self.tr("QGIS plugins"),
                           "hint": self.tr("Type to find more")},
                          self._visible_once())
        self._sheet.set_rows(rows)

    @staticmethod
    def _ask(provider) -> list:
        try:
            result = provider() or []
            return result if isinstance(result, list) else list(result)[:1000]
        except Exception:  # noqa: BLE001
            return []

    def begin_mention(self, mode: str = "@") -> None:

        self._mode = mode
        self._plugins = None
        self._tools = None
        self._local_country = None
        self._candidates = None
        self._visible_ids = None
        self._sheet_candidates = None
        cursor = self.textCursor()
        cursor.setCharFormat(QTextCharFormat())
        before = _before_cursor(cursor)
        text = "@" if (not before or before[-1].isspace()) else " @"
        cursor.insertText(text, QTextCharFormat())
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_completion(pop=True)

    def has_layers(self) -> bool:






        items = self._ask(self._provider) if self._provider is not None else []
        return any(isinstance(i, dict) and i.get("kind") == LAYER for i in items or [])

    def begin_layer_mention(self) -> None:

        self.begin_mention(LAYER)

    def _mention_prefix(self):

        return self._trigger_prefix("@")

    def _trigger_prefix(self, trigger: str):

        cursor = self.textCursor()
        before = _before_cursor(cursor)
        at = before.rfind(trigger)
        if at < 0:
            return None
        if at > 0 and not before[at - 1].isspace():
            return None
        word = before[at + 1:]
        if any(ch.isspace() for ch in word):
            return None
        return cursor.position() - utf16_len(word) - 1, word

    def _slash_prefix(self):

        if self._command_provider is None or self.textCursor().hasSelection():
            return None
        cursor = QTextCursor(self.document())
        cursor.setPosition(self.textCursor().position(), QTextCursor.MoveMode.KeepAnchor)
        word = slash_word(cursor.selectedText())
        return None if word is None else (0, word)

    def _refresh_commands(self, word: str) -> None:
        if self._slash is None:
            self._slash = (self._ask(self._command_provider), skill_rows(self._ask(skills.mine)))
        commands, own = self._slash
        self._sheet.set_rows(slash_rows(word, commands, own, {
            "skills": self.tr("Skills"), "commands": self.tr("Commands")}))

    def _update_completion(self, pop: bool = False) -> None:
        slash = self._slash_prefix()
        if slash is not None:
            self._refresh_commands(slash[1])
            if self._sheet.row_count() == 0:
                self._close_sheet()
                return
            self._sheet.open_above(self._anchor if self._anchor is not None else self, pop)
            return
        found = self._mention_prefix()
        if found is None:
            self._close_sheet()
            return
        _start, word = found
        self._refresh_mentions(word)
        if self._sheet.row_count() == 0:
            self._close_sheet()
            return
        self._sheet.open_above(self._anchor if self._anchor is not None else self, pop)

    def _close_sheet(self) -> None:

        self._sheet.hide()
        self._mode = "@"
        self._slash = None
        self._plugins = None
        self._tools = None
        self._local_country = None
        self._candidates = None
        self._visible_ids = None
        self._sheet_candidates = None

    def _insert_mention(self, data) -> None:

        if not isinstance(data, dict) or data.get("kind") == "header":
            return
        slash, self._slash = self._slash_prefix(), None
        found = slash or self._mention_prefix()
        cursor = self.textCursor()
        if found is not None:
            cursor.setPosition(found[0], QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        self.setTextCursor(cursor)
        self._mode = "@"
        if data.get("kind") == FILES:
            self.files_requested.emit()
            return
        if data.get("kind") == COMMAND:
            self.command_picked.emit(str(data.get("value") or ""))
            return
        if slash is not None:
            self.command_picked.emit("skill")
        self.insert_chip(data)

    def has_chip(self, kind: str, value: str) -> bool:
        return any(span[2] == kind and span[3] == value for span in self._spans)

    def insert_chip(self, data: dict) -> bool:





        if not isinstance(data, dict):
            return False
        kind = str(data.get("kind") or "")
        value = str(data.get("value") or "")
        label = str(data.get("label") or value)
        if not value or kind in ("header", FILES):
            return False
        if self.has_chip(kind, value):
            return False
        cursor = self.textCursor()
        before = _before_cursor(cursor)
        cursor.beginEditBlock()
        if before and not before[-1].isspace():
            cursor.insertText(" ", QTextCharFormat())
        mark, body = self._chip_formats(kind, value, label, data)
        cursor.insertText("@", mark)
        cursor.insertText(label, body)
        cursor.insertText(" ", QTextCharFormat())
        self._has_chips = True
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())
        self._sync_spans()
        return True

    def _chip_formats(self, kind: str, value: str, label: str, data: dict) -> tuple:

        tone = str(data.get("tone") or "")
        _fill, _border, ink = _chip_palette(kind, tone)
        body = QTextCharFormat()
        body.setProperty(_CHIP_KIND, kind)
        body.setProperty(_CHIP_VALUE, value)
        body.setProperty(_CHIP_LABEL, label)
        body.setProperty(_CHIP_GLYPH_NAME, str(data.get("glyph") or ""))
        body.setProperty(_CHIP_TONE, tone)
        body.setForeground(ink)
        body.setFontWeight(medium_font_weight())
        return self._mark_format(body, data), body

    def chip_marks(self) -> list[dict]:

        return [{"kind": kind, "label": label, "value": value, "glyph": glyph, "tone": tone, "at": start}
                for start, _end, kind, value, label, glyph, tone in self._spans]

    def restore_chips(self, marks) -> int:





        cursor = QTextCursor(self.document())
        done = 0
        for mark in marks or ():
            at, label, value = mark.get("at"), str(mark.get("label") or ""), str(mark.get("value") or "")
            if not isinstance(at, int) or at < 0 or not value:
                continue
            end = at + 1 + utf16_len(label)
            if end >= self.document().characterCount():
                continue
            cursor.setPosition(at)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            if cursor.selectedText() != "@" + label:
                continue
            fmt_mark, body = self._chip_formats(str(mark.get("kind") or ""), value, label, mark)
            cursor.setPosition(at)
            cursor.setPosition(at + 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(fmt_mark)
            cursor.setPosition(at + 1)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(body)
            done += 1
        if done:
            self._has_chips = True
            self.setCurrentCharFormat(QTextCharFormat())
            self._sync_spans()
            self._mark_stale()
        return done

    def follow_project(self, gone=frozenset()) -> None:

        self._mark_stale(gone)

    def _mark_stale(self, gone=frozenset()) -> None:

        stale = {}
        for _start, _end, kind, value, label, _glyph, _tone in self._spans:
            if kind != LAYER:
                continue
            name = None if value in gone else layer_name(value)
            if name != label:
                stale[(value, label)] = name
        if stale == self._stale:
            return
        self._stale = stale
        self._stale_marks.rehighlight()
        self.viewport().update()
        self.stale_changed.emit()

    def stale_mentions(self) -> list[tuple]:

        return [(label, name) for (_value, label), name in self._stale.items()]

    def _mark_format(self, body: QTextCharFormat, data: dict) -> QTextCharFormat:







        mark = QTextCharFormat(body)
        if self._chip_icon(data) is None:
            return mark
        try:
            room = _CHIP_GLYPH_ROOM - self.fontMetrics().horizontalAdvance("@")
            if room > 0:
                mark.setFontLetterSpacing(float(room))
                mark.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
            mark.setForeground(qcolor("rgba(0, 0, 0, 0)"))
        except (AttributeError, TypeError):
            return QTextCharFormat(body)
        return mark

    def _chip_icon(self, data: dict, color=None):

        from .library.common import line_glyph

        kind = str(data.get("kind") or "")
        value = str(data.get("value") or "")
        if kind == SOURCE and value and color is not None and not self._is_stale(data):
            logo = self._source_chip_icon(value)
            if logo is not None:
                return logo
        raw = str(data.get("glyph") or "")
        mapped = line_glyph(raw) if raw else ""
        defaults = {SOURCE: "lu.database", PLUGIN: "lu.puzzle", LAYER: "lu.layers", TOOL: "lu.sparkles",
                    SKILL: SKILL_GLYPH}
        glyph = (mapped if mapped and has_glyph(mapped)
                 else (raw if raw and has_glyph(raw) else defaults.get(kind, "")))
        if not glyph:
            return None
        icon = icon_for(self, glyph, _CHIP_GLYPH, color if color is not None else accent_color())
        return None if icon.isNull() else icon

    def _source_chip_icon(self, connector_id: str):

        try:
            from qgis.PyQt.QtGui import QIcon

            from .font_scale import widget_pixel_ratio
            from .library.pictures import cached_on_disk, mark_logo, square_mark_pixmap, usable
            from .source_marks import connector_row

            row = connector_row(connector_id)
            if not row:
                return None
            url = mark_logo(row)
            if not (usable(url) and cached_on_disk(url)):
                return None
            pm = square_mark_pixmap(row, "", _CHIP_GLYPH + 1, widget_pixel_ratio(self), 3, 1)
            return QIcon(pm) if pm is not None and not pm.isNull() else None
        except Exception:  # noqa: BLE001
            return None

    def mentions(self) -> list[dict]:

        out, seen = [], set()
        for _start, _end, kind, value, label, _glyph, _tone in self._spans:
            key = (kind, value)
            if key in seen:
                continue
            seen.add(key)
            out.append({"kind": kind, "label": label, "value": value})
        return out

    def adopt_new_names(self, label: str | None = None) -> int:




        renamed = [span for span in self._spans
                   if span[2] == LAYER and self._stale.get((span[3], span[4])) is not None
                   and label in (None, span[4])]
        if not renamed:
            return 0
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for start, end, kind, value, label, glyph, tone in reversed(renamed):
            name = self._stale[(value, label)]
            mark, body = self._chip_formats(kind, value, name, {"kind": kind, "glyph": glyph, "tone": tone})
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText("@", mark)
            cursor.insertText(name, body)
        cursor.endEditBlock()
        self.setCurrentCharFormat(QTextCharFormat())
        self._sync_spans()
        self._mark_stale()
        return len(renamed)

    def _sync_spans(self) -> None:

        spans = self._read_spans() if self._has_chips else []
        if spans != self._spans:

            changed = [s[2:5] for s in spans] != [s[2:5] for s in self._spans]
            self._spans = spans
            if changed:
                self._mark_stale()
                self.mentions_changed.emit()

        if not spans and not self.document().isUndoAvailable() and not self.document().isRedoAvailable():
            self._has_chips = False

    def _read_spans(self) -> list[tuple]:

        return _chips_in(self.document(), self.toPlainText())

    def _span_at(self, position: int, edge: str):





        for span in self._spans:
            if edge == "end" and span[0] < position <= span[1]:
                return span
            if edge == "start" and span[0] <= position < span[1]:
                return span
        return None

    def _take_chip(self, span) -> None:

        start, end = span[0], span[1]
        if self.document().characterAt(end) == " ":
            end += 1
        elif start > 0 and self.document().characterAt(start - 1) == " ":
            start -= 1
        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())

    def canInsertFromMimeData(self, source) -> bool:  # noqa: N802
        return bool(source.hasImage() or source.hasUrls()) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):  # noqa: N802
        if source.hasImage() and not _is_spreadsheet_copy(source):
            from qgis.PyQt.QtGui import QImage

            data = source.imageData()
            if data is None:
                return
            if isinstance(data, QImage):
                image = data
            elif hasattr(data, "toImage"):
                image = data.toImage()
            else:
                try:
                    image = QImage(data)
                except (TypeError, ValueError):
                    return
            if not image.isNull():
                self.image_pasted.emit(image)
            return
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile() and u.toLocalFile()]
            if paths:
                self.paths_pasted.emit(paths)
                return



        text = source.text() or ""
        text = _PASTE_NEWLINES.sub("\n", text).translate(_PASTE_SEPARATORS)
        text = _PASTE_BULLETS.sub("", text)
        text = _PASTE_TRAILING_SPACE.sub("", text)
        text = _PASTE_BLANK_RUN.sub("\n\n", text).strip()
        if text and not self._raw_paste and self.paste_taker is not None:
            if self.paste_taker(text, self.textCursor()):
                return
        if text:
            self.insertPlainText(text)

    def event(self, event):  # noqa: N802




        try:
            key_press = event.type() == QEvent.Type.KeyPress
        except (AttributeError, RuntimeError):
            key_press = False
        if key_press and self._sheet.isVisible() and event.key() in (
                Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self._sheet_key(Qt.Key.Key_Tab)
            return True
        return super().event(event)

    def keyPressEvent(self, event):  # noqa: N802
        if self._paste_key(event):
            return
        if self._sheet.isVisible() and event.key() in popup_keys():
            self._sheet_key(event.key())
            return
        if self._spans and self._chip_key(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):




            modifiers = event.modifiers()
            with_modifier = bool(modifiers & (Qt.KeyboardModifier.ControlModifier
                                              | Qt.KeyboardModifier.MetaModifier))
            sends = with_modifier if self._send_on_modifier else not (modifiers & Qt.KeyboardModifier.ShiftModifier)
            if sends:


                if not event.isAutoRepeat():
                    self.submitted.emit()
                return
        if event.key() == Qt.Key.Key_Up and not self.toPlainText():
            self.recall_requested.emit()
            return
        if self._word_delete(event):
            self._update_completion()
            return
        super().keyPressEvent(event)
        self._update_completion()

    def _paste_key(self, event) -> bool:


        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if event.key() == Qt.Key.Key_V and modifiers == (Qt.KeyboardModifier.ControlModifier
                                                       | Qt.KeyboardModifier.ShiftModifier):
            self._raw_paste = True
            try:
                self.paste()
            finally:
                self._raw_paste = False
            return True
        return bool(event.matches(QKeySequence.StandardKey.Undo) and self.undo_paste is not None
                    and self.undo_paste())

    def _word_delete(self, event) -> bool:









        if event.key() not in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            return False
        modifiers = event.modifiers()
        wanted = Qt.KeyboardModifier.MetaModifier
        if sys.platform != "darwin":
            wanted |= Qt.KeyboardModifier.ControlModifier
        if not (modifiers & wanted):
            return False
        cursor = self.textCursor()
        if not cursor.hasSelection():
            backward = event.key() == Qt.Key.Key_Backspace
            span = self._span_at(cursor.position(), "end" if backward else "start")
            if span is None:
                probe = QTextCursor(cursor)
                probe.movePosition(QTextCursor.MoveOperation.PreviousWord if backward
                                   else QTextCursor.MoveOperation.NextWord)
                span = self._span_at(probe.position(), "end" if backward else "start")
            if span is not None:
                self._take_chip(span)
                return True
            cursor.movePosition(QTextCursor.MoveOperation.PreviousWord if backward
                                else QTextCursor.MoveOperation.NextWord,
                                QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        return True

    def _chip_key(self, event) -> bool:







        cursor = self.textCursor()
        if not cursor.hasSelection():
            if event.key() == Qt.Key.Key_Backspace:
                span = self._span_at(cursor.position(), "end")
                if span is not None:
                    self._take_chip(span)
                    return True
            elif event.key() == Qt.Key.Key_Delete:
                span = self._span_at(cursor.position(), "start")
                if span is not None:
                    self._take_chip(span)
                    return True
        if event.text() and event.text().isprintable():
            if str(self.currentCharFormat().property(_CHIP_VALUE) or ""):
                self.setCurrentCharFormat(QTextCharFormat())
        return False

    def _sheet_key(self, key) -> None:

        if key == Qt.Key.Key_Escape:
            self._close_sheet()
        elif key == Qt.Key.Key_Down:
            self._sheet.step(1)
        elif key == Qt.Key.Key_Up:
            self._sheet.step(-1)
        elif key == Qt.Key.Key_PageDown:
            self._sheet.page(1)
        elif key == Qt.Key.Key_PageUp:
            self._sheet.page(-1)
        else:
            self._sheet.take_current()

    def set_send_on_modifier(self, on: bool) -> None:

        self._send_on_modifier = bool(on)

    def sends_on_modifier(self) -> bool:

        return self._send_on_modifier

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)


        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self._close_sheet()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        try:
            if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
                self._sync_height()
        except (RuntimeError, AttributeError):
            pass

    def _line_count(self, cap: int) -> int:





        doc = self.document()
        layout = doc.documentLayout()
        ghost = self._ghost_layout()
        count = 0
        block = doc.begin()
        while block.isValid() and count < cap:
            layout.blockBoundingRect(block)
            text_layout = ghost if ghost is not None and block == doc.lastBlock() else block.layout()
            lines = text_layout.lineCount() if text_layout is not None else 1
            count += max(1, lines)
            block = block.next()
        return max(1, count)

    def set_ghost(self, text: str) -> None:


        if text == self._ghost:
            return
        self._ghost = text
        self._sync_height()
        self.viewport().update()

    def ghost(self) -> str:
        return self._ghost

    def _ghost_layout(self):

        if not self._ghost:
            return None
        block = self.document().lastBlock()
        own = block.layout()
        if own is None or own.lineCount() == 0:
            self.document().documentLayout().blockBoundingRect(block)
            own = block.layout()
        if own is None or own.lineCount() == 0:
            return None
        first = own.lineAt(0)
        font = self.document().defaultFont()
        key = (block.text(), self._ghost, first.width(), first.x(), font.key())
        if self._ghost_cache[0] == key:
            return self._ghost_cache[1]

        gap = "\u00a0" * (1 + -(-int(self._key_size()[0]) // max(1, QFontMetrics(font).horizontalAdvance("\u00a0"))))
        layout = QTextLayout(block.text() + self._ghost + gap, font)
        layout.setTextOption(own.textOption())
        layout.beginLayout()
        top = first.y()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(first.width())
            line.setPosition(QPointF(first.x(), top))
            top += line.height()
        layout.endLayout()
        self._ghost_cache = (key, layout)
        return layout

    def _max_lines(self) -> int:

        host = getattr(self, "_height_host", None)
        if host is None:
            return MAX_LINES
        try:
            room = int(host.height() * MAX_SHARE)
        except RuntimeError:
            return MAX_LINES
        return max(MAX_LINES, room // max(1, self.fontMetrics().lineSpacing()))

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._height_host is None:


            host = self.parentWidget()
            while host is not None and not isinstance(host, QDockWidget) and not host.isWindow():
                host = host.parentWidget()
            self._height_host = host
            if host is not None:
                host.installEventFilter(self)


            self.verticalScrollBar().setStyleSheet(_SCROLL_AREA_QSS)
        self._sync_height()

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._height_host and event.type() == QEvent.Type.Resize:
            self._sync_height()
        return super().eventFilter(watched, event)

    def set_min_lines(self, lines: int) -> None:

        wanted = max(MIN_LINES, min(self._max_lines(), int(lines or MIN_LINES)))
        if wanted == self._min_lines:
            return
        self._min_lines = wanted
        self._sync_height()

    def setPlaceholderText(self, text: str) -> None:  # noqa: N802


        super().setPlaceholderText(text)
        placeholder_ink(self)
        self._sync_height()

    def _placeholder_lines(self) -> int:








        text = self.placeholderText()
        if not text or self.toPlainText():
            return 1
        margin = int(self.document().documentMargin())
        room = self.viewport().width() - 2 * margin
        if room <= 20:
            return 1
        rect = self.fontMetrics().boundingRect(
            0, 0, room, 0,
            int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop), text)
        spacing = max(1, self.fontMetrics().lineSpacing())
        return max(1, min(self._max_lines(), -(-rect.height() // spacing)))

    def _sync_height(self) -> None:

        if getattr(self, "_syncing_height", False):
            return
        self._syncing_height = True
        try:
            self._sync_height_once()
        finally:
            self._syncing_height = False

    def _sync_height_once(self) -> None:
        cap = self._max_lines()
        lines = min(cap, max(self._min_lines, self._placeholder_lines(), self._line_count(cap)))
        margin = int(self.document().documentMargin())
        height = lines * self.fontMetrics().lineSpacing() + 2 * margin + 2 * self.frameWidth() + 2
        if height != self.height() or self.maximumHeight() != height:
            self.setFixedHeight(height)
            self.height_changed.emit()








        if self.viewport().height() != height:
            self.setViewportMargins(0, 0, 0, 0)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._sync_height()

    def _chip_rects(self) -> list:

        out = []
        cursor = QTextCursor(self.document())
        for start, end, kind, value, label, glyph, tone in self._spans:
            cursor.setPosition(start)
            head = self.cursorRect(cursor)
            cursor.setPosition(start + 1)
            after_mark = self.cursorRect(cursor)
            cursor.setPosition(end)
            tail = self.cursorRect(cursor)
            mark = QRectF(head.left(), head.top(), after_mark.left() - head.left(), head.height())
            if tail.top() == head.top():
                rects = [QRectF(head.left() - _CHIP_PAD_LEFT, head.top() - _CHIP_PAD_Y,
                                tail.left() - head.left() + _CHIP_PAD_LEFT + _CHIP_PAD_RIGHT,
                                head.height() + 2 * _CHIP_PAD_Y)]
            else:

                rects = []
                seg_top = head.top()
                seg_left = head.left()
                seg_right = head.right()
                seg_h = head.height()
                for pos in range(start + 1, end + 1):
                    cursor.setPosition(pos)
                    cr = self.cursorRect(cursor)
                    if cr.top() != seg_top:
                        rects.append(QRectF(seg_left - _CHIP_PAD_LEFT, seg_top - _CHIP_PAD_Y,
                                            max(4.0, seg_right - seg_left) + _CHIP_PAD_LEFT + _CHIP_PAD_RIGHT,
                                            seg_h + 2 * _CHIP_PAD_Y))
                        seg_top = cr.top()
                        seg_left = cr.left()
                        seg_right = cr.right()
                        seg_h = cr.height()
                    else:
                        seg_right = max(seg_right, cr.left())
                rects.append(QRectF(seg_left - _CHIP_PAD_LEFT, seg_top - _CHIP_PAD_Y,
                                    max(4.0, seg_right - seg_left) + _CHIP_PAD_LEFT + _CHIP_PAD_RIGHT,
                                    seg_h + 2 * _CHIP_PAD_Y))
            out.append((rects, mark, {"kind": kind, "value": value, "label": label,
                                      "glyph": glyph, "tone": tone}))
        return out

    def _paint_ghost(self) -> None:
        layout = self._ghost_layout()
        if layout is None:
            return
        block = self.document().lastBlock()
        grey = QTextLayout.FormatRange()
        grey.start, grey.length = utf16_len(block.text()), utf16_len(self._ghost)
        grey.format = QTextCharFormat()
        grey.format.setForeground(qcolor(INK_3))
        painter = QPainter(self.viewport())


        painter.setPen(Qt.GlobalColor.transparent)
        layout.draw(painter, self._ghost_origin(), [grey])
        self._paint_key(painter)
        painter.end()

    def _key_font(self) -> QFont:
        font = QFont(self.document().defaultFont())
        if font.pixelSize() > 0:
            font.setPixelSize(max(8, round(font.pixelSize() * 0.8)))
        elif font.pointSizeF() > 0:
            font.setPointSizeF(max(7.0, font.pointSizeF() * 0.8))
        return font

    def _key_size(self) -> tuple[float, float]:
        metrics = QFontMetrics(self._key_font())
        return metrics.horizontalAdvance(_KEY) + 10, metrics.height() + 2

    def _ghost_origin(self):
        return self.blockBoundingGeometry(self.document().lastBlock()).translated(self.contentOffset()).topLeft()

    def ghost_key_rect(self) -> QRectF:

        layout = self._ghost_layout()
        if layout is None:
            return QRectF()
        end = utf16_len(self.document().lastBlock().text()) + utf16_len(self._ghost)
        line = layout.lineForTextPosition(end)
        if not line.isValid():
            return QRectF()
        w, h = self._key_size()
        origin = self._ghost_origin()
        return QRectF(origin.x() + line.cursorToX(end)[0] + 6,
                      origin.y() + line.y() + (line.height() - h) / 2, w, h)

    def set_ghost_key_hot(self, hot: bool) -> None:

        if hot != self._ghost_key_hot:
            self._ghost_key_hot = hot
            self.viewport().update()

    def _paint_key(self, painter) -> None:


        rect = self.ghost_key_rect()
        if rect.isEmpty():
            return
        hot = self._ghost_key_hot
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(qcolor(LINE_STRONG))
        painter.setBrush(qcolor(HOVER) if hot else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.setFont(self._key_font())
        painter.setPen(qcolor(INK if hot else INK_3))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), _KEY)

    def paintEvent(self, event):  # noqa: N802
        rects = self._chip_rects() if self._spans else []
        if rects:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for pill_rects, _mark, data in rects:
                fill, border, _ink = _chip_palette(
                    data.get("kind") or "", data.get("tone") or "", self._is_stale(data),
                )
                painter.setPen(QPen(border, 1.0))
                painter.setBrush(fill)
                for rect in pill_rects:
                    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), _CHIP_RADIUS, _CHIP_RADIUS)
            painter.end()
        super().paintEvent(event)
        self._paint_ghost()
        if not rects:
            return
        painter = QPainter(self.viewport())
        for _pill_rects, mark, data in rects:
            _fill, _border, ink = _chip_palette(
                data.get("kind") or "", data.get("tone") or "", self._is_stale(data),
            )
            icon = self._chip_icon(data, ink)
            if icon is None or mark.width() < _CHIP_GLYPH:
                continue
            left = int(mark.left())
            top = int(round(mark.center().y() - _CHIP_GLYPH / 2.0))
            icon.paint(painter, left, top, _CHIP_GLYPH, _CHIP_GLYPH)
        painter.end()

    def _is_stale(self, data: dict) -> bool:
        return (data["value"], data["label"]) in self._stale

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(super().sizeHint().width(), self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(60, self.height())

    def text(self) -> str:

        return self.toPlainText()

    def set_text(self, text: str) -> None:
        self.setPlainText(text or "")
        self._has_chips = False
        self._spans = []
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())
        self._mark_stale()

    def append_text(self, text: str, at_end: bool = False) -> None:






        if not text:
            return
        if at_end:
            cursor = self.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())
        self.insertPlainText(str(text))

    def clear(self) -> None:

        super().clear()
        self._has_chips = False
        self._spans = []
        self.setCurrentCharFormat(QTextCharFormat())
        self._mark_stale()
