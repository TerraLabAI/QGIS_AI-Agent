# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









from __future__ import annotations

import sys
import weakref
from typing import Callable

ON_WINDOWS = sys.platform == "win32"
_INIT: list = []


def shared() -> bool:
    return ON_WINDOWS and "lxml.etree" in sys.modules


def _init_parser():
    if not _INIT:
        try:
            import ctypes


            _INIT.append(ctypes.PyDLL("libxml2.dll").xmlInitParser)
        except (OSError, AttributeError):
            _INIT.append(None)
    return _INIT[0]


def wake(importing: bool = False) -> None:




    if shared() or (importing and ON_WINDOWS):
        init = _init_parser()
        if init is not None:
            init()


def empty(names: dict) -> None:

    if not shared():
        names.clear()
        return
    for key in list(names):
        wake()
        names.pop(key, None)
    wake()


class _Witness:


    def __del__(self):
        wake()


def wakes_as_it_closes(holder):



    try:
        holder._terralab_wakes = _Witness()
    except (AttributeError, TypeError, RuntimeError):
        pass
    return holder


def dataset(opened):

    if not ON_WINDOWS or not hasattr(opened, "this"):
        return opened
    held = weakref.ref(opened)

    def closing(name: str) -> Callable:
        def close(*args, **kwargs):
            owner = held()
            try:
                return None if owner is None else getattr(type(owner), name)(owner, *args, **kwargs)
            finally:
                wake()

        return close

    for name in ("Close", "Destroy", "Release"):
        if hasattr(type(opened), name):
            setattr(opened, name, closing(name))
    return wakes_as_it_closes(opened)
