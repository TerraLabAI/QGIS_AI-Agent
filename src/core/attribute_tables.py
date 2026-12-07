# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


























from __future__ import annotations

from contextlib import contextmanager

import qgis.core
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QObject, Qt
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDockWidget, QWidget

from . import background
from .logger import log_warning
from .qt_compat import enum_member, qt_deleted


_DIALOG_PREFIX = "QgsAttributeTableDialog/"


def held_widgets() -> list:




    from qgis.utils import iface

    direct = enum_member(Qt, "FindChildOption", "FindDirectChildrenOnly")
    widgets = [w for w in QApplication.topLevelWidgets() if w is not None and not qt_deleted(w)]
    main = iface.mainWindow() if iface is not None else None
    if main is not None and not qt_deleted(main):
        widgets += [w for w in main.findChildren(QWidget, options=direct) if not qt_deleted(w)]

    groups = []
    for w in widgets:
        if qt_deleted(w):
            continue
        try:
            meta = QObject.metaObject(w)
            if meta is not None and meta.className() == "QDockWidgetGroupWindow":
                groups.append(w)
        except (RuntimeError, TypeError, AttributeError):
            continue
    for group in groups:
        try:
            widgets += [w for w in group.findChildren(QDockWidget, options=direct) if not qt_deleted(w)]
        except RuntimeError:
            continue


    dock_children = []
    for w in widgets:
        if isinstance(w, QDockWidget) and not qt_deleted(w):
            try:
                child = QDockWidget.widget(w)
                if child is not None and not qt_deleted(child):
                    dock_children.append(child)
            except (RuntimeError, TypeError):
                continue
    widgets += dock_children

    dialog_children = []
    for w in widgets:
        if isinstance(w, QDialog) and not qt_deleted(w):
            try:
                if QWidget.isWindow(w):
                    dialog_children += [c for c in w.findChildren(QWidget, options=direct) if not qt_deleted(c)]
            except (RuntimeError, TypeError):
                continue
    widgets += dialog_children
    unique = []
    seen: set[int] = set()
    for widget in widgets:
        if widget is None or qt_deleted(widget):
            continue
        key = id(widget)
        if key not in seen:
            seen.add(key)
            unique.append(widget)
    return unique


def _open_tables(layer) -> list:
    name = _DIALOG_PREFIX + layer.id()
    out = []
    for widget in held_widgets():
        try:
            if QObject.objectName(widget) == name:
                out.append(widget)
        except (RuntimeError, TypeError):
            continue
    return out


def _docked(table) -> bool:
    widget = table.parentWidget()
    while widget is not None and not qt_deleted(widget):
        if isinstance(widget, QDockWidget):
            return True
        widget = widget.parentWidget()
    return False


def close_tables(layer) -> list[bool]:

    if not isinstance(layer, QgsVectorLayer) or qt_deleted(layer):
        return []
    if not background.on_main_thread():
        log_warning(f"Attribute tables of {layer.name()} left open: a source change off the main thread")
        return []
    tables = _open_tables(layer)
    docked = []
    closed = []
    for table in tables:
        if qt_deleted(table):
            continue
        was_docked = _docked(table)
        if table.close():
            docked.append(was_docked)
            closed.append(table)



    for table in closed:
        if qt_deleted(table):
            continue
        QCoreApplication.sendPostedEvents(table, enum_member(QEvent, "Type", "DeferredDelete"))
        if not qt_deleted(table):
            sip.delete(table)
    return docked


def _dock_default():


    tree = getattr(qgis.core, "QgsSettingsTree", None)
    node = tree.node("attribute-table") if tree is not None else None
    return node.childSetting("attribute-table-default-docked") if node is not None else None


def reopen_tables(layer, docked: list[bool]) -> None:


    from qgis.utils import iface

    if (iface is None or qt_deleted(layer) or not layer.isValid()
            or QgsProject.instance().mapLayer(layer.id()) is not layer):
        return
    setting = _dock_default()
    default = setting.valueAsVariant() if setting is not None else None
    try:
        for was_docked in docked:
            if setting is not None:
                setting.setVariantValue(was_docked)
            iface.showAttributeTable(layer)
    finally:
        if setting is not None:
            setting.setVariantValue(default)


@contextmanager
def tables_closed(layer):


    docked = close_tables(layer)
    try:
        yield
    finally:
        if docked:
            reopen_tables(layer, docked)
