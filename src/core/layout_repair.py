# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later















from __future__ import annotations

import contextlib

from qgis.core import QgsLayoutFrame, QgsProject

from .designer_guard import _designers
from .logger import log_warning
from .qt_compat import disconnect_quietly, qgis_iface

_CONNECTED: list = []


def join_frame(frame, resize: bool = False) -> None:


    if isinstance(frame, QgsLayoutFrame):
        shown = frame.multiFrame()
        if shown is not None and shown.frameIndex(frame) < 0:
            shown.addFrame(frame, resize)


def join_frames(layout) -> None:

    if hasattr(layout, "multiFrames") and layout.multiFrames():
        frames = [item for item in layout.items() if isinstance(item, QgsLayoutFrame)]
        for frame in sorted(frames, key=lambda item: (item.scenePos().y(), item.scenePos().x())):
            join_frame(frame)


@contextlib.contextmanager
def leaving_its_group(item):


    group = item.parentGroup() if hasattr(item, "parentGroup") else None
    left = [] if group is None else [other for other in group.items() if other is not item]
    yield
    if group is not None:
        group.removeItems()
        for other in left:
            group.addItem(other)


def _on_project_read(*_args) -> None:
    try:
        for layout in QgsProject.instance().layoutManager().printLayouts():
            join_frames(layout)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout frames not checked after a project read: {exc}")


def _undo_stack(designer):
    layout = designer.layout()
    return None if layout is None else layout.undoStack().stack()


def _on_designer_opened(designer) -> None:
    try:
        join_frames(designer.layout())
        stack = _undo_stack(designer)
        if stack is not None:
            disconnect_quietly(stack, "indexChanged", _on_undo)
            stack.indexChanged.connect(_on_undo)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout frames not checked in a designer: {exc}")


def _on_undo(_index: int = 0) -> None:

    for designer in _designers():
        try:
            join_frames(designer.layout())
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layout frames not checked after an undo: {exc}")


def install() -> None:

    if _CONNECTED:
        return
    QgsProject.instance().readProject.connect(_on_project_read)
    _CONNECTED.append((QgsProject.instance(), "readProject", _on_project_read))
    iface = qgis_iface()
    if hasattr(iface, "layoutDesignerOpened"):
        iface.layoutDesignerOpened.connect(_on_designer_opened)
        _CONNECTED.append((iface, "layoutDesignerOpened", _on_designer_opened))
    for designer in _designers():
        _on_designer_opened(designer)


def shutdown() -> None:

    while _CONNECTED:
        disconnect_quietly(*_CONNECTED.pop())
    for designer in _designers():
        with contextlib.suppress(Exception):
            disconnect_quietly(_undo_stack(designer), "indexChanged", _on_undo)
