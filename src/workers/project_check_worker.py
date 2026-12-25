# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import importlib
import json
import os
import re
import sys
import time
import traceback
import types

_MAX_LAYERS = 200
_MAX_LAYOUTS = 20


def _cap(job: dict, key: str, shipped: int) -> int:

    value = job.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return shipped
    return min(value, shipped)


def _write(path: str, value: dict) -> None:
    temporary = path + ".partial"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=True)
        handle.flush()
        os.fsync(handle.fileno())
    for attempt in range(6):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            import time
            time.sleep(0.03 * (2 ** attempt))


def _layout_quality(plugin_root: str):

    packages = {
        "_ai_agent_plugin": [plugin_root],
        "_ai_agent_plugin.src": [os.path.join(plugin_root, "src")],
        "_ai_agent_plugin.src.core": [os.path.join(plugin_root, "src", "core")],
        "_ai_agent_plugin.src.tools": [os.path.join(plugin_root, "src", "tools")],
    }
    for name, paths in packages.items():
        if name not in sys.modules:
            module = types.ModuleType(name)
            module.__path__ = paths
            sys.modules[name] = module
    return importlib.import_module("_ai_agent_plugin.src.tools.layout_quality")


def _source_path(layer) -> str:

    try:
        source = str(layer.source() or "")
    except (AttributeError, RuntimeError):
        return ""
    for separator in ("|layername=", "|layerid=", "|subset="):
        if separator in source:
            source = source.split(separator, 1)[0]
    if source.startswith("ogr:") or "dbname=" in source:
        start = source.find("dbname=")
        if start >= 0:
            rest = source[start + len("dbname="):].strip()
            quote = rest[:1]
            if quote in ("'", '"'):
                end = rest.find(quote, 1)
                return rest[1:end] if end > 0 else rest[1:]
            return rest.split(" ", 1)[0]
    return source


_FILE_PROVIDERS = frozenset({"ogr", "gdal", "delimitedtext", "spatialite", "gpx"})


def _is_local_file_source(provider: str, source: str) -> bool:
    if provider.lower() not in _FILE_PROVIDERS or not source:
        return False
    low = source.lower()
    if "://" in low or low.startswith(("/vsi", "http:", "https:", "memory:", "ogr:")):
        return False
    if "host=" in low or "service=" in low:
        return False
    return os.path.isabs(source)


_DATASOURCE_RE = re.compile(r"<datasource>(.*?)</datasource>", re.DOTALL)
_URL_RE = re.compile(r"(?i)\b(?:https?|ftp)(?:://|%3A%2F%2F)([^/\s'\"&|%?#]+)")


def _share_host(text: str) -> str:

    if len(text) < 3 or text[0] not in "\\/" or text[1] not in "\\/":
        return ""
    if text[:2] == "//" and os.name != "nt":
        return ""
    return re.split(r"[\\/]", text.lstrip("\\/"), maxsplit=1)[0].lower()


def _private_host(host: str) -> bool:
    import ipaddress

    host = host.rsplit("@", 1)[-1].lower()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    host = host.rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return address.is_private or address.is_loopback or address.is_link_local or address.is_reserved


def _unsafe_sources(project_path: str) -> str:







    import html
    import zipfile

    try:
        if zipfile.is_zipfile(project_path):
            with zipfile.ZipFile(project_path) as archive:
                name = next((n for n in archive.namelist() if n.lower().endswith(".qgs")), "")
                text = archive.read(name).decode("utf-8", "replace") if name else ""
        else:
            with open(project_path, "rb") as handle:
                text = handle.read().decode("utf-8", "replace")
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        return f"the project's layer sources could not be read first ({exc})"
    own = _share_host(project_path)
    for raw in _DATASOURCE_RE.findall(text):
        source = html.unescape(raw).strip()
        path = source
        if source.lower().startswith("file:"):


            rest = source[5:]
            if rest.startswith("//") and not rest.startswith("///"):
                path = "//" + rest[2:]
            elif rest.startswith("////"):
                path = "//" + rest.lstrip("/")
            else:
                path = rest.lstrip("/") if re.match(r"/*[A-Za-z]:", rest) else "/" + rest.lstrip("/")
        for part in [path] + re.findall(r"dbname='([^']*)'", path):
            host = _share_host(part.split("|", 1)[0])
            if host and host != own:
                return "a layer source names a network share on another host"
        for host in _URL_RE.findall(source):
            if _private_host(host):
                return "a layer source names an address on this computer or a private network"
    return ""


def _no_layers_flag():

    from qgis.core import Qgis, QgsProject

    kind = getattr(Qgis, "ProjectReadFlag", None)
    flag = getattr(kind, "DontResolveLayers", None) if kind is not None else None
    if flag is None:
        flag = getattr(QgsProject, "FlagDontResolveLayers", None)
    wrapper = getattr(Qgis, "ProjectReadFlags", None) or getattr(QgsProject, "ReadFlags", None)
    if flag is not None and wrapper is not None:
        try:
            flag = wrapper(flag)
        except (TypeError, ValueError):
            pass
    return flag


def _layer_rows(project, limit: int = _MAX_LAYERS, opened: bool = True) -> tuple:



    rows = []
    broken = []
    layers = list(project.mapLayers().values())
    for layer in layers:
        row = {"name": "", "valid": False}
        try:
            row["name"] = str(layer.name() or "")
            if not opened:
                row.update(valid=None, provider=str(layer.providerType() or ""))
                if len(rows) < limit:
                    rows.append(row)
                continue
            row["valid"] = bool(layer.isValid())
            row["provider"] = str(layer.providerType() or "")
            source = _source_path(layer)
            row["source"] = source[-200:]
            if _is_local_file_source(row["provider"], source):
                row["source_found"] = os.path.exists(source)
            if not row["valid"]:

                error = layer.error()
                row["why"] = "" if error.isEmpty() else str(error.summary() or "")[:300]
        except Exception as exc:  # noqa: BLE001
            row["why"] = f"could not be read: {exc}"
        if not row["valid"] or row.get("source_found") is False:
            broken.append(row["name"])
        if len(rows) < limit:
            rows.append(row)
    return rows, broken, len(layers)


def _layout_rows(project, quality, limit: int = _MAX_LAYOUTS) -> tuple:
    rows = []
    manager = project.layoutManager()
    try:
        layouts = list(manager.printLayouts())
    except (AttributeError, RuntimeError):
        return rows, 0
    for layout in layouts[:limit]:
        row = {"name": ""}
        try:
            row["name"] = str(layout.name() or "")
            facts = quality.assess_layout(layout)
            row["status"] = facts.get("status")
            row["pages_mm"] = facts.get("pages_mm") or []
            row["items"] = [{"item": item.get("item"), "type": item.get("type"),
                             "box_mm": item.get("box_mm"), "inside_page": item.get("inside_page"),
                             "status": item.get("status")}
                            for item in (facts.get("items") or [])]
            row["items_outside_page"] = [item.get("item") for item in (facts.get("items") or [])
                                         if item.get("inside_page") is False]
        except Exception as exc:  # noqa: BLE001
            row["status"] = "unknown"
            row["why"] = str(exc)
        rows.append(row)
    return rows, len(layouts)


def _check(job: dict) -> dict:
    from qgis.core import QgsApplication, QgsProject

    application = QgsApplication([], False)
    QgsApplication.initQgis()
    try:
        project = QgsProject.instance()
        started = time.monotonic()



        from qgis.core import QgsSettings

        QgsSettings().setValue("qgis/enableMacros", 0)
        unsafe = _unsafe_sources(job["project_path"])
        flag = _no_layers_flag() if unsafe else None
        if unsafe and flag is None:
            return {"ok": False, "error": f"The project was not opened: {unsafe}, and this QGIS cannot read a "
                                          "project without opening its layers."}
        opened = bool(project.read(job["project_path"], flag) if unsafe else project.read(job["project_path"]))
        elapsed = round(time.monotonic() - started, 2)
        if not opened:
            return {"ok": False, "error": "QGIS could not read the project file.", "read_s": elapsed}
        layers, broken, layer_count = _layer_rows(project, _cap(job, "max_layers", _MAX_LAYERS), opened=not unsafe)
        layouts, layout_count = _layout_rows(project, _layout_quality(job["plugin_root"]),
                                             _cap(job, "max_layouts", _MAX_LAYOUTS))
        return {"ok": True, "read_s": elapsed,
                "title": str(project.title() or ""),
                "crs": str(project.crs().authid() or ""),
                "layer_count": layer_count, "layers": layers, "broken_layers": broken,
                "layout_count": layout_count, "layouts": layouts,
                **({"layers_not_opened": unsafe} if unsafe else {}),

                **({"layers_listed": len(layers)} if len(layers) < layer_count else {}),
                **({"layouts_checked": len(layouts)} if len(layouts) < layout_count else {})}
    finally:
        try:
            QgsApplication.exitQgis()
        except Exception:  # nosec B110
            pass
        del application


def main() -> int:
    job_path, status_path = sys.argv[1], sys.argv[2]
    try:
        with open(job_path, encoding="utf-8") as handle:
            job = json.load(handle)
    except (OSError, ValueError) as exc:
        _write(status_path, {"ok": False, "error": f"the job could not be read: {exc}"})
        return 1
    try:
        _write(status_path, _check(job))
    except BaseException as exc:  # noqa: BLE001
        _write(status_path, {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                             "traceback": traceback.format_exc()[-2000:]})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
