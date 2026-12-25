# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

import importlib
import importlib.util
import io
import os
import sys

from qgis.PyQt.QtCore import QCoreApplication

from ..core.logger import log_debug
from . import code_apart, code_clock, code_processing

_MANY_POINTS = 20_000
_MANY_PIXELS = 4_000_000
_ENCODED_IN_MEMORY = frozenset({"PNG", "JPEG", "GIF", "WEBP"})




LOADED_APART = frozenset({"numpy", "matplotlib", "PIL", "shapely", "pypdf"})


_PYPLOT = "matplotlib.pyplot"
_PYPLOT_NEEDS = ("matplotlib.font_manager", "matplotlib.figure", "matplotlib.widgets", "matplotlib.dates",
                 "matplotlib.image", "matplotlib.backends.backend_agg")


def tr(text: str) -> str:
    return QCoreApplication.translate("CodeLibraryCalls", text)


def load_apart(name: str, fromlist) -> None:


    top = name.split(".")[0]
    names = [name, *(f"{name}.{one}" for one in fromlist or () if _may_be_module(name, one))]
    wanted = []
    for one in names:
        wanted += _PYPLOT_NEEDS if one == _PYPLOT else [] if one.startswith("matplotlib.backends") else [one]
    wanted = [one for one in wanted if one not in sys.modules]
    context = code_processing.call_context() if wanted else None
    if context is None or not _installed(top):
        return
    work = code_apart.Work(_load, (wanted,))
    code_apart.wait_for(work, top, context)
    work.answer()


def _may_be_module(name: str, attr) -> bool:
    module = sys.modules.get(name)
    return isinstance(attr, str) and attr != "*" and (module is None or not hasattr(module, attr))


def _installed(top: str) -> bool:


    try:
        spec = importlib.util.find_spec(top)
    except (ImportError, ValueError):
        return False
    origin = spec.origin if spec is not None and spec.origin else ""
    folders = os.path.normcase(os.path.normpath(origin)).split(os.sep)
    return os.path.isabs(origin) and ("site-packages" in folders or "dist-packages" in folders)


def _load(names) -> None:
    for one in names:
        try:
            importlib.import_module(one)
        except Exception as exc:  # noqa: BLE001
            log_debug(f"load_apart: {one}: {type(exc).__name__}")


def traps() -> list:

    out = []
    shapely = sys.modules.get("shapely")
    if shapely is not None and hasattr(shapely, "count_coordinates"):
        out += [(shapely, name, judge, True) for name, judge in _SHAPE_CALLS.items()]
    image = getattr(sys.modules.get("PIL.Image"), "Image", None)
    if image is not None:
        out.append((image, "save", _image_saved, False))
    return out


def _shape_call(name: str):
    def judge(arm, *args, **kwargs):
        return None

    def instead(original, *args, **kwargs):
        context = code_processing.call_context()
        if context is None or not args or _points(args[0]) < _MANY_POINTS:
            return original(*args, **kwargs)
        work = code_apart.Work(original, args, kwargs)
        code_apart.wait_for(work, f"Shapely {name}", context)
        return work.answer()

    instead.takes_original = True
    judge.instead = instead
    return judge


_SHAPE_CALLS = {name: _shape_call(name) for name in ("union_all", "buffer")}


def _points(shapes) -> int:
    try:
        return int(sys.modules["shapely"].count_coordinates(shapes))
    except Exception:  # noqa: BLE001
        return 0


def _image_saved(arm, image, fp=None, *args, **kwargs):

    if isinstance(fp, (str, os.PathLike)):
        arm.judge_file(os.fsdecode(fp))


class _Encoded(io.BytesIO):


    stop = None

    def write(self, data) -> int:
        if self.stop is not None and (self.stop.is_set() or code_clock.clock_ran_out()):
            raise InterruptedError("stopped")
        return super().write(data)


def _encoded_apart(original, image, fp=None, format=None, **params):  # noqa: A002
    context = code_processing.call_context()
    kind = _format(image, fp, format, params) if context is not None else ""
    if kind not in _ENCODED_IN_MEMORY:

        return original(image, os.fspath(fp) if isinstance(fp, os.PathLike) else fp, format, **params)
    encoded = _Encoded()
    work = code_apart.Work(original, (image, encoded, kind), params)
    encoded.stop = work.stop
    code_apart.wait_for(work, tr("the image save"), context)
    work.answer()
    with open(fp, "wb") as out:
        out.write(encoded.getbuffer())
    return None


_encoded_apart.takes_original = True
_image_saved.instead = _encoded_apart


def _format(image, fp, given, params) -> str:

    pillow = sys.modules["PIL.Image"]
    frames = [image, *(params.get("append_images") or ())]

    if not isinstance(fp, (str, os.PathLike)) or any(type(frame) is not pillow.Image for frame in frames):
        return ""
    if sum(frame.width * frame.height for frame in frames) < _MANY_PIXELS:
        return ""
    if given:
        return str(given).upper()
    ending = os.path.splitext(os.fsdecode(fp))[1].lower()
    pillow.preinit()
    if ending not in pillow.EXTENSION:
        pillow.init()
    return pillow.EXTENSION.get(ending, "")
