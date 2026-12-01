# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import re


_TOKEN = re.compile(r"'(?:[^']|'')*'?|\"(?:[^\"]|\"\")*\"?|[A-Za-z_][A-Za-z0-9_]*|\s+|.", re.DOTALL)
_SIMPLE_CASE = re.compile(r"\bcase\s+(?!when\b)", re.IGNORECASE)


def searched_case(text: str) -> str:








    if not isinstance(text, str) or not _SIMPLE_CASE.search(text):
        return text
    return "".join(_rewrite(_TOKEN.findall(text)))


def _rewrite(tokens: list[str]) -> list[str]:
    out: list[str] = []
    frames: list[tuple[str | None, int]] = []
    depth = 0
    i = 0
    while i < len(tokens):
        part = tokens[i]
        word = part.upper()
        if part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
        elif word == "CASE":
            j = _next_word(tokens, i + 1)
            if j < len(tokens) and tokens[j].upper() != "WHEN":
                end = _operand_end(tokens, j)
                if end < len(tokens):
                    operand = "".join(_rewrite(tokens[j:end])).strip()
                    frames.append((operand, depth))
                    out.append(part + " ")
                    i = end
                    continue
            frames.append((None, depth))
        elif word == "WHEN" and frames and frames[-1][0] and frames[-1][1] == depth:
            out.append(f"WHEN ({frames[-1][0]}) =")
            i += 1
            continue
        elif word == "END" and frames and frames[-1][1] == depth:
            frames.pop()
        out.append(part)
        i += 1
    return out


def _next_word(tokens: list[str], i: int) -> int:
    while i < len(tokens) and tokens[i].isspace():
        i += 1
    return i


def _operand_end(tokens: list[str], i: int) -> int:

    depth = nested = 0
    while i < len(tokens):
        word = tokens[i].upper()
        if tokens[i] == "(":
            depth += 1
        elif tokens[i] == ")":
            depth -= 1
        elif word == "CASE":
            nested += 1
        elif word == "END" and nested:
            nested -= 1
        elif word == "WHEN" and not depth and not nested:
            return i
        i += 1
    return i
