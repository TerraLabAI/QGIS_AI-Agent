# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

import re

from qgis.PyQt.QtCore import QMimeData
from qgis.PyQt.QtGui import QTextDocument
from qgis.PyQt.QtWidgets import QApplication

from ..core import openui

_LAYER_LINK = re.compile(r"\[((?:\\.|[^\\\]])*)\]\(qgis-layer:[^)\s]+(?:\s+\"[^\"]*\")?\)")


def answer_words(raw: str) -> str:

    parts = []
    for part in openui.split(raw or ""):
        if part[0] == "md":
            text = part[1]
        else:
            block = openui.parse(part[1])
            text = openui.to_text(block) if block is not None else part[1]
        text = text.strip("\n")
        if text.strip():
            parts.append(text)
    return _LAYER_LINK.sub(lambda m: re.sub(r"\\(.)", r"\1", m.group(1)), "\n\n".join(parts))


def copy_answer(raw: str) -> bool:

    from .markdown_view import _import_markdown

    words = answer_words(raw)
    clipboard = QApplication.clipboard()
    if clipboard is None or not words.strip():
        return False
    mime = QMimeData()
    mime.setText(words)
    document = QTextDocument()
    _import_markdown(document, words)
    mime.setHtml(document.toHtml())
    clipboard.setMimeData(mime)
    return True
