# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import difflib
import os
import re

from qgis.core import QgsProject

from ..core.background import run_on_main_thread
from ..core.host_platform import is_remote_path, is_remote_target
from ..core.tool_registry import tool_error

_MAX_LAYERS = 5
_MAX_NEARBY = 5
_MAX_SCANNED = 500


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def _project_layers(stem: str) -> list[dict]:
    wanted = _key(stem)
    if not wanted:
        return []
    found = []
    for layer in QgsProject.instance().mapLayers().values():
        path = str(layer.source() or "").split("|", 1)[0]
        if not os.path.isabs(path):
            continue
        own = os.path.splitext(os.path.basename(path))[0]
        if wanted not in (_key(layer.name()), _key(own)):
            continue
        if not is_remote_path(path) and os.path.isfile(path):
            found.append({"name": layer.name(), "path": path})
            if len(found) >= _MAX_LAYERS:
                break
    return found


def _nearby(path: str) -> tuple[str, list[str]]:

    if is_remote_target(path):
        return "", []
    folder = os.path.dirname(path)
    while folder and not os.path.isdir(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            return "", []
        folder = parent
    if not folder:
        return "", []
    try:
        with os.scandir(folder) as entries:
            names = [entry.name for _, entry in zip(range(_MAX_SCANNED), entries)]
    except OSError:
        return folder, []

    ext = os.path.splitext(path)[1].lower()
    same = [name for name in names if os.path.splitext(name)[1].lower() == ext]
    close = difflib.get_close_matches(os.path.basename(path), same or names, n=_MAX_NEARBY, cutoff=0.6)
    return folder, [os.path.join(folder, name) for name in close]


def missing_file(path: str, message: str) -> dict:

    facts: dict = {}
    stem = os.path.splitext(os.path.basename(path.rstrip("/\\")))[0]
    layers = run_on_main_thread(_project_layers, stem)
    folder, close = _nearby(path)
    if layers:
        facts["project_layers"] = layers
    if close:
        facts["closest_in_folder"] = close
    elif folder and folder != os.path.dirname(path):
        facts["deepest_existing_folder"] = folder
    variant = "layer" if layers else ("closest" if close else "")
    return tool_error(message, "INVALID_ARGS", hint="missing_file", variant=variant, **facts)
