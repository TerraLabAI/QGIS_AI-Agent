# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import os
import shutil
import sys
import uuid
import zipfile
from collections.abc import Callable

from .host_platform import remove_quietly, resolved, retry_file_op
from .logger import log, log_warning

_VARIABLES = ("TMP", "TEMP") if sys.platform == "win32" else ("TMPDIR",)

_MOST_BYTES = 300 * 1024 * 1024

_ROOM_BYTES, _ROOM_TIMES = 500 * 1024 * 1024, 12

_held: dict | None = None

_left: list = []

kept = ""


def begin(path: str, temp: Callable[[], str], keep: bool = True) -> None:

    global _held
    end()
    linux = sys.platform.startswith("linux")
    if not (path.lower().endswith(".qgz") if keep else not linux):
        return
    root = temp()
    if not root:
        return
    folder = os.path.join(root, f"qgis-save-{uuid.uuid4().hex[:12]}")
    try:
        if sys.platform == "win32":
            os.mkdir(folder)
        else:
            os.mkdir(folder, 0o700)
    except OSError as exc:
        log_warning(f"Project saved without a temp folder of its own: {exc}")
        return
    _held = held = {"folder": folder, "target": resolved(path) if keep else "", "had": False, "copy": "", "before": {},
                    "stamp": _stamp(resolved(path)) if keep else None}
    if keep:
        _keep_last(held)

    if not linux:
        held["before"] = {name: os.environ.get(name) for name in _VARIABLES}
        for name in _VARIABLES:
            os.environ[name] = folder


def _keep_last(held: dict) -> None:
    copy = os.path.join(held["folder"], "previous.qgz")
    try:
        stat = os.stat(held["target"])
        held["had"] = _state(held["target"]) == "whole"
        room = shutil.disk_usage(held["folder"]).free
        if not held["had"] or stat.st_size > _MOST_BYTES or room < _ROOM_BYTES + _ROOM_TIMES * stat.st_size:
            return
        shutil.copyfile(held["target"], copy)
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        held["copy"] = copy
    except FileNotFoundError:
        pass
    except OSError as exc:
        remove_quietly(copy)
        log_warning(f"The project's last file was not copied before its save: {exc}")


def _stamp(path: str) -> tuple:
    try:
        stat = os.stat(path)
    except OSError:
        return ()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def over(error: bool) -> bool | None:



    if _held is None or error:
        return True
    return _stamp(_held["target"]) != _held["stamp"] if _held["target"] else None


def _state(path: str) -> str:

    try:
        with open(path, "rb") as file:
            return "whole" if zipfile.is_zipfile(file) else "cut"
    except FileNotFoundError:
        return "gone"


def end(failed: bool | None = None) -> bool:





    global _held, kept
    held, _held = _held, None
    if held is None:
        _clear_left()
        return False
    for name, value in held["before"].items():
        if os.environ.get(name) != held["folder"]:
            continue
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    put_back = False
    if held["had"]:
        try:
            try:
                state = retry_file_op(_state, held["target"])
            except OSError:
                if failed is not False:
                    raise
                state = "whole"
            if state == "cut" or (state == "gone" and failed is not False):
                if not held["copy"]:
                    raise OSError("no copy was made")
                if state == "cut":
                    retry_file_op(os.remove, held["target"])
                retry_file_op(shutil.copy2, held["copy"], held["target"])
                put_back = True
                log(f"The save failed: the project's last file was put back ({held['target']})")
        except OSError as exc:
            log_warning(f"The save failed and the project's last file could not be put back ({exc}): "
                        f"what is left of both is kept in {held['folder']}")
            kept = held["folder"]
            return False
    if held["copy"]:
        remove_quietly(held["copy"])
    try:

        for name in os.listdir(held["folder"]):
            if name.startswith("qgis-project-") and name.endswith(".zip"):
                remove_quietly(os.path.join(held["folder"], name))
    except OSError:
        pass
    _left.append(held["folder"])
    _clear_left()
    if put_back and failed is not None:
        from qgis.core import QgsProject

        QgsProject.instance().setDirty(True)
    return put_back


def _clear_left() -> None:
    for folder in reversed(_left[:]):
        try:
            os.rmdir(folder)
        except FileNotFoundError:
            pass
        except OSError:
            continue
        _left.remove(folder)
