# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP
from qgis.utils import active_plugins, available_plugins, pluginMetadata, plugins, reloadPlugin

from ..core import background
from ..core.host_platform import is_own_folder
from ..core.logger import log_warning




from ..core.qgis_plugins import QGIS_PROVIDERS
from ..core.qgis_plugins import explore_menu as _explore_menu
from ..core.qgis_plugins import menu_of as _menu_of
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ..ui.cross_plugin_discovery import open_plugin_manager_later
from .sibling_setup import plugin_presence


def _known() -> dict:





    try:
        from ..core.served_state import known_plugins_by_folder

        return known_plugins_by_folder()
    except Exception:  # noqa: BLE001
        return {}


def _installed() -> set:

    folders = set()
    try:
        folders = set(available_plugins) if available_plugins else set()
    except Exception:  # nosec B110
        pass
    folders.update(active_plugins or [])
    return folders


def _display_name(folder: str) -> str:

    try:
        return str(pluginMetadata(folder, "name") or "")
    except Exception:  # nosec B110
        return ""


def _squash(text: str) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def resolve_plugin(name: str) -> str:












    wanted = str(name or "").strip()
    if not wanted:
        return ""
    folders = _installed()
    if wanted in folders:
        return wanted
    squashed = _squash(wanted)
    if not squashed:
        return ""
    for folder in sorted(folders):
        if _squash(folder) == squashed:
            return folder



    squashed_names = {folder: _squash(_display_name(folder)) for folder in folders}
    for folder in sorted(folders):
        if squashed_names[folder] == squashed:
            return folder




    starts = [f for f in sorted(folders)
              if squashed_names[f].startswith(squashed) or _squash(f).startswith(squashed)]
    return starts[0] if len(starts) == 1 else ""


def _providers_of(folder: str) -> dict:






    try:
        from qgis.core import QgsApplication, QgsProcessingProvider

        registry = QgsApplication.processingRegistry()
    except Exception:  # noqa: BLE001
        return {}
    found = {}
    for provider in registry.providers() or []:
        module = str(getattr(type(provider), "__module__", "") or "")
        if module.split(".")[0] == str(folder):




            found[provider.id()] = len(QgsProcessingProvider.algorithms(provider) or [])
    return found


def _reach(folder: str) -> dict:








    menu = None
    try:
        menu = _menu_of(folder)
    except Exception:  # noqa: BLE001
        menu = None
    providers = _providers_of(folder)
    reach = {"menu": menu is not None, "processing_providers": providers}
    if menu is None and not any(providers.values()):
        reach["note"] = "Loaded, but it registers no menu and no Processing algorithms in this QGIS."
        reach["note_hint"] = "plugin_registers_nothing"
    return reach










def _lists_plugin_actions(args: dict) -> bool:
    return not args.get("action_path")


def _lists_menu(args: dict) -> bool:
    return args.get("list_only") is True or not args.get("action_path")


def register_plugin_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="list_plugins",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "List the plugins"),
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_list_plugins,
    ))

    registry.register(Tool(
        name="get_plugin_info",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "plugin_name": {"type": "string"},
            },
            "required": ["plugin_name"],
        },
        handler=_get_plugin_info,
    ))

    registry.register(Tool(
        name="trigger_plugin_action",
        danger="destructive",
        input_schema={
            "type": "object",
            "properties": {
                "plugin_name": {
                    "type": "string",
                },
                "action_path": {
                    "type": "string",
                },
            },
            "required": ["plugin_name"],
        },
        handler=_trigger_plugin_action,
        reads_when=_lists_plugin_actions,
        always_confirm=lambda args: not _lists_plugin_actions(args),
    ))

    registry.register(Tool(
        name="trigger_menu_action",
        danger="destructive",
        input_schema={
            "type": "object",
            "properties": {
                "action_path": {
                    "type": "string",
                },
                "list_only": {
                    "type": "boolean",
                },
                "defer": {
                    "type": "boolean",
                },
            },
            "required": [],
        },
        handler=_trigger_menu_action,
        reads_when=_lists_menu,
        always_confirm=lambda args: not _lists_menu(args),
    ))

    registry.register(Tool(
        name="open_plugin_manager",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Open the Plugin Manager on {plugin_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "plugin_name": {"type": "string"},
            },
            "required": ["plugin_name"],
        },
        handler=_open_plugin_manager,
    ))

    registry.register(Tool(
        name="reload_plugin",
        danger="destructive",
        input_schema={
            "type": "object",
            "properties": {
                "plugin_name": {"type": "string"},
            },
            "required": ["plugin_name"],
        },
        handler=_reload_plugin,
        always_confirm=True,
    ))


def _paths_to(root_menu, label: str, key, limit: int = 3) -> list:





    wanted = key(label)
    found: list = []






    def walk(menu, prefix: str, depth: int) -> None:
        if len(found) >= limit or depth > 6:
            return
        for action in menu.actions():
            text = str(action.text() or "").replace("&", "").strip()
            if not text:
                continue
            path = f"{prefix}/{text}" if prefix else text
            submenu = action.menu()
            if submenu is not None:
                walk(submenu, path, depth + 1)
            elif key(text) == wanted:
                found.append(path)
            if len(found) >= limit:
                return

    walk(root_menu, "", 0)
    return found


def _resolve_menu_action(root_menu, action_path: str):








    import difflib
    import re








    def key(text: str) -> str:






        return re.sub(r"\s*/\s*", "/", str(text or "").replace("&", "")).strip().lower()

    def names(action) -> set:


        submenu = action.menu()
        ids = {action.objectName(), submenu.objectName() if submenu is not None else ""}
        return ({key(action.text())} | {str(i).lower() for i in ids if i}) - {""}




    if re.search(r"\s>\s|[\u203a\u2023]", action_path):
        parts = [p.strip() for p in re.split(r"\s+>\s+|\s*[\u203a\u2023]\s*", action_path)]
    else:
        parts = [p.strip() for p in action_path.split("/")]
    current_menu = root_menu
    i = 0
    while i < len(parts):
        part = parts[i]
        span = 1
        for length in range(len(parts) - i, 0, -1):
            candidate = key("/".join(parts[i:i + length]))
            if any(candidate in names(a) for a in current_menu.actions()):
                part, span = "/".join(parts[i:i + length]).strip(), length
                break
        part_lower = key(part)
        found = False
        for action in current_menu.actions():
            if part_lower in names(action):
                if i + span >= len(parts):
                    if action.menu():
                        return None, {
                            **tool_error(f"'{action_path}' is a submenu, not a triggerable action.", "INVALID_ARGS"),
                            "available_actions": _explore_menu(action.menu(), action_path + "/"),
                        }
                    return action, None
                if not action.menu():
                    return None, tool_error(f"'{part}' is not a submenu, cannot navigate further.", "INVALID_ARGS")
                current_menu = action.menu()
                found = True
                break
        if found:
            i += span
            continue
        siblings = [a.text().replace("&", "") for a in current_menu.actions() if a.text().replace("&", "")]
        suggestions = difflib.get_close_matches(part, siblings, n=3, cutoff=0.4)
        msg = f"Action '{part}' not found in menu."





        deeper = _paths_to(root_menu, part, key)
        if deeper:
            return None, tool_error(msg, "INVALID_ARGS", hint="menu_action_nested",
                                    paths=[repr(d) for d in deeper])
        if suggestions:
            msg += f" Did you mean: {', '.join(repr(s) for s in suggestions)}?"
        else:
            msg += f" Available: {', '.join(repr(s) for s in siblings[:15])}"
        return None, tool_error(msg, "INVALID_ARGS")
    return None, tool_error(f"Could not resolve action path: {action_path}", "INVALID_ARGS")


def _trigger_plugin_action(args: dict) -> dict:
    asked = args["plugin_name"]
    name = resolve_plugin(asked) or asked
    action_path = args.get("action_path")
    plugin = plugins.get(name)
    if not plugin:
        return tool_error(f"Plugin '{asked}' is not loaded.", "INVALID_ARGS", hint="plugin_not_loaded", plugin=asked)

    menu = _menu_of(name)
    if menu is None:




        return tool_error(f"Plugin '{name}' registers no menu, so there is no action to trigger.",
                          "INVALID_ARGS", hint="plugin_no_menu", plugin=name)

    available = _explore_menu(menu)

    if not action_path:

        return {
            "plugin": name, "available_actions": available,
            "hint": "plugin_actions_listed",
        }

    if not (_ours(name) or _ships_with_qgis(name)):

        return tool_error(
            f"'{action_path}' is an action of {name}, another author's plugin: AI Agent does not open another "
            "plugin's windows. A plugin on AI Agent's list is reached through its Processing algorithms "
            "(get_algorithm_help, then run_processing).", "PERMISSION_DENIED", hint="plugin_window_refused",
            plugin=name)
    target_action, error = _resolve_menu_action(menu, action_path)
    if error:
        return error

    result = {"triggered": action_path, "plugin": name}


    background.answer_when_dialog_opens(result)
    target_action.trigger()
    return result


def _ours(folder: str) -> bool:

    from ..core import siblings

    return is_own_folder(folder) or folder in {f for sibling in siblings.ALL for f in sibling.folders}


def _qgis_plugins_root() -> str:
    import os

    from qgis.core import QgsApplication

    return os.path.normcase(os.path.abspath(os.path.join(QgsApplication.pkgDataPath(), "python", "plugins")))


def _ships_with_qgis(folder: str) -> bool:


    import os
    import sys

    file = str(getattr(sys.modules.get(folder), "__file__", "") or "")
    return bool(file) and os.path.normcase(os.path.abspath(file)).startswith(_qgis_plugins_root() + os.sep)


def _holds(menu, target, depth: int = 0) -> bool:

    if depth > 6:
        return False
    for action in menu.actions():
        if action is target or (action.menu() is not None and _holds(action.menu(), target, depth + 1)):
            return True
    return False


def _qgis_algorithm_entry(action) -> bool:


    if not str(action.objectName() or "").startswith("mProcessingUserMenu_"):
        return False
    return str(action.data() or "").split(":", 1)[0].strip().casefold() in QGIS_PROVIDERS


def _plugin_entry(target) -> bool:







    from qgis.PyQt import sip

    if not sip.ispycreated(target) or _qgis_algorithm_entry(target):
        return False
    for folder in list(plugins):
        if not (_ours(folder) or _ships_with_qgis(folder)):
            continue


        if any(value is target for value in (getattr(plugins.get(folder), "__dict__", None) or {}).values()):
            return False
        try:
            menu = _menu_of(folder)
            if menu is not None and _holds(menu, target):
                return False
        except RuntimeError:
            continue
    return True


def _menu_bar_action(menu_bar, action_path: str):




    action, error = _resolve_menu_action(menu_bar, action_path)
    if error:
        return None, error
    if _plugin_entry(action):
        return None, tool_error(
            f"'{action_path}' is an entry another plugin added: AI Agent does not open another plugin's "
            "windows. A plugin's work is reached through its Processing algorithms (get_algorithm_help, then "
            "run_processing), when it registers any.", "PERMISSION_DENIED")
    return action, None


def _trigger_menu_path(action_path: str) -> None:





    from qgis.utils import iface

    try:
        window = iface.mainWindow() if iface is not None else None
        action, error = _menu_bar_action(window.menuBar(), action_path) if window else (None, True)
        if action is not None and not error:
            action.trigger()
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Deferred menu action {action_path!r} was not triggered: {exc}")


def _trigger_menu_action(args: dict) -> dict:
    from qgis.utils import iface

    action_path = args.get("action_path")
    list_only = args.get("list_only", False)

    menu_bar = iface.mainWindow().menuBar()



    if not action_path or list_only:
        return {
            "available_actions": _explore_menu(menu_bar),
            "hint": "menu_actions_listed",
        }

    target_action, error = _menu_bar_action(menu_bar, action_path)
    if error:
        return error

    if args.get("defer"):




        from qgis.PyQt.QtCore import QTimer



















        QTimer.singleShot(0, lambda: _trigger_menu_path(action_path))
        return {
            "triggered": action_path,
            "deferred": True,
            "note_hint": "menu_action_deferred",
        }



    result = {"triggered": action_path}
    background.answer_when_dialog_opens(result)
    target_action.trigger()
    return result


def _list_plugins(args: dict) -> dict:
    known = _known()
    plugins = []
    all_plugins = set()
    try:
        all_plugins = set(available_plugins) if available_plugins else set()
    except Exception:  # nosec B110
        pass
    all_plugins.update(active_plugins or [])

    for name in sorted(all_plugins):
        info = {
            "name": name,
            "enabled": name in (active_plugins or []),
        }
        try:
            info["display_name"] = pluginMetadata(name, "name") or name
            info["version"] = pluginMetadata(name, "version") or "unknown"
        except Exception:
            info["display_name"] = name
            info["version"] = "unknown"




        if name in known:
            info["how_to_use_available"] = True
        plugins.append(info)

    return {
        "plugins": plugins,
        "count": len(plugins),
        "hint": "plugins_list_complete",
    }


def _get_plugin_info(args: dict) -> dict:
    asked = args["plugin_name"]
    name = resolve_plugin(asked)
    if not name:
        return tool_error(f"Plugin not found: {asked}", "INVALID_ARGS", hint="plugin_folder_name_needed",
                          plugin=asked)
    fields = ["name", "version", "description", "author", "email", "homepage", "category", "qgisMinimumVersion"]
    enabled = name in (active_plugins or [])
    info = {"plugin_dir": name, "enabled": enabled}


    try:
        import os
        import sys

        module = sys.modules.get(name)
        folder = os.path.dirname(os.path.abspath(module.__file__)) if module is not None else ""
        if folder and os.path.isdir(folder):
            info["source_folder"] = folder
    except Exception:  # nosec B110
        pass
    if enabled:
        info["registers"] = _reach(name)
    for field in fields:
        try:
            val = pluginMetadata(name, field)
            if val:
                info[field] = val
        except Exception:  # nosec B110
            pass

    return info


def _repository_entry(name: str) -> dict:








    try:
        from pyplugin_installer.installer_data import plugins as installer_plugins

        rows = installer_plugins.all() or {}
    except Exception:  # noqa: BLE001
        return {}
    wanted = _squash(name)
    if not wanted:
        return {}
    for key, row in rows.items():
        if wanted in (_squash(key), _squash(row.get("name"))):
            return row
    starts = [row for key, row in rows.items() if _squash(row.get("name")).startswith(wanted)]
    return starts[0] if len(starts) == 1 else {}


_MANAGER_PATH = "Plugins > Manage and Install Plugins"


def _open_plugin_manager(args: dict) -> dict:








    asked = str(args.get("plugin_name") or "").strip()
    if not asked:
        return tool_error("plugin_name is empty; it takes the name as the QGIS Plugin Manager lists it.",
                          "INVALID_ARGS")
    folder = resolve_plugin(asked)
    if folder:
        name = _display_name(folder) or folder
        state = plugin_presence(folder)["state"]
        if state == "loaded":
            return {"installed": True, "enabled": True, "plugin": name, "folder": folder,
                    "registers": _reach(folder), "opened": False,
                    "next_step_hint": "plugin_already_running"}
        if state == "not_started":
            return {"installed": True, "enabled": True, "started": False, "plugin": name, "folder": folder,
                    "tell_user_hint": "plugin_not_started", "next_step_hint": "plugin_not_started_next"}
        opened = open_plugin_manager_later(name, _repository_page(folder))
        return {"installed": True, "enabled": False, "plugin": name, "folder": folder, "opened": opened,
                "tell_user_hint": "plugin_disabled", "next_step_hint": "plugin_disabled_next"}

    row = _repository_entry(asked)
    name = str(row.get("name") or asked)
    opened = open_plugin_manager_later(name, _repository_page(str(row.get("id") or ""), name))
    out = {"installed": False, "plugin": name, "opened": opened,
           "manager_path": _MANAGER_PATH,
           "tell_user_hint": "plugin_not_installed", "next_step_hint": "plugin_not_installed_next"}
    if opened and row.get("id"):

        out["wait_for_plugin"] = {"keys": [str(row["id"])], "name": name,
                                  "then": {"enabled": True, "folder": str(row["id"]),
                                           "next_step_hint": "plugin_already_running"}}
    if not row:
        out["note"] = "QGIS has not listed a plugin by that exact name."
        out["note_hint"] = "plugin_not_listed"
    elif row.get("error"):
        out["note"] = f"QGIS marks this plugin '{row.get('error')}' for this version of QGIS."
    return out


def _repository_page(folder: str, name: str = "") -> str:

    from urllib.parse import quote

    if folder:
        return "https://plugins.qgis.org/plugins/" + quote(folder) + "/"
    return "https://plugins.qgis.org/search/?q=" + quote(name)


def _reload_plugin(args: dict) -> dict:
    asked = args["plugin_name"]
    folder = resolve_plugin(asked) or asked
    if is_own_folder(folder):
        return tool_error("AI Agent cannot reload itself mid-run.", "PERMISSION_DENIED",
                          hint="reload_self_refused")

    if folder not in (active_plugins or []):
        return tool_error(f"Plugin '{folder}' is not active. Only active plugins can be reloaded.",
                          "INVALID_ARGS")

    try:
        reloadPlugin(folder)
    except Exception as e:
        return tool_error(f"Failed to reload plugin: {e}")

    return {"reloaded": folder}
