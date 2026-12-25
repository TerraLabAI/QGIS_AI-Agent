# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import itertools
import math
from typing import Iterable, Sequence



_SURFACE_TYPES = frozenset({
    "map",
    "qgslayoutitemmap",
    "page",
    "qgslayoutitempage",
    "group",
    "qgslayoutitemgroup",
})

_CUT_BY_A_FRAME = frozenset({
    "qgslayoutitemscalebar",
    "qgslayoutitemlegend",
    "qgslayoutitempicture",
    "qgslayoutitemattributetable",
    "qgslayoutframe",
})
_FRAME_SHAPE_TYPES = frozenset({
    "shape",
    "qgslayoutitemshape",
})


def _num(item: dict, *keys: str) -> float | None:
    for key in keys:
        if key in item and item[key] is not None:
            try:
                return float(item[key])
            except (TypeError, ValueError):
                return math.nan
    return None


def _item_label(item: dict, index: int) -> str:
    for key in ("item", "name", "id", "label"):
        val = str(item.get(key) or "").strip()
        if val:
            return val
    kind = str(item.get("type") or item.get("kind") or "item").strip()
    kind = kind.replace("QgsLayoutItem", "").lower() or "item"
    return f"{kind}#{index + 1}"


def _item_kind(item: dict) -> str:
    return str(item.get("type") or item.get("kind") or "").strip().lower()


def _is_surface_or_container(item: dict) -> bool:
    if item.get("is_background") or item.get("is_map"):
        return True
    kind = _item_kind(item)
    return kind in _SURFACE_TYPES


def _is_frame_enclosing(outer_kind: str, outer_box: tuple[float, float, float, float],
                        inner_box: tuple[float, float, float, float], tol: float = 0.5) -> bool:

    if outer_kind not in _FRAME_SHAPE_TYPES:
        return False
    ox, oy, ow, oh = outer_box
    ix, iy, iw, ih = inner_box
    return (
        ox - tol <= ix
        and oy - tol <= iy
        and ox + ow + tol >= ix + iw
        and oy + oh + tol >= iy + ih
    )


def _on_the_edge(box: tuple[float, float, float, float], frame: tuple[float, float, float, float],
                 least: float = 2.0) -> bool:

    x, y, w, h = box
    fx, fy, fw, fh = frame
    inside_w = min(x + w, fx + fw) - max(x, fx)
    inside_h = min(y + h, fy + fh) - max(y, fy)
    if inside_w < least or inside_h < least:
        return False
    if inside_w >= fw or inside_h >= fh:
        return False
    return w - inside_w >= least or h - inside_h >= least


def audit_layout_geometry(
    page_w: float,
    page_h: float,
    items: Sequence[dict],
    *,
    tolerance_mm: float = 0.5,
    min_overlap_mm2: float = 1.0,
    min_iou: float = 0.01,
) -> list[dict]:



















    warnings: list[dict] = []
    valid_page = (
        isinstance(page_w, (int, float))
        and isinstance(page_h, (int, float))
        and math.isfinite(float(page_w))
        and math.isfinite(float(page_h))
        and float(page_w) > 0
        and float(page_h) > 0
    )
    pw = float(page_w) if valid_page else 0.0
    ph = float(page_h) if valid_page else 0.0


    foreground: list[tuple[int, str, str, tuple[float, float, float, float]]] = []
    frames: list[tuple[int, str, tuple[float, float, float, float]]] = []

    for idx, raw in enumerate(items or ()):
        if not isinstance(raw, dict):
            continue
        if raw.get("excluded") or raw.get("excluded_from_exports"):
            continue
        if raw.get("visible") is False:
            continue

        name = _item_label(raw, idx)
        kind = _item_kind(raw)
        x = _num(raw, "x_mm", "x")
        y = _num(raw, "y_mm", "y")
        w = _num(raw, "width_mm", "width", "w")
        h = _num(raw, "height_mm", "height", "h")
        if x is None or y is None or w is None or h is None:
            continue


        if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0.0 or h <= 0.0:
            warnings.append({
                "code": "layout_collapsed_item",
                "severity": "warning",
                "item": name,
                "type": kind or "item",
                "box_mm": {"x_mm": x, "y_mm": y, "width_mm": w, "height_mm": h},
                "message": (
                    f"Layout item '{name}' has zero or invalid size "
                    f"({w:.1f} x {h:.1f} mm) and will not render cleanly."
                ),
            })
            continue

        box = (x, y, w, h)

        if valid_page:
            clipped_edges: list[str] = []
            if x < -tolerance_mm:
                clipped_edges.append(f"left by {abs(x):.1f} mm")
            if y < -tolerance_mm:
                clipped_edges.append(f"top by {abs(y):.1f} mm")
            if x + w > pw + tolerance_mm:
                clipped_edges.append(f"right by {x + w - pw:.1f} mm")
            if y + h > ph + tolerance_mm:
                clipped_edges.append(f"bottom by {y + h - ph:.1f} mm")
            if clipped_edges:
                warnings.append({
                    "code": "layout_item_out_of_bounds",
                    "severity": "warning",
                    "item": name,
                    "type": kind or "item",
                    "edges": clipped_edges,
                    "box_mm": {
                        "x_mm": round(x, 1),
                        "y_mm": round(y, 1),
                        "width_mm": round(w, 1),
                        "height_mm": round(h, 1),
                    },
                    "page_mm": {"width_mm": round(pw, 1), "height_mm": round(ph, 1)},
                    "message": (
                        f"Layout item '{name}' extends outside the {pw:.0f}x{ph:.0f} mm page "
                        f"({', '.join(clipped_edges)})."
                    ),
                })


        page_num = int(raw.get("page") or 1)
        if kind == "qgslayoutitemmap":
            frames.append((page_num, name, box))
        elif not _is_surface_or_container(raw):
            foreground.append((page_num, name, kind, box))


    for page, name, kind, box in foreground:
        for frame_page, map_name, frame in frames:
            if page == frame_page and kind in _CUT_BY_A_FRAME and _on_the_edge(box, frame):
                warnings.append({
                    "code": "layout_item_on_map_edge",
                    "severity": "warning",
                    "items": [name, map_name],
                    "page": page,
                    "message": (
                        f"The edge of map '{map_name}' runs through '{name}': it sits at {box[0]:.0f}, {box[1]:.0f} mm "
                        f"({box[2]:.0f} x {box[3]:.0f} mm), the map ends at {frame[0] + frame[2]:.0f}, "
                        f"{frame[1] + frame[3]:.0f} mm."
                    ),
                })


    for (p1, n1, k1, b1), (p2, n2, k2, b2) in itertools.combinations(foreground, 2):
        if p1 != p2:
            continue
        x1, y1, w1, h1 = b1
        x2, y2, w2, h2 = b2
        ix0 = max(x1, x2)
        iy0 = max(y1, y2)
        ix1 = min(x1 + w1, x2 + w2)
        iy1 = min(y1 + h1, y2 + h2)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if _is_frame_enclosing(k1, b1, b2) or _is_frame_enclosing(k2, b2, b1):
            continue
        overlap_area = (ix1 - ix0) * (iy1 - iy0)
        if overlap_area < min_overlap_mm2:
            continue
        area1 = w1 * h1
        area2 = w2 * h2
        union_area = area1 + area2 - overlap_area
        iou = overlap_area / union_area if union_area > 0 else 0.0
        smaller_area = min(area1, area2)
        containment = overlap_area / smaller_area if smaller_area > 0 else 0.0
        if iou < min_iou and containment < 0.05:
            continue
        warnings.append({
            "code": "layout_items_overlap",
            "severity": "warning",
            "items": [n1, n2],
            "page": p1,
            "overlap_mm2": round(overlap_area, 1),
            "iou": round(iou, 3),
            "message": (
                f"Layout items '{n1}' and '{n2}' overlap by {overlap_area:.1f} mm^2; "
                f"move or resize one to prevent visual collision."
            ),
        })

    return warnings


def format_layout_warnings(warnings: Iterable[dict], cap: int = 12) -> list[str]:

    out: list[str] = []
    for entry in warnings or ():
        if not isinstance(entry, dict):
            continue
        msg = str(entry.get("message") or "").strip()
        if msg and msg not in out:
            out.append(msg)
        if len(out) >= cap:
            break
    return out


__all__ = ["audit_layout_geometry", "format_layout_warnings"]
