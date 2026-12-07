# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




























from __future__ import annotations

import json
import time

from .logger import log, log_warning


KNOWN = {
    "suggestions": "no grey suggestion in the message box (controller's Suggester asks for none)",
    "dictation": "no microphone in the message box (Dictation.available)",
    "follow": "the map stays where the user left it during a run (follow.Follower)",
    "motion": "cards and rows land on their end state (card_base.reduced_motion); a widget that reads the "
              "system's own setting keeps moving",
    "sound": "no notification sound; the Dock bounce and taskbar flash stay (notify_sound.play)",
    "paste_cards": "a new paste stays words in the box (geo_paste.paste_card); a card already made is kept",





    "render.openui": "answers carry no openui block",
    "render.next_prompt": "no grey next message in the empty box",
    "render.crash_comment": "no card asking what the user was doing after a crash",
    "render.feedback_ask": "no 'Did this do what you wanted?' beside the thumbs",
    "render.report_offer": "the server's report_offer frame is not asked for",
    "render.compaction": "no divider where a long chat was compacted",
    "render.transcript_delta": "dictation sends the clip once stopped, no words while speaking",
    "geoai.image": "disables generate_image remotely for this plugin build",
    "geoai.segment": "disables segment_objects remotely for this plugin build",
}

KEPT_DAYS = 7
TRIP_AFTER = 2
_SETTINGS_KEY = "TerraLab/AIAgent/served_switches_off"


_OFF: frozenset = frozenset()
_TRIPPED: frozenset = frozenset()
_FAILURES: dict = {}
_kept_read = False


def _settings():
    from qgis.core import QgsSettings

    return QgsSettings()


def _read_kept() -> None:

    global _OFF, _kept_read
    _kept_read = True
    try:
        kept = json.loads(str(_settings().value(_SETTINGS_KEY, "", type=str) or "null"))
        if not isinstance(kept, dict) or not isinstance(kept.get("off"), list):
            return
        at = kept.get("at")
        if not isinstance(at, (int, float)) or not 0 <= time.time() - at <= KEPT_DAYS * 86400:
            return
        _OFF = frozenset(name for name in kept["off"] if isinstance(name, str) and name in KNOWN)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Kept switches not read: {exc}")
        return
    if _OFF:
        log(f"Switched off since the last session: {', '.join(sorted(_OFF))}")


def install(features) -> None:

    global _OFF, _kept_read
    _kept_read = True
    off = frozenset(name for name, value in features.items()
                    if value is False and isinstance(name, str) and name in KNOWN) \
        if isinstance(features, dict) else frozenset()
    if off != _OFF:
        log(f"Switched off by the server: {', '.join(sorted(off)) or 'nothing'}")
    _OFF = off
    try:
        store = _settings()
        if off:
            store.setValue(_SETTINGS_KEY, json.dumps({"at": int(time.time()), "off": sorted(off)}))
        else:
            store.remove(_SETTINGS_KEY)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Switches not kept for the next start: {exc}")


def on(name: str) -> bool:

    if not _kept_read:
        _read_kept()
    return name not in _OFF and name not in _TRIPPED


def attempt(name: str, function, *args, default=None):





    global _TRIPPED
    if not on(name):
        return default
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001
        count = _FAILURES[name] = _FAILURES.get(name, 0) + 1
        if count == 1:
            from .telemetry_errors import report_exception

            report_exception(error, "switch_trip", getattr(function, "__module__", "") or "", slot=name)
        if count >= TRIP_AFTER and name not in _TRIPPED:
            _TRIPPED = _TRIPPED | {name}
            log_warning(f"{name} failed {count} times and is off until QGIS restarts")
        return default


def off_names() -> tuple:

    if not _kept_read:
        _read_kept()
    return tuple(sorted(_OFF | _TRIPPED))


def reset() -> None:

    global _OFF, _TRIPPED, _kept_read
    _OFF = _TRIPPED = frozenset()
    _FAILURES.clear()
    _kept_read = False
