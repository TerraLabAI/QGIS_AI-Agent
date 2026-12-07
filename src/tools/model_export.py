# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


























































from __future__ import annotations

import math
import os
import struct

import numpy as np

from ..core import net, security
from ..core.background import heartbeat, run_on_main_thread
from ..core.logger import log_warning
from ..core.qt_compat import enum_member
from ..core.tool_registry import coded_fact, tool_error
from ._layers import layer_not_found, resolve_layer
from .layer_files import discard_staged_write, publish_staged_write, staging_path




DEFAULT_MAX_CELLS = 250_000


MAX_CELLS_CEILING = 1_000_000

MIN_GRID = 3
FORMATS = ("obj", "stl")
_EXTENSIONS = {".obj": "obj", ".stl": "stl"}

_BASE_FRACTION = 0.05


_CHECK_EVERY_ROWS = 32

_NEIGHBOURS = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
_TRIANGLE = struct.Struct("<12fH")
_STL_DTYPE = np.dtype([
    ("n", "<f4", 3),
    ("v1", "<f4", 3),
    ("v2", "<f4", 3),
    ("v3", "<f4", 3),
    ("attr", "<u2"),
])
_NP_DTYPES = {
    (4, True, True): np.float32,
    (8, True, True): np.float64,
    (1, False, False): np.uint8,
    (1, False, True): np.int8,
    (2, False, False): np.uint16,
    (2, False, True): np.int16,
    (4, False, False): np.uint32,
    (4, False, True): np.int32,
    (8, False, False): np.uint64,
    (8, False, True): np.int64,
}


def _read_grid(args: dict) -> dict:






    from qgis.core import Qgis, QgsRasterLayer, QgsRectangle

    reference = str(args.get("layer_name") or "").strip()
    layer = resolve_layer(reference) if reference else None
    if layer is None:
        return {"error": layer_not_found(reference)}
    if not isinstance(layer, QgsRasterLayer):
        return {"error": tool_error(
            f"{layer.name()!r} is not a raster layer, so it carries no elevation to build a mesh from.",
            "INVALID_ARGS", hint="mesh_layer_not_raster", layer=layer.name())}
    provider = layer.dataProvider()
    if provider is None or not layer.isValid():
        return {"error": tool_error(
            f"{layer.name()!r} has no readable data source.", "EXECUTION_FAILED",
            hint="mesh_raster_unreadable", layer=layer.name())}

    band = int(args.get("band") or 1)
    if band < 1 or band > max(1, layer.bandCount()):
        return {"error": tool_error(
            f"band must be between 1 and {layer.bandCount()} for {layer.name()!r}.", "INVALID_ARGS",
            hint="mesh_band_out_of_range", layer=layer.name(), bands=layer.bandCount())}

    full = layer.extent()
    asked = args.get("extent")
    if asked is not None:
        values = asked if isinstance(asked, (list, tuple)) else None
        if values is None or len(values) != 4:
            return {"error": tool_error(
                "extent must be four numbers: [xmin, ymin, xmax, ymax], in the layer's own CRS.",
                "INVALID_ARGS", hint="mesh_extent_shape", crs=layer.crs().authid() or "the layer CRS")}
        try:
            xmin, ymin, xmax, ymax = (float(v) for v in values)
        except (TypeError, ValueError):
            return {"error": tool_error("extent must be four numbers.", "INVALID_ARGS",
                                        hint="mesh_extent_numbers")}
        if xmax <= xmin or ymax <= ymin:
            return {"error": tool_error(
                "extent must read [xmin, ymin, xmax, ymax] with the maxima larger.", "INVALID_ARGS",
                hint="mesh_extent_order")}
        rect = QgsRectangle(xmin, ymin, xmax, ymax).intersect(full)
        if rect.isEmpty():
            return {"error": tool_error(
                f"That extent does not meet {layer.name()!r}, which covers "
                f"[{full.xMinimum():.6g}, {full.yMinimum():.6g}, {full.xMaximum():.6g}, "
                f"{full.yMaximum():.6g}] in {layer.crs().authid() or 'its own CRS'}.",
                "INVALID_ARGS", hint="mesh_extent_outside")}
    else:
        rect = QgsRectangle(full)



    cell_x = float(layer.rasterUnitsPerPixelX() or 0.0)
    cell_y = float(layer.rasterUnitsPerPixelY() or 0.0)
    if cell_x <= 0 or cell_y <= 0:
        cell_x = rect.width() / max(1, layer.width())
        cell_y = rect.height() / max(1, layer.height())
    native_x = max(MIN_GRID, int(round(rect.width() / cell_x)) if cell_x > 0 else MIN_GRID)
    native_y = max(MIN_GRID, int(round(rect.height() / cell_y)) if cell_y > 0 else MIN_GRID)

    max_cells = int(args.get("max_cells") or DEFAULT_MAX_CELLS)
    max_cells = max(MIN_GRID * MIN_GRID, min(MAX_CELLS_CEILING, max_cells))
    nx, ny = native_x, native_y
    if nx * ny > max_cells:
        shrink = math.sqrt(max_cells / float(nx * ny))
        nx = max(MIN_GRID, int(nx * shrink))
        ny = max(MIN_GRID, int(ny * shrink))


        while nx * ny > max_cells and max(nx, ny) > MIN_GRID:
            if nx >= ny:
                nx -= 1
            else:
                ny -= 1

    block = provider.block(band, rect, nx, ny)
    if block is None or not block.isValid():
        return {"error": tool_error(
            f"QGIS could not read band {band} of {layer.name()!r} over that extent.", "EXECUTION_FAILED",
            hint="mesh_block_unreadable", layer=layer.name(), band=band)}

    data_type = provider.dataType(band)
    is_float = data_type in (enum_member(Qgis, "DataType", "Float32", None),
                             enum_member(Qgis, "DataType", "Float64", None))
    unsigned = {enum_member(Qgis, "DataType", name, None) for name in ("Byte", "UInt16", "UInt32")}
    try:
        from qgis.core import QgsRasterBlock

        item_size = int(QgsRasterBlock.typeSize(data_type))
    except Exception:  # noqa: BLE001
        item_size = 0
    signed = data_type not in unsigned
    np_dtype = _NP_DTYPES.get((item_size, is_float, signed))
    raw = bytes(block.data()) if np_dtype is not None else b""
    if np_dtype is not None and len(raw) == item_size * nx * ny:


        values = np.frombuffer(raw, dtype=np_dtype).reshape(ny, nx)[::-1].astype(np.float64, copy=True)
    else:


        raw_grid = [float(block.value(row, col)) for row in range(ny - 1, -1, -1) for col in range(nx)]
        values = np.asarray(raw_grid, dtype=np.float64).reshape(ny, nx)

    nodata: list[float] = []
    try:
        if block.hasNoDataValue():
            nodata.append(float(block.noDataValue()))
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    try:
        if provider.sourceHasNoDataValue(band):
            nodata.append(float(provider.sourceNoDataValue(band)))
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    crs = layer.crs()
    return {
        "values": values, "nx": nx, "ny": ny,
        "native_nx": native_x, "native_ny": native_y,
        "max_cells": max_cells,
        "cell_x": rect.width() / max(1, nx - 1), "cell_y": rect.height() / max(1, ny - 1),
        "native_cell_x": cell_x, "native_cell_y": cell_y,
        "extent": [rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()],
        "nodata": nodata,
        "layer_name": layer.name(), "layer_id": layer.id(), "band": band,
        "crs": crs.authid() or crs.description(), "geographic": bool(crs.isGeographic()),
        "units": _unit_name(crs),
    }


def _unit_name(crs) -> str:

    try:
        from qgis.core import QgsUnitTypes

        return str(QgsUnitTypes.toAbbreviatedString(crs.mapUnits()) or "")
    except Exception:  # noqa: BLE001
        return "degrees" if getattr(crs, "isGeographic", lambda: False)() else ""


def _fill_holes(values, nx: int, ny: int, nodata: list) -> tuple[int, int]:







    is_array = isinstance(values, np.ndarray)
    grid = values.reshape(ny, nx) if is_array else np.asarray(values, dtype=np.float64).reshape(ny, nx)
    unknown = ~np.isfinite(grid)
    for sentinel in nodata:
        if not math.isnan(sentinel):
            unknown |= grid == sentinel
    missing = int(unknown.sum())
    if missing == 0:
        return 0, 0
    if missing == nx * ny:
        if not is_array:
            for idx in range(len(values)):
                values[idx] = None
        return missing, 0


    rows = np.flatnonzero(unknown.any(axis=1))
    cols = np.flatnonzero(unknown.any(axis=0))
    r0, r1 = int(rows[0]), int(rows[-1]) + 1
    c0, c1 = int(cols[0]), int(cols[-1]) + 1
    br0, br1 = max(0, r0 - 1), min(ny, r1 + 1)
    bc0, bc1 = max(0, c0 - 1), min(nx, c1 + 1)
    h, w = r1 - r0, c1 - c0
    valid_pad = np.zeros((h + 2, w + 2), dtype=np.uint8)
    val_pad = np.zeros((h + 2, w + 2), dtype=np.float64)
    pr0, pc0 = 1 - (r0 - br0), 1 - (c0 - bc0)
    sub_u_full = unknown[br0:br1, bc0:bc1]
    sub_g_full = grid[br0:br1, bc0:bc1]
    valid_pad[pr0:pr0 + (br1 - br0), pc0:pc0 + (bc1 - bc0)] = ~sub_u_full
    val_pad[pr0:pr0 + (br1 - br0), pc0:pc0 + (bc1 - bc0)] = np.where(sub_u_full, 0.0, sub_g_full)

    sub_unknown = unknown[r0:r1, c0:c1]
    sub_grid = grid[r0:r1, c0:c1]
    inner_valid = valid_pad[1:h + 1, 1:w + 1]
    inner_val = val_pad[1:h + 1, 1:w + 1]
    filled = 0
    remaining = missing
    while remaining > 0:
        heartbeat()
        cnt = (
            valid_pad[0:h, 0:w] + valid_pad[0:h, 1:w + 1] + valid_pad[0:h, 2:w + 2]
            + valid_pad[1:h + 1, 0:w] + valid_pad[1:h + 1, 2:w + 2]
            + valid_pad[2:h + 2, 0:w] + valid_pad[2:h + 2, 1:w + 1] + valid_pad[2:h + 2, 2:w + 2]
        )
        wave = sub_unknown & (cnt > 0)
        if not wave.any():
            break
        tot = (
            val_pad[0:h, 0:w] + val_pad[0:h, 1:w + 1] + val_pad[0:h, 2:w + 2]
            + val_pad[1:h + 1, 0:w] + val_pad[1:h + 1, 2:w + 2]
            + val_pad[2:h + 2, 0:w] + val_pad[2:h + 2, 1:w + 1] + val_pad[2:h + 2, 2:w + 2]
        )
        wave_vals = tot[wave] / cnt[wave]
        sub_grid[wave] = wave_vals
        inner_val[wave] = wave_vals
        inner_valid[wave] = 1
        sub_unknown[wave] = False
        n_wave = int(wave.sum())
        filled += n_wave
        remaining -= n_wave

    if not is_array:
        flat = grid.ravel().tolist()
        if remaining > 0:
            for idx in np.flatnonzero(unknown.ravel()).tolist():
                flat[idx] = None
        values[:] = flat
    return missing, filled


def _write_obj(handle, values, nx, ny, dx, dy, z_factor, comments, places: int) -> tuple[int, int]:






    cancel = net.current_cancel_check()
    z_grid = np.asarray(values, dtype=np.float64).reshape(ny, nx) * z_factor
    x_strs = [f"v {i * dx:.{places}f} " for i in range(nx)]
    y_strs = [f"{j * dy:.{places}f} " for j in range(ny)]
    for comment in comments:
        handle.write(f"# {comment}\n")
    out: list[str] = []
    for j in range(ny):
        y_str = y_strs[j]
        out.extend(f"{xs}{y_str}{z:.4f}\n" for xs, z in zip(x_strs, z_grid[j].tolist()))
        if j % _CHECK_EVERY_ROWS == 0:
            handle.write("".join(out))
            out = []
            heartbeat()
            if cancel is not None and cancel():
                raise InterruptedError("export_3d_model cancelled")
    if out:
        handle.write("".join(out))

    handle.write("g terrain\n")
    out = []
    for j in range(ny - 1):
        row, above = j * nx + 1, (j + 1) * nx + 1
        out.extend(
            f"f {a} {a + 1} {c}\nf {a} {c} {c - 1}\n"
            for a, c in zip(range(row, row + nx - 1), range(above + 1, above + nx))
        )
        if j % _CHECK_EVERY_ROWS == 0:
            handle.write("".join(out))
            out = []
            heartbeat()
            if cancel is not None and cancel():
                raise InterruptedError("export_3d_model cancelled")
    if out:
        handle.write("".join(out))
    return nx * ny, 2 * (nx - 1) * (ny - 1)


def _fan(apex, ring):

    for k in range(len(ring) - 1):
        yield apex, ring[k], ring[k + 1]


def _solid_triangles(values, nx, ny, dx, dy, z_factor, z_base):





    flat = values.ravel() if isinstance(values, np.ndarray) else values

    def vertex(i, j):
        return (i * dx, j * dy, float(flat[j * nx + i]) * z_factor)

    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b = vertex(i, j), vertex(i + 1, j)
            c, d = vertex(i + 1, j + 1), vertex(i, j + 1)
            yield a, b, c
            yield a, c, d

    yield from _base_and_wall_triangles(flat, nx, ny, dx, dy, z_factor, z_base)


def _base_and_wall_triangles(flat, nx, ny, dx, dy, z_factor, z_base):
    def vertex(i, j):
        return (i * dx, j * dy, float(flat[j * nx + i]) * z_factor)

    x1, y1 = (nx - 1) * dx, (ny - 1) * dy
    c00 = (0.0, 0.0, z_base)
    c10 = (x1, 0.0, z_base)
    c11 = (x1, y1, z_base)
    c01 = (0.0, y1, z_base)
    yield c00, c11, c10
    yield c00, c01, c11
    yield from _fan(c00, [c10] + [vertex(i, 0) for i in range(nx - 1, -1, -1)])
    yield from _fan(c10, [c11] + [vertex(nx - 1, j) for j in range(ny - 1, -1, -1)])
    yield from _fan(c11, [c01] + [vertex(i, ny - 1) for i in range(nx)])
    yield from _fan(c01, [c00] + [vertex(0, j) for j in range(ny)])


def solid_triangle_count(nx: int, ny: int) -> int:

    return 2 * (nx - 1) * (ny - 1) + 2 + 2 * nx + 2 * ny


def _pack_triangle_normal(pack, a, b, c) -> bytes:
    ax, ay, az = a
    bx, by, bz = b
    cx, cy, cz = c
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nxn, nyn, nzn = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nxn * nxn + nyn * nyn + nzn * nzn)
    if length > 0:
        nxn, nyn, nzn = nxn / length, nyn / length, nzn / length
    else:
        nxn = nyn = nzn = 0.0
    return pack(nxn, nyn, nzn, ax, ay, az, bx, by, bz, cx, cy, cz, 0)


def _write_stl(handle, values, nx, ny, dx, dy, z_factor, z_base, title: str) -> int:

    cancel = net.current_cancel_check()
    total = solid_triangle_count(nx, ny)


    handle.write(title.encode("ascii", "replace")[:80].ljust(80, b"\0"))
    handle.write(struct.pack("<I", total))

    z_grid = np.asarray(values, dtype=np.float64).reshape(ny, nx) * z_factor
    xs = (np.arange(nx, dtype=np.float64) * dx).astype(np.float32)
    ys = (np.arange(ny, dtype=np.float64) * dy).astype(np.float32)
    w = nx - 1
    dx_dy = dx * dy
    dx_dy_sq = dx_dy * dx_dy
    strip_rows = max(1, min(ny - 1, max(1, 32768 // max(1, w))))
    buf = np.empty(2 * strip_rows * w, dtype=_STL_DTYPE)
    buf["attr"] = 0
    written = 0

    for r0 in range(0, ny - 1, strip_rows):
        r1 = min(ny - 1, r0 + strip_rows)
        h = r1 - r0
        n_quads = h * w
        out = buf[:2 * n_quads]
        t1 = out[0::2]
        t2 = out[1::2]

        z00 = z_grid[r0:r1, :-1]
        z10 = z_grid[r0:r1, 1:]
        z11 = z_grid[r0 + 1:r1 + 1, 1:]
        z01 = z_grid[r0 + 1:r1 + 1, :-1]


        nx1 = (z00 - z10) * dy
        ny1 = (z10 - z11) * dx
        inv1 = np.sqrt(nx1 * nx1 + ny1 * ny1 + dx_dy_sq)
        inv1 = np.where(inv1 > 0.0, 1.0 / inv1, 0.0)
        t1["n"][:, 0] = (nx1 * inv1).ravel()
        t1["n"][:, 1] = (ny1 * inv1).ravel()
        t1["n"][:, 2] = (dx_dy * inv1).ravel()


        nx2 = (z01 - z11) * dy
        ny2 = (z00 - z01) * dx
        inv2 = np.sqrt(nx2 * nx2 + ny2 * ny2 + dx_dy_sq)
        inv2 = np.where(inv2 > 0.0, 1.0 / inv2, 0.0)
        t2["n"][:, 0] = (nx2 * inv2).ravel()
        t2["n"][:, 1] = (ny2 * inv2).ravel()
        t2["n"][:, 2] = (dx_dy * inv2).ravel()

        x0_b = np.broadcast_to(xs[:-1], (h, w)).ravel()
        x1_b = np.broadcast_to(xs[1:], (h, w)).ravel()
        y0_b = np.broadcast_to(ys[r0:r1, None], (h, w)).ravel()
        y1_b = np.broadcast_to(ys[r0 + 1:r1 + 1, None], (h, w)).ravel()
        z00_f = z00.astype(np.float32).ravel()
        z10_f = z10.astype(np.float32).ravel()
        z11_f = z11.astype(np.float32).ravel()
        z01_f = z01.astype(np.float32).ravel()

        t1["v1"][:, 0] = x0_b
        t1["v1"][:, 1] = y0_b
        t1["v1"][:, 2] = z00_f
        t1["v2"][:, 0] = x1_b
        t1["v2"][:, 1] = y0_b
        t1["v2"][:, 2] = z10_f
        t1["v3"][:, 0] = x1_b
        t1["v3"][:, 1] = y1_b
        t1["v3"][:, 2] = z11_f

        t2["v1"][:, 0] = x0_b
        t2["v1"][:, 1] = y0_b
        t2["v1"][:, 2] = z00_f
        t2["v2"][:, 0] = x1_b
        t2["v2"][:, 1] = y1_b
        t2["v2"][:, 2] = z11_f
        t2["v3"][:, 0] = x0_b
        t2["v3"][:, 1] = y1_b
        t2["v3"][:, 2] = z01_f

        handle.write(memoryview(out))
        written += 2 * n_quads
        heartbeat()
        if cancel is not None and cancel():
            raise InterruptedError("export_3d_model cancelled")

    pack = _TRIANGLE.pack
    flat = np.asarray(values, dtype=np.float64).ravel()
    wall_chunks = [
        _pack_triangle_normal(pack, a, b, c)
        for a, b, c in _base_and_wall_triangles(flat, nx, ny, dx, dy, z_factor, z_base)
    ]
    handle.write(b"".join(wall_chunks))
    written += len(wall_chunks)
    return written


def _number(args: dict, key: str, default: float, low: float, high: float):
    value = args.get(key)
    if value is None or value == "":
        return default, None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default, tool_error(f"{key} must be a number.", "INVALID_ARGS",
                                   hint="mesh_number_invalid", key=key, low=low, high=high)
    if math.isnan(number) or number < low or number > high:
        return default, tool_error(f"{key} must be between {low} and {high}.", "INVALID_ARGS",
                                   hint="mesh_number_default", key=key, default=default)
    return number, None


def _format_for(path: str, asked) -> tuple[str, dict | None]:





    extension = os.path.splitext(path)[1].lower()
    from_path = _EXTENSIONS.get(extension)
    wanted = str(asked or "").strip().lower().lstrip(".")
    if wanted and wanted not in FORMATS:
        return "", tool_error(f"format must be one of {', '.join(FORMATS)}, not {wanted!r}.", "INVALID_ARGS",
                              hint="mesh_format_unknown", formats=", ".join(FORMATS))
    if from_path is None:
        return "", tool_error(
            f"path must end in .obj or .stl; {extension or 'no extension'} names no mesh format.",
            "INVALID_ARGS", hint="mesh_extension_unknown", extension=extension)
    if wanted and wanted != from_path:
        return "", tool_error(
            f"format is {wanted!r} but path ends in {extension}.", "INVALID_ARGS",
            hint="mesh_format_mismatch", wanted=wanted)
    return from_path, None


def _export_3d_model(args: dict) -> dict:


    path = str(args.get("path") or "").strip()
    if not path:
        return tool_error("path is required.", "INVALID_ARGS", hint="mesh_path_required")
    fmt, error = _format_for(path, args.get("format"))
    if error:
        return error
    path = security.expand_path(path)
    problem = security.validate_path(path, write=True)
    if problem:
        return tool_error(problem, "PERMISSION_DENIED", hint="mesh_path_not_writable")

    z_factor, error = _number(args, "z_factor", 1.0, 1e-9, 1e9)
    if error:
        return error

    grid = run_on_main_thread(_read_grid, args, timeout=180)
    if grid.get("error"):
        return grid["error"]
    values, nx, ny = grid["values"], grid["nx"], grid["ny"]
    if nx < MIN_GRID or ny < MIN_GRID:
        return tool_error(
            f"That extent samples to {nx} by {ny} cells, too few to build a surface.", "INVALID_ARGS",
            hint="mesh_too_few_cells", columns=nx, rows=ny, minimum=MIN_GRID)

    missing, filled = _fill_holes(values, nx, ny, grid["nodata"])
    if missing and filled < missing:
        return tool_error(
            f"Band {grid['band']} of {grid['layer_name']!r} has no elevation at all over that extent "
            f"({missing} of {nx * ny} cells are NoData).", "INVALID_ARGS", hint="mesh_no_elevation")

    z_min = float(np.min(values)) * z_factor
    z_max = float(np.max(values)) * z_factor
    span = z_max - z_min
    thickness, error = _number(args, "base_thickness", span * _BASE_FRACTION if span > 0 else 1.0,
                               1e-9, 1e12)
    if error:
        return error
    z_base = z_min - thickness
    dx, dy = grid["cell_x"], grid["cell_y"]

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    staging = staging_path(path)
    if not security.fits_path(staging, margin=8):
        return tool_error(
            f"The path is too long for this system to write beside: {path}", "INVALID_ARGS",
            hint="mesh_path_too_long")

    title = f"TerraLab AI Agent for QGIS: {grid['layer_name']} terrain"
    try:
        if fmt == "obj":
            comments = [
                title,
                f"source layer: {grid['layer_name']} band {grid['band']}",
                f"CRS: {grid['crs']}",
                f"vertex (0, 0) is {grid['extent'][0]:.6f} {grid['extent'][1]:.6f} in that CRS",
                f"grid: {nx} x {ny} vertices, {dx:.6g} x {dy:.6g} apart",
                f"z_factor: {z_factor:g}",
            ]
            with open(staging, "w", encoding="utf-8", newline="\n") as handle:
                vertices, faces = _write_obj(handle, values, nx, ny, dx, dy, z_factor, comments,
                                             8 if grid["geographic"] else 4)
            triangles = faces
        else:
            with open(staging, "wb") as handle:
                triangles = _write_stl(handle, values, nx, ny, dx, dy, z_factor, z_base, title)
            vertices, faces = nx * ny + 4, triangles
    except InterruptedError:
        discard_staged_write(staging)
        return tool_error("The export was stopped before the file was finished.", "CANCELLED",
                          hint="mesh_export_cancelled")
    except (OSError, MemoryError) as exc:
        discard_staged_write(staging)
        return tool_error(f"Could not write {path}: {exc}", "EXECUTION_FAILED",
                          hint="mesh_write_failed", path=path)

    size = os.path.getsize(staging) if os.path.isfile(staging) else 0
    publish_error = publish_staged_write(staging, path)
    if publish_error:
        discard_staged_write(staging)
        return tool_error(
            f"The model was written but could not be put in place at {path}: {publish_error}",
            "EXECUTION_FAILED", hint="mesh_publish_failed", path=path)

    unit = grid["units"] or ("degrees" if grid["geographic"] else "map units")
    origin_x, origin_y = grid["extent"][0], grid["extent"][1]
    out = {
        "exported": path,
        "format": "OBJ surface" if fmt == "obj" else "STL (binary) solid",
        "source_layer": grid["layer_name"], "source_layer_id": grid["layer_id"], "band": grid["band"],
        "crs": grid["crs"],
        "grid_columns": nx, "grid_rows": ny, "grid_cells": nx * ny,
        "vertices": vertices, "triangles": triangles,
        "cell_size": [round(dx, 6), round(dy, 6)],
        "cell_size_unit": unit,
        "model_size": [round((nx - 1) * dx, 6), round((ny - 1) * dy, 6)],

        "origin": {"x": round(origin_x, 6), "y": round(origin_y, 6), "crs": grid["crs"],
                   **coded_fact(hint="mesh_origin")},
        "z_factor": z_factor,
        "elevation_range": [round(z_min / z_factor, 4), round(z_max / z_factor, 4)],
        "z_range_in_model": [round(z_min, 4), round(z_max, 4)],
        "bytes": size,
    }
    if fmt == "stl":
        out["base_thickness"] = round(thickness, 6)
        out["base_z"] = round(z_base, 4)
        out["watertight"] = True
        out["solid_hint"] = "mesh_solid"
    else:
        out["surface_hint"] = "mesh_surface"

    native = grid["native_nx"] * grid["native_ny"]
    if nx * ny < native:
        out["reduced"] = True
        out["native_grid"] = [grid["native_nx"], grid["native_ny"]]
        out["reduction"] = {
            "native_columns": grid["native_nx"], "native_rows": grid["native_ny"], "native_cells": native,
            "max_cells": grid["max_cells"], "max_cells_ceiling": MAX_CELLS_CEILING,
            "columns": nx, "rows": ny, "cell_x": round(dx, 6), "cell_y": round(dy, 6), "unit": unit,
            **coded_fact(hint="mesh_reduced")}
    else:
        out["reduced"] = False

    out["nodata_cells"] = missing
    out["nodata_cells_filled"] = filled
    if missing:
        share = 100.0 * missing / float(nx * ny)
        out["nodata_note"] = (
            f"{missing} of the {nx * ny} sampled cells ({share:.1f}%) had no elevation. Each was "
            "filled with the mean of its known neighbours, spreading in from the valid data, so the "
            "surface has no spikes and the solid stays closed. Nothing was clipped away.")
        if share > 10.0:
            out["warning"] = (f"{share:.1f}% of this extent is NoData: that much of the model is "
                              "interpolated, not measured.")
    if grid["geographic"]:
        out["geographic"] = True
        out.update(coded_fact(hint="mesh_geographic_crs"))
    log_warning(f"export_3d_model: {os.path.basename(path)}, {nx}x{ny} cells, "
                f"{triangles} triangles, {size} bytes")
    return out


__all__ = ["DEFAULT_MAX_CELLS", "FORMATS", "MAX_CELLS_CEILING", "_export_3d_model",
           "solid_triangle_count"]
