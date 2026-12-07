# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import collections
import math
import struct

from qgis.core import QgsGeometry

from ..core import tuning
from ..core.tool_registry import tool_error





_MAX_RADIUS_KM = 80.0
_DEFAULT_RADIUS_KM = 15.0
_DEFAULT_SNAP_M = 300.0





_BYTES_PER_CELL = 180

_MEMORY_SHARE = 0.5

_D8 = ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))


def _hydro_rule(key: str, fallback: float) -> float:
    from ..core import tool_rules

    val = tool_rules.section("hydrology").get(key)
    return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else fallback


_MAX_STREAM_SEGMENTS = 20_000
_MAX_ORDER = 12
_CHAIN_MAX_MARGIN_KM = 50.0
_CHAIN_TIME_SHARE = 0.8
_CHECK_EVERY = 65536
_SINK_SHARE = 0.1
_EXIT_WHY = {
    "coast": "where the drainage meets the sea (a flat at 0 m)",
    "boundary": "where the drainage leaves the area across its boundary",
    "nodata": "where the drainage reaches the DEM's nodata (a lake or a void)",
    "edge": "where the drainage leaves the DEM at its edge",
}


def _exit_cells(inside, invalid, water, covered, down, accumulation, np) -> list:








    height, width = inside.shape
    flat_inside = inside.ravel()
    ends = down == np.arange(flat_inside.size)
    candidates = np.flatnonzero(flat_inside & (ends | ~flat_inside[down]))
    if candidates.size == 0:
        return []
    collected = accumulation.ravel()[candidates]
    exit_candidates = int(_hydro_rule("exit_candidates", 256))
    if candidates.size > exit_candidates:
        keep = np.argpartition(-collected, exit_candidates - 1)[:exit_candidates]
        candidates, collected = candidates[keep], collected[keep]
    near_water = _dilate(water, np)
    near_outside = _dilate(~covered, np)
    near_nodata = _dilate(invalid & ~water & covered, np)
    out = []
    for flat in candidates[np.argsort(-collected, kind="stable")].tolist():
        r, c = divmod(flat, width)
        if not ends[flat]:
            why = "boundary"
        elif near_water[r, c]:
            why = "coast"
        elif near_outside[r, c]:
            why = "edge"
        elif near_nodata[r, c]:
            why = "nodata"
        else:
            why = "edge"
        out.append((flat, why))
    return out


def _border_nodata(invalid, covered, geotransform, crs_wkt, gdal, ogr, osr, np):






    height, width = invalid.shape
    regions = np.zeros(invalid.shape, dtype="int32")
    holes = invalid & covered
    reach = np.zeros(invalid.shape, dtype=bool)
    reach[0, :] = reach[-1, :] = reach[:, 0] = reach[:, -1] = True
    if not covered.all():
        reach |= _dilate(~covered, np)
    if not (holes & reach).any():
        return regions
    driver = gdal.GetDriverByName("MEM")
    raster = driver.Create("", width, height, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(geotransform)
    raster.SetProjection(crs_wkt)
    band = raster.GetRasterBand(1)
    band.WriteArray(holes.astype("uint8"))
    band.SetNoDataValue(0)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs_wkt)
    memory = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("nodata")
    layer = memory.CreateLayer("nodata", srs=srs, geom_type=ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("region", ogr.OFTInteger))
    gdal.Polygonize(band, band, layer, 0, ["8CONNECTED=8"], callback=None)
    layer.ResetReading()
    feature, number = layer.GetNextFeature(), 0
    while feature is not None:
        number += 1
        feature.SetField(0, number)
        layer.SetFeature(feature)
        feature = layer.GetNextFeature()
    target = driver.Create("", width, height, 1, gdal.GDT_Int32)
    target.SetGeoTransform(geotransform)
    target.SetProjection(crs_wkt)
    gdal.RasterizeLayer(target, [1], layer, options=["ATTRIBUTE=region"])
    regions = np.where(holes, target.GetRasterBand(1).ReadAsArray(), 0).astype("int32")
    reached = np.unique(regions[reach & holes])
    return np.where(np.isin(regions, reached[reached > 0]), regions, 0).astype("int32")


def _sinks(regions, invalid, down, np):






    height, width = regions.shape
    padded = np.pad(regions, 1)
    beside = np.zeros_like(regions)
    for dr, dc in _D8:
        beside = np.maximum(beside, padded[1 + dr:1 + dr + height, 1 + dc:1 + dc + width])
    flat_beside = beside.ravel()
    rim = np.flatnonzero(((beside > 0) & ~invalid).ravel())
    if rim.size == 0:
        return np.zeros(regions.shape, dtype=bool)
    target = down[rim]
    away = (target != rim) & (flat_beside[target] == 0)
    ids = flat_beside[rim]
    size = int(regions.max()) + 1
    total = np.bincount(ids, minlength=size)
    inland = np.bincount(ids[away], minlength=size)
    share = tuning.threshold("hydrology_sink_share", _SINK_SHARE, 0.02, 0.3)
    sink = np.flatnonzero((total > 0) & (inland < share * total))
    return np.isin(regions, sink[sink > 0])


def _dilate(mask, np):

    height, width = mask.shape
    horiz = mask.copy()
    if width > 1:
        horiz[:, 1:] |= mask[:, :-1]
        horiz[:, :-1] |= mask[:, 1:]
    grown = horiz.copy()
    if height > 1:
        grown[1:, :] |= horiz[:-1, :]
        grown[:-1, :] |= horiz[1:, :]
    return grown


def _srs(osr, wkt: str | None = None, epsg: int | None = None):
    srs = osr.SpatialReference()
    if epsg is not None:
        srs.ImportFromEPSG(epsg)
    else:
        srs.ImportFromWkt(wkt)
    try:
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except AttributeError:  # pragma: no cover
        pass
    return srs


def _authid(srs) -> str:
    name, code = srs.GetAuthorityName(None), srs.GetAuthorityCode(None)
    return f"{name}:{code}" if name and code else ""


def _parse_bbox(value):

    try:
        xmin, ymin, xmax, ymax = (float(value[key]) for key in ("xmin", "ymin", "xmax", "ymax"))
    except (KeyError, TypeError, ValueError):
        return tool_error("bbox needs xmin, ymin, xmax and ymax in degrees.", "INVALID_ARGS",
                          hint="hydrology_bbox_form")
    if not (-180.0 <= xmin < xmax <= 180.0 and -90.0 <= ymin < ymax <= 90.0):
        return tool_error("bbox is empty or off the world: xmin under xmax and ymin under ymax, in degrees.",
                          "INVALID_ARGS")
    return xmin, ymin, xmax, ymax


def _box_geometry(ogr, xmin: float, ymin: float, xmax: float, ymax: float):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax), (xmin, ymin)):
        ring.AddPoint_2D(x, y)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def _envelope(geometries) -> tuple[float, float, float, float]:

    boxes = [geometry.GetEnvelope() for geometry in geometries]
    return (min(b[0] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), max(b[3] for b in boxes))


def _bbox_around(lon: float, lat: float, side_km: float) -> dict:

    half_m = max(0.5, side_km) * 500.0
    dlon = half_m / (111_320.0 * max(0.05, math.cos(math.radians(lat))))
    dlat = half_m / 110_540.0
    return {"xmin": round(max(-180.0, lon - dlon), 5), "ymin": round(max(-90.0, lat - dlat), 5),
            "xmax": round(min(180.0, lon + dlon), 5), "ymax": round(min(90.0, lat + dlat), 5)}


def _open_water(dem, invalid, cell_x_m, cell_y_m, gdal, np):

    zero = (dem == _hydro_rule("water_level", 0.0)) & ~invalid
    if not zero.any():
        return np.zeros(dem.shape, dtype=bool)
    height, width = dem.shape
    threshold = max(int(_hydro_rule("min_water_cells", 100)),
                    int(math.ceil(_hydro_rule("min_water_m2", 1_000_000.0) / (cell_x_m * cell_y_m))))
    driver = gdal.GetDriverByName("MEM")
    source = driver.Create("", width, height, 1, gdal.GDT_Byte)
    source.GetRasterBand(1).WriteArray(zero.astype("uint8"))
    target = driver.Create("", width, height, 1, gdal.GDT_Byte)
    gdal.SieveFilter(source.GetRasterBand(1), None, target.GetRasterBand(1), threshold, 8)
    dst = target.GetRasterBand(1).ReadAsArray()
    return dst.astype(bool) & zero


def _priority_flood(dem, invalid, np, heapq, checkpoint=None):







    height, width = dem.shape
    pheight, pwidth = height + 2, width + 2
    padded = np.pad(invalid, 1, constant_values=True)
    edge = np.zeros_like(invalid)
    edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
    for dr, dc in _D8:
        edge |= padded[1 + dr:1 + dr + height, 1 + dc:1 + dc + width]
    edge &= ~invalid

    filled_arr = np.zeros((pheight, pwidth), dtype="float64")
    filled_arr[1:-1, 1:-1] = dem
    filled_mv = memoryview(filled_arr.ravel())
    closed = bytearray(padded.ravel().astype("uint8").tobytes())
    er, ec = np.nonzero(edge)
    edge_idx = ((er + 1) * pwidth + (ec + 1)).tolist()
    heap = [(filled_mv[i], i) for i in edge_idx]
    for i in edge_idx:
        closed[i] = 1
    heapq.heapify(heap)

    pit = collections.deque()
    pit_append = pit.append
    pit_popleft = pit.popleft
    offsets = tuple(dr * pwidth + dc for dr, dc in _D8)
    nextafter = math.nextafter
    inf = math.inf
    heappop, heappush = heapq.heappop, heapq.heappush

    while heap or pit:
        for _ in range(_CHECK_EVERY):
            if pit and (not heap or pit[0][0] <= heap[0][0]):
                z, i = pit_popleft()
            elif heap:
                z, i = heappop(heap)
            else:
                break
            for d in offsets:
                j = i + d
                if closed[j]:
                    continue
                closed[j] = 1
                zn = filled_mv[j]
                if zn <= z:
                    zn = nextafter(z, inf)
                    filled_mv[j] = zn
                    pit_append((zn, j))
                else:
                    heappush(heap, (zn, j))
        if checkpoint is not None:
            checkpoint()
    return filled_arr[1:-1, 1:-1].copy()


def _d8_downstream(filled, invalid, cell_x_m, cell_y_m, np):




    height, width = filled.shape


    padded = np.full((height + 2, width + 2), np.inf, dtype="float64")
    inner = padded[1:-1, 1:-1]
    inner[...] = filled
    has_invalid = bool(invalid.any())
    if has_invalid:
        inner[invalid] = np.inf
    best_drop = np.zeros_like(filled)
    best_dir = np.full(filled.shape, -1, dtype="int8")
    drop = np.empty_like(filled)
    better = np.empty(filled.shape, dtype=bool)
    for index, (dr, dc) in enumerate(_D8):
        neighbour = padded[1 + dr:1 + dr + height, 1 + dc:1 + dc + width]
        inv_distance = 1.0 / math.hypot(dr * cell_y_m, dc * cell_x_m)
        np.subtract(filled, neighbour, out=drop)
        drop *= inv_distance
        np.greater(drop, best_drop, out=better)
        np.copyto(best_drop, drop, where=better)
        np.copyto(best_dir, index, where=better)





    undecided = (best_dir == -1) & ~invalid if has_invalid else (best_dir == -1)
    if undecided.any():
        ur, uc = np.nonzero(undecided)
        u_vals = filled[ur, uc]
        best_raw = np.zeros(ur.shape[0], dtype="float64")
        u_dir = np.full(ur.shape[0], -1, dtype="int8")
        pr, pc = ur + 1, uc + 1
        for index, (dr, dc) in enumerate(_D8):
            raw = u_vals - padded[pr + dr, pc + dc]
            u_better = raw > best_raw
            best_raw[u_better] = raw[u_better]
            u_dir[u_better] = index
        best_dir[ur, uc] = u_dir
    flat_offsets = np.array([dr * width + dc for dr, dc in _D8] + [0], dtype="int64")
    base = np.arange(height * width, dtype="int64")
    down = base + flat_offsets[best_dir.ravel()]
    if has_invalid:
        inv_flat = invalid.ravel()
        down[inv_flat] = base[inv_flat]
    return down


_ACCUMULATE_WAVEFRONT_MIN = 65_536


def _accumulate(filled, invalid, down, np, checkpoint=None):








    inv_flat = invalid.ravel()
    size = inv_flat.size
    base = np.arange(size, dtype="int64")
    flows = (down != base) & ~inv_flat
    indegree = np.bincount(down[flows], minlength=size).astype("int32", copy=False)
    active = np.flatnonzero((indegree == 0) & ~inv_flat)
    if active.size >= _ACCUMULATE_WAVEFRONT_MIN:
        acc_f64 = np.ones(size, dtype="float64")
        acc_f64[inv_flat] = 0.0
        steps = 0
        while active.size >= _ACCUMULATE_WAVEFRONT_MIN:
            targets = down[active]
            moving = targets != active
            if not moving.all():
                active = active[moving]
                targets = targets[moving]
            if active.size == 0:
                break
            acc_f64 += np.bincount(targets, weights=acc_f64[active], minlength=size)
            dec = np.bincount(targets, minlength=size)
            indegree -= dec
            active = np.flatnonzero((indegree == 0) & (dec > 0))
            steps += 1
            if checkpoint is not None and steps % 4 == 0:
                checkpoint()
        acc = acc_f64.astype("int64")
    else:
        acc = np.ones(size, dtype="int64")
        acc[inv_flat] = 0
    if active.size > 0:
        stack = active.tolist()
        pop = stack.pop
        append = stack.append
        down_mv = memoryview(np.ascontiguousarray(down, dtype="int64"))
        acc_mv = memoryview(acc)
        deg_mv = memoryview(indegree)
        processed = 0
        while stack:
            i = pop()
            j = down_mv[i]
            if j != i:
                acc_mv[j] += acc_mv[i]
                deg = deg_mv[j] - 1
                deg_mv[j] = deg
                if deg == 0:
                    append(j)
            processed += 1
            if checkpoint is not None and processed % _CHECK_EVERY == 0:
                checkpoint()
    return acc.reshape(filled.shape)


def _upstream_of(down, outlet, size, np, shape=None, expected_cells=None):







    if shape is not None and expected_cells is not None and expected_cells < size * 0.2:
        height, width = shape
        reached = np.zeros(size, dtype=bool)
        reached[outlet] = True
        front = np.array([outlet], dtype="int64")
        offs = np.array([-width - 1, -width, -width + 1, -1, 1, width - 1, width, width + 1], dtype="int64")
        dr = np.array([-1, -1, -1, 0, 0, 1, 1, 1], dtype="int64")
        dc = np.array([-1, 0, 1, -1, 1, -1, 0, 1], dtype="int64")
        while front.size > 0:
            fr = front // width
            fc = front - fr * width
            if int(fr.min()) > 0 and int(fr.max()) < height - 1 and int(fc.min()) > 0 and int(fc.max()) < width - 1:
                nidx = front[:, None] + offs[None, :]
                matches = down[nidx] == front[:, None]
            else:
                nr = fr[:, None] + dr[None, :]
                nc = fc[:, None] + dc[None, :]
                valid = (nr >= 0) & (nr < height) & (nc >= 0) & (nc < width)
                nidx = np.where(valid, nr * width + nc, 0)
                matches = valid & (down[nidx] == front[:, None])
            if not matches.any():
                break
            hit = nidx[matches]
            new_mask = ~reached[hit]
            if not new_mask.any():
                break
            front = hit[new_mask]
            reached[front] = True
        return reached

    if size >= 65_536:
        try:
            from scipy import sparse
            from scipy.sparse import csgraph

            idx_dtype = "int32" if size < 2_147_483_647 else "int64"
            base = np.arange(size, dtype=idx_dtype)
            mask = down != base
            edges = int(np.count_nonzero(mask))
            graph = sparse.csr_matrix(
                (np.ones(edges, dtype="int8"), (down[mask].astype(idx_dtype, copy=False), base[mask])),
                shape=(size, size),
            )
            order = csgraph.breadth_first_order(graph, int(outlet), directed=True, return_predecessors=False)
            reached = np.zeros(size, dtype=bool)
            reached[order] = True
            return reached
        except ImportError:
            pass
        except Exception as exc:  # noqa: BLE001
            from ..core.logger import log_warning

            log_warning(f"Upstream search without scipy: {type(exc).__name__}: {exc}")

    reached = np.zeros(size, dtype=bool)
    reached[outlet] = True
    jump = down.copy()
    jump[outlet] = outlet
    before = 1
    for _ in range(64):
        reached |= reached[jump]
        after = int(np.count_nonzero(reached))
        if after == before:
            break
        before = after
        jump = jump[jump]
    return reached


def _strahler_network(filled, down, streams, np):










    flat = streams.ravel()
    cells = np.flatnonzero(flat)
    count = int(cells.size)
    if count == 0:
        return cells, [], []
    targets = down[cells]
    flows_on = (targets != cells) & flat[targets]
    if count > 4096 and flat.size <= 32_000_000:
        pos = np.full(flat.size, -1, dtype="int32")
        pos[cells] = np.arange(count, dtype="int32")
        down_pos = np.where(flows_on, pos[targets], -1).astype("int32", copy=False)
        del pos
    else:
        down_pos = np.where(flows_on, np.searchsorted(cells, targets), -1).astype("int32", copy=False)
    indegree = np.bincount(down_pos[flows_on], minlength=count).astype("int32", copy=False)

    starts = np.flatnonzero(indegree != 1).tolist()
    n_seg = len(starts)
    next_mv = memoryview(down_pos)
    fed_mv = memoryview(indegree)
    seg_by_start: dict[int, int] = {}
    segments = []
    seg_conf = [-1] * n_seg
    seg_in = [0] * n_seg
    for si, start in enumerate(starts):
        seg_by_start[start] = si
        path = [start]
        append_p = path.append
        q = next_mv[start]
        while q >= 0 and fed_mv[q] == 1:
            append_p(q)
            q = next_mv[q]
        segments.append((path, q))
        seg_conf[si] = q
        seg_in[si] = fed_mv[start]

    top = [0] * n_seg
    ties = [0] * n_seg
    seg_order = [0] * n_seg
    stack = [si for si in range(n_seg) if seg_in[si] == 0]
    pop = stack.pop
    push = stack.append
    while stack:
        si = pop()
        highest = top[si]
        val = 1 if highest == 0 else (highest + 1 if ties[si] > 1 else highest)
        seg_order[si] = val
        q = seg_conf[si]
        if q >= 0:
            qi = seg_by_start[q]
            tq = top[qi]
            if val > tq:
                top[qi] = val
                ties[qi] = 1
            elif val == tq:
                ties[qi] += 1
            rem = seg_in[qi] - 1
            seg_in[qi] = rem
            if rem == 0:
                push(qi)

    order = [0] * count
    for si, (path, _q) in enumerate(segments):
        val = seg_order[si]
        for p in path:
            order[p] = val
    return cells, order, segments


def _segment_rows(cells, order, segments, accumulation, window_gt, width, cell_x_m, cell_y_m, cell_km2,
                  min_order, np, down=None) -> list:

    wx0, dx, wy0, dy = window_gt
    ox, oy = wx0 + 0.5 * dx, wy0 + 0.5 * dy
    acc = accumulation.ravel()
    all_pos: list[int] = []
    extend_pos = all_pos.extend
    append_pos = all_pos.append
    patch_at: list[int] = []
    patch_val: list[int] = []
    meta: list[tuple[int, int, int]] = []
    end_pos: list[int] = []
    append_meta = meta.append
    append_end = end_pos.append
    for path, confluence in segments:
        value = order[path[0]]
        if value < min_order:
            continue
        start = len(all_pos)
        if confluence >= 0:
            extend_pos(path)
            append_pos(confluence)
        elif len(path) >= 2:
            extend_pos(path)
        else:


            here = int(cells[path[0]])
            target = int(down[here]) if down is not None else -1
            if target < 0 or target == here:
                continue
            append_pos(path[0])
            patch_at.append(len(all_pos))
            patch_val.append(target)
            append_pos(0)
        append_meta((start, len(all_pos), int(value)))
        append_end(path[-1])
    if not meta:
        return []
    flat_all = cells[np.asarray(all_pos, dtype="int64")]
    if patch_at:
        flat_all[np.asarray(patch_at, dtype="int64")] = np.asarray(patch_val, dtype="int64")
    r_all, c_all = np.divmod(flat_all, width)
    xy = np.empty((flat_all.size, 2), dtype="<f8")
    xy[:, 0] = ox + c_all * dx
    xy[:, 1] = oy + r_all * dy
    raw_bytes = xy.tobytes()
    step_len = np.hypot(np.diff(r_all) * cell_y_m, np.diff(c_all) * cell_x_m)
    cum_len = np.empty(step_len.size + 1, dtype="float64")
    cum_len[0] = 0.0
    np.cumsum(step_len, out=cum_len[1:])
    cum_list = cum_len.tolist()
    end_cells = cells[np.asarray(end_pos, dtype="int64")]
    end_acc = (acc[end_cells].astype("float64") * cell_km2).tolist()
    pack = struct.pack
    return [
        (
            pack("<BII", 1, 2, stop - start) + raw_bytes[start * 16:stop * 16],
            value,
            round(cum_list[stop - 1] - cum_list[start], 1),
            round(up_km2, 4),
        )
        for (start, stop, value), up_km2 in zip(meta, end_acc)
    ]


def _longest_flow_path(filled, basin, down, outlet_flat, cell_x_m, cell_y_m, np):

    height, width = filled.shape
    cells = np.flatnonzero(basin.ravel())
    n_cells = int(cells.size)
    position = np.full(height * width, -1, dtype="int32")
    position[cells] = np.arange(n_cells, dtype="int32")
    targets = down[cells]
    down_pos = np.where(targets != cells, position[targets], -1).astype("int32", copy=False)

    if width >= 3:
        abs_diff = np.abs(targets - cells)
        diag_m = math.hypot(cell_x_m, cell_y_m)
        steps = np.where(
            abs_diff == 1,
            cell_x_m,
            np.where(abs_diff == width, cell_y_m, np.where(abs_diff == 0, 0.0, diag_m)),
        )
    else:
        steps = np.hypot((targets // width - cells // width) * cell_y_m, (targets % width - cells % width) * cell_x_m)
    valid_edge = down_pos >= 0
    indegree = np.bincount(down_pos[valid_edge], minlength=n_cells).astype("int32", copy=False)
    longest = np.zeros(n_cells, dtype="float64")
    active = np.flatnonzero(indegree == 0)
    while active.size >= 16_384:
        t = down_pos[active]
        moving = t >= 0
        if not moving.all():
            active = active[moving]
            t = t[moving]
        if active.size == 0:
            break
        np.maximum.at(longest, t, longest[active] + steps[active])
        dec = np.bincount(t, minlength=n_cells)
        indegree -= dec
        active = np.flatnonzero((indegree == 0) & (dec > 0))
    if active.size > 0:
        stack = active.tolist()
        pop = stack.pop
        append = stack.append
        next_mv = memoryview(down_pos)
        step_mv = memoryview(steps)
        long_mv = memoryview(longest)
        deg_mv = memoryview(indegree)
        while stack:
            p = pop()
            q = next_mv[p]
            if q >= 0:
                cand = long_mv[p] + step_mv[p]
                if cand > long_mv[q]:
                    long_mv[q] = cand
                rem = deg_mv[q] - 1
                deg_mv[q] = rem
                if rem == 0:
                    append(q)
    chain, here = [outlet_flat], outlet_flat
    pos_mv = memoryview(position)
    down_mv = memoryview(np.ascontiguousarray(down, dtype="int64"))
    long_mv = memoryview(longest)
    step_mv = memoryview(steps)
    while True:
        r, c = divmod(here, width)
        best, best_length = -1, -1.0
        for dr, dc in _D8:
            nr, nc = r + dr, c + dc
            if 0 <= nr < height and 0 <= nc < width:
                j = nr * width + nc
                pj = pos_mv[j]
                if pj >= 0 and down_mv[j] == here:
                    cand = long_mv[pj] + step_mv[pj]
                    if cand > best_length:
                        best, best_length = j, cand
        if best < 0:
            break
        chain.append(best)
        here = best
    chain.reverse()
    return chain, float(long_mv[pos_mv[outlet_flat]])


def _rasterise(wkbs, geotransform, width, height, crs_wkt, gdal, ogr, osr):

    raster = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(geotransform)
    raster.SetProjection(crs_wkt)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs_wkt)
    memory = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("mask")
    layer = memory.CreateLayer("mask", srs=srs, geom_type=ogr.wkbUnknown)
    layer_defn = layer.GetLayerDefn()
    for wkb in wkbs:
        feature = ogr.Feature(layer_defn)
        feature.SetGeometry(ogr.CreateGeometryFromWkb(wkb))
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    return raster.GetRasterBand(1).ReadAsArray().astype(bool)


def _polygonise(mask, geotransform, crs_wkt, gdal, ogr, osr):

    height, width = mask.shape
    driver = gdal.GetDriverByName("MEM")
    raster = driver.Create("", width, height, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(geotransform)
    raster.SetProjection(crs_wkt)
    band = raster.GetRasterBand(1)
    band.WriteArray(mask.astype("uint8"))
    band.SetNoDataValue(0)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs_wkt)
    memory = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("watershed")
    layer = memory.CreateLayer("watershed", srs=srs, geom_type=ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
    gdal.Polygonize(band, band, layer, 0, [], callback=None)
    parts = []
    for feature in layer:
        geometry = feature.GetGeometryRef()
        if geometry is not None:
            geom = QgsGeometry()
            geom.fromWkb(geometry.ExportToWkb())
            parts.append(geom)
    if not parts:
        return None
    merged = QgsGeometry.unaryUnion(parts) if len(parts) > 1 else parts[0]
    if not merged.isGeosValid():
        merged = merged.makeValid()
    return bytes(merged.asWkb())




__all__ = [
    "_BYTES_PER_CELL",
    "_CHAIN_MAX_MARGIN_KM",
    "_CHAIN_TIME_SHARE",
    "_DEFAULT_RADIUS_KM",
    "_DEFAULT_SNAP_M",
    "_EXIT_WHY",
    "_MAX_ORDER",
    "_MAX_RADIUS_KM",
    "_MAX_STREAM_SEGMENTS",
    "_MEMORY_SHARE",
    "_hydro_rule",
    "_accumulate",
    "_authid",
    "_bbox_around",
    "_border_nodata",
    "_box_geometry",
    "_d8_downstream",
    "_dilate",
    "_envelope",
    "_exit_cells",
    "_longest_flow_path",
    "_open_water",
    "_parse_bbox",
    "_polygonise",
    "_priority_flood",
    "_rasterise",
    "_segment_rows",
    "_sinks",
    "_srs",
    "_strahler_network",
    "_upstream_of",
]
