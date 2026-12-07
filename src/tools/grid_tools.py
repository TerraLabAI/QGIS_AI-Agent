# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later























from __future__ import annotations

import importlib
import importlib.util
import itertools
import math

from ..core.background import breathe, run_on_main_thread
from ..core.context_layers import canvas_bbox_4326, view_bbox_4326
from ..core.layer_order import extent_known
from ..core.logger import log
from ..core.numbers import as_int
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from ._layers import resolve_layer
from .deps_tools import OPTIONAL_DEPENDENCIES

SYSTEMS = ("geohash", "olc", "h3", "s2")


GEOHASH_MIN_PRECISION = 1
GEOHASH_MAX_PRECISION = 12
OLC_CODE_LENGTHS = (2, 4, 6, 8, 10, 11, 12, 13, 14, 15)
H3_MAX_RESOLUTION = 15
S2_MAX_LEVEL = 30



DEFAULT_MAX_CELLS = 10000
HARD_MAX_CELLS = 200000


AUTO_TARGET_CELLS = 10000


EARTH_AREA_KM2 = 510065621.724

_KM_PER_DEG_LAT = 110.574
_KM_PER_DEG_LON_EQ = 111.32

OPTIONAL_DEPENDENCIES.setdefault("h3", {
    "package": "h3",
    "import_name": "h3",
    "unlocks": "H3 hexagonal grids in create_grid_layer",
    "post_install": "After a plugin reload (QGIS plugin manager), system:'h3' works in the grid tools.",
})
OPTIONAL_DEPENDENCIES.setdefault("s2", {
    "package": "s2sphere",
    "import_name": "s2sphere",
    "unlocks": "S2 quadrilateral grids in create_grid_layer",
    "post_install": "After a plugin reload (QGIS plugin manager), system:'s2' works in the grid tools.",
})










GEOHASH_ALPHABET = "0123456789bcdefghjkmnpqrstuvwxyz"  # pragma: allowlist secret
_GEOHASH_CHAR_BITS = 5
_GEOHASH_2CHAR = tuple(a + b for a in GEOHASH_ALPHABET for b in GEOHASH_ALPHABET)
_SPREAD8 = tuple(
    sum(((value >> bit) & 1) << (2 * bit) for bit in range(8))
    for value in range(256)
)


def _spread32(value: int) -> int:

    return (
        _SPREAD8[value & 0xFF]
        | (_SPREAD8[(value >> 8) & 0xFF] << 16)
        | (_SPREAD8[(value >> 16) & 0xFF] << 32)
        | (_SPREAD8[(value >> 24) & 0xFF] << 48)
    )


def _geohash_from_packed(packed: int, precision: int) -> str:

    total = _GEOHASH_CHAR_BITS * precision
    pair_count = precision // 2
    parts = [_GEOHASH_2CHAR[(packed >> (total - 10 * (i + 1))) & 1023] for i in range(pair_count)]
    if precision & 1:
        parts.append(GEOHASH_ALPHABET[packed & 31])
    return "".join(parts)


def geohash_encode(latitude: float, longitude: float, precision: int = 9) -> str:

    if precision < 1:
        raise ValueError("geohash precision must be at least 1")
    lon_lo, lon_hi = -180.0, 180.0
    lat_lo, lat_hi = -90.0, 90.0
    packed = 0
    total = _GEOHASH_CHAR_BITS * precision
    for position in range(total):
        if position & 1:
            mid = (lat_lo + lat_hi) * 0.5
            if latitude > mid:
                lat_lo = mid
                packed = (packed << 1) | 1
            else:
                lat_hi = mid
                packed <<= 1
        else:
            mid = (lon_lo + lon_hi) * 0.5
            if longitude > mid:
                lon_lo = mid
                packed = (packed << 1) | 1
            else:
                lon_hi = mid
                packed <<= 1
    return _geohash_from_packed(packed, precision)


def geohash_divisions(precision: int) -> tuple:

    total_bits = 5 * precision
    lat_bits = total_bits // 2
    lon_bits = total_bits - lat_bits
    return 2 ** lat_bits, 2 ** lon_bits
















OLC_ALPHABET = "23456789CFGHJMPQRVWX"
OLC_SEPARATOR = "+"
OLC_SEPARATOR_POSITION = 8
OLC_PADDING = "0"
_OLC_BASE = 20
_OLC_PAIR_LENGTH = 10
_OLC_MAX_DIGITS = 15
_OLC_GRID_ROWS = 5
_OLC_GRID_COLUMNS = 4
_OLC_PAIRS = _OLC_PAIR_LENGTH // 2
_OLC_GRID_DIGITS = _OLC_MAX_DIGITS - _OLC_PAIR_LENGTH


_OLC_PAIR_STEPS = _OLC_BASE ** 3
_OLC_LAT_STEPS = _OLC_PAIR_STEPS * _OLC_GRID_ROWS ** _OLC_GRID_DIGITS
_OLC_LON_STEPS = _OLC_PAIR_STEPS * _OLC_GRID_COLUMNS ** _OLC_GRID_DIGITS



_OLC_PAIR_WEIGHTS = tuple(_OLC_BASE ** (_OLC_PAIRS - 1 - pair) for pair in range(_OLC_PAIRS))
_OLC_GRID_WEIGHTS = tuple(
    (_OLC_GRID_ROWS ** (_OLC_GRID_DIGITS - 1 - digit), _OLC_GRID_COLUMNS ** (_OLC_GRID_DIGITS - 1 - digit))
    for digit in range(_OLC_GRID_DIGITS)
)


def _normalize_longitude(longitude: float) -> float:
    while longitude < -180:
        longitude += 360
    while longitude >= 180:
        longitude -= 360
    return longitude


def _olc_digits(lat_steps: int, lon_steps: int, code_length: int = _OLC_MAX_DIGITS) -> str:

    lat_pairs, lat_grid = divmod(lat_steps, _OLC_GRID_ROWS ** _OLC_GRID_DIGITS)
    lon_pairs, lon_grid = divmod(lon_steps, _OLC_GRID_COLUMNS ** _OLC_GRID_DIGITS)
    pair_count = min(code_length, _OLC_PAIR_LENGTH) // 2
    digits = []
    for weight in _OLC_PAIR_WEIGHTS[:pair_count]:
        digits.append(OLC_ALPHABET[(lat_pairs // weight) % _OLC_BASE])
        digits.append(OLC_ALPHABET[(lon_pairs // weight) % _OLC_BASE])
    extra = code_length - _OLC_PAIR_LENGTH
    if extra > 0:
        for row_weight, column_weight in _OLC_GRID_WEIGHTS[:extra]:
            row = (lat_grid // row_weight) % _OLC_GRID_ROWS
            column = (lon_grid // column_weight) % _OLC_GRID_COLUMNS
            digits.append(OLC_ALPHABET[row * _OLC_GRID_COLUMNS + column])
    return "".join(digits)


def olc_encode(latitude: float, longitude: float, code_length: int = 10) -> str:

    if code_length < 2 or (code_length < _OLC_PAIR_LENGTH and code_length % 2 == 1):
        raise ValueError(f"invalid Open Location Code length: {code_length}")
    code_length = min(code_length, _OLC_MAX_DIGITS)
    latitude = min(90.0, max(-90.0, latitude))
    longitude = _normalize_longitude(longitude)


    if latitude == 90:
        latitude -= olc_cell_size(code_length)[0]



    lat_steps = int(round((latitude + 90) * _OLC_LAT_STEPS, 6))
    lon_steps = int(round((longitude + 180) * _OLC_LON_STEPS, 6))
    body = _olc_digits(lat_steps, lon_steps, code_length)

    if code_length < OLC_SEPARATOR_POSITION:
        return body + OLC_PADDING * (OLC_SEPARATOR_POSITION - code_length) + OLC_SEPARATOR
    return body[:OLC_SEPARATOR_POSITION] + OLC_SEPARATOR + body[OLC_SEPARATOR_POSITION:]


def olc_cell_size(code_length: int) -> tuple:

    lat_cells, lon_cells = olc_divisions(code_length)
    return 180.0 / lat_cells, 360.0 / lon_cells


def olc_divisions(code_length: int) -> tuple:





    pairs = min(code_length, _OLC_PAIR_LENGTH) // 2
    lat_cells = 9 * _OLC_BASE ** (pairs - 1)
    lon_cells = 18 * _OLC_BASE ** (pairs - 1)
    if code_length > _OLC_PAIR_LENGTH:
        extra = code_length - _OLC_PAIR_LENGTH
        lat_cells *= _OLC_GRID_ROWS ** extra
        lon_cells *= _OLC_GRID_COLUMNS ** extra
    return lat_cells, lon_cells


def _optional_module(feature: str):

    spec = OPTIONAL_DEPENDENCIES.get(feature) or {}
    import_name = spec.get("import_name", feature)
    try:
        if importlib.util.find_spec(import_name) is None:
            return None
        return importlib.import_module(import_name)
    except Exception:  # noqa: BLE001
        return None


def _missing_dependency_error(feature: str) -> dict:
    spec = OPTIONAL_DEPENDENCIES.get(feature) or {}
    package = spec.get("package", feature)
    return tool_error(
        f"The '{package}' package is not installed, so {feature.upper()} grids are unavailable.",
        code="INVALID_ARGS", hint="grid_package_missing", feature=feature,
    )


class _H3VersionError(RuntimeError):


    def __init__(self, names: tuple):
        super().__init__(f"This h3 version exposes none of {', '.join(names)}.")
        self.names = names


def _h3_call(module, names: tuple, *args, **kwargs):

    for name in names:
        function = getattr(module, name, None)
        if function is not None:
            return function(*args, **kwargs)
    raise _H3VersionError(names)


def _validate_resolution(system: str, resolution) -> tuple:

    value = as_int(resolution)
    if value is None:
        return None, tool_error(f"resolution must be a whole number, got {resolution!r}", code="BAD_RESOLUTION")
    if system == "geohash":
        if not GEOHASH_MIN_PRECISION <= value <= GEOHASH_MAX_PRECISION:
            return None, tool_error(
                f"geohash precision must be {GEOHASH_MIN_PRECISION} to {GEOHASH_MAX_PRECISION}, got {value}",
                code="BAD_RESOLUTION",
            )
    elif system == "olc":
        if value not in OLC_CODE_LENGTHS:
            return None, tool_error(
                f"Open Location Code length must be one of {list(OLC_CODE_LENGTHS)}, got {value}",
                code="BAD_RESOLUTION",
            )
    elif system == "h3":
        if not 0 <= value <= H3_MAX_RESOLUTION:
            return None, tool_error(f"h3 resolution must be 0 to {H3_MAX_RESOLUTION}, got {value}",
                                    code="BAD_RESOLUTION")
    elif system == "s2":
        if not 0 <= value <= S2_MAX_LEVEL:
            return None, tool_error(f"s2 level must be 0 to {S2_MAX_LEVEL}, got {value}", code="BAD_RESOLUTION")
    return value, None


def _resolutions(system: str) -> tuple:
    if system == "geohash":
        return tuple(range(GEOHASH_MIN_PRECISION, GEOHASH_MAX_PRECISION + 1))
    if system == "olc":
        return OLC_CODE_LENGTHS
    if system == "h3":
        return tuple(range(H3_MAX_RESOLUTION + 1))
    return tuple(range(S2_MAX_LEVEL + 1))


def bbox_area_km2(bbox: tuple) -> float:






    west, south, east, north = bbox
    height_km = abs(north - south) * _KM_PER_DEG_LAT
    width_deg = east - west if east >= west else east - west + 360
    shrink = math.cos(math.radians((south + north) / 2))


    return height_km * width_deg * _KM_PER_DEG_LON_EQ * shrink


def _average_cell_area_km2(system: str, resolution: int, module=None) -> float:

    if system == "geohash":
        lat_cells, lon_cells = geohash_divisions(resolution)
        return EARTH_AREA_KM2 / (lat_cells * lon_cells)
    if system == "olc":
        lat_cells, lon_cells = olc_divisions(resolution)
        return EARTH_AREA_KM2 / (lat_cells * lon_cells)
    if system == "s2":
        return EARTH_AREA_KM2 / (6 * 4 ** resolution)
    return _h3_call(module, ("average_hexagon_area", "hex_area"), resolution, "km^2")


def _suggest_resolution(system: str, area_km2: float, target: int, module=None) -> int:

    candidates = _resolutions(system)
    for resolution in reversed(candidates):
        cell_area = _average_cell_area_km2(system, resolution, module)
        if cell_area > 0 and area_km2 / cell_area <= target:
            return resolution
    return candidates[0]


def _rect_wkt(south: float, west: float, north: float, east: float) -> str:
    return (
        f"POLYGON(({west:.10f} {south:.10f}, {east:.10f} {south:.10f}, "
        f"{east:.10f} {north:.10f}, {west:.10f} {north:.10f}, {west:.10f} {south:.10f}))"
    )


def _ring_wkt(points: list) -> str:

    ring = list(points)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    coordinates = ", ".join(f"{lon:.10f} {lat:.10f}" for lon, lat in ring)
    return f"POLYGON(({coordinates}))"


def _estimate_cells(system: str, bbox: tuple, resolution: int, module=None) -> float:

    west, south, east, north = bbox
    if system in ("geohash", "olc"):
        lat_cells, lon_cells = (
            geohash_divisions(resolution) if system == "geohash" else olc_divisions(resolution)
        )
        rows = math.ceil((north + 90) * lat_cells / 180.0) - math.floor((south + 90) * lat_cells / 180.0)
        columns = math.ceil((east + 180) * lon_cells / 360.0) - math.floor((west + 180) * lon_cells / 360.0)
        return max(1, rows) * max(1, columns)
    cell_area = _average_cell_area_km2(system, resolution, module)
    if cell_area <= 0:
        return float("inf")
    return bbox_area_km2(bbox) / cell_area


class _RectGrid:







    __slots__ = ("cell_ids", "souths", "norths", "wests", "easts", "center_lats", "center_lons")

    def __init__(
        self,
        cell_ids: list[str],
        souths: list[float],
        norths: list[float],
        wests: list[float],
        easts: list[float],
        center_lats: list[float],
        center_lons: list[float],
    ) -> None:
        self.cell_ids = cell_ids
        self.souths = souths
        self.norths = norths
        self.wests = wests
        self.easts = easts
        self.center_lats = center_lats
        self.center_lons = center_lons

    def __len__(self) -> int:
        return len(self.cell_ids)


def _geohash_grid_ids(
    first_row: int,
    last_row: int,
    first_column: int,
    last_column: int,
    precision: int,
    cancel,
) -> list[str] | None:

    odd = precision & 1
    total = _GEOHASH_CHAR_BITS * precision
    pair_shifts = tuple(range(total - 10, -1, -10))
    t2 = _GEOHASH_2CHAR
    t1 = GEOHASH_ALPHABET
    if odd:
        col_spread = [_spread32(col) for col in range(first_column, last_column + 1)]
        row_shift = 1
    else:
        col_spread = [_spread32(col) << 1 for col in range(first_column, last_column + 1)]
        row_shift = 0

    cell_ids: list[str] = []
    extend = cell_ids.extend
    n_pairs = len(pair_shifts)

    for step, row in enumerate(range(first_row, last_row + 1), 1):
        if cancel is not None and cancel():
            return None
        if step % 64 == 0:
            breathe(step)
        rb = _spread32(row) << row_shift
        if n_pairs == 3 and not odd:
            extend(
                t2[(rb | cb) >> 20] + t2[((rb | cb) >> 10) & 1023] + t2[(rb | cb) & 1023]
                for cb in col_spread
            )
        elif n_pairs == 2 and odd:
            extend(
                t2[(rb | cb) >> 15] + t2[((rb | cb) >> 5) & 1023] + t1[(rb | cb) & 31]
                for cb in col_spread
            )
        elif n_pairs == 3 and odd:
            extend(
                t2[(rb | cb) >> 25] + t2[((rb | cb) >> 15) & 1023] + t2[((rb | cb) >> 5) & 1023] + t1[(rb | cb) & 31]
                for cb in col_spread
            )
        elif n_pairs == 4 and not odd:
            extend(
                t2[(rb | cb) >> 30] + t2[((rb | cb) >> 20) & 1023] + t2[((rb | cb) >> 10) & 1023] + t2[(rb | cb) & 1023]
                for cb in col_spread
            )
        elif odd:
            extend(
                "".join(t2[((rb | cb) >> sh) & 1023] for sh in pair_shifts) + t1[(rb | cb) & 31]
                for cb in col_spread
            )
        else:
            extend(
                "".join(t2[((rb | cb) >> sh) & 1023] for sh in pair_shifts)
                for cb in col_spread
            )
    return cell_ids


def _olc_grid_ids(
    first_row: int,
    last_row: int,
    first_column: int,
    last_column: int,
    code_length: int,
    cancel,
) -> list[str] | None:

    pairs = min(code_length, _OLC_PAIR_LENGTH) // 2
    extra = max(0, code_length - _OLC_PAIR_LENGTH)
    alpha = OLC_ALPHABET
    pair_weights = tuple(_OLC_BASE ** (pairs - 1 - idx) for idx in range(pairs))
    row_grid_div = _OLC_GRID_ROWS ** extra
    col_grid_div = _OLC_GRID_COLUMNS ** extra
    row_grid_weights = tuple(_OLC_GRID_ROWS ** (extra - 1 - idx) for idx in range(extra))
    col_grid_weights = tuple(_OLC_GRID_COLUMNS ** (extra - 1 - idx) for idx in range(extra))

    col_pair_chars = []
    col_grid_digits = []
    for col in range(first_column, last_column + 1):
        cp, cg = divmod(col, col_grid_div) if extra else (col, 0)
        col_pair_chars.append(tuple(alpha[(cp // w) % _OLC_BASE] for w in pair_weights))
        if extra:
            col_grid_digits.append(tuple((cg // w) % _OLC_GRID_COLUMNS for w in col_grid_weights))

    padding = (
        OLC_PADDING * (OLC_SEPARATOR_POSITION - code_length) + OLC_SEPARATOR
        if code_length < OLC_SEPARATOR_POSITION
        else ""
    )
    cell_ids: list[str] = []
    extend = cell_ids.extend

    for step, row in enumerate(range(first_row, last_row + 1), 1):
        if cancel is not None and cancel():
            return None
        if step % 64 == 0:
            breathe(step)
        rp, rg = divmod(row, row_grid_div) if extra else (row, 0)
        rc = tuple(alpha[(rp // w) % _OLC_BASE] for w in pair_weights)
        if extra == 0:
            if pairs == 4:
                r0, r1, r2, r3 = rc
                extend(f"{r0}{c0}{r1}{c1}{r2}{c2}{r3}{c3}+" for c0, c1, c2, c3 in col_pair_chars)
            elif pairs == 5:
                r0, r1, r2, r3, r4 = rc
                extend(f"{r0}{c0}{r1}{c1}{r2}{c2}{r3}{c3}+{r4}{c4}" for c0, c1, c2, c3, c4 in col_pair_chars)
            elif pairs == 3:
                r0, r1, r2 = rc
                extend(f"{r0}{c0}{r1}{c1}{r2}{c2}{padding}" for c0, c1, c2 in col_pair_chars)
            elif pairs == 2:
                r0, r1 = rc
                extend(f"{r0}{c0}{r1}{c1}{padding}" for c0, c1 in col_pair_chars)
            else:
                r0 = rc[0]
                extend(f"{r0}{c0}{padding}" for (c0,) in col_pair_chars)
        else:
            r0, r1, r2, r3, r4 = rc
            r_offs = tuple(((rg // w) % _OLC_GRID_ROWS) * _OLC_GRID_COLUMNS for w in row_grid_weights)
            if extra == 1:
                ro0 = r_offs[0]
                extend(
                    f"{r0}{c0}{r1}{c1}{r2}{c2}{r3}{c3}+{r4}{c4}{alpha[ro0 + g0]}"
                    for (c0, c1, c2, c3, c4), (g0,) in zip(col_pair_chars, col_grid_digits)
                )
            else:
                extend(
                    f"{r0}{c0}{r1}{c1}{r2}{c2}{r3}{c3}+{r4}{c4}"
                    + "".join(alpha[ro + gd] for ro, gd in zip(r_offs, cg))
                    for (c0, c1, c2, c3, c4), cg in zip(col_pair_chars, col_grid_digits)
                )
    return cell_ids


def _rect_cells(system: str, bbox: tuple, resolution: int, limit: int) -> tuple:






    west, south, east, north = bbox
    lat_cells, lon_cells = (
        geohash_divisions(resolution) if system == "geohash" else olc_divisions(resolution)
    )
    lat_step = 180.0 / lat_cells
    lon_step = 360.0 / lon_cells

    first_row = max(0, math.floor((south + 90) / lat_step))
    last_row = min(lat_cells - 1, math.ceil((north + 90) / lat_step) - 1)
    first_column = max(0, math.floor((west + 180) / lon_step))
    last_column = min(lon_cells - 1, math.ceil((east + 180) / lon_step) - 1)
    if last_row < first_row or last_column < first_column:
        return [], None

    total = (last_row - first_row + 1) * (last_column - first_column + 1)
    if total > limit:
        return None, _too_many_cells(system, resolution, total, limit)

    cancel = _cancel_check()
    if system == "geohash":
        cell_ids = _geohash_grid_ids(first_row, last_row, first_column, last_column, resolution, cancel)
    else:
        cell_ids = _olc_grid_ids(first_row, last_row, first_column, last_column, resolution, cancel)
    if cell_ids is None:
        return None, tool_error("The run was stopped while the grid was being built.", code="CANCELLED")

    souths = [round(-90.0 + row * lat_step, 10) for row in range(first_row, last_row + 1)]
    norths = [round(-90.0 + (row + 1) * lat_step, 10) for row in range(first_row, last_row + 1)]
    center_lats = [
        round((-90.0 + row * lat_step + (-90.0 + (row + 1) * lat_step)) * 0.5, 10)
        for row in range(first_row, last_row + 1)
    ]
    wests = [round(-180.0 + col * lon_step, 10) for col in range(first_column, last_column + 1)]
    easts = [round(-180.0 + (col + 1) * lon_step, 10) for col in range(first_column, last_column + 1)]
    center_lons = [
        round((-180.0 + col * lon_step + (-180.0 + (col + 1) * lon_step)) * 0.5, 10)
        for col in range(first_column, last_column + 1)
    ]
    return _RectGrid(cell_ids, souths, norths, wests, easts, center_lats, center_lons), None


def _cancel_check():

    try:
        from ..core import net

        return net.current_cancel_check()
    except Exception:  # noqa: BLE001
        return None


def _too_many_cells(system: str, resolution: int, count, limit: int) -> dict:
    readable = int(count) if count != float("inf") else "more than can be counted"
    return tool_error(
        f"{system} resolution {resolution} needs about {readable} cells over this extent, "
        f"above the {limit} limit.",
        code="INVALID_ARGS", hint="grid_too_many_cells", hard_cap=HARD_MAX_CELLS,
    )


def _h3_cells(module, bbox: tuple, resolution: int, limit: int) -> tuple:
    west, south, east, north = bbox
    ring = [(south, west), (south, east), (north, east), (north, west)]
    ids = None
    shape_class = getattr(module, "LatLngPoly", None)
    if shape_class is not None:
        shape = shape_class(ring)
        for name in ("h3shape_to_cells", "polygon_to_cells"):
            function = getattr(module, name, None)
            if function is not None:



                ids = list(itertools.islice(function(shape, resolution), limit + 1))
                if len(ids) > limit:
                    return None, _too_many_cells("h3", resolution, float("inf"), limit)
                break
    if ids is None:
        polyfill = getattr(module, "polyfill", None)
        if polyfill is None:
            raise _H3VersionError(("LatLngPoly", "polyfill"))
        geojson = {"type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in ring] + [[west, south]]]}
        ids = list(itertools.islice(polyfill(geojson, resolution, geo_json_conformant=True), limit + 1))
        if len(ids) > limit:
            return None, _too_many_cells("h3", resolution, float("inf"), limit)

    to_boundary = (
        getattr(module, "cell_to_boundary", None)
        or getattr(module, "h3_to_geo_boundary", None)
    )
    if to_boundary is None:
        raise _H3VersionError(("cell_to_boundary", "h3_to_geo_boundary"))
    to_latlng = (
        getattr(module, "cell_to_latlng", None)
        or getattr(module, "h3_to_geo", None)
    )
    if to_latlng is None:
        raise _H3VersionError(("cell_to_latlng", "h3_to_geo"))

    cancel = _cancel_check()
    cells = []
    for index, cell_id in enumerate(ids, 1):
        if index % 512 == 0:
            if cancel is not None and cancel():
                return None, tool_error("The run was stopped while the grid was being built.", code="CANCELLED")
            breathe(index)
        boundary = to_boundary(cell_id)
        centre = to_latlng(cell_id)
        ring = [(round(float(lon), 10), round(float(lat), 10)) for lat, lon in boundary]
        if ring and ring[0] != ring[-1]:
            ring.append(ring[0])
        cells.append({
            "cell_id": str(cell_id),
            "ring": ring,
            "center_lat": float(centre[0]),
            "center_lon": float(centre[1]),
        })
    return cells, None


def _s2_cells(module, bbox: tuple, resolution: int, limit: int) -> tuple:
    west, south, east, north = bbox
    coverer = module.RegionCoverer()
    coverer.min_level = resolution
    coverer.max_level = resolution
    coverer.max_cells = min(limit, HARD_MAX_CELLS)
    rect = module.LatLngRect(
        module.LatLng.from_degrees(max(-89.999999, south), west),
        module.LatLng.from_degrees(min(89.999999, north), east),
    )
    ids = list(coverer.get_covering(rect))
    if len(ids) > limit:
        return None, _too_many_cells("s2", resolution, len(ids), limit)

    cancel = _cancel_check()
    cells = []
    for index, cell_id in enumerate(ids, 1):
        if index % 512 == 0:
            if cancel is not None and cancel():
                return None, tool_error("The run was stopped while the grid was being built.", code="CANCELLED")
            breathe(index)
        cells.append(_s2_cell_record(module, cell_id))
    return cells, None


def _s2_cell_record(module, cell_id) -> dict:
    cell = module.Cell(cell_id)
    ring = []
    for vertex in range(4):
        point = module.LatLng.from_point(cell.get_vertex(vertex))
        ring.append((round(point.lng().degrees, 10), round(point.lat().degrees, 10)))
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    centre = module.LatLng.from_point(cell.get_center())
    return {
        "cell_id": cell_id.to_token(),
        "ring": ring,
        "center_lat": centre.lat().degrees,
        "center_lon": centre.lng().degrees,
    }


def _read_bbox(value) -> tuple:

    if isinstance(value, (list, tuple)):
        if len(value) != 4:
            return None, tool_error("bbox as a list must be [west, south, east, north]", code="INVALID_ARGS")
        west, south, east, north = (float(item) for item in value)
    elif isinstance(value, dict):
        west = value.get("west", value.get("xmin"))
        south = value.get("south", value.get("ymin"))
        east = value.get("east", value.get("xmax"))
        north = value.get("north", value.get("ymax"))
        if None in (west, south, east, north):
            return None, tool_error(
                "bbox must give {west, south, east, north} or {xmin, ymin, xmax, ymax}", code="INVALID_ARGS",
            )
        west, south, east, north = float(west), float(south), float(east), float(north)
    else:
        return None, tool_error("bbox must be a list or an object", code="INVALID_ARGS")

    for label, number in (("west", west), ("south", south), ("east", east), ("north", north)):
        if not math.isfinite(number):
            return None, tool_error(f"bbox {label} is not a finite number", code="INVALID_ARGS")
    if south > north:
        south, north = north, south
    if west > east:



        if _crosses_dateline(west, east):
            return None, tool_error(
                f"This bbox crosses the antimeridian (west {west} is east of east {east}), and this tool "
                f"builds one rectangle, not two.",
                code="INVALID_ARGS", hint="grid_antimeridian",
            )
        west, east = east, west
    south = max(-90.0, south)
    north = min(90.0, north)
    if east - west >= 360 or west < -180 or east > 180:
        west, east = -180.0, 180.0
    if north - south <= 0 or east - west <= 0:
        return None, tool_error("bbox has no area", code="INVALID_ARGS")
    return (west, south, east, north), None


def _crosses_dateline(west: float, east: float) -> bool:







    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        return False
    wrapped = (east + 360.0) - west
    inverted = west - east
    return wrapped < inverted


def _layer_bbox_4326(layer_name: str):



    layer = resolve_layer(layer_name)
    if layer is None:
        return None
    extent = extent_known(layer)
    if extent is None:
        return []
    return view_bbox_4326(extent, layer.crs()) or []


def _resolve_extent(args: dict) -> tuple:

    if args.get("bbox") is not None:
        bbox, error = _read_bbox(args["bbox"])
        return (None, None, error) if error else (bbox, "bbox", None)

    layer_name = args.get("layer")
    if layer_name:
        raw = run_on_main_thread(_layer_bbox_4326, layer_name, timeout=30)
        if raw is None:
            return None, None, tool_error(
                f"Layer '{layer_name}' not found.",
                code="LAYER_NOT_FOUND",
                hint="layer_not_found",
                layer=str(layer_name),
            )
        bbox, error = _read_bbox(raw)
        return (None, None, error) if error else (bbox, f"layer:{layer_name}", None)

    raw = run_on_main_thread(canvas_bbox_4326, timeout=30)
    if not raw:
        return None, None, tool_error(
            "No extent given and the map canvas extent is unavailable.",
            code="INVALID_ARGS", hint="grid_no_extent",
        )
    bbox, error = _read_bbox(raw)
    return (None, None, error) if error else (bbox, "canvas", None)


def register_grid_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="create_grid_layer",
        danger="write",
        own_area_rule=True,
        input_schema={
            "type": "object",
            "properties": {
                "system": {
                    "type": "string",
                    "enum": list(SYSTEMS),
                },
                "resolution": {
                    "type": "integer",
                },
                "bbox": {
                    "type": "object",
                    "properties": {
                        "west": {"type": "number"},
                        "south": {"type": "number"},
                        "east": {"type": "number"},
                        "north": {"type": "number"},
                    },
                    "required": ["west", "south", "east", "north"],
                },
                "layer": {
                    "type": "string",
                },
                "max_cells": {
                    "type": "integer",
                },
                "layer_name": {
                    "type": "string",
                },
            },
            "required": ["system"],
        },
        handler=_create_grid_layer,
        background=True,
    ))
    log("Grid tools registered (geohash, olc, h3, s2)")


def _check_system(args: dict) -> tuple:

    system = (args.get("system") or "").strip().lower()
    if system not in SYSTEMS:
        return None, None, tool_error(
            f"system must be one of {list(SYSTEMS)}, got {args.get('system')!r}", code="BAD_SYSTEM",
        )
    if system in ("h3", "s2"):
        module = _optional_module(system)
        if module is None:
            return None, None, _missing_dependency_error(system)
        return system, module, None
    return system, None, None


def _create_grid_layer(args: dict) -> dict:
    system, module, error = _check_system(args)
    if error:
        return error

    bbox, source, error = _resolve_extent(args)
    if error:
        return error

    limit = as_int(args.get("max_cells") or DEFAULT_MAX_CELLS)
    if limit is None:
        return tool_error("max_cells must be a whole number", code="BAD_ARGUMENT")
    limit = max(1, min(limit, HARD_MAX_CELLS))

    if args.get("resolution") is None:
        resolution = _suggest_resolution(system, bbox_area_km2(bbox), min(limit, AUTO_TARGET_CELLS), module)
    else:
        resolution, error = _validate_resolution(system, args["resolution"])
        if error:
            return error

    estimate = _estimate_cells(system, bbox, resolution, module)
    if estimate > limit:
        return _too_many_cells(system, resolution, estimate, limit)

    try:
        if system in ("geohash", "olc"):
            cells, error = _rect_cells(system, bbox, resolution, limit)
        elif system == "h3":
            cells, error = _h3_cells(module, bbox, resolution, limit)
        else:
            cells, error = _s2_cells(module, bbox, resolution, limit)
    except _H3VersionError as exc:
        return tool_error(f"Building {system} cells failed: {exc}", code="GRID_FAILED",
                          hint="h3_version_unsupported", names=", ".join(exc.names))
    except Exception as exc:  # noqa: BLE001
        return tool_error(f"Building {system} cells failed: {exc}", code="GRID_FAILED")
    if error:
        return error
    if not cells:
        return tool_error(
            f"No {system} cell falls in this extent.", code="INVALID_ARGS", hint="grid_empty",
        )

    name = args.get("layer_name") or f"{system} grid res {resolution}"
    created = run_on_main_thread(_build_grid_layer, name, system, resolution, cells, timeout=120)
    if isinstance(created, dict) and created.get("_error"):
        return created

    out = {
        "layer_name": created["name"],
        "layer_id": created["layer_id"],
        "system": system,
        "resolution": resolution,

        "cells": created.get("inserted", len(cells)),



        "containment": _CONTAINMENT[system],
        "extent_source": source,
        "bbox": {"west": bbox[0], "south": bbox[1], "east": bbox[2], "north": bbox[3]},
        "crs": "EPSG:4326",
        "storage": "memory",
        "_next": "save_layer_to_gpkg persists it; set_layer_style can colour it by a joined value.",
    }
    if created.get("rejected"):
        out["rejected_cells"] = created["rejected"]
    return out




_CONTAINMENT = {
    "geohash": "intersects",
    "olc": "intersects",
    "s2": "intersects",
    "h3": "center",
}


def _build_grid_layer(name: str, system: str, resolution: int, cells) -> dict:

    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle, QgsVectorLayer

    uri = (
        "Polygon?crs=EPSG:4326&field=cell_id:string(32)&field=system:string(16)"
        "&field=resolution:integer&field=center_lat:double&field=center_lon:double"
    )
    layer = QgsVectorLayer(uri, name, "memory")
    if not layer.isValid():
        return tool_error("Failed to create the grid memory layer")

    features = []
    rejected = 0
    fields = layer.fields()
    if isinstance(cells, _RectGrid):
        from_rect = QgsGeometry.fromRect
        qrect = QgsRectangle
        qfeat = QgsFeature
        append = features.append
        cell_ids = cells.cell_ids
        wests = cells.wests
        easts = cells.easts
        center_lons = cells.center_lons
        ncols = len(wests)
        idx = 0
        for south, north, clat in zip(cells.souths, cells.norths, cells.center_lats):
            for c in range(ncols):
                feature = qfeat(fields)
                feature.setGeometry(from_rect(qrect(wests[c], south, easts[c], north)))
                feature.setAttributes([cell_ids[idx], system, resolution, clat, center_lons[c]])
                append(feature)
                idx += 1
    else:
        from_poly = QgsGeometry.fromPolygonXY
        from_wkt = QgsGeometry.fromWkt
        qpt = QgsPointXY
        qfeat = QgsFeature
        append = features.append
        for cell in cells:
            feature = qfeat(fields)
            ring = cell.get("ring")
            if ring is not None:
                geometry = from_poly([[qpt(lon, lat) for lon, lat in ring]])
            else:
                geometry = from_wkt(cell["wkt"])
            if geometry.isEmpty():

                rejected += 1
                continue
            feature.setGeometry(geometry)
            feature.setAttributes([
                cell["cell_id"], system, resolution,
                round(cell["center_lat"], 10), round(cell["center_lon"], 10),
            ])
            append(feature)

    if not features:
        return tool_error(f"None of the {len(cells)} {system} cells converted to a usable geometry, "
                          f"so no layer was added.", "GRID_FAILED")
    ok, _ = layer.dataProvider().addFeatures(features)
    if not ok:
        return tool_error("The memory provider refused the grid features")
    layer.updateExtents()
    QgsProject.instance().addMapLayer(layer)
    return {"name": layer.name(), "layer_id": layer.id(),
            "inserted": len(features), "rejected": rejected}

