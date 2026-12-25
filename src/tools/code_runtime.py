# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













































from __future__ import annotations

import functools
import os
import threading
import types
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import chain, islice

from ..core import code_effects as ce
from ..core.output_paths import default_folder
from . import code_namespace, code_tripwire, guards, shared_libxml
from .danger import effective_danger


_NOT_FROM_CODE = frozenset({"execute_code", "ask_user", "verify_run", "call_tool",
                            "search_tools", "install_dependency", "reload_plugin", "trigger_plugin_action",
                            "trigger_menu_action",

                            "ai_segment_review_save"})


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


    keep_layer: object = None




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

    before = _snippet_namespaces(chat)
    chats = list(_KEPT) if chat is None else [chat]
    old = [_KEPT.pop(name) for name in chats if name in _KEPT]
    if chat is None:
        _DROPPED.clear()
    else:
        _DROPPED.pop(chat, None)
    for names in old:
        shared_libxml.empty(names)
    _let_go(before)


def _snippet_namespaces(chat: str | None = None) -> dict[int, dict]:

    out: dict[int, dict] = {}
    owners: set = set()
    walked: dict[int, int] = {}
    plain = code_namespace.plain_value

    def note(item) -> None:
        if type(item) is property:
            for accessor in (item.fget, item.fset, item.fdel):
                if type(accessor) is types.FunctionType:
                    note(accessor)
            return
        if isinstance(item, (types.MethodType, staticmethod, classmethod)):
            item = item.__func__

        if isinstance(item, types.FunctionType) and item.__code__.co_filename == "<snippet>":
            out[id(item.__globals__)] = item.__globals__

    def walk(value, depth: int = 0) -> None:
        if type(value) is _Ref:
            for part in value.python_parts:
                walk(part, depth + 1)
            return

        if plain(value):
            return
        if walked.get(id(value), 4) <= depth:
            return
        walked[id(value)] = depth
        note(value)
        if isinstance(value, functools.partial):
            note(value.func)
        for owner in (value, type(value)) if isinstance(value, type) else (type(value),):
            if id(owner) not in owners:
                owners.add(id(owner))
                for item in vars(owner).values():
                    note(item)
        if depth < 2 and isinstance(value, (list, tuple, set, frozenset, dict)):
            if isinstance(value, dict):
                items = chain.from_iterable(islice(dict.items(value), 1000))
            else:
                items = islice(value, 1000)
            for item in items:
                if not plain(item):
                    walk(item, depth + 1)

    chats = _KEPT.values() if chat is None else (_KEPT.get(chat, {}),)
    for names in chats:
        for value in names.values():
            walk(value)
    return out


def _let_go(before: dict[int, dict]) -> None:








    if not before:
        return
    still = _snippet_namespaces()
    for key, namespace in before.items():
        if key not in still:
            shared_libxml.empty(namespace)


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


def kept(chat: str, index=None, *, only=None) -> dict:

    _watch_project()
    shared_libxml.wake()
    out = {}
    names = _KEPT.get(chat, {})
    if index is None:
        index = {}
    gone = []
    for key, value in names.items():
        if only is not None and key not in only:
            continue
        if isinstance(value, _Ref):
            try:
                from qgis.core import QgsProject

                out[key] = code_namespace.resolve(value.ref, QgsProject.instance(), index)
            except Exception:  # noqa: BLE001
                gone.append(key)
                _DROPPED.setdefault(chat, {})[key] = f"{value.held} that is no longer in the project"
        else:
            out[key] = value
    if gone:
        before = _snippet_namespaces(chat) if any(names[key].python_parts for key in gone) else {}
        for key in gone:
            names.pop(key, None)
        if before:
            _let_go(before)
    return out


class _Ref:


    __slots__ = ("ref", "held", "python_parts")

    def __init__(self, ref, held: str, python_parts=()) -> None:
        self.ref = ref
        self.held = held
        self.python_parts = python_parts


def keep(chat: str, namespace: dict, bound: set, lost: dict | None = None, *, removed=None) -> None:






    names = {}
    if removed is not None:
        names.update(_KEPT.get(chat, {}))
        for key in removed:
            names.pop(key, None)
    dropped = dict(_DROPPED.get(chat, {}))
    index = {}
    for key, value in namespace.items():
        if key.startswith("__") or key in bound or key in ("result", "show_files"):
            continue
        if isinstance(value, _Ref):
            names[key] = value
            continue
        python_parts = []
        ref = code_namespace.reference(value, index=index, python_parts=python_parts)
        if ref is None:
            names.pop(key, None)
            dropped[key] = type(value).__name__
        elif ref[0] == "value":
            names[key] = value
        else:
            names[key] = _Ref(ref, type(value).__name__, python_parts)
    dropped.update(lost or {})
    for key in names:
        dropped.pop(key, None)
    before = _snippet_namespaces(chat)
    old = _KEPT.get(chat, {})
    _KEPT[chat] = names
    _DROPPED[chat] = dict(list(dropped.items())[-_DROPPED_MAX:])
    shared_libxml.empty(old)
    _let_go(before)


def release(chat: str, namespace: dict) -> None:

    if id(namespace) not in _snippet_namespaces(chat):
        shared_libxml.empty(namespace)
        return
    shared_libxml.wake()


    for key, value in _KEPT.get(chat, {}).items():
        if isinstance(value, _Ref) and key in namespace:
            namespace[key] = value

    for key in _DROPPED.get(chat, {}):
        if code_namespace.holds_qgis(namespace.get(key)):
            namespace.pop(key, None)
    for key in ("active", "result", "show_files"):
        value = namespace.get(key)
        if code_namespace.holds_qgis(value):
            ref = code_namespace.reference(value)
            if ref is None:
                namespace.pop(key)
            else:
                namespace[key] = _Ref(ref, type(value).__name__)


@contextmanager
def live_globals(chat: str, namespace: dict, project, index: dict):

    saved = []
    try:
        for scope in _snippet_namespaces(chat).values():
            for key, ref in list(scope.items()):
                if not isinstance(ref, _Ref):
                    continue
                try:
                    if _KEPT.get(chat, {}).get(key) is ref and key in namespace:
                        value = namespace[key]
                    else:
                        value = code_namespace.resolve(ref.ref, project, index)
                except (LookupError, RuntimeError):
                    scope.pop(key, None)
                    continue
                saved.append((scope, key, ref))
                scope[key] = value
        index.clear()
        yield
    finally:
        for scope, key, ref in saved:
            if key in scope:
                scope[key] = ref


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
        if arm is None:


            raise PermissionError(f"tools.{name} runs only while the snippet itself runs.")
        arm.need(cls, f"runs the tool {name}")
        verdict = guards.check_call(name, args, arm.own.union(code_tripwire.CREATED_TABLES))
        if verdict.get("error"):
            raise ValueError(f"tools.{name}: {verdict['error']} {verdict.get('suggestion') or ''}".strip())


        for path in verdict.get("overwrites") or ():
            arm.need(ce.FW, f"replaces data in {os.path.basename(path)}")
            arm.judge_file(path)
        registry = _registry()
        with code_tripwire.suspended():
            result = registry.execute(name, args)
        if isinstance(result, dict) and result.get("_error"):
            raise RuntimeError(f"tools.{name}: {result['_error']} {result.get('suggestion') or ''}".strip())
        if not getattr(guards.spec(name), "moves_layer_at", ""):
            code_tripwire.CREATED_TABLES.extend(verdict.get("creates_tables") or ())
        return result


def snippet_traceback(tb, code: str = "") -> list[str]:





    import traceback

    lines = code.splitlines()

    def source(frame) -> str:
        text = frame.line or (lines[frame.lineno - 1] if 0 < (frame.lineno or 0) <= len(lines) else "")
        return text.strip()[:200]

    return [f"line {frame.lineno}: {source(frame)}"
            for frame in traceback.extract_tb(tb) if frame.filename == "<snippet>"]
