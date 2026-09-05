# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

























from __future__ import annotations

IMPROVE_ENABLED_KEY = "TerraLab/improve_enabled"



IMPROVE_CHOSEN_KEY = "TerraLab/improve_chosen"



_served_default = True


def set_served_default(value) -> None:

    global _served_default
    if isinstance(value, bool):
        _served_default = value







_SESSION_CHOICE: bool | None = None


def is_improve_enabled(settings=None) -> bool:







    if _SESSION_CHOICE is not None:
        return _SESSION_CHOICE
    try:
        from .settings import profile_settings

        target = settings if settings is not None else profile_settings()
        stored = bool(target.value(IMPROVE_ENABLED_KEY, True, type=bool))
        if not stored or bool(target.value(IMPROVE_CHOSEN_KEY, False, type=bool)):
            return stored
        return _served_default
    except Exception:  # nosec B110
        return False


def follows_default(settings=None) -> bool:

    if _SESSION_CHOICE is not None:
        return False
    try:
        from .settings import profile_settings

        target = settings if settings is not None else profile_settings()
        return (bool(target.value(IMPROVE_ENABLED_KEY, True, type=bool))
                and not bool(target.value(IMPROVE_CHOSEN_KEY, False, type=bool)))
    except Exception:  # nosec B110
        return False


def is_improve_chosen(settings=None) -> bool:

    if _SESSION_CHOICE is not None:
        return True
    try:
        from .settings import profile_settings

        target = settings if settings is not None else profile_settings()
        return bool(target.value(IMPROVE_CHOSEN_KEY, False, type=bool))
    except Exception:  # nosec B110
        return False


def set_improve_enabled(enabled: bool, settings=None) -> bool:

    global _SESSION_CHOICE

    _SESSION_CHOICE = bool(enabled)
    try:
        from .settings import profile_settings

        target = settings if settings is not None else profile_settings()
        target.setValue(IMPROVE_ENABLED_KEY, bool(enabled))
        target.setValue(IMPROVE_CHOSEN_KEY, True)
    except Exception:  # noqa: BLE001
        return False
    return True
