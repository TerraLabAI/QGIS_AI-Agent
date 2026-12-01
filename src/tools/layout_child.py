# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

















from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import threading
import time
import uuid

from qgis.core import QgsProject, QgsSettings

from ..core import tuning
from ..core.host_platform import IS_WINDOWS, remove_quietly, remove_tree, retry_file_op
from ..core.layer_order import write_blocked_by, write_refusal
from ..core.logger import log_warning
from ..core.policy import create_managed_temp_dir
from ..core.snapshot_project import _paths_absolute, _signals_blocked
from .child_python import ended_without_result, python_for_child, start_refused
from .child_python import environment as _environment

_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                       "layout_export_worker.py")



_PROVIDERS = frozenset({"ogr", "gdal", "delimitedtext", "spatialite", "gpx", "wms", "xyzvectortiles",
                        "arcgisvectortileservice", "mbtilesvectortiles", "vtpkvectortiles"})
_FORMATS = frozenset({"pdf", "svg", "png", "jpg", "tif"})


_SETTING_PREFIXES = ("svg/", "proxy/", "qgis/networkAndProxy/")
_POLL_S = 0.2
COPY_FILE = "export.qgs"


def _drawn_layers(layout) -> list | None:

    from qgis.core import QgsLayoutItemMap

    project = QgsProject.instance()
    layers: dict = {}
    for item in layout.items():
        if not isinstance(item, QgsLayoutItemMap):
            continue
        if item.keepLayerSet():
            found = item.layers()
        elif item.followVisibilityPreset():
            found = project.mapThemeCollection().mapThemeVisibleLayers(item.followVisibilityPresetName())
        else:
            found = project.layerTreeRoot().checkedLayers()
        if getattr(item, "dataDefinedProperties", None) is not None:
            from qgis.core import QgsLayoutObject

            properties = item.dataDefinedProperties()
            for key in ("MapLayers", "MapStylePreset"):
                prop = getattr(QgsLayoutObject, key, None)
                if prop is not None and properties.isActive(prop):
                    return None
        for layer in found:
            if layer is not None:
                layers[layer.id()] = layer
    return list(layers.values())


def _travels(layer) -> bool:

    from qgis.core import QgsVectorLayer

    try:
        if not layer.isValid() or layer.providerType() not in _PROVIDERS:
            return False
        source = str(layer.source() or "")
        if "authcfg=" in source or "password=" in source.lower():
            return False
        if isinstance(layer, QgsVectorLayer):
            if layer.isEditable() and layer.isModified():
                return False
            if layer.auxiliaryLayer() is not None:
                return False
        return True
    except (RuntimeError, AttributeError):
        return False


def why_not(args: dict, layout) -> str:


    fmt = str(args.get("format") or os.path.splitext(str(args.get("output_path") or ""))[1][1:]).lower()
    fmt = {"jpeg": "jpg", "tiff": "tif"}.get(fmt, fmt)
    if fmt not in _FORMATS:
        return "format"
    if fmt != "pdf" and (args.get("georeference") or args.get("meters_per_pixel") is not None):
        return "world file"
    if layout is None or getattr(layout, "pageCollection", None) is None:
        return "report"
    if fmt != "pdf" and layout.pageCollection().pageCount() > 1:
        return "pages"
    atlas = getattr(layout, "atlas", None)
    if callable(atlas) and atlas() is not None and atlas().enabled():
        return "atlas"
    from qgis.core import QgsLayoutItemRegistry

    three_d = getattr(QgsLayoutItemRegistry, "Layout3DMap", None)

    if three_d is not None and any(getattr(item, "type", lambda: None)() == three_d for item in layout.items()):
        return "3D map"
    layers = _drawn_layers(layout)
    if layers is None:
        return "map layers by expression"
    for layer in layers:
        if not _travels(layer):
            return f"layer {layer.name()}"
    gone = write_blocked_by(QgsProject.instance())
    if gone is not None:
        return f"layer {gone.name()} lost its file, so the copy cannot be written"
    if not python_for_child():
        return "no QGIS Python"
    return ""


def keep_layers(layout) -> list | None:









    try:
        return _needed_layers(layout)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"layout copy keeps every layer: {exc}")
        return None


def _needed_layers(layout) -> list | None:
    from qgis.core import QgsLayoutItemLegend, QgsVectorLayer

    from .layout_reads import legend_auto_updates

    drawn = _drawn_layers(layout) if layout is not None else None
    if drawn is None:
        return None
    for item in layout.items():
        if isinstance(item, QgsLayoutItemLegend) and legend_auto_updates(item) \
                and not item.legendFilterByMapEnabled():
            return None
    project = QgsProject.instance()
    keep = {layer.id() for layer in drawn}
    for layer in drawn:
        keep.update(dependency.layerId() for dependency in layer.dependencies())
        if isinstance(layer, QgsVectorLayer):
            keep.update(join.joinLayerId() for join in layer.vectorJoins())
            relations = project.relationManager()
            for relation in relations.referencedRelations(layer) + relations.referencingRelations(layer):
                keep.update((relation.referencingLayerId(), relation.referencedLayerId()))
    return sorted(keep)


def separate(args: dict) -> bool:

    if not isinstance(args, dict) or not args.get("layout_name") or not args.get("output_path"):
        return False
    layout = QgsProject.instance().layoutManager().layoutByName(str(args["layout_name"]))
    return not why_not(args, layout)


def write_copy() -> str:






    project = QgsProject.instance()
    refusal = write_refusal(project)
    if refusal:
        raise OSError(refusal)
    folder = create_managed_temp_dir("layout-export-")
    path = os.path.join(folder, COPY_FILE)
    name, dirty = project.fileName() or "", project.isDirty()
    try:
        with _signals_blocked(project), _paths_absolute(project):
            ok = bool(project.write(path))
    finally:
        project.setFileName(name)
        project.setDirty(dirty)
    if not ok:
        raise OSError(project.error() or "QGIS gave no reason")
    return path


SECRET_SETTINGS = ("proxy/proxyUser", "proxy/proxyPassword")
SECRET_SETTINGS_ENV = "QGIS_AI_AGENT_LAYOUT_SETTINGS"  # nosec B105  # pragma: allowlist secret


def settings() -> dict:

    store = QgsSettings()
    return {key: store.value(key) for key in store.allKeys() if key.startswith(_SETTING_PREFIXES)}







SPARE_IDLE_S = 86_400.0
_SPARE: list = []
_SPARE_LOCK = threading.Lock()
_SPARE_OFF = [False]


def _spawn_kwargs() -> dict:
    if IS_WINDOWS:
        return {"creationflags": (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                  | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))}
    return {"start_new_session": True}


def _spare_key(python: str) -> str:
    return json.dumps([python, sorted(_environment(python, "<work>").items())])


def _start_spare(python: str) -> None:

    if _SPARE_OFF[0]:
        return
    with _SPARE_LOCK:
        if _SPARE:
            return
        folder = create_managed_temp_dir("layout-spare-")
        try:
            with open(os.path.join(folder, "worker.log"), "wb") as log_handle:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", _WORKER, "--spare"], cwd=folder, env=_environment(python, folder),
                    stdin=subprocess.PIPE, stdout=log_handle, stderr=subprocess.STDOUT, **_spawn_kwargs())
        except OSError:
            remove_tree(folder)
            return
        _SPARE.append((process, folder, _spare_key(python), time.monotonic()))


def _start_spare_soon(python: str) -> None:
    threading.Thread(target=_start_spare, args=(python,), name="ai-agent-layout-spare", daemon=True).start()


def _end(process, folder: str) -> None:

    if process.poll() is None:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    remove_tree(folder)


def _end_soon(process, folder: str) -> None:
    threading.Thread(target=_end, args=(process, folder), name="ai-agent-layout-spare-end", daemon=True).start()


def _take_spare(python: str):

    with _SPARE_LOCK:
        if not _SPARE:
            return None
        process, folder, key, started = _SPARE.pop()
    if process.poll() is not None:

        _SPARE_OFF[0] = True
        remove_tree(folder)
        return None
    idle_s = tuning.threshold("layout_spare_idle_s", SPARE_IDLE_S, 0.0, SPARE_IDLE_S)
    if time.monotonic() - started > idle_s or key != _spare_key(python):
        _end_soon(process, folder)
        return None
    return process, folder


def shutdown() -> None:

    with _SPARE_LOCK:
        held = list(_SPARE)
        _SPARE.clear()
    for process, folder, _key, _started in held:
        _end_soon(process, folder)


def run(job: dict, stopped, budget_s: float) -> dict:


    started = time.monotonic()
    python = python_for_child()
    folder = os.path.dirname(job["project_path"])
    job_path, status_path, log_path = (os.path.join(folder, name) for name in ("job.json", "status.json",
                                                                               "worker.log"))

    held = {key: job["settings"].pop(key) for key in SECRET_SETTINGS if key in job.get("settings", {})}
    with open(job_path, "w", encoding="utf-8") as handle:
        json.dump(job, handle, ensure_ascii=False)
    process, spare_folder = None, ""
    spare = _take_spare(python)
    if spare is not None:
        process, spare_folder = spare
        try:

            process.stdin.write((json.dumps([job_path, status_path, held]) + "\n").encode("utf-8"))
            process.stdin.close()
            log_path = os.path.join(spare_folder, "worker.log")
        except OSError:
            _end_soon(process, spare_folder)
            process, spare_folder = None, ""
    if process is None:
        environment = _environment(python, folder)
        if held:
            environment[SECRET_SETTINGS_ENV] = json.dumps(held)
        with open(log_path, "wb") as log_handle:
            try:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", _WORKER, job_path, status_path],
                    cwd=folder, env=environment, stdin=subprocess.DEVNULL,
                    stdout=log_handle, stderr=subprocess.STDOUT, **_spawn_kwargs())
            except OSError as exc:

                return {"ok": False, "error": start_refused(exc), "wall_s": round(time.monotonic() - started, 2)}
    _start_spare_soon(python)
    try:
        while process.poll() is None:


            if os.path.exists(status_path):
                break
            if (stopped is not None and stopped()) or time.monotonic() - started > budget_s:
                process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:



                    pass
                return {"ok": False, "stopped": bool(stopped is not None and stopped()),
                        "error": "stopped" if stopped is not None and stopped()
                        else f"no page after {budget_s:.0f} s", "wall_s": round(time.monotonic() - started, 2)}
            time.sleep(_POLL_S)
        try:
            with open(status_path, encoding="utf-8") as handle:
                report = json.load(handle)
        except (OSError, ValueError):
            report = {"ok": False, "error": ended_without_result(process.returncode, log_path, 800)}
    finally:
        if spare_folder:
            _end_soon(process, spare_folder)
    report["wall_s"] = round(time.monotonic() - started, 2)
    report["spare"] = bool(spare_folder)
    return report


def put_in_place(staged: str, output_path: str) -> str:






    import errno
    import shutil


    near = os.path.join(os.path.dirname(output_path) or ".", f".{uuid.uuid4().hex[:8]}.part")
    try:
        try:
            retry_file_op(os.replace, staged, output_path)
            return "renamed"
        except OSError as exc:
            if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                raise
            shutil.copyfile(staged, near)
            retry_file_op(os.replace, near, output_path)
            return "copied"
    except PermissionError:
        retry_file_op(shutil.copyfile, staged, output_path)
        return "written_in_place"
    finally:
        remove_quietly(near)
        remove_quietly(staged)
