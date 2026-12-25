# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from __future__ import annotations

import html
import os
import time
import uuid

from qgis.core import QgsLayerMetadata, QgsProject, QgsRasterLayer
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPointF, QSize, Qt
from qgis.PyQt.QtGui import QImage, QPainter, QPainterPath, QPolygonF

from ..core import layer_order, licence
from ..core.background import run_on_main_thread
from ..core.host_platform import remove_quietly, retry_file_op
from ..core.logger import log_warning
from ..core.output_paths import exports_folder
from .grid import ImageGrid

_GROUP = QT_TRANSLATE_NOOP("AIAgent", "AI images")

AI_MARK = "terralab/ai_generated"

_PAID_WAIT_S = 120


def composite(generated: QImage, grid: ImageGrid) -> QImage:

    size = QSize(grid.width, grid.height)
    rings = grid.rings


    out = run_on_main_thread(generated.convertToFormat, QImage.Format.Format_ARGB32, timeout=_PAID_WAIT_S)
    if out.size() != size:


        w, h = out.width(), out.height()
        if w * size.height() > h * size.width():
            keep = round(h * size.width() / size.height())
            out = out.copy((w - keep) // 2, 0, keep, h)
        elif w * size.height() < h * size.width():
            keep = round(w * size.height() / size.width())
            out = out.copy(0, (h - keep) // 2, w, keep)
        if out.size() != size:
            out = run_on_main_thread(out.scaled, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation, timeout=_PAID_WAIT_S)
    if not rings:
        return out
    outside = QPainterPath()
    outside.setFillRule(Qt.FillRule.OddEvenFill)
    outside.addRect(0, 0, size.width(), size.height())
    for ring in rings:
        outside.addPolygon(QPolygonF([QPointF(x, y) for x, y in ring]))
    painter = QPainter(out)
    try:


        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillPath(outside, Qt.GlobalColor.transparent)
    finally:
        painter.end()
    return out


def keep_outside(generated: QImage, source: QImage, rings: tuple, grid: ImageGrid) -> QImage:


    size = generated.size()
    painter_source = source.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
    out = painter_source.convertToFormat(QImage.Format.Format_ARGB32)
    inside = QPainterPath()
    inside.setFillRule(Qt.FillRule.OddEvenFill)
    sx, sy = size.width() / grid.width, size.height() / grid.height
    for ring in rings:
        inside.addPolygon(QPolygonF([QPointF(x * sx, y * sy) for x, y in ring]))
    painter = QPainter(out)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setClipPath(inside)
        painter.drawImage(0, 0, generated)
    finally:
        painter.end()
    return out


def read_rgba(path: str, width: int = 0, height: int = 0) -> QImage:




    from osgeo import gdal

    try:
        dataset = gdal.Translate("", path, format="MEM", width=width, height=height) if width else gdal.Open(path)
        size_x, size_y = dataset.RasterXSize, dataset.RasterYSize
        raw = dataset.ReadRaster(buf_type=gdal.GDT_Byte, band_list=[1, 2, 3, 4], buf_pixel_space=4,
                                 buf_line_space=size_x * 4, buf_band_space=1)
    except Exception:  # noqa: BLE001
        return QImage()
    return QImage(raw, size_x, size_y, size_x * 4, QImage.Format.Format_RGBA8888).copy()


def write_geotiff(image: QImage, path: str, grid: ImageGrid, request_id: str, prompt: str = "") -> None:



    from osgeo import gdal

    gdal.UseExceptions()
    rgba = run_on_main_thread(image.convertToFormat, QImage.Format.Format_RGBA8888, timeout=_PAID_WAIT_S)
    if rgba is None or rgba.isNull():
        raise ValueError("Generated image is empty")
    width, height = rgba.width(), rgba.height()
    if width <= 0 or height <= 0:
        raise ValueError(f"Generated image has empty dimensions ({width}x{height})")
    line = rgba.bytesPerLine()
    pointer = rgba.constBits()
    pointer.setsize(line * height)
    memory = gdal.GetDriverByName("MEM").Create("", width, height, 4, gdal.GDT_Byte)
    memory.WriteRaster(0, 0, width, height, bytes(pointer), width, height, gdal.GDT_Byte, [1, 2, 3, 4],
                       buf_pixel_space=4, buf_line_space=line, buf_band_space=1)
    xmin, ymin, xmax, ymax = grid.extent
    memory.SetGeoTransform((xmin, (xmax - xmin) / width, 0.0, ymax, 0.0, -(ymax - ymin) / height))
    memory.SetProjection(grid.crs_wkt)
    for index, interp in enumerate((gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand, gdal.GCI_AlphaBand), 1):
        memory.GetRasterBand(index).SetColorInterpretation(interp)
    memory.SetMetadataItem("AI_GENERATED", "TRUE")
    memory.SetMetadataItem("TIFFTAG_SOFTWARE", "AI Agent by TerraLab")
    memory.SetMetadataItem("TIFFTAG_IMAGEDESCRIPTION", "Synthetic imagery generated by AI. Not survey data.")
    memory.SetMetadataItem("AI_AGENT_REQUEST_ID", request_id)
    memory.SetMetadataItem("TIFFTAG_DATETIME", time.strftime("%Y:%m:%d %H:%M:%S", time.gmtime()))
    memory.SetMetadata([_xmp(request_id, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), prompt)], "xml:XMP")
    part = path + ".part"
    try:
        gdal.Translate(part, memory, format="COG", creationOptions=[
            "COMPRESS=DEFLATE", "PREDICTOR=YES", "BLOCKSIZE=256", "OVERVIEW_RESAMPLING=AVERAGE",
            "BIGTIFF=IF_SAFER"])
        memory = None
        retry_file_op(os.replace, part, path)
    except Exception:
        memory = None
        remove_quietly(part)
        raise


def _xmp(request_id: str, created: str, prompt: str) -> str:


    escaped = html.escape(prompt[:2000], quote=False)
    said = f"<Iptc4xmpExt:AIPromptInformation>{escaped}</Iptc4xmpExt:AIPromptInformation>" if prompt else ""
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<Iptc4xmpExt:DigitalSourceType>http://cv.iptc.org/newscodes/digitalsourcetype/"
        "compositeWithTrainedAlgorithmicMedia</Iptc4xmpExt:DigitalSourceType>"
        f"{said}<xmp:CreatorTool>TerraLab AI Agent</xmp:CreatorTool>"
        f"<xmp:CreateDate>{created}</xmp:CreateDate><dc:identifier>{request_id}</dc:identifier>"
        '</rdf:Description></rdf:RDF></x:xmpmeta>\n<?xpacket end="w"?>'
    )


def output_path(subject: str) -> str:
    from ..core.security import fits_path

    folder = os.path.join(exports_folder(), "AI images")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{subject}_{uuid.uuid4().hex[:6]}.tif")
    if not fits_path(path, margin=len(".part.aux.xml")):
        path = os.path.join(folder, uuid.uuid4().hex[:10] + ".tif")
    return path


def add_layer(path: str, name: str, prompt: str, request_id: str, parent_layer_id: str, run_token,
              drawn_ids=()) -> QgsRasterLayer:




    layer = QgsRasterLayer(path, name, "gdal")
    if not layer.isValid():
        raise RuntimeError("the GeoTIFF does not open")
    metadata = QgsLayerMetadata(layer.metadata())
    metadata.setTitle(name)
    metadata.setAbstract(f"Synthetic image drawn by a generative AI model. Not survey data. Prompt: {prompt[:500]}")
    metadata.setKeywords({"AI": ["AI-generated", "synthetic imagery"]})
    metadata.addHistoryItem(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}: generate_image. "
                            f"Drawn by a generative AI model, request {request_id}.")
    layer.setMetadata(metadata)
    _inherit(layer, drawn_ids)
    layer.setCustomProperty(AI_MARK, True)
    layer.setCustomProperty("terralab/ai_request_id", request_id)
    if parent_layer_id:
        layer.setCustomProperty("terralab/ai_parent_layer", parent_layer_id)
    with layer_order.adopted(run_token):
        _into_group(layer)
    return layer


def _inherit(layer, drawn_ids) -> None:


    try:
        project = QgsProject.instance()
        parents = [licence.parent_facts(other) for other in (project.mapLayer(i) for i in drawn_ids or ()) if other]
        licence.credit_layer(layer, [text for p in parents for text in p["licences"]],
                             licence.modified_rights([text for p in parents for text in p["rights"]]))
        licence.write_derived(layer, parents)
        layer.setCustomProperty(licence.ORIGIN_PROPERTY, True)
    except Exception as exc:  # noqa: BLE001
        log_warning(f"generate_image: credits not written: {exc}")


def _into_group(layer) -> None:
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    group_name = QCoreApplication.translate("AIAgent", _GROUP)
    project.addMapLayer(layer, False)
    (root.findGroup(group_name) or root.insertGroup(0, group_name)).insertLayer(0, layer)


def put_back(layer: QgsRasterLayer) -> str:

    layer.setCustomProperty(AI_MARK, True)
    _into_group(layer)
    return layer.id()


def _check_rules() -> dict:
    from ..core import tool_rules

    raw = tool_rules.section("geoai").get("source_check")
    return raw if isinstance(raw, dict) else {}


def _grey(image: QImage, side: int):
    import numpy as np


    small = run_on_main_thread(lambda: image.scaled(
        side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGB888), timeout=_PAID_WAIT_S)
    if small is None or small.isNull() or small.width() <= 0 or small.height() <= 0:
        return np.zeros((side, side, 3), dtype=np.float32)
    line = small.bytesPerLine()
    pointer = small.constBits()
    pointer.setsize(line * side)
    rows = np.frombuffer(bytes(pointer), np.uint8).reshape(side, line)[:, :side * 3]
    return rows.reshape(side, side, 3).astype(np.float32)


def source_check(source: QImage, generated: QImage, ground_m: float | None) -> dict:

    rules = _check_rules()
    if not rules:
        return {}
    side = int(rules.get("check_px") or 0)
    if side <= 0:
        return {}
    metres = ground_m * generated.width() / side if ground_m else None
    return compare(_grey(source, side), _grey(generated, side), metres)


def compare(a, b, metres: float | None) -> dict:

    import numpy as np

    rules = _check_rules()
    if not rules:
        return {}
    try:
        blur_px = max(1, int(rules["blur_px"]))
        diff_min, unchanged_max, offset_min_m, part_offset_min_m = (
            float(rules[key]) for key in ("diff_min", "unchanged_max", "offset_min_m", "part_offset_min_m"))
    except (KeyError, TypeError, ValueError):
        return {}
    diff = np.abs(a - b).sum(2)
    kernel = np.ones(blur_px, np.float32) / blur_px
    diff = np.apply_along_axis(np.convolve, 0, diff, kernel, "same")
    diff = np.apply_along_axis(np.convolve, 1, diff, kernel, "same")
    changed = float((diff > diff_min).mean())
    out = {"changed_pct": round(changed * 100, 1)}
    if metres:
        ga, gb = a.mean(2), b.mean(2)
        half = ga.shape[1] // 2, ga.shape[0] // 2
        whole = _offset(ga, gb)
        parts = [_offset(ga[:, :half[0]], gb[:, :half[0]]), _offset(ga[:, half[0]:], gb[:, half[0]:]),
                 _offset(ga[:half[1]], gb[:half[1]]), _offset(ga[half[1]:], gb[half[1]:])]
        spread = (max(p[0] for p in parts) - min(p[0] for p in parts)
                  + max(p[1] for p in parts) - min(p[1] for p in parts))
        out["offset_m"] = round(float(np.hypot(*whole)) * metres, 1)
        out["part_offset_m"] = round(spread * metres, 1)
    if changed < unchanged_max:
        out["hint"] = "image_unchanged_source"
    elif out.get("part_offset_m", 0) >= part_offset_min_m:
        out["hint"] = "image_seam_source"
    elif out.get("offset_m", 0) >= offset_min_m:
        out["hint"] = "image_offset_source"
    return out


def _offset(a, b) -> tuple[int, int]:

    import numpy as np

    a, b = a - a.mean(), b - b.mean()
    window = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    cross = np.fft.fft2(a * window) * np.conj(np.fft.fft2(b * window))
    peak = np.real(np.fft.ifft2(cross / (np.abs(cross) + 1e-9)))
    at = np.unravel_index(int(peak.argmax()), peak.shape)
    return tuple(int(v if v <= n // 2 else v - n) for v, n in zip(at, peak.shape))
