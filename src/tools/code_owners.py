# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later









































from __future__ import annotations

import ast
import builtins
import math
import threading
import types

from qgis.core import QgsLayoutMultiFrame, QgsMapLayer, QgsVectorFileWriter
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QByteArray, QObject

from ..core import native_mark
from . import code_clock, code_lethal_args, shared_libxml
from .code_analysis import OWNED_CALL as HELPER

OWNER_ATTR = "_terralab_owner"
HANDED_ATTR = "_terralab_handed"
BUILT_ATTR = "_terralab_built"
_HELPER_FILE = "<snippet-owner>"


_PYTHON_NAMES = frozenset(dir(builtins))



_PLAIN = frozenset({int, float, bool, str, bytes, type(None)})


_PLAIN_OWNERS = frozenset({list, dict, set, frozenset, tuple, str, bytes, bytearray, int, float})

_STANDING_ALONE: set = set()
_NO_SUCH_METHOD: set = set()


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

    if type(value) in (list, tuple) and _PLAIN.issuperset(map(type, value)):
        return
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
            elif type(item).__module__.startswith(("qgis.", "PyQt")):
                _STANDING_ALONE.add(type(item))
        except (AttributeError, TypeError, RuntimeError):
            continue


def _bind_receiver(func, receiver):






    asked = type(receiver), func.__name__
    if asked in _NO_SUCH_METHOD:
        return None
    if not hasattr(*asked):
        _NO_SUCH_METHOD.add(asked)
        return None
    for cls in type(receiver).__mro__:
        descriptor = vars(cls).get(func.__name__)
        kind = type(descriptor)
        if kind.__name__ == "methoddescriptor" and kind.__module__ == "sip":
            if descriptor.__get__(None, cls) == func:
                return descriptor.__get__(receiver, cls)
    return None


_TAKES_OWNERSHIP_PREFIXES = ("set", "add", "append", "insert", "change", "update")


def handed(arg, keeper, clones, built=False, method_name: str = ""):













    takes_ownership = built or bool(method_name and method_name.startswith(_TAKES_OWNERSHIP_PREFIXES))
    if takes_ownership and isinstance(arg, (list, tuple)) and arg:
        if _PLAIN.issuperset(map(type, arg)):
            return arg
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


def _finite_values(owner, args: tuple) -> None:

    from qgis.core import QgsPalLayerSettings, QgsProperty, QgsPropertyCollection, QgsSymbolLayer

    from .finite_values import finite_labels, finite_symbol

    if len(args) == 1 and isinstance(owner, QgsPalLayerSettings) and isinstance(args[0], QgsPropertyCollection):
        finite_labels(args[0])
    elif len(args) == 2 and isinstance(owner, QgsSymbolLayer) and isinstance(args[1], QgsProperty):
        finite_symbol(owner, args[0], args[1])


def guard_call(owner, name: str, args: tuple, kwargs: dict) -> None:


    code_lethal_args.refuse(owner, name, args, kwargs)
    if name in ("setDataDefinedProperties", "setDataDefinedProperty"):
        _finite_values(owner, args)
        return
    if name != "createThemeFromCurrentState":
        return
    root = args[0] if len(args) > 0 else kwargs.get("root")
    model = args[1] if len(args) > 1 else kwargs.get("model")
    if model is None:
        raise RuntimeError("createThemeFromCurrentState needs a QgsLayerTreeModel "
                           "(iface.layerTreeView().layerTreeModel()), not None.")
    if root is None:
        raise RuntimeError("createThemeFromCurrentState needs a live layer tree root.")
    for obj, label in ((root, "root"), (model, "model")):
        if isinstance(obj, sip.simplewrapper):
            try:
                if sip.isdeleted(obj):
                    raise RuntimeError(f"createThemeFromCurrentState received a deleted {label}.")
            except TypeError:
                pass
    if hasattr(model, "rootGroup"):
        try:
            model_root = model.rootGroup()
        except RuntimeError as exc:
            raise RuntimeError("createThemeFromCurrentState received a deleted legend model.") from exc
        if model_root is None or (isinstance(model_root, sip.simplewrapper) and sip.isdeleted(model_root)):
            raise RuntimeError("QgsLayerTreeModel has no live rootGroup for createThemeFromCurrentState.")
        if model_root is not root:
            try:
                if sip.unwrapinstance(model_root) != sip.unwrapinstance(root):
                    raise RuntimeError(
                        "createThemeFromCurrentState requires a QgsLayerTreeModel built on the same "
                        "QgsLayerTree root (or iface.layerTreeView().layerTreeModel()).")
            except TypeError:
                pass



_GUARDED = code_lethal_args.CHECKED | {"setDataDefinedProperties", "setDataDefinedProperty",
                                       "createThemeFromCurrentState"}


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
    if clock_due and clock_due.pop(get_ident(), None):
        raise CodeTimeout()
    if name is None:
        if owner is ...:
            if clock_out and clock_out[-1].is_set():
                raise CodeTimeout()
            return None
        func = owner
        kind = type(func)
        if kind is function:
            value = func(*args, **kwargs)
            return aliased(value, args) if isinstance(value, wrapper) else value
        # A plain zero-argument constructor has neither a receiver nor inputs to retain.
        # A bound getter does, even when stored under a different name.
        if not (args or kwargs) and isinstance(func, wrapper_type):
            return func()
    else:
        func = getattr(owner, name)
        if type(owner) in plain_owners or owner is math:
            return func(*args, **kwargs)
        kind = type(func)
    # Native: a PyQGIS or Qt class, or a method bound to one of their objects or classes, a sip method
    # or the tripwire's wrapper around one (code_tripwire._patch_one), which hands its arguments on.
    if kind is builtin:
        holder = func.__self__
        is_native = isinstance(holder, wrapper)
        if not is_native:
            is_native = isinstance(holder, wrapper_type)
            bound = bind_receiver(func, args[0]) if args and isinstance(args[0], wrapper) else None
            if bound is not None:
                owner, name, func, args, is_native = args[0], func.__name__, bound, args[1:], True
    elif kind is method:
        is_native = isinstance(func.__self__, wrappers)
    else:
        is_native = isinstance(func, wrapper_type)
    if name is None:
        if not is_native:
            # On Qt 5 a static SIP method may have no __self__ at all.
            if kind is builtin:
                guard_call(None, func.__name__, args, kwargs)
                return adopted(aliased(func(*args, **kwargs), args))
            return aliased(func(*args, **kwargs), args)
        if not isinstance(func, wrapper_type):
            # Keep the captured method even if the attribute has since changed.
            owner, name = func.__self__, func.__name__
    if not (args or kwargs):
        if name in checked_bare:
            guard_call(owner, name, args, kwargs)
        if is_native or (kind is builtin and isinstance(owner, static_owners)):
            mark = enter(owner, name)
            try:
                value = func()
            finally:
                leave(mark)
        else:
            value = func()
    elif is_native:
        if name in guarded:
            guard_call(owner, name, args, kwargs)
        elif name is None:
            for arg in args:
                if arg is None:  # all a constructor is asked about
                    guard_call(owner, name, args, kwargs)
                    break
        mark = enter(owner, name)
        try:
            # Only SIP objects and sequences can carry ownership. Coordinates, field indices
            # and text still need the native call marker and the result's owner.
            transfer = bool(kwargs)
            if not transfer:
                for arg in args:
                    if isinstance(arg, lendable):
                        transfer = True
                        break
            if transfer:
                built = isinstance(func, wrapper_type)
                keeper = None if built else keeper_of(owner)
                clones = []
                # What Python owns is handed as it is (``handed`` says so too, one call later).
                args = tuple([arg if isinstance(arg, wrapper) and ispyowned(arg)
                              else handed(arg, keeper, clones, built, name) for arg in args])
                if kwargs:
                    kwargs = {{key: handed(arg, keeper, clones, built, name) for key, arg in kwargs.items()}}
                value = func(*args, **kwargs)
                if clones:
                    value = kept(value, clones)
            else:
                value = func(*args)
            if isinstance(value, multi_frame):
                value = adopted(value)
        finally:
            leave(mark)
        if transfer and built:
            value = holds_args(value, args, kwargs)
        elif transfer and isinstance(owner, qobject):
            parented(owner, args, kwargs)
    elif kind is builtin and isinstance(owner, static_owners):
        if name in guarded:
            guard_call(owner, name, args, kwargs)
        mark = enter(owner, name)
        try:
            value = adopted(aliased(func(*args, **kwargs), args))
        finally:
            leave(mark)
    else:
        value = aliased(func(*args, **kwargs), args)
    if isinstance(value, lendable) and not (type(value) in standing_alone and ispyowned(value)):
        tie(owner, value)
    return value
"""
_scope: dict = {"tie": tie, "handed": handed, "kept": kept, "adopted": adopted, "parented": parented,
                "holds_args": holds_args, "aliased": aliased,
                "guard_call": guard_call, "checked_bare": code_lethal_args.CHECKED_BARE,
                "bind_receiver": _bind_receiver,
                "clock_out": code_clock.CLOCK_OUT, "clock_due": code_clock.CLOCK_DUE,
                "get_ident": threading.get_ident, "CodeTimeout": code_clock.CodeTimeout,
                "keeper_of": _keeper,
                "enter": native_mark.enter, "leave": native_mark.leave, "builtin": type(len),
                "static_owners": (sip.wrappertype, type(builtins)),
                "getattr": getattr, "tuple": tuple, "isinstance": isinstance, "type": type,
                "wrapper": sip.simplewrapper, "wrapper_type": sip.wrappertype,
                "wrappers": (sip.simplewrapper, sip.wrappertype), "ispyowned": sip.ispyowned,
                "qobject": QObject, "multi_frame": QgsLayoutMultiFrame,
                "function": types.FunctionType, "method": types.MethodType, "math": math,
                "standing_alone": _STANDING_ALONE,
                "plain_owners": _PLAIN_OWNERS, "guarded": _GUARDED,
                "lendable": (sip.simplewrapper, list, tuple)}
exec(compile(_SOURCE, _HELPER_FILE, "exec"), _scope)  # nosec B102
owned_call = _scope[HELPER]

_HOLD_FILES = (QgsMapLayer, QgsVectorFileWriter)


class _NotTheFiles:


    def __contains__(self, kind) -> bool:
        return kind in _STANDING_ALONE and not issubclass(kind, _HOLD_FILES)


def keep_libxml_awake() -> None:



    if _scope["leave"] is not native_mark.leave:
        return

    from qgis.core import edit

    class AwakeEdit(edit):


        def __exit__(self, *raised):
            try:
                return super().__exit__(*raised)
            finally:
                shared_libxml.wake()

    def leave(mark) -> None:
        native_mark.leave(mark)
        shared_libxml.wake()

    def aliased_awake(value, args):
        shared_libxml.wake()
        return AwakeEdit(value.layer) if type(value) is edit else aliased(value, args)

    def tie_awake(owner, value) -> None:
        tie(owner, value)
        if isinstance(value, _HOLD_FILES) and sip.ispyowned(value):
            shared_libxml.wakes_as_it_closes(value)

    _scope.update(leave=leave, aliased=aliased_awake, tie=tie_awake, standing_alone=_NotTheFiles())


class _Calls(ast.NodeTransformer):
    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        func = node.func
        if isinstance(func, ast.Attribute):
            target = [func.value, ast.Constant(value=func.attr)]
        elif not (isinstance(func, ast.Name) and func.id in _PYTHON_NAMES):
            target = [func, ast.Constant(value=None)]
        else:
            return node
        routed = ast.Call(func=ast.Name(id=HELPER, ctx=ast.Load()), args=[*target, *node.args],
                          keywords=node.keywords)
        return ast.copy_location(routed, node)


class _Clock(ast.NodeTransformer):










    _CATCHERS = (ast.Try, ast.With, ast.AsyncWith) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())

    @staticmethod
    def _check(at: ast.AST) -> ast.stmt:
        call = ast.Call(func=ast.Name(id=HELPER, ctx=ast.Load()),
                        args=[ast.Constant(value=...), ast.Constant(value=None)], keywords=[])
        return ast.copy_location(ast.Expr(value=call), at)

    def _loop(self, node):
        if any(isinstance(inner, self._CATCHERS) for statement in node.body for inner in ast.walk(statement)):
            node.body.insert(0, self._check(node.body[0]))
        self.generic_visit(node)
        return node

    def _function(self, node):
        self.generic_visit(node)
        first = node.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(
            first.value.value, str)
        node.body.insert(1 if docstring else 0, self._check(first))
        return node

    def _try(self, node):
        self.generic_visit(node)
        for handler in node.handlers:
            handler.body.append(self._check(handler.body[-1]))
        if node.finalbody:
            node.finalbody.append(self._check(node.finalbody[-1]))
        return node

    visit_For = visit_AsyncFor = visit_While = _loop  # noqa: N815
    visit_FunctionDef = visit_AsyncFunctionDef = _function  # noqa: N815
    visit_Try = _try  # noqa: N815
    if hasattr(ast, "TryStar"):
        visit_TryStar = _try  # noqa: N815


def compile_snippet(code: str, filename: str):





    tree = _Clock().visit(_Calls().visit(ast.parse(code, filename, "exec")))
    return compile(ast.fix_missing_locations(tree), filename, "exec")
