# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



















from __future__ import annotations

import importlib
import inspect
import os
import pkgutil
import re
from types import ModuleType

from ..core.logger import log, log_warning
from ..core.tool_registry import ToolRegistry

_REGISTER = re.compile(r"register_\w+_tools")
_COMPLETE = re.compile(r"complete_\w+_tools")
_ENTRY_POINT_SRC = re.compile(rb"^[ \t]*def[ \t]+(?:register|complete)_\w+_tools\b", re.MULTILINE)
_MODULE_NAMES_CACHE: dict[bool, tuple[str, ...]] = {}


def _has_entry_point(info: pkgutil.ModuleInfo) -> bool:






    folder = getattr(info.module_finder, "path", None)
    if not isinstance(folder, str):
        return True
    path = os.path.join(folder, f"{info.name}.py")
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
        if b"register_" not in raw and b"complete_" not in raw:
            return False
        return _ENTRY_POINT_SRC.search(raw) is not None
    except OSError:
        return True


def module_names(include_debug: bool = True) -> list[str]:

    key = bool(include_debug)
    cached = _MODULE_NAMES_CACHE.get(key)
    if cached is not None:
        return list(cached)
    geoai = __name__.rsplit(".", 1)[0] + ".geoai"
    packages = [__name__, f"{__name__}.adapters", geoai] + ([f"{__name__}.debug"] if key else [])
    names = []
    for package in packages:
        try:
            path = importlib.import_module(package).__path__
        except ImportError as e:
            log_warning(f"Tools not available from {package}: {e}")
            continue
        entries = sorted((info for info in pkgutil.iter_modules(path) if not info.ispkg), key=lambda i: i.name)
        names.extend(f"{package}.{info.name}" for info in entries if _has_entry_point(info))
    _MODULE_NAMES_CACHE[key] = tuple(names)
    return names


def _tool_modules(include_debug: bool) -> list[ModuleType]:
    return [importlib.import_module(name) for name in module_names(include_debug)]


def _entry_points(module: ModuleType, pattern: re.Pattern) -> list:
    return [fn for name, fn in sorted(vars(module).items())
            if pattern.fullmatch(name) and inspect.isfunction(fn) and fn.__module__ == module.__name__]


def build_registry(include_debug: bool = True) -> ToolRegistry:
    registry = ToolRegistry()
    modules = _tool_modules(include_debug)
    for pattern in (_REGISTER, _COMPLETE):
        for module in modules:
            for step in _entry_points(module, pattern):
                step(registry)
    log(f"Tool catalog ready: {registry.tool_count} tools, {len(registry.visible_names())} visible")
    return registry
