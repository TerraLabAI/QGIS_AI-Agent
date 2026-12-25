# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import base64
import hashlib
import math
import os
import re
import time

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QSize, Qt
from qgis.utils import iface

from ..core import layer_order
from ..core.background import on_main_thread, run_cleanup_on_main_thread, run_on_main_thread
from ..core.host_platform import remove_tree
from ..core.qt_compat import enum_member
from ..core.security import MAX_PATH, long_paths_ok, validate_path
from ..core.tool_registry import coded_fact, tool_error
from . import layout_child, layout_ready, render_look
from ._layers import layer_not_found, resolve_layer
from .harvest_canvas import _labels_in_view, _labels_placed_batch
from .render_look import _clamp_render_size
from .render_wait import finish_on_main, stop_requested, wait_or_stop


def _encode_jpeg(image, quality=70) -> bytes:
    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(enum_member(QIODevice, "OpenModeFlag", "WriteOnly"))
    image.save(buf, "JPEG", quality)
    buf.close()
    return bytes(ba)





_MAX_IMAGE_BYTES = 1_500_000


def _jpeg_under_cap(image, quality=70):

    from qgis.PyQt.QtCore import Qt
    raw = _encode_jpeg(image, quality)
    smooth = enum_member(Qt, "TransformationMode", "SmoothTransformation")
    while len(raw) > _MAX_IMAGE_BYTES and image.width() > 320:


        scale = max(0.5, (_MAX_IMAGE_BYTES / len(raw)) ** 0.5 * 0.9)
        image = image.scaledToWidth(int(image.width() * scale), smooth)
        raw = _encode_jpeg(image, quality)
    return raw, image


def _apply_quality_flags(settings: QgsMapSettings) -> None:



    for flag_name in ("Antialiasing", "UseAdvancedEffects", "HighQualityImageTransforms", "DrawLabels"):
        flag = getattr(QgsMapSettings, flag_name, None)
        if flag is not None:
            try:
                settings.setFlag(flag, True)
            except Exception:  # nosec B110
                pass


def _is_tiled_raster(layer) -> bool:






    try:
        if isinstance(layer, QgsRasterLayer):
            return layer.providerType() in ("wms", "wmts", "xyz")
        return isinstance(layer, _vector_tile_class())
    except Exception:  # nosec B110
        return False


def _vector_tile_class():






    global _VECTOR_TILE_CLASS
    if _VECTOR_TILE_CLASS is None:
        try:
            from qgis.core import QgsVectorTileLayer

            _VECTOR_TILE_CLASS = QgsVectorTileLayer
        except ImportError:
            _VECTOR_TILE_CLASS = _NoLayer
    return _VECTOR_TILE_CLASS


class _NoLayer:
    pass


_VECTOR_TILE_CLASS = None


def _apply_background(settings, background) -> None:


    if background == "transparent":
        try:
            from qgis.PyQt.QtGui import QColor
            settings.setBackgroundColor(QColor(0, 0, 0, 0))
        except Exception:  # nosec B110
            pass


_UNSAFE_IN_A_FRAME_NAME = re.compile(r"[^A-Za-z0-9_.-]")


def _safe_frame_prefix(value, default: str) -> str:








    text = _UNSAFE_IN_A_FRAME_NAME.sub("_", str(value if value is not None else default))
    while ".." in text:
        text = text.replace("..", ".")
    return text.strip(" .") or default


def _prepare_frame_folder(path: str, prefix: str = ""):








    if os.path.exists(path) and not os.path.isdir(path):
        return f"Frame out_dir is not a folder: {path}"

    frame_len = len(path) + 1 + len(prefix) + len("000.png")
    if frame_len >= MAX_PATH and not long_paths_ok():
        return (f"Each frame here would be a path of {frame_len} characters and Windows stops "
                f"this process at {MAX_PATH}.")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        return f"Could not create frame out_dir {path}: {exc}"
    return None




_RENDER_PASS_SECONDS = 120.0





_RENDER_TOTAL_SECONDS = 130.0


_FALLBACK_SECONDS = 30.0
_FALLBACK_MAX_SIDE = 640

_RENDER_PASS_FLOOR_S = 8.0


class _TileWatch:











    def __init__(self, hosts: dict):
        self.hosts = hosts
        self.last: dict = {}
        self.timed_out: set = set()
        self.manager = None

    def start(self) -> None:
        from qgis.core import QgsNetworkAccessManager

        self.manager = QgsNetworkAccessManager.instance()
        try:
            self.manager.finished.connect(self.replied)
            self.manager.requestTimedOut.connect(self.timed)
        except Exception:  # noqa: BLE001
            self.stop()

    def stop(self) -> None:
        if self.manager is None:
            return
        for signal, slot in ((self.manager.finished, self.replied), (self.manager.requestTimedOut, self.timed)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):  # nosec B110
                pass
        self.manager = None

    def timed(self, parameters) -> None:
        try:
            url = parameters.request().url()
            if url.host().lower() in self.hosts:
                self.timed_out.add(url.toString())
        except Exception:  # nosec B110
            pass

    def replied(self, content) -> None:
        try:
            from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

            url = content.request().url()
            host = url.host().lower()
            if host not in self.hosts:
                return
            address = url.toString()
            error = content.error()
            status = content.attribute(enum_member(QNetworkRequest, "Attribute", "HttpStatusCodeAttribute"))
            if error == enum_member(QNetworkReply, "NetworkError", "NoError") and not (status and int(status) >= 400):
                self.last[address] = (host, None)
                self.timed_out.discard(address)
            elif error == enum_member(QNetworkReply, "NetworkError", "OperationCanceledError"):


                if address in self.timed_out:
                    self.last[address] = (host, "no answer before the network timeout")
            else:
                phrase = content.attribute(enum_member(QNetworkRequest, "Attribute", "HttpReasonPhraseAttribute"))
                self.last[address] = (host, f"HTTP {int(status)} {phrase or ''}".strip() if status
                                      else (content.errorString() or "network error"))
        except Exception:  # nosec B110
            pass

    def missing(self) -> list:

        errors = []
        for host, (layer_id, names) in self.hosts.items():
            failed = [why for seen, why in self.last.values() if seen == host and why]
            if not failed:
                continue
            reasons = sorted(set(failed), key=failed.count, reverse=True)
            errors.append({"layer_id": layer_id, "tiles_missing": len(failed),
                           "message": (f"{len(failed)} tiles of {', '.join(names)} did not arrive from {host} "
                                       f"({'; '.join(reasons[:2])}); their place in the picture is empty")})
        return errors


def _tile_hosts(layers) -> dict:

    from urllib.parse import urlsplit

    from qgis.core import QgsDataSourceUri

    hosts: dict = {}
    for layer in layers:
        if not _is_tiled_raster(layer):
            continue
        try:
            uri = QgsDataSourceUri()
            uri.setEncodedUri(layer.source())
            host = (urlsplit(uri.param("url")).hostname or "").lower()
        except Exception:  # noqa: BLE001
            host = ""
        if host:
            entry = hosts.setdefault(host, (layer.id(), []))
            entry[1].append(layer.name())
    return hosts


def _render_pass_async(settings, budget: float = _RENDER_PASS_SECONDS, timing: list | None = None,
                       unfinished: list | None = None):














    import threading
    import weakref

    from qgis.PyQt.QtCore import QTimer

    done = threading.Event()
    holder = {}
    began = time.monotonic()

    def start():
        holder["queued_s"] = time.monotonic() - began




        job = QgsMapRendererParallelJob(settings)
        key = id(job)
        _JOBS_ALIVE[key] = job
        holder["key"] = key
        ref = weakref.ref(job)
        hosts = _tile_hosts(settings.layers())
        watch = _TileWatch(hosts) if hosts else None

        def finished():
            try:
                ended = ref()
                if ended is not None:
                    holder["image"] = ended.renderedImage()
                    holder["errors"] = [{"layer_id": e.layerID, "message": e.message} for e in ended.errors()]
                    holder["labels"] = ended.takeLabelingResults()
                    if watch is not None:
                        holder["errors"] += watch.missing()
            finally:
                if watch is not None:
                    watch.stop()
                done.set()
                QTimer.singleShot(0, lambda: _JOBS_ALIVE.pop(key, None))

        def layers_drawn():

            holder.setdefault("layers_s", time.monotonic() - began)

        job.finished.connect(finished)
        job.renderingLayersFinished.connect(layers_drawn)
        if watch is not None:
            watch.start()
        job.start()
        if inline:




            holder["expired"] = not finish_on_main(job, budget)

    inline = on_main_thread()
    budget = max(_RENDER_PASS_FLOOR_S, min(float(budget), _RENDER_PASS_SECONDS))
    run_on_main_thread(start, timeout=30)
    stopped = stop_requested() if inline else wait_or_stop(done, budget)
    if timing is not None:
        timing.append({key: round(value, 2) for key, value in (
            ("queued_s", holder.get("queued_s")), ("layers_s", holder.get("layers_s")),
            ("s", time.monotonic() - began)) if value is not None})
    if stopped or holder.get("expired") or not done.is_set():
        def cancel():
            try:
                job = _JOBS_ALIVE.get(holder.get("key"))
                if job is not None and not done.is_set():
                    if unfinished is not None and not stopped:
                        unfinished.append(job.renderedImage())
                    job.cancelWithoutBlocking()
            except Exception:  # nosec B110
                pass
        run_cleanup_on_main_thread(cancel, timeout=10)
        if stopped:
            return None, [{"layer_id": "", "message": _STOPPED}], None


        layers_s = holder.get("layers_s")
        where = (f"the layers were drawn after {layers_s:.0f} s and the labels were still being placed"
                 if layers_s is not None else "the layers were still drawing")
        return None, [{"layer_id": "", "message": f"render not finished after {budget:.0f} s: {where}"}], None
    if "image" not in holder:
        return None, [{"layer_id": "", "message": "the render job ended without an image"}], None
    return holder["image"], holder.get("errors", []), holder.get("labels")



_JOBS_ALIVE: dict = {}
_STOPPED = "render stopped by the user"
def _image_is_uniform(image) -> bool:








    try:
        width, height = image.width(), image.height()
        if width < 2 or height < 2:
            return True
        first = image.pixel(0, 0)
        steps = 16
        for row in range(steps):
            y = row * (height - 1) // (steps - 1)
            for column in range(steps):
                x = column * (width - 1) // (steps - 1)
                if image.pixel(x, y) != first:
                    return False
    except Exception:  # noqa: BLE001
        return False
    return True


def _image_uint32_view(image):

    try:
        import numpy as np
        from qgis.PyQt.QtGui import QImage

        fmt = image.format()
        if fmt not in (
            enum_member(QImage, "Format", "Format_ARGB32"),
            enum_member(QImage, "Format", "Format_ARGB32_Premultiplied"),
            enum_member(QImage, "Format", "Format_RGB32"),
        ):
            return None
        w, h = image.width(), image.height()
        stride = image.bytesPerLine()
        if w <= 0 or h <= 0 or stride < w * 4 or stride % 4 != 0:
            return None
        bits = image.constBits()
        if hasattr(bits, "setsize"):
            bits.setsize(stride * h)
            raw = memoryview(bits)
        else:
            raw = memoryview(bits.asarray(stride * h))
        return np.frombuffer(raw, dtype=np.uint32).reshape(h, stride // 4)[:, :w]
    except Exception:  # noqa: BLE001
        return None


def _dominant_count_np(pixels) -> int:

    import numpy as np

    if pixels.size == 0:
        return 0
    ordered = np.sort(pixels)
    if ordered[0] == ordered[-1]:
        return int(ordered.size)
    edges = np.flatnonzero(ordered[1:] != ordered[:-1])

    if edges.size == 1:
        e0 = int(edges[0])
        return max(e0 + 1, int(ordered.size) - 1 - e0)
    diffs = np.diff(edges)
    return max(int(edges[0]) + 1, int(ordered.size) - 1 - int(edges[-1]), int(diffs.max()))


def _dominant_share(image) -> float:









    try:
        width, height = image.width(), image.height()
        if width < 2 or height < 2:
            return 1.0
        steps = 24
        view = _image_uint32_view(image)
        if view is not None:
            ys = [row * (height - 1) // (steps - 1) for row in range(steps)]
            xs = [col * (width - 1) // (steps - 1) for col in range(steps)]
            sample = view[ys][:, xs].ravel()
            return _dominant_count_np(sample) / float(steps * steps)
        counts: dict = {}
        for row in range(steps):
            y = row * (height - 1) // (steps - 1)
            for column in range(steps):
                x = column * (width - 1) // (steps - 1)
                pixel = image.pixel(x, y)
                counts[pixel] = counts.get(pixel, 0) + 1
        return max(counts.values()) / float(steps * steps)
    except Exception:  # noqa: BLE001
        return 0.0


def _drawn_share(image) -> float:







    try:
        import array
        from collections import Counter

        from qgis.PyQt.QtGui import QImage

        width, height = image.width(), image.height()
        if width < 2 or height < 2:
            return 0.0
        scale = min(1.0, 256.0 / max(width, height))
        small = image.scaled(max(1, int(width * scale)), max(1, int(height * scale)),
                             enum_member(Qt, "AspectRatioMode", "IgnoreAspectRatio"),
                             enum_member(Qt, "TransformationMode", "SmoothTransformation"))
        argb32 = enum_member(QImage, "Format", "Format_ARGB32")
        if small.format() != argb32:
            small = small.convertToFormat(argb32)
        w, h = small.width(), small.height()
        total = float(w * h)
        if not total:
            return 0.0
        view = _image_uint32_view(small)
        if view is not None:
            most = _dominant_count_np(view.ravel())
            return (total - most) / total
        stride = small.bytesPerLine()
        bits = small.constBits()
        if hasattr(bits, "setsize"):
            bits.setsize(stride * h)
            raw = memoryview(bits)
        else:
            raw = memoryview(bits.asarray(stride * h))
        if stride == w * 4:
            pixels = array.array("I")
            pixels.frombytes(raw)
            most = Counter(pixels).most_common(1)[0][1]
        else:
            counts: Counter = Counter()
            row_bytes = w * 4
            for y in range(h):
                row_pixels = array.array("I")
                row_pixels.frombytes(raw[y * stride:y * stride + row_bytes])
                counts.update(row_pixels)
            most = counts.most_common(1)[0][1]
        return (total - most) / total
    except Exception:  # noqa: BLE001
        return 0.0


def _out_of_scale(layers, settings) -> list:




    try:
        scale = float(settings.scale())
    except Exception:  # noqa: BLE001
        return []
    names = []
    for layer in layers:
        try:
            if layer.hasScaleBasedVisibility() and not layer.isInScaleRange(scale):
                names.append(layer.name())
        except Exception:  # nosec B112
            continue
    return names





_REMOTE_PROVIDERS = frozenset({"wms", "wmts", "xyz", "wfs", "arcgismapserver",
                               "arcgisfeatureserver", "afs", "ams", "vectortile", "oapif"})


def _in_project_order(layers) -> tuple:








    try:
        order = [layer.id() for layer in QgsProject.instance().layerTreeRoot().layerOrder()]
    except (AttributeError, RuntimeError):
        return layers, "", None
    rank = {layer_id: index for index, layer_id in enumerate(order)}
    stacked = sorted(layers, key=lambda layer: rank.get(layer.id(), len(order)))
    if [layer.id() for layer in stacked] == [layer.id() for layer in layers]:
        return layers, "", None
    lifted = []
    for index, layer in enumerate(layers):
        under = [other.name() for other in layers[index + 1:]
                 if rank.get(other.id(), len(order)) < rank.get(layer.id(), len(order))]
        if under:
            lifted.append(f"'{layer.name()}' is under {', '.join(repr(name) for name in under[:3])}")
    return stacked, (
        "Drawn in the project's layer order, which a layout map prints, not in the order given: "
        + "; ".join(lifted[:4]) + "."), coded_fact(hint="render_order_lifted")


def _slow_layer_names(layers) -> list:





    remote, pixels = [], []
    for layer in layers or ():
        try:
            try:
                provider = str(layer.providerType() or "").lower()
                source = str(layer.source() or "").lower()
            except (AttributeError, RuntimeError):
                provider, source = "", ""
            if provider in _REMOTE_PROVIDERS or "://" in source.split("|")[0] or "/vsicurl" in source:
                remote.append(layer.name())
            elif isinstance(layer, (QgsRasterLayer, _vector_tile_class())):
                pixels.append(layer.name())
        except (AttributeError, RuntimeError):
            continue
    return remote or pixels


def _edited_extent(layer) -> QgsRectangle | None:







    buffer = layer.editBuffer() if hasattr(layer, "editBuffer") else None
    if buffer is None or not (buffer.changedGeometries() or buffer.deletedFeatureIds()):
        return None
    rect = QgsRectangle(layer.dataProvider().extent())
    edited = [f.geometry() for f in buffer.addedFeatures().values()] + list(buffer.changedGeometries().values())
    for geometry in edited:
        if geometry is not None and not geometry.isEmpty():
            rect.combineExtentWith(geometry.boundingBox())
    return rect


def _extent_in(layer, destination) -> QgsRectangle | None:





    try:
        if _is_tiled_raster(layer) or layer_order.source_gone(layer):
            return None
        rect = _edited_extent(layer)
        if rect is None:
            rect = QgsRectangle(layer.extent())
        if rect.isNull() or rect.isEmpty():
            return None
        source = layer.crs()
        if source.isValid() and destination.isValid() and source != destination:
            rect = QgsCoordinateTransform(source, destination, QgsProject.instance()).transformBoundingBox(rect)
        return rect if not (rect.isNull() or rect.isEmpty()) else None
    except Exception:  # noqa: BLE001
        return None


def _framing(layers, destination, extent) -> tuple:





    data: QgsRectangle | None = None
    outside, inside = [], []
    for layer in layers or ():
        rect = _extent_in(layer, destination)
        if rect is None:
            continue
        data = QgsRectangle(rect) if data is None else data
        data.combineExtentWith(rect)
        try:
            (inside if rect.intersects(extent) else outside).append(layer.name())
        except (AttributeError, RuntimeError):
            continue
    return data, outside, inside


def _left_out(chosen, destination, extent) -> list:











    try:
        canvas_layers = list(iface.mapCanvas().layers())
        order = [layer.id() for layer in QgsProject.instance().layerTreeRoot().layerOrder()]
    except (AttributeError, RuntimeError):
        return []
    rank = {layer_id: index for index, layer_id in enumerate(order)}
    chosen_ids = {layer.id() for layer in chosen}
    view_area = float(extent.width()) * float(extent.height())
    out = []
    for layer in canvas_layers:
        try:
            if layer.id() in chosen_ids:
                continue
            entry = {"name": layer.name()}
            if layer_order.is_backdrop(layer):
                entry["covers"] = "all"
            else:
                rect = layer_order.drawn_extent(layer, destination)
                if rect is None or view_area <= 0:
                    entry["covers"] = "unknown"
                else:
                    share = rect.intersect(extent)
                    part = 0.0 if share.isEmpty() else float(share.width()) * float(share.height())
                    entry["covers"] = f"{min(100.0, 100.0 * part / view_area):.0f}%"
                    if part <= 0:
                        continue
            here = rank.get(layer.id(), len(order))
            over = [other.name() for other in chosen if rank.get(other.id(), len(order)) > here]
            if over:
                entry["draws_over"] = over[:5]
            out.append(entry)
        except (AttributeError, RuntimeError):
            continue
    out.sort(key=lambda entry: 0 if entry.get("draws_over") else 1)
    return out[:8]


def _bbox_of(rect) -> dict:
    return {"xmin": rect.xMinimum(), "ymin": rect.yMinimum(),
            "xmax": rect.xMaximum(), "ymax": rect.yMaximum()}


def _drawn_extent(settings) -> dict:








    try:
        rect = settings.visibleExtent()
        crs = settings.destinationCrs()
        digits = 6 if crs.isValid() and crs.isGeographic() else 2
        out = {key: round(value, digits) for key, value in _bbox_of(rect).items()}
        out["crs"] = crs.authid() if crs.isValid() else ""
        return out
    except Exception:  # noqa: BLE001
        return {}


def _layer_stamp(layer) -> str:






    parts = []
    try:

        if isinstance(layer, QgsVectorLayer) and (layer.isEditable() or layer_order.is_remote_vector(layer)):
            return ""
        parts.append(str(layer.id()))
        parts.append(f"{float(layer.opacity()):.4f}")


        blend = layer.blendMode()
        parts.append(str(int(getattr(blend, "value", blend))))
        if layer_order.source_gone(layer):
            return ""
        parts.append(layer.extent().toString(9))
    except Exception:  # noqa: BLE001
        return ""
    try:
        from qgis.core import QgsMapLayerStyle

        style = QgsMapLayerStyle()
        style.readFromLayer(layer)
        xml = style.xmlData()
        if not xml:
            return ""
        parts.append(hashlib.sha256(xml.encode("utf-8", "replace")).hexdigest())
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(layer, QgsVectorLayer):
        try:
            parts.append(str(layer.featureCount()))
            parts.append(str(layer.subsetString() or ""))
            parts.append(str(layer.undoStack().index()))
        except Exception:  # noqa: BLE001
            return ""
    return "|".join(parts)





_RENDER_CACHE: dict = {}
_RENDER_CACHE_MAX = 2


_RENDER_CACHE_TTL_S = 240.0

_RENDER_CACHE_MAX_LAYERS = 24


def _render_fingerprint(settings, layers, args) -> str:

    if not layers or len(layers) > _RENDER_CACHE_MAX_LAYERS:
        return ""
    stamps = [_layer_stamp(layer) for layer in layers]
    if any(not stamp for stamp in stamps):
        return ""
    try:
        size = settings.outputSize()
        parts = [
            f"{size.width()}x{size.height()}@{settings.outputDpi():.1f}",
            settings.destinationCrs().authid() or settings.destinationCrs().toWkt(),
            settings.extent().toString(9),
            str(args.get("background") or ""),


            str(QgsProject.instance().fileName() or ""),
            str(QgsProject.instance().count()),
        ]
    except Exception:  # noqa: BLE001
        return ""
    parts.extend(stamps)
    return hashlib.sha256("|".join(parts).encode("utf-8", "replace")).hexdigest()


def _render_slot(settings, layers, args) -> dict | None:






    run = layer_order.current_run()
    if run is None:
        return None
    fingerprint = _render_fingerprint(settings, layers, args)
    if not fingerprint:
        return None
    key = run, fingerprint
    now = time.monotonic()
    if key in _RENDER_CACHE:
        at, marker, slot = _RENDER_CACHE[key]
        if now - at <= _RENDER_CACHE_TTL_S and marker.hasCacheImage("map"):
            return slot
        del _RENDER_CACHE[key]
    from qgis.core import QgsMapRendererCache
    from qgis.PyQt.QtGui import QImage

    marker = QgsMapRendererCache()
    marker.setCacheImage("map", QImage(), layers)
    while len(_RENDER_CACHE) >= _RENDER_CACHE_MAX:
        _RENDER_CACHE.pop(next(iter(_RENDER_CACHE)))
    slot = {}
    _RENDER_CACHE[key] = now, marker, slot
    return slot


def _shrink_for_fallback(settings, width, height) -> tuple:

    longest = max(1, max(int(width), int(height)))
    scale = min(1.0, _FALLBACK_MAX_SIDE / float(longest))
    small_w = max(64, int(round(width * scale)))
    small_h = max(64, int(round(height * scale)))
    settings.setOutputSize(QSize(small_w, small_h))
    return small_w, small_h


def _render_once_async(settings, tiles: bool, timing: list | None = None, invalid: frozenset = frozenset(),
                       unfinished: list | None = None):
























    deadline = time.monotonic() + _RENDER_TOTAL_SECONDS
    image, errors, labels = _render_pass_async(settings, _RENDER_TOTAL_SECONDS, timing, unfinished)
    if image is None:
        return None, 1, False, errors, None
    if not ([e for e in errors if e.get("layer_id") not in invalid] or (tiles and _image_is_uniform(image))):
        return image, 1, True, errors, labels
    left = deadline - time.monotonic()
    if left < _RENDER_PASS_FLOOR_S:
        return image, 1, False, errors, labels
    again, again_errors, again_labels = _render_pass_async(settings, left, timing)
    if again is None:
        if any(e.get("message") == _STOPPED for e in again_errors):
            return None, 2, False, again_errors, None
        return image, 2, False, errors, labels
    settled = not (tiles and _image_is_uniform(again)) and not any(e.get("tiles_missing") for e in again_errors)
    return again, 2, settled, again_errors, again_labels


def _label_facts(results, settings, layer_ids: list) -> list:





    facts = []
    project = QgsProject.instance()
    live_layers = [(lid, project.mapLayer(lid)) for lid in layer_ids]
    live_layers = [(lid, layer) for lid, layer in live_layers if layer is not None]
    placed_map = _labels_placed_batch([lid for lid, _ in live_layers], results)
    for layer_id, layer in live_layers:
        placed = placed_map.get(layer_id)
        if placed is None:
            continue
        entry = {"layer": layer.name(), "drawn": placed[0]}
        entry.update(_labels_in_view(layer, None, placed[1],
                                     view=(settings.visibleExtent(), settings.destinationCrs())))
        if placed[2]:
            entry["overlapping"] = placed[2]
        facts.append(entry)
    return facts


def _blank_note(image, planned: dict) -> dict:







    uniform = _image_is_uniform(image)
    if not uniform and _dominant_share(image) < 0.995:
        return {}
    outside, inside = planned.get("off_extent") or [], planned.get("in_extent") or []
    data = planned.get("data_extent")
    hidden = planned.get("out_of_scale") or []
    drawn = _drawn_share(image) if inside else 0.0
    if drawn > 0:
        return {"sparse": True, "drawn_pct": round(100.0 * drawn, 2),
                "note": coded_fact(hint="render_sparse", percent=100.0 * drawn, layers=inside[:8])}
    note = {"blank": True}
    if hidden:
        note["out_of_scale"] = hidden[:8]
        note["note"] = coded_fact(hint="render_out_of_scale", layers=hidden[:8])
        return note
    if outside and not inside and data:
        note["note"] = coded_fact(hint="render_off_extent", layers=outside[:8])
        note["data_extent"] = data
        note["off_extent"] = outside
        return note
    if not planned.get("tiles", True):


        note["note"] = coded_fact(hint="render_blank_no_tiles", variant="inside" if inside else "",
                                  painted=inside[:8] or "any of the layers")
        return note
    note["note"] = coded_fact(hint="render_blank_tiles", variant="data" if data else "")
    if data:
        note["data_extent"] = data
    return note


def _deliver_image(args: dict, image, common: dict) -> dict:





    save_path = args.get("save_path")
    if save_path:
        path_error = validate_path(save_path, write=True)
        if path_error:
            return tool_error(path_error, "INVALID_ARGS")
        save_dir = os.path.dirname(save_path)
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
        fmt = "PNG" if os.path.splitext(save_path)[1].lower() == ".png" else "JPEG"
        if not image.save(save_path, fmt):
            return tool_error(f"Could not write image to {save_path}", "EXECUTION_FAILED")

        return {"saved_path": save_path, "width": image.width(), "height": image.height(),
                "format": fmt.lower(), **common}
    raw, sent = _jpeg_under_cap(image)
    result = {"image_base64": base64.b64encode(raw).decode("ascii"),
              "width": sent.width(), "height": sent.height(),
              "format": "jpeg", "image_bytes": len(raw), **common}
    if (sent.width(), sent.height()) != (image.width(), image.height()):
        result["downscaled_from"] = {"width": image.width(), "height": image.height()}
    return result


def _render_answer(args: dict, image, planned: dict, passes: int, stable: bool, render_errors: list) -> dict:

    common = {"layers_rendered": planned["layers_rendered"], "render_stable": stable, "passes": passes}
    if planned.get("extent"):
        common["extent"] = planned["extent"]
    result = _deliver_image(args, image, common)
    if "_error" in result:
        return result
    result.update(_blank_note(image, planned))
    keys = ["extent_note", "frame_advice", "size_note", "order_note", "order_advice", "layout_note",
            "left_out", "canvas_unchanged", "labels", "still_drawing"]
    if planned.get("off_extent"):


        keys += ["off_extent", "data_extent"]
    for key in keys:
        value = planned.get(key)
        if value and key not in result:
            result[key] = value
    if render_errors:
        result["render_errors"] = render_errors
    return result


_TARGETS = frozenset({"canvas", "layout", "file"})


def _layout_page(args: dict) -> dict:







    started = run_on_main_thread(render_look.layout_page_start, args, timeout=30)
    if "_error" in started:
        return started
    if started.get("job"):
        drawn = _page_in_separate_qgis(started)
        if drawn is not None:
            return drawn
        started = run_on_main_thread(render_look.layout_page_ready, started, timeout=30)
        if "_error" in started:
            return started
    ready = started["ready"]
    try:
        layout_ready.wait(ready, _RENDER_TOTAL_SECONDS)
        if ready["stopped"]:
            return tool_error("The render was stopped.", "CANCELLED")
        if ready["unfinished"]:
            late = ready["unfinished"]
            return tool_error(f"The maps of page {started['page']} of '{started['layout_name']}' did not finish "
                              f"drawing in {_RENDER_TOTAL_SECONDS:.0f} s.", "EXECUTION_FAILED",
                              hint="render_layout_slow", slow_layers=late)
        return run_on_main_thread(render_look.layout_page_draw, started, timeout=60)
    finally:
        layout_ready.discard(ready)


def _page_in_separate_qgis(started: dict) -> dict | None:


    from qgis.PyQt.QtGui import QImage

    job = started["job"]
    try:
        report = layout_child.run(job, stop_requested, _RENDER_TOTAL_SECONDS)
        if report.get("stopped"):
            return tool_error("The render was stopped.", "CANCELLED")
        if report.get("timed_out") or report.get("crashed"):
            code = "TIMEOUT" if report.get("timed_out") else "EXECUTION_FAILED"
            why = str(report.get("error") or ("timed out" if report.get("timed_out") else "crashed"))[:200]
            return tool_error(
                f"Page {started['page']} of '{started['layout_name']}' could not be drawn by the isolated "
                f"QGIS worker ({why}). Lower the render size or hide very dense layers before retrying.",
                code, hint="render_layout_slow")
        image = QImage(job["output_path"]) if report.get("ok") else None
        if image is None or image.isNull():
            return None

        render_look.note_page_seconds(started["page_key"], report.get("export_s"))

        timing = {key: report[key] for key in ("wall_s", "init_s", "read_s", "export_s", "read_parts_s")
                  if report.get(key)}
        return {"image": image, "facts": {**started["facts"], "separate_qgis": {"drawn": True, **timing}}}
    finally:
        remove_tree(os.path.dirname(job["project_path"]))


def _render_target(args: dict) -> dict:







    target = str(args.get("target") or "canvas").strip().lower()
    box = render_look.crop_box(args)
    if isinstance(box, dict):
        return box
    if target == "layout":
        drawn = _layout_page(args)
    else:
        drawn = render_look.file_image(args)
    if "_error" in drawn:
        return drawn
    facts = dict(drawn.get("facts") or {})
    facts["target"] = target


    image, crop_facts = render_look.cropped(drawn["image"], args)
    facts.update(crop_facts)
    return _deliver_image(args, image, facts)


def _render_map(args: dict) -> dict:






    target = str(args.get("target") or "canvas").strip().lower()
    if target not in _TARGETS:
        return tool_error(f"target must be canvas, layout or file, not {target!r}.", "INVALID_ARGS",
                          hint="render_targets")
    if target != "canvas":
        return _render_target(args)
    called = time.monotonic()
    planned = run_on_main_thread(_plan_render, args, timeout=30)
    if "_error" in planned:
        return planned
    settings, width, height = planned["settings"], planned["width"], planned["height"]


    timing = {"plan_s": round(time.monotonic() - called, 2), "passes": []}




    slot = planned.get("cache_slot")
    cached = slot.get("result") if slot is not None else None
    if cached is not None:
        image, passes, labels = cached
        result = _render_answer(args, image, dict(planned, labels=labels), passes, True, [])
        if "_error" not in result:
            result["unchanged"] = True
            result["note"] = coded_fact(hint="render_unchanged")
        return result

    began = time.monotonic()
    unfinished: list = []
    image, passes, stable, render_errors, labels = _render_once_async(settings, planned["tiles"], timing["passes"],
                                                                      planned["invalid"], unfinished)
    full_errors = list(render_errors)
    if image is None and any(e.get("message") == _STOPPED for e in render_errors):
        return tool_error("The render was stopped.", "CANCELLED")
    reduced = None
    if image is None and not stop_requested():



        small = run_on_main_thread(_shrink_for_fallback, settings, width, height, timeout=10)
        image, render_errors, labels = _render_pass_async(settings, _FALLBACK_SECONDS, timing["passes"])
        passes += 1
        stable = False
        reduced = small
    if image is None and any(e.get("message") == _STOPPED for e in render_errors):
        return tool_error("The render was stopped.", "CANCELLED")
    if image is None and unfinished and not unfinished[0].isNull() and not _image_is_uniform(unfinished[0]):

        image, reduced, render_errors = unfinished[0], None, full_errors
        planned = dict(planned, still_drawing=planned.get("slow_layers"))
    if image is None:
        slow = planned.get("slow_layers") or []
        elapsed = time.monotonic() - began
        small = f"{reduced[0]} by {reduced[1]}" if reduced else "640 pixels"
        facts = {"variant": "slow", "slow_layers": slow} if slow else {}
        return tool_error(f"The map did not finish rendering in {elapsed:.0f} s, at {width} by {height} "
                          f"or at {small}.", "EXECUTION_FAILED", hint="render_timeout",
                          elapsed_s=round(elapsed),
                          render_errors=full_errors + [e for e in render_errors if e not in full_errors],
                          **facts)
    if reduced is not None:
        planned = dict(planned)
        planned["width"], planned["height"] = reduced
    drawn = time.monotonic()
    if labels is not None and planned.get("labelled"):
        planned = dict(planned)
        planned["labels"] = run_on_main_thread(_label_facts, labels, settings, planned["labelled"], timeout=10)
    result = _render_answer(args, image, planned, passes, stable, render_errors)
    if "_error" in result:
        return result
    timing.update(answer_s=round(time.monotonic() - drawn, 2), total_s=round(time.monotonic() - called, 2))
    result["timing_s"] = timing
    if reduced is not None:
        result["reduced_from"] = {"width": width, "height": height}
        result["reduced_note"] = coded_fact(hint="render_reduced", width=width, height=height,
                                            new_width=reduced[0], new_height=reduced[1])
    elif slot is not None and stable and not result.get("blank") and not render_errors:
        slot["result"] = image, passes, planned.get("labels")
    return result


def _view_size(args: dict) -> tuple:





    width, height = args.get("width"), args.get("height")
    if width and height and args.get("extent"):
        return int(width), int(height)
    aspect = 0.0
    if not args.get("extent"):
        try:
            canvas = iface.mapCanvas()
            if canvas.width() > 0 and canvas.height() > 0:
                aspect = canvas.width() / canvas.height()
        except Exception:  # noqa: BLE001
            aspect = 0.0
    if not 0.2 <= aspect <= 5.0:
        return int(width or 800), int(height or 600)
    if width and height:
        if abs(int(width) / int(height) - aspect) <= 0.03 * aspect:
            return int(width), int(height)
        area = int(width) * int(height)
        return max(64, round((area * aspect) ** 0.5)), max(64, round((area / aspect) ** 0.5))
    if width:
        return int(width), max(64, round(int(width) / aspect))
    if height:
        return max(64, round(int(height) * aspect)), int(height)
    area = 800 * 600
    return max(64, round((area * aspect) ** 0.5)), max(64, round((area / aspect) ** 0.5))


def _plan_render(args: dict) -> dict:

    asked_width, asked_height = _view_size(args)
    width, height, size_note = _clamp_render_size(asked_width, asked_height)

    settings = QgsMapSettings()
    settings.setOutputSize(QSize(width, height))



    display_width = args.get("display_width")
    if isinstance(display_width, (int, float)) and 0 < display_width < width:
        settings.setOutputDpi(96.0 * width / float(display_width))




    settings.setTransformContext(QgsProject.instance().transformContext())
    _apply_quality_flags(settings)





    canvas_crs = None
    try:
        canvas_crs = iface.mapCanvas().mapSettings().destinationCrs()
    except Exception:  # noqa: BLE001
        canvas_crs = None
    crs_id = args.get("crs")
    if crs_id:
        crs = QgsCoordinateReferenceSystem(crs_id)
        if not crs.isValid():
            return tool_error(f"Invalid CRS: {crs_id}", "INVALID_ARGS")
        settings.setDestinationCrs(crs)
    elif canvas_crs is not None and canvas_crs.isValid():
        settings.setDestinationCrs(canvas_crs)
    else:
        settings.setDestinationCrs(QgsProject.instance().crs())



    layer_names = args.get("layer_names")
    order_note, order_advice = "", None
    if layer_names:
        layers = []
        missing = []
        for name in layer_names:
            layer = resolve_layer(name)
            if layer is not None:
                layers.append(layer)
            else:
                missing.append(name)
        if missing:


            error = layer_not_found(missing[0])
            error["_missing_layers"] = missing
            return error
        layers, order_note, order_advice = _in_project_order(layers)
    else:
        layers = list(iface.mapCanvas().layers())

    extent = args.get("extent")
    degrees_note = ""
    if extent:
        rectangle = QgsRectangle(
            extent["xmin"], extent["ymin"], extent["xmax"], extent["ymax"]
        )





        destination = settings.destinationCrs()
        if (destination.isValid() and not destination.isGeographic()
                and -180.0 <= rectangle.xMinimum() < rectangle.xMaximum() <= 180.0
                and -90.0 <= rectangle.yMinimum() < rectangle.yMaximum() <= 90.0):
            try:
                to_canvas = QgsCoordinateTransform(
                    QgsCoordinateReferenceSystem("EPSG:4326"), destination, QgsProject.instance())
                rectangle = to_canvas.transformBoundingBox(rectangle)
                degrees_note = (f"The extent was read as degrees (EPSG:4326) and transformed to "
                                f"{destination.authid()}, the CRS this render draws in.")
            except Exception:  # noqa: BLE001
                degrees_note = ""







        if (not degrees_note and destination.isValid() and destination.isGeographic()
                and not (rectangle.xMinimum() >= -180.0 and rectangle.xMaximum() <= 360.0
                         and rectangle.yMinimum() >= -90.0 and rectangle.yMaximum() <= 90.0)):
            placed, framed, written_in = 0, False, {}
            for layer in layers:
                try:
                    if _is_tiled_raster(layer) or layer_order.source_gone(layer):
                        continue
                    source = layer.crs()
                    own = _edited_extent(layer)
                    if own is None:
                        own = QgsRectangle(layer.extent())
                    if own.isNull():
                        continue
                    placed += 1
                    here = own if not source.isValid() or source == destination else QgsCoordinateTransform(
                        source, destination, QgsProject.instance()).transformBoundingBox(own)
                    framed = framed or here.intersects(rectangle)
                    if source.isValid() and not source.isGeographic() and own.intersects(rectangle):
                        written_in[source.authid() or source.toWkt()] = source
                except Exception:  # noqa: BLE001  # nosec B112
                    continue
            if placed and not framed:
                if len(written_in) != 1:
                    return tool_error(
                        f"This render draws in {destination.authid() or 'a longitude/latitude CRS'}, where "
                        f"coordinates are degrees, and the extent runs from ({rectangle.xMinimum():.0f}, "
                        f"{rectangle.yMinimum():.0f}) to ({rectangle.xMaximum():.0f}, "
                        f"{rectangle.yMaximum():.0f}): projected units, framing none of the layers drawn, "
                        "so the picture would hold nothing.", "INVALID_ARGS",
                        hint="render_extent_not_degrees", crs=destination.authid())
                (name, source), = written_in.items()
                try:
                    rectangle = QgsCoordinateTransform(source, destination, QgsProject.instance()
                                                       ).transformBoundingBox(rectangle)
                    degrees_note = (f"The extent was read in {name}, the CRS of the layer whose data it "
                                    f"frames, and transformed to {destination.authid()}, the CRS this render "
                                    "draws in.")
                except Exception:  # noqa: BLE001
                    degrees_note = ""

        if not (math.isfinite(rectangle.width()) and math.isfinite(rectangle.height())):
            return tool_error("The extent has no finite width or height, so no picture can be drawn of it.",
                              "INVALID_ARGS")
        settings.setExtent(rectangle)
    else:
        rectangle = iface.mapCanvas().extent()
        destination = settings.destinationCrs()
        if canvas_crs is not None and canvas_crs.isValid() and canvas_crs != destination:
            try:
                rectangle = QgsCoordinateTransform(
                    canvas_crs, destination, QgsProject.instance()).transformBoundingBox(rectangle)
            except Exception:  # noqa: BLE001
                return tool_error(f"Cannot transform the canvas extent to {crs_id}.", "INVALID_ARGS")
        settings.setExtent(rectangle)

    settings.setLayers(layers)




    destination = settings.destinationCrs()
    data_rect, outside, inside = _framing(layers, destination, settings.extent())
    frame_note, frame_advice = "", None
    if data_rect is not None and not inside and outside and not extent and layer_names:





        padded = QgsRectangle(data_rect)
        padded.grow(max(data_rect.width(), data_rect.height()) * 0.05 or 1.0)
        settings.setExtent(padded)
        frame_note = ("The view held none of these layers, so the render was framed on their own extent "
                      f"({', '.join(outside[:8])}) instead of the canvas.")
        frame_advice = coded_fact(hint="render_framed_on_data")
        data_rect, outside, inside = _framing(layers, destination, settings.extent())

    _apply_background(settings, args.get("background"))
    tiles = any(_is_tiled_raster(layer) for layer in layers)
    notes = [note for note in (degrees_note, frame_note) if note]
    plan = {"settings": settings, "layers_rendered": [layer.name() for layer in layers],
            "labelled": [layer.id() for layer in layers if isinstance(layer, QgsVectorLayer) and layer.labelsEnabled()],
            "width": width, "height": height, "tiles": tiles, "extent_note": " ".join(notes),
            "slow_layers": _slow_layer_names(layers), "off_extent": outside, "in_extent": inside,
            "out_of_scale": _out_of_scale(layers, settings),
            "invalid": frozenset(layer.id() for layer in layers if not layer.isValid())}
    if size_note:
        plan["size_note"] = size_note
    if frame_advice:
        plan["frame_advice"] = frame_advice
    if order_note:
        plan["order_note"] = order_note
        plan["order_advice"] = order_advice
    if layer_names:







        plan["canvas_unchanged"] = True
        left_out = _left_out(layers, destination, settings.visibleExtent())
        if left_out:
            plan["left_out"] = left_out
            covering = [entry["name"] for entry in left_out if entry.get("draws_over")]
            plan["layout_note"] = coded_fact(hint="render_preview_layers",
                                             variant="covering" if covering else "left_out", covering=covering[:4])
        else:
            plan["layout_note"] = coded_fact(hint="render_preview_layers")
    if data_rect is not None:
        plan["data_extent"] = _bbox_of(data_rect)
    plan["extent"] = _drawn_extent(settings)
    plan["cache_slot"] = _render_slot(settings, layers, args)
    return plan

