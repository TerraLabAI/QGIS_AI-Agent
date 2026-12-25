# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import re

from qgis.PyQt.QtCore import QCoreApplication

from .mention_search import rank_mentions, short_detail
from .shared import tr

COMMAND = "command"

_WORD = re.compile(r"/([^\s/\\.:]*)")



_ALIASES = {
    "new_chat": "new clear reset start",
    "add_files": "upload attach file image picture",
    "attach_layer": "layer attach map",
    "examples": "examples prompts ideas templates",
    "data_sources": "data sources connectors catalog basemap",
    "skills": "skills workflows",
    "chat_history": "history resume chats search",
    "map_history": "undo restore rewind checkpoint",
    "tutorial": "tutorial learn help video",
    "shortcuts": "shortcuts keyboard keys help",
    "settings": "settings preferences config",
}


def slash_word(before: str) -> str | None:



    match = _WORD.fullmatch(before or "")
    return match.group(1) if match else None


def slash_rows(word: str, commands: list, skills: list, labels: dict) -> list[dict]:



    skills = [dict(row, detail=short_detail(row.get("group") or "")) for row in skills]
    groups = [("skills", rank_mentions(word, skills)), ("commands", rank_mentions(word, commands))]
    if word and groups[0][1] and groups[1][1]:
        first = rank_mentions(word, [groups[0][1][0], groups[1][1][0]])
        if first and first[0].get("kind") == COMMAND:
            groups.reverse()
    groups = [(key, rows) for key, rows in groups if rows]
    out: list[dict] = []
    for key, rows in groups:
        if len(groups) > 1:
            out.append({"kind": "header", "label": str(labels.get(key) or "")})
        out.extend(rows)
    return out


def _tr(context: str, text: str) -> str:

    return QCoreApplication.translate(context, text)


def panel_commands(panel) -> list[dict]:

    chat = not panel.message_list.is_empty()
    named = (
        ("new_chat", "new_chat", _tr("Header", "New chat"), chat),
        ("add_files", "lu.paperclip", _tr("AttachPopover", "Add files from your computer"), True),
        ("attach_layer", "lu.layers", _tr("AttachPopover", "Attach a layer of this project"),
         panel.composer.has_layers()),
        ("examples", "lu.image", tr("Examples"), True),
        ("data_sources", "lu.globe", tr("Data sources"), True),
        ("skills", "lu.scroll-text", tr("Skills"), True),
        ("map_history", "lu.undo-2", tr("Map history"), panel.header.can_restore()),
        ("chat_history", "clock", _tr("Header", "Chat history"), True),
        ("tutorial", "play", _tr("EmptyState", "Tutorial"), True),
        ("shortcuts", "lu.keyboard", tr("Keyboard shortcuts"), True),
        ("settings", "gear", tr("Settings"), True),
    )
    return [{"kind": COMMAND, "value": key, "glyph": glyph, "label": label, "group": _ALIASES[key]}
            for key, glyph, label, on in named if on]


def run_command(panel, key: str) -> None:

    composer = panel.composer
    doors = {
        "new_chat": panel.new_thread_requested.emit,
        "add_files": composer.add_files,
        "attach_layer": composer.attach_layer,
        "examples": composer.open_examples,
        "data_sources": composer.open_data_sources,
        "skills": composer.open_skills,
        "map_history": panel.open_checkpoints,
        "chat_history": panel.open_history_search,
        "tutorial": lambda: panel.open_help("tutorial"),
        "shortcuts": lambda: composer.settings_page_requested.emit("shortcuts"),
        "settings": panel.open_settings_requested.emit,
    }
    door = doors.get(key)
    if door is not None:
        door()
