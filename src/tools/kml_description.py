# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import html as _html
import re
from html.parser import HTMLParser


_NULL_TOKENS = frozenset({"", "<null>", "null", "&lt;null&gt;"})

MIN_PAIRS = 2
_INT_RE = re.compile(r"^-?(?:0|[1-9]\d{0,17})$")
_FLOAT_RE = re.compile(r"^-?(?:\d+\.\d*|\.\d+|\d+(?:\.\d*)?[eE][-+]?\d+)$")



_FAST_TOKEN_RE = re.compile(
    r"<tr>\s*<td>([^<]*)</td>\s*<td>([^<]*)</td>\s*</tr>"
    r"|<([/]?[A-Za-z][A-Za-z0-9:-]*)([^<>]*)>"
    r"|([^<]+)"
    r"|(<)"
)
_TAG_START_ATTR_CHARS = frozenset(" \t\r\n/")
_NULL_FIRST_CHARS = frozenset("<nN& \t\r\n")


class _TableReader(HTMLParser):


    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[tuple[str, str]]]] = []
        self._tables: list[list] = []
        self._rows: list[list] = []
        self._cells: list[list] = []
        self.outside: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._tables.append([])
        elif tag == "tr" and self._tables:
            self._rows.append([])
        elif tag in ("td", "th") and self._rows:
            self._cells.append([tag, []])
        elif tag == "br" and self._cells:
            self._cells[-1][1].append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cells:
            kind, parts = self._cells.pop()
            if self._rows:
                self._rows[-1].append((kind, " ".join("".join(parts).split())))
        elif tag == "tr" and self._rows:
            row = self._rows.pop()
            if self._tables:
                self._tables[-1].append(row)
        elif tag == "table" and self._tables:
            self.tables.append(self._tables.pop())

    def handle_data(self, data):
        if self._cells:
            self._cells[-1][1].append(data)
        elif not self._rows and data.strip():
            self.outside.append(data.strip())


def _pairs_of(rows: list) -> tuple[list[tuple[str, str]], bool]:

    cells = [row for row in rows if row]
    if (len(cells) == 2 and len(cells[0]) == len(cells[1]) >= 2
            and all(kind == "th" for kind, _ in cells[0]) and not all(kind == "th" for kind, _ in cells[1])):
        return [(name, value) for (_k, name), (_v, value) in zip(cells[0], cells[1]) if name], False
    pairs, other = [], False
    for row in cells:
        if len(row) == 2 and row[0][1]:
            pairs.append((row[0][1], row[1][1]))
        elif len(row) >= 3:
            other = True

    return pairs, other


def _clean_cell_text(value: str, unescape=_html.unescape) -> str:
    if "&" in value:
        value = unescape(value)
    if (
        not value
        or (
            value.isascii()
            and value[0] != " "
            and value[-1] != " "
            and "  " not in value
            and "\n" not in value
            and "\t" not in value
            and "\r" not in value
        )
    ):
        return value
    return " ".join(value.split())


def _parse_fallback(text: str) -> tuple[list[tuple[str, str]], bool]:
    reader = _TableReader()
    try:
        reader.feed(text)
        reader.close()
    except Exception:  # noqa: BLE001
        return [], True
    pairs: list[tuple[str, str]] = []
    leftover = bool(reader.outside)
    for rows in reader.tables:
        found, other = _pairs_of(rows)
        pairs.extend(found)
        leftover = leftover or other
    if len(pairs) < MIN_PAIRS:
        return [], bool(text.strip())
    return pairs, leftover


def _parse_fast(text: str, low: str) -> tuple[list[tuple[str, str]], bool] | None:
    if (
        "<!" in text
        or "<?" in text
        or "<script" in low
        or "<style" in low
        or "<textarea" in low
        or "<title" in low
    ):
        return None
    tables: list[list[list[tuple[str, str]]]] = []
    t_stack: list[list] = []
    r_stack: list[list] = []
    c_stack: list[tuple[str, list[str]]] = []
    outside = False
    unescape = _html.unescape
    clean = _clean_cell_text
    for k_raw, v_raw, tag_raw, attrs, data, bad in _FAST_TOKEN_RE.findall(text):
        if tag_raw:
            if attrs:
                has_dq = '"' in attrs
                has_sq = "'" in attrs
                if (has_dq and has_sq) or (has_dq and (attrs.count('"') & 1)) or (has_sq and (attrs.count("'") & 1)):
                    return None
                c0 = attrs[0]
                if c0 not in _TAG_START_ATTR_CHARS or (c0 == "/" and attrs != "/"):
                    return None
                self_close = attrs[-1] == "/"
            else:
                self_close = False
            tag = tag_raw.lower()
            if tag[0] != "/":
                if tag == "td" or tag == "th":
                    if r_stack:
                        if self_close:
                            r_stack[-1].append((tag, ""))
                        else:
                            c_stack.append((tag, []))
                elif tag == "tr":
                    if t_stack:
                        if self_close:
                            t_stack[-1].append([])
                        else:
                            r_stack.append([])
                elif tag == "table":
                    if self_close:
                        tables.append([])
                    else:
                        t_stack.append([])
                elif tag == "br" and c_stack:
                    c_stack[-1][1].append(" ")
            else:
                if self_close or (attrs and attrs.strip()):
                    return None
                if tag == "/td" or tag == "/th":
                    if c_stack:
                        kind, parts = c_stack.pop()
                        if r_stack:
                            raw = parts[0] if len(parts) == 1 else "".join(parts)
                            r_stack[-1].append((kind, " ".join(raw.split())))
                elif tag == "/tr":
                    if r_stack:
                        row = r_stack.pop()
                        if t_stack:
                            t_stack[-1].append(row)
                elif tag == "/table":
                    if t_stack:
                        tables.append(t_stack.pop())
        elif data:
            if c_stack:
                if "&" in data:
                    data = unescape(data)
                c_stack[-1][1].append(data)
            elif not r_stack and not outside:
                if "&" in data:
                    data = unescape(data)
                if data.strip():
                    outside = True
        elif bad:
            return None
        else:
            if not t_stack or r_stack or c_stack:
                return None
            t_stack[-1].append([("td", clean(k_raw, unescape)), ("td", clean(v_raw, unescape))])
    pairs: list[tuple[str, str]] = []
    leftover = outside
    for rows in tables:
        found, other = _pairs_of(rows)
        pairs.extend(found)
        leftover = leftover or other
    if len(pairs) < MIN_PAIRS:
        return [], bool(text.strip())
    return pairs, leftover


def parse(html) -> tuple[list[tuple[str, str]], bool]:







    text = str(html or "")
    if "<" not in text:
        return [], bool(text.strip())
    low = text.lower()
    if "<table" not in low:
        return [], bool(text.strip())
    fast = _parse_fast(text, low)
    if fast is not None:
        return fast
    return _parse_fallback(text)


def null_value(value: str) -> bool:
    if not value:
        return True
    if value[0] not in _NULL_FIRST_CHARS:
        return False
    return value.strip().lower() in _NULL_TOKENS


class Columns:


    def __init__(self, taken: set | None = None):

        self._taken = taken if taken is not None else set()
        self.names: dict[str, str] = {}
        self._kind: dict[str, str] = {}
        self._valued: set[str] = set()
        self.tabular = 0
        self.leftover = 0
        self.seen = 0

    def column(self, key: str) -> str:
        name = self.names.get(key)
        if name is None:
            base = " ".join(key.split())[:60] or "field"
            name, number = base, 2
            while name.casefold() in self._taken:
                name, number = f"{base}_{number}", number + 1
            self._taken.add(name.casefold())
            self.names[key] = name
            self._kind[name] = "int"
        return name

    def read(self, html) -> dict:

        if html is None or not str(html).strip():
            return {}
        self.seen += 1
        pairs, leftover = parse(html)
        if leftover:
            self.leftover += 1
        if not pairs:
            return {}
        self.tabular += 1
        row = {}
        kinds = self._kind
        valued = self._valued
        names = self.names
        int_match = _INT_RE.match
        float_match = _FLOAT_RE.match
        for key, value in pairs:
            name = names.get(key)
            if name is None:
                name = self.column(key)
            if not value or (value[0] in _NULL_FIRST_CHARS and value.strip().lower() in _NULL_TOKENS):
                row.setdefault(name, None)
                continue
            row[name] = value
            valued.add(name)
            kind = kinds[name]
            if kind != "text":
                if kind == "int":
                    if not int_match(value):
                        kinds[name] = "float" if float_match(value) else "text"
                elif not (int_match(value) or float_match(value)):
                    kinds[name] = "text"
        return row

    def kind(self, name: str) -> str:
        return self._kind.get(name, "text") if name in self._valued else "text"

    def worth_it(self) -> bool:

        return self.tabular > 0 and self.tabular * 2 >= self.seen

    def keeps_raw(self) -> bool:

        return self.leftover > 0 or self.tabular < self.seen
