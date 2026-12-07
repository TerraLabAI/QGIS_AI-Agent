# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import contextlib
import itertools
import math

from qgis.core import Qgis, QgsContrastEnhancement, QgsSingleBandGrayRenderer

from ..core import tuning
from ..core.qt_compat import enum_member
from ..core.tool_registry import coded_fact
from ._compat import composition_mode
from .band_reads import read_ahead
from .elevation_style import band_range, names_elevation
from .processing_guards import computed_hillshade



FIELD_SAMPLE = 20_000

_RASTER_SAMPLE = 250_000


def _rules(section: str) -> dict:

    return tuning.rule_section("style_rules", section)


def skewness(values: list):

    count = len(values)
    if count < 8:
        return None
    import numpy as np

    arr = np.asarray(values, dtype=np.float64)
    diff = arr - float(arr.mean())
    sq = diff * diff
    m2 = float(sq.mean())
    if m2 <= 0.0:
        return None
    m3 = float((sq * diff).mean())
    return m3 / m2 ** 1.5


def _short(number: float) -> str:

    if abs(number) >= 100 or number == int(number):
        return f"{number:,.0f}"
    return f"{number:.3g}"


def graduated_choice(field: str, values: list) -> dict:








    rules = _rules("graduated")
    skewed_mode, even_mode, cut = rules.get("skewed_mode"), rules.get("even_mode"), rules.get("skew_min")
    if not skewed_mode or not even_mode or cut is None:
        return {}
    g1 = skewness(values)
    if g1 is None:
        return {}
    ordered = sorted(values)
    facts = {"field": field, "skewness": round(g1, 1), "median": _short(ordered[len(ordered) // 2]),
             "low": _short(ordered[0]), "high": _short(ordered[-1])}
    if abs(g1) >= cut:
        mode = skewed_mode
        reason = coded_fact(hint="style_graduated_skewed", mode=mode, side="large" if g1 > 0 else "small", **facts)
    else:
        mode = even_mode
        reason = coded_fact(hint="style_graduated_even", mode=mode, **facts)
    out = {"mode": mode, "skewness": round(g1, 2), "reason": reason}
    distinct = sorted(set(values))
    most = rules.get("codes_max_distinct")
    if most and len(distinct) <= most and all(v == int(v) for v in distinct):
        shown = ", ".join(_short(v) for v in distinct[:6]) + ("..." if len(distinct) > 6 else "")
        out["note"] = coded_fact(hint="style_codes_note", field=field, distinct=len(distinct), values=shown)
    return out


def class_counts(values: list, ranges: list[tuple[float, float]]) -> list[int]:







    if not ranges:
        return []
    n_ranges = len(ranges)
    if not values:
        return [0] * n_ranges
    uppers = [high for _, high in ranges]
    if len(values) >= 64 and all(uppers[i] <= uppers[i + 1] for i in range(n_ranges - 1)):
        import numpy as np

        idx = np.searchsorted(np.asarray(uppers, dtype=np.float64), np.asarray(values, dtype=np.float64), side="left")
        np.minimum(idx, n_ranges - 1, out=idx)
        return np.bincount(idx, minlength=n_ranges).tolist()
    counts = [0] * n_ranges
    for value in values:
        for i, high in enumerate(uppers):
            if value <= high:
                counts[i] += 1
                break
        else:
            counts[-1] += 1
    return counts


def dominant_class_note(counts: list[int], field: str, mode_name: str) -> dict:


    rules = _rules("dominant")
    share_min, spread = rules.get("share"), rules.get("spread_modes")
    total = sum(counts)
    if share_min is None or spread is None or total <= 0 or mode_name in spread:
        return {}
    share = max(counts) / total
    if share < share_min:
        return {}
    return coded_fact(hint="style_dominant_class", share=round(share, 3), worst=counts.index(max(counts)) + 1,
                      classes=len(counts), field=field, method=mode_name)





_NEIGHBOUR_FEATURES = 300

_CLOSE_DELTA_E = 10.0


def _lab(color) -> tuple:

    def linear(channel):
        channel = channel / 255.0
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = linear(color.red()), linear(color.green()), linear(color.blue())
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def touching_classes(layer, remote: bool) -> bool:


    from qgis.core import QgsWkbTypes

    polygons = layer.geometryType() == enum_member(QgsWkbTypes, "GeometryType", "PolygonGeometry")
    return polygons and not remote and layer.featureCount() <= _NEIGHBOUR_FEATURES


def closest_class_colours(renderer, touching=None) -> dict:




    colours = {}
    for category in renderer.categories():
        value = category.value()
        if category.renderState() and category.symbol() is not None and not isinstance(value, list) \
                and value is not None and str(value).strip():
            colours[str(value)] = (category.label() or str(value), _lab(category.symbol().color()))
    if len(colours) < 2:
        return {}
    if touching is not None:
        pairs = [(math.dist(colours[a][1], colours[b][1]), a, b) for a, b in touching
                 if a in colours and b in colours]
        found = min(pairs) if pairs else None
        between = "touching features"
    else:
        found = _closest_pair(colours)
        between = "classes"
    if found is None:
        return {}
    closest, a, b = found
    if closest >= _CLOSE_DELTA_E:
        return {}
    return {"closest_colours": {"classes": [colours[a][0], colours[b][0]], "delta_e": round(closest, 1),
                                "between": between,
                                "note": coded_fact(hint="style_close_colours", threshold=_CLOSE_DELTA_E)}}


def _closest_pair(colours: dict):







    cells: dict = {}
    for name, (_label, lab) in colours.items():
        cells.setdefault(tuple(math.floor(c / _CLOSE_DELTA_E) for c in lab), []).append(name)
    best = None
    for (x, y, z), names in cells.items():
        for dx, dy, dz in itertools.product((-1, 0, 1), repeat=3):
            for b, a in itertools.product(cells.get((x + dx, y + dy, z + dz), ()), names):
                if a < b:
                    pair = (math.dist(colours[a][1], colours[b][1]), a, b)
                    if best is None or pair < best:
                        best = pair
    return best if best is not None and best[0] < _CLOSE_DELTA_E else None


_INTEGER_TYPES = ("Byte", "Int8", "UInt16", "Int16", "UInt32", "Int32")


def is_integer_band(layer, band: int) -> bool:
    from qgis.core import Qgis

    kind = layer.dataProvider().dataType(int(band))
    return any(kind == enum_member(Qgis, "DataType", name, None) for name in _INTEGER_TYPES)


def raster_codes(layer, band: int = 1, strict: bool = True) -> list:










    rules = _rules("raster_codes") if strict else {}
    if strict and (not rules.get("max_codes") or not rules.get("max_consecutive")):
        return []
    if strict:
        from ..core.invariants import _is_remote_or_vrt_raster

        if _is_remote_or_vrt_raster(layer):
            return []
    try:
        if not is_integer_band(layer, band):
            return [] if strict else _whole_float_codes(layer, band)
        if strict and names_elevation(layer.name(), layer.source()):
            return []

        found = band_range(layer, band, flat=not strict)
        if found is None:
            return []
        low, high = int(round(found[0])), int(round(found[1]))
        bins = high - low + 1
        if bins < (2 if strict else 1) or bins > 4096:
            return []
        provider = layer.dataProvider()

        histogram = provider.histogram(int(band), bins, low - 0.5, high + 0.5, layer.extent(), _RASTER_SAMPLE)
        counts = list(histogram.histogramVector)
    except Exception:  # noqa: BLE001
        return []
    if len(counts) != bins:
        return []
    codes = [low + i for i, count in enumerate(counts) if count > 0]
    if not strict:
        return codes if 1 <= len(codes) <= 256 else []
    if not 2 <= len(codes) <= rules["max_codes"]:
        return []
    consecutive = codes[-1] - codes[0] + 1 == len(codes)
    if consecutive and len(codes) > rules["max_consecutive"]:
        return []
    return codes


def _whole_float_codes(layer, band: int) -> list:






    import numpy as np
    from qgis.core import Qgis

    provider = layer.dataProvider()
    kind = provider.dataType(int(band))
    dtype = {enum_member(Qgis, "DataType", "Float32", None): np.float32,
             enum_member(Qgis, "DataType", "Float64", None): np.float64}.get(kind)
    if dtype is None:
        return []
    width = max(1, min(500, layer.width()))
    height = max(1, min(500, layer.height()))
    block = provider.block(int(band), layer.extent(), width, height)
    if block is None or not block.isValid():
        return []
    arr = np.frombuffer(block.data(), dtype=dtype)
    nodata = provider.sourceNoDataValue(int(band)) if provider.sourceHasNoDataValue(int(band)) else None
    valid = ~np.isnan(arr)
    if nodata is not None:
        valid &= arr != nodata
    vals = arr[valid]
    if vals.size == 0:
        return []
    if not np.all(np.isfinite(vals)):
        return []
    if np.any(vals != np.floor(vals)):
        return []
    unique = np.unique(vals)
    if unique.size > 256:
        return []
    return [int(v) for v in unique]



_OTHER_GREY = 0x9E / 255

_GREEDY_MAX = 60


def _srgb_oklab(rgb: tuple) -> tuple:
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in rgb)
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def _oklab_srgb(lab: tuple):

    big_l, a, b = lab
    l_, m_, s_ = (big_l + 0.3963377774 * a + 0.2158037573 * b, big_l - 0.1055613458 * a - 0.0638541728 * b,
                  big_l - 0.0894841775 * a - 1.2914855480 * b)
    lc, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    rgb = (4.0767416621 * lc - 3.3077115913 * m + 0.2309699292 * s,
           -1.2684380046 * lc + 2.6097574011 * m - 0.3413193965 * s,
           -0.0041960863 * lc - 0.7034186147 * m + 1.7076147010 * s)
    if any(c < -0.001 or c > 1.001 for c in rgb):
        return None
    return tuple(12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
                 for c in (min(1.0, max(0.0, v)) for v in rgb))


_OKLAB_CANDIDATES: dict[bool, list[tuple[tuple[float, float, float], tuple[float, float, float]]]] = {}
_OTHER_GREY_OKLAB: tuple[float, float, float] | None = None


def _oklab_candidates(areas: bool) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    cached = _OKLAB_CANDIDATES.get(areas)
    if cached is not None:
        return cached
    candidates = []
    for lightness in ((0.88, 0.80, 0.72, 0.64) if areas else (0.74, 0.64, 0.54, 0.44)):
        for chroma in (0.06, 0.10, 0.14):
            for step in range(36):
                hue = math.radians(step * 10)
                lab = (lightness, chroma * math.cos(hue), chroma * math.sin(hue))
                srgb = _oklab_srgb(lab)
                if srgb is not None:
                    candidates.append((lab, srgb))
    _OKLAB_CANDIDATES[areas] = candidates
    return candidates


def category_colors(count: int, areas: bool) -> list:



    from qgis.PyQt.QtGui import QColor

    global _OTHER_GREY_OKLAB
    scheme = _rules("categories").get("area_colours" if areas else "mark_colours") or []
    out = [QColor(hex_) for hex_ in scheme[:count]]
    if count <= len(scheme):
        return out
    taken = [_srgb_oklab((c.redF(), c.greenF(), c.blueF())) for c in out]
    if _OTHER_GREY_OKLAB is None:
        _OTHER_GREY_OKLAB = _srgb_oklab((_OTHER_GREY,) * 3)
    candidates = _oklab_candidates(areas)
    anchors = [*taken, _OTHER_GREY_OKLAB]

    nearest = [min(math.dist(lab, t) for t in anchors) for lab, _ in candidates]
    for _ in range(min(count - len(out), _GREEDY_MAX)):
        pick = max(range(len(candidates)), key=nearest.__getitem__)
        best_lab, best_srgb = candidates[pick]
        out.append(QColor.fromRgbF(*best_srgb))
        nearest = [min(d, math.dist(lab, best_lab)) for (lab, _), d in zip(candidates, nearest)]
        nearest[pick] = -1.0

    return [out[i % len(out)] for i in range(count)]


def diverging_colours(ranges: list) -> tuple:



    from qgis.core import QgsColorBrewerColorRamp

    rule = _rules("diverging")
    if not ranges or not rule.get("ramp") or "min_side_share" not in rule:
        return "", []
    low, high = min(r[0] for r in ranges), max(r[1] for r in ranges)
    if not (low < 0 < high) or min(-low, high) < rule["min_side_share"] * max(-low, high):
        return "", []
    ramp = QgsColorBrewerColorRamp(rule["ramp"], 11, True)
    reach = max(-low, high)
    return rule["ramp"], [ramp.color(min(1.0, max(0.0, 0.5 + 0.5 * ((lo + hi) / 2) / reach))) for lo, hi in ranges]


def code_colors(count: int, ramp=None) -> list:

    if ramp is not None:
        return [ramp.color(i / (count - 1) if count > 1 else 0.0) for i in range(count)]
    return category_colors(count, areas=True)


def paletted_renderer(layer, band: int, codes: list, ramp=None):

    from qgis.core import QgsPalettedRasterRenderer

    colors = code_colors(len(codes), ramp)
    classes = [QgsPalettedRasterRenderer.Class(float(code), color, str(code)) for code, color in zip(codes, colors)]
    return QgsPalettedRasterRenderer(layer.dataProvider(), int(band), classes)


def long_tail_cut(layer, band: int, low: float, high: float) -> dict:






    rules = _rules("stretch")
    lower, upper, ratio = rules.get("cut_low"), rules.get("cut_high"), rules.get("tail_ratio")
    if lower is None or upper is None or ratio is None:
        return {}
    try:
        cut_low, cut_high = read_ahead(("cut", int(band), lower, upper), lambda: tuple(
            layer.dataProvider().cumulativeCut(int(band), lower / 100.0, upper / 100.0, layer.extent(),
                                               _RASTER_SAMPLE)))
        cut_low, cut_high = float(cut_low), float(cut_high)
    except Exception:  # noqa: BLE001
        return {}
    if not (math.isfinite(cut_low) and math.isfinite(cut_high)) or not cut_low < cut_high:
        return {}
    if (high - low) <= ratio * (cut_high - cut_low):
        return {}
    return {"min": cut_low, "max": cut_high,
            "reason": coded_fact(hint="style_long_tail_cut", low=_short(low), high=_short(high),
                                 cut_min=_short(cut_low), cut_max=_short(cut_high), cut_low=lower, cut_high=upper,
                                 kept=round(upper - lower, 1))}


_SCALE_TYPES = {"linear": "Linear", "area": "Area", "flannery": "Flannery", "exponential": "Exponential"}


def proportional_size(renderer, field: str, low: float, high: float, min_size: float, max_size: float,
                      markers: bool) -> str:








    from qgis.core import QgsDataDefinedSizeLegend, QgsProperty, QgsRenderContext, QgsSizeScaleTransformer

    rules = _rules("proportional")
    scale = rules.get("marker_scale" if markers else "line_scale") or "linear"
    exponent = rules.get("marker_exponent" if markers else "line_exponent") or 1.0
    kind = enum_member(QgsSizeScaleTransformer, "ScaleType", _SCALE_TYPES.get(scale, "Linear"), None)
    if kind is None:
        return ""
    applied = False
    for symbol in renderer.symbols(QgsRenderContext()):
        prop = QgsProperty.fromField(field)
        prop.setTransformer(QgsSizeScaleTransformer(kind, low, high, min_size, max_size, 0, exponent))
        if markers and hasattr(symbol, "setDataDefinedSize"):
            symbol.setDataDefinedSize(prop)
            applied = True
        elif not markers and hasattr(symbol, "setDataDefinedWidth"):
            symbol.setDataDefinedWidth(prop)
            applied = True
    if not applied:
        return ""
    if markers and hasattr(renderer, "setDataDefinedSizeLegend"):
        with contextlib.suppress(Exception):
            legend = QgsDataDefinedSizeLegend()
            collapsed = enum_member(QgsDataDefinedSizeLegend, "LegendType", "LegendCollapsed", None)
            if collapsed is not None:
                legend.setLegendType(collapsed)
            legend.setTitle(field)
            renderer.setDataDefinedSizeLegend(legend)
    return scale if scale in _SCALE_TYPES else "linear"


_STYLE_CATEGORIES_CACHE = None


def _style_categories():
    global _STYLE_CATEGORIES_CACHE
    if _STYLE_CATEGORIES_CACHE is not None:
        return _STYLE_CATEGORIES_CACHE
    from qgis.core import QgsMapLayer

    wanted = None
    for name in ("Symbology", "Labeling", "Diagrams"):
        member = enum_member(QgsMapLayer, "StyleCategory", name, None)
        if member is not None:
            wanted = member if wanted is None else wanted | member
    _STYLE_CATEGORIES_CACHE = wanted
    return wanted


def carry_style(source, target, algorithm_id: str, replace: bool = False) -> dict:











    from qgis.core import QgsRasterLayer, QgsReadWriteContext, QgsRenderContext, QgsVectorLayer
    from qgis.PyQt.QtXml import QDomDocument

    if source is None or target is None or source.id() == target.id():
        return {}
    names: set = set()
    if isinstance(source, QgsVectorLayer) and isinstance(target, QgsVectorLayer):
        renderer, current = source.renderer(), target.renderer()
        if renderer is None or current is None or (current.type() != "singleSymbol" and not replace):
            return {}
        styled = renderer.type() != "singleSymbol" or source.labelsEnabled() or source.diagramRenderer() is not None
        if not styled or source.geometryType() != target.geometryType():
            return {}
        names = set(target.fields().names())
        try:
            used = set(renderer.usedAttributes(QgsRenderContext()))
        except Exception:  # noqa: BLE001
            return {}
        if not used <= names:
            return {}
    elif isinstance(source, QgsRasterLayer) and isinstance(target, QgsRasterLayer):
        if (algorithm_id not in tuning.check_algs("raster_keeps_values", ())
                or source.bandCount() != target.bandCount()):
            return {}
        if source.renderer() is None:
            return {}
    else:
        return {}
    categories = _style_categories()
    if categories is None:
        return {}
    document = QDomDocument("qgis")
    try:
        message = source.exportNamedStyle(document, QgsReadWriteContext(), categories)
        if message:
            return {}
        imported = target.importNamedStyle(document, categories)
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(imported, tuple) and imported and not imported[0]:
        return {}
    if isinstance(target, QgsVectorLayer):


        target.setOpacity(source.opacity())

        with contextlib.suppress(Exception):
            settings = target.labeling().settings() if target.labeling() is not None else None
            if settings is not None and not settings.isExpression and settings.fieldName not in names:
                target.setLabelsEnabled(False)
    target.triggerRepaint()
    kind = source.renderer().type() if source.renderer() is not None else ""
    return {"from": source.name(), "renderer": kind,
            "note": "the output keeps the input's style, so its colours and classes read the same"}


def style_computed_hillshade(layer) -> dict:











    if not computed_hillshade(layer):
        return {}
    try:
        style_hillshade(layer, 1.0)
        mode = composition_mode("multiply")
        if mode is not None:
            layer.setBlendMode(mode)
        layer.triggerRepaint()
    except Exception:  # noqa: BLE001
        return {}
    return {"renderer": "singlebandgray 0-255", "blend": "multiply" if mode is not None else "normal",
            "note": coded_fact(hint="style_hillshade_already_styled", layer=layer.name())}


def _stretch_algorithm():
    for owner in (
        QgsContrastEnhancement,
        getattr(QgsContrastEnhancement, "ContrastEnhancementAlgorithm", None),
        getattr(Qgis, "ContrastEnhancementAlgorithm", None),
    ):
        value = getattr(owner, "StretchToMinimumMaximum", None) if owner is not None else None
        if value is not None:
            return value
    return None


def style_hillshade(layer, opacity: float):

    provider = layer.dataProvider()
    renderer = QgsSingleBandGrayRenderer(provider, 1)
    enhancement = QgsContrastEnhancement(provider.dataType(1))
    algorithm = _stretch_algorithm()
    if algorithm is not None:
        enhancement.setContrastEnhancementAlgorithm(algorithm, True)
    enhancement.setMinimumValue(0.0)
    enhancement.setMaximumValue(255.0)
    renderer.setContrastEnhancement(enhancement)
    renderer.setOpacity(opacity)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
