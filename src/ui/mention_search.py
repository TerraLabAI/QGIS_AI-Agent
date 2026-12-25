# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

























from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from itertools import islice

__all__ = ["FILES", "LAYER", "PLUGIN", "SKILL", "SOURCE", "TOOL", "layer_rows",
           "live_mentions", "plugin_rows", "rank_mentions", "score_mention",
           "sheet_rows", "short_detail", "skill_rows", "source_rows", "tool_rows"]



_SEPARATORS = re.compile(r"[\W_]+", re.UNICODE)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

NO_MATCH = 99


@lru_cache(maxsize=2048)
def _words(text: str) -> tuple[str, ...]:
    out: list[str] = []
    for chunk in _SEPARATORS.split(text or ""):
        if chunk:
            out.extend(part for part in _CAMEL.split(chunk) if part)
    return tuple(out)


@lru_cache(maxsize=4096)
def fold(text: str) -> str:

    value = unicodedata.normalize("NFKD", text or "").casefold()
    return unicodedata.normalize("NFC", "".join(c for c in value if not unicodedata.combining(c)))


def _initials(text: str) -> str:
    return fold("".join(word[0] for word in _words(text)))


def score_mention(query: str, label: str, group: str = "") -> tuple[int, int, int]:






    q = fold((query or "").strip())
    name = fold(label)
    inexact = 0 if name == q else 1
    if not q:
        return (0, 0, 1)
    if not name:
        return (NO_MATCH, 0, 1)

    if name.startswith(q):
        return (0, 0, inexact)



    at = 0
    for word in _words(label):
        at = name.find(fold(word), at)
        if at < 0:
            at = 0
        if fold(word).startswith(q):
            return (1, at, inexact)



        at += len(fold(word))

    if len(q) >= 2:
        acronym = _initials(label)
        if acronym.startswith(q):

            return (2, 0 if acronym == q else 1, inexact)

        for word in _words(group):
            if fold(word).startswith(q):
                return (3, 0, inexact)

    if len(q) >= 3:
        found = name.find(q)
        if found >= 0:
            return (4, found, inexact)

    return (NO_MATCH, 0, inexact)


def rank_mentions(query: str, items) -> list[dict]:






    scored = []
    try:
        candidates = items if isinstance(items, (list, tuple)) else islice(items or (), 1000)
    except TypeError:
        candidates = []
    for index, item in enumerate(candidates):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("value") or "")
        tier, where, inexact = score_mention(query, label, str(item.get("group") or ""))
        if tier == NO_MATCH:
            continue
        scored.append(((tier, where, inexact, index), item))
    scored.sort(key=lambda pair: pair[0])
    return [item for _key, item in scored]





FILES = "files"
SOURCE = "source"
PLUGIN = "plugin"
LAYER = "layer"
TOOL = "tool"
SKILL = "skill"
SKILL_GLYPH = "lu.scroll-text"




_DETAIL_WORDS = 6
_DETAIL_CHARS = 44
_SENTENCE_END = re.compile(r"(?<=[a-z0-9\)])[.;] ")



_DANGLING = frozenset((
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "in", "into",
    "is", "its", "of", "on", "or", "over", "such", "that", "the", "their", "then",
    "this", "to", "which", "with", "your",
))


def short_detail(text: str, words: int = _DETAIL_WORDS, chars: int = _DETAIL_CHARS) -> str:








    words = max(1, int(words or _DETAIL_WORDS))
    chars = max(8, int(chars or _DETAIL_CHARS))
    line = " ".join(str(text or "").split())
    if not line:
        return ""
    line = _SENTENCE_END.split(line)[0]
    for dash in (" - ", " – ", " — "):
        line = line.split(dash)[0]
    parts = line.split(" ")
    cut = len(parts) > words
    out = " ".join(parts[:words]).rstrip(" ,;:.")
    while len(out) > chars and " " in out:
        cut = True
        out = out.rsplit(" ", 1)[0].rstrip(" ,;:.")
    if cut and "," in out:
        out = out.rsplit(",", 1)[0].rstrip(" ,;:.")
    while cut and " " in out and out.rsplit(" ", 1)[1].lower() in _DANGLING:
        out = out.rsplit(" ", 1)[0].rstrip(" ,;:.")
    return out




_MARK_FIELDS = ("id", "name", "category", "glyph", "logo_url", "logo_kind", "flags", "stand_in")


def _source_detail(row: dict) -> str:


    tagline = short_detail(row.get("tagline") or "")
    if tagline:
        return tagline
    try:
        count = int(row.get("datasets") or 0)
    except (TypeError, ValueError):
        count = 0
    if count > 0:
        return "1 dataset" if count == 1 else f"{count:,} datasets"
    return short_detail(row.get("coverage") or "")


def _is_local_national(row: dict, local_country: str) -> bool:
    code = str(local_country or "").strip().upper()
    if not code or str(row.get("category") or "") != "national":
        return False
    if str(row.get("country") or "").upper() == code:
        return True
    covers = {str(c).upper() for c in (row.get("countries") or [])
              if str(c) and str(c).lower() != "global"}
    return code in covers


def source_rows(connectors, local_country: str = "") -> list[dict]:






    rows = []
    for row in sorted((r for r in connectors or [] if isinstance(r, dict)),
                      key=lambda r: (not r.get("popular"), _rank(r.get("popular")),
                                     str(r.get("name") or "").lower())):
        key = str(row.get("id") or "")
        if not key:
            continue
        highlights = " ".join(str(h.get("name") or "") for h in row.get("highlights") or []
                              if isinstance(h, dict))
        about = " ".join(str(part) for part in (
            row.get("tagline") or "", key.replace("_", " "),
            " ".join(str(c) for c in (row.get("also_covers") or [])), row.get("coverage") or "",
            row.get("attribution") or "", " ".join(str(h) for h in (row.get("hosts") or [])),
            highlights,
        ) if part)
        rows.append({"kind": SOURCE, "glyph": str(row.get("glyph") or "globe"),
                     "label": str(row.get("name") or key)[:160], "value": key[:160],
                     "group": about[:600],
                     "detail": _source_detail(row),
                     "mark": {k: row[k] for k in _MARK_FIELDS if k in row},
                     "popular": bool(row.get("popular")),
                     "local": _is_local_national(row, local_country)})
    return rows


_TOOL_SHORTCUTS = {
    "images": ("ai", "img", "gen", "edit"),
    "objects": ("ai", "seg", "detect"),
}
_TOOL_ALIASES = {
    "images": "image generation retouch aerial satellite picture",
    "objects": "segmentation object detection buildings trees cars polygons",
}


def tool_rows(capabilities) -> list[dict]:






    rows = []
    for row in capabilities or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not key or not name or key == "qgis":
            continue
        tools = [str(t) for t in (row.get("tools") or []) if t]
        if not tools:
            continue
        includes = " ".join(str(p.get("name") or "") for p in (row.get("includes") or [])
                            if isinstance(p, dict))
        about = " ".join(part for part in (
            " ".join(_TOOL_SHORTCUTS.get(key, ())),
            _TOOL_ALIASES.get(key, ""),
            str(row.get("line") or ""),
            str(row.get("about") or ""),
            " ".join(t.replace("_", " ") for t in tools),
            includes,
            key,
        ) if part)
        rows.append({
            "kind": TOOL,
            "glyph": str(row.get("glyph") or "lu.sparkles"),
            "tone": str(row.get("tone") or "neutral"),
            "label": name[:160],
            "value": key[:160],
            "group": about[:600],
            "detail": short_detail(row.get("line") or ""),
        })
    return rows


def skill_rows(skills) -> list[dict]:


    return [{"kind": SKILL, "glyph": SKILL_GLYPH, "tone": "success", "label": str(s.get("name") or "")[:160],
             "value": str(s.get("id") or ""), "group": str(s.get("when") or "")[:600]}
            for s in skills or [] if isinstance(s, dict) and s.get("enabled") and s.get("id")]


def _rank(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def plugin_rows(plugins) -> list[dict]:







    rows = []
    for row in sorted((r for r in plugins or [] if isinstance(r, dict)),
                      key=lambda r: str(r.get("name") or r.get("folder") or "").lower()):
        folder = str(row.get("folder") or "")
        if not folder:
            continue
        rows.append({"kind": PLUGIN, "glyph": str(row.get("glyph") or "package"),
                     "label": str(row.get("name") or folder)[:160], "value": folder[:160],
                     "detail": short_detail(row.get("summary") or row.get("description") or ""),
                     "icon": str(row.get("icon") or "")})
    return rows


def layer_rows(word: str, layers, visible_ids=()) -> list[dict]:








    rows = [i if i.get("depth") == 0 else dict(i, depth=0) for i in layers or []
            if isinstance(i, dict) and i.get("kind") == LAYER]
    if word:
        return rank_mentions(word, rows)
    seen = {str(i) for i in visible_ids or [] if str(i)}
    if seen:
        rows.sort(key=lambda r: str(r.get("value") or "") not in seen)
    return rows


def sheet_rows(word: str, items, connectors=None, plugins=None, labels=None, visible_ids=(),
               tools=None, local_country: str = "") -> list[dict]:












    try:
        provided = [i for i in items or [] if isinstance(i, dict)]
    except TypeError:
        provided = []
    labels = labels or {}
    layers = layer_rows(word, provided, visible_ids)
    sources = (source_rows(connectors, local_country=local_country) if connectors
               else [i for i in provided if i.get("kind") == SOURCE])
    built_tools = (tool_rows(tools) if tools is not None
                   else [i for i in provided if i.get("kind") == TOOL])
    own_skills = [i for i in provided if i.get("kind") == SKILL]

    def _emit_sections(pairs, per_group_map=None) -> list[dict]:
        out: list[dict] = []
        for key, rows in pairs:
            if not rows:
                continue
            cap = per_group_map.get(key, _PER_GROUP) if per_group_map else _PER_GROUP
            heading = str(labels.get(key) or "")
            if heading:
                out.append({"kind": "header", "label": heading})
            out.extend(rows[:cap])
        return out

    if not word:
        seen = {str(i) for i in visible_ids or [] if str(i)}
        on_map = [r for r in layers if str(r.get("value") or "") in seen] or layers
        local = [r for r in sources if r.get("local")]
        popular = [r for r in sources if r.get("popular") and not r.get("local")]
        top_sources = (local[:1] + popular)[:_EMPTY_SOURCES] or sources[:_EMPTY_SOURCES]
        hint = str(labels.get("hint") or "")
        out = _emit_sections(
            [("layers", on_map), ("skills", own_skills), ("tools", built_tools), ("sources", top_sources)],
            {"layers": _EMPTY_LAYERS, "skills": _EMPTY_SKILLS, "tools": _EMPTY_TOOLS, "sources": _EMPTY_SOURCES},
        )
        if hint:
            out.append({"kind": "footer", "label": hint})
        return out

    installed = (plugin_rows(plugins) if plugins
                 else [i for i in provided if i.get("kind") == PLUGIN])
    sections = [
        ("layers", layers),
        ("skills", rank_mentions(word, own_skills)),
        ("tools", rank_mentions(word, built_tools)),
        ("sources", rank_mentions(word, sources)),
        ("plugins", rank_mentions(word, installed)),
    ]

    shortcut = fold(word.strip())

    def leads(key, rows):
        if not rows:
            return False
        top = rows[0]
        if score_mention(word, str(top.get("label") or top.get("value") or ""))[0] == 0:
            return True
        return key == "tools" and any(shortcut in _TOOL_SHORTCUTS.get(row.get("value"), ()) for row in rows)

    sections.sort(key=lambda section: not leads(section[0], section[1]))
    return _emit_sections(sections)



_PER_GROUP = 5
_EMPTY_LAYERS = 3
_EMPTY_SKILLS = 3
_EMPTY_TOOLS = 4
_EMPTY_SOURCES = 4


def live_mentions(chips, name_of) -> list[dict]:









    kept = []
    for chip in chips or []:
        if not isinstance(chip, dict):
            continue
        if chip.get("kind") != LAYER:
            kept.append(chip)
            continue
        try:
            name = name_of(str(chip.get("value") or ""))
        except Exception:  # noqa: BLE001
            name = None
        if name is not None and str(name) == str(chip.get("label") or ""):
            kept.append(chip)
    return kept
