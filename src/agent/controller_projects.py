# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import os
import unicodedata

from qgis.PyQt.QtCore import QTimer

from ..core import layer_removed, security
from ..core.checkpoints import _in_snapshots
from ..core.logger import log, log_warning
from ..core.project_identity import open_project_file, writing_copy
from ..core.protocol import CANCEL_PROJECT_CLOSED, RunStatus
from ..core.qt_compat import qt_deleted
from ..core.security import warm_layer_roots
from ..core.snapshot import changed_layer_items
from .controller_shared import later, tr

HANDOFF_PROMPT_VAR = "terralab_handoff_prompt"
HANDOFF_PROMPT_MAX_CHARS = 600


def sanitize_handoff_prompt(raw: object) -> str:






    if not isinstance(raw, str) or not raw:
        return ""
    chars: list[str] = []
    for ch in raw:
        if ch in ("\r", "\n", "\t"):
            chars.append(" ")
            continue
        code = ord(ch)
        if code < 32 or code == 127:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs"):
            continue
        chars.append(ch)
    cleaned = " ".join("".join(chars).split())
    if len(cleaned) > HANDOFF_PROMPT_MAX_CHARS:
        cleaned = cleaned[:HANDOFF_PROMPT_MAX_CHARS].rstrip()
    return cleaned


def read_handoff_prompt(project) -> str:

    if project is None:
        return ""
    try:
        variables = project.customVariables()
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(variables, dict):
        return ""
    return sanitize_handoff_prompt(variables.get(HANDOFF_PROMPT_VAR))


class _ControllerProjects:
    def _watch_project(self) -> None:

        try:
            from qgis.core import QgsProject
            project = QgsProject.instance()
            def refresh(*_) -> None:
                self._panel_call("set_threads", self._store.list_threads(), open_project_file())



            self._project_connections = [
                (project.readProject, refresh),
                (project.projectSaved, refresh),
                (project.projectSaved, self._on_project_saved),
                (project.cleared, refresh),
                (project.cleared, self._on_project_cleared),
                (project.readProject, self._on_project_read),
                (project.layersAdded, self._schedule_scratch_marks),
                (project.layersRemoved, self._schedule_scratch_marks),
                (project.layersAdded, _warm_layer_roots),
                (project.layerTreeRoot().addedChildren, self._schedule_scratch_marks),
                (project.layerTreeRoot().willRemoveChildren, self._before_tree_removal),
                (project.layersWillBeRemoved, self._on_layers_removing),
            ]
            if hasattr(project, "aboutToBeCleared"):
                self._project_connections.append((project.aboutToBeCleared, layer_removed.on_clearing))
            for signal, slot in self._project_connections:
                signal.connect(slot)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Project watch failed: {exc}")
        security.on_grants_changed(self._store_folder_grants)
        self._load_folder_grants()

    def _unwatch_project(self) -> None:


        for signal, slot in self._project_connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._project_connections = []
        if getattr(self, "_marks_timer", None) is not None:
            self._marks_timer.stop()
        self._clear_scratch_marks()
        security.on_grants_changed(None)

    def _on_layers_removing(self, items) -> None:
        run = self._run
        by_run = bool(run is not None and self._executor.main_call_in_flight(run["run_id"]))
        try:
            layer_removed.on_removing(items, by_run)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layer removal not measured: {exc}")

    def _on_project_read(self, *_args) -> None:






        self._executor.history.project_opened()
        if not self._own_read():
            self._load_folder_grants()
        self._on_project_opened(*_args)
        if not self._own_read():
            self._offer_handoff_prompt()
        if self._executor.history.interrupted_restore() is not None:
            self.notice.emit("warning", tr(
                "QGIS closed mid-restore: some files are at that step, others not. Go back to it again in Map history "
                "to finish; those files may show as your changes."))

    def _on_project_cleared(self, *_args) -> None:








        if self._restoring:
            return
        if not self._own_read():
            self._handoff_offered_key = None
            self._load_folder_grants("")
            security.forget_thread_roots()
            self._executor.forget_chat_answers()
            self._drop_folder_ask()
        run = self._run
        if run is not None and self._executor.main_call_in_flight(run["run_id"]):
            return

        self._executor.drop_pending_after()
        self._executor.history.project_replaced()
        if run is None:
            return
        run_id = run["run_id"]
        log_warning(f"Run {run_id[:8]}: the project was closed mid-run, ending the run")
        try:
            self._runs.stop(run_id)
            self._session.send_cancel(run_id, CANCEL_PROJECT_CLOSED)
            self._executor.project_replaced(run_id)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Run {run_id[:8]}: a step of ending it on project close failed: {exc}")
        self._note_stop("PROJECT_CLOSED")
        self._finish_run(run_id, RunStatus.CANCELLED,
                         tr("Stopped: the project this run worked on was closed."), {}, None)
        self.notice.emit("warning", tr("The AI Agent run stopped because its project was closed."))

    def _own_read(self) -> bool:


        return bool(self._restoring or self._executor.history.restore_running)

    def _offer_handoff_prompt(self, project=None) -> bool:






        if self._own_read():
            return False
        if project is None:
            try:
                from qgis.core import QgsProject

                project = QgsProject.instance()
            except Exception:  # noqa: BLE001
                return False
        prompt = read_handoff_prompt(project)
        if not prompt:
            return False
        try:
            raw_path = str(project.fileName() or "") if project is not None else ""
        except Exception:  # noqa: BLE001
            raw_path = ""
        norm_path = os.path.normcase(os.path.normpath(raw_path)) if raw_path else ""
        if norm_path and _in_snapshots(raw_path):
            return False
        dedup_key = (norm_path, prompt)
        if getattr(self, "_handoff_offered_key", None) == dedup_key:
            return False
        self._handoff_offered_key = dedup_key
        self._panel_call("prefill_handoff_prompt", prompt)
        return True

    def _load_folder_grants(self, path: str | None = None) -> None:


        path = open_project_file() if path is None else path
        if path and _in_snapshots(path):
            return
        security.set_folder_grants(self._settings.folder_grants(path) if path else [])
        self._panel_call("set_folder_grants", security.folder_grants())

    def _store_folder_grants(self) -> None:


        path = open_project_file()
        if path and not _in_snapshots(path):
            self._settings.set_folder_grants(path, security.folder_grants())
        self._panel_call("set_folder_grants", security.folder_grants())

    def _on_project_saved(self, *_args) -> None:


        self._executor.history.project_saved()
        if getattr(self, "_storing_layers", False) or self._restoring or writing_copy():
            return

        path = open_project_file()
        if not path or _in_snapshots(path):
            return


        self._store_folder_grants()
        thread_id = self._thread_id
        if thread_id:
            security.thread_roots_saved_as(
                path, lambda roots: self._store.set_layer_roots(thread_id, roots, path))
        if self._run is not None:

            self._executor.durable_after_run = True
            return

        later(self, 0, self._store_agent_layers)

    def _store_agent_layers(self, save: bool = True) -> None:








        from qgis.core import QgsProject

        from ..tools.persist_tools import agent_layers_made_durable

        self._storing_layers = True
        try:
            stored = agent_layers_made_durable(QgsProject.instance(), save=save, busy=self._runs.busy)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Agent layers not stored beside the project: {exc}")
            stored = {}
        finally:
            self._storing_layers = False
        if stored:
            log(f"Storing {len(stored.get('layers') or [])} agent layers in {stored.get('gpkg_path')}")
        self._schedule_scratch_marks()


    def _schedule_scratch_marks(self, *_args) -> None:

        timer = getattr(self, "_marks_timer", None)
        if timer is None:
            timer = self._marks_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(200)
            timer.timeout.connect(self._refresh_scratch_marks)
        timer.start()

    def _before_tree_removal(self, *_args) -> None:


        if getattr(self, "_scratch_marks", None):
            self._clear_scratch_marks()
            self._schedule_scratch_marks()

    def _clear_scratch_marks(self, keep=()) -> None:
        marks, self._scratch_marks = getattr(self, "_scratch_marks", []), []
        if not marks:
            return
        from qgis.core import QgsProject

        pending = {}
        for layer_id, indicator in marks:
            if qt_deleted(indicator):
                continue
            if layer_id in keep:
                self._scratch_marks.append((layer_id, indicator))
            else:
                pending[layer_id] = indicator
        view = _layer_tree_view()
        if not pending or view is None:
            return


        try:
            detached = set()
            for node in QgsProject.instance().layerTreeRoot().findLayers():
                layer_id = node.layerId()
                if layer_id in pending:
                    view.removeIndicator(node, pending[layer_id])
                    detached.add(layer_id)
            for layer_id in detached:
                pending[layer_id].deleteLater()
        except (RuntimeError, TypeError):
            pass

    def _refresh_scratch_marks(self) -> None:



        view = _layer_tree_view()
        if view is None:
            self._clear_scratch_marks()
            return
        try:
            from qgis.core import QgsApplication, QgsProject
            from qgis.gui import QgsLayerTreeViewIndicator

            from ..tools.scratch_scan import scratch_layers

            project = QgsProject.instance()
            _memory, temporary = scratch_layers(project)
            root = project.layerTreeRoot()
            wanted = {layer.id() for layer in temporary}
            self._clear_scratch_marks(keep=wanted)
            kept = {layer_id for layer_id, _ in self._scratch_marks}
            for layer in temporary:
                layer_id = layer.id()
                if layer_id in kept:
                    continue
                node = root.findLayer(layer_id)
                if node is None:
                    continue
                indicator = QgsLayerTreeViewIndicator(view)
                indicator.setIcon(QgsApplication.getThemeIcon("/mIndicatorMemory.svg"))
                indicator.setToolTip(tr("Temporary file in the AI Agent's scratch folder. Saving the project "
                                        "stores it beside the project."))
                view.addIndicator(node, indicator)
                self._scratch_marks.append((layer_id, indicator))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Scratch layer marks not drawn: {exc}")

    def _on_project_changed(self, changed: int) -> None:








        self._pending_changed = int(changed)
        self._diff_timer.start()

    def _refresh_run_changes(self) -> None:
        run = self._run
        changed = self._pending_changed
        snapshot = self._executor.snapshot_for(run["run_id"]) if run else None
        touched: list = []
        if snapshot is not None and snapshot.captured:



            try:
                diff = snapshot.diff()
                touched = changed_layer_items(diff)
                changed = int(diff.get("changed_layers", changed))
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Snapshot diff failed: {exc}")
        self._panel_call("set_run_changes", changed, bool(snapshot and snapshot.captured), touched)


def _warm_layer_roots(layers) -> None:



    warm_layer_roots(layers)


def _layer_tree_view():

    try:
        from qgis.utils import iface
        return iface.layerTreeView() if iface is not None else None
    except Exception:  # noqa: BLE001  # nosec B110
        return None
