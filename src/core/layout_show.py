# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later







from __future__ import annotations

from qgis.core import QgsProject

from .logger import log_warning
from .qt_compat import qgis_iface, qt_deleted
from .tool_registry import spec


def _layout_named(args, key: str) -> str:
    value = args.get(key) if key and isinstance(args, dict) else None
    return value.strip() if isinstance(value, str) else ""


def built_layout(name: str, args) -> str:

    return _layout_named(args, getattr(spec(name), "builds_layout_at", ""))


def show(layout_name: str) -> str:




    if not layout_name:
        return ""
    iface = qgis_iface()
    if iface is None:
        return ""
    try:
        from .designer_guard import open_layouts

        layout = QgsProject.instance().layoutManager().layoutByName(layout_name)
        if qt_deleted(layout):
            return ""

        has_page = getattr(layout, "pageCollection", None) is not None
        already = layout_name in open_layouts()
        designer = iface.openLayoutDesigner(layout)
        if qt_deleted(designer):
            return ""
        if already:
            return "raised"
        view = designer.view() if has_page and hasattr(designer, "view") else None
        if not qt_deleted(view):
            view.zoomFull()
        return "opened"
    except Exception as exc:  # noqa: BLE001
        log_warning(f"Layout designer not shown for {layout_name!r}: {exc}")
        return ""
