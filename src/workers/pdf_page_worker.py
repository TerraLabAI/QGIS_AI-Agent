# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


















from __future__ import annotations

import json
import math
import os
import sys


def _open_page(gdal, path: str, page: int, pages: int, dpi: float):
    source = f"PDF:{page}:{path}" if pages > 1 else path
    return gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY, allowed_drivers=["PDF"],
                       open_options=[f"DPI={max(dpi, 1.0):.3f}"])


def _is_georeferenced(dataset) -> bool:
    transform = dataset.GetGeoTransform(can_return_null=True)
    if transform is not None and tuple(transform) != (0.0, 1.0, 0.0, 0.0, 0.0, 1.0):
        return True
    return bool(dataset.GetGCPCount())


def _replace_retry(src: str, dst: str) -> None:
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            import time
            time.sleep(0.03 * (2 ** attempt))


def _write_json(path: str, payload: dict) -> None:
    staged = path + ".part"
    with open(staged, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    _replace_retry(staged, path)


def _inspect_and_render(argv: list[str]) -> int:
    preview = argv[1] == "--preview"
    path = argv[2]
    page = int(argv[3])
    requested_dpi = float(argv[4])
    max_pixels = int(argv[5])
    out_png = argv[6]
    out_json = argv[7]
    cached_png = argv[8] if len(argv) > 8 else ""

    from osgeo import gdal

    gdal.UseExceptions()
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    probe_dpi = 72.0
    try:
        first = _open_page(gdal, path, 1, 1, probe_dpi)
    except RuntimeError:
        first = None
    if first is None:
        _write_json(out_json, {"gdal_reads": False})
        return 0

    pages = len(first.GetSubDatasets() or []) or 1
    if page > pages:
        first = None
        _write_json(out_json, {"gdal_reads": True, "pages": pages, "out_of_range": True})
        return 0

    if page == 1 and (preview or pages == 1):
        dataset = first
        first = None
    else:
        first = None
        dataset = _open_page(gdal, path, page, pages, probe_dpi)
        if dataset is None:
            raise RuntimeError(f"GDAL could not open page {page}")

    if preview:

        requested_dpi = min(300.0, max(24.0, probe_dpi * int(argv[4]) / max(1, dataset.RasterXSize)))
    elif _is_georeferenced(dataset):
        dataset = None
        _write_json(out_json, {"gdal_reads": True, "pages": pages, "georeferenced": True})
        return 0

    raw_pixels = int(dataset.RasterXSize * dataset.RasterYSize * (requested_dpi / probe_dpi) ** 2)
    dpi = requested_dpi
    clamped = False
    if max_pixels > 0 and raw_pixels > max_pixels:
        dpi = max(1.0 if preview else 36.0, float(math.floor(requested_dpi * math.sqrt(max_pixels / raw_pixels))))
        clamped = True
    dataset = None

    if not clamped and cached_png and os.path.isfile(cached_png):
        try:
            if os.path.getmtime(cached_png) >= os.path.getmtime(path):
                _write_json(out_json, {
                    "gdal_reads": True, "pages": pages, "georeferenced": False,
                    "dpi": dpi, "raw_pixels": raw_pixels, "clamped": False, "reused": True,
                })
                return 0
        except OSError:
            pass

    render_ds = _open_page(gdal, path, page, pages, dpi)
    if render_ds is None:
        raise RuntimeError(f"GDAL could not open page {page} at {dpi:g} DPI")
    if preview and not 0 < render_ds.RasterXSize * render_ds.RasterYSize <= max_pixels:
        raise ValueError("Page exceeds the preview pixel budget")
    staged = out_png + ".part"
    gdal.Translate(staged, render_ds, format="PNG", creationOptions=["ZLEVEL=1"])
    render_ds = None  # noqa: F841
    _replace_retry(staged, out_png)
    if preview:
        _write_json(out_json, {"pages": pages})
        return 0
    _write_json(out_json, {
        "gdal_reads": True, "pages": pages, "georeferenced": False,
        "dpi": dpi, "raw_pixels": raw_pixels, "clamped": clamped, "reused": False,
    })
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 8 and argv[1] in ("--inspect", "--preview"):
        return _inspect_and_render(argv)
    path, out, width, height, dpi = argv[1], argv[2], int(argv[3]), int(argv[4]), float(argv[5])
    page = int(argv[6]) if len(argv) > 6 else 1
    from osgeo import gdal

    gdal.UseExceptions()

    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    source = f"PDF:{page}:{path}" if page > 1 else path
    dataset = gdal.OpenEx(source, gdal.OF_RASTER | gdal.OF_READONLY, open_options=[f"DPI={max(dpi, 1.0):.3f}"])
    staged = out + ".part"
    options = {"format": "PNG", "creationOptions": ["ZLEVEL=1"]}
    if width > 0 and height > 0:
        options["width"] = width
        options["height"] = height
    gdal.Translate(staged, dataset, **options)
    dataset = None  # noqa: F841
    _replace_retry(staged, out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
