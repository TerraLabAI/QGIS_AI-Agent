# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later















from __future__ import annotations

import os
import re
import time
import uuid

from .host_platform import retry_file_op
from .writeback import write_atomic

NAME_CHARS = 80
WHEN_CHARS = 300
BODY_CHARS = 2000

SENT_MAX = 8
NAMED_WHEN = "this message names it"

STORED_MAX = 64

FILE_MAX_BYTES = 65_536
_DIR_NAME = os.path.join("ai_agent", "skills")
_SAFE_ID = re.compile(r"^[a-z0-9]{8,32}$")
_FRONT_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")
_BLOCK_MARKS = frozenset({">", "|", ">-", "|-", ">+", "|+"})

_draft: dict | None = None


def offer_draft(name, when, body) -> bool:




    global _draft
    draft = {"id": "", "name": _one_line(name, NAME_CHARS), "when": _one_line(when, WHEN_CHARS),
             "body": _tidy(body), "enabled": True}
    if not draft["name"] or not draft["body"]:
        return False
    _draft = draft
    return True


def take_draft() -> dict | None:
    global _draft
    draft, _draft = _draft, None
    return draft


def skills_dir() -> str:

    try:
        from qgis.core import QgsApplication

        root = str(QgsApplication.qgisSettingsDirPath() or "").strip()
    except Exception:  # noqa: BLE001
        return ""
    return os.path.join(root, _DIR_NAME) if root else ""


def _one_line(text, cap: int) -> str:
    return " ".join(str(text or "").split())[:cap].strip()


def _tidy(body) -> str:
    return "\n".join(line.rstrip() for line in str(body or "").replace("\r\n", "\n").split("\n")).strip()


def clean(skill: dict) -> dict:

    skill_id = str(skill.get("id") or "")
    if not _SAFE_ID.match(skill_id):
        skill_id = uuid.uuid4().hex[:12]
    return {"id": skill_id, "name": _one_line(skill.get("name"), NAME_CHARS),
            "when": _one_line(skill.get("when"), WHEN_CHARS), "body": _tidy(skill.get("body"))[:BODY_CHARS].strip(),
            "enabled": bool(skill.get("enabled", True))}


def to_text(skill: dict) -> str:

    return ("---\n"
            f"name: {skill['name']}\n"
            f"description: {skill['when']}\n"
            f"enabled: {'true' if skill['enabled'] else 'false'}\n"
            "---\n\n"
            f"{skill['body']}\n")


def _parse(text) -> tuple:


    text = str(text or "").lstrip("\ufeff").replace("\r\n", "\n")
    match = _FRONT_RE.match(text)
    front: dict = {}
    if not match:
        return front, text
    key = ""
    for line in match.group(1).splitlines():
        found = _KEY_RE.match(line)
        if found:
            key = found.group(1).lower()
            value = found.group(2).strip()
            front[key] = "" if value in _BLOCK_MARKS else value.strip("\"'")
        elif key and line[:1] in (" ", "\t") and line.strip():
            front[key] = (front[key] + " " + line.strip()).strip()
    return front, text[match.end():]


def from_text(text: str, skill_id: str = "") -> dict | None:




    front, body = _parse(text)
    skill = clean({"id": skill_id, "name": front.get("name"), "when": front.get("description"),
                   "body": body, "enabled": front.get("enabled", "true").lower() != "false"})
    return skill if skill["name"] and skill["body"] else None


def read_import(path: str) -> tuple:




    from .text_encoding import detect_encoding, python_codec

    try:
        if os.path.getsize(path) > FILE_MAX_BYTES:
            return None, "large"
        with open(path, "rb") as handle:
            raw = handle.read()
        text = raw.decode(python_codec(detect_encoding(raw)))
    except (OSError, UnicodeError, LookupError):
        return None, "unreadable"
    front, body = _parse(text)
    if not _tidy(body):
        return None, "empty"

    stem = os.path.splitext(os.path.basename(path))[0]
    if stem.upper() == "SKILL":
        stem = os.path.basename(os.path.dirname(os.path.abspath(path))) or stem
    name = _one_line(front.get("name") or stem.replace("_", " ").replace("-", " "), NAME_CHARS)
    return {"id": "", "name": name, "when": _one_line(front.get("description"), WHEN_CHARS),
            "body": _tidy(body), "enabled": True}, ""


def read_file(path: str) -> dict | None:

    try:
        if os.path.getsize(path) > FILE_MAX_BYTES:
            return None
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return None
    name = os.path.splitext(os.path.basename(path))[0]
    return from_text(text, name if _SAFE_ID.match(name) else "")


def mine() -> list:

    folder = skills_dir()
    if not folder or not os.path.isdir(folder):
        return []
    found = []
    try:
        names = sorted(os.listdir(folder))[:STORED_MAX * 2]
    except OSError:
        return []
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() != ".md" or not _SAFE_ID.match(stem):
            continue
        path = os.path.join(folder, name)
        skill = read_file(path)
        if skill is not None:
            try:
                made = os.path.getmtime(path)
            except OSError:
                made = time.time()
            found.append((made, skill))
    return [skill for _made, skill in sorted(found, key=lambda pair: pair[0])][:STORED_MAX]


def save(skill: dict) -> dict | None:

    skill = clean(skill)
    folder = skills_dir()
    if not folder or not skill["name"] or not skill["body"]:
        return None
    path = os.path.join(folder, skill["id"] + ".md")
    try:
        made = os.stat(path)
    except OSError:
        made = None
    try:
        os.makedirs(folder, exist_ok=True)
        write_atomic(path, to_text(skill))
    except OSError:
        return None
    if made is not None:

        try:
            os.utime(path, ns=(made.st_atime_ns, made.st_mtime_ns))
        except OSError:
            pass
    return skill


def free_name(name: str, skill_id: str = "") -> str:

    name = _one_line(name, NAME_CHARS)
    taken = {skill["name"].casefold() for skill in mine() if skill["id"] != skill_id}
    free, number = name, 2
    while free.casefold() in taken:
        end = f" {number}"
        free, number = name[:NAME_CHARS - len(end)].rstrip() + end, number + 1
    return free


def delete(skill_id: str) -> bool:
    folder = skills_dir()
    if not folder or not _SAFE_ID.match(str(skill_id or "")):
        return False
    try:
        retry_file_op(os.remove, os.path.join(folder, skill_id + ".md"))
    except OSError:
        return False
    return True


def export(skill: dict, path: str) -> bool:

    try:
        write_atomic(path, to_text(clean(skill)))
    except OSError:
        return False
    return True


def for_request(named=()) -> list:



    rows = mine()
    asked = [{**s, "when": NAMED_WHEN} for s in rows if s["id"] in named]
    rest = [s for s in rows if s["enabled"] and s["id"] not in named]
    return [{"name": s["name"], "when": s["when"], "body": s["body"]} for s in (asked + rest)[:SENT_MAX]]
