# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






































from __future__ import annotations

import ast
import functools
import re

from ..core import code_effects as ce
from .code_guard_runtime import (
    _DENIED_LITERAL_RE,
    _DRIVER_READS,
    _FORMAT_METHODS,
    _PROCESSING_RUNNERS,
    _SQL_METHODS,
    DENIED_ATTRS,
    DENIED_DUNDERS,
    DENIED_NAMES,
    _module_denied,
    _processing_refusal,
)



OWNED_CALL = "__terralab_owned_call__"


_PARSE_ERRORS = (SyntaxError, ValueError, RecursionError, MemoryError)







_DENIED_LITERALS = frozenset({
    "authManager", "environ", "getenv", "systemEnvVars", "systemEnvironment", "system", "popen", "modules",
    "_getframe", "b64decode", "fromhex",
    "subprocess", "ctypes", "socket", "importlib", "eval", "exec", "compile", "__import__", "rmtree", "unlink",
    "sys", "builtins", "CDLL", "WinDLL", "load_extension", "enable_load_extension", "sqlite3", "ctypeslib",
    "utils", "processingRegistry", "executeSql", "execSql", "ExecuteSQL",
})
_EMBEDDED_DUNDER_RE = re.compile(r"__[A-Za-z_]+__")


_MODULE_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")


def _literal_import(node: ast.Call) -> tuple[str, list[str]] | None:





    func = node.func
    if not (isinstance(func, ast.Name) and func.id == "__import__" and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
            and _MODULE_NAME.fullmatch(node.args[0].value)):
        return None
    names: list[str] = []
    for keyword in node.keywords:
        value = keyword.value
        if keyword.arg != "fromlist" or not isinstance(value, (ast.List, ast.Tuple)) or not all(
                isinstance(n, ast.Constant) and isinstance(n.value, str) for n in value.elts):
            return None
        names.extend(n.value for n in value.elts)
    return node.args[0].value, names


class _Checker(ast.NodeVisitor):
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.names: list[str] = []
        self.checked_sql: set[int] = set()
        self.plain_getters: set[int] = set()
        self.driver_reads: set[int] = set()
        self.class_names: set[int] = set()
        self.literal_imports: set[int] = set()


        self.dict_keys: set[int] = set()

    def _refuse(self, node: ast.AST, text: str, name: str = "") -> None:
        line = getattr(node, "lineno", 0)
        self.problems.append(f"line {line}: {text}")
        if name:
            self.names.append(name)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if _module_denied(alias.name):
                self._refuse(node, f"import of {alias.name} is not available in execute_code", alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if node.level:
            self._refuse(node, "relative imports are not available in execute_code")
        if _module_denied(module):
            self._refuse(node, f"import of {module} is not available in execute_code", module)
        for alias in node.names:
            if _module_denied(f"{module}.{alias.name}") or alias.name in DENIED_ATTRS or alias.name in DENIED_NAMES:
                self._refuse(node, f"{module}.{alias.name} is not available in execute_code", alias.name)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        self.dict_keys.update(id(key) for key in node.keys if isinstance(key, ast.Constant))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:



        if id(node) in self.literal_imports:
            pass
        elif node.id in DENIED_NAMES or node.id in DENIED_DUNDERS or node.id == OWNED_CALL:
            self._refuse(node, f"{node.id} is not available in execute_code", node.id)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        attr = node.attr
        inner = node.value
        if (attr in _DRIVER_READS and isinstance(inner, ast.Call) and not inner.args and not inner.keywords
                and isinstance(inner.func, ast.Attribute) and inner.func.attr == "GetDriver"):


            self.driver_reads.add(id(inner.func))
        if (attr == "__name__" and isinstance(node.ctx, ast.Load) and isinstance(inner, ast.Attribute)
                and inner.attr == "__class__"):



            self.class_names.add(id(inner))
        if (attr == "GetDriver" and id(node) in self.driver_reads) or id(node) in self.class_names:
            pass
        elif attr in DENIED_ATTRS or attr in DENIED_NAMES or attr in DENIED_DUNDERS:
            self._refuse(node, f".{attr} is not available in execute_code", attr)
        elif attr in _SQL_METHODS and id(node) not in self.checked_sql:
            self._refuse(node, f".{attr} runs only a plain query written out in the code, as its first argument")
        elif (attr in _FORMAT_METHODS and id(node) not in self.plain_getters
              and not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str))):
            self._refuse(node, f".{attr} runs only on a string written out in the code; an f-string or % "
                               "formats any value")
        self.generic_visit(node)

    def visit_MatchClass(self, node: ast.AST) -> None:


        for attr in getattr(node, "kwd_attrs", ()):
            if attr in DENIED_ATTRS or attr in DENIED_NAMES or attr in DENIED_DUNDERS:
                self._refuse(node, f".{attr} is not available in execute_code", attr)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        literal = _literal_import(node)
        if literal is not None:
            module, names = literal
            self.literal_imports.add(id(func))
            if _module_denied(module):
                self._refuse(node, f"import of {module} is not available in execute_code", module)
            for name in names:
                if _module_denied(f"{module}.{name}") or name in DENIED_ATTRS or name in DENIED_NAMES:
                    self._refuse(node, f"{module}.{name} is not available in execute_code", name)
        if isinstance(func, ast.Attribute) and func.attr in _FORMAT_METHODS and not node.args and not node.keywords:
            self.plain_getters.add(id(func))
        if isinstance(func, ast.Attribute) and func.attr in _SQL_METHODS and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                from .guards import sql_problem

                problem = sql_problem(first.value)
                if problem:
                    self._refuse(node, problem.replace("execute_sql", f".{func.attr}"))
                self.checked_sql.add(id(func))


        name = (func.attr if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                and func.value.id == "processing" else func.id if isinstance(func, ast.Name) else "")
        if name in _PROCESSING_RUNNERS and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and ":" in first.value:
                refused = _processing_refusal(first.value)
                if refused:
                    self._refuse(node, refused)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            match = _DENIED_LITERAL_RE.search(node.value)
            if match:
                self._refuse(node, f"the string '{match.group(0)}' names a credential store or a guarded handler")
            elif node.value in DENIED_DUNDERS or (node.value in _DENIED_LITERALS
                                                  and id(node) not in self.dict_keys):
                self._refuse(node, f"the string literal '{node.value}' is the name of a guarded attribute")
            else:






                for embedded in _EMBEDDED_DUNDER_RE.finditer(node.value):
                    if embedded.group(0) in DENIED_DUNDERS:
                        self._refuse(node, f"the string contains '{embedded.group(0)}', a guarded attribute")
                        break
        self.generic_visit(node)







_NO_ROW = "execute_code refuses these names on this computer."







def _called_name(node) -> str:
    func = getattr(node, "func", None)
    if isinstance(func, ast.Name):
        return func.id
    return getattr(func, "attr", "") or ""


def _list_names(tree) -> set:

    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        value = node.value
        is_list = isinstance(value, (ast.List, ast.ListComp))
        if isinstance(value, ast.Call) and _called_name(value) in ("list", "sorted"):
            is_list = True
        if not is_list:
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _subscripted_layer_names(tree) -> list:






    wanted = []
    projects = {"project"}

    def singleton(value):
        return (
            isinstance(value, ast.Call) and not value.args and not value.keywords
            and isinstance(value.func, ast.Attribute) and value.func.attr == "instance"
            and isinstance(value.func.value, ast.Name) and value.func.value.id == "QgsProject"
        )

    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):

            if isinstance(statement, ast.ImportFrom) and statement.module == "qgis.core" and all(
                item.name == "QgsProject" and item.asname is None for item in statement.names
            ):
                continue
            break
        if not isinstance(statement, ast.Assign) or not all(
            isinstance(target, ast.Name) for target in statement.targets
        ):
            break
        value = statement.value
        targets = {target.id for target in statement.targets}
        if "QgsProject" in targets:
            break
        if singleton(value) or isinstance(value, ast.Name) and value.id in projects:
            projects.update(targets)
            continue
        if not isinstance(value, ast.Subscript) or not isinstance(value.slice, ast.Constant):
            break
        if type(value.slice.value) is not int or value.slice.value != 0:
            break
        call = value.value
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            break
        receiver = call.func.value
        if call.func.attr != "mapLayersByName" or not (
            singleton(receiver) or isinstance(receiver, ast.Name) and receiver.id in projects
        ):
            break
        if len(call.args) != 1 or call.keywords:
            break
        first = call.args[0]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            break
        wanted.append((first.value, getattr(value, "lineno", 0)))
        projects.difference_update(targets)
    return wanted



_PANDAS_EXCEL = frozenset({"read_excel", "to_excel", "ExcelWriter", "ExcelFile"})


def _loads_openpyxl(node) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any(alias.name in _PANDAS_EXCEL for alias in node.names)
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    if name not in _PANDAS_EXCEL:
        return False
    engine = next((k.value for k in node.keywords if k.arg == "engine"), None)
    return not (isinstance(engine, ast.Constant) and isinstance(engine.value, str) and engine.value != "openpyxl")











TRAP_RE = re.compile(
    r"^(set|add|remove|delete|change|commit|rollBack|trigger|reload|refresh|write|read|save|load|import|"
    r"clear|truncate|create|rename|select|selected|deselect|invert|modify|update|move|insert|split|"
    r"reshape|begin|end|destroy|start|undo|redo|take|reorder|resolve|emit)([A-Z0-9_]|$)"
)
TRAP_KEEP = frozenset({"readOnly", "createExpressionContext", "createExpressionContextScope", "createMapRenderer"})
TRAP_BASES = (
    "QgsProject", "QgsMapLayer", "QgsDataProvider", "QgsMapLayerStore", "QgsLayerTreeNode", "QgsFeatureRenderer",
    "QgsSymbol", "QgsSymbolLayer", "QgsRasterRenderer", "QgsAbstractVectorLayerLabeling", "QgsPalLayerSettings",
    "QgsMapLayerStyleManager", "QgsVectorLayerEditBuffer",
)

LIVE_NAMES = frozenset({

    "iface", "processing", "qgis", "edit", "canvas", "active", "tools",
    "QgsApplication", "QgsMapCanvas", "QgsMessageBar", "QgsGui",
    "QgsTask", "QgsTaskManager", "QgsExpressionContextUtils",
    "QgsMapSettings", "QgsMapRendererParallelJob", "QgsMapRendererSequentialJob",
    "QgsMapRendererCustomPainterJob", "QImage", "QPainter", "QFont", "QBrush", "QPen", "QTransform",
    "QPixmap", "QIcon", "QWidget", "QDialog", "QMessageBox", "QApplication", "QCoreApplication", "QTimer",
    "QThread", "QEventLoop",
})

LAYER_HELPERS = frozenset({"layer", "layers"})
LIVE_NAME_PREFIXES = (
    "QgsLayerTree", "QgsLayout", "QgsPrintLayout", "QgsProcessing", "QgsMapTool", "QgsRubberBand",
    "QgsVertexMarker", "QgsMapLayerAction", "QgsSnapping", "QgsAuth",
)
LIVE_MODULES = (
    "processing", "console", "PyQt5", "PyQt6", "sip", "qgis.utils", "qgis.gui", "qgis._gui",
    "qgis.PyQt.QtWidgets", "qgis.PyQt.QtNetwork", "qgis.server",
)
LIVE_ATTRS = frozenset({
    "mapCanvas", "activeLayer", "layerTreeRoot", "layerTreeRegistryBridge", "messageBar", "mainWindow",
    "layoutManager", "mapThemeCollection", "selectedFeatures", "selectedFeatureIds", "selectedFeatureCount",
    "addMapLayer", "addMapLayers", "removeMapLayer", "removeMapLayers",
    "startEditing", "commitChanges", "rollBack", "triggerRepaint", "addFeature", "addFeatures", "deleteFeature",
    "deleteFeatures", "deleteSelectedFeatures", "changeAttributeValue", "changeAttributeValues",
    "changeGeometry", "changeGeometryValues", "changeFeatures", "addAttribute", "addAttributes",
    "deleteAttribute", "deleteAttributes", "renameAttribute", "renameAttributes", "truncate",
    "createSpatialIndex", "createAttributeIndex", "writeBlock", "deleteShapeFile",
    "saveNamedStyle", "saveDefaultStyle", "exportNamedStyle", "writeEntry", "readEntry",
    "customVariables", "setCustomVariables", "snappingConfig", "relationManager", "auxiliaryStorage",
    "annotationManager", "bookmarkManager",
})





_FILE_WRITE_ATTRS = frozenset({"move", "rename", "replace", "remove", "unlink", "rmdir", "removedirs", "rmtree",
                               "truncate", "link", "symlink", "chmod"})








_PATH_WRITE_ATTRS = frozenset({"touch", "symlink_to", "hardlink_to",
                               "extract", "extractall", "writestr", "mkdtemp"})
_QGIS_MODULES = ("qgis", "PyQt5", "PyQt6", "sip")
_PROJECT_WRITE_ATTRS = frozenset({"write", "read", "clear", "removeAllMapLayers"})


class _LiveFinder(ast.NodeVisitor):


    def __init__(self, changing=None, free=frozenset()) -> None:
        self.reason = ""
        self._changing = changing or ()
        self._free = free
        self._names, self._modules, self._attrs = _live_tables()

    def visit(self, node: ast.AST) -> None:
        if not self.reason:
            super().visit(node)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if node.id in self._names or node.id.startswith(LIVE_NAME_PREFIXES):
            self.reason = f"uses {node.id}"
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        for alias in node.names:
            if _module_is_live(alias.name, self._modules):
                self.reason = f"imports {alias.name}"
                return
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        module = node.module or ""
        if _module_is_live(module, self._modules):
            self.reason = f"imports {module}"
            return
        for alias in node.names:
            if alias.name in _PATH_WRITE_ATTRS:
                self.reason = f"writes files with {alias.name}"
                return
            if alias.name in self._names or alias.name.startswith(LIVE_NAME_PREFIXES):
                self.reason = f"uses {alias.name}"
                return
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:  # noqa: N802
        attr = node.attr




        free = _root_name(node.value) in self._free and bool(TRAP_RE.match(attr))
        if attr in self._changing and not free:
            self.reason = f"calls .{attr}, which changes the project"
            return
        if attr in self._attrs and not free:
            self.reason = f"calls .{attr}"
            return
        if isinstance(node.value, ast.Name) and node.value.id in ("shutil", "os") and attr in _FILE_WRITE_ATTRS:
            self.reason = f"writes files with {node.value.id}.{attr}"
            return
        if attr in _PATH_WRITE_ATTRS:
            self.reason = f"writes files with .{attr}"
            return
        if attr in _PROJECT_WRITE_ATTRS and "project" in _source_text(node.value).lower():
            self.reason = f"calls project.{attr}"
            return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        func = node.func
        callee = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
        if callee == "ZipFile":
            modes = list(node.args[1:2]) + [keyword.value for keyword in node.keywords if keyword.arg == "mode"]
            for mode in modes:
                if not (isinstance(mode, ast.Constant) and mode.value == "r"):
                    self.reason = "writes a zip archive"
                    return
        self.generic_visit(node)



def _module_is_live(module: str, modules=LIVE_MODULES) -> bool:
    return any(module == name or module.startswith(name + ".") for name in modules)


def _live_tables() -> tuple:




    try:
        from ..core import tuning
    except ImportError:
        return LIVE_NAMES, LIVE_MODULES, LIVE_ATTRS
    return (tuning.names("live_names", LIVE_NAMES), tuning.names("live_modules", LIVE_MODULES),
            tuning.names("live_attrs", LIVE_ATTRS))


def _source_text(node: ast.AST) -> str:

    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001
        return ""



def _free_receivers(tree: ast.AST, free_classes) -> frozenset:











    imported: set[str] = set()
    other: set[str] = set()
    made: dict[str, set] = {}
    plain = set()
    for node in ast.walk(tree):

        if (isinstance(node, ast.Assign) and isinstance(node.value, (ast.Call, ast.Constant))
                and all(isinstance(target, ast.Name) for target in node.targets)):
            for target in node.targets:
                receivers = made.setdefault(target.id, set())
                if isinstance(node.value, ast.Call):
                    receivers.add(_root_name(node.value.func))
                plain.add(id(target))
        elif isinstance(node, ast.Delete):
            plain.update(id(target) for target in node.targets if isinstance(target, ast.Name))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = (alias.asname or alias.name).split(".")[0]
                module = alias.name if isinstance(node, ast.Import) else (node.module or "")
                if isinstance(node, ast.ImportFrom) and module == "qgis.core" and alias.name in free_classes:
                    imported.add(bound)
                elif getattr(node, "level", 0) or _module_is_live(module.split(".")[0], _QGIS_MODULES):
                    other.add(bound)
                else:
                    imported.add(bound)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and id(node) not in plain:
            other.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            other.add(node.name)
        elif isinstance(node, ast.arg):
            other.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            other.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            other.update(node.names)
    free = (imported | set(free_classes)) - other - set(made)
    grown = True
    while grown:
        grown = False
        for name, receivers in made.items():
            if name not in free and name not in other and name not in imported and receivers <= free:
                free.add(name)
                grown = True
    return frozenset(free)


class _QgisFinder(ast.NodeVisitor):


    def __init__(self) -> None:
        self.needs = False

    def visit(self, node: ast.AST) -> None:
        if not self.needs:
            super().visit(node)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        identifier = node.id


        if identifier in ("project", "NULL", "Qgis") or identifier in LAYER_HELPERS or identifier.startswith("Qgs") \
                or (len(identifier) > 1 and identifier[0] == "Q" and identifier[1].isupper()):
            self.needs = True
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        for alias in node.names:
            if alias.name.startswith(("qgis", "PyQt")):
                self.needs = True
                return
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        if (node.module or "").startswith(("qgis", "PyQt")):
            self.needs = True
            return
        self.generic_visit(node)


def _targets(node: ast.AST) -> set[str]:

    return {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store)}


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp,
           ast.DictComp, ast.GeneratorExp)


class _NamesRead:


    def __init__(self) -> None:
        self.needed: set[str] = set()

    def loads(self, node: ast.AST, bound: set[str]) -> None:

        if node is None:
            return
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, (ast.Load, ast.Del)) and node.id not in bound:
                self.needed.add(node.id)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = set(bound)
            for generator in node.generators:
                self.loads(generator.iter, inner)
                self._store_target(generator.target, inner)
                for condition in generator.ifs:
                    self.loads(condition, inner)
            for part in ((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)):
                self.loads(part, inner)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):


            if not isinstance(node, ast.Lambda):
                for decorator in node.decorator_list:
                    self.loads(decorator, bound)
            for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                self.loads(default, bound)
            local = _scope_locals(node)
            for sub in _scope_nodes(node):
                if (isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Load, ast.Del))
                        and sub.id not in local and sub.id not in bound):
                    self.needed.add(sub.id)
            return
        if isinstance(node, ast.ClassDef):


            for part in list(node.decorator_list) + list(node.bases) + [keyword.value for keyword in node.keywords]:
                self.loads(part, bound)
            inner = set(bound)
            for statement in node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.loads(statement, bound)
                    inner.add(statement.name)
                else:
                    self.statement(statement, inner)
            return
        for child in ast.iter_child_nodes(node):
            self.loads(child, bound)

    def block(self, body: list, bound: set[str]) -> set[str]:

        for statement in body:
            self.statement(statement, bound)
        return bound

    def statement(self, node: ast.stmt, bound: set[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self.loads(node, bound)
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, ast.Assign):
            self.loads(node.value, bound)
            for target in node.targets:
                self._store_target(target, bound)
        elif isinstance(node, ast.AugAssign):
            self.loads(node.value, bound)
            self.loads(node.target if not isinstance(node.target, ast.Name)
                       else ast.Name(id=node.target.id, ctx=ast.Load()), bound)
            self._store_target(node.target, bound)
        elif isinstance(node, ast.AnnAssign):
            self.loads(node.value, bound)
            if node.value is not None:
                self._store_target(node.target, bound)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            self.loads(node.iter, bound)
            inner = set(bound)
            self._store_target(node.target, inner)
            self.block(node.body, inner)
            self.block(node.orelse, set(bound))
        elif isinstance(node, ast.While):
            self.loads(node.test, bound)
            self.block(node.body, set(bound))
            self.block(node.orelse, set(bound))
        elif isinstance(node, ast.If):
            self.loads(node.test, bound)
            then = self.block(node.body, set(bound))
            other = self.block(node.orelse, set(bound))
            if node.orelse:
                bound |= then & other
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                self.loads(item.context_expr, bound)
                if item.optional_vars is not None:
                    self._store_target(item.optional_vars, bound)

            self.block(node.body, set(bound))
        elif isinstance(node, ast.Try) or type(node).__name__ == "TryStar":
            self.block(node.body, set(bound))
            for handler in node.handlers:
                self.loads(handler.type, bound)
                inner = set(bound) | ({handler.name} if handler.name else set())
                self.block(handler.body, inner)
            self.block(node.orelse, set(bound))
            self.block(node.finalbody, bound)
        else:

            self.loads(node, bound)

    def _store_target(self, target: ast.AST, bound: set[str]) -> None:

        for sub in ast.walk(target):
            if isinstance(sub, (ast.Attribute, ast.Subscript)):
                self.loads(sub.value, bound)
                if isinstance(sub, ast.Subscript):
                    self.loads(sub.slice, bound)
        bound |= _targets(target)


def _scope_nodes(scope: ast.AST):

    body = scope.body if isinstance(scope.body, list) else [scope.body]
    for statement in body:
        yield from ast.walk(statement)


def _own_nodes(scope: ast.AST):

    body = scope.body if isinstance(scope.body, list) else [scope.body]
    pending = list(body)
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, _SCOPES):
            continue
        pending.extend(ast.iter_child_nodes(node))


def _scope_locals(node: ast.AST) -> set[str]:

    out: set[str] = set()
    args = node.args
    for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
        out.add(arg.arg)
    for arg in (args.vararg, args.kwarg):
        if arg is not None:
            out.add(arg.arg)
    declared = set()
    for sub in _own_nodes(node):
        if isinstance(sub, (ast.Global, ast.Nonlocal)):
            declared.update(sub.names)
        elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            out.add(sub.id)
        elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(sub.name)
        elif isinstance(sub, (ast.Import, ast.ImportFrom)):
            out.update((alias.asname or alias.name).split(".")[0] for alias in sub.names)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            out.add(sub.name)
    return out - declared


class _LayersFinder(ast.NodeVisitor):










    def __init__(self, helpers=LAYER_HELPERS) -> None:
        self.lists = False
        self.computed = False
        self.helpers = frozenset(helpers)
        self.named: set[str] = set()

    def visit(self, node: ast.AST) -> None:
        if not self.lists:
            super().visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:  # noqa: N802
        if node.attr == "mapLayers":
            self.lists = True
            return
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802

        if node.id in LAYER_HELPERS and node.id in self.helpers:
            self.lists = True
            return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        if isinstance(node.func, ast.Attribute) and node.func.attr in (
                "mapLayer", "mapLayersByName", "mapLayersByShortName"):
            named = bool(node.args) and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str)
            if not named:
                self.lists = True
                return
        if (isinstance(node.func, ast.Name) and node.func.id == "layer" and "layer" in self.helpers
                and len(node.args) == 1 and not node.keywords):
            argument = node.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                self.named.add(argument.value)
            else:


                self.computed = True
                self.visit(argument)
            return
        self.generic_visit(node)





QUIET_CALLS = frozenset({
    "instance", "mapLayer", "mapLayers", "mapLayersByName", "mapLayersByShortName", "fields", "crs", "extent",
    "featureCount", "name", "id", "source", "providerType", "dataProvider", "fileName", "homePath", "ellipsoid",
    "indexOf", "lookupField", "isValid", "geometryType", "wkbType", "customProperty",
})
_PROJECT_ROOTS = frozenset({"project", "QgsProject"})


def _last_line(statement: ast.stmt) -> int:
    return getattr(statement, "end_lineno", None) or statement.lineno


def _assigned_names(targets) -> list[str] | None:
    names: list[str] = []
    for target in targets:
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)) and all(isinstance(item, ast.Name) for item in target.elts):
            names.extend(item.id for item in target.elts)
        else:
            return None
    return names


def _root_name(node: ast.AST) -> str:

    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""


def _quiet_value(node: ast.AST) -> bool:
    if isinstance(node, (ast.Constant, ast.Name)):
        return True
    if isinstance(node, ast.Attribute):
        return _quiet_value(node.value)
    if isinstance(node, ast.Subscript):
        return _quiet_value(node.value) and _quiet_value(node.slice)
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_quiet_value(item) for item in node.elts)
    if isinstance(node, ast.UnaryOp):
        return _quiet_value(node.operand)
    if isinstance(node, ast.BinOp):
        return _quiet_value(node.left) and _quiet_value(node.right)
    if isinstance(node, ast.Call):
        return (isinstance(node.func, ast.Attribute) and node.func.attr in QUIET_CALLS
                and _quiet_value(node.func.value) and _plain_arguments(node))
    return False


def _plain_arguments(call: ast.Call) -> bool:
    return (all(_quiet_value(argument) for argument in call.args)
            and all(keyword.arg is not None and _quiet_value(keyword.value) for keyword in call.keywords))


def _quiet_statement(statement: ast.stmt, rooted: set) -> bool:

    if isinstance(statement, (ast.Import, ast.ImportFrom)):
        for alias in statement.names:
            bound = (alias.asname or alias.name).split(".")[0]


            if isinstance(statement, ast.ImportFrom) and statement.module == "qgis.core" \
                    and alias.name == "QgsProject":
                rooted.add(bound)
            else:
                rooted.discard(bound)
        return True
    if isinstance(statement, ast.Pass):
        return True
    if isinstance(statement, ast.Expr):
        return isinstance(statement.value, ast.Constant)
    if isinstance(statement, (ast.Assign, ast.AnnAssign)):
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        names = _assigned_names(targets)
        if names is None:
            return False
        if statement.value is None:
            return True
        if not _quiet_value(statement.value):
            return False
        if _root_name(statement.value) in rooted:
            rooted.update(names)
        else:
            rooted.difference_update(names)
        return True
    return False


def _plain_trapped_call(statement: ast.stmt, rooted: set) -> bool:
    if not (isinstance(statement, ast.Expr)
            or (isinstance(statement, ast.Assign) and _assigned_names(statement.targets) is not None)):
        return False
    value = statement.value
    return (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and _root_name(value.func) in rooted and _quiet_value(value.func.value) and _plain_arguments(value))







class Snippet:


    def __init__(self, code: str) -> None:
        self.code = code
        self.tree: ast.Module | None = None
        self.error: Exception | None = None
        try:
            self.tree = ast.parse(code)
        except Exception as exc:  # noqa: BLE001
            self.error = exc
        self._memo: dict = {}

    def _tree(self, *quiet: type) -> ast.Module | None:

        if self.error is None:
            return self.tree
        if isinstance(self.error, quiet):
            return None
        raise type(self.error)(*self.error.args)

    def _once(self, key: str, compute):

        if key not in self._memo:
            self._memo[key] = compute()
        return self._memo[key]

    @property
    def refusal(self) -> dict | None:






        refused, name = self._once("guard", self._guard)
        if not refused:
            return None
        if refused.startswith("SyntaxError"):


            return dict(error=refused, code="INVALID_ARGS", suggestion="",  # noqa: C408
                        hint="snippet_syntax_error")

        return dict(error=refused, code="INVALID_ARGS", suggestion=_NO_ROW,  # noqa: C408
                    hint="code_refused", variant=name)

    def _guard(self) -> tuple[str | None, str]:
        tree = self._tree(SyntaxError)
        if tree is None:
            return f"SyntaxError: {self.error.msg} (line {self.error.lineno})", ""
        checker = _Checker()
        checker.visit(tree)
        if not checker.problems:
            return None, ""
        return "Refused before running: " + "; ".join(checker.problems[:6]), (checker.names or [""])[0]

    @property
    def compile_error(self) -> SyntaxError | None:


        tree = self._tree(SyntaxError)
        if tree is None:
            return self.error

        def compiled() -> SyntaxError | None:
            try:
                compile(tree, "<snippet>", "exec")
            except SyntaxError as exc:
                return exc
            return None

        return self._once("compile", compiled)

    def effects(self, **context) -> ce.Verdict:





        text = self.code.strip()
        if not text:
            return ce.Verdict(ce.ASK, ["the code is empty"])

        tree = self.tree if self.code.startswith(text) and not text.endswith("\\") else None
        if tree is None:
            try:
                tree = ast.parse(text)
            except _PARSE_ERRORS:
                return ce.Verdict(ce.ASK, ["the code has a syntax error"])
        return ce.verdict(tree, **context)

    def undefined_name(self, available) -> tuple[str, int] | None:






        tree = self._tree(*_PARSE_ERRORS)
        if tree is None:
            return None
        stored = ce.stored_names(tree)
        for node in sorted((n for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)),
                           key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))):
            if node.id not in stored and node.id not in available:
                return node.id, getattr(node, "lineno", 0)
        return None

    @property
    def openpyxl_line(self) -> int | None:

        for node in ast.walk(self.tree):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level
                     else [])
            if any(name.split(".")[0] == "openpyxl" for name in names) or _loads_openpyxl(node):
                return node.lineno
        return None

    @property
    def spatial_index_line(self) -> int | None:

        lists = _list_names(self.tree)
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call) or _called_name(node) != "QgsSpatialIndex" or not node.args:
                continue
            first = node.args[0]
            if isinstance(first, (ast.List, ast.ListComp)) or (isinstance(first, ast.Name) and first.id in lists):
                return getattr(node, "lineno", 0)
        return None

    @property
    def layer_lookups(self) -> list:

        return _subscripted_layer_names(self.tree)

    def live_reason(self, changing=None, free_classes=frozenset()) -> str:












        tree = self._tree(SyntaxError)
        if tree is None:
            return "does not parse"
        finder = _LiveFinder(changing=changing, free=_free_receivers(tree, free_classes))
        finder.visit(tree)
        return finder.reason

    @property
    def needs_qgis(self) -> bool:

        tree = self._tree(SyntaxError)
        if tree is None:
            return True

        def found() -> bool:
            finder = _QgisFinder()
            finder.visit(tree)
            return finder.needs

        return self._once("needs_qgis", found)

    @property
    def names_read(self) -> frozenset[str]:












        tree = self._tree(SyntaxError)
        if tree is None:
            return frozenset()

        def read() -> frozenset[str]:
            reader = _NamesRead()
            reader.block(tree.body, set())
            return frozenset(reader.needed)

        return self._once("names_read", read)

    @property
    def names_mentioned(self) -> frozenset[str]:

        tree = self._tree(SyntaxError)
        if tree is None:
            return frozenset()
        return self._once("names_mentioned",
                          lambda: frozenset(node.id for node in ast.walk(tree) if isinstance(node, ast.Name)))

    def _layers(self) -> _LayersFinder | None:
        tree = self._tree(SyntaxError)
        if tree is None:
            return None

        def found() -> _LayersFinder:
            finder = _LayersFinder(LAYER_HELPERS & self.names_read)
            finder.visit(tree)
            return finder

        return self._once("layers", found)

    @property
    def lists_layers(self) -> bool:

        finder = self._layers()
        return bool(finder and finder.lists)

    @property
    def helper_layer_names(self) -> frozenset[str]:

        finder = self._layers()
        return frozenset(finder.named) if finder and not finder.lists else frozenset()

    @property
    def helper_computed(self) -> bool:






        finder = self._layers()
        return bool(finder and finder.computed and not finder.lists)

    def quiet_before(self, line: int) -> bool:











        if line <= 0:
            return False
        tree = self._tree(SyntaxError)
        if tree is None:
            return False
        rooted = set(_PROJECT_ROOTS)
        for statement in tree.body:
            if _last_line(statement) < line:
                if not _quiet_statement(statement, rooted):
                    return False
                continue
            holding = [other for other in tree.body if other.lineno <= line <= _last_line(other)]
            return holding == [statement] and _plain_trapped_call(statement, rooted)
        return False

    @property
    def strings(self) -> frozenset[str] | None:

        tree = self._tree(SyntaxError, ValueError)
        if tree is None:
            return None
        return self._once("strings", lambda: frozenset(
            node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)))


@functools.lru_cache(maxsize=4)
def _analyze(code: str) -> Snippet:
    return Snippet(code)


def analyze(code: object) -> Snippet:

    snippet = _analyze(code if isinstance(code, str) else str(code or ""))
    if isinstance(snippet.error, (RecursionError, MemoryError)):
        _analyze.cache_clear()
    return snippet
