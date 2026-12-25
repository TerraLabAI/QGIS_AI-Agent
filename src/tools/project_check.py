# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import time

from ..core import net, tuning
from ..core.background import run_on_main_thread
from ..core.host_platform import IS_WINDOWS
from ..core.policy import create_managed_temp_dir
from ..core.project_identity import open_project_file
from ..core.security import validate_path
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from .child_python import _child_environment, _qgis_python, _tail, read_json, start_refused

_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_WORKER = os.path.join(_PLUGIN_ROOT, "src", "workers", "project_check_worker.py")



_MAX_SECONDS = 180


def _verdict(report: dict, path: str) -> dict:

    broken = list(report.get("broken_layers") or ())
    outside = [item for layout in report.get("layouts") or ()
               for item in (layout.get("items_outside_page") or ())]
    out = {"project": path, "reopened": True, **{key: value for key, value in report.items()
                                                 if key != "ok"}}
    not_opened = str(report.get("layers_not_opened") or "")
    if not_opened:


        out["verdict"] = "not_checked"
        out["note"] = (f"Reopened in a separate QGIS without opening its layers, since {not_opened}: "
                       f"{report.get('layer_count', 0)} layer(s) not checked, "
                       f"{report.get('layout_count', 0)} layout(s).")
        out["note_hint"] = "project_layers_not_opened"
    elif broken:
        out["verdict"] = "problem"
        names = [str(name) for name in broken[:6]]
        out["note"] = "Reopened in a separate QGIS, and " + ", ".join(names) + " did not come back."
        out["note_hint"] = "project_layers_missing"
        out["layers"] = names
    elif outside:
        out["verdict"] = "problem"
        out["note"] = ("Every layer came back, but " + ", ".join(str(item) for item in outside[:6])
                       + " sits off the page in a layout and is cut on export.")
    else:
        out["verdict"] = "ok"
        out["note"] = (f"Reopened in a separate QGIS: {report.get('layer_count', 0)} layer(s) valid with "
                       f"their sources found, {report.get('layout_count', 0)} layout(s). The user will "
                       "see this project as it is now.")
    return out


def _run_child(path: str, stopped, python_executable: str) -> dict:
    work_dir = create_managed_temp_dir("projectcheck-")
    job_path = os.path.join(work_dir, "job.json")
    status_path = os.path.join(work_dir, "status.json")
    log_path = os.path.join(work_dir, "worker.log")
    try:
        with open(job_path, "w", encoding="utf-8") as handle:


            json.dump({"project_path": path, "plugin_root": _PLUGIN_ROOT,
                       "max_layers": tuning.ceiling("project_check_max_layers", 200, 20),
                       "max_layouts": tuning.ceiling("project_check_max_layouts", 20, 2)},
                      handle, ensure_ascii=False)

        if not python_executable:
            return tool_error(
                "The Python interpreter shipped with QGIS could not be found, so the saved project "
                "cannot be opened anywhere else.",
                "QGIS_PYTHON_NOT_FOUND", hint="project_check_no_python")
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} \
            if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW") else {}
        started = time.monotonic()
        process = None
        try:
            with open(log_path, "wb") as log_handle:
                try:
                    process = subprocess.Popen(  # nosec B603
                        [python_executable, "-s", _WORKER, job_path, status_path],
                        cwd=work_dir,
                        env=_child_environment(python_executable, work_dir),
                        stdin=subprocess.DEVNULL,
                        stdout=log_handle,
                        stderr=subprocess.STDOUT,
                        **kwargs,
                    )
                except OSError as exc:
                    return tool_error(
                        f"{start_refused(exc)} The saved project cannot be opened anywhere else.",
                        "QGIS_PYTHON_NOT_FOUND", hint="project_check_no_python")
                while process.poll() is None:
                    if stopped is not None and stopped():
                        process.terminate()
                        return tool_error("The check was stopped.", "CANCELLED")
                    if time.monotonic() - started > _MAX_SECONDS:
                        process.terminate()
                        return tool_error(
                            f"The separate QGIS did not finish reading the project in {_MAX_SECONDS} s.",
                            "TIMEOUT", hint="project_check_timeout", seconds=_MAX_SECONDS)
                    time.sleep(0.2)
        finally:
            if process is not None and process.poll() is None:
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass

        report = read_json(status_path)
        if not report.get("ok"):
            detail = str(report.get("error") or _tail(log_path) or "no result was reported")


            return tool_error(
                f"A separate QGIS could not reopen {os.path.basename(path)}: {detail}",
                "PROJECT_DOES_NOT_REOPEN", hint="project_does_not_reopen", file=os.path.basename(path))
        return _verdict(report, path)
    finally:
        from ..core.host_platform import remove_tree
        remove_tree(work_dir)


def _check_saved_project(args: dict) -> dict:


    path = str(args.get("path") or "").strip()
    if not path:
        path = run_on_main_thread(open_project_file, timeout=10)
        if not path:
            return tool_error(
                "This QGIS has no saved project to reopen.", "INVALID_ARGS", hint="no_saved_project")
    path_error = validate_path(path)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")
    if not os.path.isfile(path):
        return tool_error(f"No project file at {path}.", "INVALID_ARGS", hint="project_file_missing", path=path)

    python_executable = run_on_main_thread(_qgis_python, timeout=10)
    return _run_child(path, net.current_cancel_check(), python_executable)


def register_project_check_tools(registry: ToolRegistry) -> None:
    registry.register(Tool(
        name="check_saved_project",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
            },
            "required": [],
        },
        handler=_check_saved_project,
        background=True,
    ))
