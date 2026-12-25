# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


































from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import time

from qgis.core import (
    QgsMapLayer,
    QgsProcessingFeatureSourceDefinition,
    QgsProject,
    QgsSettings,
    QgsTask,
    QgsVectorLayer,
)

from ..core.background import on_any_failure
from ..core.host_platform import IS_WINDOWS, file_error_kind
from ..core.layer_order import extent_known
from ..core.logger import log_warning
from ..core.output_paths import file_stem
from ..core.policy import create_managed_temp_dir
from ..core.qt_compat import enum_member
from . import processing_references, rows_file
from .child_python import ended_without_result, python_for_child, start_refused
from .child_python import environment as _environment
from .processing_paths import _short_path, unsafe_path

_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                       "processing_worker.py")


_PLAIN_TYPES = frozenset({
    "number", "distance", "area", "volume", "duration", "scale", "string", "boolean", "enum",
    "field", "band", "expression", "crs", "extent", "point", "geometry", "range", "matrix",
    "file", "color", "datetime", "aggregates", "fields_mapping", "fieldmapping", "execute_sql",
    "coordinateoperation", "rasteroptions", "alignrasterlayers",
})

_LAYER_TYPES = frozenset({"source", "raster", "multilayer", "mesh", "pointcloud"})
_LAYER_OUTPUTS = frozenset({"outputVector", "outputRaster", "outputLayer", "outputMultilayer",
                            "outputMultilayers",
                            "outputMesh", "outputPointCloud", "outputVectorTile"})
_FILE_PROVIDERS = frozenset({"ogr", "gdal"})
_POLL_S = 0.2
_STOP_GRACE_S = 2.0


def child_capable(alg) -> bool:

    try:
        destinations = set()
        for definition in alg.parameterDefinitions():
            if definition.isDestination():
                destinations.add(definition.name())
            elif definition.type() not in _PLAIN_TYPES | _LAYER_TYPES:
                return False
        if not destinations:
            return False
        return all(output.name() in destinations or output.type() not in _LAYER_OUTPUTS
                   for output in alg.outputDefinitions())
    except Exception:  # noqa: BLE001
        return False


def _layer_source(value):

    if isinstance(value, QgsProcessingFeatureSourceDefinition):
        return _selected_rows(value)
    layer = value if isinstance(value, QgsMapLayer) else None
    if layer is None and isinstance(value, str):
        project = QgsProject.instance()
        layer = project.mapLayer(value)
        if layer is None:
            found = project.mapLayersByName(value)
            layer = found[0] if len(found) == 1 else None
        if layer is None:
            path = value.split("|", 1)[0]
            return value if path.startswith("/vsi") or os.path.exists(path) else None
    if layer is not None and layer.providerType() == "memory":
        return rows_file.of(layer) if rows_file.fits(layer) else None
    if layer is None or not layer.isValid() or layer.providerType() not in _FILE_PROVIDERS:
        return None
    if getattr(layer, "isModified", lambda: False)():
        return None
    source = layer.source()
    path = source.split("|", 1)[0]
    return source if path.startswith("/vsi") or os.path.exists(path) else None


def _boxes(extents: dict) -> dict:

    boxes = {}
    for key, value in extents.items():
        layers = processing_references.named(value) if isinstance(value, str) else []
        if not layers:
            continue
        layer = layers[0]
        box = extent_known(layer)
        if len(layers) > 1 or box is None or not layer.crs().authid():
            raise ValueError(f"the extent of {value} cannot be written out")
        boxes[key] = ",".join(map(repr, (box.xMinimum(), box.xMaximum(), box.yMinimum(), box.yMaximum())))
        boxes[key] += f" [{layer.crs().authid()}]"
    return boxes


def _selected_rows(definition):


    layer = QgsProject.instance().mapLayer(definition.source.staticValue() or "")
    if (not definition.selectedFeaturesOnly or getattr(definition, "filterExpression", "")
            or getattr(definition, "featureLimit", -1) not in (-1, None)
            or int(getattr(definition.flags, "value", definition.flags))
            or not isinstance(layer, QgsVectorLayer) or not layer.isValid() or layer.isModified()):
        return None
    if not rows_file.fits(layer) if layer.providerType() == "memory" else layer.providerType() != "ogr":
        return None
    return rows_file.of(layer, selected=True)


def _plain(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        items = [_plain(item) for item in value]
        return _NOT_PLAIN if any(item is _NOT_PLAIN for item in items) else items
    authid = getattr(value, "authid", None)
    if callable(authid):
        return value.authid() or value.toWkt()
    return _NOT_PLAIN


_NOT_PLAIN = object()


def _settings() -> dict:

    out = {}
    settings = QgsSettings()
    for key in settings.allKeys():
        if not key.startswith("Processing/Configuration/"):
            continue
        value = settings.value(key)
        if isinstance(value, (bool, int, float, str)):
            out[key] = value
    return out


def _plugin_of(alg) -> list[dict]:

    import sys

    provider = alg.provider()
    package = (type(provider).__module__ if provider is not None else "").split(".", 1)[0]
    return [{"package": package}] if hasattr(sys.modules.get(package), "classFactory") else []


def plan(alg, algorithm_id: str, parameters: dict, context) -> dict | None:

    if hasattr(alg, "childAlgorithms") or not child_capable(alg):
        return None
    job_parameters, rows = {}, {}
    try:
        destinations = {definition.name() for definition in alg.parameterDefinitions() if definition.isDestination()}
        extents = {key for key, kind in processing_references.input_kinds(alg).items() if kind == "extent"}
        if processing_references.in_text(alg, algorithm_id, parameters, destinations | extents)[0]:
            return None
        parameters = {**parameters, **_boxes({key: parameters[key] for key in extents & set(parameters)})}
        for definition in alg.parameterDefinitions():
            name = definition.name()
            if name not in parameters:
                continue
            value = parameters[name]
            if definition.isDestination():
                if not isinstance(value, str) or not value or value.startswith("memory:"):
                    return None
                job_parameters[name] = value
            elif definition.type() in _LAYER_TYPES and value not in (None, ""):
                items = value if isinstance(value, (list, tuple)) else [value]
                sources = [_layer_source(item) for item in items]
                if any(source is None for source in sources):
                    return None
                for index, source in enumerate(sources):
                    if isinstance(source, dict):

                        stem = file_stem(source["name"], "rows")
                        stem = f"rows{len(rows)}" if unsafe_path(stem) or not stem.isascii() else stem
                        sources[index] = f"{len(rows)}/{stem}.fgb"
                        rows[sources[index]] = source
                job_parameters[name] = sources if isinstance(value, (list, tuple)) else sources[0]
            else:
                plain = _plain(value)
                if plain is _NOT_PLAIN:
                    return None
                job_parameters[name] = plain
        project = QgsProject.instance()
        provider = alg.provider()
        return {
            "algorithm_id": algorithm_id,
            "provider_id": provider.id() if provider is not None else "",
            "parameters": job_parameters,
            "rows": rows,
            "plugins": _plugin_of(alg),
            "settings": _settings(),
            "project": {"crs": project.crs().authid() or project.crs().toWkt(),
                        "ellipsoid": project.ellipsoid()},
            "invalid_geometry_check": int(getattr(context.invalidGeometryCheck(), "value",
                                                  context.invalidGeometryCheck())),
        }
    except Exception as exc:  # noqa: BLE001
        log_warning(f"{algorithm_id}: not handed to a separate QGIS: {exc}")
        return None


def _end(process) -> None:

    if process.poll() is not None:
        return
    if IS_WINDOWS:
        system_root = os.environ.get("SYSTEMROOT", "C:\\Windows")
        taskkill = os.path.join(system_root, "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(process.pid)],  # nosec B603
                           capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            log_warning(f"Processing child tree not ended by taskkill: {exc}")
    else:
        import signal

        for sig, wait in ((signal.SIGTERM, _STOP_GRACE_S), (signal.SIGKILL, 2.0)):
            try:
                os.killpg(process.pid, sig)
            except OSError:
                break
            try:
                process.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                continue
    try:
        process.kill()
        process.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def _safe_spelling(folder: str) -> str:











    if unsafe_path(folder):
        short = _short_path(folder)
        if short and not unsafe_path(short):
            return short
    return folder


class ChildRun(QgsTask):






    def __init__(self, description: str, job: dict, done):
        super().__init__(description, enum_member(QgsTask, "Flag", "CanCancel"))
        self.job, self.done, self.report = job, done, {}

    def run(self) -> bool:  # noqa: D401

        def failed(exc):
            kind, _ = file_error_kind(exc)
            self.report.update(ok=False, error=f"Separate QGIS processing failed ({kind}).")

        with on_any_failure(failed):
            return self._run()
        return False

    def _run(self) -> bool:
        started = time.monotonic()
        rows = self.job.pop("rows", None)
        work_dir = create_managed_temp_dir("processing-child")
        self.report["work_dir"] = work_dir
        why = self._write_rows(rows, work_dir) if rows else ""
        if why:
            self.report = {"ok": False, "unavailable": not self.isCanceled(), "work_dir": work_dir,
                           "error": f"The rows of an input were not written for the separate QGIS: {why}"}
            return False
        python = python_for_child()
        if not python:

            self.report = {"ok": False, "unavailable": True, "parameters": self.job["parameters"],
                           "error": "The Python interpreter shipped with QGIS cannot be started, "
                                    "so no separate QGIS could run the algorithm.", "work_dir": work_dir}
            return False
        safe = _safe_spelling(work_dir)
        if safe != work_dir:
            self.job = {**self.job, "temp_folder": safe}
        paths = {name: os.path.join(work_dir, name) for name in ("job.json", "status.json", "progress.txt",
                                                                  "worker.log")}
        with open(paths["job.json"], "w", encoding="utf-8") as handle:
            json.dump(self.job, handle, ensure_ascii=False)
        kwargs = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                       | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        else:
            kwargs["start_new_session"] = True
        with open(paths["worker.log"], "wb") as log_handle:
            try:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", _WORKER, paths["job.json"], paths["status.json"], paths["progress.txt"]],
                    cwd=safe, env=_environment(python, safe), stdin=subprocess.DEVNULL,
                    stdout=log_handle, stderr=subprocess.STDOUT, **kwargs)
            except OSError as exc:
                self.report = {"ok": False, "unavailable": True, "parameters": self.job["parameters"],
                               "error": start_refused(exc), "work_dir": work_dir}
                return False
            try:
                while process.poll() is None:
                    if self.isCanceled():
                        self.report = {"ok": False, "error": "Stopped.", "work_dir": work_dir}
                        return False
                    try:
                        with open(paths["progress.txt"], encoding="utf-8") as handle:

                            self.setProgress(min(100.0, max(0.0, float(handle.read() or 0))))
                    except (OSError, ValueError):
                        pass
                    time.sleep(_POLL_S)
            finally:
                _end(process)
        try:
            with open(paths["status.json"], encoding="utf-8") as handle:
                report = json.load(handle)
                if not isinstance(report, dict):
                    raise ValueError("Invalid child report")
                self.report = report
        except (OSError, ValueError):
            self.report = {"ok": False, "error": ended_without_result(process.returncode, paths["worker.log"], 1500)}
        if self.report.get("unavailable"):
            self.report["parameters"] = self.job["parameters"]
        self.report["wall_s"] = round(time.monotonic() - started, 2)
        self.report["work_dir"] = work_dir
        return bool(self.report.get("ok"))

    def _write_rows(self, rows: dict, work_dir: str) -> str:

        paths = {}
        for name, item in rows.items():
            paths[name] = os.path.join(work_dir, *name.split("/"))
            os.makedirs(os.path.dirname(paths[name]), exist_ok=True)
            why = rows_file.write(item, paths[name], self.isCanceled)
            if why:
                return why

        def placed(value):
            if isinstance(value, list):
                return [placed(entry) for entry in value]
            return paths.get(value, value) if isinstance(value, str) else value

        self.job = {**self.job, "parameters": {key: placed(value) for key, value in self.job["parameters"].items()}}
        return ""

    def finished(self, result: bool) -> None:
        try:
            self.done(bool(result), self.report)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Processing child result not handled: {exc}")
