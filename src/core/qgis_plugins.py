# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

import configparser
import os
import threading
from typing import Any

from .host_platform import resolved



QGIS_PROVIDERS = frozenset({"native", "qgis", "gdal", "grass", "grass7", "grass8", "pdal", "3d"})



OWN_WORK = frozenset({"script", "model", "project"})


OUR_PROVIDERS = frozenset({"terraedit", "terralab"})
OUR_STATUS = frozenset({"terraedit:editstatus", "terralab:segmentationstatus"})
_OURS_PAID = ("{shown} was not run: AI Edit and AI Segmentation run through their own tools, which show "
              "what the run costs before it starts. This holds at every approval level.")
_NOT_CHECKED = ("{shown} was not run: of {name}, AI Agent runs only the algorithms checked for it "
                "(Settings > Tools). This holds at every approval level.")
_CHECKED_IN_MODEL = ("{shown} was not run inside a model: AI Agent checks its values before each run, "
                     "which a model's step does not show. Run it on its own instead.")
_NOT_LISTED = ("{shown} was not run: AI Agent uses QGIS's own algorithms and those of the plugins on its list "
               "(Settings > Tools), and the '{provider}' Processing provider is not one of them. This holds at "
               "every approval level.")


def listed_providers() -> dict:








    from .served_state import get_qgis_plugins

    listed: dict = {}
    for row in get_qgis_plugins():
        algorithms = row.get("algorithms")
        ids = frozenset(str(a).strip().casefold() for a in algorithms) if isinstance(algorithms, list) else None
        checked = frozenset(str(a).strip().casefold() for a in row.get("checked") or ())
        for provider in row.get("providers") or ():
            if str(provider).strip():
                listed[str(provider).strip().casefold()] = (str(row.get("name") or provider), ids, checked)
    return listed


def algorithm_refusal(algorithm, _depth: int = 0, resolve: bool = True) -> str:





    shown = str(algorithm or "") if isinstance(algorithm, str) else ""
    if isinstance(algorithm, str) and resolve:
        try:
            from qgis.core import QgsApplication

            algorithm = QgsApplication.processingRegistry().algorithmById(shown.strip()) or shown
        except ImportError:
            algorithm = shown
        except Exception as exc:  # noqa: BLE001
            from .logger import log_warning

            log_warning(f"Processing registry not read for {shown}: {exc}")
            algorithm = shown
    if not isinstance(algorithm, str):
        shown = shown or str(algorithm.id() or "")
        if hasattr(algorithm, "childAlgorithms"):
            if _depth > 4:
                return f"{shown} was not run: its models nest too deep to read."
            for child in algorithm.childAlgorithms().values():
                refusal = algorithm_refusal(child.algorithm() or child.algorithmId(), _depth + 1)
                if refusal:
                    return f"{shown} was not run: one of its steps is refused. {refusal}"
            return ""
        provider = algorithm.provider()
        provider_id = str(provider.id() if provider is not None else shown.partition(":")[0])
    else:
        provider_id = shown.partition(":")[0] if ":" in shown else ""
    folded = provider_id.strip().casefold()
    full = (folded + ":" + shown.strip().partition(":")[2].casefold()) if folded else ""
    if not folded or folded in QGIS_PROVIDERS or folded in OWN_WORK:
        return ""
    if folded in OUR_PROVIDERS:
        return "" if full in OUR_STATUS else _OURS_PAID.format(shown=shown.strip())
    listed = listed_providers().get(folded)
    if listed is None:
        return _NOT_LISTED.format(shown=shown.strip(), provider=provider_id.strip())
    name, ids, checked = listed
    if ids is not None and full not in ids:
        return _NOT_CHECKED.format(shown=shown.strip(), name=name)
    if _depth and full in checked:
        return _CHECKED_IN_MODEL.format(shown=shown.strip())
    return ""



_META_KEYS = ("name", "version", "author", "description", "about", "homepage",
              "repository", "tracker", "category", "icon", "experimental", "deprecated")



_ICON_EXT = (".png", ".svg", ".jpg", ".jpeg", ".ico", ".gif", ".xpm")




_LOGO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "icons", "plugins")


def plugin_logo(folder: str) -> str:







    name = str(folder or "").strip()
    if not name or name != os.path.basename(name) or name.startswith("."):
        return ""
    path = os.path.join(_LOGO_DIR, name + ".png")
    return path if os.path.isfile(path) else ""


def _plugin_dirs() -> list[str]:

    try:
        import qgis.utils as qgis_utils

        paths = list(getattr(qgis_utils, "plugin_paths", None) or [])
    except Exception:  # noqa: BLE001
        return []
    out: list[str] = []
    for path in paths:
        try:
            resolved = os.path.realpath(os.path.expanduser(str(path)))
        except Exception:  # noqa: BLE001  # nosec B112
            continue
        if resolved and os.path.isdir(resolved) and resolved not in out:
            out.append(resolved)
    return out


def _folder_of(folder: str, roots: list[str]) -> str:





    name = str(folder or "").strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return ""
    for root in roots:
        candidate = os.path.join(root, name)
        if os.path.isdir(candidate) and os.path.isfile(os.path.join(candidate, "metadata.txt")):
            return candidate
    return ""







_METADATA_CACHE: dict = {}
_METADATA_LOCK = threading.Lock()


def _metadata_of(directory: str) -> dict[str, str]:
    path = os.path.join(directory, "metadata.txt")
    try:
        stat = os.stat(path)
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    with _METADATA_LOCK:
        cached = _METADATA_CACHE.get(path)
        if cached is not None and cached[0] == stamp:
            return dict(cached[1])
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path, encoding="utf-8")
        section = dict(parser["general"]) if parser.has_section("general") else {}
    except Exception:  # noqa: BLE001
        return {}
    meta = {key: str(section.get(key) or "").strip() for key in _META_KEYS if section.get(key)}
    with _METADATA_LOCK:
        _METADATA_CACHE[path] = (stamp, meta)
    return dict(meta)


_WARM = {"started": False}


def warm_metadata() -> None:






    if _WARM["started"]:
        return
    _WARM["started"] = True
    roots = _plugin_dirs()

    def parse() -> None:
        for root in roots:
            try:
                names = os.listdir(root)
            except OSError:
                continue
            for name in names:
                directory = os.path.join(root, name)
                if os.path.isfile(os.path.join(directory, "metadata.txt")):
                    _metadata_of(directory)

    try:
        threading.Thread(target=parse, name="ai-agent-plugin-metadata", daemon=True).start()
    except RuntimeError:
        parse()


def _icon_of(directory: str, relative: str) -> str:







    relative = str(relative or "").strip()
    if not relative:
        return ""
    if relative.startswith(("/", "\\")) or ":" in relative[:3]:
        return ""



    relative = relative.replace("\\", "/")
    candidate = resolved(os.path.join(directory, *relative.split("/")))
    root = resolved(directory)
    if not candidate.startswith(root + os.sep):
        return ""
    if os.path.splitext(candidate)[1].lower() not in _ICON_EXT:
        return ""
    return candidate if os.path.isfile(candidate) else ""


def installed_plugins() -> dict[str, dict[str, Any]]:







    try:
        import qgis.utils as qgis_utils

        available = list(getattr(qgis_utils, "available_plugins", None) or [])
        loaded = set((getattr(qgis_utils, "plugins", None) or {}).keys())
    except Exception:  # noqa: BLE001
        return {}
    roots = _plugin_dirs()
    out: dict[str, dict[str, Any]] = {}





    seen: dict[str, str] = {}
    for folder in available:
        folder = str(folder or "")
        directory = _folder_of(folder, roots)
        if not directory:
            continue
        real = resolved(directory)
        twin = seen.get(real)
        if twin is not None:
            if folder not in loaded or twin in loaded:
                continue
            out.pop(twin, None)
        seen[real] = folder
        meta = _metadata_of(directory)
        out[folder] = {
            "folder": folder,
            "name": meta.get("name") or folder,
            "version": meta.get("version", ""),
            "author": meta.get("author", ""),
            "description": meta.get("description", ""),
            "homepage": meta.get("homepage") or meta.get("repository", ""),
            "icon": _icon_of(directory, meta.get("icon", "")),
            "loaded": folder in loaded,
            "experimental": meta.get("experimental", "").lower() in ("true", "yes", "1"),
            "deprecated": meta.get("deprecated", "").lower() in ("true", "yes", "1"),
        }
    return out



def drivable_plugins() -> list[dict[str, Any]]:







    from . import siblings
    from .host_platform import is_own_folder
    from .served_state import get_hidden_plugins, known_plugins_by_folder

    known = known_plugins_by_folder()
    skip = set(get_hidden_plugins() or ()) | {f for s in siblings.ALL for f in s.folders}
    core_dir = ""
    try:
        from qgis.core import QgsApplication

        pkg = QgsApplication.pkgDataPath()
        if pkg:
            core_dir = os.path.join(pkg, "python", "plugins")
    except Exception:  # noqa: BLE001
        core_dir = ""
    rows = []
    for folder, row in (installed_plugins() or {}).items():
        if folder in skip or is_own_folder(folder) or not row.get("loaded"):
            continue
        if core_dir and os.path.isdir(os.path.join(core_dir, str(folder))):
            continue
        merged = dict(known.get(folder) or {})
        merged.update(row)
        if not str(merged.get("icon") or "").strip():
            merged["icon"] = plugin_logo(folder)
        rows.append(merged)
    return rows











_QGIS_MENUS = frozenset({
    "project", "edit", "view", "layer", "settings", "plugins", "vector", "raster",
    "database", "web", "mesh", "processing", "window", "help", "file", "3d views",
})


def _normalise(text: str) -> str:
    return " ".join(str(text or "").replace("&", "").lower().split()).strip(" .\u2026")


def _candidates(folder: str) -> list[str]:

    names = [_normalise(folder), _normalise(str(folder).replace("_", " ").replace("-", " "))]
    try:
        from qgis.utils import pluginMetadata

        display = _normalise(pluginMetadata(str(folder), "name") or "")
        if display:
            names.insert(0, display)
    except Exception:  # noqa: BLE001
        pass  # nosec B110
    return [n for n in dict.fromkeys(names) if n]


def _search_menu_bar(names: list[str], menu, depth: int = 0):









    try:
        actions = list(menu.actions())
    except Exception:  # noqa: BLE001
        return None
    top_level = depth == 0
    descend = depth < 2
    for action in actions:
        try:
            submenu = action.menu()
            title = _normalise(action.text())
        except Exception:  # noqa: BLE001  # nosec B112
            continue
        if submenu is None or not title:
            continue
        if not (top_level and title in _QGIS_MENUS) and len(title) >= 4:
            for name in names:
                if title == name or title in name or name in title:
                    return submenu
        if descend:
            found = _search_menu_bar(names, submenu, depth + 1)
            if found is not None:
                return found
    return None


def menu_of(folder: str):







    try:
        import inspect

        import qgis.utils as qgis_utils
        from qgis.PyQt.QtWidgets import QMenu

        plugin = (getattr(qgis_utils, "plugins", None) or {}).get(str(folder))
        if plugin is None:
            return None




        menu = inspect.getattr_static(plugin, "menu", None)
        if isinstance(menu, QMenu):
            return menu
        from qgis.utils import iface

        return _search_menu_bar(_candidates(folder), iface.mainWindow().menuBar())
    except Exception:  # noqa: BLE001
        return None


def explore_menu(menu, prefix: str = "") -> list[str]:

    items: list[str] = []
    try:
        actions = list(menu.actions())
    except Exception:  # noqa: BLE001
        return items
    for action in actions:
        try:
            if action.isSeparator():
                continue
            submenu = action.menu()
            text = action.text().replace("&", "")
        except Exception:  # noqa: BLE001  # nosec B112
            continue
        if not text:
            continue
        path = f"{prefix}{text}" if prefix else text
        if submenu is not None:
            items.extend(explore_menu(submenu, path + "/"))
        else:
            items.append(path)
    return items

