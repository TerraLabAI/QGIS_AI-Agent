# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

from ..core import siblings, zone_of_interest
from ..core.tool_registry import tool_error
from . import sibling_setup, zone_facts
from .handoff_reads import (
    HandoffRefused,
    _aiseg_raster_layer,
    _aiseg_zone_wkt,
    raster_layer,
    refusal,
    segmentation_arguments,
)


def prepare(which, args):

    presence = sibling_setup.presence(sibling_setup.sibling_of(which))
    plugin = presence["plugin"]
    if plugin is None:
        return sibling_setup.not_running(which, presence)
    api = getattr(plugin, "mcp_api", None)
    fn = getattr(api, "prepare_interactive", None)
    if not callable(fn):
        return tool_error("This plugin version has no guided map preparation.", "PLUGIN_OUTDATED",
                          hint="sibling_setup_action", which=which)
    try:
        kwargs = {"interaction": args.get("interaction") or "review"}
        source = args.get("layer_name")
        if source:
            kwargs["layer_name"] = raster_layer(source).id()
        if "object_class" in args:
            kwargs["object_class"] = args["object_class"]
        if args.get("use_zone") or args.get("bbox") is not None or args.get("use_canvas_extent") \
                or args.get("zone_wkt"):
            if args.get("use_zone"):
                if zone_of_interest.read_zone() is None:
                    raise HandoffRefused("The project has no area of interest.", "zone_of_interest_missing")
            kwargs["zone_wkt"] = _aiseg_zone_wkt(plugin, args)
            if not kwargs.get("zone_wkt"):
                raise ValueError("The requested zone could not be expressed in the image CRS.")
        result = fn(**kwargs)
        if isinstance(result, dict) and not result.get("_error"):
            result["inference_started"] = False
            result["panel_opened"] = True
        return result
    except (ValueError, RuntimeError, TypeError) as exc:
        return refusal(exc)


def _api_state(api, method):

    reader = getattr(api, method, None)
    if not callable(reader):
        return {}
    value = reader()
    if not isinstance(value, dict) or value.get("_error"):
        raise ValueError("The imagery plugin could not read its current " + method + " state.")
    return value


def spending_inputs(label, args, geometry):






    import json

    _, plugin = siblings.find(siblings.AI_SEGMENTATION)
    api = getattr(plugin, "mcp_api", None)
    state = _api_state(api, "get_interactive_state")
    if state.get("drawing"):
        raise HandoffRefused("A drawing is still open in the native panel.", "native_drawing_open")
    wkt = geometry.asWkt() if callable(getattr(geometry, "asWkt", None)) else None
    crs = zone_facts._canvas_crs()
    out = {"zone_wkt": wkt, "zone_crs": crs.authid() or crs.toWkt()}
    effective = segmentation_arguments(plugin, args)
    layer = _aiseg_raster_layer(plugin, effective.get("layer_name"))
    out["source_id"] = layer.id() if layer is not None else None
    out["object_class"] = str(effective.get("object_class") or "").strip()
    out["exemplars"] = effective.get("exemplars") or []
    out["detail"] = effective.get("detail")
    dock = getattr(plugin, "dock_widget", None)
    reader = getattr(dock, "get_auto_confidence", None)
    confidence = effective.get("confidence")
    out["confidence"] = (max(0.05, min(0.95, float(confidence))) if confidence is not None
                         else reader() if callable(reader) else None)
    reader = getattr(plugin, "_auto_review_preset", None)
    refinement = reader() if callable(reader) else {}
    out["refine"] = {**(refinement or {}), **(effective.get("refine") or {})}

    return json.loads(json.dumps(out, ensure_ascii=False, default=str))
