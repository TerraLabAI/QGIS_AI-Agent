# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

import datetime

from ..core import net, siblings, zone_of_interest
from ..core.background import run_on_main_thread
from ..core.logger import log, log_warning
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error
from . import aiseg_review, aiseg_vectorize, cost_guard, zone_facts
from . import sibling_setup as _setup
from .adapters.ai_edit_access import ACCESS as AIEDIT
from .aiseg_review import AISEG_REVIEW_API
from .handoff_reads import (
    _aiseg_raster_layer,
    _aiseg_zone_wkt,
    interactive_state,
    raster_layer,
    segmentation_arguments,
)
from .integration_handoff import prepare
from .zone_tools import _zoom_to



_DETECT_READY_HINT = coded_fact(hint="aiseg_detect_auto_ready")["hint"]


def aiseg_presence() -> dict:









    return _setup.presence(siblings.AI_SEGMENTATION)


def aiseg_version(plugin) -> str:

    try:
        import qgis.utils
        key = next((k for k, v in (getattr(qgis.utils, "plugins", None) or {}).items() if v is plugin), "")
        return str(qgis.utils.pluginMetadata(key, "version") or "") if key else ""
    except Exception:  # noqa: BLE001
        return ""


def _aiseg_outdated(plugin, command: str, needs_version: str | None = "1.3.0") -> dict:



    version = aiseg_version(plugin)
    needs = f"AI Segmentation {needs_version} or later" if needs_version else "a newer AI Segmentation"
    facts = {"needs_version": needs_version} if needs_version else {}
    return tool_error(f"AI Segmentation {version or '(this version)'} has no {command}: the agent needs "
                      f"{needs}.", "PLUGIN_OUTDATED", hint="aiseg_outdated",
                      installed_version=version, command=command, **facts)


def _no_mcp_api() -> dict:

    return tool_error("This AI Segmentation version has no MCP interface (mcp_api).",
                      hint="aiseg_update_in_plugin_manager", command="mcp_api")


def _aiseg_absent() -> dict:

    return tool_error("AI Segmentation plugin is not installed.", "PERMISSION_DENIED",
                      hint="sibling_not_installed", tool="ai_segment", label="AI Segmentation by TerraLab")


def aiseg_not_running_status(presence: dict) -> dict:

    out = _setup.not_running("ai_segment", presence)
    if presence.get("folder"):
        out["plugin_folder"] = presence["folder"]
    return out


def register_integration_tools(registry: ToolRegistry):




    registry.register(Tool(
        name="ai_segment_status",
        danger="read",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_aiseg_status,
    ))

    registry.register(Tool(
        name="ai_segment_load_model",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "timeout_s": {"type": "number", "minimum": 1, "maximum": 600},
            },
            "required": [],
        },
        handler=_aiseg_load_model,
    ))

    _register_aiedit_generate(registry)
    _register_aiedit_actions(registry)
    _try_register_aiseg_auto(registry)


    aiseg_review.sync(registry)


def _register_aiedit_actions(registry: ToolRegistry):











    try:
        registry.register(Tool(
            name="ai_edit_vectorize",
            danger="destructive",
            input_schema={
                "type": "object",
                "properties": {
                    "layer_name": {
                        "type": "string",
                    },
                    "target_rgb": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 0, "maximum": 255},
                        "minItems": 3,
                        "maxItems": 3,
                    },
                    "tolerance": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 255,
                    },
                    "simplify_factor": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 100,
                    },
                    "class_label": {
                        "type": "string",
                    },
                },
                "required": ["target_rgb"],
            },
            handler=_aiedit_vectorize,
        ))
        log("AI Edit action tools registered (vectorize)")
    except Exception as e:
        log_warning(f"Failed to register AI Edit action tools: {e}")


def _register_aiedit_generate(registry: ToolRegistry):



    try:
        registry.register(Tool(
            name="ai_edit_generate",
            danger="destructive",
            input_schema={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                    },
                    "bbox": {
                        "oneOf": [
                            {
                                "type": "object",
                                "properties": {
                                    "xmin": {"type": "number"},
                                    "ymin": {"type": "number"},
                                    "xmax": {"type": "number"},
                                    "ymax": {"type": "number"},
                                },
                                "required": ["xmin", "ymin", "xmax", "ymax"],
                            },
                            {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                        ],
                    },

                    "crs": {"type": "string"},
                    "use_canvas_extent": {
                        "type": "boolean",
                    },
                    "use_zone": {
                        "type": "boolean",
                    },
                    "resolution": {
                        "type": "string",
                        "enum": ["1K", "2K", "4K"],
                    },
                    "reference_layers": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "template_id": {
                        "type": "string",
                    },
                    "confirm_area_km2": {
                        "type": "number",
                    },
                },
            },
            handler=_aiedit_generate,
        ))
        log("AI Edit integration tools registered")

    except Exception as e:
        log_warning(f"Failed to register AI Edit tools: {e}")


def _try_register_aiseg_auto(registry: ToolRegistry):
    try:
        key, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            log("AI Segmentation plugin not detected, automatic detection tools not available")
            return

        registry.register(Tool(
            name="ai_segment_set_mode",
            danger="write",
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["interactive", "automatic"],
                    },
                },
                "required": ["mode"],
            },
            handler=_aiseg_set_mode,
        ))








        registry.register(Tool(
            name="ai_segment_review_filter",
            danger="write",
            input_schema={
                "type": "object",
                "properties": {
                    "confidence": {
                        "type": "number",
                        "minimum": 0.05,
                        "maximum": 0.95,
                    },
                },
                "required": ["confidence"],
            },
            handler=_aiseg_review_filter,
        ))

        registry.register(Tool(
            name="ai_segment_set_display_mode",
            danger="write",
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["normal", "outline", "confidence", "random"],
                    },
                },
                "required": ["mode"],
            },
            handler=_aiseg_set_display_mode,
        ))

        log(f"AI Segmentation automatic detection tools registered (key: {key})")

    except Exception as e:
        log_warning(f"Failed to register AI Segmentation automatic detection tools: {e}")


def _aiedit_get_presets(args: dict) -> dict:
    try:
        return AIEDIT.presets()
    except Exception as e:
        return tool_error(f"Failed to get presets: {str(e)}")


def _aiedit_get_credits(args: dict) -> dict:
    try:
        return AIEDIT.credits()
    except Exception as e:
        return tool_error(f"Failed to get credits: {str(e)}")


def _aiedit_status(args: dict) -> dict:

    try:
        found = _setup.presence(siblings.AI_EDIT)
        if found["plugin"] is None:
            return _setup.not_running("ai_edit", found)
        status = AIEDIT.status()
        status["resolutions"] = AIEDIT.resolutions()
        state = interactive_state(getattr(found["plugin"], "mcp_api", None))
        if state is not None:
            status["interactive"] = state
        if _setup.signed_in("ai_edit", found["plugin"]) is False or status.get("state") == "NEEDS_ACTIVATION":
            return _setup.signed_out("ai_edit", status)
        if status.get("state") == "NO_PANEL":

            status["name"], status["label"] = _setup._name("ai_edit"), _setup._label("ai_edit")
        return status
    except Exception as e:
        return {**tool_error(f"AI Edit status failed: {e}"), "ready": False}


def _aiedit_generate(args: dict) -> dict:



    use_canvas = bool(args.get("use_canvas_extent"))
    use_zone = bool(args.get("use_zone"))
    if args.get("bbox") is None and not use_canvas and not use_zone and AIEDIT.current_zone() is None:
        return tool_error("No zone was given for the generation.", "INVALID_ARGS", hint="ai_edit_needs_zone")


    shown = _setup.show_panel("ai_edit")
    try:
        params = {
            "bbox": args.get("bbox"),
            "crs": args.get("crs"),
            "use_canvas_extent": use_canvas,
            "use_zone": use_zone,
            "resolution": args.get("resolution"),
            "layer_name": args.get("layer_name"),
            "reference_layers": args.get("reference_layers"),
            "template_id": args.get("template_id"),
        }
        if "prompt" in args:
            params["prompt"] = args["prompt"]
        result = AIEDIT.run_generation(params)

        if isinstance(result, dict) and "ai_edit_generation_status" in str(result.get("note") or ""):
            result["note"] = result["note"].replace("ai_edit_generation_status", "ai_edit action generation_status")
        if shown and isinstance(result, dict) and "_error" not in result:
            result["panel_opened"] = True
            result["tell_user_hint"] = coded_fact(hint="aiedit_panel_open")["hint"]
        return result
    except Exception as e:
        log_warning(f"AI Edit generation failed: {e}")
        return tool_error(f"AI Edit generation failed: {str(e)}")


def _aiedit_cancel(args: dict) -> dict:
    try:
        return AIEDIT.cancel(bool(args.get("exit", False)))
    except Exception as e:
        log_warning(f"AI Edit cancel failed: {e}")
        return tool_error(f"AI Edit cancel failed: {str(e)}")


def _aiedit_vectorize(args: dict) -> dict:
    try:
        return AIEDIT.vectorize({
            "layer_name": args.get("layer_name"),
            "target_rgb": args.get("target_rgb"),
            "tolerance": args.get("tolerance"),
            "simplify_factor": args.get("simplify_factor"),
            "class_label": args.get("class_label"),
        })
    except Exception as e:
        log_warning(f"AI Edit vectorize failed: {e}")
        return tool_error(f"AI Edit vectorize failed: {str(e)}")


def _show_sibling(which: str) -> bool:








    try:
        return bool(_setup.show_panel(which))
    except Exception as exc:  # noqa: BLE001
        log_warning(f"{which} panel not raised: {exc}")
        return False


def _aiedit_select_version(args: dict) -> dict:
    try:
        return AIEDIT.select_version(args.get("index"))
    except Exception as e:
        log_warning(f"AI Edit select_version failed: {e}")
        return tool_error(f"AI Edit select_version failed: {str(e)}")


def _aiseg_status(args: dict) -> dict:








    try:
        presence = aiseg_presence()
        plugin = presence["plugin"]
        if plugin is None:
            return aiseg_not_running_status(presence)

        api = getattr(plugin, "mcp_api", None)
        version = aiseg_version(plugin)
        if _setup.outdated("ai_segment", plugin):



            return {"installed": True, "ready": False, "state": "NEEDS_UPDATE", "installed_version": version,
                    "needs_version": "1.3.0", "name": _setup._name("ai_segment")}


        status = (api.get_status(mode="automatic") if callable(getattr(api, "get_interactive_state", None))
                  else api.get_status())
        if not isinstance(status, dict):
            return {**tool_error("AI Segmentation returned no status."), "ready": False}
        if status.get("state") in ("MODEL_NOT_DOWNLOADED", "MODEL_NOT_LOADED"):
            status = _aiseg_cloud_ready(status)
        for key in ("model_loaded", "register_url"):
            status.pop(key, None)
        _aiseg_add_balance(plugin, status)
        state = interactive_state(api)
        if state is not None:
            status["interactive"] = state
        if version:
            status["installed_version"] = version
        if _setup.signed_in("ai_segment", plugin) is False:
            return _setup.signed_out("ai_segment", status)
        return status
    except Exception as e:

        return {**tool_error(f"AI Segmentation status failed: {e}"), "ready": False}


def _aiseg_add_balance(plugin, status: dict) -> None:








    try:
        month = _aiseg_month(plugin)
        status.update(month)
        if _aiseg_spent(month):


            status["can_run_auto"] = False
            status["blocker_hint"] = coded_fact(hint="aiseg_auto_area_exhausted")["hint"]
            if status.get("hint") == _DETECT_READY_HINT:
                status.pop("hint")
    except Exception as exc:  # noqa: BLE001
        log_warning(f"AI Segmentation balance not read: {exc}")


def _aiseg_month(plugin) -> dict:


    dock = getattr(plugin, "dock_widget", None)
    reader = getattr(dock, "_auto_km2_left", None)
    left = reader() if callable(reader) else None
    if left is None:
        return {}
    month = {"auto_km2_left_this_month": round(float(left), 1)}
    renews = str(getattr(dock, "_auto_reset_date", "") or "")[:10]
    try:
        month["auto_area_renews_on"] = datetime.date.fromisoformat(renews).isoformat()
    except ValueError:
        pass
    subscriber = getattr(dock, "_auto_is_subscriber", None)
    if isinstance(subscriber, bool):
        month["auto_plan"] = "pro" if subscriber else "free"
    return month


def _aiseg_spent(month: dict) -> bool:


    left = month.get("auto_km2_left_this_month")
    renews = month.get("auto_area_renews_on")
    return left is not None and left <= 0 and not (renews and renews <= datetime.date.today().isoformat())


def _aiseg_month_now() -> dict:

    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        return _aiseg_month(plugin) if plugin is not None else {}
    except Exception as exc:  # noqa: BLE001
        log_warning(f"AI Segmentation balance not read: {exc}")
        return {}


def _aiseg_spent_refusal() -> dict | None:






    month = _aiseg_month_now()
    if not _aiseg_spent(month):
        return None
    return {"error": "AI Segmentation has no Automatic detection area left on this account this month. "
                     "Nothing was run or charged.",
            "suggestion": "", "code": "PLAN_LIMIT", **coded_fact(hint="aiseg_auto_area_exhausted", **month)}


def _aiseg_cloud_ready(status: dict) -> dict:





    from qgis.core import QgsProject, QgsRasterLayer
    rasters = [layer.name() for layer in QgsProject.instance().mapLayers().values()
               if isinstance(layer, QgsRasterLayer)]
    status = dict(status)
    status["available_raster_layers"] = rasters
    status["runs_in"] = "cloud"
    status["runs_in_hint"] = coded_fact(hint="aiseg_runs_in_cloud")["hint"]
    if rasters:
        status["ready"] = True
        status["state"] = "READY"
        status.pop("action_required", None)
        status["hint"] = _DETECT_READY_HINT
    else:
        status["ready"] = False
        status["state"] = "NO_RASTER_LAYER"



        status["label"] = _setup._label("ai_segment")
    return status


def _aiseg_load_model(args: dict) -> dict:

    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        api = getattr(plugin, "mcp_api", None)
        fn = getattr(api, "load_model", None) if api is not None else None
        if fn is None:
            return tool_error("This AI Segmentation version has no load_model call.",
                              hint="aiseg_update_in_plugin_manager", command="load_model")
        timeout_s = args.get("timeout_s")
        result = fn(timeout_s=timeout_s) if timeout_s is not None else fn()
        if isinstance(result, dict) and result.get("loaded"):
            result.setdefault("hint", coded_fact(hint="aiseg_model_loaded")["hint"])
        return result
    except Exception as e:
        log_warning(f"AI Segmentation load_model failed: {e}")
        return tool_error(f"AI Segmentation load_model failed: {e}")


def _aiseg_set_mode(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()

        api = getattr(plugin, "mcp_api", None)
        if api is None:
            return _no_mcp_api()

        fn = getattr(api, "set_mode", None)
        if fn is None:
            return _aiseg_outdated(plugin, "set_mode")

        _show_sibling("ai_segment")
        return fn(mode=args["mode"])
    except Exception as e:
        log_warning(f"AI Segmentation set_mode failed: {e}")
        return tool_error(f"AI Segmentation set_mode failed: {str(e)}")


def _aiseg_set_zone(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()

        api = getattr(plugin, "mcp_api", None)
        if api is None:
            return _no_mcp_api()

        fn = getattr(api, "set_auto_zone", None)
        if fn is None:
            return _aiseg_outdated(plugin, "set_auto_zone")
        if args.get("layer_name") and callable(getattr(api, "prepare_interactive", None)):
            result = prepare("ai_segment", args)
            zone_wkt = None
        else:




            zone_wkt = _aiseg_zone_wkt(plugin, args) or None
            _show_sibling("ai_segment")
            result = fn(zone_wkt=zone_wkt)
        if isinstance(result, dict) and not result.get("_error"):
            try:
                _show_zone_layer(plugin, args, zone_wkt, result)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"AI Segmentation set_zone: the zone could not be shown: {exc}")
        return result
    except Exception as e:
        log_warning(f"AI Segmentation set_auto_zone failed: {e}")
        return tool_error(f"AI Segmentation set_auto_zone failed: {str(e)}")


def _aiseg_vectorize_request(plugin, api, args: dict) -> dict:

    args = segmentation_arguments(plugin, args)
    zone_wkt = _aiseg_zone_wkt(plugin, args)
    holds_zone = not zone_wkt and bool((interactive_state(api) or {}).get("zone_wkt"))
    return aiseg_vectorize.request_from_args(args, zone_wkt, holds_zone)


def _aiseg_quote(args: dict) -> dict:

    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        api = aiseg_vectorize.v7_api(plugin)
        if api is None:
            return _aiseg_outdated(plugin, "vectorize_quote", needs_version=None)
        return api.vectorize_quote(_aiseg_vectorize_request(plugin, api, args))
    except ValueError as exc:
        return tool_error(str(exc), "INVALID_ARGS")
    except Exception as e:
        log_warning(f"AI Segmentation vectorize_quote failed: {e}")
        return tool_error(f"AI Segmentation vectorize_quote failed: {str(e)}")


def _aiseg_capabilities(args: dict) -> dict:

    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        api = aiseg_vectorize.v7_api(plugin)
        if api is None:
            return _aiseg_outdated(plugin, "vectorize_capabilities", needs_version=None)
        return api.vectorize_capabilities()
    except Exception as e:
        log_warning(f"AI Segmentation vectorize_capabilities failed: {e}")
        return tool_error(f"AI Segmentation vectorize_capabilities failed: {str(e)}")


def _show_zone_layer(plugin, args: dict, zone_wkt: str | None, result: dict) -> None:










    from qgis.core import QgsGeometry

    canvas = zone_facts._canvas_crs()
    geom = cost_guard.plugin_zone()
    if geom is None and zone_wkt and not result.get("free_fit"):
        geom = QgsGeometry.fromWkt(zone_wkt)
        source = _aiseg_raster_layer(plugin, args.get("layer_name"))
        if source is not None:
            geom = zone_of_interest.to_crs(geom, source.crs(), canvas)
    if geom is None or geom.isEmpty():
        return
    layer = zone_of_interest.write_zone(geom, canvas)
    if layer is None:
        log_warning("AI Segmentation set_zone: the Area of interest layer could not be written")
        return
    _zoom_to(layer)


def aiseg_points_off_main(args: dict) -> bool:





    if args.get("action") != "detect_points":
        return False
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        fn = getattr(getattr(plugin, "mcp_api", None), "detect_points", None) if plugin else None
    except Exception:  # noqa: BLE001
        return False
    params = _aiseg_detect_params(fn) if fn is not None else None
    return bool(params) and "on_done" in params


def aiseg_detect_points_waiting(args: dict) -> dict:






    import queue
    import time

    answers: queue.Queue = queue.Queue()

    deadline = time.monotonic() + 285.0

    started = run_on_main_thread(_aiseg_detect_points, args, answers.put, timeout=240)
    if started != {"pending": True}:
        return started
    cancelled = net.current_cancel_check()
    while True:
        try:
            return answers.get(timeout=0.2)
        except queue.Empty:
            pass
        if cancelled is not None and cancelled():
            return tool_error("Stopped while AI Segmentation was reading the imagery.", "CANCELLED")
        if time.monotonic() > deadline:
            return tool_error("AI Segmentation gave no answer for the points within 285 s.", "TIMEOUT")


def _aiseg_detect_points(args: dict, on_done=None) -> dict:






    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        api = getattr(plugin, "mcp_api", None)
        fn = getattr(api, "detect_points", None) if api is not None else None
        if fn is None:
            return tool_error("This AI Segmentation version does not support interactive point refinement.",
                              hint="aiseg_update_in_plugin_manager", command="detect_points")
        positive = args.get("positive_points")
        if not positive:
            return tool_error("positive_points needs at least one [x, y] point.", "INVALID_ARGS")
        kwargs = {
            "positive": positive,
            "negative": args.get("negative_points") or [],
        }
        if args.get("layer_name"):
            kwargs["layer_name"] = args["layer_name"]
        if on_done is not None:
            kwargs["on_done"] = on_done
        return fn(**kwargs)
    except Exception as e:
        log_warning(f"AI Segmentation point detection failed: {e}")
        return tool_error(f"AI Segmentation point detection failed: {e}")


def _aiseg_class_preflight(api, object_class: str, args: dict) -> dict | None:














    describe = getattr(api, "describe_object_class", None)
    if not callable(describe):
        return None
    try:
        described = describe(object_class)
    except Exception as err:  # noqa: BLE001
        log_warning(f"AI Segmentation class pre-flight skipped: {err}")
        return None
    if not isinstance(described, dict):
        return None

    detail = described.get("_error")
    if detail:
        nearest = described.get("_suggestions")
        nearest = [str(token) for token in nearest] if isinstance(nearest, list) else []
        return {
            "error": (
                f"'{object_class}' is not an object class AI Segmentation can detect, "
                f"and running it would spend credits for nothing. {detail}"
            ),
            "code": "INVALID_ARGS",
            **coded_fact(hint="aiseg_unknown_class", variant="nearest" if nearest else "",
                         object_class=object_class, nearest=nearest),
        }

    if described.get("weak") and not args.get("accept_weak_class"):
        token = str(described.get("token") or object_class)
        return {
            "error": f"'{token}' is a weak class in the preset catalogue and accept_weak_class was not set.",
            "code": "INVALID_ARGS",
            **coded_fact(hint="aiseg_weak_class", token=token),
        }
    return None


def _aiseg_imagery_name(name: str) -> str:







    try:
        from qgis.core import QgsProject

        layer = QgsProject.instance().mapLayer(name)
    except Exception:  # noqa: BLE001
        return name
    if layer is not None:
        if len(QgsProject.instance().mapLayersByName(layer.name())) != 1:
            raise ValueError("This AI Segmentation version only accepts names, and this image name is ambiguous.")
        return layer.name()
    return name


def _aiseg_imagery_refusal(args: dict) -> dict | None:








    wanted = str(args.get("layer_name") or "").strip()
    if not wanted:
        return None
    try:
        raster_layer(wanted)
        return None
    except ValueError as exc:


        from qgis.core import QgsProject, QgsRasterLayer

        rasters = [{"id": layer.id(), "name": layer.name()}
                   for layer in QgsProject.instance().mapLayers().values()
                   if isinstance(layer, QgsRasterLayer) and layer.isValid()]
        return {
            "error": str(exc),
            "code": "INVALID_ARGS",
            **coded_fact(hint="aiseg_layer_name_is_source", layer_name=wanted, rasters=rasters[:12],
                         rasters_total=len(rasters)),
        }




def _aiseg_detect_params(fn) -> frozenset | None:

    try:
        import inspect

        return frozenset(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return None


def _aiseg_zone_outside_refusal(plugin, args: dict) -> dict | None:







    try:

        args = {**args, "layer_name": _aiseg_imagery_name(str(args.get("layer_name") or "").strip())}
        layer = _aiseg_raster_layer(plugin, args["layer_name"])
        provider = layer.dataProvider() if layer is not None else None
        if provider is None or provider.name() != "gdal":
            return None
        wkt = _aiseg_zone_wkt(plugin, args)
        if not wkt:
            return None
        from qgis.core import QgsGeometry

        zone = QgsGeometry.fromWkt(wkt)
        extent = layer.extent()
        if zone is None or zone.isEmpty() or extent.isEmpty() or zone.boundingBox().intersects(extent):
            return None
    except Exception:  # noqa: BLE001
        return None
    return {
        "error": (f"The zone lies outside '{layer.name()}': that raster covers none of it, so the run "
                  "would read blank tiles and AI Segmentation refuses it. "
                  + _aiseg_zone_facts(args, layer, zone)),
        "code": "INVALID_ARGS",
        **coded_fact(hint="aiseg_zone_outside_raster", layer=layer.name()),
    }


def _aiseg_zone_facts(args: dict, layer, zone) -> str:







    try:
        from qgis.core import QgsCoordinateTransform, QgsProject, QgsRectangle

        layer_crs = layer.crs()
        if str(args.get("zone_wkt") or "").strip():
            read_in, box, extent = layer_crs, zone.boundingBox(), layer.extent()
        else:
            read_in = zone_facts._canvas_crs()
            box = zone_facts.zone_from_args(args)
            box = box.boundingBox() if box is not None else None
            extent = layer.extent()
            if read_in is not None and read_in.isValid() and layer_crs.isValid() and read_in != layer_crs:
                extent = QgsCoordinateTransform(layer_crs, read_in, QgsProject.instance()).transformBoundingBox(extent)
        if box is None or read_in is None or not read_in.isValid():
            return ""

        def fmt(r: QgsRectangle) -> str:
            return f"[{r.xMinimum():.8g}, {r.yMinimum():.8g}, {r.xMaximum():.8g}, {r.yMaximum():.8g}]"

        canvas_note = ("" if args.get("zone_wkt") else
                       " (the map canvas CRS, where bbox is moved from its crs and use_canvas_extent is read)")
        return (f"The zone was read in {read_in.authid() or read_in.description()}{canvas_note}"
                f" as {fmt(box)} (xmin, ymin, xmax, ymax); the raster covers {fmt(extent)} in that CRS.")
    except Exception:  # noqa: BLE001
        return ""


def aiseg_argument_refusal(args: dict) -> dict | None:









    if args.get("action") != "detect_auto":
        return None
    spent = _aiseg_spent_refusal()
    if spent is not None:
        return spent


    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        args = segmentation_arguments(plugin, args)
    except ValueError as exc:
        return {"error": str(exc), "code": "INVALID_ARGS"}
    refusal = _aiseg_imagery_refusal(args)
    if refusal is not None:
        return refusal
    refusal = _aiseg_output_refusal(plugin, args)
    if refusal is not None:
        return refusal
    object_class = str(args.get("object_class") or "").strip()
    exemplars = args.get("exemplars")
    if not object_class and not exemplars:
        return {"error": "Needs object_class or exemplars.", "code": "INVALID_ARGS",
                **coded_fact(hint="aiseg_needs_class_or_exemplars")}
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
    except Exception:  # noqa: BLE001
        return None
    api = getattr(plugin, "mcp_api", None) if plugin else None
    fn = getattr(api, "detect_auto", None) if api is not None else None
    if fn is None:
        return None
    if object_class and not exemplars:
        refusal = _aiseg_class_preflight(api, object_class, args)
        if refusal is not None:
            return refusal
    params = _aiseg_detect_params(fn)
    if exemplars and params is not None and "exemplars" not in params:
        return {"error": "This AI Segmentation version does not support reference-image exemplars.",
                "code": "INVALID_ARGS", **coded_fact(hint="aiseg_update_in_plugin_manager", command="exemplars")}
    if args.get("refine") and params is not None and "refine" not in params:
        return {"error": "This AI Segmentation version cannot retain refinement settings for this run.",
                "code": "INVALID_ARGS", **coded_fact(hint="aiseg_refine_unsupported")}

    if (params is None or "wait" not in params) and cost_guard.detaches(args):
        area = cost_guard.zone_area_km2(args, zone_facts.SEGMENTATION) or 0.0
        return {
            "error": (f"This zone is {area:,.1f} km² and the installed AI Segmentation can only "
                      "run a sweep the caller waits on."),
            "code": "INVALID_ARGS",
            **coded_fact(hint="aiseg_zone_needs_newer_build", area_km2=round(area, 1)),
        }
    return _aiseg_zone_outside_refusal(plugin, args)


def _aiseg_output_refusal(plugin, args: dict) -> dict | None:


    if (args.get("capability") or "objects") != "objects":
        return {"error": "detect_auto finds objects; capability 'lines' is not a detect_auto run.",
                "code": "INVALID_ARGS"}
    geometry = args.get("output_geometry") or "polygon"
    if geometry == "polygon":
        return None
    api = aiseg_vectorize.v7_api(plugin)
    offered = aiseg_vectorize.output_geometries(api) if api is not None else ["polygon"]
    if geometry not in offered:
        return {"error": f"The installed AI Segmentation cannot save a run as {geometry}s; it offers "
                         f"{', '.join(offered)}.", "code": "INVALID_ARGS"}
    return None


def _aiseg_detect_auto(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()

        api = getattr(plugin, "mcp_api", None)
        if api is None:
            return _no_mcp_api()

        fn = getattr(api, "detect_auto", None)
        if fn is None:
            return _aiseg_outdated(plugin, "detect_auto")

        args = segmentation_arguments(plugin, args)




        object_class = (args.get("object_class") or "").strip()
        exemplars = args.get("exemplars")
        wanted = (args.get("layer_name") or "").strip()
        if wanted and not callable(getattr(api, "get_interactive_state", None)):
            args = {**args, "layer_name": _aiseg_imagery_name(wanted)}

        kwargs = {
            "zone_wkt": _aiseg_zone_wkt(plugin, args),
            "object_class": object_class,
            "layer_name": args.get("layer_name"),
        }
        params = _aiseg_detect_params(fn)


        if exemplars is not None:
            kwargs["exemplars"] = exemplars




        detached = params is not None and "wait" in params
        if detached:
            kwargs["wait"] = False


        if detached and "keep_review" in params and (siblings.api_version(plugin) or 0) >= AISEG_REVIEW_API:
            kwargs["keep_review"] = True




        detail = args.get("detail")
        if detail is not None and params is not None and "detail" in params:
            try:
                kwargs["detail"] = int(detail)
            except (TypeError, ValueError):
                pass




        from . import aiseg_review
        kept = None
        if aiseg_review.review_open():
            kept = aiseg_review.keep_open_review()
            if kept.get("error"):
                return {"error": "A detection review is open in the AI Segmentation panel and unsaved. "
                                 f"{kept['error']}",
                        "code": "BUSY", **coded_fact(hint="aiseg_review_open")}






        confidence = args.get("confidence")
        api7 = aiseg_vectorize.v7_api(plugin)
        if confidence is not None and api7 is not None:


            try:
                low, high = aiseg_vectorize.confidence_band(api7)
                confidence = max(low, min(high, float(confidence)))
                kwargs["confidence"] = confidence
                args = {**args, "confidence": confidence}
            except (TypeError, ValueError):
                pass
        elif confidence is not None:
            try:
                if hasattr(plugin, "_ensure_dock_widget"):
                    plugin._ensure_dock_widget()
                dock = getattr(plugin, "dock_widget", None)
                spin = getattr(dock, "auto_confidence_spin", None) if dock is not None else None
                if spin is not None:
                    spin.setValue(max(0.05, min(0.95, float(confidence))))
            except (TypeError, ValueError, RuntimeError, AttributeError) as err:
                log_warning(f"AI Segmentation set confidence failed: {err}")




        if args.get("refine"):
            kwargs["refine"] = {
                "ortho" if key == "right_angles" else key: value
                for key, value in args["refine"].items()
            }



        shown = _setup.show_panel("ai_segment")
        if (args.get("output_geometry") or "polygon") != "polygon":

            if api7 is None:
                return _aiseg_outdated(plugin, "vectorize_start", needs_version=None)
            holds_zone = not kwargs["zone_wkt"] and bool((interactive_state(api7) or {}).get("zone_wkt"))
            if not kwargs["zone_wkt"] and not holds_zone:

                return tool_error("No zone to sweep: the panel holds none.", "INVALID_ARGS")
            result = api7.vectorize_start(
                aiseg_vectorize.request_from_args(args, kwargs["zone_wkt"], holds_zone))
            if isinstance(result, dict) and result.get("ok"):



                result.pop("hint", None)
                result.update(started=True, running=True, keep_review=True)
        else:
            result = fn(**kwargs)
        if isinstance(result, dict) and result.get("_error") and "credits_remaining" in result:



            result.update(code="PLAN_LIMIT", suggestion="", **coded_fact(
                hint="aiseg_auto_area_exhausted", **{**_aiseg_month_now(), "auto_km2_left_this_month": 0.0}))
        if kept and isinstance(result, dict):
            result["earlier_review_saved"] = (
                f"The earlier detection review was still open, so it was saved as the layer "
                f"{kept.get('layer_name')!r} before this detection started.")

        if shown and isinstance(result, dict) and "_error" not in result:
            result["panel_opened"] = True
            result["tell_user_hint"] = coded_fact(hint="aiseg_panel_open")["hint"]
        if detached and isinstance(result, dict) and "_error" not in result and result.get("running"):
            result["poll"] = {
                "tool": "ai_segment", "args": {"action": "auto_status"},
                "interval_s": 3, "timeout_s": 900,
            }
            if result.get("run_id"):
                result["poll"]["args"]["run_id"] = result["run_id"]
            result["tell_user_hint"] = coded_fact(
                hint="aiseg_sweep_review" if result.get("keep_review") else "aiseg_sweep_running")["hint"]
        return result
    except Exception as e:
        log_warning(f"AI Segmentation detect_auto failed: {e}")
        return tool_error(f"AI Segmentation detect_auto failed: {str(e)}")


def _aiseg_get_presets(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        mod = _setup._aiseg_module(plugin, "core.presets.segmentation_presets")
        if mod is None:
            return tool_error("AI Segmentation preset library (segmentation_presets) not found in this version.")
        out = {}
        all_presets = getattr(mod, "all_presets", None)
        fallback_categories = getattr(mod, "fallback_categories", None)
        try:
            if callable(fallback_categories):
                out["categories"] = fallback_categories()
        except Exception as err:
            log_warning(f"AI Segmentation fallback_categories failed: {err}")
        try:
            if callable(all_presets):
                presets = all_presets()
                out["presets"] = presets
                out["tokens"] = sorted(
                    {str(p.get("prompt")) for p in presets if isinstance(p, dict) and p.get("prompt")}
                )
        except Exception as err:
            log_warning(f"AI Segmentation all_presets failed: {err}")
        if not out:
            return tool_error("AI Segmentation presets could not be read.")
        return out
    except Exception as e:
        log_warning(f"AI Segmentation get_presets failed: {e}")
        return tool_error(f"AI Segmentation get_presets failed: {str(e)}")


def _aiseg_review_filter(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        conf = args.get("confidence")
        if conf is None:
            return tool_error("confidence is required (0.05-0.95).", "INVALID_ARGS")
        try:
            conf = max(0.05, min(0.95, float(conf)))
        except (TypeError, ValueError):
            return tool_error("confidence must be a number 0.05-0.95.", "INVALID_ARGS")

        objects = getattr(plugin, "_auto_objects", None)
        review = getattr(plugin, "_auto_review", None)
        if not objects or review is None:
            return tool_error("No open detection review to re-filter.", hint="aiseg_no_review_open")





        _show_sibling("ai_segment")
        try:
            plugin._auto_confidence = conf
        except (AttributeError, RuntimeError):
            return tool_error("Cannot set the review confidence on this plugin version.")
        try:
            dock = getattr(plugin, "dock_widget", None)
            spin = getattr(dock, "auto_confidence_spin", None) if dock is not None else None
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(conf)
                spin.blockSignals(False)
        except (RuntimeError, AttributeError):
            pass

        kept = None
        passes = getattr(plugin, "_passes_review_filters", None)
        widget_params = getattr(plugin, "_widget_review_params", None)
        if callable(passes) and callable(widget_params):
            try:
                params = widget_params()
                params["conf"] = conf
                removed = getattr(plugin, "_auto_manual_removed", None) or set()
                kept = sum(
                    1 for det_idx, (g, s, a) in enumerate(objects)
                    if det_idx not in removed and g is not None and passes(s, a, params)
                )
            except Exception as err:
                log_warning(f"AI Segmentation review count failed: {err}")
        if kept is None:
            kept = sum(1 for (g, s, a) in objects if g is not None and s >= conf)



        reslice = getattr(plugin, "_start_auto_reslice", None)
        if callable(reslice):
            try:
                reslice()
            except Exception as err:  # nosec B110
                log_warning(f"AI Segmentation reslice failed: {err}")

        return {"ok": True, "confidence": conf,
                "kept_instances": kept, "total_found": len(objects)}
    except Exception as e:
        log_warning(f"AI Segmentation review_filter failed: {e}")
        return tool_error(f"AI Segmentation review_filter failed: {str(e)}")


def _aiseg_set_display_mode(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()
        mode = (args.get("mode") or "").strip().lower()
        if mode not in ("normal", "outline", "confidence", "random"):
            return tool_error("mode must be one of: normal, outline, confidence, random.", "INVALID_ARGS")
        dock = getattr(plugin, "dock_widget", None)
        setter = getattr(dock, "set_auto_display_mode", None) if dock is not None else None
        if not callable(setter):
            return tool_error(
                "AI Segmentation display-mode control (set_auto_display_mode) not available in this version."
            )
        _show_sibling("ai_segment")
        try:
            setter(mode)
        except Exception as err:
            return tool_error(f"Set display mode failed: {err}")


        applier = getattr(plugin, "_on_auto_display_mode_changed", None)
        if callable(applier):
            try:
                applier(mode)
            except Exception as err:  # nosec B110
                log_warning(f"AI Segmentation apply display mode failed: {err}")
        return {"ok": True, "mode": mode}
    except Exception as e:
        log_warning(f"AI Segmentation set_display_mode failed: {e}")
        return tool_error(f"AI Segmentation set_display_mode failed: {str(e)}")


def _aiseg_progress_sentence(status: dict) -> str:









    if not isinstance(status, dict) or not status.get("running"):
        return ""
    prog = status.get("progress")
    if not isinstance(prog, dict):
        return ""
    found = prog.get("found_so_far")
    word = prog.get("object") or ""
    parts = []
    if isinstance(found, int):


        parts.append(f"{found} found so far")
    pct = prog.get("percent")
    if isinstance(pct, int):
        parts.append(f"{pct}% done")
    left = prog.get("time_left")
    if left:



        text = str(left).strip()
        parts.append(text[:1].lower() + text[1:])
    elapsed = prog.get("elapsed")
    if elapsed and not left:
        parts.append(f"running for {elapsed}")
    if not parts:
        return ""
    lead = f"Still sweeping for {word}" if word else "Still sweeping"
    return f"{lead}: " + ", ".join(parts) + "."


def _aiseg_auto_status(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()

        api = getattr(plugin, "mcp_api", None)
        if api is None:
            return _no_mcp_api()

        fn = getattr(api, "auto_detect_status", None)
        if fn is None:
            return _aiseg_outdated(plugin, "auto_detect_status")

        kwargs = {}
        if args.get("run_id"):
            params = _aiseg_detect_params(fn)
            if params is not None and "run_id" not in params:
                return _aiseg_outdated(plugin, "auto_detect_status(run_id)")
            kwargs["run_id"] = args["run_id"]
        status = fn(**kwargs)
        last = status.get("last_result") if isinstance(status, dict) else None
        if isinstance(last, dict) and last.get("run_id"):
            extras = aiseg_vectorize.result_extras(aiseg_vectorize.v7_api(plugin), last["run_id"])
            extras.pop("state", None)
            last.update({k: v for k, v in extras.items() if k not in last})
        if isinstance(status, dict) and not status.get("_error") \
                and (status.get("running") or status.get("finishing")) and status.get("run_id"):
            status["poll"] = {
                "tool": "ai_segment", "args": {"action": "auto_status", "run_id": status["run_id"]},
                "interval_s": 3, "timeout_s": 900,
            }
        sentence = _aiseg_progress_sentence(status)
        if sentence:
            status["tell_user"] = sentence
        return status
    except Exception as e:
        log_warning(f"AI Segmentation auto_detect_status failed: {e}")
        return tool_error(f"AI Segmentation auto_detect_status failed: {str(e)}")


def _aiseg_auto_cancel(args: dict) -> dict:
    try:
        _, plugin = siblings.find(siblings.AI_SEGMENTATION)
        if not plugin:
            return _aiseg_absent()

        api = getattr(plugin, "mcp_api", None)
        if api is None:
            return _no_mcp_api()

        fn = getattr(api, "cancel_auto", None)
        if fn is None:
            return _aiseg_outdated(plugin, "cancel_auto")


        api7 = aiseg_vectorize.v7_api(plugin) if args.get("run_id") else None
        if api7 is not None:
            return api7.vectorize_cancel(run_id=args["run_id"])
        return fn()
    except Exception as e:
        log_warning(f"AI Segmentation cancel_auto failed: {e}")
        return tool_error(f"AI Segmentation cancel_auto failed: {str(e)}")
