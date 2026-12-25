# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import unicodedata
from typing import Any


def fold_text(text: Any) -> str:

    raw = str(text or "")
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold()


def _flatten_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        parts: list[str] = []
        for key in ("name", "title", "text", "crs", "authid", "path"):
            val = value.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val)
        return parts
    if isinstance(value, (list, tuple, set, frozenset)):
        out: list[str] = []
        for item in value:
            out.extend(_flatten_strings(item))
        return out
    return []


def _extract_fields(item: dict[str, Any]) -> dict[str, str]:
    title = fold_text(item.get("title") or "")

    preview_parts = [
        *_flatten_strings(item.get("preview")),
        *_flatten_strings(item.get("summary")),
        *_flatten_strings(item.get("last_message")),
        *_flatten_strings(item.get("snippet")),
    ]
    messages = item.get("messages")
    if isinstance(messages, list):
        for msg in messages[:6]:
            if isinstance(msg, dict) and msg.get("text"):
                preview_parts.append(str(msg["text"])[:300])
    preview = fold_text(" ".join(preview_parts))

    crs_parts = [
        *_flatten_strings(item.get("crs")),
        *_flatten_strings(item.get("project_crs")),
        *_flatten_strings(item.get("crss")),
    ]
    crs = fold_text(" ".join(crs_parts))

    layer_parts = [
        *_flatten_strings(item.get("layers")),
        *_flatten_strings(item.get("layer_names")),
        *_flatten_strings(item.get("touched_layers")),
    ]
    layers = fold_text(" ".join(layer_parts))

    project = fold_text(item.get("project_path") or item.get("project") or "")

    date_parts = [
        str(item.get("updated_at") or ""),
        str(item.get("updated_at_iso") or ""),
        str(item.get("created_at") or ""),
        str(item.get("date") or ""),
    ]
    dates = fold_text(" ".join(p for p in date_parts if p))

    return {
        "title": title,
        "preview": preview,
        "crs": crs,
        "layers": layers,
        "project": project,
        "dates": dates,
    }


def _score_token(token: str, fields: dict[str, str]) -> int:

    if ":" in token:
        prefix, _, needle = token.partition(":")
        needle = needle.strip()
        if not needle:
            return 1
        if prefix in ("crs", "epsg"):
            return 80 if needle in fields["crs"] or needle in fields["title"] else 0
        if prefix in ("layer", "layers", "couche"):
            return 80 if needle in fields["layers"] or needle in fields["title"] else 0
        if prefix in ("date", "day", "year"):
            return 60 if needle in fields["dates"] else 0
        if prefix in ("project", "proj"):
            return 60 if needle in fields["project"] else 0

    best = 0
    title = fields["title"]
    if token in title:
        if title == token:
            best = max(best, 120)
        elif title.startswith(token):
            best = max(best, 100)
        else:
            best = max(best, 80)
    if token in fields["layers"]:
        best = max(best, 70)
    if token in fields["crs"]:
        best = max(best, 65)
    if token in fields["preview"]:
        best = max(best, 50)
    if token in fields["project"]:
        best = max(best, 40)
    if token in fields["dates"]:
        best = max(best, 30)
    return best


def filter_threads(threads: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:







    items = [item for item in (threads or ()) if isinstance(item, dict)]
    folded_query = fold_text(query).strip()
    if not folded_query:
        return list(items)
    tokens = [tok for tok in folded_query.split() if tok]
    if not tokens:
        return list(items)

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for index, item in enumerate(items):
        fields = _extract_fields(item)
        total = 0
        matched_all = True
        for tok in tokens:
            pts = _score_token(tok, fields)
            if pts <= 0:
                matched_all = False
                break
            total += pts
        if not matched_all:
            continue

        if len(tokens) > 1 and folded_query in fields["title"]:
            total += 40
        scored.append((-total, index, item))

    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored]
