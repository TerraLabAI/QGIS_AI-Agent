# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
























from __future__ import annotations

import math
import os
import time

from qgis.core import QgsLayoutItemMap, QgsProject, QgsRasterLayer, QgsRectangle

from ..core import net
from ..core.host_platform import is_remote_path, remove_quietly
from ..core.logger import log, log_warning
from ..core.numbers import as_int
from ..core.snapshot_paths import layer_file_path
from ..core.vsi import thread_options
from ._layers import resolve_layer
from .band_reads import hand_over
from .elevation_style import min_max_stats
from .georeference_tools import _build_overviews
from .style_defaults import _RASTER_SAMPLE, _rules

LARGE_RASTER_PIXELS = 25_000_000



_SHORT_CALL_BUILD_S = 25.0

_RENDER_BUILD_S = 120.0
_PACE_KNOWN_S = 3.0
_TOO_LONG = "it would take too long for this call"


def _layout_named(args: dict):

    manager = QgsProject.instance().layoutManager()
    wanted = str(args.get("layout_name") or "").strip()
    if wanted:
        return manager.layoutByName(wanted)
    try:
        layouts = list(manager.printLayouts())
    except (AttributeError, RuntimeError):
        return None
    return layouts[0] if len(layouts) == 1 else None


def _map_layers(item) -> list:

    project = QgsProject.instance()
    try:
        if item.keepLayerSet():
            return list(item.layers())
        if item.followVisibilityPreset():
            return list(project.mapThemeCollection().mapThemeVisibleLayers(item.followVisibilityPresetName()))
    except (AttributeError, RuntimeError):
        pass
    return [node.layer() for node in project.layerTreeRoot().findLayers() if node.isVisible()]


def _needs_overviews(layer) -> str | None:

    if not isinstance(layer, QgsRasterLayer) or layer.providerType() != "gdal":
        return None
    try:
        if int(layer.width()) * int(layer.height()) < LARGE_RASTER_PIXELS:
            return None
        if layer.dataProvider().hasPyramids():
            return None
    except (AttributeError, RuntimeError):
        return None
    path = layer_file_path(layer)
    if not path or is_remote_path(path) or path.lower().endswith(".vrt"):
        return None
    return path


def layout_rasters(layout) -> dict:

    found = {}
    if layout is None or getattr(layout, "pageCollection", None) is None:
        return found
    for item in layout.items():
        if not isinstance(item, QgsLayoutItemMap):
            continue
        for layer in _map_layers(item):
            if layer is None or layer.id() in found:
                continue
            path = _needs_overviews(layer)
            if path:
                found[layer.id()] = path
    return found


def _levels(width: int, height: int) -> list:
    size, levels, level = max(width, height), [], 2
    while size / level >= 256:
        levels.append(level)
        level *= 2
    return levels


def _build(path: str, seconds: float | None = None) -> str:


    from osgeo import gdal

    ovr = path + ".ovr"
    existed = os.path.exists(ovr)
    cancel = net.current_cancel_check()
    started, late = time.monotonic(), []

    def progress(complete, _message, _data):
        if seconds is not None:
            spent = time.monotonic() - started
            if spent > _PACE_KNOWN_S and spent > seconds * complete:
                late.append(True)
                return 0
        return 0 if cancel is not None and cancel() else 1

    try:

        dataset = gdal.Open(path, gdal.GA_ReadOnly)
    except Exception as exc:  # noqa: BLE001
        return str(exc) or "GDAL could not open it"
    if dataset is None:
        return "GDAL could not open it"
    failure, band = "", None
    try:
        band = dataset.GetRasterBand(1)

        method = "NEAREST" if band is not None and band.GetColorTable() is not None else "AVERAGE"
        levels = _levels(dataset.RasterXSize, dataset.RasterYSize)
        if levels:


            with thread_options(gdal, GDAL_NUM_THREADS="ALL_CPUS"):
                _build_overviews(gdal, dataset, method, levels, progress)


            if band is None or band.GetOverviewCount() < 1:
                failure = gdal.GetLastErrorMsg() or "no overview was written"
    except Exception as exc:  # noqa: BLE001
        failure = str(exc) or type(exc).__name__

    band = None
    del dataset
    if late:
        failure = _TOO_LONG
    if cancel is not None and cancel():
        failure = failure or "stopped"
    if failure and not existed:

        remove_quietly(ovr)
    return failure


def _work_for(wanted: dict, before: str, reads: dict | None = None, build_s: float | None = None):







    def work():
        built, late, started = [], False, time.perf_counter()
        for layer_id, path in wanted.items():
            left = None if build_s is None else build_s - (time.perf_counter() - started)
            reason = _TOO_LONG if left is not None and left <= 0 else _build(path, left)
            late = late or reason == _TOO_LONG
            if reason:
                log_warning(f"Overviews not built for {path}: {reason}")
            else:
                built.append(layer_id)
        seconds = round(time.perf_counter() - started, 1)
        answers = {}
        if reads:
            answers = (_sampled(reads, path) if late else None) or _read(reads, reopen=bool(built))

        def finish() -> dict:
            if reads:
                hand_over(reads["layer_id"], answers)
                reads.pop("clone", None)
            names = []
            for layer_id in built:
                layer = QgsProject.instance().mapLayer(layer_id)
                if layer is None:
                    continue
                try:
                    layer.dataProvider().reloadData()
                    layer.triggerRepaint()
                except (AttributeError, RuntimeError) as exc:
                    log_warning(f"{layer.name()} not reopened on its overviews: {exc}")
                    continue
                names.append(layer.name())
            if names:
                log(f"Overviews built in {seconds} s before {before}: {', '.join(names)}")
            return {"overviews_built": names, "seconds": seconds} if names else {}

        if reads:
            finish.release = lambda: reads.pop("clone", None)
        return finish

    return work


def prepare_layout(args: dict, build_s: float | None = None):

    wanted = layout_rasters(_layout_named(args))
    return _work_for(wanted, "drawing the layout", build_s=build_s) if wanted else None


def prepare_layout_map(args: dict):



    wanted = layout_rasters(_layout_named(args))
    project = QgsProject.instance()
    names = [str(name) for name in args.get("layers") or [] if str(name).strip()]
    if names:
        layers = [resolve_layer(name) for name in names]
    elif str(args.get("map_theme") or "").strip():
        layers = list(project.mapThemeCollection().mapThemeVisibleLayers(str(args["map_theme"]).strip()))
    else:
        layers = [node.layer() for node in project.layerTreeRoot().findLayers() if node.isVisible()]
    for layer in layers:
        path = _needs_overviews(layer) if layer is not None else None
        if path:
            wanted[layer.id()] = path
    return _work_for(wanted, "adding it to the layout", build_s=_SHORT_CALL_BUILD_S) if wanted else None



_MEASURED_STYLES = ("singleband_pseudocolor", "singleband_gray", "multiband_color")


def _requested_cut(args: dict) -> tuple | None:

    raw = args.get("cumulative_cut")
    if raw in (None, "", []):
        return (2.0, 98.0)
    try:
        low, high = (float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    return (low, high) if 0 <= low < high <= 100 else None


def _typed_float(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def prepare_layer_style(args: dict):

    layer = resolve_layer(str(args.get("layer_name") or ""))
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid() or layer.bandCount() != 1:
        return None
    raster_args = {
        "layer_name": args.get("layer_name"),
        "style_type": "singleband_pseudocolor",
        "band": args.get("band") or 1,
    }
    path = _needs_overviews(layer)
    reads = _plan_reads(layer, raster_args)
    if not path and not reads:
        return None
    return _work_for({layer.id(): path} if path else {}, "measuring its range for the style", reads,
                     build_s=_SHORT_CALL_BUILD_S)


def prepare_raster_style(args: dict):






    style = str(args.get("style_type") or "")
    if style not in _MEASURED_STYLES:
        return None
    typed = args.get("min_value") is not None and args.get("max_value") is not None
    cut_empty = args.get("cumulative_cut") in (None, "", [])
    min_max = args.get("min_max")
    if typed and cut_empty and (min_max == "min_max" or (style == "multiband_color" and min_max is None)):
        return None

    layer = resolve_layer(str(args.get("layer_name") or ""))
    path = _needs_overviews(layer)
    reads = _plan_reads(layer, args)
    if not path and not reads:
        return None
    return _work_for({layer.id(): path} if path else {}, "measuring its range for the style", reads,
                     build_s=_SHORT_CALL_BUILD_S)


_STATS_SAMPLE = 250_000


def _bands(args: dict, count: int) -> list:
    style = str(args.get("style_type") or "")
    names = (("red_band", 1), ("green_band", 2), ("blue_band", 3)) if style == "multiband_color" else (("band", 1),)
    out = []
    for name, fallback in names:
        band = as_int(args.get(name, fallback))
        if band is None:
            continue
        if 1 <= band <= count and band not in out:
            out.append(band)
    return out


def _plan_reads(layer, args: dict) -> dict | None:


    if not isinstance(layer, QgsRasterLayer) or layer.providerType() != "gdal":
        return None
    try:
        provider = layer.dataProvider()
        bands = _bands(args, provider.bandCount())
        if not bands:
            return None
        style = str(args.get("style_type") or "")
        cut_given = args.get("cumulative_cut") not in (None, "", [])
        limits = args.get("min_max") or ("cumulative_cut" if cut_given else None)
        if limits == "cumulative_cut":
            mode = "cut"
            cut = _requested_cut(args)
        elif limits == "min_max":
            mode = "min_max"
            cut = None
        else:
            mode = "auto"
            if style == "multiband_color":
                cut = None
            else:
                rules = _rules("stretch")
                raw_cut = (rules.get("cut_low"), rules.get("cut_high"))
                cut = raw_cut if None not in raw_cut else None
        need_range = style == "singleband_pseudocolor" and not args.get("color_ramp") and not args.get("color_stops")
        typed_low = _typed_float(args.get("min_value"))
        typed_high = _typed_float(args.get("max_value"))
        typed = (typed_low, typed_high) if typed_low is not None and typed_high is not None else None
        return {
            "layer_id": layer.id(),
            "clone": provider.clone(),
            "bands": bands,
            "extent": QgsRectangle(layer.extent()),
            "mode": mode,
            "cut": cut,
            "need_range": need_range,
            "typed": typed,
        }
    except (AttributeError, RuntimeError) as exc:
        log_warning(f"Band reads not made ahead: {exc}")
        return None


def _sampled(reads: dict, path: str) -> dict | None:


    from osgeo import gdal

    answers, cut = {}, reads.get("cut")
    try:
        dataset = gdal.Open(path, gdal.GA_ReadOnly)
        for number in reads["bands"]:
            band = dataset.GetRasterBand(number)
            low, high = band.ComputeRasterMinMax(1)

            scale, offset = band.GetScale() or 1.0, band.GetOffset() or 0.0
            answers[("stats", number)] = answers[("range", number)] = tuple(
                sorted((low * scale + offset, high * scale + offset)))
            if cut is None or not high > low:
                continue
            counts = band.GetHistogram(low, high, _CUT_BINS, 0, 1)
            ends = _cut_ends(counts, cut, low, (high - low) / _CUT_BINS)
            answers[("cut", number, *cut)] = tuple(sorted(end * scale + offset for end in ends))
        band = dataset = None
    except Exception as exc:  # noqa: BLE001
        log_warning(f"No sampled range for {path}: {exc}")
        return None
    return answers


_CUT_BINS = 1000


def _cut_ends(counts, cut: tuple, low: float, step: float) -> tuple:

    total, seen, ends = sum(counts), 0, []
    wanted = [total * share / 100.0 for share in cut]
    for index, count in enumerate(counts):
        seen += count
        while len(ends) < 2 and seen >= wanted[len(ends)]:
            ends.append(low + (index + len(ends)) * step)
    return tuple(ends)


def _read(reads: dict, reopen: bool = False) -> dict:






    if reopen:
        return {}
    clone, extent, answers = reads["clone"], reads["extent"], {}
    cancel = net.current_cancel_check()
    mode = reads.get("mode", "auto")
    cut = reads.get("cut")
    need_range = bool(reads.get("need_range"))
    typed = reads.get("typed")
    for band in reads["bands"]:
        if cancel is not None and cancel():
            break
        try:
            if mode == "cut":
                need_stats = need_range
                if cut is not None:
                    low, high = cut
                    cut_vals = tuple(clone.cumulativeCut(band, low / 100.0, high / 100.0, extent, _STATS_SAMPLE))
                    answers[("cut", band, low, high)] = cut_vals
                    if not (math.isfinite(float(cut_vals[0])) and math.isfinite(float(cut_vals[1]))):
                        need_stats = True
                if need_stats:
                    stats = clone.bandStatistics(band, min_max_stats(), extent, _STATS_SAMPLE)
                    span = (stats.minimumValue, stats.maximumValue)
                    answers[("stats", band)] = span
                    answers[("range", band)] = span
                continue
            stats = clone.bandStatistics(band, min_max_stats(), extent, _STATS_SAMPLE)
            span = (stats.minimumValue, stats.maximumValue)
            answers[("stats", band)] = span
            answers[("range", band)] = span
            if mode == "auto" and cut is not None:
                run_cut = True
                if typed is not None:
                    full_lo, full_hi = float(span[0]), float(span[1])
                    slack = 0.01 * (full_hi - full_lo)
                    run_cut = (slack > 0 and abs(typed[0] - full_lo) <= slack
                               and abs(typed[1] - full_hi) <= slack)
                if run_cut:
                    low, high = cut
                    answers[("cut", band, low, high)] = tuple(clone.cumulativeCut(
                        band, low / 100.0, high / 100.0, extent, _RASTER_SAMPLE))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Band {band} not read ahead: {exc}")
    return answers







_BLOCK_ROWS_READ_WHOLE = 8


def _reads_whole_blocks(path: str) -> bool:

    from osgeo import gdal

    try:
        dataset = gdal.Open(path, gdal.GA_ReadOnly)
        band = dataset.GetRasterBand(1) if dataset is not None else None
        rows = band.GetBlockSize()[1] if band is not None else 0
    except Exception:  # noqa: BLE001
        return False
    band = dataset = None
    return rows >= _BLOCK_ROWS_READ_WHOLE


def prepare_render(args: dict):


    target = str(args.get("target") or "canvas").strip().lower()
    if target == "layout":
        return prepare_layout(args, _RENDER_BUILD_S)
    if target != "canvas":
        return None
    names = [str(name) for name in args.get("layer_names") or [] if str(name).strip()]
    if names:
        layers = [resolve_layer(name) for name in names]
    else:
        layers = [node.layer() for node in QgsProject.instance().layerTreeRoot().findLayers() if node.isVisible()]
    wanted = {}
    for layer in layers:
        path = _needs_overviews(layer) if layer is not None else None
        if path and _reads_whole_blocks(path):
            wanted[layer.id()] = path
    return _work_for(wanted, "drawing the map", build_s=_RENDER_BUILD_S) if wanted else None
