# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

import math
import ntpath
import os
import re as _re
import sqlite3
import time
from urllib.parse import unquote

from ..core import limits, links, security, security_urls, tuning, vsi
from ..core.code_effects import remote_literals
from ..core.host_platform import resolved
from ..core.numbers import as_float
from ..core.processing_inputs import interpolation_sources
from ..core.serialization import CodedText
from ..core.served_state import get_connectors
from ..core.tool_registry import spec
from .danger import (
    _DRIVE_RE,
    _OGR_DBNAME_RE,
    default_extensions,
    looks_like_disk_path,
    paid_algorithms,
    processing_output_params,
    processing_writes_database,
    written_files,
)

OVERWRITE_KEYS = ("overwrite", "OVERWRITE", "allow_overwrite", "replace_existing")
_LIMIT_KEYS = ("limit", "max_features", "max_results", "sample_size", "max_rows", "max_items", "page_size")
_DENIED_SCHEMES = ("file", "ftp", "gopher", "data", "javascript", "dict", "ldap", "jar", "smb", "afp", "nfs", "tftp")










_FREE_TEXT_KEYS = ("code", "query", "sql", "expression", "filter", "text", "question", "content", "html", "label",
                   "action_path", "formula", "input_query", "where",


                   "quote", "place")


def always_confirm(name: str, args: dict | None = None) -> bool:







    declared = spec(name)
    if declared is not None and declared.processing is not None and isinstance(args, dict):
        algorithm, parameter_sets = declared.processing(args)
        if any(processing_writes_database(algorithm, parameters) for parameters in parameter_sets):

            return True
    rule = declared.always_confirm if declared is not None else False
    if not rule:
        return False
    if not isinstance(args, dict):


        return True
    return bool(rule(args)) if callable(rule) else True


def _refusal(message: str, suggestion: str, code: str = "INVALID_ARGS") -> dict:
    if isinstance(message, CodedText):


        return _coded_refusal(message, message.hint, code, **message.facts)
    return {"error": message, "suggestion": suggestion, "code": code}


def _coded_refusal(message: str, hint: str, code: str = "INVALID_ARGS", **facts) -> dict:

    return {"error": message, "suggestion": "", "code": code, "hint": hint, **facts}


def _coded_ceiling(subject: str, measured: str, allowed: str, hint: str, **facts) -> dict:

    refused = limits.refusal(subject, measured, allowed, "")
    refused.update(facts, hint=hint)
    return refused


def _truthy(value) -> bool:
    return value is True or str(value).strip().lower() in ("true", "1", "yes")


def _overwrite_requested(args: dict) -> bool:
    params = args.get("parameters") if isinstance(args.get("parameters"), dict) else {}
    return any(_truthy(args.get(k)) for k in OVERWRITE_KEYS) or any(_truthy(params.get(k)) for k in OVERWRITE_KEYS)


def _string_leaves(value, depth: int = 0):
    if isinstance(value, str):
        yield value
    elif depth < _MAX_ARGUMENT_DEPTH and isinstance(value, dict):
        for item in value.values():
            yield from _string_leaves(item, depth + 1)
    elif depth < _MAX_ARGUMENT_DEPTH and isinstance(value, (list, tuple)):
        for item in value:
            yield from _string_leaves(item, depth + 1)


_MAX_ARGUMENT_DEPTH = 16
_MAX_ARGUMENT_NODES = 100_000
_MAX_ARGUMENT_STRING = 1_000_000
_MAX_ARGUMENT_KEY = 256
_LONE_SURROGATE = _re.compile("[\ud800-\udfff]")


def _argument_child_path(path: str, key: str) -> str:

    shown = key if len(key) <= 80 else f"{key[:77]}..."
    return f"{path}.{shown}"


def _check_argument_tree(value) -> dict | None:








    pending = [(value, "arguments", 0)]
    seen = 0
    while pending:
        item, path, depth = pending.pop()
        seen += 1
        if seen > _MAX_ARGUMENT_NODES:
            return _refusal(
                f"The arguments contain more than {_MAX_ARGUMENT_NODES:,} values.",
                "Smaller calls would fit.",
            )
        if depth > _MAX_ARGUMENT_DEPTH:
            return _refusal(
                f"{path} is nested more than {_MAX_ARGUMENT_DEPTH} levels deep.",
                "Flatter parameters, or smaller calls, would fit.",
            )
        if isinstance(item, float) and not math.isfinite(item):
            return _refusal(
                f"{path} must be a finite number, not {item!r}.",
                "an ordinary finite number.",
            )
        if isinstance(item, str) and len(item) > _MAX_ARGUMENT_STRING:
            return _coded_refusal(
                f"{path} is over {_MAX_ARGUMENT_STRING:,} characters.",
                "argument_too_long", path=str(path), max_chars=_MAX_ARGUMENT_STRING,
            )
        if isinstance(item, str) and "\x00" in item:
            return _refusal(
                f"{path} contains a NUL character that QGIS and filesystem APIs cannot handle.",
                "Without the NUL character it would work.",
            )
        if isinstance(item, str) and _LONE_SURROGATE.search(item):
            return _refusal(
                f"{path} contains a lone surrogate character that cannot be encoded as text.",
                "Without the surrogate character it would work.",
            )
        if isinstance(item, dict):
            if seen + len(pending) + len(item) > _MAX_ARGUMENT_NODES:
                return _refusal(
                    f"The arguments contain more than {_MAX_ARGUMENT_NODES:,} values.",
                    "Smaller calls would fit.",
                )
            children = []
            for key, child in item.items():
                if not isinstance(key, str):
                    return _refusal(f"{path} contains a non-text key.", "JSON object keys are made of text.")
                if len(key) > _MAX_ARGUMENT_KEY:
                    return _refusal(
                        f"{path} contains an object key over {_MAX_ARGUMENT_KEY} characters.",
                        "Short parameter names fit.",
                    )
                children.append((child, _argument_child_path(path, key), depth + 1))
            pending.extend(children)
        elif isinstance(item, (list, tuple)):
            if seen + len(pending) + len(item) > _MAX_ARGUMENT_NODES:
                return _refusal(
                    f"The arguments contain more than {_MAX_ARGUMENT_NODES:,} values.",
                    "Smaller calls would fit.",
                )
            pending.extend((child, f"{path}[{index}]", depth + 1)
                           for index, child in enumerate(item))
    return None


def _check_extent_order(args: dict, reads_180: bool = False) -> dict | None:


    candidates = []
    if all(key in args for key in ("xmin", "ymin", "xmax", "ymax")):
        candidates.append(("extent", args))
    bbox = args.get("bbox")
    if isinstance(bbox, dict):
        candidates.append(("bbox", bbox))
    elif isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        candidates.append(("bbox", dict(zip(("xmin", "ymin", "xmax", "ymax"), bbox))))
    for label, value in candidates:
        xmin = as_float(value.get("xmin", value.get("west")))
        ymin = as_float(value.get("ymin", value.get("south")))
        xmax = as_float(value.get("xmax", value.get("east")))
        ymax = as_float(value.get("ymax", value.get("north")))
        if None in (xmin, ymin, xmax, ymax):
            continue
        if (reads_180 and label == "bbox" and ymax > ymin and -180.0 <= xmax < xmin <= 180.0
                and limits.crosses_180(xmin, xmax)):
            continue


        if xmax < xmin or ymax < ymin:
            for low, high, a, b in (("xmin", "xmax", min(xmin, xmax), max(xmin, xmax)),
                                    ("ymin", "ymax", min(ymin, ymax), max(ymin, ymax))):
                low_key = low if low in value else {"xmin": "west", "ymin": "south"}[low]
                high_key = high if high in value else {"xmax": "east", "ymax": "north"}[high]
                value[low_key], value[high_key] = a, b
            if label == "bbox" and isinstance(args.get("bbox"), (list, tuple)):
                args["bbox"] = [value["xmin"], value["ymin"], value["xmax"], value["ymax"]]
            xmin, ymin, xmax, ymax = min(xmin, xmax), min(ymin, ymax), max(xmin, xmax), max(ymin, ymax)
        if xmax <= xmin or ymax <= ymin:
            return _coded_refusal(
                f"The {label} has no positive area: xmin/west and ymin/south must be below xmax/east and ymax/north.",
                "box_no_area", label=label,
            )
    return None


def labels_field_refusal(args: dict) -> dict | None:









    if not args.get("enabled", True):
        return None
    field = args.get("field")
    if isinstance(field, str) and field.strip():
        return None
    if args.get("rules") or args.get("expression") or _draws_simple_labels(args.get("layer_name")):



        return None
    return _coded_refusal(
        "set_layer_labels needs 'field' to switch labels on: the field name, or an expression, to draw.",
        "labels_need_field")


def _draws_simple_labels(reference) -> bool:




    if not isinstance(reference, str) or not reference.strip():
        return False
    try:
        from ._layers import resolve_layer

        layer = resolve_layer(reference)
        labeling = layer.labeling() if layer is not None and hasattr(layer, "labeling") else None
        return bool(labeling is not None and labeling.type() == "simple" and layer.labelsEnabled())
    except Exception:  # noqa: BLE001
        return False


def _leaves_outside(value, skip: set, depth: int = 0):







    if isinstance(value, str) and "::~::" in value:




        yield from interpolation_sources(value)
    elif isinstance(value, str):
        yield value
    elif depth < _MAX_ARGUMENT_DEPTH and isinstance(value, dict):
        for key, item in value.items():



            if isinstance(key, str) and key.lower() in skip:
                continue
            yield from _leaves_outside(item, skip, depth + 1)
    elif depth < _MAX_ARGUMENT_DEPTH and isinstance(value, (list, tuple)):
        for item in value:
            yield from _leaves_outside(item, skip, depth + 1)





_BARE_SCHEME_RE = _re.compile(r"data:(?:[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+|[;,])|javascript:\S")


def _scheme_of(text: str) -> str:
    head = text[:16].lower()
    for i, ch in enumerate(head):
        if ch == ":":
            if head[i:i + 3] == "://":
                return head[:i] if i > 1 else ""
            return head[:i] if _BARE_SCHEME_RE.match(text[:64].lower()) else ""
        if not (ch.isalnum() or ch in "+.-"):
            return ""
    return ""





_VSI_CLOUD = ("/vsis3", "/vsigs", "/vsiaz", "/vsiadls", "/vsioss", "/vsiswift", "/vsihdfs", "/vsiwebhdfs")

_DRIVER_PREFIX_RE = _re.compile(r'^[A-Za-z][A-Za-z0-9_]{1,15}:(?=["\']|/(?!/)|https?://|ftp://)', _re.IGNORECASE)
_SUBDATASET_RE = _re.compile(r"""^[A-Za-z][A-Za-z0-9_]{1,15}:"?(.+?)"?:[^:/\\"]+$""")
_EMBEDDED_URL_RE = _re.compile(r"[a-z][a-z0-9+.-]{1,15}://[^\s\"'<>|\\]+", _re.IGNORECASE)

_SCHEME_START_RE = _re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{1,15}://", _re.IGNORECASE)


def _embedded_urls(text: str, skip_first: bool = False) -> list[str]:







    found = []
    for start in _SCHEME_START_RE.finditer(text):
        if skip_first and start.start() == 0:
            continue
        match = _EMBEDDED_URL_RE.match(text, start.start())
        if match:
            found.append(match.group(0))
    return found


def _read_address(text: str) -> tuple[dict | None, str]:


    stripped = text.strip()
    if stripped.lower().startswith(tuning.names("vsi_cloud", _VSI_CLOUD)):
        return _coded_refusal("Cloud bucket handlers (/vsis3, /vsigs, /vsiaz, ...) are not opened by the agent: they "
                              "would spend the user's own cloud credentials.", "cloud_bucket_refused"), ""
    kind, rest = security.unwrap_vsi(stripped)
    if kind == "refused":
        return _refusal("The standard streams are not opened by the agent.", "A file or a URL works too."), ""
    stripped = rest if kind == "remote" else stripped
    stripped = _DRIVER_PREFIX_RE.sub("", stripped).strip().strip('"\'')
    scheme = _scheme_of(stripped)
    if not scheme:
        return None, ""
    if scheme in tuning.names("denied_schemes", _DENIED_SCHEMES):
        return _coded_refusal(f"{scheme}:// URLs are not fetched by the agent.", "scheme_refused", scheme=scheme), ""
    return None, stripped if scheme in ("http", "https") else ""


def _check_one_address(text: str) -> dict | None:

    refusal, url = _read_address(text)
    if refusal is None and url:
        error = security_urls.validate_url(url)
        if error:
            return _refusal(error, "")
    return refusal


def _addresses(args: dict):

    for text in _string_leaves(args):
        yield text




        decoded = unquote(text)
        for variant in (text, decoded) if decoded != text else (text,):
            yield from _embedded_urls(variant)












_EXPRESSION_DENIED_RE = _re.compile(
    r"(?is)(?<![\w.])[\"`\[]?(env|eval|eval_template|sqlite_fetch_and_increment|load_layer)[\"`\]]?"
    r"(?:\s|/\*(?:[^*]|\*(?!/)){0,2000}\*/|--[^\n]{0,2000}\n)*\(")



_EXPRESSION_FILE_RE = _re.compile(r"(?is)(?<![\w.])(?:exif|exif_geotag)\s*\(\s*'([^']+)'")

_EXPRESSION_EXIF_RE = _re.compile(r"(?is)(?<![\w.])[\"`\[]?(?:exif|exif_geotag)[\"`\]]?\s*\(\s*")
_EXIF_JUDGED_ARG_RE = _re.compile(r"""(?s)(?:'[^']*'|"[^"]*"|[A-Za-z_]\w*)\s*[,)]""")


def _check_expression_functions(name: str, args: dict) -> dict | None:
    if name == "ask_user":
        return None
    declared = spec(name)
    if declared is not None and declared.writes_page:

        args = {k: v for k, v in args.items() if k != declared.writes_page}
    for text in _string_leaves(args):
        match = _EXPRESSION_DENIED_RE.search(text)
        if match:
            function = match.group(1).lower()
            return _coded_refusal(f"The expression function {function}() is not available to the AI agent: it "
                                  "reads environment variables, opens a file, writes a database or runs an "
                                  "expression held in a value.", "expression_function_refused", "PERMISSION_DENIED",
                                  function=function)
        for path in _EXPRESSION_FILE_RE.findall(text):
            error = security.validate_read(path)
            if error:
                return _refusal(error, "", "PERMISSION_DENIED")
        for call in _EXPRESSION_EXIF_RE.finditer(text):
            if not _EXIF_JUDGED_ARG_RE.match(text, call.end()):

                return _coded_refusal("exif() reads a file: give it a path written out in quotes or a field "
                                      "holding the path.", "expression_function_refused", "PERMISSION_DENIED",
                                      function="exif")
    return None


def _check_urls(args: dict) -> dict | None:
    for text in _addresses(args):
        problem = _check_one_address(text)
        if problem:
            return problem
    return None


def url_hosts(args: dict) -> list[str]:




    hosts: list[str] = []
    for text in _addresses(args):
        refusal, url = _read_address(text)
        if refusal is not None:
            break
        host = security_urls.name_to_resolve(url) if url else ""
        if host and host not in hosts:
            hosts.append(host)
    return hosts








_UNVOUCHED_EXEMPT = frozenset({"execute_code", "ask_user", "verify_run"})
_UNVOUCHED_SHOWN = 8


def _catalog_hosts() -> set[str]:
    hosts: set[str] = set()
    try:
        from ..core import catalog

        urls = [str(row.get("url") or "") for row in catalog.basemaps().values() if isinstance(row, dict)]
        urls += [str(u) for u in catalog.overpass_mirrors()]
    except Exception:  # noqa: BLE001
        urls = []

    urls += [str(row.get("url") or "") for row in get_connectors()]
    for url in urls:
        host = security_urls.normal_host(url)
        if host:
            hosts.add(host)
    return hosts


def _host_vouched(host: str, url: str, catalog_hosts: set[str]) -> bool:
    from ..core import tuning

    if (security_urls.host_is_vouched(host) or host in catalog_hosts or security_urls.is_paired_backend_url(url)
            or security_urls.public_sector_host(host)):
        return True
    from ..core import accounts_drive
    if accounts_drive.provider_of(url):


        return True
    return tuning.host_policy(host) is not None


def unvouched_urls(name: str, args, listed=()) -> list[str]:







    if name in _UNVOUCHED_EXEMPT or not isinstance(args, dict):
        return []
    listed = {str(u) for u in (listed or ()) if isinstance(u, str)}
    found: list[str] = []
    catalog_hosts: set[str] | None = None
    texts = list(_string_leaves(args))
    declared = spec(name)
    if declared is not None and declared.writes_page:

        from ..core.report_page import active_urls

        texts += active_urls(args.get(declared.writes_page))
    for text in texts:
        stripped = text.strip()
        kind, rest = security.unwrap_vsi(stripped)
        stripped = rest if kind == "remote" else stripped
        stripped = _DRIVER_PREFIX_RE.sub("", stripped).strip().strip('"\'')
        if _scheme_of(stripped) not in ("http", "https"):


            continue
        decoded = unquote(stripped)


        if stripped in listed or (stripped.split("#", 1)[0] in listed
                                  and not _carried_target(stripped, decoded)):
            continue



        candidates = [stripped] + [url for url in _embedded_urls(decoded, skip_first=True)
                                   if url != stripped]
        carried = _carried_target(stripped, decoded)
        if carried and carried not in candidates:
            candidates.append(carried)
        for url in candidates:
            if _scheme_of(url) not in ("http", "https"):
                continue
            host = security_urls.normal_host(url)
            if not host:
                continue
            if catalog_hosts is None:
                catalog_hosts = _catalog_hosts()
            if not _host_vouched(host, url, catalog_hosts) and url not in found:
                found.append(url)
                if len(found) >= _UNVOUCHED_SHOWN:
                    return found
    return found


_CLOUD_VSI_RE = _re.compile(r"(?i)/vsi(?:s3|gs|az|adls|oss|swift|hdfs|webhdfs)(?:_streaming)?/")


def unvouched_code_urls(code) -> list[str]:











    found: list[str] = []
    catalog_hosts: set[str] | None = None
    for text in remote_literals(code):
        share = security.local_part(text.strip()) if text.strip().lower().startswith("file:") else text.strip()
        if share[:2].replace("/", "\\") == "\\\\":

            if security.refused_share(share):
                if text not in found:
                    found.append(text)
                continue
            in_use = True
        else:
            in_use = False
        judged = 0
        opaque = bool(_CLOUD_VSI_RE.search(text))
        for url in _embedded_urls(unquote(text)):
            scheme = _scheme_of(url)
            host = security_urls.normal_host(url) if scheme in ("http", "https") else ""
            if not host:
                opaque = opaque or scheme in ("http", "https", "ftp", "ftps")
                continue
            judged += 1
            if catalog_hosts is None:
                catalog_hosts = _catalog_hosts()
            if not _host_vouched(host, url, catalog_hosts) and url not in found:
                found.append(url)
        if (opaque or not (judged or in_use)) and text not in found:
            found.append(text)
        if len(found) >= _UNVOUCHED_SHOWN:
            return found[:_UNVOUCHED_SHOWN]
    return found


def _carried_target(url: str, decoded: str) -> str:








    target = links.resolve(url).url
    host = security_urls.normal_host(target)
    if not host or host == security_urls.normal_host(url) or host not in decoded.lower():
        return ""
    return target


def _current_project_file() -> str:


    try:
        from qgis.core import QgsProject

        return QgsProject.instance().fileName() or ""
    except Exception:
        return ""


def _in_qgis_svg_folders(value: str) -> bool:



    if os.path.splitext(value)[1].lower() not in (".svg", ".png", ".jpg", ".jpeg"):
        return False
    if os.path.isabs(value) or value.startswith(("~", "$", "%", "\\", "/")) or _DRIVE_RE.match(value) \
            or ".." in value.replace("\\", "/").split("/"):
        return False
    try:
        from qgis.core import QgsApplication

        folders = list(QgsApplication.svgPaths())
    except Exception:
        return False
    return any(folder and not security.refused_share(folder) and os.path.isfile(os.path.join(folder, value))
               for folder in folders)


def _same_path(a: str, b: str) -> bool:
    if not (a and b) or "\x00" in a or "\x00" in b:
        return False
    return os.path.normcase(resolved(a)) == os.path.normcase(resolved(b))


def saved_over_open_project(name: str, args: dict | None) -> str:





    declared = spec(name)
    if declared is None or not declared.saves_open_project:
        return ""
    try:
        from qgis.core import QgsProject

        open_file = QgsProject.instance().fileName() or ""
    except Exception:
        return ""
    if not open_file or not os.path.isfile(open_file):
        return ""
    target = str((args or {}).get("path") or "").strip() if isinstance(args, dict) else ""
    if target and not _same_path(security.expand_path(target), open_file):
        return ""
    return open_file







_TEMPORARY_SPELLINGS = frozenset({"temporary_output", "temp", "memory"})


def mutates_data(name: str) -> bool:

    declared = spec(name)
    return declared is not None and declared.mutates_data


def edits_reach_server(args: dict) -> bool:


    from qgis.core import QgsProject

    from ..core.snapshot_paths import edits_outside_undo
    from ..core.tool_registry import LAYER_LIST_KEYS, PINNED_LAYER_KEYS

    project = QgsProject.instance()
    named = [args.get(key) for key in PINNED_LAYER_KEYS]
    for key in LAYER_LIST_KEYS:
        if isinstance(args.get(key), list):
            named.extend(args[key])
    for value in named:
        if not isinstance(value, str) or not value:
            continue

        layers = [project.mapLayer(value)] if project.mapLayer(value) is not None else project.mapLayersByName(value)
        if any(edits_outside_undo(layer) for layer in layers):
            return True
        if layers and _commits_every_layer(project) and any(
                layer.isModified() and edits_outside_undo(layer) for layer in project.mapLayers().values()
                if hasattr(layer, "isModified")):


            return True
    return False


def _commits_every_layer(project) -> bool:
    try:
        from qgis.core import Qgis

        return project.transactionMode() == Qgis.TransactionMode.BufferedGroups
    except Exception:  # noqa: BLE001
        return False


def writes_at(name: str) -> tuple[str, ...]:

    declared = spec(name)
    return declared.writes_at if declared is not None else ()


def _names_a_temporary(name: str, value: str) -> bool:
    text = value.strip()
    declared = spec(name)
    return declared is not None and declared.takes_temporary_output and (
        text.lower() in _TEMPORARY_SPELLINGS or text.startswith("memory:"))


def write_targets(name: str, args: dict) -> list[str]:

    declared = spec(name)
    targets = [declared.written_name(args[k])
               for k in (declared.writes_at if declared is not None else ())
               if isinstance(args.get(k), str) and args[k].strip()
               and not _names_a_temporary(name, args[k])]
    if declared is not None and declared.processing is not None:
        algorithm = str(args.get("algorithm_id") or args.get("algorithm") or args.get("model") or "")
        outputs = processing_output_params(algorithm)
        parameter_sets = declared.processing(args)[1]
        extensions = None
        for params in parameter_sets if isinstance(parameter_sets, (list, tuple)) else ():
            if not isinstance(params, dict):
                continue
            for key, value in params.items():
                upper = key.upper()
                is_output = key in outputs if outputs is not None else ("OUTPUT" in upper or "DEST" in upper)
                candidate = value.get("path") if isinstance(value, dict) else value
                if not is_output or not isinstance(candidate, str):
                    continue


                if extensions is None:
                    extensions = default_extensions(algorithm)
                targets += [file_part(path) for path in written_files(candidate, extensions.get(key, ""))
                            if looks_like_disk_path(path)]
    return targets


def _fill_default_target(name: str, args: dict) -> None:

    declared = spec(name)
    if declared is None or declared.default_target is None:
        return
    key = declared.writes_at[0]
    if not str(args.get(key) or "").strip():
        target = declared.default_target(args)
        if target:
            args[key] = target


def file_part(value: str) -> str:






    match = _OGR_DBNAME_RE.match(value.strip())
    return match.group("path") if match else value.split("|", 1)[0]


def _is_project_layer(value: str) -> bool:

    try:
        from qgis.core import QgsProject

        project = QgsProject.instance()
        return project.mapLayer(value) is not None or bool(project.mapLayersByName(value))
    except Exception:  # noqa: BLE001
        return False


def layer_table_name(reference, strip: bool) -> str:





    if not isinstance(reference, str) or not reference.strip():
        return ""
    try:
        from qgis.core import QgsProject

        project = QgsProject.instance()
        layer = project.mapLayer(reference)
        if layer is None:
            matches = project.mapLayersByName(reference)
            layer = matches[0] if matches else None
        table = str(layer.name() if layer is not None else reference)
        return table.strip() if strip else table
    except Exception:  # noqa: BLE001
        return reference.strip()


def gpkg_table_target(name: str, args: dict) -> str:

    declared = spec(name)
    table = declared.gpkg_table(args, "") if declared is not None and declared.gpkg_table is not None else None
    return table or ""


_OWN_TABLE_MARK = "|layername="


def own_table(path: str, table: str) -> str:

    return f"{path}{_OWN_TABLE_MARK}{table.casefold()}"


def own_file(entry: str) -> str:

    return entry.partition(_OWN_TABLE_MARK)[0]


def gpkg_has_table(path: str, table: str) -> bool | None:

    if not table or not os.path.isfile(path):
        return False
    try:



        from ..core.snapshot_files import sqlite_read_only_uri



        connection = sqlite3.connect(sqlite_read_only_uri(path), timeout=1.0, uri=True)
        try:
            row = connection.execute(
                "SELECT 1 FROM gpkg_contents WHERE lower(table_name)=lower(?) LIMIT 1", (table,),
            ).fetchone()
            return row is not None
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return None


def _check_paths(name: str, args: dict, own_files: frozenset = frozenset()) -> dict:









    writes = write_targets(name, args)
    declared = spec(name)
    overwrites: list[str] = []
    creates: list[str] = []
    creates_tables: list[str] = []


    own_replaced: list[str] = []
    for target in writes:
        expanded = security.expand_path(target)
        error = security.validate_path(expanded, write=True)
        if error:
            refused = _refusal(error, "", "PERMISSION_DENIED")
            folder = (ntpath if security._is_remote_share(expanded) else os.path).dirname(expanded)
            if getattr(error, "hint", "") == "write_scope" and folder and not security.too_wide(folder):


                refused["write_folder"] = folder
            return refused
        if not os.path.exists(expanded):
            creates.append(resolved(expanded))
            continue
        real = resolved(expanded)
        own = real in own_files
        if os.path.isfile(expanded):
            table = (declared.gpkg_table(args, expanded)
                     if declared is not None and declared.gpkg_table is not None else None)
            if table is not None:
                table_exists = gpkg_has_table(expanded, table)
                if table_exists is None:
                    return _coded_refusal(
                        f"The existing GeoPackage cannot be inspected safely: {expanded}",
                        "gpkg_not_inspectable", path=expanded,
                    )
                entry = own_table(real, table)
                if not table_exists:
                    if table:
                        creates_tables.append(entry)
                    continue
                if own or entry in own_files:
                    args["overwrite"] = True
                    own_replaced.append(real if own else entry)
                    continue
                if not _overwrite_requested(args):
                    return _coded_refusal(
                        f"GeoPackage table '{table}' already exists in {expanded}.",
                        "gpkg_table_exists", table=table, path=expanded,
                    )
                overwrites.append(real)
                continue
            if declared is not None and declared.saves_open_project and _same_path(
                    expanded, _current_project_file()):
                continue
            if own:
                args["overwrite"] = True
                own_replaced.append(real)
                continue
            if not _overwrite_requested(args):
                return _coded_refusal(f"{expanded} already exists.", "output_file_exists", path=expanded)
            overwrites.append(real)



    skip = {key.lower() for key in writes_at(name) + _FREE_TEXT_KEYS}

    written = {os.path.normcase(security.expand_path(target)) for target in writes}
    inside = _source_on_disk(args)
    remote = _source_is_remote(args)
    if remote:


        skip.add("section")
    for value in _leaves_outside(args, skip):
        value = _subdataset_file(value)
        if not (looks_like_disk_path(value) or value.startswith("~") or os.path.isabs(value)
                or _names_disk_entry(value, args)):
            continue


        if remote and value == args.get("layer"):
            continue




        if _is_project_layer(value) and not (
                os.path.isabs(value) or value.startswith("~") or _DRIVE_RE.match(value)
                or _opens_a_file(value)):
            continue
        if _in_qgis_svg_folders(value):
            continue


        scheme = _scheme_of(value)
        if value.startswith(("http://", "https://")) or (scheme and scheme != "file"):
            continue

        part = security.local_part(value.split("?", 1)[0]) if scheme == "file" else file_part(value)
        if not part:
            continue
        if inside and value == args.get("layer") and not (
                os.path.isabs(part) or part.startswith(("~", "%", "$", "\\", "/")) or _DRIVE_RE.match(part)):


            part = os.path.join(inside, part)
        if os.path.normcase(security.expand_path(part)) in written:
            continue




        error = security.validate_read(part)
        if error:
            return _refusal(error, "", "PERMISSION_DENIED")

        error = vsi.dataset_scope_refusal(part)
        if error:
            return _refusal(error, "", "PERMISSION_DENIED")
    return {"overwrites": overwrites, "destructive": bool(overwrites), "creates": creates,
            "creates_tables": creates_tables, "own_replaced": own_replaced}


def _subdataset_file(value: str) -> str:




    if value[:8].lower().startswith(("http://", "https://", "ftp://")):
        return value
    found = _SUBDATASET_RE.match(value)
    if found and _opens_a_file(found.group(1)):
        return found.group(1)
    return value


def _opens_a_file(value: str) -> bool:



    if security.refused_share(value):
        return True
    expanded = security.expand_path(value)
    return security.refused_share(expanded) or os.path.exists(expanded)


def _names_disk_entry(value: str, args: dict) -> bool:



    if not value or "://" in value:
        return False
    spelled = value.startswith(("$", "%")) or value == ".." or "/" in value or "\\" in value
    return (spelled or value == args.get("source")) and _opens_a_file(value)


def _source_is_remote(args: dict) -> bool:

    for key in ("source", "url"):
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip()
        scheme = _scheme_of(text)
        low = text.lower()
        if (scheme and scheme != "file") or (
                low.startswith("/vsi") and any(handler in low for handler in ("/vsicurl",) + _VSI_CLOUD)):
            return True
    return False


def _source_on_disk(args: dict) -> str:

    source = args.get("source")
    if not isinstance(source, str) or not source.strip() or source.lower().startswith("/vsi"):
        return ""
    if source.startswith(("http://", "https://")) or (_scheme_of(source) and _scheme_of(source) != "file"):
        return ""
    part = security.local_part(source.split("?", 1)[0]) if _scheme_of(source) == "file" else file_part(source)

    if not part or security.refused_share(part):
        return ""
    expanded = security.expand_path(part)
    return expanded if not security.refused_share(expanded) and os.path.exists(expanded) else ""


def _clamp_limits(args: dict) -> None:
    for key in _LIMIT_KEYS:
        value = args.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        ceiling = limits.current("MAX_FEATURES_PER_CALL")
        if value > ceiling:
            args[key] = ceiling














_CREATE_COUNT_KEYS = ("count", "num_features", "number_of_points", "point_count", "n_points",
                      "max_cells", "cells", "num_cells")


























































_MATERIALISED_LAYER_KEYS = ("layer", "layer_name", "input", "INPUT", "reference_layer")



_RENDER_SIZE_KEYS = (("width", "MAX_RENDER_WIDTH_PX"), ("height", "MAX_RENDER_HEIGHT_PX"),
                     ("max_width", "MAX_RENDER_WIDTH_PX"))











def _check_created_features(args: dict) -> dict | None:
    ceiling = limits.current("MAX_FEATURES_CREATED")
    for key in _CREATE_COUNT_KEYS:
        wanted = as_float(args.get(key))
        if wanted is not None and wanted > ceiling:



            return _coded_ceiling(
                f"'{key}'", f"{wanted:,.0f} features", f"{ceiling:,} in one call",
                "created_features_ceiling", key=key, ceiling=int(ceiling))
    return None


def _lonlat_box(value) -> tuple[float, float, float, float] | None:






    if isinstance(value, dict):
        keys = ("ymin", "xmin", "ymax", "xmax") if "xmin" in value else ("south", "west", "north", "east")
        parts = [as_float(value.get(k)) for k in keys]
    elif isinstance(value, (list, tuple)) and len(value) == 4:
        west, south, east, north = (as_float(v) for v in value)
        parts = [south, west, north, east]
    else:
        return None
    if any(p is None for p in parts):
        return None
    south, west, north, east = parts
    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        return None
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        return None
    return south, west, north, east


def _check_bbox_area(name: str, args: dict) -> dict | None:
    declared = spec(name)
    if declared is not None and declared.own_area_rule:
        return None
    box = _lonlat_box(args.get("bbox"))
    if box is None:
        return None
    area = limits.bbox_km2(*box)
    ceiling = limits.current("MAX_FETCH_KM2")
    if area <= ceiling:
        return None





    fitted = limits.shrink_bbox(box, ceiling)
    facts: dict = {}
    if fitted is not None:
        south, west, north, east = fitted


        given = args.get("bbox")
        if isinstance(given, dict):
            keys = ("xmin", "ymin", "xmax", "ymax") if "xmin" in given else ("west", "south", "east", "north")
            written = "{" + ", ".join(f'"{k}": {v}' for k, v in zip(keys, (west, south, east, north))) + "}"
        else:
            written = f"[{west}, {south}, {east}, {north}]"
        facts = {"variant": "fits", "fitting_bbox": written,
                 "fitting_km2": round(limits.bbox_km2(south, west, north, east))}
    return _coded_ceiling(
        "The bounding box", f"{area:,.0f} km2", f"{ceiling:,.0f} km2 for one fetch",
        "bbox_area_ceiling", **facts)


def _check_render_size(name: str, args: dict) -> dict | None:
    declared = spec(name)
    if declared is None or not declared.render_size:
        return None
    max_w, max_h = limits.current("MAX_RENDER_WIDTH_PX"), limits.current("MAX_RENDER_HEIGHT_PX")
    clamps = declared.render_size == "clamped"
    for key, side in _RENDER_SIZE_KEYS:
        if clamps and key in ("width", "height"):
            continue
        wanted = as_float(args.get(key))
        ceiling = limits.current(side)
        if wanted is not None and wanted > ceiling and key == "max_width":



            args[key] = int(ceiling)
            continue
        if wanted is not None and wanted > ceiling:


            return _coded_ceiling(
                f"'{key}'", f"{wanted:,.0f} pixels", f"{ceiling:,} pixels",
                "render_side_ceiling", key=key, ceiling=int(ceiling))
    width, height = as_float(args.get("width")), as_float(args.get("height"))
    if clamps and width and height:



        width, height = min(width, max_w), min(height, max_h)
    max_pixels = limits.current("MAX_RENDER_PIXELS")
    if width and height and width * height > max_pixels:
        return limits.refusal(
            "The image asked for", f"{width * height:,.0f} pixels", f"{max_pixels:,} pixels",
            f"Both sides fit inside {max_w} by {max_h} together, not one at a time.")





    return None


def _feature_count(reference) -> int | None:






    if not isinstance(reference, str) or not reference.strip():
        return None
    try:
        from qgis.core import QgsProject

        project = QgsProject.instance()
        layer = project.mapLayer(reference)
        if layer is None:
            named = project.mapLayersByName(reference)
            layer = named[0] if named else None
        from ..core.layer_order import is_remote_vector

        if layer is None or is_remote_vector(layer):

            return None
        count = int(layer.featureCount())
    except Exception:  # noqa: BLE001
        return None
    return count if count >= 0 else None


def _check_materialised_features(name: str, args: dict) -> dict | None:
    declared = spec(name)
    if declared is None or not declared.reads_whole_layer:
        return None
    ceiling = limits.current("MAX_FEATURES_MATERIALISED")
    for key in _MATERIALISED_LAYER_KEYS:
        count = _feature_count(args.get(key))
        if count is not None and count > ceiling:
            return _coded_ceiling(
                f"Layer '{args.get(key)}'", f"{count:,} features",
                f"{ceiling:,} for {name}",
                "materialised_layer_ceiling", tool=name, layer=str(args.get(key)), features=int(count),
                ceiling=int(ceiling))
    return None


def check_size(name: str, args: dict) -> dict | None:

    for check in (_check_created_features(args), _check_bbox_area(name, args),
                  _check_render_size(name, args), _check_materialised_features(name, args)):
        if check:
            return check
    return None


















_SQL_CLOSERS = {"'": "'", '"': '"', "`": "`", "[": "]"}


def _sql_body(text: str) -> str:






    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "-" and text.startswith("--", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            out.append(" ")
        elif ch == "/" and text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
        elif ch in _SQL_CLOSERS:
            close = _SQL_CLOSERS[ch]
            j = i + 1
            while j < n:
                if text[j] == close:
                    if close in "'\"`" and j + 1 < n and text[j + 1] == close:
                        j += 2
                        continue
                    break
                j += 1
            out.append("''" if ch == "'" else '""')
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)
_SQL_WORD = _re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_SQL_QUERY_STARTS = frozenset({"select", "with", "values", "table"})




_SQL_NEVER = frozenset({
    "attach", "detach", "pragma", "vacuum", "reindex", "drop", "alter", "truncate",
    "load_extension", "writefile", "readfile", "fts3_tokenizer", "randomblob",

    "blobfromfile", "blobtofile", "importshp", "exportshp", "importdbf", "exportdbf", "importxls",
    "importgeojson", "exportgeojson", "importkml", "exportkml", "importdxf", "exportdxf", "importwfs",
    "importzipshp", "importzipdbf", "importxml", "exportxml", "updatelayerstatistics", "createspatialindex",
    "disablespatialindex", "checkspatialindex", "recoverspatialindex", "invalidatelayerstatistics",
    "initspatialmetadata", "initspatialmetadatafull", "createstylingtables", "elementarygeometries",
    "removeduplicaterows", "checkgeopackagemetadata", "autogpkgstart", "autogpkgstop", "eval",
})


def sql_problem(query: object) -> str | None:

    found = _sql_finding(query)
    return found[0] if found else None


def _sql_finding(query: object) -> tuple[str, str, dict] | None:




    text = str(query or "")
    body = _sql_body(text).strip()
    while body.endswith(";"):
        body = body[:-1].strip()
    if not body:
        return "The query is empty.", "", {}
    if ";" in body:
        return "execute_sql runs one statement; separate calls handle more, and only a query runs.", "", {}
    head = body.lstrip("( \t\r\n")
    first = _SQL_WORD.match(head)
    if first is None or first.group(0).lower() not in _SQL_QUERY_STARTS:
        shown = (first.group(0) if first else head[:12]) or "nothing"
        return f"execute_sql runs a query, and this starts with '{shown}'.", "sql_not_a_query", {"starts_with": shown}
    never = tuning.names("sql_never", _SQL_NEVER)
    for word in _SQL_WORD.findall(body):
        if word.lower() in never:
            return (f"'{word}' is not available in execute_sql: it reaches files and database state "
                    "outside the layers being queried. SELECT over the layers works."), "", {}
    return None


def sql_refusal(args: dict) -> dict | None:

    found = _sql_finding(args.get("query") or args.get("sql"))
    if found:
        problem, hint, facts = found
        if hint:
            return _coded_refusal(problem, hint, **facts)
        return {"error": problem, "code": "INVALID_ARGS",
                "suggestion": "one SELECT (or WITH ... SELECT) over the layer names."}
    return None


def paid_algorithm_refusal(args: dict) -> dict | None:








    if str(args.get("algorithm_id") or "").strip() in paid_algorithms():
        return _coded_refusal("This algorithm spends imagery credits and is not run through run_processing.",
                              "paid_algorithm_via_facade", "PERMISSION_DENIED",
                              algorithm_id=str(args.get("algorithm_id") or "").strip())
    return None


def check_call(name: str, args: dict, own_files: frozenset = frozenset()) -> dict:




    if not isinstance(args, dict):
        return {}
    declared = spec(name)



    for checker in (
        lambda: _check_argument_tree(args),
        lambda: _check_extent_order(args, declared is not None and declared.reads_180),
        lambda: _check_expression_functions(name, args),
        lambda: _check_urls(args),
        lambda: declared.argument_check(args) if declared is not None and declared.argument_check else None,
        lambda: check_size(name, args),
    ):
        check = checker()
        if check:
            return check
    _fill_default_target(name, args)
    verdict = _check_paths(name, args, own_files)
    if verdict.get("error"):
        return verdict
    _clamp_limits(args)
    return verdict


class RunBudget:


    def __init__(self, max_steps: int | None = None, max_seconds: float | None = None):



        self.max_steps = max_steps if max_steps is not None else limits.current("RUN_MAX_STEPS")
        self.max_seconds = max_seconds if max_seconds is not None else limits.current("RUN_MAX_SECONDS")
        self.steps = 0
        self.started = time.monotonic()

        self.facts: dict = {}

    def charge(self, poll: bool = False) -> str | None:

        elapsed = time.monotonic() - self.started
        if elapsed > self.max_seconds:
            self.facts = {"hint": "run_budget_spent", "variant": "minutes", "used": int(elapsed // 60),
                          "cap": int(self.max_seconds // 60)}
            return (f"This run has used {int(elapsed // 60)} minutes, over the {int(self.max_seconds // 60)} minute "
                    "cap.")
        if poll:
            return None
        self.steps += 1
        if self.steps > self.max_steps:
            self.facts = {"hint": "run_budget_spent", "variant": "calls", "used": self.steps - 1,
                          "cap": self.max_steps}
            return f"This run has made {self.steps - 1} tool calls, the cap."
        return None
