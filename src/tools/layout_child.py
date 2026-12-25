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

from ..core import tuning, vsi
from ..core.host_platform import IS_WINDOWS, remove_quietly, remove_tree, retry_file_op
from ..core.layer_order import write_blocked_by, write_refusal
from ..core.logger import log_warning
from ..core.policy import create_managed_temp_dir
from ..core.snapshot_project import (
    _paths_absolute,
    _signals_blocked,
    copy_due,
    drop_copy,
    project_document,
    put_file_name,
    settle,
    write_soon,
)
from . import rows_file
from .child_python import SpareChild, ended_without_result, python_for_child, start_refused
from .child_python import environment as _environment

PHASE_SUFFIX = ".phase"
_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                       "layout_export_worker.py")



_PROVIDERS = frozenset({"ogr", "gdal", "delimitedtext", "spatialite", "gpx", "wms", "arcgismapserver", "xyzvectortiles",
                        "arcgisvectortileservice", "mbtilesvectortiles", "vtpkvectortiles"})
_FORMATS = frozenset({"pdf", "svg", "png", "jpg", "tif"})


_SETTING_PREFIXES = ("svg/", "proxy/", "qgis/networkAndProxy/")
_POLL_S = 0.2
COPY_FILE = "export.qgs"


def _drawn_layers(layout) -> list | None:

    from qgis.core import QgsLayoutItemAttributeTable, QgsLayoutItemMap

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

    for table in layout.multiFrames():
        if isinstance(table, QgsLayoutItemAttributeTable):
            layer = table.vectorLayer()
            if layer is not None:
                layers[layer.id()] = layer
    return list(layers.values())





_MEMORY: dict[str, dict] = {}


_UNDRAWN_MEMORY_ROWS = 200_000


def _memory_rows() -> dict:

    from qgis.core import QgsVectorLayer

    return {layer_id: rows_file.of(layer) if rows_file.fits(layer) else None
            for layer_id, layer in QgsProject.instance().mapLayers().items()
            if isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory"}


def _store_memory(job: dict, stopped) -> str:


    held = _MEMORY.get(job["project_path"]) or {}
    keep = job.get("keep_layers")
    folder = os.path.dirname(job["project_path"])
    stored, unwritten = {}, []
    for number, (layer_id, item) in enumerate(list(held.items())):
        drawn = keep is None or layer_id in keep
        if item is None:
            if drawn and keep is not None:
                return "a memory layer of the page has no file form"
            continue
        if isinstance(item, dict):
            if not drawn and item["count"] > _UNDRAWN_MEMORY_ROWS:
                unwritten.append(layer_id)
                continue
            path = os.path.join(folder, f"m{number}.gpkg")
            why = rows_file.write(item, path, stopped)
            if why:
                return f"a memory layer could not be written beside the copy: {why[:200]}"
            held[layer_id] = item = path
        stored[layer_id] = f"{item}|layername=rows"
    if stored or unwritten:
        job["stored"], job["unwritten"] = stored, unwritten
    return ""


def _travels(layer) -> bool:

    from qgis.core import QgsAnnotationLayer, QgsVectorLayer

    try:
        if isinstance(layer, QgsAnnotationLayer):
            return True
        if isinstance(layer, QgsVectorLayer) and layer.providerType() == "memory":
            return layer.auxiliaryLayer() is None and rows_file.fits(layer)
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


def _why_not_common(layout) -> str:

    if layout is None or getattr(layout, "pageCollection", None) is None:
        return "report"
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
    if _FAILED_BEFORE_PAGE[0] >= _OFF_AFTER:
        return "the separate QGIS failed twice before drawing a page"
    return ""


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
    return _why_not_common(layout)


def why_not_atlas(args: dict, layout) -> str:


    fmt = str(args.get("format") or "pdf").lower()
    if fmt not in _FORMATS:
        return "format"
    common = _why_not_common(layout)
    if common:
        return common
    atlas_fn = getattr(layout, "atlas", None)
    atlas = atlas_fn() if callable(atlas_fn) else None
    coverage = atlas.coverageLayer() if atlas is not None and atlas.enabled() else None
    if coverage is None:
        return "no atlas"
    if not _travels(coverage):
        return f"layer {coverage.name()}"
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
    atlas_fn = getattr(layout, "atlas", None)
    atlas = atlas_fn() if callable(atlas_fn) else None
    if atlas is not None and atlas.enabled() and atlas.coverageLayer() is not None:
        drawn.append(atlas.coverageLayer())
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


def separate_atlas(args: dict) -> bool:

    if not isinstance(args, dict) or not args.get("layout_name") or not args.get("output_path"):
        return False
    layout = QgsProject.instance().layoutManager().layoutByName(str(args["layout_name"]))
    return not why_not_atlas(args, layout)


def write_copy() -> str:











    project = QgsProject.instance()
    refusal = write_refusal(project)
    if refusal:
        raise OSError(refusal)
    folder = create_managed_temp_dir("layout-export-")
    path = os.path.join(folder, COPY_FILE)
    name, dirty = project.fileName() or "", project.isDirty()
    ok = False
    try:
        with _signals_blocked(project), _paths_absolute(project):
            try:
                held = [project_document(project, path)]
                if held[0] is not None:
                    write_soon(held, path)
                    ok = True
            except Exception as exc:  # noqa: BLE001
                log_warning(f"layout copy not taken from document, saved by QGIS instead: {exc}")
                drop_copy(path)
                remove_quietly(path + "~")
                if os.path.isdir(path):
                    try:
                        retry_file_op(os.rmdir, path)
                    except OSError:

                        path = os.path.join(folder, "export_fallback.qgs")
                elif os.path.isfile(path):
                    remove_quietly(path)
            if not ok:
                ok = bool(project.write(path))
    finally:
        put_file_name(project, name)
        project.setDirty(dirty)
    if not ok:
        remove_tree(folder)
        raise OSError(project.error() or "QGIS gave no reason")
    for old in [copy for copy in _MEMORY if not os.path.exists(copy) and not copy_due(copy)]:
        del _MEMORY[old]
    _MEMORY[path] = _memory_rows()
    return path


SECRET_SETTINGS = ("proxy/proxyUser", "proxy/proxyPassword")
SECRET_SETTINGS_ENV = "QGIS_AI_AGENT_LAYOUT_SETTINGS"  # nosec B105  # pragma: allowlist secret


def settings() -> dict:

    store = QgsSettings()
    result: dict = {}
    for prefix in _SETTING_PREFIXES:
        group = prefix.rstrip("/")
        store.beginGroup(group)
        try:
            for key in store.allKeys():
                result[f"{group}/{key}"] = store.value(key)
        finally:
            store.endGroup()
    return result







SPARE_IDLE_S = 86_400.0
_CHILD = SpareChild("ai-agent-layout-spare")
_SPARE_OFF = [False]





_FAILED_BEFORE_PAGE = [0]
_OFF_AFTER = 2


def _spawn_kwargs() -> dict:
    if IS_WINDOWS:
        return {"creationflags": (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                  | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))}
    return {"start_new_session": True}


def _spare_key(python: str) -> str:
    return json.dumps([python, sorted(_environment(python, "<work>").items())])


def _start_spare_soon(python: str, generation=None) -> None:
    def create(ticket):
        if _SPARE_OFF[0]:
            return None
        interpreter = python or python_for_child()
        if not interpreter or ticket is not _CHILD.generation:
            return None
        key = _spare_key(interpreter)
        folder = create_managed_temp_dir("layout-spare-")
        try:
            with open(os.path.join(folder, "worker.log"), "wb") as log_handle:
                process = subprocess.Popen(  # nosec B603
                    [interpreter, "-s", _WORKER, "--spare"], cwd=folder, env=_environment(interpreter, folder),
                    stdin=subprocess.PIPE, stdout=log_handle, stderr=subprocess.STDOUT, **_spawn_kwargs())
        except OSError:
            remove_tree(folder)
            return None
        return process, folder, key, time.monotonic()

    _CHILD.start(create, _end, generation=generation)


def warm_spare() -> None:

    if _SPARE_OFF[0]:
        return
    try:
        from qgis.utils import iface
        if iface is None:
            return
    except Exception:  # nosec B110
        return
    _start_spare_soon("")


def _stop_child(process) -> bool:

    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return process.poll() is not None
    return True


def _end(process, folder: str, *, wait: bool = True) -> None:

    try:
        process.stdin.close()
    except (OSError, ValueError):
        pass
    if not wait:
        return
    if process.poll() is None:
        try:
            process.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            if not _stop_child(process):
                return
    if process.poll() is not None:
        remove_tree(folder)


def _end_soon(process, folder: str) -> None:
    try:
        threading.Thread(target=_end, args=(process, folder), name="ai-agent-layout-spare-end", daemon=True).start()
    except (RuntimeError, OSError):

        _end(process, folder, wait=False)


def _take_spare(python: str, generation=None):

    spare = _CHILD.take(generation=generation)
    if spare is None:
        return None
    process, folder, key, started = spare
    if process.poll() is not None:

        _SPARE_OFF[0] = True
        _end(process, folder)
        return None
    idle_s = tuning.threshold("layout_spare_idle_s", SPARE_IDLE_S, 0.0, SPARE_IDLE_S)
    if time.monotonic() - started > idle_s or key != _spare_key(python):
        _end_soon(process, folder)
        return None
    return process, folder


def shutdown() -> None:

    spare = _CHILD.take(shutdown=True)
    if spare is not None:
        _end_soon(spare[0], spare[1])


def _phase_of(status_path: str) -> str:

    try:
        with open(status_path + PHASE_SUFFIX, encoding="utf-8") as handle:
            return handle.read().strip() or "start"
    except OSError:
        return "start"


def _failed_before_page(why: str) -> None:


    _FAILED_BEFORE_PAGE[0] += 1
    if _FAILED_BEFORE_PAGE[0] >= _OFF_AFTER:
        _SPARE_OFF[0] = True
        log_warning(f"Pages are drawn in this QGIS from now on: the separate QGIS failed "
                    f"{_FAILED_BEFORE_PAGE[0]} times before a page ({why[:200]})")


def run(job: dict, stopped, budget_s: float) -> dict:


    generation = _CHILD.generation
    started = time.monotonic()
    python = python_for_child()
    folder = os.path.dirname(job["project_path"])
    settle(job["project_path"])
    if copy_due(job["project_path"]):
        drop_copy(job["project_path"])
        return {"ok": False, "error": "the disk refused the project copy",
                "wall_s": round(time.monotonic() - started, 2)}
    why = _store_memory(job, stopped)
    if why:
        return {"ok": False, "stopped": bool(stopped is not None and stopped()), "error": why,
                "wall_s": round(time.monotonic() - started, 2)}
    rows_s = round(time.monotonic() - started, 2)
    started = time.monotonic()


    request = os.path.join(folder, uuid.uuid4().hex[:12])
    job_path, status_path, log_path = request + ".job", request + ".json", request + ".log"

    held = {key: job["settings"].pop(key) for key in SECRET_SETTINGS if key in job.get("settings", {})}
    job["gdal"] = vsi.child_options()
    with open(job_path, "w", encoding="utf-8") as handle:
        json.dump(job, handle, ensure_ascii=False)
    process, spare_folder = None, ""
    spare = _take_spare(python, generation)
    if spare is not None:
        process, spare_folder = spare
        try:

            process.stdin.write((json.dumps([job_path, status_path, held]) + "\n").encode("utf-8"))
            process.stdin.close()
            log_path = os.path.join(spare_folder, "worker.log")
        except OSError:
            _end_soon(process, spare_folder)
            process, spare_folder = None, ""
        except (ValueError, TypeError):
            _end_soon(process, spare_folder)
            raise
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
    _start_spare_soon(python, generation)
    try:
        while process.poll() is None:


            if os.path.exists(status_path):
                break
            was_stopped = bool(stopped is not None and stopped())
            if was_stopped or time.monotonic() - started > budget_s:
                _stop_child(process)
                phase = _phase_of(status_path)
                if not was_stopped and phase != "draw":



                    _failed_before_page(f"no page after {budget_s:.0f} s, phase {phase}")
                return {"ok": False, "stopped": was_stopped, "timed_out": not was_stopped, "phase": phase,
                        "error": "stopped" if was_stopped
                        else f"no page after {budget_s:.0f} s", "wall_s": round(time.monotonic() - started, 2)}
            time.sleep(_POLL_S)
        phase = _phase_of(status_path)
        try:
            with open(status_path, encoding="utf-8") as handle:
                report = json.load(handle)
                if not isinstance(report, dict) or type(report.get("ok")) is not bool:
                    raise ValueError("Invalid layout worker status")
                if report["ok"] and not job.get("page_image") and type(report.get("result")) is not int:
                    raise ValueError("Missing layout export result")
        except (OSError, ValueError):
            rc = process.returncode



            report = {"ok": False, "exit_code": rc, "phase": phase,
                      "error": ended_without_result(rc, log_path, 800) + f" Phase: {phase}."}
            if phase == "draw":
                report["crashed"] = True
        if report.get("ok"):
            _FAILED_BEFORE_PAGE[0] = 0
        elif ("exit_code" in report and phase != "draw") or ("trace" in report and phase == "start"):
            _failed_before_page(str(report.get("error")))
    finally:
        if spare_folder:
            _end_soon(process, spare_folder)
    report["wall_s"] = round(time.monotonic() - started, 2)
    if job.get("stored"):
        report["rows_s"] = rows_s
    report["spare"] = bool(spare_folder)
    return report


def put_in_place(staged: str, output_path: str) -> str:






    import errno
    import shutil

    near = None
    moved = False
    try:
        try:
            retry_file_op(os.replace, staged, output_path)
            moved = True
            return "renamed"
        except OSError as exc:
            if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                raise
            import tempfile


            fd, near = tempfile.mkstemp(prefix=".", suffix=".part", dir=os.path.dirname(output_path) or ".")
            os.close(fd)
            shutil.copyfile(staged, near)
            retry_file_op(os.replace, near, output_path)
            near = None
            return "copied"
    except PermissionError:
        retry_file_op(shutil.copyfile, staged, output_path)
        return "written_in_place"
    finally:
        if near is not None:
            remove_quietly(near)
        if not moved:
            remove_quietly(staged)
