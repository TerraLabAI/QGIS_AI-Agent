# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

import builtins
import functools
import json
import math
import os
import sys
import time
import types
import weakref

WKT_CHARS = 2_000
_LIST_ITEMS = 200
REF_NODE_BUDGET = 2_000
REF_PASS_NODE_BUDGET = 20_000
REF_DEADLINE_S = 0.025
REF_PASS_DEADLINE_S = 0.075
_UNKEEPABLE = object()
_CYCLE = object()
_BUDGET_KEY = object()
_MEMO_KEY = object()
_NO_CYCLE = 1_000_000





PRELUDE = {"np": "numpy", "Path": "pathlib:Path"}


def _stdlib(name: str) -> bool:

    if name.startswith("_") or name not in sys.modules:
        return False
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return name in names
    module = sys.modules.get(name)
    where = getattr(module, "__file__", None)
    if not where:
        return True
    import sysconfig

    stdlib = os.path.normcase(os.path.abspath(sysconfig.get_paths()["stdlib"]))
    where = os.path.normcase(os.path.abspath(where))
    return where.startswith(stdlib + os.sep) and "site-packages" not in where


def prelude(names: frozenset, importer) -> dict:








    out = {}
    for alias in names:
        spec = PRELUDE.get(alias) or (alias if _stdlib(alias) else None)
        if spec is None:
            continue
        module, _sep, attr = spec.partition(":")
        try:
            value = importer(module, None, None, (attr,) if attr else (), 0) if attr else importer(module)
            out[alias] = getattr(value, attr) if attr else value
        except Exception:  # noqa: BLE001  # nosec B112
            continue
    return out




_CONSOLE_MODULES = ("qgis.core", "qgis.gui", "qgis.analysis", "qgis.PyQt.QtCore", "qgis.PyQt.QtGui",
                    "qgis.PyQt.QtWidgets", "qgis.PyQt.QtNetwork", "qgis.PyQt.QtXml")
_CONSOLE_CACHE: dict = {}


def console_names(denied: frozenset, gui: bool = True) -> dict:






    key = (denied, gui)
    if key in _CONSOLE_CACHE:
        return _CONSOLE_CACHE[key]
    import importlib

    out: dict = {}
    for module_name in _CONSOLE_MODULES:
        if not gui and module_name in ("qgis.gui", "qgis.PyQt.QtWidgets"):
            continue
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        public = getattr(module, "__all__", None) or [n for n in vars(module) if not n.startswith("_")]
        for name in public:
            if name in denied or name.startswith("_") or name in out:
                continue
            value = getattr(module, name, None)
            if value is not None and not isinstance(value, type(sys)):
                out[name] = value
    _CONSOLE_CACHE[key] = out
    return out


_PRIMITIVES = (int, float, str, bytes, bytearray, bool, type(None))
_PLAIN_TYPES = frozenset(_PRIMITIVES)
_SIP_QOBJECT: tuple | None = None


def _sip_and_qobject():
    global _SIP_QOBJECT
    if _SIP_QOBJECT is not None:
        return _SIP_QOBJECT
    if "qgis" not in sys.modules:
        return None
    try:
        from qgis.PyQt import sip
        from qgis.PyQt.QtCore import QObject
    except ImportError:
        return None
    _SIP_QOBJECT = (sip, QObject)
    return _SIP_QOBJECT


def plain_value(value) -> bool:


    cls = type(value)
    return type(cls) is type and cls in _PLAIN_TYPES


def _owned_by_qgis(value) -> bool:










    loaded = _sip_and_qobject()
    if loaded is None:
        return False
    sip, QObject = loaded
    if not isinstance(value, sip.simplewrapper):
        return False
    try:
        return isinstance(value, QObject) or sip.isdeleted(value) or not sip.ispyowned(value)
    except Exception:  # noqa: BLE001
        return True


def _stored_values(value):

    if isinstance(value, types.ModuleType):
        return
    if isinstance(value, type):
        if type(value) is type and vars(builtins).get(value.__name__) is not value:
            for key, item in vars(value).items():
                if key not in ("__weakref__", "__dict__"):
                    yield item
        return
    seen_dict = False
    for cls in type.__getattribute__(type(value), "__mro__"):
        attrs = type.__getattribute__(cls, "__dict__")
        storage = attrs.get("__dict__")
        if (not seen_dict and isinstance(storage, (types.GetSetDescriptorType, types.MemberDescriptorType))
                and storage.__objclass__ in (cls, object)):
            fields = storage.__get__(value, type(value))
            if isinstance(fields, dict):
                seen_dict = True
                yield from dict.values(fields)
        if "__slots__" in attrs:
            for field in attrs.values():
                if field is not storage and isinstance(field, types.MemberDescriptorType) and field.__objclass__ is cls:
                    try:
                        yield field.__get__(value, type(value))
                    except AttributeError:
                        continue


class _PassBudget:


    __slots__ = ("left", "deadline", "exhausted")

    def __init__(self, max_nodes: int = REF_PASS_NODE_BUDGET,
                 deadline_s: float = REF_PASS_DEADLINE_S) -> None:
        self.left = int(max_nodes)
        self.deadline = time.monotonic() + float(deadline_s)
        self.exhausted = False

    def take(self) -> bool:
        if self.exhausted:
            return False
        self.left -= 1
        if self.left < 0 or time.monotonic() >= self.deadline:
            self.exhausted = True
            return False
        return True

    def expired(self) -> bool:
        if self.exhausted:
            return True
        if time.monotonic() >= self.deadline:
            self.exhausted = True
            return True
        return False


class _Budget:


    __slots__ = ("left", "deadline", "exhausted", "pass_budget")

    def __init__(self, max_nodes: int = REF_NODE_BUDGET, deadline_s: float = REF_DEADLINE_S,
                 pass_budget: _PassBudget | None = None) -> None:
        self.left = int(max_nodes)
        self.deadline = time.monotonic() + float(deadline_s)
        self.exhausted = False
        self.pass_budget = pass_budget

    def take(self) -> bool:
        if self.exhausted:
            return False
        if self.pass_budget is not None and not self.pass_budget.take():
            self.exhausted = True
            return False
        self.left -= 1
        if self.left < 0 or time.monotonic() >= self.deadline:
            self.exhausted = True
            return False
        return True

    def expired(self) -> bool:
        if self.exhausted:
            return True
        if self.pass_budget is not None and self.pass_budget.expired():
            self.exhausted = True
            return True
        if time.monotonic() >= self.deadline:
            self.exhausted = True
            return True
        return False


class _Scan:
    def __init__(self, max_nodes: int = REF_NODE_BUDGET, deadline_s: float = REF_DEADLINE_S) -> None:
        self.left = int(max_nodes)
        self.deadline = time.monotonic() + float(deadline_s)
        self.seen: set[int] = set()
        self.owned = False

    def check(self, value, depth: int) -> bool:
        try:
            return _keepable_walk(value, depth, self)
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):

            self.owned = True
            return False


def _keepable_walk(value, depth: int, scan: _Scan) -> bool:
    if plain_value(value):
        return True
    if any(type(value) is proxy for proxy in weakref.ProxyTypes) or _owned_by_qgis(value):
        scan.owned = True
        return False
    scan.left -= 1
    if scan.left < 0 or time.monotonic() >= scan.deadline:
        return False
    obj_id = id(value)
    if obj_id in scan.seen:
        return True
    scan.seen.add(obj_id)
    if isinstance(value, (types.BuiltinMethodType, types.MethodType)):
        if not _keepable_walk(value.__self__, depth + 1, scan):
            return False
        return not isinstance(value, types.MethodType) or _keepable_walk(value.__func__, depth + 1, scan)
    if isinstance(value, functools.partial):
        if not all(_keepable_walk(item, depth + 1, scan)
                   for item in (value.func, value.args, value.keywords)):
            return False
    if isinstance(value, types.FunctionType):
        if not all(_keepable_walk(item, depth + 1, scan)
                   for item in (value.__defaults__, value.__kwdefaults__)):
            return False
        for cell in value.__closure__ or ():
            try:
                content = cell.cell_contents
            except ValueError:
                continue
            if not _keepable_walk(content, depth + 1, scan):
                return False
    if isinstance(value, (list, tuple, set, frozenset)):
        kind = next(t for t in (list, tuple, set, frozenset) if isinstance(value, t))
        if kind.__len__(value) > 1000:
            return False
        for pos, item in enumerate(kind.__iter__(value)):
            if (pos & 63) == 63 and time.monotonic() >= scan.deadline:
                return False
            if not plain_value(item) and (depth >= 3 or not _keepable_walk(item, depth + 1, scan)):
                return False
        if type(value) is kind:
            return True
    if isinstance(value, dict):
        if depth >= 3 or dict.__len__(value) > 1000:
            return False
        for pos, (k, v) in enumerate(dict.items(value)):
            if (pos & 63) == 63 and time.monotonic() >= scan.deadline:
                return False
            if not _keepable_walk(k, depth + 1, scan) or not _keepable_walk(v, depth + 1, scan):
                return False
        if type(value) is dict:
            return True
    for pos, item in enumerate(_stored_values(value)):
        if depth >= 3 or pos >= 200 or not _keepable_walk(item, depth + 1, scan):
            return False
    return True


def keepable(value, depth: int = 0) -> bool:

    if plain_value(value):
        return True
    return _Scan().check(value, depth)


def holds_qgis(value) -> bool:

    if plain_value(value):
        return False
    scan = _Scan()
    scan.check(value, 0)
    return scan.owned


def _memo_hit(entry, value, depth: int):

    if entry is None or entry[0] is not value:
        return None
    ref, val_h, ref_h, parts = entry[1], entry[2], entry[3], entry[4]
    if ref is _UNKEEPABLE:
        if val_h < 0 or depth >= val_h:
            return (_UNKEEPABLE, val_h, -1, _NO_CYCLE, ())
        return None
    kind = ref[0]
    if kind == "value":
        if depth + val_h <= 3:
            return (ref, val_h, 0, _NO_CYCLE, ())
        return (_UNKEEPABLE, depth, -1, _NO_CYCLE, ())
    if kind in ("list", "tuple", "dict"):
        if depth + ref_h <= 2:
            return (ref, val_h, ref_h, _NO_CYCLE, parts)
        return (_UNKEEPABLE, depth, -1, _NO_CYCLE, ())
    return (ref, 0, 0, _NO_CYCLE, ())


def _walk_non_container_children(value, depth: int, index: dict, memo: dict,
                                 budget: _Budget, active: dict):





    height = 0
    min_back = _NO_CYCLE

    def check_child(item, child_depth: int, allow_plain_at_3: bool = False) -> str:
        nonlocal height, min_back
        if plain_value(item):
            return "ok"
        if allow_plain_at_3 and depth >= 3:
            return "depth"
        ref, child_vh, _child_rh, back, _parts = _reference_walk(item, child_depth, index, memo, budget, active)
        if ref is _UNKEEPABLE:
            if budget.exhausted:
                return "budget"
            return "depth" if child_vh >= 0 else "permanent"
        if ref is _CYCLE:
            if back < min_back:
                min_back = back
            return "ok"
        if ref[0] != "value":

            return "permanent"
        if child_vh + 1 > height:
            height = child_vh + 1
        if back < min_back:
            min_back = back
        return "ok"

    if isinstance(value, (types.BuiltinMethodType, types.MethodType)):
        status = check_child(value.__self__, depth + 1)
        if status != "ok":
            return (status, depth if status == "depth" else -1, 0)
        if isinstance(value, types.MethodType):
            status = check_child(value.__func__, depth + 1)
            if status != "ok":
                return (status, depth if status == "depth" else -1, 0)
    if isinstance(value, functools.partial):
        for item in (value.func, value.args, value.keywords):
            status = check_child(item, depth + 1)
            if status != "ok":
                return (status, depth if status == "depth" else -1, 0)
    if isinstance(value, types.FunctionType):
        for item in (value.__defaults__, value.__kwdefaults__):
            status = check_child(item, depth + 1)
            if status != "ok":
                return (status, depth if status == "depth" else -1, 0)
        for cell in value.__closure__ or ():
            try:
                content = cell.cell_contents
            except ValueError:
                continue
            status = check_child(content, depth + 1)
            if status != "ok":
                return (status, depth if status == "depth" else -1, 0)
    if isinstance(value, (list, tuple, set, frozenset)):
        kind = next(t for t in (list, tuple, set, frozenset) if isinstance(value, t))
        if kind.__len__(value) > 1000:
            return ("permanent", -1, 0)
        for pos, item in enumerate(kind.__iter__(value)):
            if (pos & 63) == 63 and budget.expired():
                return ("budget", -1, 0)
            status = check_child(item, depth + 1, allow_plain_at_3=True)
            if status != "ok":
                return (status, depth if status == "depth" else -1, 0)
        if type(value) is kind:
            return ("ok", height, min_back)
    if isinstance(value, dict):
        if dict.__len__(value) > 1000:
            return ("permanent", -1, 0)
        if depth >= 3:
            return ("depth", depth, 0)
        if height < 1:
            height = 1
        for pos, (k, v) in enumerate(dict.items(value)):
            if (pos & 63) == 63 and budget.expired():
                return ("budget", -1, 0)
            for part in (k, v):
                status = check_child(part, depth + 1)
                if status != "ok":
                    return (status, depth if status == "depth" else -1, 0)
        if type(value) is dict:
            return ("ok", height, min_back)
    for pos, item in enumerate(_stored_values(value)):
        if pos >= 200:
            return ("permanent", -1, 0)
        if depth >= 3:
            return ("depth", depth, 0)
        if height < 1:
            height = 1
        status = check_child(item, depth + 1)
        if status != "ok":
            return (status, depth if status == "depth" else -1, 0)
    return ("ok", height, min_back)


def _reference_walk(value, depth: int, index: dict, memo: dict, budget: _Budget, active: dict):

    if plain_value(value):
        return (("value", value), 0, 0, _NO_CYCLE, ())
    obj_id = id(value)
    hit = _memo_hit(memo.get(obj_id), value, depth)
    if hit is not None:
        return hit
    if obj_id in active:
        return (_CYCLE, 0, 0, active[obj_id], ())

    cls = type(value)
    if cls is not list and cls is not tuple and cls is not dict:
        if any(cls is proxy for proxy in weakref.ProxyTypes):
            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
        if _owned_by_qgis(value):
            ref = _project_reference(value, index)
            if ref is not None:
                memo[obj_id] = (value, ref, 0, 0, ())
                return (ref, 0, 0, _NO_CYCLE, ())
            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())

    if not budget.take():
        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())

    if cls is list or cls is tuple or cls is dict:
        if len(value) > 1000:
            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
        if cls is dict and depth >= 3:
            memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
            return (_UNKEEPABLE, depth, -1, _NO_CYCLE, ())
        active[obj_id] = depth
        try:
            has_ref = False
            min_back = _NO_CYCLE
            val_h = 1 if cls is dict else 0
            ref_h = 0
            node_parts: list = []
            depth_failed = False
            if cls is dict:
                mapped = {}
                for pos, (key, item) in enumerate(value.items()):
                    if (pos & 63) == 63 and budget.expired():
                        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                    k_ref, k_vh, _k_rh, k_back, _ = _reference_walk(key, depth + 1, index, memo, budget, active)
                    if k_ref is _UNKEEPABLE:
                        if budget.exhausted:
                            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                        if k_vh >= 0:
                            depth_failed = True
                            memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
                        else:
                            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
                        return (_UNKEEPABLE, depth if depth_failed else -1, -1, _NO_CYCLE, ())
                    if k_ref is _CYCLE:
                        if k_back < min_back:
                            min_back = k_back
                    elif k_ref[0] != "value":
                        memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
                        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                    else:
                        if k_vh + 1 > val_h:
                            val_h = k_vh + 1
                        if k_back < min_back:
                            min_back = k_back
                        if not plain_value(key):
                            node_parts.append(key)
                    v_ref, v_vh, v_rh, v_back, v_parts = _reference_walk(item, depth + 1, index, memo, budget, active)
                    if v_ref is _UNKEEPABLE:
                        if budget.exhausted:
                            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                        if v_vh >= 0:
                            depth_failed = True
                            memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
                        else:
                            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
                        return (_UNKEEPABLE, depth if depth_failed else -1, -1, _NO_CYCLE, ())
                    if v_ref is _CYCLE:
                        if v_back < min_back:
                            min_back = v_back
                        mapped[key] = ("value", item)
                    elif v_ref[0] == "value":
                        if v_vh + 1 > val_h:
                            val_h = v_vh + 1
                        if v_back < min_back:
                            min_back = v_back
                        if not plain_value(item):
                            node_parts.append(item)
                        mapped[key] = v_ref
                    else:
                        has_ref = True
                        if v_rh + 1 > ref_h:
                            ref_h = v_rh + 1
                        if v_vh + 1 > val_h:
                            val_h = v_vh + 1
                        if v_parts:
                            node_parts.extend(v_parts)
                        mapped[key] = v_ref
                built = ("dict", mapped) if has_ref else None
            else:
                items = []
                for pos, item in enumerate(value):
                    if (pos & 63) == 63 and budget.expired():
                        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                    if plain_value(item):
                        items.append(("value", item))
                        continue
                    if depth >= 3:
                        memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
                        return (_UNKEEPABLE, depth, -1, _NO_CYCLE, ())
                    v_ref, v_vh, v_rh, v_back, v_parts = _reference_walk(item, depth + 1, index, memo, budget, active)
                    if v_ref is _UNKEEPABLE:
                        if budget.exhausted:
                            return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
                        if v_vh >= 0:
                            depth_failed = True
                            memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
                        else:
                            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
                        return (_UNKEEPABLE, depth if depth_failed else -1, -1, _NO_CYCLE, ())
                    if v_ref is _CYCLE:
                        if v_back < min_back:
                            min_back = v_back
                        items.append(("value", item))
                    elif v_ref[0] == "value":
                        if v_vh + 1 > val_h:
                            val_h = v_vh + 1
                        if v_back < min_back:
                            min_back = v_back
                        node_parts.append(item)
                        items.append(v_ref)
                    else:
                        has_ref = True
                        if v_rh + 1 > ref_h:
                            ref_h = v_rh + 1
                        if v_vh + 1 > val_h:
                            val_h = v_vh + 1
                        if v_parts:
                            node_parts.extend(v_parts)
                        items.append(v_ref)
                built = ("list" if cls is list else "tuple", items) if has_ref else None
        finally:
            active.pop(obj_id, None)

        if has_ref:

            if min_back <= depth:
                memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
                return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
            if depth >= 2 or depth + ref_h > 2:
                memo[obj_id] = (value, _UNKEEPABLE, depth, -1, ())
                return (_UNKEEPABLE, depth, -1, _NO_CYCLE, ())
            parts_tuple = tuple(node_parts)
            memo[obj_id] = (value, built, val_h, ref_h, parts_tuple)
            return (built, val_h, ref_h, _NO_CYCLE, parts_tuple)

        if min_back < depth:

            return (_CYCLE, val_h, 0, min_back, ())
        res = ("value", value)
        memo[obj_id] = (value, res, val_h, 0, ())
        return (res, val_h, 0, _NO_CYCLE, ())

    active[obj_id] = depth
    try:
        status, v1, v2 = _walk_non_container_children(value, depth, index, memo, budget, active)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        status, v1, v2 = ("permanent", -1, 0)
    finally:
        active.pop(obj_id, None)

    if status == "budget":
        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
    if status == "depth":
        memo[obj_id] = (value, _UNKEEPABLE, v1, -1, ())
        return (_UNKEEPABLE, v1, -1, _NO_CYCLE, ())
    if status != "ok":
        memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
        return (_UNKEEPABLE, -1, -1, _NO_CYCLE, ())
    val_h, min_back = v1, v2
    if min_back < depth:
        return (_CYCLE, val_h, 0, min_back, ())
    res = ("value", value)
    memo[obj_id] = (value, res, val_h, 0, ())
    return (res, val_h, 0, _NO_CYCLE, ())


def reference(value, depth: int = 0, index=None, python_parts=None, *,
              max_nodes: int = REF_NODE_BUDGET, deadline_s: float = REF_DEADLINE_S):








    if plain_value(value):
        return ("value", value)
    if index is None:
        index = {}
    memo = index.get(_MEMO_KEY)
    if memo is None:
        memo = index[_MEMO_KEY] = {}

    cls = type(value)
    if cls is not list and cls is not tuple and cls is not dict:
        if any(cls is proxy for proxy in weakref.ProxyTypes):
            return None
        if _owned_by_qgis(value):
            obj_id = id(value)
            hit = _memo_hit(memo.get(obj_id), value, depth)
            if hit is not None:
                return None if hit[0] is _UNKEEPABLE else hit[0]
            ref = _project_reference(value, index)
            if ref is not None:
                memo[obj_id] = (value, ref, 0, 0, ())
                return ref
            memo[obj_id] = (value, _UNKEEPABLE, -1, -1, ())
            return None
    pass_budget = index.get(_BUDGET_KEY)
    if pass_budget is None:
        pass_budget = index[_BUDGET_KEY] = _PassBudget(
            max_nodes=max(REF_PASS_NODE_BUDGET, int(max_nodes)),
            deadline_s=max(REF_PASS_DEADLINE_S, float(deadline_s)),
        )
    budget = _Budget(max_nodes=max_nodes, deadline_s=deadline_s, pass_budget=pass_budget)
    ref, _val_h, _ref_h, _back, parts = _reference_walk(value, depth, index, memo, budget, {})
    if ref is _UNKEEPABLE or ref is _CYCLE:
        return None
    if python_parts is not None:
        if ref[0] == "value":
            if depth and not plain_value(value):
                python_parts.append(value)
        elif parts:
            python_parts.extend(parts)
    return ref


def _project_reference(value, index):
    try:
        from qgis.core import (
            QgsLayerTreeGroup,
            QgsLayerTreeLayer,
            QgsLayoutItem,
            QgsMapLayer,
            QgsPrintLayout,
            QgsProject,
        )
        from qgis.PyQt import sip

        from ..core.qt_compat import qt_deleted

        project = QgsProject.instance()
        if value is project:
            return ("project",)
        if qt_deleted(value) or not isinstance(
                value, (QgsMapLayer, QgsPrintLayout, QgsLayoutItem, QgsLayerTreeLayer, QgsLayerTreeGroup)):
            return None



        address = sip.unwrapinstance(value)



        if isinstance(value, QgsMapLayer):
            if "layer" not in index:
                index["layer"] = {sip.unwrapinstance(lyr): ("layer", key)
                                  for key, lyr in project.mapLayers().items()}
            return index["layer"].get(address)
        if isinstance(value, (QgsPrintLayout, QgsLayoutItem)):
            if "layouts" not in index:
                index["layouts"] = {sip.unwrapinstance(layout): layout.name()
                                    for layout in project.layoutManager().printLayouts()}
            if isinstance(value, QgsPrintLayout):
                name = index["layouts"].get(address)
                return ("layout", name) if name is not None else None
            if "items" not in index:
                index["items"] = {sip.unwrapinstance(item): ("layout_item", layout.name(), item.uuid())
                                  for layout in project.layoutManager().printLayouts()
                                  for item in layout.items() if isinstance(item, QgsLayoutItem)}
            return index["items"].get(address)
        root = project.layerTreeRoot()
        if isinstance(value, QgsLayerTreeLayer):
            if "nodes" not in index:
                index["nodes"] = {sip.unwrapinstance(node): ("tree_layer", node.layerId())
                                  for node in root.findLayers()}
            return index["nodes"].get(address)
        if "groups" not in index:
            groups, stack = {}, [((), root)]
            while stack:
                path, node = stack.pop()
                groups[sip.unwrapinstance(node)] = ("tree_group", path)
                stack.extend((path + (child.name(),), child) for child in node.children()
                             if isinstance(child, QgsLayerTreeGroup))
            index["groups"] = groups
        return index["groups"].get(address)
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return None


def resolve(ref, project, index=None):

    kind = ref[0]
    if kind == "value":
        return ref[1]
    if kind in ("list", "tuple", "dict"):
        if index is None:
            index = {}

        key = id(ref)
        if key not in index:
            if kind == "dict":
                items = {k: resolve(v, project, index) for k, v in ref[1].items()}
            else:
                items = [resolve(item, project, index) for item in ref[1]]
                if kind == "tuple":
                    items = tuple(items)
            index[key] = (ref, items)
        return index[key][1]
    if kind == "project":
        return project

    if index is not None and ref in index:
        return index[ref]
    found = None
    if kind == "layer":
        found = project.mapLayer(ref[1])
    elif kind in ("layout", "layout_item"):
        found = project.layoutManager().layoutByName(ref[1])
        if found is not None and kind == "layout_item":
            found = found.itemByUuid(ref[2])
    elif kind == "tree_layer":
        found = project.layerTreeRoot().findLayer(ref[1])
    elif kind == "tree_group":
        from qgis.core import QgsLayerTreeGroup

        found = project.layerTreeRoot()
        for name in ref[1]:
            matches = [child for child in found.children()
                       if isinstance(child, QgsLayerTreeGroup) and child.name() == name]
            if len(matches) != 1:
                raise LookupError(kind)
            found = matches[0]
    if found is None:
        raise LookupError(kind)
    if index is not None:
        index[ref] = found
    return found


def ordered_layers(project) -> list:
    try:
        order = [node.layer() for node in project.layerTreeRoot().findLayers()]
        found = [layer for layer in order if layer is not None]
        listed = {layer.id() for layer in found}
        rest = [layer for lid, layer in project.mapLayers().items() if lid not in listed]
        return found + rest
    except Exception:  # noqa: BLE001
        return list(project.mapLayers().values())


_QUOTE_TWINS = str.maketrans({"‘": "'", "’": "'", "‛": "'", "′": "'", "`": "'",
                               "´": "'", "“": '"', "”": '"', "„": '"', "_": " "})


def loose_name(name: str) -> str:


    return " ".join(str(name).translate(_QUOTE_TWINS).casefold().split())


def layer_lookup(project):
    def layer(name_or_id):


        key = str(name_or_id or "")
        found = project.mapLayer(key)
        if found is not None:
            return found
        exact = project.mapLayersByName(key)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise LookupError(f"{len(exact)} layers are called {key!r}; pass one of their ids: "
                              + ", ".join(lyr.id() for lyr in exact[:10]))
        everyone = list(project.mapLayers().values())
        folded = [lyr for lyr in everyone if lyr.name().casefold() == key.casefold()]
        if len(folded) == 1:
            return folded[0]
        wanted = loose_name(key)
        loose = [lyr for lyr in everyone if loose_name(lyr.name()) == wanted]
        if len(loose) == 1 and not folded:
            return loose[0]
        import difflib


        names = [lyr.name() for lyr in ordered_layers(project)]
        names = sorted(names, key=lambda n: -difflib.SequenceMatcher(None, wanted, loose_name(n)).ratio())
        shown = ", ".join(repr(n) for n in names[:20]) or "none"
        raise LookupError(f"No layer is called {key!r}. The project's layers: {shown}.")
    return layer


_QT_MODULES = ("qgis.core", "PyQt5.QtCore", "PyQt6.QtCore")


def encode(value, depth: int = 0):

    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if not any(name in sys.modules for name in _QT_MODULES):


        return _plain(value, depth)
    try:
        from qgis.core import (
            QgsCoordinateReferenceSystem,
            QgsFeature,
            QgsGeometry,
            QgsMapLayer,
            QgsPoint,
            QgsPointXY,
            QgsRectangle,
        )
        from qgis.PyQt.QtCore import QDate, QDateTime, QTime, QVariant
        from qgis.PyQt.QtGui import QColor
    except ImportError:
        return _plain(value, depth)
    if isinstance(value, QVariant):
        return None if value.isNull() else encode(value.value(), depth)
    if isinstance(value, QgsMapLayer):
        return {"id": value.id(), "name": value.name(), "type": _layer_type(value),
                "crs": value.crs().authid() or None}
    if isinstance(value, QgsGeometry):
        return _cut_wkt(value.asWkt()) if not value.isNull() else None
    if isinstance(value, QgsFeature):
        out = {"id": value.id(),
               "attributes": {f.name(): encode(value.attribute(f.name()), depth + 1) for f in value.fields()}}
        if value.hasGeometry():
            out["geometry"] = _cut_wkt(value.geometry().asWkt())
        return out
    if isinstance(value, (QgsPointXY, QgsPoint)):
        return [value.x(), value.y()]
    if isinstance(value, QgsRectangle):
        return [value.xMinimum(), value.yMinimum(), value.xMaximum(), value.yMaximum()]
    if isinstance(value, QgsCoordinateReferenceSystem):
        return value.authid() or value.toWkt()[:200]
    if isinstance(value, QColor):
        return value.name()
    if isinstance(value, (QDate, QDateTime, QTime)):
        return value.toString("yyyy-MM-ddTHH:mm:ss" if isinstance(value, QDateTime) else
                              "yyyy-MM-dd" if isinstance(value, QDate) else "HH:mm:ss")
    return _plain(value, depth)


def _plain(value, depth: int):
    if depth > 6:
        return repr(value)[:200]
    if isinstance(value, dict):
        return {str(k): encode(v, depth + 1) for k, v in list(value.items())[:_LIST_ITEMS]}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        out = [encode(v, depth + 1) for v in items[:_LIST_ITEMS]]
        if len(items) > _LIST_ITEMS:
            out.append(f"... {len(items) - _LIST_ITEMS} more")
        return out
    if hasattr(value, "isoformat"):
        return value.isoformat()
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)[:500]


def _cut_wkt(text: str) -> str:
    return text if len(text) <= WKT_CHARS else text[:WKT_CHARS] + f"... ({len(text)} characters)"


def _layer_type(layer) -> str:
    kind = str(getattr(layer.type(), "name", layer.type()))
    return kind.replace("Layer", "").lower() or "layer"


def result_json(value) -> tuple[object, str]:

    return encode(value), type(value).__name__




IMAGE_KEYS = ("png_base64", "jpeg_base64", "image_base64", "screenshot_base64")
_IMAGES_LIFTED = 6


def lift_images(value) -> tuple[object, dict]:



    if not isinstance(value, dict):
        return value, {}
    images = {key: value[key] for key in IMAGE_KEYS
              if isinstance(value.get(key), str) and value[key]}
    images = dict(list(images.items())[:_IMAGES_LIFTED])
    if not images:
        return value, {}
    return {k: v for k, v in value.items() if k not in images}, images





EXPORTED_PAGES: list[str] = []


def note_page(path: str) -> None:

    if isinstance(path, str) and path and path not in EXPORTED_PAGES and len(EXPORTED_PAGES) < _LIST_ITEMS:
        EXPORTED_PAGES.append(path)


def take_pages(written) -> list[str]:

    pages, EXPORTED_PAGES[:] = list(EXPORTED_PAGES), []
    return [path for path in pages if path in written]


def shown_files(namespace: dict) -> list[str]:









    from ..core.security import validate_read

    value = namespace.get("show_files") if isinstance(namespace, dict) else None
    if isinstance(value, (str, os.PathLike)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for entry in value[:_LIST_ITEMS]:
        try:
            path = os.path.abspath(os.path.expanduser(os.fspath(entry)))
            if not isinstance(path, str) or validate_read(path) is not None:
                continue
            path = str.__str__(path)
            if os.path.isfile(path) and path not in out:
                out.append(path)
        except (TypeError, ValueError, OSError):
            continue
    return out


def _pointer(obj) -> int:
    if obj is None:
        return 0
    try:
        from qgis.PyQt import sip

        return int(sip.unwrapinstance(obj))
    except Exception:  # noqa: BLE001
        return 0


def _signature(layer) -> tuple:
    from ..core.context_layers import count_is_cheap

    look, data = (), ()
    try:
        renderer = layer.renderer()
        look = (_pointer(renderer), layer.opacity(), getattr(layer, "blendMode", lambda: 0)())


        if hasattr(renderer, "dump"):
            look += (renderer.dump(),)
        if hasattr(layer, "labeling"):
            look += (_pointer(layer.labeling()), layer.labelsEnabled())
        if hasattr(layer, "featureCount"):




            count = layer.featureCount() if count_is_cheap(layer) else -1
            data = (count, layer.isModified(), layer.subsetString())
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return layer.name(), look, data


class _State(dict):


    facts: dict


def _quiet(read, default=None):
    try:
        return read()
    except Exception:  # noqa: BLE001
        return default


def _layer_facts(layer) -> dict:
    def names():
        columns = layer.fields()
        return tuple(columns.names()) if hasattr(columns, "names") else tuple(f.name() for f in columns)

    out = {}
    fields = _quiet(names) if hasattr(layer, "fields") else None
    if fields is not None:
        out["fields"] = fields
    crs = _quiet(lambda: layer.crs().authid())
    if crs is not None:
        out["crs"] = crs
    return out


def _tree_visibility(project) -> dict:
    nodes = _quiet(lambda: project.layerTreeRoot().findLayers(), [])
    out = {}
    for node in nodes:
        lid = _quiet(node.layerId)
        shown = _quiet(node.isVisible)
        if lid is not None and shown is not None:
            out[lid] = bool(shown)
    return out


def _item_types(layout) -> dict:


    counts: dict[str, int] = {}
    found = list(_quiet(layout.items, [])) + list(_quiet(layout.multiFrames, []))
    for item in found:
        kind = type(item).__name__
        if not kind.startswith("QgsLayoutItem") or kind == "QgsLayoutItemPage":
            continue
        kind = kind[len("QgsLayoutItem"):] or "Item"
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _off_page(project) -> dict:

    from .layout_quality import off_page

    out = {}
    for layout in _quiet(lambda: project.layoutManager().printLayouts(), []):
        cut = _quiet(lambda layout=layout: off_page(layout))
        if cut:
            out[layout.name()] = cut
    return out


def _drawn_black(layer) -> list[str]:


    from qgis.core import QgsRenderContext, QgsSymbolLayer
    from qgis.PyQt.QtCore import Qt

    from ..core.qt_compat import enum_member

    parts = (("fill", "fillColor", "PropertyFillColor", "brushStyle", Qt.BrushStyle.NoBrush),
             ("outline", "strokeColor", "PropertyStrokeColor", "strokeStyle", Qt.PenStyle.NoPen),
             ("line", "color", "PropertyStrokeColor", "penStyle", Qt.PenStyle.NoPen))
    kinds = {"SimpleFill": parts[:2], "SimpleMarker": parts[:2], "SimpleLine": parts[2:]}
    found: dict[str, None] = {}

    def read(symbol) -> None:
        for part in symbol.symbolLayers() if symbol is not None else ():
            for name, colour, prop, style, none in kinds.get(part.layerType(), ()):
                if (part.enabled() and not getattr(part, colour)().isValid()
                        and (not hasattr(part, style) or getattr(part, style)() != none)
                        and not part.dataDefinedProperties().isActive(enum_member(QgsSymbolLayer, "Property", prop))):
                    found[name] = None
            read(part.subSymbol())

    renderer = layer.renderer()
    for symbol in renderer.symbols(QgsRenderContext()) if hasattr(renderer, "symbols") else ():
        read(symbol)
    return list(found)


def _layouts(project) -> dict:
    found = _quiet(lambda: project.layoutManager().printLayouts(), [])
    out = {}
    for layout in found:
        name = _quiet(layout.name)
        if name is not None:
            out[name] = _item_types(layout)
    return out


def project_state(project) -> dict:
    layers = project.mapLayers()
    state = _State({lid: _signature(layer) for lid, layer in layers.items()})
    state.facts = {
        "layers": {lid: _layer_facts(layer) for lid, layer in layers.items()},
        "visible": _tree_visibility(project),
        "layouts": _layouts(project),
        "off_page": _off_page(project),
        "crs": _crs_name(project.crs()),
    }
    return state


def _crs_name(crs) -> str:

    try:
        return crs.authid() or crs.description() or ""
    except Exception:  # noqa: BLE001
        return ""


class EditWatch:









    def __init__(self, project):
        self.values: dict[str, dict] = {}
        self._project = project


        self._links: list = []
        for lid, layer in _quiet(project.mapLayers, {}).items():
            if not (hasattr(layer, "committedAttributeValuesChanges")
                    and hasattr(layer, "committedGeometriesChanges")):
                continue
            for signal, slot in (("committedAttributeValuesChanges", self._on_values(lid)),
                                 ("committedGeometriesChanges", self._on_geoms(lid))):
                try:
                    getattr(layer, signal).connect(slot)
                    self._links.append((lid, signal, slot))
                except Exception:  # noqa: BLE001  # nosec B110
                    pass

    def _entry(self, lid) -> dict:
        return self.values.setdefault(lid, {"features": set(), "fields": set(), "geometries": set()})

    def _on_values(self, lid):
        def note(_layer_id, changes):
            entry = self._entry(lid)
            names = _quiet(lambda: self._project.mapLayer(lid).fields().names(), [])
            for fid, attrs in dict(changes).items():
                entry["features"].add(fid)
                for idx in dict(attrs):
                    entry["fields"].add(names[idx] if 0 <= idx < len(names) else str(idx))
        return note

    def _on_geoms(self, lid):
        def note(_layer_id, changes):
            self._entry(lid)["geometries"].update(dict(changes))
        return note

    def close(self) -> None:

        from ..core.qt_compat import qt_deleted

        for lid, signal, slot in self._links:
            layer = _quiet(lambda lid=lid: self._project.mapLayer(lid))
            if qt_deleted(layer):
                continue
            try:
                getattr(layer, signal).disconnect(slot)
            except Exception:  # noqa: BLE001  # nosec B110
                pass
        self._links = []


def _settle_tree_removals(project, before) -> None:










    try:
        from qgis.PyQt.QtCore import QCoreApplication, QEvent

        bridge = project.layerTreeRegistryBridge()
        if bridge is None:
            return
        QCoreApplication.removePostedEvents(bridge, QEvent.Type.MetaCall)
        root = project.layerTreeRoot()
        held = (getattr(before, "facts", None) or {}).get("visible") or {}
        if not held:
            return


        present = _quiet(lambda: set(root.findLayerIds()), set())
        missing = held.keys() - present
        if not missing:
            return
        gone = [lid for lid in project.mapLayers() if lid in missing and root.findLayer(lid) is None]
        if gone:
            project.removeMapLayers(gone)
    except Exception:  # noqa: BLE001  # nosec B110
        pass


def changed(before: dict, project, edits: EditWatch | None = None) -> dict:





    _settle_tree_removals(project, before)
    after = project_state(project)
    out: dict = {}
    added = [lid for lid in after if lid not in before]
    removed = [lid for lid in before if lid not in after]
    if added:
        out["added"] = [{"id": lid, "name": after[lid][0]} for lid in added]
    if removed:
        out["removed"] = [before[lid][0] for lid in removed]
    facts0 = getattr(before, "facts", None) or {}
    facts1 = after.facts
    layers0, layers1 = facts0.get("layers", {}), facts1.get("layers", {})



    values = {}
    for lid, entry in ((edits.values if edits is not None else {}) or {}).items():
        if lid not in after or not (entry["features"] or entry["geometries"]):
            continue
        fact = {}
        if entry["features"]:
            fact["features"] = len(entry["features"])
            fact["fields"] = sorted(entry["fields"])
        if entry["geometries"]:
            fact["geometries"] = len(entry["geometries"])
        values[lid] = fact
    for lid in after:
        if lid not in before:
            continue
        (name0, look0, data0), (name1, look1, data1) = before[lid], after[lid]
        if name0 != name1:
            out.setdefault("renamed", []).append({"from": name0, "to": name1})
        if look0 != look1:
            out.setdefault("restyled", []).append(name1)


        refiltered = bool(data0 and data1) and data0[2:] != data1[2:]
        if refiltered:
            out.setdefault("filtered", {})[name1] = [data0[0], data1[0]]
        moved = bool(data0 and data1) and data0[0] != data1[0] and -1 not in (data0[0], data1[0])
        if (data0[1:2] != data1[1:2]) or (moved and not refiltered) or lid in values:
            out.setdefault("edited", []).append(name1)
        if moved and not refiltered:
            out.setdefault("features", {})[name1] = [data0[0], data1[0]]
        f0, f1 = layers0.get(lid, {}), layers1.get(lid, {})
        if "fields" in f0 and "fields" in f1 and f0["fields"] != f1["fields"]:
            old, new = set(f0["fields"]), set(f1["fields"])
            gained = [n for n in f1["fields"] if n not in old]
            lost = [n for n in f0["fields"] if n not in new]
            if gained:
                out.setdefault("fields_added", {})[name1] = gained
            if lost:
                out.setdefault("fields_removed", {})[name1] = lost
        if f0.get("crs") is not None and f1.get("crs") is not None and f0["crs"] != f1["crs"]:
            out.setdefault("crs", {})[name1] = [f0["crs"], f1["crs"]]
    black = {}
    for lid in after:
        if lid in added or before[lid][1] != after[lid][1]:
            colours = _quiet(lambda lid=lid: _drawn_black(project.mapLayer(lid)))
            if colours:
                black[after[lid][0]] = colours
    if black:
        out["invalid_colour_drawn_black"] = black
    cut = {}
    for name, items in facts1.get("off_page", {}).items():
        known = facts0.get("off_page", {}).get(name, {})
        fresh = {item: box for item, box in items.items() if known.get(item) != box}
        if fresh:
            cut[name] = fresh
    if cut:
        out["off_page_cut_on_export"] = cut
    if values:
        out["values"] = {after[lid][0]: fact for lid, fact in values.items()}
    if facts0.get("crs") and facts1.get("crs") and facts0["crs"] != facts1["crs"]:
        out["project_crs"] = [facts0["crs"], facts1["crs"]]
    vis0, vis1 = facts0.get("visible", {}), facts1.get("visible", {})
    for lid, shown in vis1.items():
        if lid in before and lid in vis0 and vis0[lid] != shown:
            out.setdefault("shown" if shown else "hidden", []).append(after[lid][0])
    if "layouts" in facts0:
        lay0, lay1 = facts0["layouts"], facts1.get("layouts", {})
        made = {n: kinds for n, kinds in lay1.items() if n not in lay0}
        gone = [n for n in lay0 if n not in lay1]
        moved = {}
        for name, kinds in lay1.items():
            if name not in lay0:
                continue
            old = lay0[name]
            plus = {k: kinds.get(k, 0) - old.get(k, 0) for k in kinds if kinds.get(k, 0) > old.get(k, 0)}
            minus = {k: old.get(k, 0) - kinds.get(k, 0) for k in old if old.get(k, 0) > kinds.get(k, 0)}
            if plus or minus:
                moved[name] = {k: v for k, v in (("added", plus), ("removed", minus)) if v}
        if made:
            out["layouts_added"] = made
        if gone:
            out["layouts_removed"] = gone
        if moved:
            out["layouts_changed"] = moved
    return out
