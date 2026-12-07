# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













































from __future__ import annotations

import functools
import sys
import threading
import types
from dataclasses import dataclass

from ..core import code_effects as ce
from ..core.output_paths import default_folder
from . import code_namespace, code_tripwire, guards
from .danger import effective_danger


_NOT_FROM_CODE = frozenset({"execute_code", "ask_user", "verify_run", "call_tool",
                            "search_tools", "install_dependency", "reload_plugin", "trigger_plugin_action",
                            "trigger_menu_action"})


_DEBUG_PACKAGE = __name__.rsplit(".", 1)[0] + ".debug."


@dataclass
class CallContext:


    granted: str = ce.D

    server_ok: object = False


    card_allowed: bool = False
    chat: str = ""
    timeout_s: float = 120.0
    registry: object = None

    restore_previous: object = None


    run_id: str = ""
    stop: object = None


    before_in_qgis: object = None


    own_files: frozenset = frozenset()


    keep_project_file: object = None


    keep_file: object = None




_LOCAL = threading.local()


def _stack() -> list[CallContext]:
    stack = getattr(_LOCAL, "stack", None)
    if stack is None:
        stack = _LOCAL.stack = []
    return stack


class calling:  # noqa: N801


    def __init__(self, context: CallContext) -> None:
        self.context = context

    def __enter__(self) -> CallContext:
        _stack().append(self.context)
        return self.context

    def __exit__(self, *exc) -> bool:
        stack = _stack()
        if stack and stack[-1] is self.context:
            stack.pop()
        return False


def current() -> CallContext:

    stack = _stack()
    return stack[-1] if stack else CallContext()


_KEPT: dict[str, dict] = {}


_DROPPED: dict[str, dict] = {}
_DROPPED_MAX = 200
_WATCHING = [False]


def forget(chat: str | None = None) -> None:

    before = _snippet_namespaces()
    _wake_libxml()
    if chat is None:
        _KEPT.clear()
        _DROPPED.clear()
    else:
        _KEPT.pop(chat, None)
        _DROPPED.pop(chat, None)
    _let_go(before)


def _snippet_namespaces() -> dict[int, dict]:

    out: dict[int, dict] = {}
    seen: set = set()

    def note(item) -> None:
        item = getattr(item, "__func__", item)
        code = getattr(item, "__code__", None)
        found = getattr(item, "__globals__", None)

        if isinstance(found, dict) and getattr(code, "co_filename", "") == "<snippet>":
            out[id(found)] = found

    def walk(value, depth: int = 0) -> None:
        note(value)
        for owner in (value, type(value)) if isinstance(value, type) else (type(value),):
            if owner in seen:
                continue
            seen.add(owner)
            for item in list(vars(owner).values()):
                note(item)
        if depth < 2 and isinstance(value, (list, tuple, set, frozenset)):
            for item in list(value)[:1000]:
                walk(item, depth + 1)
        elif depth < 2 and isinstance(value, dict):
            for item in list(value.values())[:1000]:
                walk(item, depth + 1)

    for names in _KEPT.values():
        for value in names.values():
            walk(value)
    return out


def _let_go(before: dict[int, dict]) -> None:








    still = _snippet_namespaces()
    for key, namespace in before.items():
        if key not in still:
            namespace.clear()


def _watch_project() -> None:
    if _WATCHING[0]:
        return
    try:
        from qgis.core import QgsProject

        QgsProject.instance().cleared.connect(forget)
        _WATCHING[0] = True
    except Exception:  # noqa: BLE001  # nosec B110
        pass


def shutdown() -> None:







    if _WATCHING[0]:
        try:
            from qgis.core import QgsProject

            QgsProject.instance().cleared.disconnect(forget)
        except Exception:  # noqa: BLE001  # nosec B110
            pass
        _WATCHING[0] = False
    forget()


def kept(chat: str) -> dict:

    _watch_project()
    out = {}
    names = _KEPT.get(chat, {})
    gone = []
    for key, value in names.items():
        if isinstance(value, _Ref):
            try:
                from qgis.core import QgsProject

                out[key] = code_namespace.resolve(value.ref, QgsProject.instance())
            except Exception:  # noqa: BLE001
                gone.append(key)
                _DROPPED.setdefault(chat, {})[key] = f"{value.held} that is no longer in the project"
        else:
            out[key] = value
    for key in gone:
        names.pop(key, None)
    return out


class _Ref:


    __slots__ = ("ref", "held")

    def __init__(self, ref, held: str) -> None:
        self.ref = ref
        self.held = held


def keep(chat: str, namespace: dict, bound: set, lost: dict | None = None) -> None:





    names = {}
    dropped = dict(_DROPPED.get(chat, {}))
    for key, value in namespace.items():
        if key.startswith("__") or key in bound or key in ("result", "show_files"):
            continue
        if isinstance(value, _Ref) or code_namespace.keepable(value):
            names[key] = value
            continue
        ref = code_namespace.reference(value)
        if ref is not None:
            names[key] = _Ref(ref, type(value).__name__)
        else:
            dropped[key] = type(value).__name__
    dropped.update(lost or {})
    for key in names:
        dropped.pop(key, None)
    before = _snippet_namespaces()
    _wake_libxml()
    _KEPT[chat] = names
    _DROPPED[chat] = dict(list(dropped.items())[-_DROPPED_MAX:])
    _let_go(before)


def _wake_libxml() -> None:









    if sys.platform != "win32" or "lxml.etree" not in sys.modules:
        return
    try:
        import ctypes

        ctypes.WinDLL("libxml2.dll").xmlInitParser()
    except (OSError, AttributeError):
        pass


def release(chat: str, namespace: dict) -> None:

    if not runs_in(chat, namespace):
        _wake_libxml()
        namespace.clear()


def runs_in(chat: str, namespace: dict) -> bool:


    def uses(value, depth: int = 0) -> bool:
        if getattr(value, "__globals__", None) is namespace:
            return True
        if isinstance(value, type):
            return any(getattr(item, "__globals__", None) is namespace for item in vars(value).values())
        if depth < 2 and isinstance(value, (list, tuple, set, frozenset)):
            return any(uses(item, depth + 1) for item in list(value)[:1000])
        if depth < 2 and isinstance(value, dict):
            return any(uses(item, depth + 1) for item in list(value.values())[:1000])
        return False

    return any(uses(value) for value in _KEPT.get(chat, {}).values())


_KEPT_LISTED = 40
_SIZED = (str, bytes, bytearray, list, tuple, dict, set, frozenset)


def kept_names(chat: str) -> list[str]:



    rows = []
    for key, value in list(_KEPT.get(chat, {}).items())[:_KEPT_LISTED]:
        if isinstance(value, _Ref):
            rows.append(f"{key} ({value.held})")
            continue
        kind = type(value)
        if isinstance(value, (types.FunctionType, type)):
            rows.append(f"{key} ({'class' if isinstance(value, type) else 'function'})")
        elif kind in _SIZED:
            rows.append(f"{key} ({kind.__name__}, {len(value)})")
        elif kind.__module__.partition(".")[0] == "numpy" and isinstance(getattr(value, "shape", None), tuple):
            rows.append(f"{key} ({kind.__name__} {'x'.join(str(n) for n in value.shape)})")
        else:
            rows.append(f"{key} ({kind.__name__})")
    return rows


def dropped_help(chat: str, name: str) -> str:

    held = _DROPPED.get(chat, {}).get(str(name or ""))
    if held is None:
        return ""
    return (f"{name} was made by an earlier snippet of this chat but not kept: it held a {held or 'value'}, "
            "which QGIS owns and can free, or which could not come back from the separate process. "
            f"A snippet rebuilds {name} from a layer name or id, a path or plain values kept from before.")


def bindings(iface, project) -> dict:

    from qgis.core import edit

    canvas = iface.mapCanvas() if iface is not None else None
    try:
        active = iface.activeLayer() if iface is not None else None
    except Exception:  # noqa: BLE001
        active = None

    try:
        exports = default_folder()
    except Exception:  # noqa: BLE001
        exports = ""
    return {
        "iface": iface, "project": project, "canvas": canvas, "active": active,
        "layer": code_namespace.layer_lookup(project), "layers": lambda: code_namespace.ordered_layers(project),
        "edit": edit, "tools": Tools(),





        "exports": exports,
    }


def _registry():
    return current().registry


def tool_code_class(name: str, args: dict | None = None, registry=None) -> str | None:

    registry = registry if registry is not None else _registry()
    tool = registry.get_tool(name) if registry is not None else None
    if tool is None or name in _NOT_FROM_CODE or tool.catalog or tool.open_world:
        return None
    if str(getattr(tool.handler, "__module__", "") or "").startswith(_DEBUG_PACKAGE):
        return None
    args = args if isinstance(args, dict) else {}
    background = tool.background
    try:
        if background if not callable(background) else (args and background(args)):
            return None
    except Exception:  # noqa: BLE001
        return None

    if guards.always_confirm(name, args) or guards.unvouched_urls(name, args):
        return None
    try:
        from . import cost_guard

        if cost_guard.costly_label(name, args):
            return None
    except ImportError:
        pass
    danger = effective_danger(name, args) if args else tool.danger
    cls = {"read": ce.R, "write": ce.P}.get(danger, ce.FW)
    if guards.mutates_data(name):
        if args and guards.edits_reach_server(args):

            return None

        cls = ce.higher(cls, ce.FW)
    for key in guards.writes_at(name):
        if isinstance(args.get(key), str) and args[key].strip():
            cls = ce.higher(cls, code_tripwire.file_class(args[key])[0])
    return cls


class Tools:


    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        if tool_code_class(name) is None:
            raise AttributeError(f"tools.{name} is not callable from code: it fetches, spends credits, runs "
                                 "in the background, always asks the user or is a debugging tool.")
        return functools.partial(self._call, name)

    def __dir__(self):
        registry = _registry()
        names = registry.tool_names if registry is not None else []
        return [n for n in names if tool_code_class(n, registry=registry) is not None]

    @staticmethod
    def _call(*call, **kwargs):

        name, arguments = call[0], (call[1] if len(call) > 1 else kwargs.pop("arguments", None))
        args = dict(arguments or {}, **kwargs)
        cls = tool_code_class(name, args)
        if cls is None:
            raise PermissionError(f"tools.{name} with these arguments is not callable from code; call the tool itself.")
        arm = code_tripwire._current()
        if arm is not None:
            arm.need(cls, f"runs the tool {name}")
        verdict = guards.check_call(name, args)
        if verdict.get("error"):
            raise ValueError(f"tools.{name}: {verdict['error']} {verdict.get('suggestion') or ''}".strip())
        registry = _registry()
        with code_tripwire.suspended():
            result = registry.execute(name, args)
        if isinstance(result, dict) and result.get("_error"):
            raise RuntimeError(f"tools.{name}: {result['_error']} {result.get('suggestion') or ''}".strip())
        return result


def snippet_traceback(tb, code: str = "") -> list[str]:





    import traceback

    lines = code.splitlines()

    def source(frame) -> str:
        text = frame.line or (lines[frame.lineno - 1] if 0 < (frame.lineno or 0) <= len(lines) else "")
        return text.strip()[:200]

    return [f"line {frame.lineno}: {source(frame)}"
            for frame in traceback.extract_tb(tb) if frame.filename == "<snippet>"]
