# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later















from __future__ import annotations

import contextlib
import sys

from qgis.core import QgsFeedback, QgsLayoutExporter, QgsLayoutItemRegistry
from qgis.PyQt.QtCore import QCoreApplication, QRectF, QSize, QTimer

from ..core import limits
from ..core.background import on_main_thread
from ..core.tool_registry import tool_error
from . import code_clock, code_processing



_LET_GO_MS = 15000


def tr(text: str) -> str:
    return QCoreApplication.translate("CodeLayoutExport", text)


def scenes(layouts) -> list:

    kind = getattr(QgsLayoutItemRegistry, "Layout3DMap", None)
    if kind is None or "qgis._3d" not in sys.modules:
        return []
    found = []
    for layout in layouts if isinstance(layouts, (list, tuple)) else [layouts]:
        for item in layout.items():
            if (getattr(item, "type", lambda: None)() == kind and item.isVisible()
                    and hasattr(item, "mapSettings") and item.mapSettings() is not None):
                found.append(item)
    return found


class _Scenes:


    def __init__(self, items: list, on_cancel):
        self.items = items
        self.own: list = []
        self._on_cancel = on_cancel

    def cancel(self) -> None:

        from qgis._3d import Qgs3DMapSettings

        self._on_cancel()
        for item in self.items:
            settings = item.mapSettings()
            self.own.append((item, Qgs3DMapSettings(settings)))
            settings.setLayers([])
            settings.setTerrainRenderingEnabled(False)

    def restore(self) -> None:
        for item, settings in self.own:
            item.setMapSettings(settings)
        self.own.clear()


@contextlib.contextmanager
def _under_window(wait, feedback):


    with code_clock.CLOCK_LOCK:
        if code_clock.clock_ran_out():
            raise code_clock.CodeTimeout()
        code_clock.TASK_WAITS.append(wait.ran_out)
    code_processing._WAITS.append(wait)
    try:
        code_processing._window(wait, tr("the layout export"), feedback)
        yield
    finally:
        code_processing._close(wait, feedback)
        code_processing._WAITS.remove(wait)
        with code_clock.CLOCK_LOCK:
            code_clock.TASK_WAITS.remove(wait.ran_out)


def _draw_a_piece(item, dpi: float) -> None:

    layout, box = item.layout(), item.sceneBoundingRect()
    centre = box.center()
    spots = [centre] + [centre + (corner - centre) * 0.8
                        for corner in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight())]

    spot = min(spots, key=lambda point: len(layout.items(point)))
    context = layout.renderContext()
    before = context.dpi()
    context.setDpi(dpi)
    try:
        QgsLayoutExporter(layout).renderRegionToImage(QRectF(spot.x() - 0.5, spot.y() - 0.5, 1, 1), QSize(4, 4))
    finally:
        context.setDpi(before)


def load(layouts, dpi: float, run_id: str = "", stop_run=None) -> str:


    items = scenes(layouts)
    if not items or not on_main_thread():
        return ""
    budget, let_go = QTimer(), QTimer()
    held = _Scenes(items, lambda: let_go.start(_LET_GO_MS))
    wait = code_processing.Wait(held, run_id, stop_run)
    for timer in (budget, let_go):
        timer.setSingleShot(True)
    budget.timeout.connect(lambda: wait.end("clock"))
    let_go.timeout.connect(lambda: wait.window is not None and wait.window.hide())
    with _under_window(wait, QgsFeedback()):
        if wait.window is not None:
            wait.window.busy()
        budget.start(int(float(limits.current("CALL_MAX_SECONDS_BACKGROUND")) * 800))
        try:
            for item in items:
                if not wait.ended_by:
                    _draw_a_piece(item, dpi)
        finally:
            budget.stop()
            let_go.stop()
            wait.finished(not wait.ended_by, {})
            held.restore()
    wait.run_stop()
    return wait.ended_by


def refusal(ended_by: str, layouts) -> dict:

    if ended_by == "clock":
        names = [item.displayName() for item in scenes(layouts)][:6]
        return tool_error("A 3D map of this layout did not finish loading in the time a call has, so nothing was "
                          "exported. A layer drawn on its ground may come from a service that does not answer. "
                          f"Still loading: {', '.join(names)}.",
                          "TIMEOUT", hint="layout_export_not_drawn", slow_layers=names)
    return tool_error("The export was stopped while its 3D map was loading; no file was written.", "CANCELLED")


def load_for_code(args: tuple, kwargs: dict) -> None:


    layout = args[0].layout() if args and hasattr(args[0], "layout") else None
    context = code_processing.call_context()
    if layout is None or context is None or not hasattr(layout, "renderContext"):
        return
    settings = kwargs.get("settings", args[-1])
    dpi = float(getattr(settings, "dpi", 0) or 0)
    ended_by = load(layout, dpi if dpi > 0 else layout.renderContext().dpi(), context.run_id, context.stop)
    if ended_by in ("user", "stop"):
        raise code_processing.Stopped()
    if ended_by or code_clock.clock_ran_out():
        raise code_clock.CodeTimeout()
