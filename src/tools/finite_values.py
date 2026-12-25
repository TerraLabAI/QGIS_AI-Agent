# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

from qgis.core import QgsExpression, QgsPalLayerSettings, QgsProperty, QgsSymbolLayer

_LABEL_NAMES = frozenset({"labelrotation", "labeldistance", "maximumdistance", "positionx", "positiony"})
_LINE_NAMES = frozenset({"interval", "offsetalongline", "averageanglelength"})

_OFFSET_NAMES, _OFFSET_TYPES = frozenset({"offset"}), ("ArrowLine", "MarkerLine", "HashLine")

_MOST = 1_000_000_000
_KEYS: dict = {}


def _number(key) -> int:

    return int(getattr(key, "value", key))


def _keys(owner_class, names: frozenset) -> frozenset:
    if (owner_class, names) not in _KEYS:
        _KEYS[owner_class, names] = frozenset(
            _number(key) for key, definition in owner_class.propertyDefinitions().items()
            if definition.name().casefold() in names)
    return _KEYS[owner_class, names]


def finite(prop) -> None:


    if prop.field():
        value = QgsExpression.quotedColumnRef(prop.field())
    elif prop.expressionString():
        value = f"({prop.expressionString()})"
    else:
        return
    if not (value.startswith("(if(") and value.endswith(", NULL))")):
        prop.setExpressionString(f"if(abs({value}) < {_MOST}, {value}, NULL)")


def finite_labels(collection) -> None:

    for key in _keys(QgsPalLayerSettings, _LABEL_NAMES) & set(collection.propertyKeys()):
        prop = QgsProperty(collection.property(key))
        finite(prop)
        collection.setProperty(key, prop)


def finite_symbol(symbol_layer, key, prop) -> None:

    unsafe = _keys(QgsSymbolLayer, _LINE_NAMES)
    if symbol_layer.layerType() in _OFFSET_TYPES:
        unsafe = unsafe | _keys(QgsSymbolLayer, _OFFSET_NAMES)
    if _number(key) in unsafe:
        finite(prop)
