# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later













from __future__ import annotations

import os
import time
import uuid

from qgis.PyQt.QtCore import QSize

from ..core import limits, output_paths
from ..core.layer_order import is_remote_vector
from ..core.numbers import as_int
from ..core.qt_compat import enum_member
from ..core.security import _is_remote_share, validate_path
from ..core.snapshot_paths import source_path
from ..core.tool_registry import coded_fact, tool_error
from . import layout_child, layout_ready




_DEFAULT_LONGEST_PX = 1200



_PIXMAP_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".jfif", ".jpe", ".webp", ".gif", ".bmp", ".tif", ".tiff"})

_PDF_OPEN_DPI = 150.0

_PDF_CHILD_BYTES = 2_000_000
_PDF_CHILD_S = 170.0
_PDF_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                           "pdf_page_worker.py")


def crop_box(args: dict):






    crop = args.get("crop")
    if crop in (None, {}, ""):
        return None
    if not isinstance(crop, dict):
        return tool_error("crop is not an object.", "INVALID_ARGS", hint="render_crop_shape")
    try:
        box = tuple(float(crop.get(key, default))
                    for key, default in (("x", 0.0), ("y", 0.0), ("width", 1.0), ("height", 1.0)))
    except (TypeError, ValueError):
        return tool_error("crop holds a value that is not a number.", "INVALID_ARGS", hint="render_crop_shape")
    x, y, width, height = box
    if width <= 0 or height <= 0 or not (0.0 <= x < 1.0 and 0.0 <= y < 1.0):
        return tool_error(f"crop {box} is not a piece of the page.", "INVALID_ARGS", hint="render_crop_box")


    return (x, y, min(width, 1.0 - x), min(height, 1.0 - y))


def _zoom(args: dict) -> float:

    box = crop_box(args)
    if not isinstance(box, tuple):
        return 1.0
    return min(8.0, 1.0 / max(box[2], box[3], 0.02))


def _clamp_render_size(asked_width, asked_height) -> tuple:













    asked_width, asked_height = max(1, int(asked_width)), max(1, int(asked_height))
    max_w = limits.current("MAX_RENDER_WIDTH_PX")
    max_h = limits.current("MAX_RENDER_HEIGHT_PX")
    width, height = min(asked_width, max_w), min(asked_height, max_h)
    if (width, height) == (asked_width, asked_height):
        return width, height, ""
    shape = min(width / float(asked_width), height / float(asked_height))
    width = max(64, min(width, int(round(asked_width * shape))))
    height = max(64, min(height, int(round(asked_height * shape))))
    note = coded_fact(hint="render_size_clamped", asked_width=asked_width, asked_height=asked_height,
                      width=width, height=height, max_width=max_w, max_height=max_h)
    return width, height, note


def _sized(width_units: float, height_units: float, args: dict) -> tuple:







    asked_width, asked_height = args.get("width"), args.get("height")
    zoom = _zoom(args)
    if asked_width and asked_height:
        width, height = int(asked_width * zoom), int(asked_height * zoom)
    else:
        aspect = (float(width_units) / float(height_units)) if height_units else 1.0
        if not 0.05 <= aspect <= 20.0:
            aspect = 1.0
        longest = int((asked_width or asked_height or _DEFAULT_LONGEST_PX) * zoom)
        width, height = ((longest, max(64, round(longest / aspect))) if aspect >= 1.0
                         else (max(64, round(longest * aspect)), longest))
    width, height, _note = _clamp_render_size(width, height)
    return width, height


def cropped(image, args: dict):

    from qgis.PyQt.QtCore import QRect

    box = crop_box(args)
    if not isinstance(box, tuple):
        return image, {}
    x, y, width, height = box
    left, top = int(round(x * image.width())), int(round(y * image.height()))
    piece = image.copy(QRect(left, top,
                             max(1, int(round(width * image.width()))),
                             max(1, int(round(height * image.height())))))
    if piece.isNull():
        return image, {}
    return piece, {"crop": {"x": round(x, 3), "y": round(y, 3),
                            "width": round(width, 3), "height": round(height, 3)},
                   "crop_note": (f"This is the {round(width * 100)}% by {round(height * 100)}% piece of the "
                                 f"page starting at {round(x * 100)}%, {round(y * 100)}% from the top left, "
                                 "drawn at full size. Without crop the whole page shows.")}






_PAGE_SECONDS: dict = {}
SLOW_PAGE_S = 3.0


def note_page_seconds(key, seconds) -> None:
    if isinstance(seconds, (int, float)):
        _PAGE_SECONDS[key] = float(seconds)


def _print_layouts(manager) -> list:
    try:
        return list(manager.printLayouts())
    except (AttributeError, RuntimeError):
        return []


def layout_page_start(args: dict) -> dict:






    from qgis.core import QgsLayoutMeasurement, QgsProject

    from .layout_quality import assess_layout

    manager = QgsProject.instance().layoutManager()
    wanted = str(args.get("layout_name") or "").strip()
    layouts = _print_layouts(manager)
    names = []
    for item in layouts:
        try:
            names.append(item.name())
        except (AttributeError, RuntimeError):
            continue
    layout = manager.layoutByName(wanted) if wanted else (layouts[0] if len(layouts) == 1 else None)
    if layout is None:
        if not names:
            return tool_error("This project has no print layout to look at.", "INVALID_ARGS",
                              hint="render_no_layout")
        if wanted:
            return tool_error(f"Layout not found: {wanted}", "INVALID_ARGS", hint="render_layouts_named",
                              layouts=names[:8])
        return tool_error("This project has more than one print layout.", "INVALID_ARGS",
                          hint="render_layouts_named", layouts=names[:8])

    pages = layout.pageCollection()
    count = int(pages.pageCount())
    if count <= 0:
        return tool_error(f"Layout '{layout.name()}' has no page.", "INVALID_ARGS")
    page = as_int(args.get("page") or 1, 1)
    if not 1 <= page <= count:
        return tool_error(f"Layout '{layout.name()}' has {count} page(s), so page {page} does not exist.",
                          "INVALID_ARGS")

    facts = assess_layout(layout)
    page_box = next((row for row in facts.get("pages_mm") or [] if row.get("page") == page), None)
    rect = pages.page(page - 1).rect()
    width, height = _sized(rect.width() or 1.0, rect.height() or 1.0, args)

    inch = layout.convertToLayoutUnits(QgsLayoutMeasurement(25.4))
    dpi = layout_ready.page_dpi(width, height, rect.width() or 1.0, rect.height() or 1.0, inch)

    outside = [row.get("item") for row in facts.get("items") or []
               if row.get("status") == "warning" and row.get("inside_page") is False]
    out = {"layout_name": layout.name(), "page": page, "page_count": count,
           "layout_items": facts.get("items") or [], "layout_status": facts.get("status")}
    if page_box:
        out["page_mm"] = {key: value for key, value in page_box.items() if key != "page"}
    if outside:
        out["items_outside_page"] = outside
        out["note"] = f"Off the page and cut on export: {', '.join(str(name) for name in outside[:8])}."
        out["note_next_hint"] = "layout_items_outside_page"
    if facts.get("warnings"):
        out["layout_warnings"] = facts["warnings"][:8]
    plan = {"layout_name": layout.name(), "page": page, "width": width, "height": height, "dpi": dpi,
            "facts": out, "page_key": (QgsProject.instance().fileName(), layout.name(), page)}
    job = _page_job(layout, plan)
    if job is not None:
        plan["job"] = job
        return plan
    return layout_page_ready(plan)


def layout_page_ready(plan: dict) -> dict:

    from qgis.core import QgsProject

    layout = QgsProject.instance().layoutManager().layoutByName(plan["layout_name"])
    if layout is None:
        return tool_error(f"Layout not found: {plan['layout_name']}", "INVALID_ARGS", hint="render_layout_list")

    plan["ready"] = layout_ready.start(layout, {plan["page"] - 1}, plan["dpi"],
                                       device={"size": (plan["width"], plan["height"])})
    return plan







_HEAVY_VECTOR_FEATURES = 50_000
_HEAVY_VECTOR_BYTES = 10 * 1024 * 1024
_SCAN_COUNT_SUFFIXES = frozenset({".geojson", ".json", ".csv", ".txt", ".kml", ".gml", ".xml"})


def _heavy_vector_page(layout) -> bool:


    from qgis.core import QgsVectorLayer

    layers = layout_child._drawn_layers(layout)
    if not layers:
        return False
    total = 0
    total_bytes = 0
    for layer in layers:
        try:
            if not isinstance(layer, QgsVectorLayer) or is_remote_vector(layer):
                continue
            provider = str(layer.providerType() or "").casefold()
            if provider not in ("ogr", "spatialite", "gpx", "memory", "delimitedtext"):
                continue
            local_file = source_path(layer)

            if local_file and not _is_remote_share(local_file) \
                    and os.path.splitext(local_file)[1].lower() not in (".gpkg", ".sqlite") \
                    and os.path.isfile(local_file):
                total_bytes += os.path.getsize(local_file)
                if total_bytes >= _HEAVY_VECTOR_BYTES:
                    return True
            if provider == "ogr" and os.path.splitext(local_file)[1].lower() in _SCAN_COUNT_SUFFIXES:
                continue
            count = int(layer.featureCount())
            if count > 0:
                total += count
                if total >= _HEAVY_VECTOR_FEATURES:
                    return True
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"Layer size not read for the render plan: {exc}")
            continue
    return False


def _page_job(layout, plan: dict) -> dict | None:



    if _PAGE_SECONDS.get(plan["page_key"], 0.0) < SLOW_PAGE_S and not _heavy_vector_page(layout):
        return None

    if layout_child.why_not({"format": "pdf"}, layout):
        return None
    try:
        copy = layout_child.write_copy()
    except Exception:  # noqa: BLE001
        return None
    return {"project_path": copy, "layout_name": layout.name(), "format": "png", "dpi": plan["dpi"],
            "output_path": os.path.join(os.path.dirname(copy), "page.png"),
            "page_image": [plan["page"] - 1, plan["width"], plan["height"]], "settings": layout_child.settings(),
            "keep_layers": layout_child.keep_layers(layout),

            "simplify_for_print": False}


def layout_page_draw(started: dict) -> dict:






    from qgis.core import QgsLayoutExporter, QgsProject

    layout = QgsProject.instance().layoutManager().layoutByName(started["layout_name"])
    if layout is None:
        return tool_error(f"Layout not found: {started['layout_name']}", "INVALID_ARGS",
                          hint="render_layout_list")
    page, size = started["page"], QSize(started["width"], started["height"])
    held = _three_d_maps(layout, page - 1)
    began = time.monotonic()
    try:
        for item in held:
            item.setVisible(False)
        image = layout_ready.drawn(layout, started["ready"],
                                   lambda: QgsLayoutExporter(layout).renderPageToImage(page - 1, size, 0))
    finally:
        for item in held:
            item.setVisible(True)
    note_page_seconds(started.get("page_key"), time.monotonic() - began)
    if image is None or image.isNull():
        return tool_error(f"QGIS could not draw page {page} of '{layout.name()}'.", "EXECUTION_FAILED",
                          hint="render_page_not_drawn")
    facts = started["facts"]
    if held:
        names = _mark_left_out(image, layout, page - 1, held)
        facts = {**facts, "three_d_maps_left_out": names,
                 "three_d_note": ("A 3D map is left as a grey frame in this look: QGIS draws a 3D scene on its "
                                  "main thread until every terrain and tile has loaded, which held QGIS past "
                                  "this call's limit on 12 of 51 such looks. Exporting the layout draws it.")}
    return {"image": image, "facts": facts}


def _three_d_maps(layout, page_index: int) -> list:




    from qgis.core import QgsLayoutItemRegistry

    kind = getattr(QgsLayoutItemRegistry, "Layout3DMap", None)
    if kind is None:
        return []
    found = []
    for item in layout.items():
        try:
            if item.type() == kind and item.isVisible() and item.page() == page_index:
                found.append(item)
        except (AttributeError, RuntimeError):
            continue
    return found


def _mark_left_out(image, layout, page_index: int, items: list) -> list:

    from qgis.PyQt.QtCore import QRectF, Qt
    from qgis.PyQt.QtGui import QColor, QPainter, QPen

    page = layout.pageCollection().page(page_index)
    origin = page.pos()
    rect = page.rect()
    sx = image.width() / (rect.width() or 1.0)
    sy = image.height() / (rect.height() or 1.0)
    names = []
    painter = QPainter(image)
    try:
        painter.setPen(QPen(QColor(150, 150, 150), max(1.0, sx * 0.3)))
        for item in items:
            box = item.sceneBoundingRect()
            target = QRectF((box.x() - origin.x()) * sx, (box.y() - origin.y()) * sy, box.width() * sx,
                            box.height() * sy)
            painter.fillRect(target, QColor(235, 235, 235))
            painter.drawRect(target)
            name = item.displayName() or "3D map"
            painter.drawText(target, int(enum_member(Qt, "AlignmentFlag", "AlignCenter")),
                             f"3D map: {name}\n(not drawn in this look)")
            names.append(name)
    finally:
        painter.end()
    return names


def _svg_image(path: str, args: dict):

    try:
        from qgis.PyQt.QtGui import QImage, QPainter
        from qgis.PyQt.QtSvg import QSvgRenderer
    except ImportError:  # pragma: no cover
        return None, "this QGIS has no QtSvg, so an SVG cannot be rasterised here"
    renderer = QSvgRenderer(path)
    if not renderer.isValid():
        return None, "the SVG did not parse"
    size = renderer.defaultSize()
    width, height = _sized(size.width() or 1, size.height() or 1, args)
    image = QImage(width, height, enum_member(QImage, "Format", "Format_ARGB32"))
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()
    return image, ""


def _pdf_with_qt(path: str, page: int, args: dict):

    QPdfDocument = None
    for module in ("qgis.PyQt.QtPdf", "PyQt6.QtPdf", "PyQt5.QtPdf"):
        try:
            QPdfDocument = __import__(module, fromlist=["QPdfDocument"]).QPdfDocument
            break
        except (ImportError, AttributeError):
            continue
    if QPdfDocument is None:
        return None, ""
    document = QPdfDocument(None)
    document.load(path)
    count = int(document.pageCount() or 0)
    if count <= 0:
        return None, "the PDF has no page this QGIS can read"
    if page > count:
        return None, f"the PDF has {count} page(s), so page {page} does not exist"
    size = document.pagePointSize(page - 1)
    width, height = _sized(size.width() or 1.0, size.height() or 1.0, args)
    image = document.render(page - 1, QSize(width, height))
    if image is None or image.isNull():
        return None, "Qt could not draw that PDF page"
    return image, ""


def _page_mm(structure: dict, page: int = 1) -> tuple:

    rows = structure.get("page_details") if isinstance(structure, dict) else None
    if not isinstance(rows, list) or not rows:
        return 0.0, 0.0
    index = page - 1 if 1 <= page <= len(rows) else 0
    entry = rows[index] if isinstance(rows[index], dict) else {}
    return float(entry.get("width_mm") or 0), float(entry.get("height_mm") or 0)


def _first_page_mm(structure: dict) -> tuple:

    return _page_mm(structure, 1)


def _pdf_with_gdal(path: str, args: dict, structure: dict | None = None, page: int = 1):






    pages_known = int((structure or {}).get("pages") or 0)
    if pages_known > 0 and page > pages_known:
        return None, f"the PDF has {pages_known} page(s), so page {page} does not exist"
    width_mm, height_mm = _page_mm(structure or {}, page)
    if width_mm > 0 and height_mm > 0:
        width, height = _sized(width_mm, height_mm, args)
        dpi = 25.4 * max(width / width_mm, height / height_mm)
        image, why = _pdf_in_child(path, width, height, dpi, page=page)
        if image is not None or why:
            return image, why
    try:
        from osgeo import gdal
    except ImportError:  # pragma: no cover
        return None, "GDAL is not importable here"








    memory = f"/vsimem/render_look_{uuid.uuid4().hex}.png"
    dataset = None
    try:
        dataset = gdal.Open(path)
        if dataset is None:
            return None, "GDAL has no PDF driver in this QGIS build"
        count = len(dataset.GetSubDatasets() or []) or 1
        if page > count:
            return None, f"the PDF has {count} page(s), so page {page} does not exist"
        source = f"PDF:{page}:{path}" if count > 1 else path
        if count > 1:
            dataset = None
            dataset = gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY)
            if dataset is None:
                return None, f"GDAL could not open page {page} of the PDF"
        width, height = _sized(dataset.RasterXSize or 1, dataset.RasterYSize or 1, args)





        dpi = _PDF_OPEN_DPI * max(width / float(dataset.RasterXSize or 1),
                                  height / float(dataset.RasterYSize or 1))
        if dpi < _PDF_OPEN_DPI / 2:
            dataset = None
            dataset = gdal.OpenEx(source, gdal.OF_RASTER, open_options=[f"DPI={max(dpi, 1.0):.3f}"])
        gdal.Translate(memory, dataset, format="PNG", width=width, height=height)
        handle = gdal.VSIFOpenL(memory, "rb")
        if handle is None:
            return None, "GDAL wrote no image for that PDF"
        try:
            gdal.VSIFSeekL(handle, 0, 2)
            length = gdal.VSIFTellL(handle)
            gdal.VSIFSeekL(handle, 0, 0)
            raw = gdal.VSIFReadL(1, length, handle)
        finally:
            gdal.VSIFCloseL(handle)
    except Exception as exc:  # noqa: BLE001
        return None, f"GDAL could not rasterise the PDF ({exc})"
    finally:
        dataset = None
        try:
            from osgeo import gdal as _gdal

            _gdal.Unlink(memory)
        except Exception:  # nosec B110
            pass
    from qgis.PyQt.QtGui import QImage

    image = QImage()
    if not image.loadFromData(raw):
        return None, "the page GDAL drew did not decode"
    return image, ""


def _pdf_in_child(path: str, width: int, height: int, dpi: float, page: int = 1):








    import subprocess  # nosec B404

    from qgis.PyQt.QtGui import QImage

    from ..core.background import run_on_main_thread
    from ..core.host_platform import IS_WINDOWS, remove_tree
    from ..core.policy import create_managed_temp_dir
    from .child_python import _tail, environment, exit_name, python_for_child, start_refused
    from .render_wait import stop_requested

    python = run_on_main_thread(python_for_child, timeout=10)
    if not python:
        return None, ""
    work = create_managed_temp_dir("pdfpage-")
    out_png, log_path = os.path.join(work, "page.png"), os.path.join(work, "worker.log")
    env = environment(python, work)
    env["GDAL_PAM_ENABLED"] = "NO"
    kwargs = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                   | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    try:
        with open(log_path, "wb") as log_handle:
            try:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", _PDF_WORKER, path, out_png, str(int(width)), str(int(height)),
                     f"{dpi:.3f}", str(int(page))],
                    cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log_handle, stderr=subprocess.STDOUT,
                    **kwargs)
            except OSError as exc:
                start_refused(exc)
                return None, ""
            started = time.monotonic()
            while process.poll() is None:
                if stop_requested() or time.monotonic() - started > _PDF_CHILD_S:
                    process.kill()
                    process.wait()
                    return None, ("the page was stopped" if stop_requested()
                                  else f"GDAL drew nothing in {int(_PDF_CHILD_S)} s")
                time.sleep(0.1)
        code = process.returncode
        if code != 0 or not os.path.isfile(out_png):
            name = exit_name(code)
            return None, ("GDAL's PDF driver ended without a page" + (f" ({name})" if name else "")
                          + (f": {_tail(log_path, 300)}" if not name and _tail(log_path, 300) else ""))
        image = QImage(out_png)
        if image.isNull():
            return None, "the page GDAL drew did not decode"
        return image, ""
    finally:
        remove_tree(work)


def file_image(args: dict) -> dict:






    path = str(args.get("path") or "").strip()
    if not path:
        return tool_error("render_map with target file needs path, the file to look at.", "INVALID_ARGS",
                          hint="render_file_path")
    path = output_paths.resolve_read(path)
    path_error = validate_path(path)
    if path_error:
        return tool_error(path_error, "INVALID_ARGS")
    if not os.path.isfile(path):
        return tool_error(f"No file at {path}.", "INVALID_ARGS", hint="render_file_missing")
    page = as_int(args.get("page") or 1, 1)
    suffix = os.path.splitext(path)[1].lower()

    if suffix == ".pdf":
        from .pdf_facts import pdf_facts

        structure = pdf_facts(path)
        image, why = _pdf_with_qt(path, page, args)
        if image is None:
            fallback, gdal_why = _pdf_with_gdal(path, args, structure, page=page)
            if fallback is not None:
                return {"image": fallback, "facts": {"source_file": path, "page": page, "pdf": structure}}



            return tool_error(f"This QGIS cannot turn {os.path.basename(path)} into a picture: "
                              f"{'; '.join(part for part in (why, gdal_why) if part)}.", "EXECUTION_FAILED",
                              hint="render_pdf_unreadable",
                              pdf=structure)
        return {"image": image, "facts": {"source_file": path, "page": page, "pdf": structure}}

    if suffix == ".svg":
        image, why = _svg_image(path, args)
        if image is None:
            return tool_error(f"Could not read {os.path.basename(path)}: {why}.", "EXECUTION_FAILED",
                              hint="render_png_opens")
        return {"image": image, "facts": {"source_file": path}}

    if suffix not in _PIXMAP_SUFFIXES:
        return tool_error(f"render_map cannot draw {suffix or 'that file'}.", "INVALID_ARGS",
                          hint="render_file_kinds")
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QImage, QImageReader

    reader = QImageReader(path)
    orig_size = reader.size()
    if orig_size.isValid() and orig_size.width() > 0 and orig_size.height() > 0:
        width, height = _sized(orig_size.width(), orig_size.height(), args)
        width, height, _note = _clamp_render_size(width, height)
        if width < orig_size.width() or height < orig_size.height():
            keep_aspect = enum_member(Qt, "AspectRatioMode", "KeepAspectRatio")
            reader.setScaledSize(orig_size.scaled(QSize(width, height), keep_aspect))
        image = reader.read()
        if image.isNull():
            image = QImage(path)
        file_w, file_h = orig_size.width(), orig_size.height()
    else:
        image = QImage(path)
        file_w, file_h = image.width(), image.height()
    if image.isNull():
        return tool_error(f"{os.path.basename(path)} did not decode as a picture.", "EXECUTION_FAILED",
                          hint="render_png_opens")
    facts = {"source_file": path, "file_pixels": {"width": file_w, "height": file_h}}
    return {"image": _under_render_cap(image, args), "facts": facts}


def _under_render_cap(image, args: dict):





    from qgis.PyQt.QtCore import Qt

    width, height = _sized(image.width() or 1, image.height() or 1, args)
    width, height, _note = _clamp_render_size(width, height)
    if width >= image.width() and height >= image.height():
        return image
    smooth = enum_member(Qt, "TransformationMode", "SmoothTransformation")
    return image.scaled(QSize(width, height),
                        enum_member(Qt, "AspectRatioMode", "KeepAspectRatio"), smooth)
