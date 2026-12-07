# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









































from __future__ import annotations

import ast
import builtins

from qgis.core import QgsLayoutMultiFrame, QgsMapLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QByteArray, QObject

from .code_guard import OWNED_CALL as HELPER

OWNER_ATTR = "_terralab_owner"
HANDED_ATTR = "_terralab_handed"
BUILT_ATTR = "_terralab_built"
_HELPER_FILE = "<snippet-owner>"


_PYTHON_NAMES = frozenset(dir(builtins))


def _keeper(obj):

    if not isinstance(obj, sip.simplewrapper):
        return None
    try:
        if sip.ispyowned(obj):
            return obj
        return obj.__dict__.get(OWNER_ATTR)
    except (AttributeError, TypeError, RuntimeError):
        return None


def tie(owner, value) -> None:

    keeper = _keeper(owner)
    if keeper is None:
        return
    items = value if isinstance(value, (list, tuple)) else (value,)
    for item in items:
        if not isinstance(item, sip.simplewrapper) or item is owner or item is keeper:
            continue
        try:




            if not sip.ispyowned(item) or hasattr(type(item), "__next__") or isinstance(item, QByteArray):
                setattr(item, OWNER_ATTR, keeper)
        except (AttributeError, TypeError, RuntimeError):
            continue


def _native(func) -> bool:


    if isinstance(func, sip.wrappertype):
        return True
    return (type(func).__name__ in ("builtin_function_or_method", "method")
            and isinstance(getattr(func, "__self__", None), (sip.simplewrapper, sip.wrappertype)))


_TAKES_OWNERSHIP_PREFIXES = ("set", "add", "append", "insert", "change", "update")


def handed(arg, keeper, clones, built=False, method_name: str = ""):











    takes_ownership = built or bool(method_name and method_name.startswith(_TAKES_OWNERSHIP_PREFIXES))
    if takes_ownership and isinstance(arg, (list, tuple)) and arg:
        out = [handed(item, keeper, clones, built, method_name) for item in arg]
        if any(a is not b for a, b in zip(arg, out)):
            return tuple(out) if isinstance(arg, tuple) else out
        return arg
    if not isinstance(arg, sip.simplewrapper) or isinstance(arg, QObject):
        return arg
    try:
        lender = arg.__dict__.get(OWNER_ATTR)
        if sip.ispyowned(arg) or not hasattr(arg, "clone"):
            return arg
        if not takes_ownership and (lender is None or lender is keeper):
            return arg
        clone = arg.clone()
    except Exception:  # noqa: BLE001
        return arg
    clones.append(clone)
    return clone


def aliased(value, args):




    if not isinstance(value, sip.simplewrapper):
        return value
    try:
        if sip.ispyowned(value):
            return value
        address = sip.unwrapinstance(value)
    except (TypeError, RuntimeError):
        return value
    for arg in args:
        if arg is value or not isinstance(arg, sip.simplewrapper):
            continue
        try:
            if sip.unwrapinstance(arg) != address:
                continue
        except (TypeError, RuntimeError):
            continue
        keeper = _keeper(arg)
        if keeper is not None:
            try:
                setattr(value, OWNER_ATTR, keeper)
            except (AttributeError, TypeError, RuntimeError):
                pass
        break
    return value


def kept(value, clones):


    if clones and isinstance(value, sip.simplewrapper):
        try:
            setattr(value, HANDED_ATTR, clones)
        except (AttributeError, TypeError, RuntimeError):
            pass
    return value


def holds_args(value, args, kwargs):





    if not isinstance(value, sip.simplewrapper):
        return value
    try:
        parent = QObject.parent(value) if isinstance(value, QObject) else None
        held = []
        for arg in (*args, *kwargs.values()):
            if not isinstance(arg, sip.simplewrapper) or arg is parent:
                continue
            keeper = _keeper(arg)
            if keeper is not None and keeper is not parent:
                held.append(keeper)
            elif sip.ispyowned(arg):
                held.append(arg)
        if held:
            setattr(value, BUILT_ATTR, held)
    except (AttributeError, TypeError, RuntimeError):
        pass
    return value


def guard_call(owner, name: str, args: tuple, kwargs: dict) -> None:


    if name != "createThemeFromCurrentState":
        return
    root = args[0] if len(args) > 0 else kwargs.get("root")
    model = args[1] if len(args) > 1 else kwargs.get("model")
    for obj, label in ((root, "root"), (model, "model")):
        if obj is not None and isinstance(obj, sip.simplewrapper):
            try:
                if sip.isdeleted(obj):
                    raise RuntimeError(f"createThemeFromCurrentState received a deleted {label}.")
            except TypeError:
                pass
    if model is not None and hasattr(model, "rootGroup"):
        try:
            model_root = model.rootGroup()
        except RuntimeError as exc:
            raise RuntimeError("createThemeFromCurrentState received a deleted legend model.") from exc
        if model_root is None or (isinstance(model_root, sip.simplewrapper) and sip.isdeleted(model_root)):
            raise RuntimeError("QgsLayerTreeModel has no live rootGroup for createThemeFromCurrentState.")
        if root is not None and model_root is not root:
            try:
                if sip.unwrapinstance(model_root) != sip.unwrapinstance(root):
                    raise RuntimeError(
                        "createThemeFromCurrentState requires a QgsLayerTreeModel built on the same "
                        "QgsLayerTree root (or iface.layerTreeView().layerTreeModel()).")
            except TypeError:
                pass


def adopted(value):







    if not isinstance(value, QgsLayoutMultiFrame):
        return value
    try:
        layout = value.layout()
        if sip.ispyowned(value) and layout is not None and value in layout.multiFrames():
            layout.addMultiFrame(value)
    except (AttributeError, TypeError, RuntimeError):
        pass
    return value


def parented(receiver, args, kwargs) -> None:








    if not isinstance(receiver, QObject):
        return
    for arg in (*args, *kwargs.values()):
        if not isinstance(arg, QObject) or arg is receiver or isinstance(arg, QgsMapLayer):
            continue
        try:
            if (sip.ispyowned(arg) and not arg.isWidgetType() and QObject.parent(arg) is None
                    and type(arg).__module__.startswith(("qgis.", "PyQt"))):
                QObject.setParent(arg, receiver)
        except (AttributeError, TypeError, RuntimeError):
            continue


_SOURCE = f"""
def {HELPER}(owner, name, /, *args, **kwargs):
    if name is None:
        if native(owner):
            clones = []
            built = isinstance(owner, sip.wrappertype)
            args = tuple([handed(arg, None, clones, built) for arg in args])
            kwargs = {{key: handed(arg, None, clones, built) for key, arg in kwargs.items()}}
            value = adopted(kept(owner(*args, **kwargs), clones))
            return holds_args(value, args, kwargs) if built else value
        return aliased(owner(*args, **kwargs), args)
    func = getattr(owner, name)
    if not (args or kwargs):
        value = func()
    elif native(func):
        guard_call(owner, name, args, kwargs)
        keeper = keeper_of(owner)
        clones = []
        args = tuple([handed(arg, keeper, clones, False, name) for arg in args])
        kwargs = {{key: handed(arg, keeper, clones, False, name) for key, arg in kwargs.items()}}
        value = adopted(kept(func(*args, **kwargs), clones))
        parented(owner, args, kwargs)
    else:
        value = aliased(func(*args, **kwargs), args)
    if isinstance(value, lendable):
        tie(owner, value)
    return value
"""
_scope: dict = {"tie": tie, "handed": handed, "kept": kept, "adopted": adopted, "parented": parented,
                "holds_args": holds_args, "aliased": aliased,
                "guard_call": guard_call, "native": _native, "keeper_of": _keeper, "sip": sip,
                "getattr": getattr, "tuple": tuple, "isinstance": isinstance,
                "lendable": (sip.simplewrapper, list, tuple)}
exec(compile(_SOURCE, _HELPER_FILE, "exec"), _scope)  # nosec B102
owned_call = _scope[HELPER]


class _Calls(ast.NodeTransformer):
    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        func = node.func
        if isinstance(func, ast.Attribute):
            target = [func.value, ast.Constant(value=func.attr)]
        elif (node.args or node.keywords) and not (isinstance(func, ast.Name) and func.id in _PYTHON_NAMES):
            target = [func, ast.Constant(value=None)]
        else:
            return node
        routed = ast.Call(func=ast.Name(id=HELPER, ctx=ast.Load()), args=[*target, *node.args],
                          keywords=node.keywords)
        return ast.copy_location(routed, node)


def compile_snippet(code: str, filename: str):




    tree = _Calls().visit(ast.parse(code, filename, "exec"))
    return compile(ast.fix_missing_locations(tree), filename, "exec")
