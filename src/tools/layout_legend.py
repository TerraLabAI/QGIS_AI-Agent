# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import math

from qgis.core import QgsRasterLayer

try:
    from qgis.core import Qgis
except ImportError:
    Qgis = None

from ..core import tuning
from ..core.qt_compat import enum_member
from .layout_reads import legend_auto_updates


def layout_rules(section: str) -> dict:






    return tuning.rule_section("layout_rules", section)


def is_tile_basemap(layer) -> bool:





    if layer is None:
        return False
    try:
        if type(layer).__name__ == "QgsVectorTileLayer":
            return True
        if (layer.providerType() or "").lower() != "wms":
            return False
        source = (layer.source() or "").lower()
    except (AttributeError, RuntimeError):
        return False
    return "type=xyz" in source or "tilematrixset=" in source






TITLE_LABEL = "legend/title-label"


def legend_title(node) -> str:

    layer = node.layer() if hasattr(node, "layer") else None
    if layer is None:
        return node.name() or ""
    label = node.customProperty(TITLE_LABEL) if hasattr(node, "customProperty") else None
    return str(label) if label else (layer.name() or "")


def _hidden_style():
    from qgis.core import QgsLegendStyle

    return enum_member(QgsLegendStyle, "Style", "Hidden")


def heading_hidden(node) -> bool:

    try:
        return str(node.customProperty("legend/title-style") or "") == "hidden"
    except (AttributeError, RuntimeError):
        return False


def legend_sync(legend, auto: bool) -> None:








    modes = getattr(Qgis, "LegendSyncMode", None) if Qgis is not None else None
    if modes is not None and hasattr(legend, "setSyncMode"):
        legend.setSyncMode(modes.AllProjectLayers if auto else modes.Manual)
    else:
        legend.setAutoUpdateModel(auto)


def _node_keys(node) -> set:

    keys = {legend_title(node).strip().casefold()}
    layer = node.layer() if hasattr(node, "layer") else None
    keys.add(((layer.name() if layer is not None else node.name()) or "").strip().casefold())
    keys.discard("")
    return keys


def _legend_nodes(root) -> list:

    from qgis.core import QgsLayerTreeGroup

    found = []
    for child in root.children():
        found.append(child)
        if isinstance(child, QgsLayerTreeGroup):
            found.extend(_legend_nodes(child))
    return found


def _legend_order(root, names) -> list:







    from qgis.core import QgsLayerTreeGroup

    rank = {}
    for index, name in enumerate(names or ()):
        rank.setdefault(str(name).strip().casefold(), index)
    rank.pop("", None)
    seen = set()

    def node_rank(node):
        hits = [rank[key] for key in _node_keys(node) if key in rank]
        seen.update(key for key in _node_keys(node) if key in rank)
        if isinstance(node, QgsLayerTreeGroup):
            hits.extend(r for r in (node_rank(child) for child in node.children()) if r is not None)
        return min(hits) if hits else None

    def walk(group):
        children = list(group.children())
        ranks = [node_rank(child) for child in children]
        ordered = sorted(range(len(children)),
                         key=lambda i: (ranks[i] is None, ranks[i] if ranks[i] is not None else 0, i))
        if ordered != list(range(len(children))):
            clones = [children[i].clone() for i in ordered]
            group.removeAllChildren()
            group.insertChildNodes(0, clones)
            children = clones
        for child in children:
            if isinstance(child, QgsLayerTreeGroup):
                walk(child)

    walk(root)
    return [name for name in names or () if str(name).strip().casefold() not in seen]


def _legend_labels(legend, specs) -> tuple:







    from qgis.core import QgsLayerTreeGroup, QgsLayerTreeLayer, QgsLegendRenderer, QgsMapLayerLegendUtils
    from qgis.PyQt.QtCore import Qt

    display = enum_member(Qt, "ItemDataRole", "DisplayRole")
    model = legend.model()
    applied, warnings = [], []
    for spec in specs or ():
        target = str(spec.get("layer") or "").strip()
        class_name = str(spec.get("class") or "").strip()
        label = str(spec.get("label") if spec.get("label") is not None else "")
        nodes = [node for node in _legend_nodes(model.rootGroup()) if target.casefold() in _node_keys(node)]
        if not nodes:
            warnings.append(f"{target!r} is not in the legend.")
            continue
        done = False
        for node in nodes:
            if not class_name:
                if label.strip() and isinstance(node, QgsLayerTreeGroup):


                    node.setName(label)
                    node.removeCustomProperty(TITLE_LABEL)
                elif label.strip():
                    node.setCustomProperty(TITLE_LABEL, label)
                else:
                    QgsLegendRenderer.setNodeLegendStyle(node, _hidden_style())
                if isinstance(node, QgsLayerTreeLayer):
                    model.refreshLayerLegend(node)
                done = True
                continue
            if not isinstance(node, QgsLayerTreeLayer):
                continue
            originals = list(model.layerOriginalLegendNodes(node))
            texts = [str(item.data(display) or "").strip().casefold() for item in originals]
            if class_name.casefold() not in texts:
                continue
            index = texts.index(class_name.casefold())
            if label.strip():
                QgsMapLayerLegendUtils.setLegendNodeUserLabel(node, index, label)
            else:
                order = list(QgsMapLayerLegendUtils.legendNodeOrder(node)) \
                    if QgsMapLayerLegendUtils.hasLegendNodeOrder(node) else list(range(len(originals)))
                QgsMapLayerLegendUtils.setLegendNodeOrder(node, [i for i in order if i != index])
            model.refreshLayerLegend(node)
            done = True
        if done:
            applied.append({key: spec.get(key) for key in ("layer", "class", "label") if spec.get(key) is not None})
        else:
            warnings.append(f"{target!r} has no legend class {class_name!r}.")
    return applied, warnings


def _hide_headings(legend) -> int:




    from qgis.core import QgsLayerTreeGroup, QgsLegendRenderer

    model = legend.model()
    hidden = 0
    for node in _legend_nodes(model.rootGroup()):
        if isinstance(node, QgsLayerTreeGroup) or len(list(model.layerLegendNodes(node))) > 1:
            QgsLegendRenderer.setNodeLegendStyle(node, _hidden_style())
            hidden += 1
    return hidden


def curate_legend(legend, args: dict) -> dict:

    order, labels, hide = args.get("order"), args.get("labels"), args.get("hide_headers")
    if not (order or labels or hide):
        return {}
    legend_sync(legend, False)
    out, warnings = {}, []


    if labels:
        applied, label_warnings = _legend_labels(legend, labels)
        out["labels"] = applied
        warnings.extend(label_warnings)
    if order:
        missing = _legend_order(legend.model().rootGroup(), order)
        out["order"] = [entry for entry in order if entry not in missing]
        warnings.extend(f"{name!r} is not in the legend, so it was not ordered." for name in missing)
    if hide:
        out["headings_hidden"] = _hide_headings(legend)
    if warnings:
        out["warnings"] = warnings
    return out


def _readable_name(name: str) -> tuple[str, bool]:





    text = " ".join(str(name or "").replace("_", " ").split())
    if not text:
        return "", False
    raw = text != name
    if text == text.lower():
        text = text[0].upper() + text[1:]
    return (text, raw) if text != name else ("", False)





_EMPTY_CLASS_MAX_FEATURES = 100_000
_EMPTY_CLASS_MAX_VALUES = 5_000


def _is_null(value) -> bool:
    return value is None or (hasattr(value, "isNull") and value.isNull())


def _empty_catch_all(layer) -> list:






    try:
        from ..core.context_layers import count_is_cheap
        from ..core.layer_order import is_remote_vector

        if is_remote_vector(layer) or not count_is_cheap(layer):
            return []
        renderer = layer.renderer() if hasattr(layer, "renderer") else None
        if renderer is None or type(renderer).__name__ != "QgsCategorizedSymbolRenderer":
            return []
        index = layer.fields().indexFromName(renderer.classAttribute())
        count = layer.featureCount()
        if index < 0 or count < 0 or count > _EMPTY_CLASS_MAX_FEATURES:
            return []
        categories = list(renderer.categories())
        catch_all, named = [], set()
        for position, category in enumerate(categories):
            value = category.value()
            values = value if isinstance(value, list) else [value]
            if all(_is_null(v) or str(v) == "" for v in values):
                catch_all.append(position)
            else:
                named.update(str(v) for v in values if not _is_null(v))
        if not catch_all:
            return []
        present = list(layer.uniqueValues(index, _EMPTY_CLASS_MAX_VALUES + 1))
        if len(present) > _EMPTY_CLASS_MAX_VALUES:
            return []


        if any(_is_null(v) or str(v) not in named for v in present):
            return []
        return catch_all
    except Exception:  # noqa: BLE001
        return []


def _drop_empty_classes(legend, empty: dict) -> list:

    from qgis.core import QgsMapLayerLegendUtils
    from qgis.PyQt.QtCore import Qt

    display = enum_member(Qt, "ItemDataRole", "DisplayRole")
    model = legend.model()
    dropped = []
    for node in list(model.rootGroup().findLayers()):
        layer = node.layer()
        positions = empty.get(node.layerId())
        if not positions or layer is None:
            continue
        categories = list(layer.renderer().categories())
        originals = list(model.layerOriginalLegendNodes(node))
        if len(originals) < len(categories):
            continue
        texts = [str(item.data(display) or "") for item in originals]


        gone = [i for i in positions if texts[i] == str(categories[i].label() or "")]
        if not gone:
            continue
        order = list(QgsMapLayerLegendUtils.legendNodeOrder(node)) \
            if QgsMapLayerLegendUtils.hasLegendNodeOrder(node) else list(range(len(originals)))
        QgsMapLayerLegendUtils.setLegendNodeOrder(node, [i for i in order if i not in gone])
        model.refreshLayerLegend(node)
        dropped.extend({"layer": layer.name(), "class": texts[i] or "(empty)"} for i in gone)
    return dropped


def _band_heading(model, node) -> bool:






    layer = node.layer()
    try:
        if not isinstance(layer, QgsRasterLayer) or layer.bandCount() != 1:
            return False
        originals = list(model.layerOriginalLegendNodes(node))
        if len(originals) < 2 or type(originals[0]).__name__ != "QgsSimpleLegendNode":
            return False
        from qgis.PyQt.QtCore import Qt
        text = str(originals[0].data(enum_member(Qt, "ItemDataRole", "DisplayRole")) or "")
        return bool(layer.bandName(1)) and text.startswith(layer.bandName(1))
    except (AttributeError, RuntimeError):
        return False


def _round_ramp_labels(layer) -> bool:







    try:
        renderer = layer.renderer() if isinstance(layer, QgsRasterLayer) else None
        if renderer is None or not hasattr(renderer, "shader") or renderer.shader() is None:
            return False
        from qgis.core import QgsColorRampShader
        ramp = renderer.shader().rasterShaderFunction()
        if ramp.colorRampType() != enum_member(QgsColorRampShader, "Type", "Interpolated"):
            return False
        settings = ramp.legendSettings()
        number = settings.numericFormat() if settings is not None else None

        if number is None or number.id() != "basic" or number.numberDecimalPlaces() != 6:
            return False
        span = abs(ramp.maximumValue() - ramp.minimumValue())
        if not math.isfinite(span) or span <= 0:
            return False
        from qgis.core import QgsBasicNumericFormat, QgsColorRampLegendNodeSettings
        number = QgsBasicNumericFormat()
        number.setNumberDecimalPlaces(max(0, min(6, 2 - math.floor(math.log10(span)))))
        number.setShowTrailingZeros(False)
        rounded = QgsColorRampLegendNodeSettings(settings)
        rounded.setNumericFormat(number)
        ramp.setLegendSettings(rounded)
        return True
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def default_curation(legend, args: dict) -> dict:












    rules = layout_rules("legend")
    if not any(rules.get(flag) for flag in ("leave_out_basemaps", "readable_names", "drop_empty_catch_all",
                                            "drop_band_heading", "round_ramp_labels")):
        return {}
    model = legend.model()
    keep = {str(name).strip().casefold() for name in args.get("layers") or () if str(name).strip()}
    named = {str(spec.get("layer") or "").strip().casefold() for spec in args.get("labels") or ()
             if isinstance(spec, dict)}
    basemaps, renames, capitals = [], [], []
    for node in list(model.rootGroup().findLayers()):
        layer = node.layer()
        name = (layer.name() if layer is not None else node.name()) or ""
        if is_tile_basemap(layer):
            if rules.get("leave_out_basemaps") and name.strip().casefold() not in keep:
                basemaps.append(node)
        elif (rules.get("readable_names") and name.strip().casefold() not in named
              and not node.customProperty(TITLE_LABEL)):
            readable, raw = _readable_name(name)
            if readable:
                (renames if raw else capitals).append((node, name, readable))
    empty = {}
    band_heads = set()
    rounded = []
    for node in model.rootGroup().findLayers():
        positions = _empty_catch_all(node.layer()) if rules.get("drop_empty_catch_all") else []
        if positions:
            empty[node.layerId()] = positions
        if rules.get("drop_band_heading") and _band_heading(model, node):
            band_heads.add(node.layerId())
        if rules.get("round_ramp_labels") and _round_ramp_labels(node.layer()):
            rounded.append(node.layer().name())
            model.refreshLayerLegend(node)


    manual_anyway = not legend_auto_updates(legend) or any(args.get(key) for key in ("order", "labels", "hide_headers"))
    if not (basemaps or renames or empty or band_heads or (capitals and manual_anyway)):
        return {"ramp_labels_rounded": rounded} if rounded else {}
    renames += capitals
    legend_sync(legend, False)

    root = legend.model().rootGroup()
    out = {}
    left_out = []
    base_ids = {node.layerId() for node in basemaps}
    for node in list(root.findLayers()):
        if node.layerId() in base_ids:
            left_out.append(node.name() or "")
            (node.parent() or root).removeChildNode(node)
    if left_out:
        out["basemaps_left_out"] = left_out
    renamed = {}
    rename_ids = {node.layerId(): (old, new) for node, old, new in renames}
    for node in root.findLayers():
        if node.layerId() in rename_ids:
            old, new = rename_ids[node.layerId()]
            node.setCustomProperty(TITLE_LABEL, new)
            legend.model().refreshLayerLegend(node)
            renamed[old] = new
    if renamed:
        out["renamed"] = renamed
    dropped = _drop_empty_classes(legend, empty)
    if dropped:
        out["empty_classes_dropped"] = dropped
    from qgis.core import QgsMapLayerLegendUtils
    for node in root.findLayers():
        if node.layerId() in band_heads:
            count = len(list(legend.model().layerOriginalLegendNodes(node)))
            order = list(QgsMapLayerLegendUtils.legendNodeOrder(node)) \
                if QgsMapLayerLegendUtils.hasLegendNodeOrder(node) else list(range(count))
            QgsMapLayerLegendUtils.setLegendNodeOrder(node, [i for i in order if i != 0])
            legend.model().refreshLayerLegend(node)
            out.setdefault("band_name_rows_dropped", []).append(node.name() or "")
    if rounded:
        out["ramp_labels_rounded"] = rounded
    if out:
        out["note"] = "Done on the legend only."
        out["note_hint"] = "layout_legend_labels"
    return out
