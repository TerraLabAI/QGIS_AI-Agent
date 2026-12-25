# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




















































from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import unquote, unquote_plus

R = "R"
P = "P"
FP = "FP"
FW = "FW"
D = "D"
ASK = "ASK"
RANK = {R: 0, P: 1, FP: 2, FW: 3, D: 4, ASK: 5}

DANGER = {R: "read", P: "write", FP: "write", FW: "destructive", D: "destructive", ASK: "destructive"}


UNSEEN = "its changes to your project cannot be shown before it runs"


def higher(a: str, b: str) -> str:
    return a if RANK.get(a, RANK[ASK]) >= RANK.get(b, RANK[ASK]) else b





_R_MODULES = frozenset({
    "qgis", "qgis.core", "qgis.gui", "qgis.PyQt", "qgis.PyQt.QtCore", "qgis.PyQt.QtGui",
    "collections", "datetime", "itertools", "json", "math", "re", "statistics", "random", "string",
    "functools", "csv", "decimal", "fractions", "time", "textwrap", "unicodedata", "copy", "heapq",
    "bisect", "numbers", "typing", "dataclasses", "enum", "uuid", "os.path", "numpy", "io",



    "shapely", "shapely.geometry", "shapely.ops", "shapely.affinity", "shapely.prepared",
    "shapely.strtree", "shapely.validation", "shapely.wkt", "shapely.wkb",
    "PyQt5.QtCore", "PyQt5.QtGui", "PyQt6.QtCore", "PyQt6.QtGui",

    "pyproj",


    "html", "xml", "xml.etree", "xml.etree.ElementTree", "xml.sax.saxutils",

    "base64", "posixpath", "ntpath",
})
_P_MODULES = frozenset({"processing"})




_FILE_MODULES = frozenset({"os", "shutil", "pathlib", "glob", "tempfile", "zipfile", "osgeo", "osgeo.gdal",
                           "osgeo.ogr", "osgeo.osr", "sys",
                           "matplotlib", "matplotlib.pyplot", "matplotlib.figure", "matplotlib.colors",
                           "matplotlib.ticker", "matplotlib.dates", "matplotlib.patches", "matplotlib.cm",
                           "PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont", "PIL.ImageOps",
                           "pypdf"})



_LIBRARY_MODULES = frozenset({"numpy", "matplotlib", "PIL", "pypdf", "shapely", "pyproj", "html", "xml", "re",
                              "base64"})






_R_NAMES = frozenset({
    "abs", "all", "any", "bool", "bytes", "callable", "chr", "dict", "dir", "divmod", "enumerate", "filter",
    "float", "format", "frozenset", "hasattr", "hash", "hex", "id", "int", "isinstance", "issubclass", "iter",
    "len", "list", "map", "max", "min", "next", "oct", "ord", "pow", "print", "range", "repr", "reversed",
    "round", "set", "slice", "sorted", "str", "sum", "tuple", "type", "zip", "object", "super",
    "Exception", "ValueError", "RuntimeError", "KeyError", "TypeError", "IndexError", "StopIteration",
    "defaultdict", "Counter", "OrderedDict", "namedtuple", "deque",

    "layer", "layers", "read_text", "validate_path",


    "StringIO", "BytesIO", "TextIOWrapper",


    "Path",
})
_P_NAMES: frozenset = frozenset()

_FP_NAMES = frozenset({"QgsVectorFileWriter", "open"})


_R_ATTRS = frozenset({

    "add", "append", "clear", "copy", "discard", "extend", "insert", "pop", "popitem", "remove",
    "reverse", "setdefault", "sort", "update", "keys", "values", "items", "get", "count", "format", "title",
    "difference", "intersection", "symmetric_difference", "endswith", "startswith",
    "find", "rfind", "index", "join", "lower", "upper", "capitalize", "casefold", "replace",
    "split", "rsplit", "splitlines", "strip", "lstrip", "rstrip", "zfill", "ljust", "rjust", "isdigit", "isalpha",
    "isalnum", "isnumeric", "encode", "decode", "most_common", "elements",
    "isoformat", "strftime", "strptime", "timestamp", "date", "total_seconds", "now", "today",
    "fromisoformat", "fromtimestamp", "group", "groups", "groupdict", "match", "search", "fullmatch",
    "findall", "finditer", "sub", "subn", "compile", "escape",
    "dumps", "loads", "load", "read", "readline", "readlines", "close", "seek", "tell", "getvalue",
    "DictReader", "reader", "Sniffer", "sniff", "has_header",
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh", "radians", "degrees",
    "hypot", "sqrt", "exp", "log", "log10", "log2", "floor", "ceil", "fabs", "isfinite", "isnan", "isinf",
    "pi", "tau", "inf", "nan", "sep", "linesep", "pathsep", "version", "version_info", "platform", "args",
    "isclose", "prod", "fsum", "copysign", "trunc", "dist", "pow", "comb", "perm", "gcd",
    "mean", "median", "sum", "fmean", "pstdev", "stdev", "variance", "pvariance", "quantiles", "mode",
    "median_low", "median_high",
    "random", "randint", "uniform", "choice", "choices", "shuffle", "seed", "gauss", "randrange",
    "chain", "groupby", "product", "combinations", "permutations", "islice", "accumulate", "zip_longest",
    "cycle", "repeat", "starmap", "tee", "pairwise", "reduce", "partial", "lru_cache",
    "cmp_to_key", "deepcopy", "heappush", "heappop", "nlargest", "nsmallest", "bisect_left",
    "bisect_right", "uuid4", "hex",

    "array", "asarray", "zeros", "ones", "full", "arange", "linspace", "where", "nanmean", "nanmin",
    "nanmax", "nansum", "percentile", "histogram", "unique", "reshape", "astype", "norm", "min", "max",
    "std", "argmin", "argmax", "flatten", "ravel", "tolist", "any", "all", "abs",

    "exists", "isfile", "isdir", "getsize", "getmtime", "basename", "dirname", "splitext", "abspath",
    "normpath", "realpath", "relpath", "expanduser", "listdir", "scandir", "walk", "stat", "glob",
    "iglob", "is_file", "is_dir", "iterdir", "read_text", "read_bytes", "resolve", "with_suffix",
    "with_name", "suffix", "stem", "gettempdir", "namelist", "infolist", "getinfo", "as_posix", "testzip",


    "st_size", "st_mtime", "st_ctime", "st_atime", "st_mode",
    "filename", "file_size", "compress_size", "date_time", "parent", "parents",

    "StringIO", "BytesIO", "TextIOWrapper",


    "open",

    "validate_path",
})


_P_ATTRS: frozenset = frozenset({"setAttribute"})

_FP_ATTRS = frozenset({
    "writeAsVectorFormat", "writeAsVectorFormatV2", "writeAsVectorFormatV3", "writeRaster", "create",
    "saveNamedStyle", "saveSldStyle", "saveAsImage", "exportToImage", "exportToPdf", "exportToPdfs",
    "exportToSvg", "print", "write", "writerow", "writerows", "writer", "makedirs", "mkdir", "copy",
    "copy2", "copyfile", "extract", "extractall", "writestr", "mkdtemp", "NamedTemporaryFile",
    "TemporaryDirectory", "savetxt", "savefig", "imsave", "write_text", "write_bytes",


    "Translate", "Warp", "VectorTranslate", "BuildVRT", "Create", "CreateCopy", "CreateDataSource",
})




_FW_ATTRS = frozenset({"save", "saveDefaultStyle", "saveStyleToDatabase", "writeLayerXml", "setFileName"})

_ROW_DELETES = frozenset({"deleteFeature", "deleteFeatures", "deleteSelectedFeatures", "deleteAttribute",
                          "deleteAttributes"})

_D_ATTRS = frozenset({"removeAllMapLayers", "deleteShapeFile", "deleteStyleFromDatabase", "clear_project"})

_UNPROVABLE = frozenset({
    "__import__", "breakpoint", "compile", "delattr", "eval", "exec", "getattr", "globals", "input",
    "locals", "memoryview", "setattr", "vars", "QTimer", "QThread", "QEventLoop", "threading",
    "QgsTask", "QgsApplication",
})


_APP_PATH_READS = frozenset({"svgPaths", "defaultSvgPaths", "prefixPath", "pkgDataPath", "qgisSettingsDirPath",
                             "qgisUserDatabaseFilePath", "locale", "osName", "platform", "applicationName"})




_DEFERRED_ATTRS = frozenset({"connect", "singleShot", "start", "exec", "exec_", "processEvents",
                             "addTask", "callLater"})



_INSPECTORS = frozenset({"str", "repr", "int", "callable", "hasattr", "type", "isinstance", "dir", "bool"})

_OS_WRITES = frozenset({"remove", "replace"})




_LIBRARY_OWN = frozenset({"rcParams", "rcParamsDefault", "rcParamsOrig", "convert", "invert", "normalize",
                          "select", "set"})

_PATH_CLASSES = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath"})

_PATH_TEXT_ATTRS = frozenset({"name", "stem", "suffix", "suffixes", "parts", "anchor", "drive", "root"})
_PATH_TEXT_CALLS = frozenset({"as_posix", "as_uri", "read_text", "read_bytes", "exists", "is_file", "is_dir",
                              "stat", "samefile"})


_GDAL_INFO_WRITES = frozenset({"stats", "hist", "approxStats"})
_GDAL_INFO_OPTIONS = frozenset({"-stats", "-hist", "-approx_stats"})




_NAME_DUNDERS = frozenset({"__name__", "__qualname__", "__module__", "__doc__", "__version__"})


SHIPPED_TABLES = {
    "r_modules": _R_MODULES, "p_modules": _P_MODULES, "file_modules": _FILE_MODULES,
    "library_modules": _LIBRARY_MODULES,
    "r_names": _R_NAMES, "p_names": _P_NAMES, "fp_names": _FP_NAMES,
    "r_attrs": _R_ATTRS, "p_attrs": _P_ATTRS, "fp_attrs": _FP_ATTRS, "fw_attrs": _FW_ATTRS, "d_attrs": _D_ATTRS,
    "row_deletes": _ROW_DELETES, "unprovable": _UNPROVABLE, "deferred_attrs": _DEFERRED_ATTRS,
}






_NAME_LADDER = {"r_names": 0, "p_names": 1, "fp_names": 2}
_ATTR_LADDER = {"r_attrs": 0, "p_attrs": 1, "fp_attrs": 2, "fw_attrs": 3, "d_attrs": 4}

_SERVED: list = [(), None]


def merged_tables(*served: dict) -> dict:

    sources = (SHIPPED_TABLES, *(doc for doc in served if isinstance(doc, dict)))
    out = {name: set(table) for name, table in SHIPPED_TABLES.items()}
    for ladder in (_NAME_LADDER, _ATTR_LADDER):
        rank: dict[str, int] = {}
        for source in sources:
            for table, level in ladder.items():
                for name in source.get(table) or ():
                    rank[name] = max(rank.get(name, level), level)
        for table in ladder:
            out[table] = set()
        by_level = {level: table for table, level in ladder.items()}
        for name, level in rank.items():
            out[by_level[level]].add(name)
    for table in SHIPPED_TABLES:
        if table not in _NAME_LADDER and table not in _ATTR_LADDER:
            for source in sources[1:]:
                out[table] |= set(source.get(table) or ())
    return {name: frozenset(table) for name, table in out.items()}


def tables() -> dict:





    try:
        from . import tuning
    except ImportError:
        docs: tuple = ()
    else:
        docs = (tuning.service_doc("code_tables"), tuning.service_doc("code_classes"))
    if _SERVED[1] is None or len(docs) != len(_SERVED[0]) or any(a is not b for a, b in zip(docs, _SERVED[0])):
        _SERVED[:] = [docs, merged_tables(*docs)]
    return _SERVED[1]


@dataclass
class Verdict:


    cls: str
    reasons: list = field(default_factory=list)
    unknown: list = field(default_factory=list)




    floor: str = R
    unprovable: bool = False


    user: bool = False



    drops_user: bool = False


    removes: bool = False



    layers: frozenset | None = None

    @property
    def danger(self) -> str:
        return DANGER[self.cls]


def _words(name: str) -> str:


    name = name[3:] if name.startswith("Qgs") else name
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.strip("_.")).replace("_", " ").lower()


def _callee(node: ast.Call) -> tuple[str, str]:

    func = node.func
    if isinstance(func, ast.Name):
        return "name", func.id
    if isinstance(func, ast.Attribute):
        return "attr", func.attr
    return "expr", ""


_SEQ_WRAPPERS = frozenset({"list", "tuple", "sorted", "reversed", "iter"})


def _library_root(expr: ast.AST, rebound: set | None) -> str:


    while True:
        if isinstance(expr, ast.Subscript):
            expr = expr.value
        elif (rebound is not None and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
              and expr.func.id in _SEQ_WRAPPERS and expr.func.id not in rebound
              and len(expr.args) == 1 and not expr.keywords and not isinstance(expr.args[0], ast.Starred)):
            expr = expr.args[0]
        else:
            break
    return _receiver_root(expr)


def _library_names(tree: ast.AST, libraries: frozenset, seeds: frozenset | set = frozenset(),
                   kept_names: object = ()) -> set:













    bound: set = set(seeds)
    rebound = None if kept_names is None else (stored_names(tree) | set(kept_names))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom):
                if str(node.module or "").split(".")[0] not in libraries:
                    continue
                bound.update(str(a.asname or a.name or "") for a in node.names)
                continue
            for alias in node.names:
                name = str(alias.name or "")
                if name.split(".")[0] in libraries:
                    bound.add(str(alias.asname or name.split(".")[0]))
    for _ in range(2):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Call, ast.Subscript)):
                source, targets = node.value, node.targets
            elif isinstance(node, ast.NamedExpr) and isinstance(node.value, (ast.Call, ast.Subscript)):
                source, targets = node.value, [node.target]
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                source, targets = node.iter, [node.target]
            else:
                continue
            if _library_root(source, rebound) not in bound:
                continue
            for target in _flatten(targets):
                if isinstance(target, ast.Name):
                    bound.add(target.id)
    bound.discard("")
    return bound - _also_other_things(tree, bound, libraries, rebound)


def _also_other_things(tree: ast.AST, bound: set, libraries: frozenset, rebound: set | None = None) -> set:




    spoiled: set = set()
    for _ in range(3):
        for target, value in _bindings(tree):
            names = [t.id for t in _flatten([target]) if isinstance(t, ast.Name)]
            if not any(name in bound and name not in spoiled for name in names):
                continue
            root = _library_root(value, rebound)
            if isinstance(value, ast.Constant) or (root in bound and root not in spoiled):
                continue
            spoiled.update(names)
    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            spoiled.add(node.arg)
        elif (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
              or (isinstance(node, ast.ExceptHandler) and node.name)):
            spoiled.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            spoiled.update(node.names)
        elif isinstance(node, ast.Delete):
            spoiled.update(t.id for t in _flatten(node.targets) if isinstance(t, ast.Name))
        elif isinstance(node, ast.Import):
            spoiled.update(str(a.asname or a.name or "").split(".")[0] for a in node.names
                           if str(a.name or "").split(".")[0] not in libraries)
        elif isinstance(node, ast.ImportFrom):
            if str(node.module or "").split(".")[0] not in libraries:
                spoiled.update(str(a.asname or a.name or "") for a in node.names)
    return spoiled & bound


def _literal_lookup(node: ast.Call) -> str:

    args = node.args
    if (not isinstance(node.func, ast.Name) or node.func.id != "getattr" or node.keywords
            or len(args) not in (2, 3) or any(isinstance(a, ast.Starred) for a in args)):
        return ""
    name = args[1]
    if isinstance(name, ast.Constant) and isinstance(name.value, str) and name.value.isidentifier():
        return name.value
    return ""


def _pyqgis_class(node: ast.AST, tree: ast.AST, stores: dict[str, int], kept: set[str]) -> bool:




    while isinstance(node, ast.Attribute):
        node = node.value
    if not (isinstance(node, ast.Name) and (node.id == "Qgis" or node.id.startswith("Qgs"))):
        return False
    return _clean_class_import(tree, node.id, ("qgis.core", "qgis.gui", "qgis._3d", "qgis.analysis"), stores, kept)


def _dir_inspections(tree: ast.AST, own_bound: set[str], kept: set[str]) -> set[int]:






    if (own_bound | kept) & {"dir", "getattr"}:
        return set()
    stores: dict[str, int] = {}
    for name in _bound_names(tree):
        stores[name] = stores.get(name, 0) + 1
    display = _INSPECTORS | {"print"}
    parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    out = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                and node.args and _pyqgis_class(node.args[0], tree, stores, kept)):
            continue
        loop = _loop_binding(node, tree)
        if not (isinstance(loop, ast.Call) and isinstance(loop.func, ast.Name) and loop.func.id == "dir"
                and len(loop.args) == 1 and not loop.keywords):
            continue
        parent = parents.get(id(node))
        if isinstance(parent, ast.Attribute) and parent.attr in ("__doc__", "__name__"):
            if not isinstance(parents.get(id(parent)), ast.Call) or parents[id(parent)].func is not parent:
                out.add(id(node.func))
            continue
        cur: ast.AST = node
        while parent is not None:
            if isinstance(parent, (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.FormattedValue, ast.JoinedStr)):  # noqa: SIM114
                cur, parent = parent, parents.get(id(parent))
            elif isinstance(parent, (ast.ListComp, ast.SetComp, ast.GeneratorExp)) and parent.elt is cur:  # noqa: SIM114
                cur, parent = parent, parents.get(id(parent))
            elif isinstance(parent, ast.DictComp) and (parent.key is cur or parent.value is cur):
                cur, parent = parent, parents.get(id(parent))
            else:
                break
        if (isinstance(parent, ast.Call) and parent.func is not cur and isinstance(parent.func, ast.Name)
                and parent.func.id in display and parent.func.id not in (own_bound | kept)
                and any(arg is cur for arg in parent.args)):
            out.add(id(node.func))
    return out


def _loop_lookup(node: ast.Call, tree: ast.AST) -> tuple[str, ...]:




    loop = _loop_binding(node, tree)
    return _literal_strings(loop) if loop is not None else ()


def _loop_binding(node: ast.Call, tree: ast.AST) -> ast.expr | None:






    args = node.args
    if (not isinstance(node.func, ast.Name) or node.func.id != "getattr" or node.keywords
            or len(args) not in (2, 3) or any(isinstance(a, ast.Starred) for a in args)
            or not isinstance(args[1], ast.Name)):
        return None
    key = args[1].id


    for comp in ast.walk(tree):
        if (isinstance(comp, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp))
                and any(inner is node for inner in ast.walk(comp))):
            mine = [g.iter for g in comp.generators if isinstance(g.target, ast.Name) and g.target.id == key]
            first = next((i for i, g in enumerate(comp.generators)
                          if isinstance(g.target, ast.Name) and g.target.id == key), 0)

            if any(node is inner for g in comp.generators[:first] for part in (g.iter, *g.ifs)
                   for inner in ast.walk(part)):
                continue
            inner_stores = sum(1 for each in ast.walk(comp) if isinstance(each, ast.Name) and each.id == key
                               and isinstance(each.ctx, (ast.Store, ast.Del)))
            if len(mine) == 1 and inner_stores == 1:
                return mine[0]
    loops = [each for each in ast.walk(tree)
             if isinstance(each, (ast.For, ast.comprehension)) and isinstance(each.target, ast.Name)
             and each.target.id == key]
    stores = sum(1 for each in ast.walk(tree)
                 if isinstance(each, ast.Name) and each.id == key and isinstance(each.ctx, (ast.Store, ast.Del)))
    others = {a.arg for a in ast.walk(tree) if isinstance(a, ast.arg)}
    others |= {d.name for d in ast.walk(tree) if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    others |= {h.name for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) and h.name}
    for each in ast.walk(tree):
        if isinstance(each, (ast.Import, ast.ImportFrom)):
            others.update(str(a.asname or a.name or "").split(".")[0] for a in each.names)
        elif isinstance(each, (ast.Global, ast.Nonlocal)):
            others.update(each.names)
    if len(loops) != 1 or stores != 1 or key in others:
        return None


    loop = loops[0]
    if not isinstance(loop, ast.For) or not any(node is inner for part in loop.body for inner in ast.walk(part)):
        return None
    return loop.iter


def _literal_strings(node: ast.AST) -> tuple[str, ...]:

    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return ()
    names = []
    for element in node.elts:
        if not (isinstance(element, ast.Constant) and isinstance(element.value, str)
                and element.value.isidentifier()):
            return ()
        names.append(element.value)
    return tuple(names)


def _may_be_path(node: ast.AST, names: set) -> bool:


    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name):
            return func.id in _PATH_CLASSES
        if isinstance(func, ast.Attribute):
            if func.attr in _PATH_CLASSES:
                return True
            return func.attr not in _PATH_TEXT_CALLS and _may_be_path(func.value, names)
        return False
    if isinstance(node, ast.Attribute):
        return node.attr not in _PATH_TEXT_ATTRS and _may_be_path(node.value, names)
    if isinstance(node, ast.Subscript):
        return _may_be_path(node.value, names)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _may_be_path(node.left, names) or _may_be_path(node.right, names)
    return False


def _imported_names(tree: ast.AST, modules: frozenset) -> set:

    out: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(str(a.asname or a.name or "").split(".")[0] for a in node.names
                       if str(a.name or "").split(".")[0] in modules)
        elif isinstance(node, ast.ImportFrom) and not node.level and str(node.module or "").split(".")[0] in modules:
            out.update(str(a.asname or a.name or "") for a in node.names)
    return out


def _module_name(node: ast.AST | None) -> str:

    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _path_names(tree: ast.AST) -> set:

    names: set = set()
    for _ in range(3):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                sources, targets = [node.value], node.targets
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                sources, targets = [node.iter], [node.target]
            elif isinstance(node, ast.NamedExpr):
                sources, targets = [node.value], [node.target]
            else:
                continue
            if any(_may_be_path(source, names) for source in sources):
                names.update(t.id for t in _flatten(targets) if isinstance(t, ast.Name))
    return names


def _receiver_root(node: ast.AST) -> str:
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""





DANGEROUS_EXPRESSION_FUNCTIONS = frozenset({
    "env",
    "file_exists",
    "file_size",
    "file_name",
    "file_path",
    "file_suffix",
    "is_file",
    "is_directory",
    "exif",
    "exif_geotag",
    "sensor_data",
    "sqlite_fetch_and_increment",
    "eval",
    "eval_template",
    "from_base64",
    "base64_decode",
    "load_layer",
})

_DANGEROUS_EXPR_FN_RE = re.compile(
    r"(?is)(?<![\w.])[\"`\[]?("
    + "|".join(sorted(DANGEROUS_EXPRESSION_FUNCTIONS))
    + r")[\"`\]]?(?:\s|/\*(?:[^*]|\*(?!/)){0,2000}\*/|--[^\n]{0,2000}\n)*\("
)

_EXPRESSION_CALLS = frozenset({
    "QgsExpression",
    "checkExpression",
    "setExpression",
    "replaceExpressionText",
    "setFilterExpression",
    "addOrderBy",
    "setOrderBy",
    "OrderByClause",
    "OrderBy",
    "selectByExpression",
    "addExpressionField",
    "setDisplayExpression",
    "setMapTipTemplate",
    "setText",
    "QgsDefaultValue",
    "fromExpression",
    "setExpressionString",
    "getValues",
    "getFeatures",
    "aggregate",
    "calculate",
    "setFilter",
    "QgsVectorLayer",
    "setQuery",
    "run",
    "runAndLoadResults",
})


def dangerous_expression_functions(text: object) -> tuple[str, ...]:

    if not isinstance(text, str):
        return ()
    candidates = [text]
    if "%" in text or "+" in text:
        decoded = unquote_plus(text) if "+" in text else unquote(text)
        if decoded != text:
            candidates.append(decoded)
    found: set[str] = set()
    for candidate in candidates:
        if "(" not in candidate:
            continue
        found.update(match.group(1).lower() for match in _DANGEROUS_EXPR_FN_RE.finditer(candidate))
    return tuple(sorted(found))


def _expression_aliases(tree: ast.AST) -> set[str]:

    aliases = {"QgsExpression"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and str(node.module or "").startswith("qgis"):
            for alias in node.names:
                if alias.name == "QgsExpression" and alias.asname:
                    aliases.add(alias.asname)
    for _ in range(3):
        for target, value in _bindings(tree):
            if (isinstance(value, ast.Name) and value.id in aliases) or (
                isinstance(value, ast.Attribute) and value.attr in aliases
            ):
                aliases.update(t.id for t in _flatten([target]) if isinstance(t, ast.Name))
    return aliases


def _expr_texts(node: ast.AST | None, bindings: dict[str, list], seen: set[str] | None = None,
                depth: int = 0) -> list[str]:

    if node is None or depth > 6:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _expr_texts(node.left, bindings, seen, depth + 1)
        right = _expr_texts(node.right, bindings, seen, depth + 1)
        if left and right:
            return [a + b for a in left[:4] for b in right[:4]]
        return left + right
    if isinstance(node, ast.JoinedStr):
        parts = []
        for item in node.values:
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                parts.append(item.value)
            elif isinstance(item, ast.FormattedValue):
                inner = _expr_texts(item.value, bindings, seen, depth + 1)
                parts.append(inner[0] if len(inner) == 1 else " ")
            else:
                parts.append(" ")
        joined = "".join(parts)
        return [joined] if joined else []
    if isinstance(node, ast.Name):
        visited = seen or set()
        if node.id in visited:
            return []
        next_seen = visited | {node.id}
        out: list[str] = []
        for val in bindings.get(node.id, ()):
            out.extend(_expr_texts(val, bindings, next_seen, depth + 1))
        return out
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out = []
        for elt in node.elts:
            out.extend(_expr_texts(elt, bindings, seen, depth + 1))
        return out
    if isinstance(node, ast.Dict):
        out = []
        for k, v in zip(node.keys, node.values):
            if k is not None:
                out.extend(_expr_texts(k, bindings, seen, depth + 1))
            out.extend(_expr_texts(v, bindings, seen, depth + 1))
        return out
    if isinstance(node, ast.Call):
        out = []
        for arg in node.args:
            out.extend(_expr_texts(arg, bindings, seen, depth + 1))
        for kw in node.keywords:
            out.extend(_expr_texts(kw.value, bindings, seen, depth + 1))
        return out
    return []


def _dangerous_expression_call(node: ast.Call, callee: str, expr_aliases: set[str],
                               bindings: dict[str, list]) -> tuple[str, ...]:

    if callee == "functionIndex":
        found: set[str] = set()
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            for text in _expr_texts(arg, bindings):
                low = text.strip().lower()
                if low in DANGEROUS_EXPRESSION_FUNCTIONS:
                    found.add(low)
        return tuple(sorted(found))
    if callee not in _EXPRESSION_CALLS and callee not in expr_aliases:
        return ()
    found = set()
    for arg in list(node.args) + [kw.value for kw in node.keywords]:
        for text in _expr_texts(arg, bindings):
            found.update(dangerous_expression_functions(text))
    return tuple(sorted(found))


def _string_constants(tree: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]




_REMOTE_LITERAL_RE = re.compile(
    r"(?i)(?:https?|ftps?)://|/vsi(?:curl|s3|gs|az|adls|oss|swift|hdfs|webhdfs)(?:_streaming)?[/?]"


    r"|^\s*(?:file:)?[\\/]{2}[\w.$@-]+(?:[\\/]|$)")



_TEST_METHODS = frozenset({"startswith", "endswith", "find", "rfind", "count", "index", "rindex"})


def _tested_literals(tree: ast.AST) -> set[int]:



    def constants(node: ast.AST) -> list[ast.AST]:
        if isinstance(node, ast.Constant):
            return [node]
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return [e for e in node.elts if isinstance(e, ast.Constant)]
        return []

    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and all(isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq))
                                                 for op in node.ops):
            for operand in (node.left, *node.comparators):
                out.update(id(c) for c in constants(operand))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in _TEST_METHODS and node.args):
            out.update(id(c) for c in constants(node.args[0]))
    return out


def remote_literals(code: object) -> list[str]:



    try:
        tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    found: list[str] = []
    tested = _tested_literals(tree)
    for node in ast.walk(tree):
        value = node.value if isinstance(node, ast.Constant) else None
        if id(node) in tested:
            continue
        if isinstance(value, bytes):
            value = value.decode("latin-1")
        if isinstance(value, str) and _REMOTE_LITERAL_RE.search(value) and value not in found:
            found.append(value)
    return found


def _open_writes(node: ast.Call) -> bool:

    if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
        return True
    mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
    if mode is None:
        return False
    if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)):
        return True
    return any(flag in mode.value for flag in "wax+")


def _zip_reads(node: ast.Call, kind: str) -> bool:

    if _callee(node)[1] != "ZipFile" or _open_writes(node):
        return False
    return kind == "name" or (isinstance(node.func.value, ast.Name) and node.func.value.id == "zipfile")


def _rebound_names(tree: ast.AST) -> set[str]:


    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(str(a.asname or a.name or "").split(".")[0] for a in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
    for node in ast.walk(tree):

        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
            lambdas = [t.id for t in node.targets if isinstance(t, ast.Name)]
            for name in lambdas:
                stores = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name
                             and isinstance(n.ctx, (ast.Store, ast.Del)))
                if stores == 1:
                    names.discard(name)
    return names


def _local_functions(tree: ast.AST) -> set[str]:





    names: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            names[node.name] = names.get(node.name, 0) + 1
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = names.get(target.id, 0) + 1
    rebound = _rebound_names(tree)
    return {name for name, count in names.items() if count == 1 and name not in rebound}


def _local_classes_methods(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            names.update(item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return names


def _local_instances(tree: ast.AST, classes: set[str]) -> set[str]:


    names = {"self", "cls"} | set(classes)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id in classes):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names






_REACH_ALL = frozenset({"activeLayer", "selectedLayers", "mapLayers", "findLayers", "checkedLayers", "children",
                        "layers", "visibleLayers", "layerTreeLayers", "orderedLayers"})

_LOOKUPS = frozenset({"mapLayer", "mapLayersByName", "mapLayersByShortName", "layer", "findLayer",
                      "layerById"})


_COPIES = frozenset({"getFeatures", "getFeature", "selectedFeatures", "getSelectedFeatures", "fields",
                     "extent", "crs", "sourceCrs", "clone", "geometry", "attributes", "attribute",
                     "uniqueValues", "featureCount", "name", "source", "boundingBox", "minimumValue",
                     "maximumValue", "aggregate", "dataComment", "publicSource"})


_VIEW_ATTRS = frozenset({"triggerRepaint", "setItemVisibilityChecked", "setItemVisibilityCheckedRecursive",
                         "setItemVisibilityCheckedParentRecursive", "setExpanded", "setActiveLayer",
                         "refreshLayerSymbology", "setExtent", "zoomToFeatureIds", "zoomToSelected",
                         "setCenter", "zoomScale", "refresh", "refreshAllLayers", "setLayers", "selectByIds",
                         "selectByExpression", "selectByRect", "removeSelection", "select", "deselect",
                         "invertSelection", "selectAll", "setDestinationCrs", "zoomToFullExtent", "flashFeatureIds",
                         "flashGeometries", "setMapTool", "setRotation", "setMagnificationFactor"})

_USER_DROPS = frozenset({"removeMapLayer", "removeMapLayers", "removeChildNode", "removeChildren",
                         "removeAllChildren", "takeChild"})



_MANAGER_RESETS = frozenset({"clear"})
_TAKES_AWAY = ("remove", "delete", "take", "clear", "truncate", "drop", "discard", "destroy")


_TAKES_NOTHING = frozenset({
    "clearWidgets", "deleteAllCategories", "deleteAllClasses", "deleteCategory", "deleteClass", "deleteSymbolLayer",
    "destroyEditCommand", "dropZValue", "removeCustomProperty", "removeMapLayer", "removeMapLayers",
    "removeSelection", "takeLabelingResults", "takeSymbolLayer"})
_TREE_INSERTS = frozenset({"insertChildNode", "insertChildNodes", "addChildNode"})
_TREE_READS = frozenset({"findGroup", "findLayer", "addGroup", "insertGroup", "parent"})
_TREE_LISTS = frozenset({"children", "findGroups", "findLayers"})
_TREE_REMOVALS = frozenset({"removeChildNode", "removeChildren", "removeAllChildren",
                            "removeChildrenGroupWithoutLayers", "takeChild", "clear"})
_TREE_HOLDERS = (ast.List, ast.Tuple, ast.Dict, ast.DictComp)
_PROJECT_ROOTS = frozenset({"project", "QgsProject", "iface", "canvas", "QgsStyle"})
_STYLE_ROOTS = frozenset({"QgsStyle"})
_SNIPPET_NAMES = frozenset({"iface", "project", "canvas", "processing", "tools", "edit", "exports", "qgis",
                            "layer", "layers", "read_text", "validate_path", "print", "math", "json",
                            "statistics", "np", "NULL", "result", "show_files"})


def _tree_moves(tree: ast.AST) -> set:





    bound: dict = {}
    bindings: dict = {}
    stores: dict = {}
    entries: dict = {}
    written: dict = {}
    escaped: set = set()

    def bind(name: str, values: list) -> None:
        bindings[name] = bindings.get(name, 0) + 1
        bound.setdefault(name, []).extend(values)

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            stores[node.id] = stores.get(node.id, 0) + 1
        elif isinstance(node, ast.arg):
            stores[node.arg] = stores.get(node.arg, 0) + 1
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name):
            written[node.value.id] = written.get(node.value.id, 0) + 1
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                bind(target.id, [node.value])
            elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                entries.setdefault(target.value.id, []).append(node.value)
        elif isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            bind(node.target.id, [node.iter])
        elif isinstance(node, ast.For) and isinstance(node.target, ast.Tuple):
            rows = node.iter.elts if isinstance(node.iter, (ast.List, ast.Tuple)) else []
            whole = bool(rows) and all(isinstance(row, ast.Tuple) and len(row.elts) == len(node.target.elts)
                                       for row in rows)
            for index, name in enumerate(node.target.elts):
                if isinstance(name, ast.Name) and whole:
                    bind(name.id, [row.elts[index] for row in rows])
        elif isinstance(node, ast.Call):
            handed = node.args + [keyword.value for keyword in node.keywords]
            escaped.update(arg.id for arg in handed if isinstance(arg, ast.Name))
            if (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                    and node.func.attr not in ("items", "keys", "values", "get")):
                escaped.add(node.func.value.id)

    def is_project(expr: ast.AST, depth: int = 0) -> bool:
        if isinstance(expr, ast.Name):
            if expr.id == "project" and expr.id not in stores:
                return True
            values = bound.get(expr.id, ())
            return (bool(values) and depth < 8 and bindings.get(expr.id) == stores.get(expr.id)
                    and all(is_project(value, depth + 1) for value in values))
        return (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "instance"
                and isinstance(expr.func.value, ast.Name) and expr.func.value.id == "QgsProject")

    def in_tree(expr: ast.AST, depth: int = 0) -> bool:
        if depth > 8:
            return False
        if isinstance(expr, ast.Name):
            values = bound.get(expr.id, [])
            if any(isinstance(value, _TREE_HOLDERS) for value in values) and (
                    expr.id in escaped or written.get(expr.id, 0) != len(entries.get(expr.id, ()))):
                return False
            return (bool(values) and bindings.get(expr.id) == stores.get(expr.id)
                    and all(in_tree(value, depth + 1) for value in values + entries.get(expr.id, [])))
        if isinstance(expr, ast.BoolOp):
            return all(in_tree(value, depth + 1) for value in expr.values)
        if isinstance(expr, ast.IfExp):
            return in_tree(expr.body, depth + 1) and in_tree(expr.orelse, depth + 1)
        if isinstance(expr, (ast.List, ast.Tuple)):
            return all(in_tree(item, depth + 1) for item in expr.elts)
        if isinstance(expr, ast.Dict):
            return all(in_tree(value, depth + 1) for value in expr.values)
        if isinstance(expr, ast.DictComp):
            return in_tree(expr.value, depth + 1)
        if isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name):
            return in_tree(expr.value, depth + 1)
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            if expr.func.attr == "layerTreeRoot":
                return is_project(expr.func.value)
            if expr.func.attr in _TREE_READS or expr.func.attr in _TREE_LISTS:
                return in_tree(expr.func.value, depth + 1)
        return False

    def clone_of(expr: ast.AST) -> str:
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "clone"
                and isinstance(expr.func.value, ast.Name)):
            return expr.func.value.id
        return ""

    moved: set = set()
    for block in ast.walk(tree):
        for field_name in ("body", "orelse", "finalbody"):
            statements = getattr(block, field_name, None)
            if not isinstance(statements, list):
                continue
            clones: dict = {}
            landed: set = set()
            for statement in statements:
                source = ""
                if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
                    source = clone_of(statement.value)
                for node in ast.walk(statement):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                        landed.discard(node.id)
                        clones = {k: v for k, v in clones.items() if node.id not in (k, v)}
                if source and isinstance(statement.targets[0], ast.Name):
                    clones[statement.targets[0].id] = source
                call = statement.value if isinstance(statement, ast.Expr) else None
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.args):
                    continue
                if call.func.attr in _TREE_INSERTS and in_tree(call.func.value):
                    last = call.args[-1]
                    for item in last.elts if isinstance(last, (ast.List, ast.Tuple)) else [last]:
                        landed.add(clones.get(item.id, "") if isinstance(item, ast.Name) else clone_of(item))
                elif (call.func.attr == "removeChildNode" and isinstance(call.args[0], ast.Name)
                      and call.args[0].id in landed - {""}):
                    landed.discard(call.args[0].id)
                    moved.add(id(call.func.value))
    removals = [node.func.value for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute) and node.func.attr in _TREE_REMOVALS]
    return moved if all(id(receiver) in moved for receiver in removals) else set()


class _Owner:


    def __init__(self, tree: ast.AST, user_layer: Callable[[str], bool] | None, safe: set,
                 p_modules: frozenset, own_names: frozenset = frozenset()) -> None:
        self.user_layer = user_layer or (lambda _text: False)
        self.p_modules = p_modules
        stored = stored_names(tree)
        loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}



        self.tainted = {name for name in loaded - stored
                        if name not in safe and name not in own_names and name[:1] != "Q"}
        self.tainted.add("active")
        self.tainted |= {a.arg for a in ast.walk(tree) if isinstance(a, ast.arg)} - {"self", "cls"}
        self.external = set(self.tainted)
        self.named: set[str] = set()
        self.unresolved = False
        self.containers = set(_PROJECT_ROOTS)
        self.styles = set(_STYLE_ROOTS)

        self.values: dict[str, list] = {}
        for target, value in _bindings(tree):
            if isinstance(target, ast.Name):
                self.values.setdefault(target.id, []).append(value)
            else:
                for name in _flatten([target]):
                    if isinstance(name, ast.Name):
                        self.values.setdefault(name.id, []).append(None)
        for _ in range(3):
            for target, value in _bindings(tree):
                names = [t.id for t in _flatten([target]) if isinstance(t, ast.Name)]
                if self.is_user(value):
                    self.tainted.update(names)
                elif self.reaches_container(value) and not self.fresh(value):
                    self.containers.update(names)
                if self.reaches_style(value) and not self.fresh(value):
                    self.styles.update(names)

    def _reaches_roots(self, node: ast.AST | None, roots: set) -> bool:

        if node is None or self.fresh(node):
            return False
        if isinstance(node, ast.Name):
            return node.id in roots
        if isinstance(node, (ast.Attribute, ast.Subscript, ast.Starred)):
            return self._reaches_roots(node.value, roots)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self._reaches_roots(e, roots) for e in node.elts)
        if isinstance(node, ast.Dict):
            return any(self._reaches_roots(v, roots) for v in node.values)
        if isinstance(node, ast.IfExp):
            return self._reaches_roots(node.body, roots) or self._reaches_roots(node.orelse, roots)
        if isinstance(node, ast.BoolOp):
            return any(self._reaches_roots(v, roots) for v in node.values)
        if isinstance(node, ast.Call):
            if self._reaches_roots(node.func, roots):
                return True
            return (any(self._reaches_roots(a, roots) for a in node.args)
                    or any(self._reaches_roots(k.value, roots) for k in node.keywords))
        return False

    def reaches_container(self, node: ast.AST | None) -> bool:
        return self._reaches_roots(node, self.containers)

    def reaches_style(self, node: ast.AST | None) -> bool:
        return self._reaches_roots(node, self.styles)

    def fresh(self, node: ast.AST) -> bool:

        while isinstance(node, ast.Subscript):
            node = node.value
        if not isinstance(node, ast.Call):
            return False
        kind, callee = _callee(node)
        if kind == "name" and callee.startswith("Qgs") and callee != "QgsProject":
            return True
        return kind == "attr" and _receiver_root(node.func) in self.p_modules

    def is_user(self, node: ast.AST | None) -> bool:

        if node is None:
            return False
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self.is_user(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            return any(self.is_user(v) for v in node.values)
        if isinstance(node, ast.Starred):
            return self.is_user(node.value)
        if isinstance(node, ast.Constant):
            hit = isinstance(node.value, str) and bool(node.value) and bool(self.user_layer(node.value))
            if hit:
                self.named.add(node.value)
            return hit
        if isinstance(node, ast.Name):
            if node.id in self.external:
                self.unresolved = True
            return node.id in self.tainted
        if isinstance(node, (ast.Subscript, ast.Attribute)):
            return self.is_user(node.value)
        if isinstance(node, ast.IfExp):
            return self.is_user(node.body) or self.is_user(node.orelse)
        if isinstance(node, ast.BoolOp):
            return any(self.is_user(v) for v in node.values)
        if isinstance(node, (ast.JoinedStr, ast.BinOp)):
            return False
        if isinstance(node, ast.Call):
            kind, callee = _callee(node)
            if callee in _COPIES or self.fresh(node):
                return False
            if callee in _REACH_ALL:
                self.unresolved = True
                return True
            if callee in _LOOKUPS and node.args:
                return any(self._looked_up(a, set()) for a in node.args)
            if kind == "attr":
                return self.is_user(node.func.value)
            if callee in ("next", "list", "tuple", "sorted", "reversed", "iter"):
                return any(self.is_user(a) for a in node.args)
        return False

    def _looked_up(self, node: ast.AST | None, seen: set) -> bool:


        if isinstance(node, (ast.JoinedStr, ast.BinOp)) or node is None:
            self.unresolved = True
            return True
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self._looked_up(e, seen) for e in node.elts)
        if isinstance(node, ast.Name) and node.id not in self.tainted:
            values = self.values.get(node.id)
            if not values or node.id in seen:
                self.unresolved = True
                return True
            seen.add(node.id)
            return any(self._looked_up(v, seen) for v in values)
        if isinstance(node, (ast.Call, ast.Subscript, ast.Attribute)) and self._built_text(node):
            self.unresolved = True
            return True
        return self.is_user(node)

    @staticmethod
    def _built_text(node: ast.AST) -> bool:


        while True:
            if isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Attribute):
                    return True
                node = node.func.value
            elif isinstance(node, (ast.Subscript, ast.Attribute)):
                node = node.value
            else:
                return isinstance(node, ast.Constant)

    def call_reaches(self, node: ast.Call) -> bool:


        if self.fresh(node):
            return False
        if isinstance(node.func, ast.Attribute):
            if self.is_user(node.func.value):
                return True
            if not self.reaches_container(node.func.value):
                return False
        return any(self.is_user(a) for a in node.args) or any(self.is_user(k.value) for k in node.keywords)


def _name_restores(tree: ast.AST, kept_names: object) -> set:











    if kept_names is None:
        return set()
    stores: dict = {}
    for name in _bound_names(tree):
        stores[name] = stores.get(name, 0) + 1
    kept = set(kept_names)
    if "QgsProject" in stores or "QgsProject" in kept:
        return set()
    binds = {each.targets[0].id: each for each in getattr(tree, "body", ())
             if isinstance(each, ast.Assign) and len(each.targets) == 1 and isinstance(each.targets[0], ast.Name)}

    def once(name: str, at: tuple) -> ast.AST | None:
        bind = binds.get(name)
        if bind is None or stores.get(name) != 1 or (bind.end_lineno, bind.end_col_offset) > at:
            return None
        return bind.value

    def is_open_project(expr: ast.AST, at: tuple) -> bool:
        if isinstance(expr, ast.Name):
            if expr.id == "project" and expr.id not in stores and expr.id not in kept:
                return True
            value = once(expr.id, at)
            return value is not None and not isinstance(value, ast.Name) and is_open_project(value, at)
        return (isinstance(expr, ast.Call) and not expr.args and isinstance(expr.func, ast.Attribute)
                and expr.func.attr == "instance" and isinstance(expr.func.value, ast.Name)
                and expr.func.value.id == "QgsProject")

    restores = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setFileName"):
            continue
        at = (node.lineno, node.col_offset)
        built = once(node.func.value.id, at) if isinstance(node.func.value, ast.Name) else None
        if isinstance(built, ast.Call) and isinstance(built.func, ast.Name) and built.func.id == "QgsProject":
            restores.add(id(node.func.value))
            continue
        if not (len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Name)
                and is_open_project(node.func.value, at)):
            continue
        value = once(node.args[0].id, at)
        if (isinstance(value, ast.Call) and not value.args and isinstance(value.func, ast.Attribute)
                and value.func.attr == "fileName" and is_open_project(value.func.value, at)):
            restores.add(id(node.func.value))
    return restores


def _clean_class_import(tree: ast.AST, name: str, allowed_modules: tuple[str, ...],
                        stores: dict[str, int], kept: set[str]) -> bool:


    if name in kept:
        return False
    count = stores.get(name, 0)
    if count == 0:
        return True
    if count != 1:
        return False
    return any(
        isinstance(node, ast.ImportFrom) and not node.level and node.module in allowed_modules
        and any(a.name == name and a.asname is None for a in node.names)
        for node in ast.walk(tree)
    )


_SYNC_RENDER_CTORS = ("QgsMapRendererParallelJob", "QgsMapRendererSequentialJob")
_QT_CORE_MODULES = ("qgis.PyQt.QtCore", "PyQt5.QtCore", "PyQt6.QtCore")


def _sync_render_jobs(tree: ast.AST, kept_names: object) -> tuple[set[int], set[int]]:






    if kept_names is None:
        return set(), set()
    stores: dict[str, int] = {}
    for name in _bound_names(tree):
        stores[name] = stores.get(name, 0) + 1
    kept = set(kept_names)
    clean_ctors = {c for c in _SYNC_RENDER_CTORS if _clean_class_import(tree, c, ("qgis.core",), stores, kept)}
    if not clean_ctors:
        return set(), set()

    def _job_call(stmt: ast.stmt, method_name: str, jobs: set[str]) -> tuple[str, ast.Call] | None:
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
            return None
        call = stmt.value
        if (isinstance(call.func, ast.Attribute) and call.func.attr == method_name
                and isinstance(call.func.value, ast.Name) and call.func.value.id in jobs
                and not call.args and not call.keywords):
            return call.func.value.id, call
        return None

    starts: set[int] = set()
    waits: set[int] = set()

    def _scan(stmts: list[ast.stmt], visible: set[str]) -> None:
        local = set(visible)
        for i, stmt in enumerate(stmts):
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                    and stores.get(stmt.targets[0].id) == 1 and stmt.targets[0].id not in kept
                    and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name)
                    and stmt.value.func.id in clean_ctors):
                local.add(stmt.targets[0].id)
                continue
            hit = _job_call(stmt, "start", local)
            if hit is not None and i + 1 < len(stmts):
                wait_hit = _job_call(stmts[i + 1], "waitForFinished", local)
                if wait_hit is not None and wait_hit[0] == hit[0]:
                    starts.add(id(hit[1].func.value))
                    waits.add(id(wait_hit[1].func.value))
                    continue
            if isinstance(stmt, ast.Try) and len(stmt.body) == 1 and stmt.finalbody:
                try_hit = _job_call(stmt.body[0], "start", local)
                fin_hit = _job_call(stmt.finalbody[0], "waitForFinished", local)
                if try_hit is not None and fin_hit is not None and try_hit[0] == fin_hit[0]:
                    starts.add(id(try_hit[1].func.value))
                    waits.add(id(fin_hit[1].func.value))
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):

                _scan(stmt.body, set())
                continue
            for field_name in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field_name, None)
                if isinstance(sub, list):
                    _scan(sub, local)
            if isinstance(stmt, ast.Try):
                for handler in stmt.handlers:
                    _scan(handler.body, local)

    if isinstance(tree, ast.Module):
        _scan(tree.body, set())
    return starts, waits


def _walk_same_scope(node: ast.AST):

    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield from _walk_same_scope(child)


def _memory_buffer_saves(tree: ast.AST, kept_names: object) -> set[int]:



    if kept_names is None:
        return set()
    stores: dict[str, int] = {}
    for name in _bound_names(tree):
        stores[name] = stores.get(name, 0) + 1
    kept = set(kept_names)
    if not _clean_class_import(tree, "QBuffer", _QT_CORE_MODULES, stores, kept):
        return set()

    saves: set[int] = set()

    def _scan(stmts: list[ast.stmt], visible: set[str]) -> None:
        local = set(visible)
        for stmt in stmts:
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                    and stores.get(stmt.targets[0].id) == 1 and stmt.targets[0].id not in kept
                    and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name)
                    and stmt.value.func.id == "QBuffer"):
                local.add(stmt.targets[0].id)
                continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _scan(stmt.body, set())
                continue
            if local:
                for node in _walk_same_scope(stmt):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "save" and 1 <= len(node.args) <= 3
                            and not any(isinstance(a, ast.Starred) for a in node.args)
                            and isinstance(node.args[0], ast.Name) and node.args[0].id in local
                            and all(k.arg in ("format", "quality") for k in node.keywords)):
                        saves.add(id(node))
            for field_name in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field_name, None)
                if isinstance(sub, list):
                    _scan(sub, local)
            if isinstance(stmt, ast.Try):
                for handler in stmt.handlers:
                    _scan(handler.body, local)

    if isinstance(tree, ast.Module):
        _scan(tree.body, set())
    return saves


def _bound_names(tree: ast.AST) -> list:


    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.append(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.extend(str(a.asname or a.name or "").split(".")[0] for a in node.names)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.append(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.extend(node.names)
        elif type(node).__name__ in ("MatchAs", "MatchStar") and getattr(node, "name", None):
            names.append(node.name)
        elif type(node).__name__ == "MatchMapping" and getattr(node, "rest", None):
            names.append(node.rest)
    return names


def stored_names(tree: ast.AST) -> set:
    return set(_bound_names(tree))


def _bindings(tree: ast.AST) -> list:

    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            out.extend((t, node.value) for t in node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
            out.append((node.target, node.value))
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            out.append((node.target, node.iter))
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            out.append((node.optional_vars, node.context_expr))
    return out


def verdict(tree: ast.AST, tool_class: Callable[[str], str | None] | None = None,
            commit_class: Callable[[list, bool], str | tuple] | None = None,
            libraries: frozenset | set | tuple = (),
            user_layer: Callable[[str], bool] | None = None,
            own_names: frozenset | set = frozenset(),
            kept_libraries: frozenset | set = frozenset(),
            kept_names: object = ()) -> Verdict:




















    level = R
    found: list[tuple[str, str]] = []
    unknown: list[str] = []
    doors = False
    t = tables()
    locals_ = _local_functions(tree)
    os_aliases = {str(a.asname) for n in ast.walk(tree) if isinstance(n, ast.Import)
                  for a in n.names if a.name == "os" and a.asname}


    local_methods = _local_classes_methods(tree)
    local_classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)} & locals_
    instances = _local_instances(tree, local_classes)
    own_bound = stored_names(tree)
    path_names = _path_names(tree)
    modules = frozenset(t.get("library_modules") or ()) | frozenset(libraries)
    libraries = _library_names(tree, modules, {name for name in kept_libraries if name not in own_bound}, kept_names)


    re_names = _library_names(
        tree, frozenset({"re"}), {name for name in kept_libraries if name == "re" and name not in own_bound}, kept_names
    )


    imported = _imported_names(tree, modules) & libraries
    gdal_info_options = _GDAL_INFO_OPTIONS & {w.lower() for text in _string_constants(tree) for w in text.split()}
    import builtins as _builtins

    safe = (set(dir(_builtins)) | _SNIPPET_NAMES | set(t["r_names"]) | set(t["p_names"]) | set(t["fp_names"])
            | stored_names(tree))
    owner = _Owner(tree, user_layer, safe, frozenset(t["p_modules"]), frozenset(own_names or ()))
    user = False
    drops = False
    removes = False
    tree_moves = _tree_moves(tree)
    name_restores = _name_restores(tree, kept_names)
    sync_starts, sync_waits = _sync_render_jobs(tree, kept_names)
    memory_saves = _memory_buffer_saves(tree, kept_names)
    expr_aliases = _expression_aliases(tree)
    commits = False


    deletes = False

    def reach(cls: str, reason: str) -> None:
        nonlocal level
        if RANK[cls] > RANK[level]:
            level = cls
        if cls != R and (cls, reason) not in found:
            found.append((cls, reason))

    def method(root: str, name: str, handed_on: bool, on_user: bool = False, recv: ast.AST | None = None,
               moves: bool = False, navigated: bool = False, call_id: int = 0) -> None:




        nonlocal commits, deletes, doors, user, drops, removes
        if on_user and not handed_on and name not in t["r_attrs"] and name not in _VIEW_ATTRS:
            user = True
            drops = drops or (name in _USER_DROPS and id(recv) not in tree_moves)
        elif handed_on and name in _USER_DROPS:


            user = drops = True
            owner.unresolved = True
        if name in _MANAGER_RESETS and (root in owner.containers or owner.reaches_container(recv)):



            reach(P, "empties one of the project's lists (its layouts, layers, map themes or bookmarks)")
            user = drops = removes = True
        elif name == "load" and owner.reaches_style(recv):

            reach(P, "replaces the QGIS style library")
            user = True
        elif root == "QgsApplication" and name in _APP_PATH_READS and not handed_on:  # noqa: SIM114
            pass
        elif name == "start" and not handed_on and id(recv) in sync_starts:  # noqa: SIM114
            pass
        elif name == "waitForFinished" and not handed_on and id(recv) in sync_waits:
            pass
        elif root == "tools":
            cls = tool_class(name) if tool_class is not None else None
            if cls is None:
                unknown.append(f"tools.{name}")
            else:
                reach(cls, "runs another agent tool")
        elif root in t["unprovable"] or (name in t["deferred_attrs"] and not (
                name == "start" and root in re_names and not isinstance(recv, ast.Subscript))):
            if not handed_on:
                unknown.append(f"{root + '.' if root else ''}{name}")
                doors = True
        elif (name in _OS_WRITES and isinstance(recv, ast.Name) and (recv.id == "os" or recv.id in os_aliases)):




            reach(FP if name == "remove" else FW, "deletes a file" if name == "remove" else "moves a file")
            removes = True
        elif name == "replace" and (moves or (recv is not None and _may_be_path(recv, path_names))):
            reach(FW, "moves a file")
            removes = True
        elif (root in libraries and name not in t["d_attrs"] and name not in t["fw_attrs"]
              and (name in _LIBRARY_OWN or not (
                  (name[:1].islower() and name != name.lower()) or name in t["p_attrs"] or name in t["row_deletes"]
                  or (name[:1].isupper() and _module_name(recv) not in imported)))):


            if name in t["fp_attrs"]:
                reach(FP, "writes a file")
        elif name in t["d_attrs"]:
            reach(D, "deletes data")
        elif name == "setFileName" and not handed_on and id(recv) in name_restores:  # noqa: SIM114
            pass
        elif name == "save" and not handed_on and call_id in memory_saves:
            pass
        elif name in t["fw_attrs"]:
            reach(FW, "writes over a file")
        elif name == "commitChanges":
            commits = True
        elif name in t["r_attrs"] or (name in local_methods and root in instances):
            pass
        elif name in t["p_attrs"]:
            reach(P, _words(name))
            deletes = deletes or name in t["row_deletes"]
            removes = removes or (name.startswith(_TAKES_AWAY) and name not in _TAKES_NOTHING
                                  and id(recv) not in tree_moves)
        elif handed_on:


            if name in t["fp_attrs"]:
                reach(FP, "writes a file")
            elif not name[:1].isupper() and not navigated:
                unknown.append(name)
        elif name.startswith("Qgs"):
            reach(P, f"creates a {_words(name)}")
        elif name in t["fp_attrs"]:
            reach(FP, "writes a file")
        else:
            unknown.append(name)

    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    lookups = {id(n.func) for n in ast.walk(tree)
               if isinstance(n, ast.Call) and (_literal_lookup(n) or _loop_lookup(n, tree))}
    inspected = _dir_inspections(tree, own_bound, set(kept_names)) if kept_names is not None else set()

    membership = {id(c.func) for n in ast.walk(tree) if isinstance(n, ast.Compare)
                  and all(isinstance(op, (ast.In, ast.NotIn)) for op in n.ops)
                  for c in n.comparators if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                  and c.func.id in ("globals", "locals") and not c.args and not c.keywords
                  and c.func.id not in own_bound}

    navigated = {id(n.value) for n in ast.walk(tree) if isinstance(n, (ast.Attribute, ast.Subscript))}
    app_reads = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute) and id(n) in called
                 and isinstance(n.value, ast.Name) and n.value.id == "QgsApplication" and n.attr in _APP_PATH_READS}

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.level:
                unknown.append("a relative import")
                continue
            modules = [str(node.module or "")] if isinstance(node, ast.ImportFrom) else [
                str(a.name or "") for a in node.names]
            for module in modules:
                if module in t["r_modules"] or module.split(".")[0] == "qgis":
                    continue
                if module in t["p_modules"] or module in t["file_modules"]:
                    continue
                unknown.append(f"import {module}")
        elif isinstance(node, ast.Call):
            kind, callee = _callee(node)
            for expr_fn in _dangerous_expression_call(node, callee, expr_aliases, owner.values):
                unknown.append(f"QgsExpression.{expr_fn}")
                doors = True
            if any(k.arg == "allow_pickle" and not (isinstance(k.value, ast.Constant) and k.value.value is False)
                   for k in node.keywords) or callee == "read_pickle":

                unknown.append("unpickles a file")
            if kind == "expr":

                unknown.append("a call through an expression")
            elif _zip_reads(node, kind):


                pass
            elif kind == "name" and id(node.func) in inspected:
                pass
            elif kind == "name" and id(node.func) in lookups:
                for name in ((_literal_lookup(node),) if _literal_lookup(node) else _loop_lookup(node, tree)):
                    if name.startswith("__"):
                        unknown.append(f"getattr {name}")
                    else:
                        method(_receiver_root(node.args[0]), name, handed_on=True, recv=node.args[0])
            elif kind == "name":
                if id(node.func) in membership:
                    pass
                elif callee in t["unprovable"]:
                    unknown.append(callee)
                    doors = True
                elif callee == "open":
                    if _open_writes(node):
                        reach(FP, "opens a file to write it")
                elif callee in t["r_names"] or callee in locals_:
                    pass
                elif callee in libraries and callee not in t["p_names"]:



                    if callee in t["fp_attrs"]:
                        reach(FP, "writes a file")
                elif owner.call_reaches(node) and callee not in t["fp_names"] and not callee.startswith("Qgs"):

                    user = True
                    if callee in t["p_names"]:
                        reach(P, _words(callee))
                    else:
                        unknown.append(callee)
                elif callee in t["p_names"]:
                    reach(P, _words(callee))
                elif callee in t["fp_names"]:
                    reach(FP, "writes a file")
                elif callee in libraries:


                    if callee in t["fp_attrs"]:
                        reach(FP, "writes a file")
                elif callee.startswith("Qgs"):

                    reach(P, f"creates a {_words(callee)}")
                else:
                    unknown.append(callee)
            elif not callee.startswith("__"):
                method(_receiver_root(node.func.value), callee, handed_on=False, on_user=owner.call_reaches(node),
                       recv=node.func.value, moves=len(node.args) == 1 and not node.keywords
                       and not isinstance(node.args[0], ast.Starred), call_id=id(node))
                if callee in ("Info", "InfoOptions") and (gdal_info_options or any(
                        k.arg is None or (k.arg in _GDAL_INFO_WRITES
                                          and not (isinstance(k.value, ast.Constant) and not k.value.value))
                        for k in node.keywords)):
                    reach(FP, "writes a file")
        elif isinstance(node, ast.With):
            for item in node.items:
                call = item.context_expr
                if isinstance(call, ast.Call) and _callee(call) == ("name", "edit"):
                    commits = True
                    user = user or any(owner.is_user(a) for a in call.args)
        elif isinstance(node, ast.Attribute):
            load = isinstance(node.ctx, ast.Load)
            if node.attr.startswith("__"):
                if node.attr not in _NAME_DUNDERS or not load or id(node) in called:
                    unknown.append(f".{node.attr}")
            elif load and id(node) not in called:
                method(_receiver_root(node.value), node.attr, handed_on=True, recv=node.value,
                       navigated=id(node) in navigated)
        elif isinstance(node, ast.Name):
            if id(node) in lookups or id(node) in membership or id(node) in inspected:
                pass
            elif node.id in t["unprovable"] and isinstance(node.ctx, ast.Load) and id(node) not in app_reads:

                if node.id not in unknown:
                    unknown.append(node.id)
                doors = True
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for target in _flatten(targets):
                if isinstance(target, ast.Attribute):
                    reach(P, f"sets {_words(target.attr)}")
                    user = user or owner.is_user(target.value)
        elif isinstance(node, (ast.Await, ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith,
                               ast.Global, ast.Nonlocal)):
            unknown.append(type(node).__name__.lower())
    if commits:
        answer = commit_class(_string_constants(tree), deletes) if commit_class is not None else FW
        cls, reason = answer if isinstance(answer, tuple) else (answer, "")
        if cls == FW and deletes:
            cls = D
        reach(cls, reason or {P: "commits an edit", D: "deletes features from a layer's file"}.get(
            cls, "saves an edit into a layer's file"))
    if unknown:
        seen: list[str] = []
        for item in unknown:
            if item not in seen:
                seen.append(item)


        return Verdict(ASK, [UNSEEN], seen, level, doors, user,
                       layers=None if owner.unresolved else frozenset(owner.named), drops_user=drops, removes=removes)

    return Verdict(level, [reason for cls, reason in found if cls == level], user=user and level != R,
                   layers=None if owner.unresolved else frozenset(owner.named), drops_user=drops and level != R,
                   removes=removes)


def _flatten(targets) -> list:
    out = []
    for target in targets:
        if isinstance(target, (ast.Tuple, ast.List)):
            out.extend(_flatten(target.elts))
        elif isinstance(target, ast.Starred):
            out.extend(_flatten([target.value]))
        else:
            out.append(target)
    return out


