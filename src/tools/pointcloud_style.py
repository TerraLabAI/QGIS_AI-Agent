# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import math

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsColorRampShader,
    QgsContrastEnhancement,
    QgsGradientColorRamp,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsPointCloudAttributeByRampRenderer,
    QgsPointCloudCategory,
    QgsPointCloudClassifiedRenderer,
    QgsPointCloudLayer,
    QgsPointCloudRgbRenderer,
    QgsStyle,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QSize
from qgis.PyQt.QtGui import QColor

from ..core.qt_compat import enum_member
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ._compat import SHADER_CLASS_CONTINUOUS, SHADER_INTERPOLATED
from ._layers import resolve_layer
from .render_wait import finish_on_main

TOOL = "configure_pointcloud_style"
_MODES = ("rgb", "classification", "elevation_ramp")
_RENDERERS = {"rgb": "rgb", "classification": "classified", "elevation_ramp": "ramp"}
_DEFAULT_RAMP_STOPS = (
    (0.0, "#440154"),
    (0.25, "#3b528b"),
    (0.5, "#21918c"),
    (0.75, "#5ec962"),
    (1.0, "#fde725"),
)


def register_pointcloud_style_tools(registry: ToolRegistry):

    registry.register(Tool(
        name="configure_pointcloud_style",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Style the point cloud {layer_name}"),
        input_schema={
            "type": "object",
            "properties": {
                "layer_name": {"type": "string"},
                "mode": {"type": "string", "enum": list(_MODES)},
                "red_attribute": {"type": "string"}, "green_attribute": {"type": "string"},
                "blue_attribute": {"type": "string"}, "attribute": {"type": "string"},
                "minimum": {"type": "number"}, "maximum": {"type": "number"},
                "color_ramp": {"type": "string"}, "z_scale": {"type": "number", "exclusiveMinimum": 0},
                "z_offset": {"type": "number"}, "elevation_limit": {"type": "number"},
            },
            "required": ["layer_name", "mode"],
        },
        handler=_configure_pointcloud_style,
    ))


def give_3d_renderer(layer) -> bool:







    if not isinstance(layer, QgsPointCloudLayer) or layer.renderer3D() is not None:
        return False
    if not layer.sync3DRendererTo2DRenderer():
        return False
    try:
        from qgis._3d import QgsPointCloudLayer3DRenderer
    except ImportError:
        return False
    renderer = QgsPointCloudLayer3DRenderer()
    renderer.convertFrom2DRenderer(layer.renderer())
    layer.setRenderer3D(renderer)
    return True


def _attributes(layer) -> dict:

    attrs = layer.attributes()
    return {attrs.at(index).name().casefold(): attrs.at(index).name() for index in range(attrs.count())}


def _attribute(attributes: dict, requested: str, label: str) -> tuple[str | None, dict | None]:
    actual = attributes.get(str(requested or "").casefold())
    if actual:
        return actual, None
    available = ", ".join(sorted(attributes.values())[:20]) or "none"
    return None, tool_error(f"{label} attribute {requested!r} is not on this point cloud.", "INVALID_ARGS",
                            f"Available: {available}.")


def _renderer_available(mode: str) -> bool:

    registry = QgsApplication.pointCloudRendererRegistry()
    return registry is not None and _RENDERERS[mode] in registry.renderersList()



_SENTINEL_ABS = 1e300


def _finite(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if (math.isfinite(number) and abs(number) < _SENTINEL_ABS) else None


def _valid_pair(low, high) -> tuple[float, float] | None:
    lo, hi = _finite(low), _finite(high)
    if lo is not None and hi is not None and lo < hi:
        return lo, hi
    return None


def _read_stat_bound(attr_stats, field: str):


    raw = getattr(attr_stats, field, None)
    return raw() if callable(raw) else raw


def _stats_bounds(stats_obj, attribute: str) -> tuple[float, float] | None:
    if stats_obj is None:
        return None


    min_fn = getattr(stats_obj, "minimum", None)
    max_fn = getattr(stats_obj, "maximum", None)
    if callable(min_fn) and callable(max_fn):
        try:
            pair = _valid_pair(min_fn(attribute), max_fn(attribute))
            if pair is not None:
                return pair
        except Exception:  # noqa: BLE001  # nosec B110
            pass
    try:
        attr_stats = stats_obj.statisticsOf(attribute)
        if attr_stats is None or getattr(attr_stats, "count", None) == 0:
            return None
        return _valid_pair(_read_stat_bound(attr_stats, "minimum"), _read_stat_bound(attr_stats, "maximum"))
    except Exception:  # noqa: BLE001
        return None


def _box_z_bounds(box) -> tuple[float, float] | None:
    if box is None:
        return None
    try:
        if hasattr(box, "isNull") and box.isNull():
            return None
        if hasattr(box, "zMinimum") and hasattr(box, "zMaximum"):
            return _valid_pair(box.zMinimum(), box.zMaximum())
    except Exception:  # noqa: BLE001
        return None
    return None


def _z_fallback_bounds(layer) -> tuple[float, float] | None:

    for getter in (lambda: layer.extent3D(), lambda: layer.dataProvider().extent3D()):
        try:
            pair = _box_z_bounds(getter())
            if pair is not None:
                return pair
        except Exception:  # noqa: BLE001  # nosec B112
            continue
    try:
        elevation = layer.elevationProperties()
        calc = getattr(elevation, "calculateZRange", None)
        if callable(calc):
            z_range = calc(layer)
            if (z_range is not None and not (hasattr(z_range, "isInfinite") and z_range.isInfinite())
                    and hasattr(z_range, "lower") and hasattr(z_range, "upper")):
                pair = _valid_pair(z_range.lower(), z_range.upper())
                if pair is not None:
                    return pair
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    try:
        pair = _box_z_bounds(layer.extent())
        if pair is not None:
            return pair
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    try:
        provider = layer.dataProvider()
        meta = provider.originalMetadata() if provider is not None and hasattr(provider, "originalMetadata") else None
        if isinstance(meta, dict):
            pair = _valid_pair(meta.get("minz"), meta.get("maxz"))
            if pair is not None:
                return pair
            bounds = meta.get("bounds")
            if isinstance(bounds, (list, tuple)) and len(bounds) >= 6:
                pair = _valid_pair(bounds[2], bounds[5])
                if pair is not None:
                    return pair
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    return None


def _auto_bounds(layer, attribute: str) -> tuple[float | None, float | None]:

    for provider_stats in (
        lambda: layer.statistics(),
        lambda: layer.dataProvider().metadataStatistics()
        if layer.dataProvider() is not None and hasattr(layer.dataProvider(), "metadataStatistics") else None,
    ):
        try:
            pair = _stats_bounds(provider_stats(), attribute)
        except Exception:  # noqa: BLE001
            pair = None
        if pair is not None:
            return pair
    if attribute.casefold() == "z":
        z_pair = _z_fallback_bounds(layer)
        if z_pair is not None:
            return z_pair
    attrs = layer.attributes()
    for index in range(attrs.count()):
        if attrs.at(index).name() == attribute:

            return _FULL_RANGE.get(attrs.at(index).displayType().lower(), (None, None))
    return None, None


def _range(layer, attribute: str, minimum, maximum) -> tuple[float | None, float | None, dict | None]:
    explicit_low = minimum is not None
    explicit_high = maximum is not None
    low = _finite(minimum) if explicit_low else None
    high = _finite(maximum) if explicit_high else None
    if (explicit_low and low is None) or (explicit_high and high is None):
        return None, None, tool_error("minimum must be below maximum and both must be finite.", "INVALID_ARGS")
    if low is None or high is None:
        auto_low, auto_high = _auto_bounds(layer, attribute)
        if low is None:
            low = auto_low
        if high is None:
            high = auto_high
    if low is None or high is None:
        return None, None, tool_error(f"QGIS has no numeric range for {attribute!r} on this point cloud.",
                                      "EXECUTION_FAILED", hint="pointcloud_range_unknown")
    if not (math.isfinite(low) and math.isfinite(high) and low < high):
        if explicit_low or explicit_high:
            return None, None, tool_error("minimum must be below maximum and both must be finite.", "INVALID_ARGS")
        return None, None, tool_error(f"QGIS has no numeric range for {attribute!r} on this point cloud.",
                                      "EXECUTION_FAILED", hint="pointcloud_range_unknown")
    return low, high, None


def _ramp(name: str):
    style = QgsStyle.defaultStyle()
    ramp = style.colorRamp(name) if name else None
    if ramp is None and name:
        matches = [candidate for candidate in style.colorRampNames() if candidate.casefold() == name.casefold()]
        ramp = style.colorRamp(matches[0]) if matches else None
    return ramp


def _populate_shader(shader, color_ramp, low: float, high: float, stops: int = 5) -> None:

    ramp = color_ramp if color_ramp is not None else _ramp("Viridis")
    if ramp is not None and hasattr(ramp, "clone"):
        shader.setSourceColorRamp(ramp.clone())
    classify = getattr(shader, "classifyColorRamp", None)
    if callable(classify) and ramp is not None and low != high:
        try:
            classify(stops)
        except TypeError:
            try:
                classify()
            except Exception:  # noqa: BLE001  # nosec B110
                pass
        except Exception:  # noqa: BLE001  # nosec B110
            pass
    items = []
    get_items = getattr(shader, "colorRampItemList", None)
    if callable(get_items):
        try:
            items = list(get_items() or ())
        except Exception:  # noqa: BLE001
            items = []
    if len(items) >= 2:
        return
    built = []
    if ramp is not None and callable(getattr(ramp, "color", None)):
        for idx in range(stops):
            t = idx / float(stops - 1)
            val = low + (high - low) * t
            built.append(QgsColorRampShader.ColorRampItem(val, ramp.color(t), f"{val:g}"))
    else:
        for offset, hex_color in _DEFAULT_RAMP_STOPS:
            val = low + (high - low) * offset
            built.append(QgsColorRampShader.ColorRampItem(val, QColor(hex_color), f"{val:g}"))
    shader.setColorRampItemList(built)






_LOOK_PX = 128
_LOOK_S = 6.0
_FULL_RANGE = {"unsigned short": (0.0, 65535.0), "character": (0.0, 255.0), "unsigned character": (0.0, 255.0)}


def _look(layer, renderer) -> list:


    if _statistics_state(layer) == "Calculating":

        options = QgsPointCloudLayer.LayerOptions()
        options.skipStatisticsCalculation = True
        layer = QgsPointCloudLayer(layer.source(), layer.name(), layer.dataProvider().name(), options)
    layer.setRenderer(renderer)
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(layer.crs())
    settings.setExtent(layer.extent())
    settings.setOutputSize(QSize(_LOOK_PX, _LOOK_PX))
    settings.setBackgroundColor(QColor(0, 0, 0, 0))
    settings.setFlag(enum_member(QgsMapSettings, "Flag", "Antialiasing"), False)
    job = QgsMapRendererParallelJob(settings)
    job.start()
    if not finish_on_main(job, _LOOK_S):
        return []
    image = job.renderedImage()
    pixels = (image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height()))
    return [(c.red(), c.green(), c.blue()) for c in pixels if c.alpha() == 255]


def _statistics_state(layer) -> str:

    state = getattr(layer, "statisticsCalculationState", None)
    if not callable(state):
        return ""
    now = state()
    return next((name for name in ("Calculated", "Calculating") if now == enum_member(
        QgsPointCloudLayer, "PointCloudStatisticsCalculationState", name, None)), "")


def _statistics_ready(layer) -> bool:
    return _statistics_state(layer) == "Calculated"


def _rgb_renderer(channels, top: float = 0.0):

    renderer = QgsPointCloudRgbRenderer()
    for channel, name in zip(("Red", "Green", "Blue"), channels):
        getattr(renderer, f"set{channel}Attribute")(name)
        if top:

            stretch = QgsContrastEnhancement(enum_member(Qgis, "DataType", "UInt16"))
            stretch.setMinimumValue(0)
            stretch.setMaximumValue(top)
            stretch.setContrastEnhancementAlgorithm(enum_member(
                QgsContrastEnhancement, "ContrastEnhancementAlgorithm", "StretchToMinimumMaximum"))
            getattr(renderer, f"set{channel}ContrastEnhancement")(stretch)
    return renderer


def _colour_top(layer, channels) -> float | None:


    if _statistics_ready(layer):
        highs = [bounds[1] for bounds in (_stats_bounds(layer.statistics(), c) for c in channels) if bounds]
        if highs:
            return 65535.0 if max(highs) > 255 else 255.0
    for top in (65535.0, 255.0):

        seen = _look(layer, _rgb_renderer(channels, top))
        if not seen:
            return None
        if max(max(colour) for colour in seen) > 1:
            return top
    return 0.0


def _classes_seen(layer, attribute: str) -> set:

    marks = [QgsPointCloudCategory(value, QColor(value, 0, 0), str(value)) for value in range(256)]
    return {red for red, _green, _blue in _look(layer, QgsPointCloudClassifiedRenderer(attribute, marks))}


def _classified_renderer(layer, attribute: str, seen: set | None = None):


    categories = QgsApplication.pointCloudRendererRegistry().classificationAttributeCategories(layer)
    if not _statistics_ready(layer):
        categories = categories or QgsPointCloudClassifiedRenderer.defaultCategories()
        known = {category.value() for category in categories}
        for value in sorted((_classes_seen(layer, attribute) if seen is None else seen) - known):
            categories.append(QgsPointCloudCategory(value, QColor.fromHsv(value * 47 % 360, 160, 200), str(value)))
    return QgsPointCloudClassifiedRenderer(attribute, categories)


def _ramp_renderer(attribute: str, low: float, high: float, color_ramp=None):
    shader = QgsColorRampShader(low, high)
    shader.setColorRampType(SHADER_INTERPOLATED)
    shader.setClassificationMode(SHADER_CLASS_CONTINUOUS)
    _populate_shader(shader, color_ramp, low, high)
    renderer = QgsPointCloudAttributeByRampRenderer()
    renderer.setAttribute(attribute)
    renderer.setMinimum(low)
    renderer.setMaximum(high)
    renderer.setColorRampShader(shader)
    return renderer


def _where_points_are(layer, attribute: str, low: float, high: float) -> tuple[float, float]:







    cut = False
    for _attempt in range(7):
        greys = QgsGradientColorRamp(QColor(0, 0, 0), QColor(255, 255, 255))
        seen = sorted(red for red, _green, _blue in _look(layer, _ramp_renderer(attribute, low, high, greys)))
        if not seen:
            break
        width = high - low
        bottom, top = seen[len(seen) // 50], seen[-1 - len(seen) // 50]
        if not cut and (bottom == 0 or top == 255) and attribute.casefold() == "z":
            low, high = low - 8 * width * (bottom == 0), high + 8 * width * (top == 255)
            continue
        low, high = max(low, low + width * (bottom - 1) / 255), min(high, low + width * (top + 1) / 255)
        cut = True
        if high - low > width / 4:
            break
    return low, high


def style_first_time(layer) -> str:


    attributes = _attributes(layer)
    channels = [attributes.get(name) for name in ("red", "green", "blue")]
    if all(channels):
        top = _colour_top(layer, channels)
        if top != 0.0:
            layer.setRenderer(_rgb_renderer(channels, top if top and top > 255 else 0.0))
            return "rgb"
    classes = attributes.get("classification")
    seen = _classes_seen(layer, classes) if classes else set()
    if seen - {0, 1}:
        layer.setRenderer(_classified_renderer(layer, classes, seen))
        return "classification"
    low, high = _auto_bounds(layer, "Z")
    if low is None:
        return ""
    layer.setRenderer(_ramp_renderer("Z", *_where_points_are(layer, "Z", low, high)))
    return "elevation_ramp"


def _configure_pointcloud_style(args: dict) -> dict:

    layer = resolve_layer(str(args.get("layer_name") or ""))
    if layer is None:
        return tool_error(f"Layer {args.get('layer_name')!r} was not found.", "LAYER_NOT_FOUND")
    if not isinstance(layer, QgsPointCloudLayer):
        return tool_error(f"{layer.name()!r} is not a point-cloud layer.", "INVALID_ARGS",
                          hint="pointcloud_style_kinds")
    mode = str(args.get("mode") or "")
    if mode not in _MODES:
        return tool_error(f"mode {mode!r} is not supported.", "INVALID_ARGS", hint="pointcloud_style_modes")
    if not _renderer_available(mode):
        return tool_error(f"This QGIS build does not provide the {mode} point-cloud renderer.", "EXECUTION_FAILED")

    attributes = _attributes(layer)
    result = {"layer_name": layer.name(), "mode": mode}
    if mode == "rgb":
        channels = []
        for key, default in (("red_attribute", "Red"), ("green_attribute", "Green"), ("blue_attribute", "Blue")):
            actual, error = _attribute(attributes, args.get(key) or default, key.replace("_", " "))
            if error:
                return error
            channels.append(actual)
        top = _colour_top(layer, channels)
        renderer = _rgb_renderer(channels, top if top and top > 255 else 0.0)
        result["attributes"] = {"red": channels[0], "green": channels[1], "blue": channels[2]}
    elif mode == "classification":
        attribute, error = _attribute(attributes, args.get("attribute") or "Classification", "classification")
        if error:
            return error
        renderer = _classified_renderer(layer, attribute)
        result["attribute"] = attribute
    else:
        attribute, error = _attribute(attributes, args.get("attribute") or "Z", "elevation")
        if error:
            return error
        low, high, error = _range(layer, attribute, args.get("minimum"), args.get("maximum"))
        if error:
            return error
        ramp_name = str(args.get("color_ramp") or "")
        color_ramp = _ramp(ramp_name)
        if ramp_name and color_ramp is None:
            return tool_error(f"Colour ramp {ramp_name!r} was not found.", "INVALID_ARGS",
                              hint="pointcloud_ramp_unknown")
        if args.get("minimum") is None and args.get("maximum") is None and not _statistics_ready(layer):
            low, high = _where_points_are(layer, attribute, low, high)
        renderer = _ramp_renderer(attribute, low, high, color_ramp)
        result.update({"attribute": attribute, "minimum": low, "maximum": high,
                       **({"color_ramp": ramp_name} if ramp_name else {})})

    layer.setRenderer(renderer)
    if give_3d_renderer(layer):
        result["renderer_3d"] = "from 2D style"
    elevation = layer.elevationProperties()
    if args.get("z_scale") is not None:
        elevation.setZScale(float(args["z_scale"]))
        result["z_scale"] = float(args["z_scale"])
    if args.get("z_offset") is not None:
        elevation.setZOffset(float(args["z_offset"]))
        result["z_offset"] = float(args["z_offset"])
    limit = args.get("elevation_limit")
    setter = getattr(elevation, "setElevationLimit", None)
    if limit is not None and callable(setter):
        setter(float(limit))
        result["elevation_limit"] = float(limit)
    elif limit is not None:
        result["elevation_limit_note"] = "This QGIS version has no point-cloud elevation limit API."
    layer.triggerRepaint()
    return result
