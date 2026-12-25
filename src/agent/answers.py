# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


















from __future__ import annotations

from ..core import code_effects as ce
from ..core.protocol import Danger


class _RunAnswers:
    __slots__ = ("allowed", "denied", "code_class", "refused_costly")

    def __init__(self):
        self.allowed: dict[str, str] = {}
        self.denied: set[str] = set()
        self.code_class = ""
        self.refused_costly: set[str] = set()


class Answers:



    def __init__(self, settings):
        self._settings = settings
        self._runs: dict[str, _RunAnswers] = {}
        self._chat = ""
        self._chat_yes: dict[tuple, str] = {}

    def _kept(self, run_id: str) -> _RunAnswers:
        return self._runs.setdefault(run_id, _RunAnswers())

    def allow(self, run_id: str, key: str, danger: str) -> None:
        allowed = self._kept(run_id).allowed
        allowed[key] = Danger.most_dangerous(allowed.get(key), danger)

    def allows(self, run_id: str, key: str, danger: str) -> bool:


        granted = self._runs[run_id].allowed.get(key) if run_id in self._runs else None
        return granted is not None and Danger.RANK.get(danger, 2) <= Danger.RANK[granted]

    def deny(self, run_id: str, key: str) -> None:
        self._kept(run_id).denied.add(key)

    def denies(self, run_id: str, key: str) -> bool:
        return run_id in self._runs and key in self._runs[run_id].denied

    def allow_code(self, run_id: str, cls: str) -> None:
        kept = self._kept(run_id)
        kept.code_class = ce.higher(kept.code_class or ce.R, cls)

    def code_class(self, run_id: str) -> str:

        return self._runs[run_id].code_class if run_id in self._runs else ""

    def refuse_costly(self, run_id: str, key: str) -> None:
        self._kept(run_id).refused_costly.add(key)

    def refused_costly(self, run_id: str, key: str) -> bool:
        return run_id in self._runs and key in self._runs[run_id].refused_costly

    def end_run(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    def allow_chat(self, thread_id: str, key: str, danger: str, careful: bool) -> None:
        if not thread_id or not key:
            return
        if thread_id != self._chat:
            self.forget_chat()
            self._chat = thread_id
        self._chat_yes[(key, careful)] = Danger.most_dangerous(self._chat_yes.get((key, careful)), danger)

    def chat_allows(self, thread_id: str, key: str, danger: str, careful: bool) -> bool:


        if not key or not thread_id or thread_id != self._chat:
            return False
        given = [self._chat_yes.get((key, True)), None if careful else self._chat_yes.get((key, False))]
        return any(granted is not None and Danger.RANK.get(danger, 2) <= Danger.RANK[granted] for granted in given)

    def forget_chat(self, key: str = "") -> None:

        if key:
            for careful in (True, False):
                self._chat_yes.pop((key, careful), None)
            return
        self._chat, self._chat_yes = "", {}

    def project_allows(self, project_path: str, key: str) -> bool:

        return self._settings.is_allowed(project_path, key)
