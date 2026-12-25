# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

























from __future__ import annotations

import os
import re
from collections.abc import Iterable
from contextlib import contextmanager

from . import tuning
from .background import current_call
from .qt_compat import qt_deleted



WEB_SERVICE_PROVIDERS = frozenset({"wfs", "oapif", "arcgisfeatureserver"})






_REMOTE_VECTOR_PROVIDERS = WEB_SERVICE_PROVIDERS | frozenset({"postgres", "postgresraster"})


def _gdal_service_source(source: str) -> bool:







    driver, colon, rest = source.partition(":")
    return bool(colon) and driver.isalnum() and rest.startswith(("http://", "https://"))


def is_web_service(layer) -> bool:







    provider = str(layer.providerType() or "").casefold()
    if provider in WEB_SERVICE_PROVIDERS:
        return True
    return provider == "ogr" and _gdal_service_source(str(layer.source() or "").strip().casefold())


def is_remote_vector(layer) -> bool:

    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        return False
    provider = str(layer.providerType() or "").casefold()
    source = str(layer.source() or "").strip().casefold()
    remote_source = source.startswith(("http://", "https://", "/vsicurl", "/vsis3", "/vsigs", "/vsiaz"))
    remote_source = remote_source or "host=" in source or " dbname=" in f" {source}"
    return provider in _REMOTE_VECTOR_PROVIDERS or remote_source or is_web_service(layer)


def is_web_vector(layer) -> bool:


    if not is_remote_vector(layer):
        return False
    provider = str(layer.providerType() or "").casefold()
    source = str(layer.source() or "").strip().casefold()
    database = provider in ("postgres", "postgresraster", "mssql", "oracle", "hana", "db2") \
        or "host=" in source or " dbname=" in f" {source}"
    return not database or is_web_service(layer)


def source_gone(layer, provider=None) -> bool:









    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        return False
    if provider is None:
        provider = layer.dataProvider()
    return provider is None or not provider.isValid()


def file_gone(layer) -> bool:









    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer) or layer.providerType() not in ("ogr", "delimitedtext"):
        return False
    from .snapshot_paths import source_path

    path = source_path(layer)

    return bool(path) and "?" not in path and os.path.isabs(path) and not os.path.exists(path)


def extent_known(layer):

    return None if source_gone(layer) else layer.extent()


def write_blocked_by(project):













    from .snapshot_paths import fill_bare_pages

    fill_bare_pages(project)
    return next((layer for layer in project.mapLayers().values() if blocks_write(layer)), None)


def blocks_write(layer) -> bool:


    return layer.isValid() and source_gone(layer)


def write_refusal(project) -> str:


    gone = write_blocked_by(project)
    return f"{gone.name()} lost its file, and QGIS dies writing a project that holds it" if gone else ""





BACKDROP_PROVIDERS = frozenset({"wms", "xyz", "arcgismapserver", "arcgisrest", "vectortile", "xyzvectortiles"})
BACKDROP_CLASSES = ("QgsVectorTileLayer", "QgsTiledSceneLayer")

MAX_COVERING = 5


def is_backdrop(layer) -> bool:

    if layer is None:
        return False
    try:
        provider = (layer.providerType() or "").lower()
    except Exception:  # noqa: BLE001
        provider = ""
    if provider in BACKDROP_PROVIDERS:
        return True
    return type(layer).__name__ in BACKDROP_CLASSES


def basemap_slot(backdrops: list[bool]) -> int:







    index = len(backdrops)
    while index > 0 and backdrops[index - 1]:
        index -= 1
    return index


def _node_layer(node):

    getter = getattr(node, "layer", None)
    if not callable(getter):
        return None
    try:
        return getter()
    except Exception:  # noqa: BLE001
        return None


def _node_is_backdrop(node) -> bool:
    return is_backdrop(_node_layer(node))


def _group_path(node) -> str:

    names = []
    parent = node.parent() if node is not None else None
    while parent is not None:
        name = ""
        try:
            name = parent.name() or ""
        except Exception:  # noqa: BLE001
            name = ""
        if not name:
            break
        names.append(name)
        parent = parent.parent()
    return " / ".join(reversed(names))


def _ancestors_visible(node) -> bool:

    parent = node.parent() if node is not None else None
    while parent is not None:
        checker = getattr(parent, "isVisible", None)
        if callable(checker):
            try:
                if not parent.isVisible():
                    return False
            except Exception:  # noqa: BLE001
                return True
        step = getattr(parent, "parent", None)
        parent = step() if callable(step) else None
    return True


def drawn_nodes(root) -> list:





    nodes = list(root.findLayers())
    if not root.hasCustomLayerOrder():
        return nodes
    by_id = {node.layerId(): node for node in nodes}
    drawn = [by_id.pop(layer.id()) for layer in root.customLayerOrder()
             if layer is not None and layer.id() in by_id]
    return drawn + list(by_id.values())


@contextmanager
def canvas_frozen():



    canvas = None
    was_frozen = True
    try:
        import qgis.utils

        iface = getattr(qgis.utils, "iface", None)
        canvas = iface.mapCanvas() if iface is not None and hasattr(iface, "mapCanvas") else None
        if canvas is not None:
            was_frozen = bool(canvas.isFrozen())
            if not was_frozen:
                canvas.freeze(True)
    except Exception:  # noqa: BLE001
        canvas = None
    try:
        yield
    finally:
        if canvas is not None and not was_frozen:
            try:
                canvas.freeze(False)
                canvas.refresh()
            except Exception:  # nosec B110
                pass


def _follow_tree_many(layers: list, root=None) -> None:


    valid = [layer for layer in layers if layer is not None]
    if not valid:
        return
    if root is None:
        root = _root()
    try:
        if root is None or not root.hasCustomLayerOrder():
            return
        tree = [node.layerId() for node in root.findLayers()]
        tree_pos = {lid: i for i, lid in enumerate(tree)}
        order = [other for other in root.customLayerOrder() if other is not None]
        changed = False
        for layer in valid:
            lid = layer.id()
            if lid not in tree_pos:
                continue
            below = set(tree[tree_pos[lid] + 1:])
            order = [other for other in order if other.id() != lid]
            at = next((index for index, other in enumerate(order) if other.id() in below), len(order))
            order = order[:at] + [layer] + order[at:]
            changed = True
        if changed:
            root.setCustomLayerOrder(order)
    except Exception:  # nosec B110
        pass


def follow_tree(layer, root=None) -> None:






    _follow_tree_many([layer], root=root)


def positions(root, *, nodes_by_id: dict | None = None) -> dict:





    out: dict = {}
    if root is None:
        return out
    try:
        nodes = drawn_nodes(root)
    except Exception:  # noqa: BLE001
        return out
    for index, node in enumerate(nodes, start=1):
        try:
            layer_id = node.layerId()
        except Exception:  # nosec B112
            continue
        if not layer_id:
            continue
        if nodes_by_id is not None:
            nodes_by_id[layer_id] = node
        out[layer_id] = {
            "index": index,
            "group": _group_path(node),
            "group_visible": _ancestors_visible(node),
        }
    return out


def _has_heavy_legend(node) -> bool:

    from .snapshot_style import is_heavy_style

    layer = _node_layer(node)
    layers = [layer] if layer is not None else [_node_layer(each) for each in getattr(node, "findLayers", list)()]
    return any(each is not None and is_heavy_style(each) for each in layers)


def _step_over(parent, children: list, here: int, target: int) -> bool:





    between = children[here + 1:target + 1] if target > here else children[target:here]
    if any(_has_heavy_legend(other) for other in between):
        return False
    iface = active = None
    try:
        import qgis.utils

        iface = getattr(qgis.utils, "iface", None)
        active = iface.activeLayer() if iface is not None else None
    except Exception:  # noqa: BLE001
        iface = None

    if target > here:
        for offset, other in enumerate(between):
            parent.insertChildNode(here + offset, other.clone())
            parent.removeChildNode(other)
    else:
        for other in between:
            parent.insertChildNode(here + 1, other.clone())
            parent.removeChildNode(other)
    if active is not None and iface.activeLayer() is not active:
        iface.setActiveLayer(active)
    return True


def move_to_index(node, parent, target: int) -> bool:










    if node is None or parent is None or qt_deleted(node) or qt_deleted(parent):
        return False
    old = node.parent()
    if old is None or qt_deleted(old):
        return False


    above = parent
    while above is not None:
        if above is node:
            return False
        above = above.parent()
    if old is parent:
        children = list(parent.children())
        try:
            here = children.index(node)
        except ValueError:
            return False
        if target == here:
            return False
        insert_at = target if target <= here else target + 1
    else:
        insert_at = target
    try:
        with canvas_frozen():
            if not (old is parent and _has_heavy_legend(node) and _step_over(parent, children, here, target)):
                clone = node.clone()
                parent.insertChildNode(insert_at, clone)
                old.removeChildNode(node)
                node = clone
            moved = [node] if _node_layer(node) is not None else list(node.findLayers())
            _follow_tree_many([_node_layer(each) for each in moved])
    except Exception:  # noqa: BLE001
        return False
    return True


def place_basemap(layer, root=None) -> dict:











    if root is None:
        root = _root()
    if root is None or layer is None:
        return {}
    try:
        node = root.findLayer(layer.id())
    except Exception:  # noqa: BLE001
        return {}
    if node is None:
        return {}
    parent = node.parent() or root
    others = [child for child in parent.children() if child is not node]
    target = basemap_slot([_node_is_backdrop(child) for child in others])
    moved = move_to_index(node, parent, target)
    if not moved:
        follow_tree(layer, root)
    return {"moved": moved}


def cover_report(layer, root=None) -> dict:







    if root is None:
        root = _root()
    if root is None or layer is None:
        return {}
    try:
        nodes = drawn_nodes(root)
        layer_id = layer.id()
    except Exception:  # noqa: BLE001
        return {}
    index = None
    for position, node in enumerate(nodes):
        try:
            if node.layerId() == layer_id:
                index = position
                break
        except Exception:  # nosec B112
            continue
    if index is None:
        return {}
    out = {"position": index + 1, "of": len(nodes)}
    above = []
    hidden_by = ""
    for node in reversed(nodes[:index]):
        other = _node_layer(node)
        if other is None:
            continue
        try:
            if not node.isVisible() or not _ancestors_visible(node):
                continue
            name = other.name()
        except Exception:  # nosec B112
            continue
        above.append(name)
        if not hidden_by and is_backdrop(other) and _opacity(other) >= 1.0 and _backdrop_covers(other, layer):
            hidden_by = name
    if above:
        out["covered_by"] = above[:MAX_COVERING]
    if hidden_by:
        out["hidden_by"] = hidden_by
    return out





COVERAGE_PROPERTY = "terralab/coverage_4326"


def coverage(layer):

    try:
        text = str(layer.customProperty(COVERAGE_PROPERTY, "") or "")
        west, south, east, north = (float(part) for part in text.split(","))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None
    return (west, south, east, north) if west < east and south < north else None


def _backdrop_covers(backdrop, layer) -> bool:






    box = coverage(backdrop)
    if box is None:
        return True
    try:
        from qgis.core import QgsCoordinateReferenceSystem

        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if is_backdrop(layer):
            below = coverage(layer)
            if below is None:
                return False
        else:
            rect = drawn_extent(layer, wgs84)
            if rect is None:
                return True
            below = (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
    except Exception:  # noqa: BLE001
        return True
    return box[0] <= below[0] and box[1] <= below[1] and box[2] >= below[2] and box[3] >= below[3]


def _opacity(layer) -> float:
    try:
        return float(layer.opacity())
    except Exception:  # noqa: BLE001
        return 1.0


def _layer_id(layer) -> str:
    return "" if qt_deleted(layer) else layer.id()


def _paints_fill(layer) -> bool:

    try:
        from qgis.core import QgsRenderContext
        renderer = layer.renderer()
        symbols = list(renderer.symbols(QgsRenderContext())) if renderer is not None else []
    except Exception:  # noqa: BLE001
        return True
    if not symbols:
        return True
    for symbol in symbols:
        try:
            if float(symbol.opacity()) <= 0.0:
                continue
            for symbol_layer in symbol.symbolLayers():
                if hasattr(symbol_layer, "enabled") and not symbol_layer.enabled():
                    continue
                kind = type(symbol_layer).__name__
                if "Line" in kind and "Fill" not in kind:
                    continue
                if kind == "QgsSimpleFillSymbolLayer":
                    from qgis.PyQt.QtCore import Qt
                    if symbol_layer.brushStyle() == Qt.BrushStyle.NoBrush or symbol_layer.fillColor().alpha() == 0:
                        continue
                return True
        except Exception:  # noqa: BLE001
            return True
    return False


def _outline_fill(layer) -> bool:




    try:
        from qgis.core import QgsRenderContext, QgsSimpleFillSymbolLayer
        from qgis.PyQt.QtCore import Qt

        renderer = layer.renderer()
        for symbol in (renderer.symbols(QgsRenderContext()) if renderer is not None else []):
            for symbol_layer in symbol.symbolLayers():
                if not isinstance(symbol_layer, QgsSimpleFillSymbolLayer):
                    continue
                colour = symbol_layer.fillColor()
                symbol_layer.setBrushStyle(Qt.BrushStyle.NoBrush)
                if symbol_layer.strokeStyle() == Qt.PenStyle.NoPen or symbol_layer.strokeColor().alpha() == 0:
                    colour.setAlpha(255)
                    symbol_layer.setStrokeColor(colour)
                    symbol_layer.setStrokeStyle(Qt.PenStyle.SolidLine)
                    symbol_layer.setStrokeWidth(max(symbol_layer.strokeWidth(), 0.6))
        layer.triggerRepaint()
        layer.emitStyleChanged()
    except Exception:  # noqa: BLE001
        return False
    return not _paints_fill(layer)


def outline_fills_over(layer, root=None) -> list:









    if root is None:
        root = _root()
    if root is None or layer is None or stack_kind(layer) != "raster" or _layer_id(layer) not in _RECENT_IDS:
        return []
    try:
        from qgis.core import QgsCoordinateReferenceSystem

        nodes = drawn_nodes(root)
        index = next((i for i, node in enumerate(nodes) if node.layerId() == layer.id()), None)
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        ground = drawn_extent(layer, wgs84)
    except Exception:  # noqa: BLE001
        return []
    outlined = []
    for node in nodes[:index or 0]:
        other = _node_layer(node)
        try:
            if (other is None or stack_kind(other) != "polygon" or not node.isVisible()
                    or not _ancestors_visible(node) or not _paints_fill(other)):
                continue
            over = drawn_extent(other, wgs84)
            if ground is not None and over is not None and not ground.intersects(over):
                continue
        except Exception:  # nosec B112
            continue
        if _outline_fill(other):
            outlined.append(other.name())
    return outlined


def _root():
    try:
        from qgis.core import QgsProject

        project = QgsProject.instance()
        return project.layerTreeRoot() if project is not None else None
    except Exception:  # noqa: BLE001
        return None













def _stack_rules() -> dict:

    return tuning.service_doc("stack_rules") or {}


def _rank_of(kind: str) -> int | None:
    order = _stack_rules().get("order") or []
    return order.index(kind) if kind in order else None


def stack_rank(layer) -> int | None:

    kind = stack_kind(layer)
    return _rank_of(kind) if kind else None


def stack_kind(layer) -> str | None:

    if layer is None:
        return None
    if is_backdrop(layer):
        return "backdrop"
    try:
        from qgis.core import QgsRasterLayer, QgsVectorLayer
    except ImportError:
        return None
    if isinstance(layer, QgsRasterLayer):
        return "raster"
    if type(layer).__name__ == "QgsAnnotationLayer":
        return None
    if not isinstance(layer, QgsVectorLayer):

        return "raster" if hasattr(layer, "extent") else None
    try:
        name = str(layer.geometryType())
        try:
            from qgis.core import QgsWkbTypes

            name = QgsWkbTypes.geometryDisplayString(layer.geometryType())
        except Exception:  # noqa: BLE001  # nosec B110
            pass
    except Exception:  # noqa: BLE001
        return None
    lowered = name.lower()
    for kind in ("polygon", "line", "point"):
        if kind in lowered:
            return kind
    return None


def stack_slot(rank: int, area: float | None, others: Iterable[tuple]) -> int:
















    rules = _stack_rules()
    ratio = rules.get("larger_ratio")
    raster, polygon = _rank_of("raster"), _rank_of("polygon")
    keep_raster = rules.get("raster_over_filled") is True and raster is not None and polygon is not None
    index = 0
    for position, other in enumerate(others):
        other_rank, other_area = other[0], other[1]
        other_fills = other[2] if len(other) > 2 else True
        if other_rank is None:
            continue
        if other_rank > rank:
            if keep_raster and rank == raster and other_rank == polygon and other_fills:
                break
            index = position + 1
            continue
        if (ratio and other_rank == rank and area and other_area and area > 0 and other_area > 0
                and area >= other_area * ratio):
            index = position + 1
            continue
        break
    return index





_SERIES_NUMBER = re.compile(r"(?<![0-9A-Za-z.])(19\d\d|20\d\d|2100)(?![0-9A-Za-z.])")

SERIES_GROUP_MIN = 3


def series_key(name: str) -> tuple[str, float] | None:









    text = str(name or "")
    matches = list(_SERIES_NUMBER.finditer(text))
    if not matches:
        return None
    last = matches[-1]
    rest = (text[:last.start()] + " " + text[last.end():]).lower()


    stem = " ".join(part for part in re.split(r"[\W_]+", rest) if part)
    return (stem, float(last.group(1))) if stem else None


def series_label(name: str) -> str:

    text = str(name or "")
    matches = list(_SERIES_NUMBER.finditer(text))
    if not matches:
        return text.strip()
    last = matches[-1]
    return " ".join((text[:last.start()] + " " + text[last.end():]).split()).strip(" -_,")


def series_slot(rank: int, key: tuple[str, float] | None,
                others: list[tuple[int | None, tuple[str, float] | None]], default_index: int) -> int:








    if key is None:
        return default_index
    stem, number = key
    family = [(index, other[1][1]) for index, other in enumerate(others)
              if other[0] == rank and other[1] is not None and other[1][0] == stem]
    if not family:
        return default_index
    for index, other_number in family:
        if other_number < number:
            return index
    return family[-1][0] + 1





KEEP_PLACE_PROPERTY = "ai_agent/keep_place"


def keep_place(layer) -> None:

    try:
        layer.setCustomProperty(KEEP_PLACE_PROPERTY, True)
    except Exception:  # nosec B110
        pass


def keeps_place(layer) -> bool:





    try:
        if layer.customProperty(KEEP_PLACE_PROPERTY, False):
            return True
        from .zone_of_interest import ZONE_PROPERTY

        return bool(layer.customProperty(ZONE_PROPERTY, ""))
    except Exception:  # noqa: BLE001
        return False






TRUNCATED_COUNT_PROPERTY = "ai_agent/truncated_feature_count"


def mark_truncated_count(layer, count: int) -> None:

    try:
        layer.setCustomProperty(TRUNCATED_COUNT_PROPERTY, int(count))
    except Exception:  # nosec B110
        pass


def feature_count_of(layer) -> int | None:







    try:
        stamped = layer.customProperty(TRUNCATED_COUNT_PROPERTY, None)
    except Exception:  # noqa: BLE001
        stamped = None
    if stamped is not None:
        try:
            return int(stamped)
        except (TypeError, ValueError):
            pass
    try:
        if is_web_service(layer):


            return None
        count = int(layer.featureCount())
    except Exception:  # noqa: BLE001
        return None
    return count if count >= 0 else None


def drawn_extent(layer, crs=None):




















    import math

    if layer is None or is_backdrop(layer):
        return None
    try:
        from qgis.core import QgsCoordinateTransform, QgsProject, QgsRasterLayer, QgsRectangle

        from .context_layers import extent_at_hand
        from .vsi import streamed_in_place

        if not isinstance(layer, QgsRasterLayer) and streamed_in_place(layer):
            return None
        rect = extent_at_hand(layer)
        if rect is None or rect.isNull() or rect.isEmpty():
            return None
        rect = QgsRectangle(rect)
        project = QgsProject.instance()
        target = crs if crs is not None else project.crs()
        source = layer.crs()
        if source.isValid() and target.isValid() and source != target:
            rect = QgsCoordinateTransform(source, target, project).transformBoundingBox(rect)
        values = (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
        if not all(math.isfinite(float(value)) for value in values) or rect.isEmpty():
            return None
        return rect
    except Exception:  # noqa: BLE001
        return None


def drawn_area(layer) -> float | None:

    rect = drawn_extent(layer)
    if rect is None:
        return None
    area = float(rect.width()) * float(rect.height())
    return area if area > 0 else None




_FRESH_PALETTE = (
    "#2a7b88",
    "#2e7d32",
    "#c86446",
    "#3b6eb5",
    "#c68b2c",
    "#7d4e8d",
    "#4f6d8a",
    "#b84b6b",
)


def _is_qgis_default_dark(color) -> bool:

    return (color is not None and color.red() == 35 and color.green() == 35
            and color.blue() == 35 and color.alpha() == 255)


def _is_untouched_default_vector(layer) -> bool:

    from qgis.core import (
        QgsSimpleFillSymbolLayer,
        QgsSimpleLineSymbolLayer,
        QgsSimpleMarkerSymbolLayer,
        QgsSingleSymbolRenderer,
        QgsVectorLayer,
    )
    from qgis.PyQt.QtCore import Qt

    if (not isinstance(layer, QgsVectorLayer) or not layer.isSpatial()
            or keeps_place(layer) or layer.labelsEnabled()
            or layer.diagramRenderer() is not None or layer.opacity() < 0.999):
        return False
    renderer = layer.renderer()
    if not isinstance(renderer, QgsSingleSymbolRenderer):
        return False
    symbol = renderer.symbol()
    if symbol is None or symbol.symbolLayerCount() != 1 or symbol.opacity() < 0.999:
        return False
    sl = symbol.symbolLayer(0)
    if isinstance(sl, QgsSimpleFillSymbolLayer):
        return (sl.brushStyle() == Qt.BrushStyle.SolidPattern
                and sl.strokeStyle() == Qt.PenStyle.SolidLine
                and sl.fillColor().alpha() == 255
                and _is_qgis_default_dark(sl.strokeColor())
                and abs(float(sl.strokeWidth()) - 0.26) < 0.02)
    if isinstance(sl, QgsSimpleLineSymbolLayer):
        return (sl.penStyle() == Qt.PenStyle.SolidLine
                and sl.color().alpha() == 255
                and sl.penCapStyle() == Qt.PenCapStyle.SquareCap
                and sl.penJoinStyle() == Qt.PenJoinStyle.BevelJoin
                and abs(float(sl.width()) - 0.26) < 0.02)
    if isinstance(sl, QgsSimpleMarkerSymbolLayer):
        return (sl.fillColor().alpha() == 255
                and _is_qgis_default_dark(sl.strokeColor())
                and abs(float(sl.size()) - 2.0) < 0.05
                and float(sl.strokeWidth()) <= 0.01)
    return False


def _pick_fresh_color(layer) -> str:

    counts = dict.fromkeys(_FRESH_PALETTE, 0)
    try:
        from qgis.core import QgsProject, QgsSingleSymbolRenderer, QgsVectorLayer

        skip_id = layer.id()
        for other in QgsProject.instance().mapLayers().values():
            if not isinstance(other, QgsVectorLayer) or other.id() == skip_id:
                continue
            renderer = other.renderer()
            symbol = renderer.symbol() if isinstance(renderer, QgsSingleSymbolRenderer) else None
            if symbol is None:
                continue
            name = symbol.color().name().lower()
            if name in counts:
                counts[name] += 1
    except Exception:  # noqa: BLE001
        return _FRESH_PALETTE[0]
    return min(_FRESH_PALETTE, key=lambda code: counts[code])


def style_fresh_vector(layer) -> bool:







    if layer is None or not _is_untouched_default_vector(layer):
        return False
    try:
        from qgis.core import (
            QgsSimpleFillSymbolLayer,
            QgsSimpleLineSymbolLayer,
            QgsSimpleMarkerSymbolLayer,
        )
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtGui import QColor

        sl = layer.renderer().symbol().symbolLayer(0)
        base = QColor(_pick_fresh_color(layer))
        if isinstance(sl, QgsSimpleFillSymbolLayer):
            fill = QColor(base)
            fill.setAlpha(82)
            stroke = base.darker(125)
            stroke.setAlpha(230)
            sl.setFillColor(fill)
            sl.setStrokeColor(stroke)
            sl.setStrokeWidth(0.45)
            sl.setPenJoinStyle(Qt.PenJoinStyle.RoundJoin)
        elif isinstance(sl, QgsSimpleLineSymbolLayer):
            stroke = QColor(base)
            stroke.setAlpha(235)
            sl.setColor(stroke)
            sl.setWidth(0.65)
            sl.setPenCapStyle(Qt.PenCapStyle.RoundCap)
            sl.setPenJoinStyle(Qt.PenJoinStyle.RoundJoin)
        elif isinstance(sl, QgsSimpleMarkerSymbolLayer):
            fill = QColor(base)
            fill.setAlpha(242)
            sl.setFillColor(fill)
            sl.setStrokeColor(QColor(255, 255, 255, 240))
            sl.setStrokeWidth(0.45)
            sl.setSize(3.0)
        else:
            return False
        layer.triggerRepaint()
        layer.emitStyleChanged()
        return True
    except Exception:  # noqa: BLE001
        return False


def fold_colour_bands(layer, root=None) -> None:







    if root is None:
        root = _root()
    try:
        from qgis.core import QgsRasterLayer

        if root is None or not isinstance(layer, QgsRasterLayer):
            return
        renderer = layer.renderer()
        if renderer is None or renderer.type() != "multibandcolor":
            return
        node = root.findLayer(layer.id())
        if node is not None:
            node.setExpanded(False)
    except Exception:  # nosec B110
        pass


def place_new(layer, root=None) -> dict:







    if root is None:
        root = _root()
    if root is None or layer is None:
        return {}
    rank = stack_rank(layer)
    if rank is None or keeps_place(layer):
        follow_tree(layer, root)
        return {}
    try:
        node = root.findLayer(layer.id())
    except Exception:  # noqa: BLE001
        return {}
    if node is None:
        return {}
    parent = node.parent() or root
    others = [child for child in parent.children() if child is not node]
    target = _slot(layer, rank, others)
    under = []
    for child in others[:target]:
        other = _node_layer(child)
        if other is None:
            continue
        try:
            if child.isVisible():
                under.append(other.name())
        except Exception:  # nosec B112
            continue
    moved = move_to_index(node, parent, target)
    if not moved:
        follow_tree(layer, root)
    if parent is not root and _lift_over_backdrops(parent, root):
        moved = True
    return {"moved": moved, "under": under[:MAX_COVERING]}


def skip_vector_probe(layer) -> bool:

    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer) or layer.providerType() == "memory":
        return False
    if layer.providerType() == "virtual" or is_remote_vector(layer):
        return True
    from .host_platform import is_remote_path
    from .snapshot_paths import source_path

    path = source_path(layer)
    return bool(path and is_remote_path(path))






_READS_BY_ROW = frozenset({"GPKG", "ESRI Shapefile", "FlatGeobuf", "SQLite", "Parquet", "Arrow", "MapInfo File",
                           "OpenFileGDB"})
_PARSED_BYTES = 20_000_000
_FILTERED_BYTES = 200_000_000


def slow_first_rows(layer) -> bool:



    from qgis.core import QgsVectorLayer

    if skip_vector_probe(layer):
        return True
    if not isinstance(layer, QgsVectorLayer) or layer.providerType() != "ogr":
        return False
    from .snapshot_paths import source_path

    try:
        by_row = layer.dataProvider().storageType() in _READS_BY_ROW
        size = os.path.getsize(source_path(layer) or "")
    except (AttributeError, OSError, RuntimeError, ValueError):
        return False
    return size > _PARSED_BYTES if not by_row else bool(layer.subsetString()) and size > _FILTERED_BYTES


def _slot_area(layer):
    return None if skip_vector_probe(layer) else drawn_area(layer)


def _slot(layer, rank: int, others: list) -> int:

    key = series_key(layer.name())
    if key is not None:
        keyed = []
        for child in others:
            other = _node_layer(child)
            other_key = series_key(other.name()) if other is not None else None
            keyed.append((stack_rank(other) if other_key and other_key[0] == key[0] else None, other_key))
        slot = series_slot(rank, key, keyed, -1)
        if slot >= 0:
            return slot

    rules = _stack_rules()
    area = _slot_area(layer) if rules.get("larger_ratio") else None
    check_fill = rank == _rank_of("raster") and rules.get("raster_over_filled") is True

    def siblings():


        for child in others:
            other = _node_layer(child)
            kind = stack_kind(other)
            other_rank = _rank_of(kind) if kind else None
            size = _slot_area(other) if area and other_rank == rank else None
            fills = _paints_fill(other) if check_fill and kind == "polygon" else True
            yield other_rank, size, fills

    return stack_slot(rank, area, siblings())


def insert_at_slot(layer) -> bool:












    rank = stack_rank(layer)
    if rank is None or keeps_place(layer):
        return False
    try:
        from qgis.core import QgsLayerTreeRegistryBridge, QgsProject
        from qgis.PyQt.QtCore import QTimer

        bridge = QgsProject.instance().layerTreeRegistryBridge()
        point_type = getattr(QgsLayerTreeRegistryBridge, "InsertionPoint", None)
        if bridge is None or point_type is None or not hasattr(bridge, "layerInsertionPoint"):
            return False
        before = bridge.layerInsertionPoint()
        group, position = before.group, before.position
        if group is None:
            return False
        target = _slot(layer, rank, list(group.children()))
        if target == position:
            return False
        if not _AIMED:


            _AIMED.append((bridge, group, position))
            QTimer.singleShot(0, _put_back)
        bridge.setLayerInsertionPoint(point_type(group, target))
        return True
    except Exception:  # noqa: BLE001
        return False



_AIMED: list = []


def _put_back() -> None:
    if not _AIMED:
        return
    bridge, group, position = _AIMED.pop()
    try:
        from qgis.core import QgsLayerTreeRegistryBridge

        if not qt_deleted(bridge) and not qt_deleted(group):
            bridge.setLayerInsertionPoint(QgsLayerTreeRegistryBridge.InsertionPoint(group, position))
    except Exception:  # nosec B110
        pass


def _lift_over_backdrops(group, root) -> bool:






    lifted = False
    node = group
    while node is not None and node is not root:
        parent = node.parent()
        if parent is None:
            break
        siblings = list(parent.children())
        try:
            here = siblings.index(node)
        except ValueError:
            break
        above = [position for position, other in enumerate(siblings[:here]) if _node_is_backdrop(other)]
        if above and move_to_index(node, parent, above[0]):
            lifted = True
        node = parent
    return lifted


def reset_insertion_point(root=None) -> None:








    _AIMED.clear()
    if root is None:
        root = _root()
    if root is None:
        return
    try:
        from qgis.core import QgsLayerTreeRegistryBridge, QgsProject

        bridge = QgsProject.instance().layerTreeRegistryBridge()
        if bridge is None:
            return
        point = getattr(QgsLayerTreeRegistryBridge, "InsertionPoint", None)
        if point is not None:
            bridge.setLayerInsertionPoint(point(root, 0))
        else:
            bridge.setLayerInsertionPoint(root, 0)
    except Exception:  # nosec B110
        pass


def _move_into_group(group, node, number: float) -> None:

    index = 0
    for child in group.children():
        other = _node_layer(child)
        key = series_key(other.name()) if other is not None else None
        if key is not None and key[1] < number:
            break
        index += 1
    move_to_index(node, group, index)




_RUN_TOKEN = None
_RUN_SERIAL = 0

_ADOPTING: list = []





_RECENT_IDS: list = []
MAX_RECENT_IDS = 40


def note_added(layer_id: str) -> None:

    text = str(layer_id or "")
    if not text:
        return
    if text in _RECENT_IDS:
        _RECENT_IDS.remove(text)
    _RECENT_IDS.append(text)
    del _RECENT_IDS[:-MAX_RECENT_IDS]


def recent_layer_ids(project=None) -> list:

    try:
        if project is None:
            from qgis.core import QgsProject

            project = QgsProject.instance()
        present = project.mapLayers()
    except Exception:  # noqa: BLE001
        return []
    return [layer_id for layer_id in reversed(_RECENT_IDS) if layer_id in present]


def current_run():





    return _RUN_TOKEN


@contextmanager
def read_back():








    _ADOPTING.append(_READ_BACK)
    try:
        yield
    finally:
        _ADOPTING.pop()


_READ_BACK = object()


def reading_back() -> bool:


    return _READ_BACK in _ADOPTING


@contextmanager
def adopted(token):

    _ADOPTING.append(token)
    try:
        yield
    finally:
        _ADOPTING.pop()


class Stacker:












    def __init__(self):
        self._pending: list = []
        self._project = None
        self._placed: list = []
        self._series_groups: dict = {}
        self._grouped: dict = {}
        self._added: list = []
        self.in_call = None
        self._added_ids: list = []

        self.from_task: set = set()

        self._call_of: dict = {}

        self._slotted: set = set()
        self._token = None

    def begin(self) -> None:
        self.end()
        global _RUN_TOKEN, _RUN_SERIAL
        _RUN_SERIAL += 1
        self._token = _RUN_SERIAL
        _RUN_TOKEN = self._token
        try:
            from qgis.core import QgsProject

            project = QgsProject.instance()
            project.layersAdded.connect(self._on_layers_added)
            project.readProject.connect(self._on_project_read)
            self._project = project
            reset_insertion_point()
        except Exception as exc:  # noqa: BLE001
            from .logger import log_warning

            log_warning(f"Layer order: cannot watch the layers a run adds: {exc}")

    def end(self) -> None:
        global _RUN_TOKEN
        if self._token is not None and self._token == _RUN_TOKEN:
            _RUN_TOKEN = None
        self._token = None
        if self._project is not None:
            for signal, slot in ((self._project.layersAdded, self._on_layers_added),
                                 (self._project.readProject, self._on_project_read)):
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            self._project = None
        self._pending = []
        self._added = []
        self._placed = []
        self._series_groups = {}
        self._grouped = {}
        self._added_ids = []
        self.from_task = set()
        self._call_of = {}
        self._slotted = set()

    def _on_layers_added(self, layers) -> None:


        deferred = self._token is not None and self._token in _ADOPTING
        if not deferred and _ADOPTING and _ADOPTING[-1] != self._token:



            return
        if not deferred and self.in_call is not None:
            try:
                if not self.in_call():
                    return
            except Exception:  # noqa: BLE001
                return

        caller = current_call()
        for layer in layers or ():
            if layer is None:
                continue

            self._added.append(layer)
            self._call_of[layer.id()] = caller
            self._added_ids.append(layer.id())
            if deferred:
                self.from_task.add(layer.id())
            note_added(layer.id())
            if not is_backdrop(layer):

                self._pending.append(layer)
                if len(layers) == 1 and insert_at_slot(layer):
                    self._slotted.add(layer.id())

    def _on_project_read(self, *_document) -> None:




        if _READ_BACK in _ADOPTING:
            return
        forgotten = set(self._added_ids)
        if forgotten:
            _RECENT_IDS[:] = [layer_id for layer_id in _RECENT_IDS if layer_id not in forgotten]
        self._added = []
        self._added_ids = []
        self._pending = []
        self._placed = []

    def added_count(self) -> int:

        try:
            from qgis.core import QgsProject
            present = QgsProject.instance().mapLayers()
        except Exception:  # noqa: BLE001
            return 0
        return sum(1 for layer_id in dict.fromkeys(self._added_ids) if layer_id in present)

    def added_total(self) -> int:

        return len(dict.fromkeys(self._added_ids))

    def fresh(self) -> list:






        try:
            from qgis.core import QgsProject
            present = QgsProject.instance().mapLayers()
        except Exception:  # noqa: BLE001
            return []
        out = []
        for layer in self._added:
            try:
                if layer.id() in present:
                    out.append(layer)
            except RuntimeError:  # nosec B112
                continue
        return out

    def place_pending(self) -> dict:

        pending, self._pending = self._pending, []
        out: dict = {}
        if not pending:
            reset_insertion_point()
            return out


        with canvas_frozen():
            for layer in pending:
                if layer is None or qt_deleted(layer):
                    continue
                try:
                    placed = place_new(layer)
                    style_fresh_vector(layer)
                    fold_colour_bands(layer)
                    if (placed.get("moved") or layer.id() in self._slotted) and placed.get("under"):
                        out[layer.name()] = placed["under"]
                except Exception as exc:  # noqa: BLE001
                    from .logger import log_warning

                    log_warning(f"Layer order: new layer not placed: {exc}")
            self._placed.extend(layer for layer in pending if layer is not None and not qt_deleted(layer))
            try:
                self._file_series()
            except Exception as exc:  # noqa: BLE001
                from .logger import log_warning

                log_warning(f"Layer order: series not grouped: {exc}")
        reset_insertion_point()
        return out

    def take_grouped(self) -> dict:

        grouped, self._grouped = self._grouped, {}
        return grouped

    def take_added(self, tool_call_id: str | None = None, in_flight=()) -> list:





        if tool_call_id is None:
            added, self._added = self._added, []
            return added
        waiting = set(in_flight) - {tool_call_id}
        mine, kept = [], []
        for layer in self._added:
            try:
                owner = self._call_of.get(layer.id(), "")
            except RuntimeError:  # nosec B112
                continue
            (kept if owner in waiting else mine).append(layer)
        self._added = kept
        return mine

    def added_by(self, layer) -> str:

        try:
            return self._call_of.get(layer.id(), "")
        except RuntimeError:
            return ""

    def _file_series(self) -> None:








        root = _root()
        if root is None:
            return
        alive = []
        for layer in self._placed:
            try:
                node = root.findLayer(layer.id())
            except Exception:  # noqa: BLE001
                node = None
            if node is not None:
                alive.append((layer, node))
        self._placed = [layer for layer, _ in alive]
        families: dict = {}
        for layer, node in alive:
            if keeps_place(layer):
                continue
            key = series_key(layer.name())
            if key is None:
                continue
            parent = node.parent()
            if parent is not None and parent is not root and parent is not self._series_groups.get(key[0]):
                continue
            families.setdefault(key[0], []).append((key[1], layer, node))
        for stem, members in families.items():
            members.sort(key=lambda item: -item[0])
            group = self._series_groups.get(stem)
            if group is not None and qt_deleted(group):
                group = None
                self._series_groups.pop(stem, None)
            if group is None:
                if len(members) < SERIES_GROUP_MIN:
                    continue
                group = root.addGroup(series_label(members[0][1].name()) or stem)
                self._series_groups[stem] = group
            for number, layer, node in members:
                if node.parent() is group:
                    continue
                _move_into_group(group, node, number)
                self._grouped[layer.name()] = group.name()
            _lift_over_backdrops(group, root)


def canvas_view():

    try:
        import qgis.utils

        iface = getattr(qgis.utils, "iface", None)
        canvas = iface.mapCanvas() if iface is not None else None
        if canvas is None:
            return None
        return canvas.extent(), canvas.mapSettings().destinationCrs()
    except Exception:  # noqa: BLE001
        return None


def in_view(layer, extent, view) -> bool | None:







    from qgis.core import QgsCoordinateTransform, QgsProject

    try:
        if extent is None or extent.isNull():
            return None
        view_extent, view_crs = view
        layer_crs = layer.crs()
        if layer_crs != view_crs and layer_crs.isValid() and view_crs.isValid():
            transform = QgsCoordinateTransform(layer_crs, view_crs, QgsProject.instance())
            extent = transform.transformBoundingBox(extent)
        return bool(extent.intersects(view_extent))
    except Exception:  # noqa: BLE001
        return None


def switched_on(node) -> bool | None:

    try:
        return bool(node.isVisible())
    except Exception:  # noqa: BLE001
        return None
