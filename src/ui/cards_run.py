# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

from urllib.parse import urlsplit

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.background import start_kept_thread
from ..core.logger import log_warning
from ..core.numbers import as_float
from ..core.qt_compat import one_shot, qt_deleted
from .card_base import (
    _UNBOUNDED_PX,
    _Card,
    glyph_row,
    humanise_tool_name,
    local_decimal,
    mono_font,
    msg_kind_colour,
    msg_kind_icon,
    plain_label,
)
from .card_controls import (
    _ASK_CARD_QSS,
    _ASK_DONE_LINE_QSS,
    _ASK_DONE_QSS,
    _ASK_INPUT_QSS,
    _ASK_LABEL_QSS,
    _ASK_MARGINS,
    _ASK_TEXT_QSS,
    _BTN_GHOST_PILL,
    _BTN_PRIMARY_PILL,
    _BTN_QUIET_LINK,
    _PILL_PX,
    AnswerFooter,
    FoldMixin,
    _pill,
    ask_head,
)
from .cards_map_proposal import MapProposalMixin
from .code_block import CodeBlock
from .external_links import open_external_url
from .font_scale import scale_px_length, scale_qss_font_px
from .icons import pixmap_for
from .shared import AGENT_ACTION, AGENT_CARD_KIND, AGENT_REQUEST_ID, AGENT_REQUEST_IDS, tr
from .style import (
    FONT_BASE,
    FONT_BODY,
    FONT_HINT,
    INK,
    INK_2,
    INSET,
    LINE,
    RADIUS_CONTROL,
    SPACE_CARD,
    SPACE_OUTER,
    SPACE_TIGHT,
)
from .tool_describe import call_title, card_effect, source_text, spec
from .trace_tools import feature_look, tag_tile
from .widgets import ChatLabel, ElidedLabel, FlowLayout, Spinner


__all__ = [
    "ErrorCard",
    "InstallWaitCard",
    "PermissionCard",
    "QuotaPauseCard",
    "RunSummaryCard",
    "_ASK_CARD_QSS",
    "_ASK_DONE_QSS",
    "_ASK_INPUT_QSS",
    "_ASK_LABEL_QSS",
    "_ASK_MARGINS",
    "_ASK_TEXT_QSS",
    "_BTN_GHOST_PILL",
    "_BTN_PRIMARY_PILL",
    "_BTN_QUIET_LINK",
    "_PILL_PX",
    "_pill",
    "editable_fields",
    "plain_sentence",
    "title_and_reasons",
]


_STATUS_TITLE_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_BASE}px; font-weight: bold; color: {{colour}};"
    " background: transparent; border: none; }"
)
_MESSAGE_TEXT_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_BODY}px; color: {INK};"
    " background: transparent; border: none; }"
)


def _message_row(parent: QWidget, kind: str, text: str, title: bool = False) -> QWidget:



    colour = msg_kind_colour(kind)
    qss = _STATUS_TITLE_QSS.replace("{colour}", colour) if title else _MESSAGE_TEXT_QSS
    return glyph_row(parent, msg_kind_icon(kind), QColor(colour), text, qss,
                     "cardTitle" if title else "cardText")







_EDIT_MAX_LEN = 200
_EDIT_VISIBLE_ROWS = 4






_CODE_COLLAPSE_LINES = 12
_ADDRESSES_SHOWN = 8
_ADDRESS_MAX_CHARS = 600
_TILE_PX = 32
_FACT_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_HINT}px; color: {INK_2}; background: transparent; border: none; }}"
)
_REASON_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_BODY}px; font-weight: 400; color: {INK_2};"
    " background: transparent; border: none; }"
)
_ADDRESS_QSS = scale_qss_font_px(
    f"QLabel {{ font-size: {FONT_HINT}px; color: {INK_2}; background: {INSET};"
    f" border: 1px solid {LINE}; border-radius: {RADIUS_CONTROL}px; padding: 8px 8px; }}"
)


_CODE_EXPANDED_LINES = 30


def _writes_page(name: str) -> bool:
    declared = spec(name)
    return bool(declared is not None and declared.writes_page)


def _is_scalar(value) -> bool:
    if isinstance(value, bool) or value is None:
        return isinstance(value, bool)
    if isinstance(value, (int, float)):
        return True
    return isinstance(value, str) and len(value) <= _EDIT_MAX_LEN






_ALGORITHM_KEYS = ("algorithm_id", "algorithm")
_NOT_A_VALUE = ("TEMPORARY_OUTPUT",)


def _algorithm_inputs(algorithm_id: str) -> dict | None:


    if not algorithm_id:
        return None
    try:
        from qgis.core import QgsApplication

        alg = QgsApplication.processingRegistry().algorithmById(algorithm_id)
        if alg is None:
            return None
        return {d.name(): (d.description() or d.name()) for d in alg.parameterDefinitions()
                if not getattr(d, "isDestination", lambda: False)()}
    except Exception:  # noqa: BLE001
        return None


def _is_input_value(value) -> bool:
    if not _is_scalar(value):
        return False
    if isinstance(value, str):
        text = value.strip()
        if text.startswith(_NOT_A_VALUE) or "://" in text or _is_project_layer(text):
            return False
    return True


def _is_project_layer(text: str) -> bool:



    try:
        from qgis.core import QgsProject

        return QgsProject.instance().mapLayer(text) is not None
    except Exception:  # noqa: BLE001
        return False


def editable_fields(args, sentence: str = "") -> list:








    if not isinstance(args, dict):
        return []
    algorithm = next((str(args.get(k) or "") for k in _ALGORITHM_KEYS if args.get(k)), "")
    inputs = _algorithm_inputs(algorithm) if algorithm else None
    found = []
    for key in args:
        value = args[key]
        if key in _ALGORITHM_KEYS and algorithm:
            continue
        if _is_input_value(value):
            found.append(((str(key),), humanise_tool_name(str(key)), value))
        elif isinstance(value, dict):
            for sub in value:
                if not _is_input_value(value[sub]):
                    continue
                if inputs is not None and key == "parameters":
                    if sub not in inputs:
                        continue
                    label = inputs[sub]
                else:
                    label = humanise_tool_name(str(sub))
                found.append(((str(key), str(sub)), label, value[sub]))
    lowered = (sentence or "").lower()
    found.sort(key=lambda row: (row[1].lower() not in lowered,))
    return found


def _value_text(value) -> str:

    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _retyped(text: str, original):






    if isinstance(original, bool):
        return text.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(original, int):
        try:
            return int(_ungrouped(text))
        except (TypeError, ValueError):
            return text
    if isinstance(original, float):
        return _as_float(text)
    return text


def _ungrouped(text: str) -> str:







    raw = str(text or "").strip()
    for space in (" ", "\u00a0", "\u202f", "\u2009"):
        raw = raw.replace(space, "")
    return raw


def _as_float(text: str):












    raw = _ungrouped(text)
    if "," in raw:
        if "." in raw:
            raw = raw.replace(",", "")
        else:
            head, _, tail = raw.rpartition(",")
            if "," in head or not (1 <= len(tail) <= 2) or not tail.isdigit():
                return text
            raw = f"{head}.{tail}"
    return as_float(raw, text)


def _t(text: str) -> str:
    return QCoreApplication.translate("PermissionCard", text)


def _detects(name: str, args) -> bool:
    return name == "segment_objects" and isinstance(args, dict) and str(args.get("action") or "zone") == "zone"


def duration_text(seconds) -> str:

    if not seconds:
        return ""
    low, high = seconds
    if high < 90:
        low, high = (max(10, int(round(value / 10.0)) * 10) for value in (low, high))
        return _t("{n} s").format(n=high) if low == high else _t("{low} to {high} s").format(low=low, high=high)
    low, high = max(1, int(low // 60)), max(2, int(round(high / 60.0)))
    return _t("{n} min").format(n=high) if low >= high else _t("{low} to {high} min").format(low=low, high=high)


class PermissionCard(_Card, FoldMixin, MapProposalMixin):









    decided = pyqtSignal(str, str, object)

    _duration_ready = pyqtSignal(object)

    quiet = False

    _DECISION_TEXT = {
        "allow": QT_TRANSLATE_NOOP("PermissionCard", "Allowed"),
        "deny": QT_TRANSLATE_NOOP("PermissionCard", "Denied"),
    }

    def __init__(self, tool_call_id: str, sentence: str, args=None, parent=None, name: str = "",
                 addresses=None, grant: str = "", group: str = "", preview=None):
        super().__init__(None, parent, frame_qss=_ASK_CARD_QSS)
        self.set_margins(*_ASK_MARGINS)
        self._col.setSpacing(SPACE_OUTER)


        self.tool_call_id = tool_call_id


        self.group = str(group or "")
        self._grant = grant
        self._chat_offered = _offers_chat(grant)

        self._preview = dict(preview) if isinstance(preview, dict) else {}




        self._calls: list[dict] = []
        self._open: list[str] = []
        self.decision: str | None = None


        self._rebuild_timer: QTimer | None = None
        self.setToolTip(self.tr("Needs your approval"))
        self._remember(tool_call_id, sentence, args, name, addresses)
        self._body = self._build_body()
        self._col.addWidget(self._body)

        self._decision_row = QWidget(self)
        line = QHBoxLayout(self._decision_row)
        line.setContentsMargins(SPACE_TIGHT, 0, SPACE_TIGHT, 0)
        self._decision_line = ElidedLabel("", self._decision_row, mode=Qt.TextElideMode.ElideMiddle)
        self._decision_line.setObjectName("decisionLine")
        self._decision_line.setStyleSheet(_ASK_DONE_LINE_QSS)
        line.addWidget(self._decision_line, 1)
        self._decision_row.hide()
        self._col.addWidget(self._decision_row)

    def _detection_lines(self, body) -> None:



        plan = getattr(self, "_seg_plan", None)
        if plan:
            area = plan.get("area_km2") or 0
            body.addWidget(self._facts_row([
                ("lu.map", self.tr("{area} km²").format(area=local_decimal(area, 1 if area >= 1 else 2))
                 if area > 0 else "", self.tr("Zone outlined on the map")),
                ("lu.clock", duration_text(plan["range_s"]), ""),
                *self._leaves_fact()]))
            return
        if getattr(self, "_seg_planning", False):
            return
        self._seg_planning = True
        self._duration_ready.connect(self._plan_ready)
        args = dict(self.args)

        def plan() -> None:
            from ..geoai.segment import card_estimate

            answer = card_estimate(args)
            try:
                self._duration_ready.emit(answer)
            except RuntimeError:
                pass

        try:
            start_kept_thread(plan, name="ai-agent-seg-card")
        except (RuntimeError, OSError) as exc:

            log_warning(f"Detection estimate unavailable: {type(exc).__name__}")

    def _plan_ready(self, plan) -> None:
        if not plan or self.decision is not None or len(self._calls) != 1:
            return
        self._seg_plan = plan
        self._schedule_rebuild()

    def _remember(self, tool_call_id: str, sentence: str, args, name: str, addresses) -> None:




        urls: list[str] = []
        for url in addresses or []:
            url = str(url or "").strip()[:_ADDRESS_MAX_CHARS]
            if url and url not in urls:
                urls.append(url)
        args = dict(args or {})
        said = plain_sentence(sentence, args, name)
        self._calls.append({"id": tool_call_id, "sentence": said, "args": args, "name": name,
                            "addresses": urls[:_ADDRESSES_SHOWN],


                            "fields": [] if source_text(name, args)[0] or _writes_page(name) or _asks_image(name, args)
                            or _detects(name, args)
                            else editable_fields(args, said)})
        self._open.append(tool_call_id)

    def is_open(self) -> bool:

        return self.decision is None and bool(self._open)

    def add_call(self, tool_call_id: str, sentence: str, args=None, name: str = "",
                 addresses=None, group: str = "", grant: str = "") -> bool:


        if (not self.group or str(group or "") != self.group or not self.is_open()
                or tool_call_id in [c["id"] for c in self._calls]):
            return False
        self._remember(tool_call_id, sentence, args, name, addresses)

        self._chat_offered = self._chat_offered and _offers_chat(grant)
        if self._chat_btn is not None and not self._chat_offered:
            self._chat_btn.hide()
        self._schedule_rebuild()
        return True

    def resolve(self, tool_call_id: str) -> bool:






        if tool_call_id not in self._open:
            return not self._open
        self._open.remove(tool_call_id)
        if not self._open and getattr(self, "_image_ask", None) is not None:
            self._image_ask.close_ask()
        if self.decision is None and self._open:
            self._calls = [c for c in self._calls if c["id"] != tool_call_id]
            self.tool_call_id = self._open[0]
            self._schedule_rebuild()
        return not self._open

    def sentence_for(self, tool_call_id: str) -> str:

        for call in self._calls:
            if call["id"] == tool_call_id:
                return call["sentence"]
        return self.sentence

    def _schedule_rebuild(self) -> None:









        if self._rebuild_timer is None:
            self._rebuild_timer = one_shot(self, self._flush_rebuild, 0)
        if not self._rebuild_timer.isActive():
            self._rebuild_timer.start()

    def _flush_rebuild(self) -> None:



        if self.decision is None:
            self._rebuild()

    def _rebuild(self) -> None:
        old = self._body
        self._body = self._build_body()
        self._col.replaceWidget(old, self._body)
        old.hide()
        old.setParent(None)
        old.deleteLater()

    def cleanup(self) -> None:


        super().cleanup()
        if self._rebuild_timer is not None:
            self._rebuild_timer.stop()
        self._hide_map_preview()

    def _preview_lines(self) -> list[str]:





        found = self._preview
        labels = (("reads", self.tr("Reads: {}")), ("changes", self.tr("Changes: {}")),
                  ("deletes", self.tr("Deletes: {}")), ("adds", self.tr("Adds: {}")),
                  ("files_written", self.tr("Writes files: {}")),
                  ("files_deleted", self.tr("Deletes files: {}")),
                  ("algorithms", self.tr("Runs: {}")))
        lines = []
        for key, label in labels:
            items = [str(v) for v in found.get(key) or [] if str(v).strip()]
            if items:
                lines.append(label.format(", ".join(items)))
        missing = [str(v) for v in found.get("missing") or [] if str(v).strip()]
        if missing:
            lines.append(self.tr("Not in this project: {}").format(", ".join(missing)))
        return lines

    def _headline(self) -> str:
        sentences = [c["sentence"] for c in self._calls]
        if len(sentences) == 1:
            return sentences[0]
        if len(set(sentences)) == 1:
            return self.tr("{action}, {n} times.").format(action=sentences[0].rstrip(". "), n=len(sentences))
        return self.tr("{n} actions wait for your approval.").format(n=len(sentences))

    def _what_leaves(self, name: str, args) -> list[str]:


        action = str(args.get("action") or "") if isinstance(args, dict) else ""
        if name == "ai_segment" and action == "detect_auto":
            return [self.tr("A picture of this area is sent to our servers to find the objects.")]
        if name == "ai_segment" and action == "detect_points":
            return [self.tr("In Cloud AI mode, a picture of this area is sent to our servers.")]
        return []

    def _leaves_fact(self) -> list:

        said = (self.tr("A picture of this area is sent to our servers to make the image.")
                if _asks_image(self._calls[0]["name"], self.args)
                else self.tr("A picture of this area is sent to our servers to find the objects."))
        return [("lu.image", self.tr("Picture sent"), said)]

    def _facts_row(self, facts) -> QWidget:

        row = QWidget(self._body)
        row.setObjectName("permissionFacts")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_CARD + 4)
        for glyph, text, tip in facts:
            if not text:
                continue
            fact = QWidget(row)
            fact.setToolTip(tip)
            box = QHBoxLayout(fact)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(SPACE_TIGHT + 2)
            mark = QLabel(fact)
            mark.setPixmap(pixmap_for(mark, glyph, 12, QColor(INK_2)))
            mark.setStyleSheet("background: transparent;")
            box.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
            words = ElidedLabel(text, fact)
            words.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            words.setStyleSheet(_FACT_QSS)
            box.addWidget(words, 1)
            if tip:
                fact.setAccessibleName(f"{text}. {tip}")
            line.addWidget(fact)
        line.addStretch(1)
        return row

    def _feature_head(self, name: str, subject: str) -> QWidget:

        glyph, tone, title = feature_look(name)
        head = QWidget(self._body)
        lay = QHBoxLayout(head)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SPACE_CARD + 2)
        lay.addWidget(tag_tile(head, _TILE_PX, glyph, tone), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        head.text_label = ChatLabel(title, head, wrap=True, selectable=True)
        head.text_label.setObjectName("askText")
        head.text_label.setStyleSheet(_ASK_TEXT_QSS)
        words.addWidget(head.text_label)
        if subject:
            line = ChatLabel(subject, head, wrap=True, selectable=True)
            line.setObjectName("permissionSubject")
            line.setStyleSheet(_REASON_QSS)
            words.addWidget(line)
        lay.addLayout(words, 1)
        return head

    def _build_body(self) -> QWidget:

        grouped = len(self._calls) > 1
        first = self._calls[0]
        self.sentence = self._headline()
        self.addresses = []
        for call in self._calls:
            self.addresses.extend(u for u in call["addresses"] if u not in self.addresses)
        self.args = first["args"]

        self._body = QWidget(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE_OUTER)


        title, reasons = title_and_reasons(self.sentence, first["name"] if not grouped else "")

        self._proposal = None if grouped or self.addresses else self._read_proposal(first)
        if self._proposal is not None:
            self._address_well = self._address_btn = self.code_block = None
            self._fields, self._editors, self._form, self._edit_btn = [], [], None, None
            self._chat_btn = None
            self._body = self._build_proposal_body(self._proposal, first, reasons)
            self._tag_answers(self._answer_buttons)
            self._show_map_preview()
            return self._body
        self._image_ask = None
        if not grouped and not self.addresses and _asks_image(first["name"], self.args):

            from ..geoai.ask import ImageAsk

            glyph, tone, name = feature_look("generate_image")
            self._image_ask = head = ImageAsk(self.args, self._body, name,
                                              tag_tile(self._body, _TILE_PX // 2 + 4, glyph, tone))
            self._sentence = None
            reasons = ""
        elif not grouped and not self.addresses and _detects(first["name"], self.args):

            subject = title.partition(":")[2].strip() or title
            head = self._feature_head(first["name"], subject[:1].upper() + subject[1:])
            self._sentence = head.text_label
            reasons = ""
        else:
            head = ask_head(self._body, title)
            self._sentence = head.text_label
        body.addWidget(head)
        notes = [reasons] if reasons else []
        if not grouped and not self.addresses:
            notes.extend(self._what_leaves(first["name"], self.args))
        offers, _, folder = str(self._grant or "").partition("\n")
        offers = offers.split()
        if "server" in offers:
            notes.append(self.tr("Changes the data on its server; Undo cannot bring it back"))
        if "noundo" in offers:
            notes.append(self.tr("Undo cannot bring back the file this replaces"))
        if "answer" in offers:
            notes.append(self.tr("Also covers this tool on the same layers in this answer") if "server" in offers

                         else self.tr("Allow: later steps of this kind in this answer will not ask.")
                         if self._chat_offered
                         else self.tr("Also covers the next calls of this kind in this answer"))
        if self._chat_offered:
            notes.append(self.tr("For this chat: later scripts that save files or layer edits will not ask. "
                                 "Deleting still asks.") if first["name"] == "execute_code" else
                         self.tr("For this chat: later steps of this kind will not ask. Deleting still asks."))
        if "folder" in offers and folder:
            notes.append(self.tr("Allow lets AI Agent read and write in {folder} for this project.").format(
                folder=folder))
        if notes:
            notes_col = QVBoxLayout()
            notes_col.setContentsMargins(0, 0, 0, 0)
            notes_col.setSpacing(SPACE_TIGHT)
            for note in notes:
                line = ChatLabel(note, self._body, wrap=True, selectable=True)
                line.setObjectName("permissionReason")
                line.setStyleSheet(_REASON_QSS)
                notes_col.addWidget(line)
            body.addLayout(notes_col)
        if grouped and len({c["sentence"] for c in self._calls}) > 1:
            for call in self._calls:
                line = ChatLabel("· " + call["sentence"], self._body, wrap=True, selectable=True)
                line.setObjectName("permissionCallLine")
                line.setStyleSheet(_REASON_QSS)
                body.addWidget(line)
        self._address_well = None
        self._address_btn = None
        if self.addresses:

            body.addWidget(self._build_address_section(
                link_in_footer=not any(c["fields"] for c in self._calls)
                and (grouped or not source_text(first["name"], self.args)[0])))







        self.code_block: CodeBlock | None = None
        self._code_expanded = False
        self._code_toggle_btn = None
        self._code_open_btn = None
        self._code_open = False
        self._code_lines = 0
        code, language = ("", "") if grouped else source_text(first["name"], self.args)
        if self._image_ask is not None:
            body.addWidget(self._facts_row(self._leaves_fact()))
        if not grouped and not self.addresses and _detects(first["name"], self.args):
            self._detection_lines(body)
        preview_lines = [] if grouped else self._preview_lines()
        if preview_lines:
            preview_col = QVBoxLayout()
            preview_col.setContentsMargins(0, 0, 0, 0)
            preview_col.setSpacing(SPACE_TIGHT)
            for text in preview_lines:
                line = ChatLabel(text, self._body, wrap=True, selectable=True)
                line.setObjectName("permissionPreview")
                line.setStyleSheet(_REASON_QSS)
                preview_col.addWidget(line)
            body.addLayout(preview_col)
        if code:
            body.addWidget(self._build_code_section(code, language))

        self._fields = [f for call in self._calls for f in call["fields"]]
        self._editors: list = []
        self._form = None
        self._edit_btn = None
        if self._fields:
            self._form = self._build_form()
            self._form.hide()
            body.addWidget(self._form)

        footer = AnswerFooter(self._body)
        if self._fields:
            self._edit_btn = self._button(self.tr("Edit values"), _BTN_QUIET_LINK,
                                          self._toggle_form)
        deny = _pill(self._button(self.tr("Deny"), _BTN_GHOST_PILL,
                                  lambda: self._decide("deny")))
        self._allow_btn = _pill(self._button(self.tr("Allow"), _BTN_PRIMARY_PILL,
                                             lambda: self._decide("allow")))
        self._chat_btn = _pill(self._button(self.tr("For this chat"), _BTN_GHOST_PILL,
                                            lambda: self._decide("allow_chat"))) if self._chat_offered else None
        answers = [(deny, "deny"), *([(self._chat_btn, "allow_chat")] if self._chat_btn else []),
                   (self._allow_btn, "allow")]
        self._tag_answers(answers)

        for (before, _), (after, _) in zip(answers, answers[1:]):
            QWidget.setTabOrder(before, after)


        footer.set_widgets(self._edit_btn or self._code_open_btn or self._address_btn,
                           [button for button, _action in answers])
        body.addWidget(footer)
        return self._body

    def _tag_answers(self, answers) -> None:
        for button, action in answers:
            button.setObjectName("agentPermission" + "".join(p.capitalize() for p in action.split("_")))
            button.setProperty(AGENT_ACTION, action)
            button.setProperty(AGENT_REQUEST_ID, self.tool_call_id)

            button.setProperty(AGENT_REQUEST_IDS, ",".join(self._open))
            button.setProperty(AGENT_CARD_KIND, "permission")

    def _build_address_section(self, link_in_footer: bool = False) -> QWidget:




        host = QWidget(self._body)
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)
        hosts = []
        for url in self.addresses:
            name = (urlsplit(url).hostname or url) if "://" in url else url
            if name not in hosts:
                hosts.append(name)
        if _writes_page(self._calls[0]["name"]):
            reason = self.tr("The page links to {hosts}, a site the AI agent does not know.").format(
                hosts=", ".join(hosts[:3])) if len(hosts) == 1 else self.tr(
                "The page links to sites the AI agent does not know: {hosts}.").format(hosts=", ".join(hosts[:3]))
        else:
            reason = ""
        if reason:
            line = ChatLabel(reason, host, wrap=True)
            line.setObjectName("permissionReason")
            line.setStyleSheet(_REASON_QSS)
            col.addWidget(line)
        else:
            for name in hosts[:3]:
                first = next((u for u in self.addresses if "://" in u and urlsplit(u).hostname == name), "")
                site = self._button(name, _BTN_QUIET_LINK, lambda _c=False, u=first: self._open_site(u))
                site.setObjectName("permissionSite")
                site.setEnabled(bool(first))
                col.addWidget(site, 0, Qt.AlignmentFlag.AlignLeft)
        self._address_well = ChatLabel("\n".join(hosts + ["", *self.addresses]), host,
                                       wrap=True, selectable=True)
        self._address_well.setObjectName("permissionAddress")
        self._address_well.setFont(mono_font(FONT_HINT))
        self._address_well.setProperty("mono", True)
        self._address_well.setStyleSheet(_ADDRESS_QSS)
        self._address_well.hide()
        self._address_btn = self._button(self._address_link_text(False), _BTN_QUIET_LINK,
                                         self._toggle_address)
        self._address_btn.setObjectName("permissionShowAddress")
        if not link_in_footer:
            col.addWidget(self._address_btn, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self._address_well)
        return host

    def _open_site(self, url: str) -> None:

        open_external_url(url, parent=self.window())

    def _address_link_text(self, showing: bool) -> str:
        if showing:
            return self.tr("Hide the address") if len(self.addresses) == 1 else \
                self.tr("Hide the addresses")
        return self.tr("Show the address") if len(self.addresses) == 1 else \
            self.tr("Show the {n} addresses").format(n=len(self.addresses))

    def _toggle_address(self) -> None:
        showing = not self._address_well.isVisible()
        self._address_well.setVisible(showing)
        self._address_btn.setText(self._address_link_text(showing))

    def _build_code_section(self, code: str, language: str) -> QWidget:











        name = "script.py" if language == "python" else self.tr("expression")


        self.code_block = CodeBlock(code, name, language, self._body, line_cap=None, wrap=True)

        host = QWidget(self._body)
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)
        self._code_lines = len(code.splitlines()) or 1
        self._code_open_btn = self._button(self._code_link_text(False), _BTN_QUIET_LINK,
                                           self._toggle_code_open)
        self._code_open_btn.setObjectName("permissionShowCode")
        col.addWidget(self.code_block)
        self.code_block.set_visible_lines(_CODE_COLLAPSE_LINES)
        self._code_host = host
        host.hide()

        if self._code_lines > _CODE_COLLAPSE_LINES:
            self._code_toggle_btn = self._button(
                self.tr("Show all {n} lines").format(n=self._code_lines), _BTN_QUIET_LINK,
                self._toggle_code)
            self._code_toggle_btn.hide()
            col.addWidget(self._code_toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)
        return host

    def _code_link_text(self, showing: bool) -> str:
        if showing:
            return self.tr("Hide the code")
        return self.tr("View the code ({n} lines)").format(n=self._code_lines)

    def _toggle_code_open(self) -> None:

        if self.code_block is None:
            return



        self._code_open = not self._code_open
        showing = self._code_open
        self._code_host.setVisible(showing)
        if self._code_toggle_btn is not None:
            self._code_toggle_btn.setVisible(showing)
        if showing:
            self.code_block.scroll_to_start()
        self._code_open_btn.setText(self._code_link_text(showing))

    def _toggle_code(self) -> None:
        self._code_expanded = not self._code_expanded
        if self._code_expanded:
            self.code_block.set_visible_lines(_CODE_EXPANDED_LINES)
            self._code_toggle_btn.setText(self.tr("Show fewer lines"))
        else:
            self.code_block.set_visible_lines(_CODE_COLLAPSE_LINES)
            self._code_toggle_btn.setText(
                self.tr("Show all {n} lines").format(n=self._code_lines))

    def _toggle_form(self) -> None:


        if self._form is None:
            return
        showing = not self._form.isVisible()
        self._form.setVisible(showing)
        if self._chat_btn is not None:

            self._chat_btn.setVisible(not showing)
        if self._edit_btn is not None:
            self._edit_btn.setText(self.tr("Hide values") if showing else self.tr("Edit values"))

    def _build_form(self) -> QWidget:







        host = QWidget(self._body)
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACE_CARD)
        grouped = len(self._calls) > 1
        for call in self._calls:
            if not call["fields"]:
                continue
            if grouped:
                title = ChatLabel(call["sentence"], host, wrap=True, selectable=True)
                title.setObjectName("permissionFormCall")
                title.setStyleSheet(_REASON_QSS)
                col.addWidget(title)
            hidden: list = []
            for index, (path, label, value) in enumerate(call["fields"]):
                row = QWidget(host)
                lines = QHBoxLayout(row)
                lines.setContentsMargins(0, 0, 0, 0)
                lines.setSpacing(SPACE_OUTER)
                name = ElidedLabel(label, row)
                name.setStyleSheet(_ASK_LABEL_QSS)
                name.setFixedWidth(scale_px_length(92))
                name.setToolTip(".".join(path))
                lines.addWidget(name, 0, Qt.AlignmentFlag.AlignVCenter)
                editor = QLineEdit(_value_text(value), row)
                editor.setStyleSheet(_ASK_INPUT_QSS)
                editor.setFixedHeight(scale_px_length(_PILL_PX))
                editor.setClearButtonEnabled(False)
                lines.addWidget(editor)
                col.addWidget(row)
                self._editors.append((call["id"], path, value, editor))
                if index >= _EDIT_VISIBLE_ROWS:
                    row.hide()
                    hidden.append(row)
            if hidden:


                more = self._button(
                    self.tr("Show {n} more").format(n=len(hidden)), _BTN_QUIET_LINK, lambda: None)
                more.clicked.connect(lambda _=False, rows=hidden, button=more: self._show_rest(rows, button))
                col.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)
        return host

    @staticmethod
    def _show_rest(rows, button) -> None:
        for row in rows:
            row.show()
        button.hide()

    def edits(self, tool_call_id: str = "") -> dict:






        tool_call_id = tool_call_id or self._calls[0]["id"]
        args = next((c["args"] for c in self._calls if c["id"] == tool_call_id), {})
        changed: dict = {}
        for call_id, path, original, editor in self._editors:
            if call_id != tool_call_id:
                continue
            typed = _retyped(editor.text(), original)
            if typed == original and type(typed) is type(original):
                continue
            if len(path) == 1:
                changed[path[0]] = typed
            else:
                holder = changed.get(path[0])
                if not isinstance(holder, dict):
                    holder = dict(args.get(path[0]) or {})
                    changed[path[0]] = holder
                holder[path[1]] = typed
        return changed

    def _decide(self, decision: str) -> None:
        if self.decision is not None or not self._open:
            return

        changed = {cid: (self.edits(cid) if decision != "deny" else {}) for cid in self._open}
        image_ask = getattr(self, "_image_ask", None)
        if image_ask is not None and decision != "deny":
            changed[self._open[0]] = {**changed.get(self._open[0], {}), **image_ask.edits()}
        self.collapse("deny" if decision == "deny" else "allow")



        for tool_call_id in list(self._open):
            if tool_call_id in self._open:
                self.decided.emit(tool_call_id, decision, changed.get(tool_call_id) or None)

    def decision_text(self, decision: str | None = None) -> str:
        key = decision or self.decision or ""
        return self.tr(self._DECISION_TEXT[key]) if key in self._DECISION_TEXT else key

    def collapse(self, decision: str) -> None:


        self.decision = decision
        if getattr(self, "_image_ask", None) is not None:
            self._image_ask.close_ask()
        titles = [title_and_reasons(call["sentence"], call["name"])[0]
                  for call in self._calls] or [self.sentence]
        if len(titles) == 1:
            title = titles[0]
        elif len(set(titles)) == 1:
            title = self.tr("{action}, {n} times").format(action=titles[0], n=len(titles))
        else:
            title = self.tr("{n} actions").format(n=len(titles))
        if self._proposal is not None:
            title = self._sentence.text() if self._sentence is not None else title
        self._hide_map_preview(decision)
        self._decision_line.setText(f"{self.decision_text()} · {title}")
        self._body.setEnabled(False)
        self.fold_body(self._body, self._show_decision)

    def _show_decision(self) -> None:
        self._body.hide()
        if self.decision != "deny" or self.quiet:
            self.hide()
            return
        self._decision_row.show()
        self.set_frame(_ASK_DONE_QSS)
        self.set_margins(0, 0, 0, 0)
        self.setMaximumWidth(_UNBOUNDED_PX)







_SERVER_SAYS_IT_BETTER = ("execute_code",)



_SERVER_ADDS_TERMS = ("add_xyz_layer",)


def _offers_chat(grant) -> bool:
    return "chat" in str(grant or "").partition("\n")[0].split()


def _asks_image(name: str, args) -> bool:
    return name == "generate_image" and isinstance(args, dict) and str(args.get("action") or "generate") == "generate"


def title_and_reasons(sentence: str, name: str = "") -> tuple:










    text = " ".join(str(sentence or "").split())
    reasons = ""

    head, dot, rest = text.partition(". ")
    if not (dot and rest):
        head, dot, rest = text.partition("。")
    if dot and rest.strip():
        text, reasons = head, rest.strip()
    text = text.rstrip(". 。")
    if name in _SERVER_SAYS_IT_BETTER:
        for opening, closing in ((" (", ")"), ("（", "）")):
            if text.endswith(closing) and opening in text:
                text, _, inner = text[:-1].partition(opening)
                text = text.rstrip()
                reasons = f"{inner[:1].upper()}{inner[1:]}" + (f"{dot or '. '}{reasons}" if reasons else "")
                break
    return text, reasons


def plain_sentence(sentence: str, args=None, name: str = "") -> str:














    sentence = (sentence or "").strip()
    raw = not sentence or sentence.startswith(("Call ", "Run processing algorithm"))

    keep = name in _SERVER_SAYS_IT_BETTER or "credits" in sentence
    terms = sentence.partition(". ")[2].strip() if name in _SERVER_ADDS_TERMS else ""
    if name and (raw or not keep):
        sentence = call_title(name, args) or sentence
    if terms:
        sentence = f"{sentence.rstrip('. ')}. {terms}"
    if sentence and not sentence.endswith((".", "?", "!", "。", "？", "！")):

        cjk = "\u3040" <= sentence[-1] <= "\u9fff" or "\uf900" <= sentence[-1] <= "\ufaff"
        sentence += "。" if cjk else "."
    effect = card_effect(name, args)
    if sentence and effect:
        sentence = f"{sentence} {effect}"
    return sentence or tr("The AI agent wants to run this action.")


def run_ending(code: str, reason: str, fallback: str) -> tuple[str, str]:








    key = (str(code or ""), str(reason or ""))
    if key == ("PLUGIN_GONE", "gone"):
        return (tr("QGIS stopped responding during a step."),
                tr("The connection to QGIS dropped mid-step. Files written stay on disk; unsaved layers may be gone. "
                   "Reopen QGIS if needed, then Retry."))
    if key == ("PLUGIN_GONE", "frozen"):
        return (tr("QGIS stopped responding during a step and was closed. Your saved work is safe."),
                tr("That step did not finish. Files written stay on disk; unsaved and temporary layers are gone. It "
                   "may freeze QGIS again: try a smaller area or fewer layers."))
    if key == ("PLUGIN_GONE", "crashed"):
        return (tr("QGIS closed during a step. Your saved work is safe."),
                tr("That step did not finish. Files written stay on disk; unsaved and temporary layers are gone. It "
                   "may close QGIS again: try a smaller area or fewer layers."))
    if key == ("TIMEOUT", "preview_lost"):
        return (tr("Done. Only the map preview did not draw."),
                tr("QGIS stopped answering while drawing the preview. The result is on the map."))
    if key == ("TIMEOUT", "dropped"):
        return (tr("QGIS stopped responding. Your earlier steps are kept."),
                tr("A lighter request (smaller area, fewer layers, lower resolution) is more likely to finish."))
    if key == ("TIMEOUT", "card_silent"):
        return (tr("QGIS stopped responding while a card waited."),
                tr("That card's step has not run. Earlier steps are kept; send the message again to bring it back."))
    if key == ("TIMEOUT", "unanswered"):
        return (tr("QGIS stopped responding. Your earlier steps are kept."),
                tr("It may still be busy. Once QGIS responds, try a lighter request (smaller area, fewer layers)."))
    if key == ("LOOP_DETECTED", "loop"):
        return (tr("The AI agent got stuck on the same step."),
                tr("Earlier steps are kept. Rephrase or add a detail (a layer, a place, a value), then send again."))
    if key == ("MODEL_UNAVAILABLE", "stream_dropped"):
        return (tr("The answer was cut off. Ask again to carry on."), "")
    if key == ("MODEL_INCOMPLETE", "incomplete"):
        return (tr("No answer came back. Try again."),
                tr("A shorter or more precise request gets an answer sooner."))
    if key == ("MODEL_INCOMPLETE", "unexpected"):
        return (tr("Something went wrong on our side. Try again."),
                tr("The model kept sending an unreadable step. Earlier steps are kept."))
    if key == ("RATE_LIMITED", "rate_limited"):
        return (tr("Too many requests right now. Try again in a minute."),
                tr("A smaller area, or one task at a time, gets through sooner."))
    if key == ("INTERNAL", "internal"):
        return (tr("Something went wrong on our side. Try again."),
                tr("Earlier steps are kept. Report sends us the details."))
    if key == ("CONTEXT_TOO_LARGE", "context_too_large"):
        return (tr("This conversation is too long."), "")
    if key == ("INVALID_ARGS", "history_refused"):
        return (tr("The AI model can no longer read this conversation."),
                tr("Retry would send it again. Start a new chat to carry on."))
    if key == ("RESTARTED", "restart_loop"):
        return (tr("The AI agent service restarted twice during a step."),
                tr("Earlier steps are kept. A lighter request (smaller area, lower resolution) is more likely to "
                   "finish."))
    return _first_sentence(fallback)


def _says_in_one_line(text: str) -> bool:

    text = " ".join(str(text or "").split())
    return len(text) <= _ONE_LINE_CHARS and ". " not in text.rstrip(".")


_ONE_LINE_CHARS = 72


def _first_sentence(text: str) -> tuple[str, str]:

    text = " ".join(str(text or "").split())
    head, dot, rest = text.partition(". ")
    if dot and rest and len(head) > 12:
        return head + ".", rest
    return text, ""





_NO_RETRY = {("PLUGIN_GONE", "crashed"), ("PLUGIN_GONE", "frozen"), ("CONTEXT_TOO_LARGE", "context_too_large"),
             ("INVALID_ARGS", "history_refused")}
_NEW_CHAT = {("CONTEXT_TOO_LARGE", "context_too_large"), ("INVALID_ARGS", "history_refused")}


class ErrorCard(_Card):










    retry_requested = pyqtSignal(str)
    continue_requested = pyqtSignal(str)
    undo_retry_requested = pyqtSignal(str)
    new_chat_requested = pyqtSignal()

    def __init__(self, run_id: str | None, code: str, message: str,
                 retryable: bool, details: str = "", parent=None, continuable: bool = False,
                 more: str = "", new_chat: bool = False, glyph: bool = True):
        super().__init__("error", parent)
        self.run_id = run_id or ""
        self.code = code or ""
        self.message = message or ""
        self.more = more or ""
        self.details = details or ""
        if not glyph:
            text = plain_label(self.message, self)
            text.setObjectName("cardText")
            text.setWordWrap(True)
            text.setStyleSheet(_MESSAGE_TEXT_QSS)
            self._col.addWidget(text)
        else:
            self._col.addWidget(_message_row(self, "error", self.message))
        self._more_label = None
        if self.more:
            self._more_label = plain_label(self.more, self)
            self._more_label.setObjectName("cardDetails")
            self._more_label.setWordWrap(True)
            self._more_label.setStyleSheet(_REASON_QSS)
            self._col.addWidget(self._more_label)
            if _says_in_one_line(self.more):


                self._more_label = None
            else:
                self._more_label.hide()
        actions_host = QWidget(self)
        self._actions_layout = row = FlowLayout(actions_host, SPACE_CARD, SPACE_CARD)
        if new_chat:
            row.addWidget(_pill(self._button(self.tr("New chat"), _BTN_PRIMARY_PILL,
                                             lambda: self.new_chat_requested.emit())))



        if new_chat:
            pass
        elif continuable:
            row.addWidget(_pill(self._button(self.tr("Continue"), _BTN_PRIMARY_PILL, self._on_continue)))
        elif retryable:
            row.addWidget(_pill(self._button(self.tr("Retry"), _BTN_PRIMARY_PILL, self._on_retry)))


        self._undo_retry = None
        if retryable and self.run_id and not continuable:
            self._undo_retry = _pill(self._button(self.tr("Undo and retry"), _BTN_GHOST_PILL,
                                                  lambda: self.undo_retry_requested.emit(self.run_id)))
            self._undo_retry.hide()
            row.addWidget(self._undo_retry)
        if self._more_label is not None:
            self._more_btn = self._button(self.tr("Details"), _BTN_QUIET_LINK, self._toggle_more)
            row.addWidget(self._more_btn)



        if self.run_id:
            self._report = self._button(self.tr("Report"), _BTN_QUIET_LINK, self._on_report)
            row.addWidget(self._report)
        self._col.addWidget(actions_host)

    def _toggle_more(self) -> None:
        showing = self._more_label.isHidden()
        self._more_label.setVisible(showing)
        self._more_btn.setText(self.tr("Hide details") if showing else self.tr("Details"))

    def _on_report(self) -> None:
        self._report.setText(self.tr("Report"))
        try:
            from .feedback_dialog import show_feedback
            show_feedback(self, f"{self.message} {self.more}".strip(), self.run_id, entry="error_card")
        except Exception:  # noqa: BLE001
            if not qt_deleted(self._report):
                self._report.setText(f"{self.tr('Report')} · {tr('Failed')}")

    def _on_retry(self) -> None:
        self.retry_requested.emit(self.run_id)

    def set_undo_retry(self, available: bool) -> None:
        if self._undo_retry is not None:
            self._undo_retry.setVisible(bool(available))
            self._actions_layout.invalidate()

    def _on_continue(self) -> None:
        self.continue_requested.emit(self.run_id)



class InstallWaitCard(_Card):






    answered = pyqtSignal(str, str)

    def __init__(self, tool_call_id: str, name: str, parent=None):
        super().__init__(None, parent)

        self.tool_call_id = tool_call_id
        self.name = name
        self.answer: str | None = None
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_CARD)
        self._spinner = Spinner(14, None, self)
        line.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        text = plain_label(self.tr("Waiting for {name} to install").format(name=name), self)
        text.setObjectName("cardText")
        text.setWordWrap(True)
        text.setStyleSheet(_MESSAGE_TEXT_QSS)
        line.addWidget(text, 1)
        self._col.addLayout(line)
        footer = AnswerFooter(self)
        skip = self._button(self.tr("Skip"), _BTN_QUIET_LINK, lambda: self._answer(""))
        skip.setObjectName("installWaitSkip")
        manager = _pill(self._button(self.tr("Open Plugin Manager"), _BTN_PRIMARY_PILL, self._open_manager))
        manager.setObjectName("installWaitOpen")
        footer.set_widgets(skip, [manager])
        self._col.addWidget(footer)
        self._spinner.start()

    def _open_manager(self) -> None:
        try:
            from .cross_plugin_discovery import open_plugin_manager_later
            open_plugin_manager_later(self.name, "")
        except Exception:  # noqa: BLE001
            return

    def _answer(self, text: str) -> None:
        if self.answer is None:
            self.answered.emit(self.tool_call_id, text)

    def is_open(self) -> bool:
        return self.answer is None

    def open_page_id(self) -> str:
        return self.tool_call_id if self.answer is None else ""

    def collapse(self, answer: str = "", _tool_call_id: str = "") -> None:
        self.answer = answer or ""
        self._spinner.stop()

    def cleanup(self) -> None:
        self._spinner.stop()



class QuotaPauseCard(_Card):





    upgrade_requested = pyqtSignal()

    def __init__(self, run_id: str, message: str, parent=None, offer_pro: bool = True):
        super().__init__("warning", parent)
        self.run_id = run_id
        self.message = message or self.tr("The run is paused.")
        self._col.addWidget(_message_row(self, "warning", self.message))
        if not offer_pro:
            return
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(_pill(self._button(self.tr("Get Pro"), _BTN_GHOST_PILL,
                                         lambda: self.upgrade_requested.emit())))
        row.addStretch(1)
        self._col.addLayout(row)



class RunSummaryCard(_Card):











    _STATUS = {
        "done": ("success", QT_TRANSLATE_NOOP("RunSummaryCard", "Done")),
        "cancelled": ("neutral", QT_TRANSLATE_NOOP("RunSummaryCard", "Stopped")),
        "failed": ("error", QT_TRANSLATE_NOOP("RunSummaryCard", "Failed")),
        "quota": ("warning", QT_TRANSLATE_NOOP("RunSummaryCard", "Out of tasks")),
    }

    def __init__(self, status: str, summary: str = "", usage=None,
                 verification=None, duration_s=None, steps=None, parent=None, headed: bool = False):
        super().__init__(None, parent)
        self.status = status
        self.summary = summary or ""
        self.usage = usage if isinstance(usage, dict) else {}
        self.verification = verification
        self.duration_s = duration_s
        self.steps = steps
        kind, word = self._STATUS.get(status, ("neutral", QT_TRANSLATE_NOOP("RunSummaryCard", "Ended")))
        self._status_word = self.tr(word)
        self.set_kind(kind if kind != "neutral" else None)
        if not (headed and (self.summary or self.lines())):
            self._col.addWidget(_message_row(self, kind, self._status_word, title=True))
        if self.summary:
            text = plain_label(self.summary, self)
            text.setObjectName("cardText")
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._col.addWidget(text)
        for line in self.lines():
            label = plain_label(f"\u2022  {line}", self)
            label.setObjectName("cardText")
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._col.addWidget(label)

    def lines(self) -> list:
        return self._verification_lines(self.verification)

    @staticmethod
    def _verification_lines(verification, with_changes: bool = True) -> list:


        if not verification:
            return []
        if isinstance(verification, (list, tuple)):
            return [str(v) for v in verification if v]
        if isinstance(verification, dict):
            for key in ("lines", "checks", "items"):
                if isinstance(verification.get(key), (list, tuple)):
                    lines = [str(v) for v in verification[key] if v]
                    if with_changes and isinstance(verification.get("changes"), (list, tuple)):
                        lines += [str(v) for v in verification["changes"] if v]
                    return lines
            return [f"{humanise_tool_name(str(k))}: {v}" for k, v in verification.items()
                    if v not in (None, "")]
        return [str(verification)]

