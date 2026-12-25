# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


























from __future__ import annotations

import codecs
import html
import os
import re
import zipfile

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFontDatabase, QImage, QPainter, QPixmap
from qgis.PyQt.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import background
from ..core.numbers import as_float
from ..core.qt_compat import qt_deleted
from .card_base import local_decimal
from .external_links import open_local_path
from .file_kinds import IMAGE_EXTS, file_type
from .file_links import is_remote_path, is_safe_to_open, reveal_target
from .font_scale import scale_qss_font_px, widget_pixel_ratio
from .icons import pixmap_for
from .image_preview import open_image_preview
from .shared import lightbox_window
from .style import (
    _SCROLL_AREA_QSS,
    ACCENT_INK,
    CANVAS,
    CARD_PADDING,
    DIALOG_PADDING,
    FONT_BASE,
    FONT_BODY,
    FONT_PROSE,
    HOVER,
    HOVER_ON,
    INK,
    INK_2,
    LINE,
    RADIUS_CONTROL,
    RADIUS_SHEET,
    SPACE_OUTER,
    SURFACE,
    WEIGHT_MEDIUM,
    keyboard_ring,
    with_platform_font,
)
from .widgets import ElidedLabel, IconButton, break_anywhere




FAMILY_COLORS = {
    "pdf": "#fa423e",
    "doc": "#0285ff",
    "sheet": "#10a37f",
    "slides": "#d96500",
    "code": "#8e5cf7",
    "other": "#8f8f8f",
}
_FAMILY_GLYPHS = {
    "pdf": "file_pdf", "doc": "file", "sheet": "file_table",
    "slides": "file", "code": "file_html", "other": "file",
}
_FAMILIES = {
    "pdf": "pdf",
    "docx": "doc", "doc": "doc", "odt": "doc", "rtf": "doc", "txt": "doc",
    "md": "doc", "rst": "doc", "pages": "doc",
    "xlsx": "sheet", "xls": "sheet", "ods": "sheet", "csv": "sheet", "tsv": "sheet",
    "numbers": "sheet",
    "pptx": "slides", "ppt": "slides", "odp": "slides", "key": "slides",
    "html": "code", "htm": "code", "xml": "code", "json": "code", "yaml": "code",
    "yml": "code", "py": "code", "js": "code", "ts": "code", "sql": "code",
    "log": "code", "ini": "code", "cfg": "code", "toml": "code", "sh": "code",
    "r": "code", "ipynb": "code", "css": "code",
}

PREVIEW_TEXT_BYTES = 512 * 1024
_ZIP_PART_MAX_BYTES = 32 * 1024 * 1024
_ZIP_PARTS_MAX = 400
PDF_MAX_PAGES = 300
_PDF_MAX_PIXELS = 16_000_000
_PDF_CACHED_PAGES = 16
_PDF_CACHED_PIXELS = 24_000_000
_FILL_W = 0.72
_FILL_H = 0.88
_PANEL_MAX_W = 760
_PAGE_GAP = 12


def _suffix(name: str) -> str:
    return os.path.splitext(str(name or ""))[1].lower().lstrip(".")


def family_of(name: str) -> str:

    return _FAMILIES.get(_suffix(name), "other")


def tile_art(widget, name: str, size: int) -> tuple[QPixmap, str]:

    family = family_of(name)
    return (pixmap_for(widget, _FAMILY_GLYPHS[family], size, QColor(255, 255, 255)),
            FAMILY_COLORS[family])


def item_path(item: dict) -> str:
    return str(item.get("path") or "") if isinstance(item, dict) else ""


def can_open(item: dict) -> bool:

    path = item_path(item)
    if not path or is_remote_path(path):
        return False
    try:
        return os.path.isfile(path)
    except (OSError, ValueError):
        return False


def _read_text(path: str) -> tuple[str, bool] | None:

    try:
        with open(path, "rb") as handle:
            data = handle.read(PREVIEW_TEXT_BYTES + 1)
    except OSError:
        return None
    cut = len(data) > PREVIEW_TEXT_BYTES
    data = data[:PREVIEW_TEXT_BYTES]
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):

        return codecs.getincrementaldecoder("utf-16")(errors="replace").decode(data, final=not cut), cut
    if b"\x00" in data[:8192]:
        return None



    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=not cut)
    except UnicodeDecodeError:


        from ..core.text_encoding import ansi_encoding, detect_encoding, python_codec

        page = detect_encoding(data[:65536])
        if page.startswith("UTF"):
            page = ansi_encoding()
        text = data.decode(python_codec(page), errors="replace")
    return text, cut


_W_PARAGRAPH = re.compile(r"</w:p>")
_W_TEXT = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", re.DOTALL)
_A_PARAGRAPH = re.compile(r"</a:p>")
_A_TEXT = re.compile(r"<a:t(?:\s[^>]*)?>(.*?)</a:t>", re.DOTALL)
_SLIDE = re.compile(r"ppt/slides/slide(\d+)\.xml$")


def _zip_part(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    if info.file_size > _ZIP_PART_MAX_BYTES:
        return ""
    return archive.read(info).decode("utf-8", errors="replace")


def _paragraphs(xml: str, paragraph: re.Pattern, run: re.Pattern) -> list[str]:
    lines = []
    for chunk in paragraph.split(xml):
        line = "".join(html.unescape(t) for t in run.findall(chunk)).strip()
        if line:
            lines.append(line)
    return lines


def _office_text(path: str) -> tuple[str, bool] | None:

    suffix = _suffix(path)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()[:_ZIP_PARTS_MAX]
            if suffix == "docx":
                part = next((i for i in infos if i.filename == "word/document.xml"), None)
                if part is None:
                    return None
                text = "\n\n".join(_paragraphs(_zip_part(archive, part), _W_PARAGRAPH, _W_TEXT))
            else:
                slides = []
                for info in infos:
                    match = _SLIDE.match(info.filename)
                    if match:
                        slides.append((int(match.group(1)), info))
                slides.sort(key=lambda pair: pair[0])
                blocks = []
                total_chars = 0
                for number, part in slides:
                    lines = _paragraphs(_zip_part(archive, part), _A_PARAGRAPH, _A_TEXT)
                    block = f"[{number}]\n" + "\n".join(lines)
                    blocks.append(block)
                    total_chars += len(block) + 2
                    if total_chars > PREVIEW_TEXT_BYTES:
                        break
                text = "\n\n".join(blocks)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, NotImplementedError):
        return None
    cut = len(text) > PREVIEW_TEXT_BYTES
    return text[:PREVIEW_TEXT_BYTES], cut


def size_words(size_bytes) -> str:





    value = as_float(size_bytes)
    if value is None:
        return ""
    if value < 0:
        return ""
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024 or unit == "GB":
            number = local_decimal(value, 1 if value < 10 else 0)
            return f"{number} {unit}"
    return ""


class _Page(QWidget):


    def __init__(self, preview, index: int, aspect: float, parent):
        super().__init__(parent)
        self._preview = preview
        self.index = index
        self._aspect = aspect
        self._pixmap: QPixmap | None = None
        self._drawn_at = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def pixels(self) -> int:
        return self._pixmap.width() * self._pixmap.height() if self._pixmap is not None else 0

    def clear_cache(self) -> None:
        self._pixmap = None
        self._drawn_at = 0

    def fit(self, width: int) -> None:
        self.setFixedSize(width, max(1, round(width / max(0.05, self._aspect))))

    def requested_width(self) -> int:
        return max(1, int(self.width() * widget_pixel_ratio(self)))

    def accept_image(self, image: QImage | None, width: int) -> None:
        self._drawn_at = width
        if image is not None:
            self._pixmap = QPixmap.fromImage(image)
            self._preview._note_cached_page(self)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            painter.fillRect(self.rect(), QColor(255, 255, 255))
            if not self._drawn_at or abs(self._drawn_at - self.requested_width()) > 8:
                self._preview.request_page(self.index)
            if self._pixmap is not None:
                self._preview._note_cached_page(self)
                target = self._pixmap.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawPixmap(0, 0, target.width(), target.height(), self._pixmap)
            elif self._drawn_at:
                painter.setPen(QColor(80, 80, 80))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                                 self._preview.tr("No preview for this kind of file."))
        finally:
            painter.end()


class _Panel(QFrame):


    def mousePressEvent(self, event):  # noqa: N802
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        event.accept()


_PANEL_QSS = scale_qss_font_px(
    f"QFrame#filePreviewPanel {{ background: {SURFACE}; border: 1px solid {LINE};"
    f" border-radius: {RADIUS_SHEET}px; }}"
    f"QLabel#filePreviewName {{ color: {INK}; font-size: {FONT_PROSE}px; font-weight: {WEIGHT_MEDIUM};"
    " background: transparent; }"
    f"QLabel#filePreviewMeta, QLabel#filePreviewNote {{ color: {INK_2};"
    f" font-size: {FONT_BODY}px; background: transparent; }}"
    f"QLabel#filePreviewTile {{ border-radius: {RADIUS_CONTROL}px; }}"
    f"QScrollArea#filePreviewPages {{ background: {CANVAS}; border: none;"
    f" border-bottom-left-radius: {RADIUS_SHEET}px; border-bottom-right-radius: {RADIUS_SHEET}px; }}"
    f"QWidget#filePreviewPagesInner {{ background: {CANVAS}; }}"
    f"QPlainTextEdit#filePreviewText {{ background: {SURFACE}; color: {INK}; border: none;"
    f" border-top: 1px solid {LINE}; padding: 12px 16px; font-size: {FONT_BASE}px; }}"
    f"QPushButton#filePreviewOpen {{ background: {INK}; color: {SURFACE}; border: none;"
    f" border-radius: {RADIUS_CONTROL}px; padding: 6px 12px; font-size: {FONT_BASE}px; font-weight: {WEIGHT_MEDIUM}; }}"
    f"QPushButton#filePreviewOpen:hover {{ background: {INK_2}; }}"
    f"QPushButton#filePreviewOpen:pressed {{ background: {INK_2}; }}"
    f'QPushButton#filePreviewOpen[ring="true"]:focus {{ border: 2px solid {ACCENT_INK}; padding: 4px 10px;'
    " outline: none; }"
)
_BTN_PANEL_CLOSE = (
    "QToolButton { background: transparent; border: none; border-radius: 15px; }"
    f"QToolButton:hover {{ background: {HOVER}; }}"
    f"QToolButton:pressed {{ background: {HOVER_ON}; }}"
)


class FilePreview(QDialog):


    def __init__(self, item: dict, anchor: QWidget | None = None):
        window = lightbox_window(anchor)
        super().__init__(window)
        self.setObjectName("filePreview")
        with_platform_font(self)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setModal(False)
        self._window = window
        self._pages: list[_Page] = []
        self._cached_pages: list[_Page] = []
        self._pending: dict[int, None] = {}
        self._drawing: int | None = None
        self._closed = False
        self._pdf_task = None
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._draw_next)
        self.finished.connect(self._stop_preview)
        self.path = item_path(item)
        self.name = str(item.get("name") or os.path.basename(self.path))
        self.family = family_of(self.name)
        self.shows = ""

        self._text_view = None
        self._pasted = item.get("text") if isinstance(item.get("text"), str) else None
        self._meta_line = str(item.get("meta") or "")
        self._mono = bool(item.get("mono"))

        self._tile = item.get("tile") if isinstance(item.get("tile"), tuple) else None

        self._panel = _Panel(self)
        self._panel.setObjectName("filePreviewPanel")
        self._panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._panel.setStyleSheet(_PANEL_QSS)
        col = QVBoxLayout(self._panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self._header())
        col.addWidget(self._body(), 1)

    def _header(self) -> QWidget:
        head = QWidget(self._panel)
        row = QHBoxLayout(head)
        row.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        row.setSpacing(SPACE_OUTER)
        tile = QLabel(head)
        tile.setObjectName("filePreviewTile")
        tile.setFixedSize(32, 32)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph, color = self._tile or tile_art(tile, self.name, 16)
        tile.setPixmap(glyph)
        tile.setStyleSheet(f"QLabel {{ background: {color}; border-radius: {RADIUS_CONTROL}px; }}")
        row.addWidget(tile)
        lines = QVBoxLayout()
        lines.setSpacing(0)
        name = ElidedLabel(self.name, head, Qt.TextElideMode.ElideMiddle)
        name.setObjectName("filePreviewName")
        name.setToolTip(self.path)
        lines.addWidget(name)
        self._meta = QLabel(self._meta_words(), head)
        self._meta.setObjectName("filePreviewMeta")
        lines.addWidget(self._meta)
        row.addLayout(lines, 1)
        self.open_button = None
        if can_open({"path": self.path}):
            from .file_links import is_safe_to_open

            words = self.tr("Open") if is_safe_to_open(self.path) else self.tr("Show in folder")
            self.open_button = QPushButton(words, head)
            self.open_button.setObjectName("filePreviewOpen")
            self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.open_button.setAutoDefault(False)
            keyboard_ring(self.open_button)
            self.open_button.clicked.connect(self._open_outside)
            row.addWidget(self.open_button)
        close = IconButton(head, None, 14, self.tr("Close"), _BTN_PANEL_CLOSE)
        close.set_icon("close", 14)
        close.setFixedSize(30, 30)
        close.ring_radius = 15
        close.clicked.connect(self.close)
        row.addWidget(close)
        self._head_row = row
        return head

    def add_button(self, words: str, action) -> QPushButton:

        button = QPushButton(words, self._panel)
        button.setObjectName("filePreviewOpen")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(False)
        keyboard_ring(button)
        button.clicked.connect(lambda: action())
        button.clicked.connect(self.close)
        self._head_row.insertWidget(self._head_row.count() - 1, button)
        return button

    def _meta_words(self, pages: int = 0) -> str:
        if self._meta_line:
            return self._meta_line

        parts = [file_type({"name": self.name})]
        if pages == 1:
            parts.append(self.tr("1 page"))
        elif pages:
            parts.append(self.tr("{count} pages").format(count=pages))
        if self.path and not is_remote_path(self.path):
            try:
                parts.append(size_words(os.path.getsize(self.path)))
            except (OSError, ValueError):
                pass
        return "  ·  ".join(p for p in parts if p)

    def _body(self) -> QWidget:
        if self._pasted is not None:
            return self._text(self._pasted, False)
        if not can_open({"path": self.path}):
            return self._note(self.tr("This file is no longer at {path}.").format(path=self.path))
        if self.family == "pdf":
            self._loading = self._note("…")
            self.request_page(0)
            return self._loading
        if _suffix(self.name) in ("docx", "pptx"):
            read = _office_text(self.path)
        elif _suffix(self.name) in ("xlsx", "xls", "ods", "zip", "gz", "7z"):
            read = None
        else:
            read = _read_text(self.path)
        if read is not None and read[0].strip():
            return self._text(*read)
        return self._note(self.tr("No preview for this kind of file."))

    def request_page(self, index: int) -> None:
        if self._closed or index == self._drawing:
            return
        self._pending[index] = None
        if self._drawing is None and not self._render_timer.isActive():
            self._render_timer.start(0)

    def _stop_preview(self) -> None:
        self._closed = True
        self._render_timer.stop()
        self._pending.clear()
        task, self._pdf_task = self._pdf_task, None
        if not qt_deleted(task):
            background.cancel(task)
        for page in self._cached_pages:
            page.clear_cache()
        self._cached_pages.clear()

    def _draw_next(self) -> None:
        if self._closed or self._drawing is not None:
            return
        while self._pending:
            index, _ = self._pending.popitem()
            if not self._pages:
                width = int(max(120, self._panel.width() - 64) * widget_pixel_ratio(self))
                break
            page = self._pages[index]
            if not page.visibleRegion().isEmpty():
                width = page.requested_width()
                break
        else:
            return
        from ..tools.pdf_render import draw_pdf_page

        self._drawing = index
        path = self.path

        def work():


            return draw_pdf_page(path, width, page=index + 1, preview_pixels=_PDF_MAX_PIXELS)

        def done(result, error):
            if qt_deleted(self) or self._closed:
                return
            task = self._pdf_task
            self._pdf_task = self._drawing = None
            if not qt_deleted(task) and task.isCanceled():
                self._stop_preview()
                return
            image, pages, _ = result or (None, 0, "")
            if not self._pages:
                self._loading.hide()
                self._loading.deleteLater()
                if image is None:
                    body = self._note(self.tr("No preview for this kind of file."))
                else:
                    body = self._pdf_pages(pages, image.width() / max(1, image.height()))
                self._panel.layout().addWidget(body, 1)
                self._layout_panel()
            if self._pages:
                page = self._pages[index]
                if abs(width - page.requested_width()) <= 8:
                    page.accept_image(image, width)
                else:
                    page.update()
            if self._pending:
                self._render_timer.start(0)

        self._pdf_task = background.run_off_thread("PDF preview", work, done)
        if self._pdf_task is None:
            done(None, "")

    def _pdf_pages(self, pages: int, aspect: float) -> QWidget:
        self.shows = "pages"
        count = min(pages, PDF_MAX_PAGES)
        self._meta.setText(self._meta_words(pages))
        scroll = QScrollArea(self._panel)
        scroll.setObjectName("filePreviewPages")
        scroll.setStyleSheet(_SCROLL_AREA_QSS)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        inner.setObjectName("filePreviewPagesInner")
        col = QVBoxLayout(inner)
        col.setContentsMargins(DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING, DIALOG_PADDING)
        col.setSpacing(_PAGE_GAP)
        for index in range(count):
            page = _Page(self, index, aspect, inner)
            self._pages.append(page)
            col.addWidget(page, 0, Qt.AlignmentFlag.AlignHCenter)
        if pages > count:
            more = QLabel(self.tr("First {shown} of {total} pages. Open the file for the rest.")
                          .format(shown=count, total=pages), inner)
            more.setObjectName("filePreviewNote")
            more.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(more)
        col.addStretch(1)
        scroll.setWidget(inner)
        self._scroll = scroll
        return scroll

    def _note_cached_page(self, page: _Page) -> None:
        if page in self._cached_pages:
            self._cached_pages.remove(page)
        self._cached_pages.append(page)
        while (len(self._cached_pages) > _PDF_CACHED_PAGES
               or sum(item.pixels() for item in self._cached_pages) > _PDF_CACHED_PIXELS):
            evicted = self._cached_pages.pop(0)
            evicted.clear_cache()

    def _text(self, text: str, cut: bool) -> QWidget:
        self.shows = "text"
        view = QPlainTextEdit(self._panel)
        self._text_view = view
        view.setObjectName("filePreviewText")
        view.setReadOnly(True)
        view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        view.setCursorWidth(0)
        if self._mono or self.family == "code" or _suffix(self.name) in ("csv", "tsv"):
            view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            view.setProperty("mono", True)
            view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        if cut:
            text += "\n\n" + self.tr("[The first 512 KB. Open the file to read the rest.]")
        view.setPlainText(text)
        return view

    def _note(self, words: str) -> QWidget:
        box = QWidget(self._panel)
        col = QVBoxLayout(box)
        col.setContentsMargins(DIALOG_PADDING, 32, DIALOG_PADDING, 40)
        col.setSpacing(SPACE_OUTER)
        col.addStretch(1)
        tile = QLabel(box)
        tile.setFixedSize(64, 64)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph, color = tile_art(tile, self.name, 30)
        tile.setPixmap(glyph)
        tile.setStyleSheet(f"QLabel {{ background: {color}; border-radius: {RADIUS_SHEET}px; }}")
        col.addWidget(tile, 0, Qt.AlignmentFlag.AlignHCenter)

        note = QLabel(break_anywhere(words), box)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setObjectName("filePreviewNote")
        note.setWordWrap(True)
        note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(note)
        col.addStretch(1)
        return box

    def _open_outside(self) -> None:

        target = self.path if is_safe_to_open(self.path) else reveal_target(self.path)
        self.close()
        open_local_path(target, self._window)

    def open_over_window(self) -> None:
        geometry = self._window.frameGeometry() if self._window is not None else None
        screen = self._window.screen() if self._window is not None else None
        usable = screen.availableGeometry() if screen is not None else None
        if geometry is not None and usable is not None and not usable.isEmpty():
            geometry = geometry.intersected(usable)
        if (geometry is None or geometry.isEmpty()) and usable is not None:
            geometry = usable
        if geometry is not None and not geometry.isEmpty():
            self.setGeometry(geometry)
        self._layout_panel()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _layout_panel(self) -> None:
        width = int(min(_PANEL_MAX_W, max(360, self.width() * _FILL_W), self.width() - 32))
        height = int(max(240, self.height() * _FILL_H))
        if self._pasted is not None and self._text_view is not None:

            view = self._text_view
            metrics = view.fontMetrics()
            room = max(1, width - 64)
            wraps = view.lineWrapMode() != QPlainTextEdit.LineWrapMode.NoWrap
            lines = sum(max(1, -(-metrics.horizontalAdvance(line) // room)) if wraps else 1
                        for line in self._pasted.splitlines()[:200])
            height = min(height, max(160, 72 + 48 + metrics.lineSpacing() * lines))
        if not self._pages and self.shows != "text":
            height = min(height, 420)
        self._panel.setGeometry((self.width() - width) // 2, (self.height() - height) // 2,
                                width, height)
        page_width = max(120, width - 48 - 16)
        for page in self._pages:
            page.fit(page_width)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._layout_panel()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 200))
        finally:
            painter.end()

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802

        self.close()


def open_file_preview(item: dict, anchor: QWidget | None = None):

    if not isinstance(item, dict):
        return None

    path = item_path(item)
    if os.path.splitext(path)[1].lower() in IMAGE_EXTS and can_open(item):
        shown = open_image_preview({"name": item.get("name") or os.path.basename(path),
                                    "path": path}, anchor)
        if shown is not None:
            return shown
    preview = FilePreview(item, anchor)
    preview.open_over_window()
    return preview
