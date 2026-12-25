# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


















































from __future__ import annotations

import contextlib
import os
import tempfile

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsVector3D,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP
from qgis.utils import iface

from ..core import background, output_paths, security, view3d_windows
from ..core.layer_order import source_gone
from ..core.logger import log_warning
from ..core.net import current_cancel_check
from ..core.qt_compat import qt_deleted
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from . import style_3d
from ._compat import enum_value
from ._layers import resolve_layer, source_gone_error
from .pointcloud_style import give_3d_renderer

TOOL = "configure_3d_map_view"


_OCTREE_DEPTH = 9
_OCTREE_BUDGET_S = 90.0
_DEFAULT_TILE_RESOLUTION = 256
_DEFAULT_GROUND_ERROR = 1.0
_DEFAULT_SCREEN_ERROR = 3.0


def register_map_3d_tools(registry: ToolRegistry):

    registry.register(Tool(
        name="configure_3d_map_view",
        danger="write",
        label=QT_TRANSLATE_NOOP("AIAgent", "Open or configure a 3D map view[ with {dem_layer}]"),
        input_schema={
            "type": "object",
            "properties": {
                "dem_layer": {"type": "string"},
                "view_index": {"type": "integer", "minimum": 0, "maximum": 1000},
                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                "vertical_exaggeration": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
                "tile_resolution": {"type": "integer", "minimum": 16, "maximum": 1024},
                "terrain_ground_error": {"type": "number", "exclusiveMinimum": 0, "maximum": 1000},
                "terrain_screen_error": {"type": "number", "minimum": 0.5, "maximum": 64},
                "heading": {"type": "number", "minimum": -360, "maximum": 360},
                "pitch": {"type": "number", "minimum": 0, "maximum": 180},
                "distance": {"type": "number", "exclusiveMinimum": 0, "maximum": 100000000},
                "center": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "crs": {"type": "string"},
                "background_color": {"type": "string", "minLength": 1, "maxLength": 40},
                "sun_azimuth": {"type": "number", "minimum": 0, "maximum": 360},
                "sun_altitude": {"type": "number", "minimum": 0, "maximum": 90},
                "shadows": {"type": "boolean"},
                "ambient_occlusion": {"type": "boolean"},
                "eye_dome_lighting": {"type": "boolean"},
                "show_terrain": {"type": "boolean"},
            },


            "x-view-raised": True,

            "x-view-at-run-end": True,


            "x-terrain-project-crs": True,
        },
        handler=_configure_3d_map_view,
        prepare=_prepare_3d,
    ))


def open_3d_views():






    views = getattr(iface, "mapCanvases3D", None)
    if callable(views):
        try:
            return list(views())
        except Exception:  # noqa: BLE001
            return None
    try:
        from qgis._3d import Qgs3DMapCanvas
        return list(iface.mainWindow().findChildren(Qgs3DMapCanvas))
    except Exception:  # noqa: BLE001
        return None


def _public_3d_api():


    create = getattr(iface, "createNewMapCanvas3D", None)
    if not callable(create) or not callable(getattr(iface, "mapCanvases3D", None)):
        return None
    try:
        from qgis._3d import QgsDemTerrainSettings, QgsFlatTerrainSettings
    except ImportError:
        return create, lambda: _XmlTerrain("dem"), lambda: _XmlTerrain("flat")
    return create, QgsDemTerrainSettings, QgsFlatTerrainSettings


def _configure_3d_map_view(args: dict) -> dict:

    api = _public_3d_api()
    if api is None:
        return tool_error(
            "This QGIS version does not expose the public 3D map-view API (QGIS 3.36 or newer is required).",
            "UNSUPPORTED_QGIS_VERSION",
            hint="map3d_qgis_version",
        )
    create, terrain_type, flat_type = api
    dem = None
    if args.get("dem_layer"):
        dem = resolve_layer(str(args["dem_layer"]))
        if dem is None:
            return tool_error(f"DEM layer {args.get('dem_layer')!r} was not found.", "LAYER_NOT_FOUND",
                              hint="map3d_dem_not_found", dem_layer=str(args["dem_layer"]))
        if not isinstance(dem, QgsRasterLayer):
            return tool_error(f"{dem.name()!r} is not a raster DEM layer.", "INVALID_ARGS",
                              hint="map3d_dem_not_raster", dem_layer=dem.name())

    views = open_3d_views()
    if views is None:
        return tool_error("QGIS could not enumerate its 3D map views.", "EXECUTION_FAILED",
                          hint="map3d_views_unavailable")


    for layer in QgsProject.instance().mapLayers().values():
        give_3d_renderer(layer)


    created = "view_index" not in args or not views
    if created:
        refused = _opengl_refusal()
        if refused:
            return tool_error(refused, "UNSUPPORTED_QGIS_VERSION", hint="map3d_opengl_refused")

        gone = next((layer for layer in QgsProject.instance().mapLayers().values() if source_gone(layer)), None)
        if gone is not None:
            return source_gone_error(gone)
        full = iface.mapCanvas().projectExtent()
        if full.isEmpty() or not full.isFinite():

            return tool_error("The project extent is empty, so QGIS opens no 3D map view.", "EXECUTION_FAILED",
                              hint="map3d_extent_empty")
    else:
        index = int(args["view_index"])
        if not 0 <= index < len(views):
            return tool_error(f"There is no 3D view {index}: {len(views)} open, numbered from 0.", "INVALID_ARGS",
                              hint="map3d_view_index_out_of_range", view_index=index, open_views=len(views))

    reprojected = None
    if dem is not None:

        try:
            surface, reprojected = _terrain_in_project_crs(dem)
        except (OSError, RuntimeError):
            return tool_error("Could not prepare the DEM in the project CRS. Use a valid raster already in that CRS.")

    if created:
        title = str(args.get("title") or "AI Agent 3D Map")
        try:
            canvas = create(title)


            for number in range(2, len(views) + 2):
                if canvas is not None:
                    break
                canvas = create(f"{title} {number}")
        except Exception as exc:  # noqa: BLE001
            return tool_error(f"QGIS could not open a 3D map view: {exc}", "EXECUTION_FAILED",
                              hint="map3d_open_failed")
        if canvas is None:
            if views:
                return tool_error("QGIS did not create a 3D map view.", "EXECUTION_FAILED",
                                  hint="map3d_views_open", open_views=len(views))
            return tool_error("QGIS did not create a 3D map view.", "EXECUTION_FAILED",
                              hint="map3d_open_failed")

        window = view3d_windows.touched(canvas, True)
    else:
        canvas = views[index]
        window = view3d_windows.touched(canvas, False)

    settings = canvas.mapSettings()
    if settings is None:
        return tool_error("The 3D map view has no map settings.", "EXECUTION_FAILED")

    kept = None if created else _terrain_of(settings)
    vertical_scale = float(args.get("vertical_exaggeration") or (kept.verticalScale() if kept else 1.0))
    tile_resolution = int(args.get("tile_resolution") or (kept.mapTileResolution() if kept
                                                           else _DEFAULT_TILE_RESOLUTION))
    ground_error = float(args.get("terrain_ground_error") or (kept.maximumGroundError() if kept
                                                              else _DEFAULT_GROUND_ERROR))
    screen_error = float(args.get("terrain_screen_error") or (kept.maximumScreenError() if kept
                                                              else _DEFAULT_SCREEN_ERROR))
    terrain_word = None
    current = _terrain_of(settings)
    wanted = (vertical_scale, tile_resolution, ground_error, screen_error)
    if dem is not None:
        terrain = terrain_type()
        terrain.setLayer(surface)
        terrain_word = f"DEM {dem.name()}"
    elif created and _project_terrain_is_flat():
        terrain = flat_type()
        terrain_word = "flat"
    elif current is not None and wanted != (current.verticalScale(), current.mapTileResolution(),
                                            current.maximumGroundError(), current.maximumScreenError()):

        terrain = current.clone()
    else:
        terrain = None
    if terrain is not None:
        terrain.setVerticalScale(vertical_scale)
        terrain.setMapTileResolution(tile_resolution)
        terrain.setMaximumGroundError(ground_error)
        terrain.setMaximumScreenError(screen_error)
        if current is not None and hasattr(terrain, "equals") and terrain.equals(current):
            terrain = None

    try:
        camera = _point_camera(canvas, settings, args, created, terrain)
    except ValueError as exc:
        return tool_error(str(exc), "INVALID_ARGS", hint="map3d_center_form")
    ground = None
    if created and camera:
        ground = ground_square(settings, camera["center"][0], camera["center"][1], camera["distance"])
    show = args.get("show_terrain")
    if (show is not None and hasattr(settings, "terrainRenderingEnabled")
            and bool(show) == settings.terrainRenderingEnabled()):
        show = None
    try:
        _scene_setters(settings, args)
    except ValueError as exc:
        return tool_error(str(exc), "INVALID_ARGS", hint="map3d_background_colour")


    edit = _scene_xml(args, (camera or {}).get("distance"))
    legacy = not hasattr(settings, "setTerrainSettings")
    shown = settings.layers()


    held = [layer.id() for layer in shown if _has_3d_renderer(layer)] if created else []
    if held:
        settings.setLayers([layer for layer in shown if layer.id() not in held])
    waits = _rebuild_when_idle(canvas, ground, terrain, None if show is None else bool(show),
                               edit if legacy else None, held)
    if edit is not None and not legacy:
        _through_xml(settings, edit)
    scene = _scene_facts(settings) if any(args.get(key) is not None for key in _SCENE_KEYS) else None
    if scene and "scene" in waits:
        scene.update({key: bool(args[key]) for key in ("shadows", "ambient_occlusion") if args.get(key) is not None})

    moved = style_3d.refloat_labels(shown) if _annotations_3d() else []

    current_views = open_3d_views()
    current = _terrain_of(settings)
    result = {
        "created": created,
        "terrain": terrain_word or (f"kept ({current.type()})" if current is not None else "kept"),
        "vertical_exaggeration": vertical_scale,
        "tile_resolution": tile_resolution,
        "terrain_ground_error": ground_error,
        "terrain_screen_error": screen_error,
        "open_3d_views": len(current_views) if current_views is not None else None,
        "view": _view_facts(canvas, current_views, window),
        "layers_3d": [layer.name() for layer in shown if _has_3d_renderer(layer)][:20],
        "ground_layers": _ground_layers(settings)[:20],
    }
    if result["view"].get("name"):
        result["object"] = {"kind": "view3d", "name": result["view"]["name"]}
    if hasattr(settings, "terrainRenderingEnabled"):
        result["terrain_shown"] = settings.terrainRenderingEnabled() if show is None else bool(show)
    flat = [layer.name() for layer in shown if layer is not None and hasattr(layer, "labelsEnabled")
            and layer.labelsEnabled()]
    if flat:

        result["labels_on_2d_map_only"] = flat[:20]
    in_view = {layer.id() for layer in shown if layer is not None}
    hidden = [layer.name() for layer in QgsProject.instance().mapLayers().values()
              if _has_3d_renderer(layer) and layer.id() not in in_view]
    if hidden:

        result["hidden_3d_layers"] = hidden[:20]
    if camera:
        result["camera"] = camera
    if ground is not None:

        result["ground_km"] = round(ground.width() / 1000.0, 1 if ground.width() >= 1000.0 else 2)
    if reprojected:

        result["terrain_reprojected"] = reprojected
    if waits:

        result["applied_after_load"] = waits
    if scene:
        result["scene"] = scene
    if moved:

        result["labels_3d_moved"] = moved
    return result


def _annotations_3d() -> bool:

    try:
        from qgis._3d import QgsAnnotationLayer3DRenderer  # noqa: F401
    except ImportError:
        return False
    return True


_OPENGL_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                              "opengl_probe_worker.py")
_OPENGL_CHILD_S = 20.0
_PROBES: dict[str, tuple[tuple[str, ...], dict | None]] = {}


def _opengl_args(wanted) -> tuple[str, ...]:
    numbers = [wanted.majorVersion(), wanted.minorVersion(), wanted.profile(), wanted.renderableType(),
               wanted.depthBufferSize(), wanted.stencilBufferSize(), wanted.samples()]
    return tuple(str(int(getattr(value, "value", value))) for value in numbers)


def _probe_failed(settings) -> bool:
    from ..core.settings import GROUP

    return settings.value(f"{GROUP}/openglProbeDiedOn", "", type=str) == Qgis.version()


def _prepare_3d(args: dict):

    from ..core.host_platform import IS_WINDOWS

    walk = _both(_prepare_terrain(args), _prepare_point_cloud_octrees(args))
    if not IS_WINDOWS or ("view_index" in args and open_3d_views()):
        return walk
    from qgis.core import QgsSettings
    from qgis.PyQt.QtGui import QSurfaceFormat

    if _probe_failed(QgsSettings()):
        return None
    argv = _opengl_args(QSurfaceFormat.defaultFormat())
    caller = background.current_call()
    if not caller:
        return walk

    def work():
        answer = _opengl_in_child(argv)
        walked = None
        if (walk and answer and answer.get("created")
                and (answer.get("major", 0), answer.get("minor", 0)) >= (3, 3)):
            try:
                walked = walk()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"3D point cloud preparation failed: {exc}")

        def finish():
            _PROBES[caller] = (argv, answer)
            return walked() if walked else None

        def release():
            _PROBES.pop(caller, None)
            if walked is not None:
                getattr(walked, "release", lambda: None)()

        finish.release = release
        return finish

    return work


def _both(first, second):

    if first is None or second is None:
        return first or second

    def work():
        finishes = []
        for each in (first, second):
            try:
                finishes.append(each())
            except Exception as exc:  # noqa: BLE001
                log_warning(f"3D view preparation failed: {exc}")

        def finish():
            notes: dict = {}
            for each in finishes:
                notes.update((each() if each is not None else None) or {})
            return notes

        def release():
            for each in finishes:
                getattr(each, "release", lambda: None)()

        finish.release = release
        return finish

    return work



_TERRAINS: dict[str, tuple] = {}


def _prepare_terrain(args: dict):


    dem = resolve_layer(str(args["dem_layer"])) if args.get("dem_layer") else None
    caller = background.current_call()
    if not caller or not isinstance(dem, QgsRasterLayer) or _public_3d_api() is None:
        return None
    try:
        plan = _terrain_plan(dem)
    except RuntimeError:
        return None
    if isinstance(plan, tuple):
        return None
    key = (dem.id(), QgsProject.instance().crs())

    def work():
        _write_terrain(plan)

        def finish():
            _TERRAINS[caller] = (*key, plan)

        def release():
            _TERRAINS.pop(caller, None)
            if not plan.get("used"):
                _drop_terrain(plan)

        finish.release = release
        return finish

    return work


def _opengl_refusal() -> str | None:










    from qgis.core import QgsSettings
    from qgis.PyQt.QtGui import QSurfaceFormat

    from ..core.host_platform import IS_WINDOWS
    from ..core.settings import GROUP

    died_key = f"{GROUP}/openglProbeDiedOn"
    settings = QgsSettings()
    if _probe_failed(settings):
        return ("Checking OpenGL closed QGIS or its check process on this machine before, so no 3D view is "
                "opened: one would close QGIS the same way. Another QGIS version is checked again.")
    wanted = QSurfaceFormat.defaultFormat()
    if IS_WINDOWS:
        prepared = _PROBES.pop(background.current_call(), None)
        if not prepared:
            return ("Retry with configure_3d_map_view as a separate tool call outside execute_code. "
                    "Opening a Windows view needs its own background OpenGL check.")
        if prepared[0] != _opengl_args(wanted) or prepared[1] is None:
            return ("The separate Windows OpenGL check could not finish safely. Retry opening the view. "
                    "No graphics driver check was run inside QGIS.")
        answer = prepared[1]
        if answer.get("died"):
            settings.setValue(died_key, Qgis.version())
            return (f"Creating an OpenGL context closed a separate check process ({answer['died']}), so no 3D view "
                    "is opened: one would close QGIS the same way. Another QGIS version is checked again.")
    else:
        settings.setValue(died_key, Qgis.version())
        settings.sync()
        answer = _opengl_here(wanted)
        settings.remove(died_key)
    if not answer.get("created"):
        return "This machine gives QGIS no OpenGL context, and a 3D view draws through one."
    version = (answer.get("major", 0), answer.get("minor", 0))
    if version < (3, 3):
        return (f"This machine's OpenGL is {version[0]}.{version[1]}; QGIS's 3D views need 3.3 or newer, and a "
                "view opened on less crashes QGIS.")
    return None


def _opengl_here(wanted) -> dict:
    from qgis.PyQt.QtGui import QOpenGLContext

    context = QOpenGLContext()
    context.setFormat(wanted)
    created = context.create()
    found = context.format()
    return {"created": created, "major": found.majorVersion(), "minor": found.minorVersion()}


def _opengl_in_child(argv: tuple[str, ...]) -> dict | None:


    import json
    import subprocess  # nosec B404
    import time

    from ..core.host_platform import remove_tree
    from ..core.policy import create_managed_temp_dir
    from .child_python import environment, exit_name, python_for_child, start_refused

    python = python_for_child()
    if not python or not os.path.isfile(_OPENGL_WORKER):
        return None
    work = create_managed_temp_dir("opengl-")
    log_path = os.path.join(work, "probe.log")
    try:
        with open(log_path, "wb") as log_handle:
            try:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", _OPENGL_WORKER, *argv], cwd=work, env=environment(python, work),
                    stdin=subprocess.DEVNULL, stdout=log_handle, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                start_refused(exc)
                return None
            started, hung = time.monotonic(), False
            while process.poll() is None:
                if time.monotonic() - started > _OPENGL_CHILD_S:
                    process.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired):

                        process.wait(timeout=5)
                    hung = True
                    break
                time.sleep(0.05)
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
        if "creating" not in lines:

            return None
        if hung:
            return {"died": f"no answer in {int(_OPENGL_CHILD_S)} s"}
        name = exit_name(process.returncode)
        if name:
            return {"died": name}
        line = next((row for row in reversed(lines) if row.startswith("{")), "")
        try:
            return json.loads(line)
        except ValueError:
            return None
    finally:
        remove_tree(work)


def _terrain_in_project_crs(dem):










    plan = _terrain_plan(dem)
    if isinstance(plan, tuple):
        return plan
    target = QgsProject.instance().crs()
    ready = _TERRAINS.pop(background.current_call(), None)
    if ready is not None and ready[:2] == (dem.id(), target):
        plan = ready[2]
    else:
        if ready is not None:
            _drop_terrain(ready[2])
        _write_terrain(plan)
    plan["used"], path = True, plan["path"]
    layer = QgsRasterLayer(path, f"{dem.name()} (3D terrain, {target.authid() or 'project CRS'})", "gdal")
    if not layer.isValid() or layer.crs() != target:
        layer = None
        _drop_terrain(plan)
        raise RuntimeError("The warped VRT did not open in the project CRS")
    layer.setCustomProperty("terralab/terrain_of", dem.id())
    QgsProject.instance().addMapLayer(layer, False)
    return layer, {"from": dem.crs().authid() or dem.crs().description(), "to": target.authid(), "file": path}


def _terrain_plan(dem):


    target = QgsProject.instance().crs()
    if not target.isValid() or not dem.isValid() or not dem.crs().isValid() or dem.dataProvider() is None:
        raise RuntimeError("Missing DEM data or CRS")
    if dem.crs() == target:
        return dem, None
    for layer in QgsProject.instance().mapLayers().values():
        if (layer.customProperty("terralab/terrain_of") == dem.id() and layer.isValid()
                and isinstance(layer, QgsRasterLayer) and layer.crs() == target):
            return layer, {"from": dem.crs().authid() or dem.crs().description(), "to": target.authid(),
                           "file": layer.source(), "reused": True}


    folder = output_paths.default_folder()
    if not security.fits_path(os.path.join(folder, "terrain-xxxxxxxx", "dem.base.vrt.aux.xml")):
        folder = output_paths.exports_folder()
    return {"folder": folder, "source": dem.dataProvider().dataSourceUri(),
            "wkt": target.toWkt(enum_value((Qgis, "CrsWktVariant.PreferredGdal"),
                                           (QgsCoordinateReferenceSystem, "WKT_PREFERRED_GDAL")))}


def _write_terrain(plan: dict) -> None:

    from osgeo import gdal

    os.makedirs(plan["folder"], exist_ok=True)
    directory = tempfile.mkdtemp(prefix="terrain-", dir=plan["folder"])
    plan["path"] = os.path.join(directory, "dem.vrt")
    try:
        read = _with_virtual_overviews(gdal, plan["source"], os.path.join(directory, "dem.base.vrt"))
        warped = gdal.Warp(plan["path"], read, format="VRT", dstSRS=plan["wkt"], resampleAlg="bilinear")
        if warped is None:
            raise RuntimeError("DEM reprojection failed")
        _write_statistics(gdal, plan["source"], read, warped)
        warped = None
    except (OSError, RuntimeError):
        _drop_terrain(plan)
        raise


def _write_statistics(gdal, source: str, read: str, warped) -> None:



    try:
        opened = gdal.Open(read)
        shrink = max(1.0, max(opened.RasterXSize, opened.RasterYSize) / 512)
        small = gdal.Translate("", opened, format="MEM", bandList=[1], width=max(1, int(opened.RasterXSize / shrink)),
                               height=max(1, int(opened.RasterYSize / shrink)))
        found = small.GetRasterBand(1).ComputeStatistics(False)
        if found and found[1] > found[0]:
            warped.GetRasterBand(1).SetStatistics(*found)
        small = opened = None
    except (RuntimeError, AttributeError) as exc:
        log_warning(f"Terrain statistics not stored: {exc}")


def _drop_terrain(plan: dict) -> None:
    from ..core.host_platform import remove_quietly

    directory = os.path.dirname(plan["path"])
    for name in ("dem.vrt", "dem.base.vrt"):
        remove_quietly(os.path.join(directory, name))
        remove_quietly(os.path.join(directory, name + ".aux.xml"))
    with contextlib.suppress(OSError):
        os.rmdir(directory)


def _with_virtual_overviews(gdal, source: str, base: str) -> str:




    try:
        opened = gdal.Open(source)
    except RuntimeError:
        return source
    if opened is None or opened.RasterCount < 1:
        return source
    band = opened.GetRasterBand(1)
    if band is None or band.GetOverviewCount() > 0:
        return source
    side = max(opened.RasterXSize, opened.RasterYSize)
    opened = None
    factors, factor = [], 2
    while side // factor >= 256:
        factors.append(str(factor))
        factor *= 2
    if not factors:
        return source
    try:
        vrt = gdal.BuildVRT(base, [source])
    except RuntimeError:
        return source
    if vrt is None:
        return source
    vrt = None
    with open(base, encoding="utf-8") as handle:
        text = handle.read()
    listed = " ".join(factors)
    text = text.replace("</VRTDataset>", f'  <OverviewList resampling="nearest">{listed}</OverviewList>\n</VRTDataset>')
    with open(base, "w", encoding="utf-8") as handle:
        handle.write(text)
    return base


def _project_terrain_is_flat() -> bool:

    provider = QgsProject.instance().elevationProperties().terrainProvider()
    return provider is None or provider.type() == "flat"


def _ground_layers(settings) -> list:



    layers = settings.layers()
    themes = settings.mapThemeCollection() if hasattr(settings, "mapThemeCollection") else None
    theme = settings.terrainMapTheme() if hasattr(settings, "terrainMapTheme") else ""
    if theme and themes is not None and themes.hasMapTheme(theme):
        layers = themes.mapThemeVisibleLayers(theme)
    notes = QgsProject.instance().mainAnnotationLayer()
    return [layer.name() for layer in layers
            if layer is not None and layer is not notes and not _has_3d_renderer(layer)]


def _has_3d_renderer(layer) -> bool:
    return layer is not None and hasattr(layer, "renderer3D") and layer.renderer3D() is not None


def _main_map_view(settings):

    main = iface.mapCanvas() if iface is not None else None
    if main is None:
        return None
    extent = main.extent()
    try:
        transform = QgsCoordinateTransform(main.mapSettings().destinationCrs(), settings.crs(), QgsProject.instance())
        extent = transform.transformBoundingBox(extent)
    except Exception:  # noqa: BLE001
        return None
    if extent.isEmpty() or not extent.isFinite():
        return None
    return extent.center().x(), extent.center().y(), max(extent.width(), extent.height()) * 1.2


def _prepare_point_cloud_octrees(args: dict):











    from qgis.core import QgsPointCloudLayer, QgsRectangle

    project = QgsProject.instance()
    remote = [layer for layer in project.mapLayers().values()
              if isinstance(layer, QgsPointCloudLayer) and layer.isValid()
              and str(layer.source()).lower().startswith(("http://", "https://", "/vsicurl"))]
    if not remote:
        return None
    try:
        if args.get("center") is not None:
            x, y = _view_point(args["center"], args.get("crs"), project.crs())
        else:
            middle = iface.mapCanvas().extent().center()
            x, y = middle.x(), middle.y()
        half = float(args.get("distance") or 0) or max(iface.mapCanvas().extent().width(),
                                                         iface.mapCanvas().extent().height()) / 2
    except (ValueError, AttributeError, RuntimeError):
        return None
    half = half if project.crs().isGeographic() else min(max(half, 500.0), 5000.0)
    around = QgsRectangle(x - half, y - half, x + half, y + half)
    walks = []
    for layer in remote:
        try:
            box = QgsCoordinateTransform(project.crs(), layer.crs(), project).transformBoundingBox(around)
        except QgsCsException:
            continue
        walks.append((layer.name(), layer.index(), box))
    if not walks:
        return None

    def work():
        import time

        cancel = current_cancel_check()
        started, nodes = time.monotonic(), 0
        for _name, index, box in walks:
            stack = [(index.root(), 0)]
            while stack and time.monotonic() - started < _OCTREE_BUDGET_S and not (cancel and cancel()):
                node_id, depth = stack.pop()
                node = index.getNode(node_id)
                nodes += 1
                if depth >= _OCTREE_DEPTH:
                    continue
                for child in node.children():
                    b = index.getNode(child).bounds()
                    if b.xMaximum() >= box.xMinimum() and b.xMinimum() <= box.xMaximum() \
                            and b.yMaximum() >= box.yMinimum() and b.yMinimum() <= box.yMaximum():
                        stack.append((child, depth + 1))
        seconds = round(time.monotonic() - started, 1)

        def finish() -> dict:
            return {"point_cloud_octree_read": {"layers": [name for name, _i, _b in walks], "nodes": nodes,
                                                "seconds": seconds}}

        return finish

    return work


def _view_point(center, crs_text, view_crs):

    try:
        x, y = float(center[0]), float(center[1])
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"center {center!r} is not [x, y].") from None
    source = QgsCoordinateReferenceSystem(str(crs_text)) if crs_text else QgsProject.instance().crs()
    if not source.isValid():
        raise ValueError(f"crs {crs_text!r} is not a CRS QGIS knows.")
    if source == view_crs:
        return x, y
    try:
        point = QgsCoordinateTransform(source, view_crs, QgsProject.instance()).transform(QgsPointXY(x, y))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"center {center!r} does not transform from {source.authid()} to the view's "
                         f"{view_crs.authid()}: {exc}") from None
    return point.x(), point.y()


def _ground_height(settings, x, y, terrain=None) -> float:

    terrain = terrain or _terrain_of(settings)
    offset = float(terrain.elevationOffset()) if hasattr(terrain, "elevationOffset") else 0.0
    layer = terrain.layer() if hasattr(terrain, "layer") else None
    if not isinstance(layer, QgsRasterLayer):
        return offset
    try:
        point = QgsCoordinateTransform(settings.crs(), layer.crs(), QgsProject.instance()).transform(QgsPointXY(x, y))
        value, found = layer.dataProvider().sample(point, 1)
    except Exception:  # noqa: BLE001
        return offset
    return float(value) * float(terrain.verticalScale()) + offset if found else offset



_HEIGHT_SAMPLE = 200


def _content_height(settings, x, y, distance) -> float | None:




    from qgis.core import QgsRectangle, QgsWkbTypes

    lows, highs = [], []
    around = QgsRectangle(x - distance, y - distance, x + distance, y + distance)
    for layer in settings.layers():
        if not _has_3d_renderer(layer) or not hasattr(layer, "wkbType") or not QgsWkbTypes.hasZ(layer.wkbType()):
            continue
        if source_gone(layer):
            continue
        _, symbols = style_3d.kept_renderer(layer)
        if symbols and all(symbol.altitudeClamping() == Qgis.AltitudeClamping.Terrain for symbol in symbols):


            continue
        box = None
        with contextlib.suppress(Exception):
            box = QgsCoordinateTransform(layer.crs(), settings.crs(), QgsProject.instance()).transformBoundingBox(
                layer.extent())
        if box is None or not box.intersects(around):
            continue
        span = _z_span(layer)
        if span is not None:
            lows.append(span[0])
            highs.append(span[1])
    return (min(lows) + max(highs)) / 2.0 if lows else None


def _z_span(layer):

    import math

    from qgis.core import QgsFeatureRequest

    box = layer.extent3D() if hasattr(layer, "extent3D") and not source_gone(layer) else None
    if box is not None and math.isfinite(box.zMinimum()) and math.isfinite(box.zMaximum()):
        return box.zMinimum(), box.zMaximum()
    if layer.providerType() not in ("memory", "ogr", "spatialite"):
        return None
    zs = []
    request = QgsFeatureRequest().setNoAttributes().setLimit(_HEIGHT_SAMPLE)
    for feature in layer.getFeatures(request):
        geometry = feature.geometry()
        if geometry.isNull():
            continue
        zs.extend(vertex.z() for vertex in geometry.vertices() if math.isfinite(vertex.z()))
    return (min(zs), max(zs)) if zs else None


def _looked_at(controller, settings):


    if hasattr(controller, "lookingAtMapPoint"):
        return controller.lookingAtMapPoint()
    return settings.worldToMapCoordinates(controller.lookingAtPoint())


def _point_camera(canvas, settings, args: dict, created: bool, terrain=None) -> dict | None:




    controller = canvas.cameraController() if hasattr(canvas, "cameraController") else None
    if controller is None:
        return None
    pose = controller.cameraPose()
    at = _looked_at(controller, settings)
    x, y, z = at.x(), at.y(), at.z()
    distance, pitch, heading = pose.distanceFromCenterPoint(), pose.pitchAngle(), pose.headingAngle()
    moved = False
    framed = _main_map_view(settings) if created else None
    if framed is not None:
        (x, y, distance), pitch, heading, z, moved = framed, 45.0, 0.0, None, True
    if args.get("center") is not None:
        (x, y), z, moved = _view_point(args["center"], args.get("crs"), settings.crs()), None, True
    for key in ("distance", "pitch", "heading"):
        if args.get(key) is not None:
            moved = True
    if moved:
        distance = float(args["distance"]) if args.get("distance") is not None else distance
        pitch = float(args["pitch"]) if args.get("pitch") is not None else pitch
        heading = float(args["heading"]) % 360.0 if args.get("heading") is not None else heading
        if z is None:
            z = _content_height(settings, x, y, distance)
        if z is None:
            z = _ground_height(settings, x, y, terrain)
    if moved:
        look = getattr(controller, "setLookingAtMapPoint", None)
        if look is not None:
            look(QgsVector3D(x, y, z), float(distance), float(pitch), float(heading))
        else:
            controller.setLookingAtPoint(settings.mapToWorldCoordinates(QgsVector3D(x, y, z)),
                                         float(distance), float(pitch), float(heading))
    pose, at = controller.cameraPose(), _looked_at(controller, settings)
    return {"heading": round(pose.headingAngle() % 360.0, 1), "pitch": round(pose.pitchAngle(), 1),
            "distance": round(pose.distanceFromCenterPoint(), 1),
            "center": [round(at.x(), 2), round(at.y(), 2)], "crs": settings.crs().authid()}




_GROUND_DISTANCES = 5.0


def _content_reach(settings, x: float, y: float) -> float:

    terrain = _terrain_of(settings)
    layers = [layer for layer in settings.layers() if _has_3d_renderer(layer) and not source_gone(layer)]
    dem = terrain.layer() if hasattr(terrain, "layer") else None
    if dem is not None:
        layers.append(dem)
    reach = 0.0
    for layer in layers:
        box = None
        with contextlib.suppress(Exception):
            box = QgsCoordinateTransform(layer.crs(), settings.crs(), QgsProject.instance()).transformBoundingBox(
                layer.extent())
        if box is not None and box.isFinite() and not box.isEmpty():
            reach = max(reach, abs(box.xMinimum() - x), abs(box.xMaximum() - x),
                        abs(box.yMinimum() - y), abs(box.yMaximum() - y))
    return reach


def ground_square(settings, x: float, y: float, distance: float):






    from qgis.core import QgsRectangle

    extent = settings.extent()
    reach = _content_reach(settings, x, y)
    half = max(reach, distance) if reach else _GROUND_DISTANCES * distance
    if extent.isFinite() and not extent.isEmpty():
        half = min(half, max(abs(extent.xMinimum() - x), abs(extent.xMaximum() - x),
                             abs(extent.yMinimum() - y), abs(extent.yMaximum() - y)))


    half = max(half, distance)
    if not half > 0:
        return None
    return QgsRectangle(x - half, y - half, x + half, y + half)


def _rebuild_when_idle(canvas, ground, terrain, show_terrain=None, scene_xml=None, held=()) -> list:
















    if ground is None and terrain is None and show_terrain is None and scene_xml is None and not held:
        return []
    settings = canvas.mapSettings()
    scene = canvas.scene() if hasattr(canvas, "scene") else None
    pending = getattr(scene, "totalPendingJobsCount", None)
    source = terrain.layer() if hasattr(terrain, "layer") else None
    source_id = source.id() if source is not None else None

    def apply() -> None:
        if ground is not None:
            settings.setExtent(ground)


        available = source_id is None or (
            QgsProject.instance().mapLayer(source_id) is source and source.isValid()
        )
        if available and (terrain is not None or scene_xml is not None):
            if hasattr(settings, "setTerrainSettings"):
                settings.setTerrainSettings(terrain)
            else:
                (terrain or _XmlTerrain.of(settings)).write(settings, scene_xml)


            layers = settings.layers()
            settings.setLayers([layer for layer in layers if not _has_3d_renderer(layer)])
            settings.setLayers(layers)
        if show_terrain is not None:
            settings.setTerrainRenderingEnabled(show_terrain)
        if held:
            layers = settings.layers()
            back = [QgsProject.instance().mapLayer(layer_id) for layer_id in held]
            settings.setLayers(layers + [layer for layer in back if layer is not None and layer not in layers])

    if scene is None or not callable(pending) or pending() == 0:
        apply()
        return []
    _IdleRebuild(canvas, scene, settings, apply)
    return [name for name, value in (("ground", ground), ("terrain", terrain), ("show_terrain", show_terrain),
                                     ("scene", scene_xml), ("layers_3d", held or None)) if value is not None]


class _IdleRebuild:


    def __init__(self, canvas, scene, settings, apply):
        self.canvas, self.scene, self.settings, self.apply = canvas, scene, settings, apply
        scene.setProperty("terralabWaiting3D", [*(scene.property("terralabWaiting3D") or []), self])
        scene.totalPendingJobsCountChanged.connect(self.check)

    def check(self, *_args) -> None:
        from qgis.PyQt.QtCore import QTimer

        if self.apply is not None and not qt_deleted(self.scene) and self.scene.totalPendingJobsCount() == 0:

            QTimer.singleShot(0, self.settle)

    def settle(self) -> None:
        scene = self.scene
        if self.apply is None or qt_deleted(scene) or scene.totalPendingJobsCount() != 0:
            return
        apply, self.apply = self.apply, None
        scene.totalPendingJobsCountChanged.disconnect(self.check)
        waiting = scene.property("terralabWaiting3D") or []
        scene.setProperty("terralabWaiting3D", [entry for entry in waiting if entry is not self])
        if (not qt_deleted(self.canvas) and not qt_deleted(self.settings)
                and self.canvas.scene() is scene and self.canvas.mapSettings() is self.settings):
            apply()


def _terrain_of(settings):

    if hasattr(settings, "terrainSettings"):
        return settings.terrainSettings()
    return _XmlTerrain.of(settings)


def _xml_context():
    from qgis.core import QgsReadWriteContext

    context = QgsReadWriteContext()
    context.setPathResolver(QgsProject.instance().pathResolver())
    return context


def _view_xml(settings, context=None):




    from qgis.PyQt.QtXml import QDomDocument

    document = QDomDocument()
    return document, settings.writeXml(document, context if context is not None else _xml_context())


def _exact_place(settings, element) -> None:


    origin = settings.origin()
    node = element.firstChildElement("origin")
    for axis, value in (("x", origin.x()), ("y", origin.y()), ("z", origin.z())):
        node.setAttribute(axis, repr(float(value)))
    extent = settings.extent()
    node = element.firstChildElement("extent")
    if not node.isNull():
        for key, value in (("xMin", extent.xMinimum()), ("yMin", extent.yMinimum()), ("xMax", extent.xMaximum()),
                           ("yMax", extent.yMaximum())):
            node.setAttribute(key, repr(float(value)))


class _XmlTerrain:







    _VALUES = (("exaggeration", "_scale"), ("texture-size", "_tiles"), ("max-ground-error", "_ground"),
               ("max-terrain-error", "_screen"))

    def __init__(self, kind: str, layer=None, scale=1.0, tiles=_DEFAULT_TILE_RESOLUTION,
                 ground=_DEFAULT_GROUND_ERROR, screen=_DEFAULT_SCREEN_ERROR, offset=0.0):
        self._kind, self._layer, self._offset = kind, layer, float(offset)
        self._scale, self._tiles, self._ground, self._screen = float(scale), int(tiles), float(ground), float(screen)

    @classmethod
    def of(cls, settings) -> _XmlTerrain:
        _document, element = _view_xml(settings)
        node = element.firstChildElement("terrain")
        generator = node.firstChildElement("generator")
        kind = generator.attribute("type") or "flat"
        layer = QgsProject.instance().mapLayer(generator.attribute("layer")) if kind == "dem" else None
        return cls(kind, layer, settings.terrainVerticalScale(), settings.mapTileResolution(),
                   settings.maxTerrainGroundError(), settings.maxTerrainScreenError(),
                   settings.terrainElevationOffset())

    def type(self) -> str:
        return self._kind

    def layer(self):
        return self._layer

    def setLayer(self, layer) -> None:
        self._layer = layer

    def verticalScale(self) -> float:
        return self._scale

    def setVerticalScale(self, value) -> None:
        self._scale = float(value)

    def mapTileResolution(self) -> int:
        return self._tiles

    def setMapTileResolution(self, value) -> None:
        self._tiles = int(value)

    def maximumGroundError(self) -> float:
        return self._ground

    def setMaximumGroundError(self, value) -> None:
        self._ground = float(value)

    def maximumScreenError(self) -> float:
        return self._screen

    def setMaximumScreenError(self, value) -> None:
        self._screen = float(value)

    def elevationOffset(self) -> float:
        return self._offset

    def clone(self) -> _XmlTerrain:
        return _XmlTerrain(self._kind, self._layer, self._scale, self._tiles, self._ground, self._screen, self._offset)

    def equals(self, other) -> bool:
        def key(terrain):
            layer = terrain.layer()
            return (terrain.type(), layer.id() if layer is not None else "", terrain.verticalScale(),
                    terrain.mapTileResolution(), terrain.maximumGroundError(), terrain.maximumScreenError())
        return isinstance(other, _XmlTerrain) and key(self) == key(other)

    def write(self, settings, edit=None) -> None:

        context = _xml_context()
        _document, element = _view_xml(settings, context)
        node = element.firstChildElement("terrain")
        for name, attribute in self._VALUES:
            value = getattr(self, attribute)
            node.setAttribute(name, str(value) if isinstance(value, int) else repr(value))
        generator = node.firstChildElement("generator")
        generator.setAttribute("type", self._kind)
        if self._kind == "dem" and self._layer is not None:
            generator.setAttribute("layer", self._layer.id())

            for name, default in (("resolution", "16"), ("skirt-height", "10")):
                if not generator.attribute(name):
                    generator.setAttribute(name, default)
        if edit is not None:
            edit(settings, element)
        _exact_place(settings, element)
        settings.readXml(element, context)
        settings.resolveReferences(QgsProject.instance())


def _view_facts(canvas, views, window) -> dict:


    facts = {"index": next((i for i, view in enumerate(views or []) if view is canvas), None),
             "docked": window is None and canvas.parent() is not None}
    if window is not None:
        facts["name"] = canvas.parent().title()
        facts["window"] = window
    return facts


_SCENE_KEYS = ("background_color", "sun_azimuth", "sun_altitude", "shadows", "ambient_occlusion", "eye_dome_lighting")

_SUN = (315.0, 45.0)


def _directional(light) -> bool:
    from qgis.core import Qgis

    return light.type() == Qgis.LightSourceType.Directional


def _sun_angles(light) -> tuple[float, float]:

    import math

    from qgis._3d import QgsDirectionalLightSettings
    from qgis.PyQt import sip


    d = sip.cast(light, QgsDirectionalLightSettings).direction()
    flat = math.hypot(d.x(), d.y())
    azimuth = 0.0 if flat == 0 else math.degrees(math.atan2(-d.x(), -d.y())) % 360.0
    return round(azimuth, 1), round(math.degrees(math.atan2(-d.z(), flat)), 1)


def _scene_setters(settings, args: dict) -> None:

    import math

    from qgis.PyQt.QtGui import QColor

    if args.get("background_color") is not None:
        colour = QColor(str(args["background_color"]))
        if not colour.isValid():
            raise ValueError(f"background_color {args['background_color']!r} is not a colour.")
        settings.setBackgroundColor(colour)
    if args.get("eye_dome_lighting") is not None:
        settings.setEyeDomeLightingEnabled(bool(args["eye_dome_lighting"]))
    lights = list(settings.lightSources())
    suns = [light for light in lights if _directional(light)]
    placed = args.get("sun_azimuth") is not None or args.get("sun_altitude") is not None
    if placed or (args.get("shadows") and not suns):
        from qgis._3d import QgsDirectionalLightSettings

        old = _sun_angles(suns[0]) if suns else _SUN
        azimuth = float(args["sun_azimuth"]) if args.get("sun_azimuth") is not None else old[0]
        altitude = float(args["sun_altitude"]) if args.get("sun_altitude") is not None else old[1]
        flat = math.cos(math.radians(altitude))
        sun = QgsDirectionalLightSettings()
        sun.setDirection(QgsVector3D(-flat * math.sin(math.radians(azimuth)), -flat * math.cos(math.radians(azimuth)),
                                     -math.sin(math.radians(altitude))))

        settings.setLightSources([light.clone() for light in lights if not _directional(light)] + [sun])


def _scene_xml(args: dict, camera_distance=None):






    if args.get("shadows") is None and args.get("ambient_occlusion") is None:
        return None

    def edit(settings, element) -> None:
        if args.get("shadows") is not None:
            shadows = element.firstChildElement("shadow-rendering")
            shadows.setAttribute("shadow-rendering-enabled", "1" if args["shadows"] else "0")
            directional = [light for light in settings.lightSources() if _directional(light)]
            if directional:
                shadows.setAttribute("selected-directional-light", "0")
                if hasattr(directional[0], "id"):
                    shadows.setAttribute("light-source", directional[0].id())
            extent = settings.extent()


            size = min(max(extent.width(), extent.height()), 10000.0) if not extent.isEmpty() else 0.0
            reach = int(max(1500.0, float(camera_distance) * 2.0 if camera_distance else size * 2.0))
            shadows.setAttribute("max-shadow-rendering-distance", str(reach))
        if args.get("ambient_occlusion") is not None:
            element.firstChildElement("screen-space-ambient-occlusion").setAttribute(
                "enabled", "1" if args["ambient_occlusion"] else "0")

    return edit


def _through_xml(settings, edit) -> None:

    context = _xml_context()
    _document, element = _view_xml(settings, context)
    edit(settings, element)
    _exact_place(settings, element)



    terrain = element.firstChildElement("terrain")
    generator = terrain.firstChildElement("generator")
    if not generator.isNull():
        terrain.removeChild(generator)
    layers = settings.layers()
    settings.readXml(element, context)




    settings.setLayers(layers)
    settings.shadowSettingsChanged.emit()
    settings.ambientOcclusionSettingsChanged.emit()
    settings.lightSourcesChanged.emit()


def _scene_facts(settings) -> dict:
    from qgis.core import QgsReadWriteContext

    _document, element = _view_xml(settings, QgsReadWriteContext())
    suns = [light for light in settings.lightSources() if _directional(light)]
    facts = {"background_color": settings.backgroundColor().name(),
             "shadows": element.firstChildElement("shadow-rendering").attribute("shadow-rendering-enabled") == "1",
             "ambient_occlusion":
                 element.firstChildElement("screen-space-ambient-occlusion").attribute("enabled") == "1",
             "eye_dome_lighting": bool(settings.eyeDomeLightingEnabled())}
    if facts["shadows"]:
        facts["shadow_reach_m"] = int(element.firstChildElement("shadow-rendering").attribute(
            "max-shadow-rendering-distance") or 0)
    if suns:
        facts["sun"] = dict(zip(("azimuth", "altitude"), _sun_angles(suns[0])))
    return facts
