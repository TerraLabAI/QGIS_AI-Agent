# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import tempfile
import threading
import time
import uuid

from qgis.core import QgsLayerMetadata, QgsProject, QgsTask, QgsVectorLayer
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QBuffer, QByteArray, QCoreApplication, QIODevice
from qgis.PyQt.QtGui import QImage, QImageWriter

from ..api.terralab_client import REQUEST_TOO_LARGE, TerraLabClient
from ..core import layer_order, net_state, telemetry
from ..core import telemetry_events as ev
from ..core.background import KeptThreadPool, run_on_main_thread
from ..core.host_platform import plugin_version, remove_quietly
from ..core.logger import log_warning
from ..core.net_hosts import retry_after_seconds
from ..core.output_paths import exports_folder
from ..core.qt_compat import enum_member
from ..core.tool_registry import tool_error
from . import capture, masks, seg_live, seg_shapes
from .client import _cancel_sleep
from .grid import ImageGrid

GROUP = QT_TRANSLATE_NOOP("AIAgent", "Detected objects")
SEG_MARK = "terralab/ai_segmentation"

TILE_FILTERS_VERSION = 1
MAX_MASKS = 200
REFUSALS = {"NOT_ENABLED": "seg_not_enabled", "WRONG_PRODUCT": "seg_not_enabled",
            "RATE_LIMITED": "seg_rate_limited", "BACKEND_UNAVAILABLE": "seg_rate_limited",
            "DETECTION_EXHAUSTED": "seg_detection_exhausted"}


_TRANSIENT = ("SEG_FAILED", "NETWORK_ERROR", "TIMEOUT", "SERVER_ERROR", "QUOTA_CHECK_FAILED", "BODY_UNREADABLE")

_BUSY = ("RATE_LIMITED", "BACKEND_UNAVAILABLE")
_BUSY_BUDGET_S = 300.0

_ENDS_RUN = ("NOT_ENABLED", "WRONG_PRODUCT", "DETECTION_EXHAUSTED", "RUN_CROPS_EXCEEDED", "RUN_CLOSED",
             "INVALID_INPUT")
_LIVE_EVERY_S = 1.0

_AHEAD = 4


def _tr(text: str) -> str:
    return QCoreApplication.translate("AIAgent", text)


def refusal(answer: dict, fallback: str = "The detection failed.") -> dict:
    code = str(answer.get("code") or "SEG_FAILED")
    hint = REFUSALS.get(code, "seg_failed")
    if code == "DETECTION_EXHAUSTED":

        reason = answer.get("reason")
        quota = {key: answer.get(key) for key in ("used_km2", "limit_km2", "needed_km2", "period_end")}
        variants = ("team_pool", "free_device_reserve", "free_account_cap", "free_network_cap")
        extra = {"variant": reason} if reason in variants else {}
        return tool_error(str(answer.get("error") or fallback), code, hint=hint, **extra,
                          left_km2=round(max(0.0, float(quota["limit_km2"] or 0) - float(quota["used_km2"] or 0)), 2),
                          **{key: value for key, value in quota.items() if value is not None})
    return tool_error(str(answer.get("error") or fallback), code, hint=hint)


def report(facts: dict, failure: dict | None = None, stage: str = "place") -> None:

    hint = (failure or {}).get("hint")
    code = {"seg_zone_too_large": "ZONE_TOO_LARGE", "seg_nothing_to_render": "NO_IMAGERY"}.get(hint) \
        or (failure or {}).get("code")
    props = {key: facts.get(key) for key in (
        "run_id", "imagery_kind", "zone_km2_bucket", "tiles_total", "tiles_failed", "objects",
        "wait_ms", "place_ms", "attempt_in_thread", "estimated_s", "failure_kind", "detection_km2",
        "detection_left_km2")}
    props.update(mode="auto", ok=failure is None, stage=stage, code=str(code) if code else None,
                 total_ms=int((time.monotonic() - facts["started"]) * 1000))
    telemetry.track(ev.AGENT_SEGMENT_RESULT, {key: value for key, value in props.items() if value is not None})


def output_path(subject: str) -> str:
    from ..core.security import fits_path

    folder = os.path.join(exports_folder(), "Detected objects")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{subject}_{uuid.uuid4().hex[:6]}.gpkg")
    margin = len(".part.gpkg-journal")
    if not fits_path(path, margin=margin):
        path = os.path.join(folder, uuid.uuid4().hex[:10] + ".gpkg")
    if not fits_path(path, margin=margin):
        path = os.path.join(tempfile.gettempdir(), uuid.uuid4().hex[:10] + ".gpkg")
    return path


def _predict(site: TerraLabClient, auth: dict, request: dict, cancelled) -> dict:


    answer = site.seg_predict(auth, request)
    transient, busy_delay = 0, 0.0
    busy_until = time.monotonic() + _BUSY_BUDGET_S
    while not cancelled():
        code = answer.get("code")
        if code in _BUSY:
            busy_delay = max(2 * busy_delay, retry_after_seconds(answer.get("retry_after")) or 5.0)
            delay = busy_delay
            if time.monotonic() + delay >= busy_until:
                break
        elif code in _TRANSIENT and transient < 2:
            transient += 1
            delay = min(10.0, max(1.0, retry_after_seconds(answer.get("retry_after")) or 5.0))
        else:
            break
        if not _cancel_sleep(delay, cancelled) or (code in _BUSY and time.monotonic() >= busy_until):
            break
        answer = site.seg_predict(auth, request)
    return answer


def _crop_settings(layer_ids: list, extent: tuple, crs, units_per_px: float):

    project = QgsProject.instance()
    layers = [layer for layer in (project.mapLayer(i) for i in layer_ids) if layer is not None]
    width = max(1, round((extent[2] - extent[0]) / units_per_px))
    height = max(1, round((extent[3] - extent[1]) / units_per_px))
    grid = ImageGrid(tuple(extent), crs.authid(), crs.toWkt(), width, height, "1:1")
    return capture.settings(layers, grid), width, height


def _blank(image) -> bool:


    if image is None or image.isNull():
        return False
    width, height = image.width(), image.height()
    seen = {image.pixel(min(width - 1, x * width // 16), min(height - 1, y * height // 16))
            for x in range(16) for y in range(16)}
    return len(seen) <= 2


def run_facts(job: dict) -> dict:

    from qgis.core import QgsGeometry

    zone = job["zone"] if not isinstance(job["zone"], str) else QgsGeometry.fromWkt(job["zone"])
    return {"zone": zone, "units_per_m": job["units_per_m"], "mupp": job["mupp"],
            "seam_min_dim": job["seam_min_dim"], "merge_rule": job["merge_rule"], "prompt": job.get("prompt", ""),
            "prompt_mode": job.get("prompt_mode", "count")}



def _encode(image) -> tuple:






    webp = (os.cpu_count() or 2) >= 4 and b"webp" in [bytes(f).lower() for f in QImageWriter.supportedImageFormats()]
    for name, quality, mime in (("WEBP", 100, "image/webp"), ("PNG", 80, "image/png")):
        if name == "WEBP" and not webp:
            continue
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(enum_member(QIODevice, "OpenModeFlag", "WriteOnly"))
        written = image.save(buffer, name, quality)
        buffer.close()
        if written and data.size():
            return bytes(data), mime
    return b"", ""


class SegJob(QgsTask):


    def __init__(self, job: dict):
        super().__init__("AI Agent: detecting objects", enum_member(QgsTask, "Flag", "CanCancel"))
        self.job = job
        self.entry: dict | None = None
        self.path = ""
        self.error: dict = {}
        self.objects = 0
        self.diagnostics: dict = {}
        self.stage = "tiles"
        self.failed = 0
        self.blank = 0
        self.capped = 0
        self.wait_s = 0.0
        self.place_from = 0.0
        self.live_id = ""
        self.metadata = None
        self._slots = threading.BoundedSemaphore(max(1, int(job["concurrency"])))
        self._halt = threading.Event()

    def _tiles(self) -> dict:
        job = self.job
        return {"detail": job["detail"], "max_detail": job["max_detail"], "ground_m_per_px": round(job["mupp"], 3),
                "target_m_per_px": round(job["target_mupp"], 3), "crops": len(job["crops"]),
                "crops_failed": self.failed, "crops_capped": self.capped}

    def attach(self, entry: dict) -> None:
        self.entry = entry
        entry.update(stage="render", progress=5, prompt=self.job["label"], found=0, crops_done=0,
                     crops=len(self.job["crops"]), detail=self.job["detail"],
                     estimated_s=self.job["estimated_s"], started_at=time.monotonic())

    def _note(self, **facts) -> None:
        if self.entry is not None:
            self.entry.update(facts)
        if "progress" in facts:
            self.setProgress(facts["progress"])

    def _stopped(self) -> bool:
        return self._halt.is_set() or self.isCanceled()

    def _draw(self, settings):

        previous = net_state.current_cancel_check()
        try:
            net_state.set_cancel_check(self._stopped)
            if self._stopped():
                return None
            image = capture.render(settings)

            if not self._stopped() and _blank(image):
                return capture.render(settings)
            return image
        finally:
            net_state.set_cancel_check(previous)

    def _one_crop(self, number: int, extent: tuple) -> dict:

        job = self.job
        if self._stopped():
            return {"skipped": True}
        try:
            settings, width, height = run_on_main_thread(
                _crop_settings, job["layer_ids"], extent, job["crs"], job["units_per_px"], timeout=20)
            image = self._draw(settings)
            if self._stopped():
                return {"skipped": True}
            if image is None or image.isNull():
                return {"failed": "render"}
            if _blank(image):
                return {"failed": "blank"}


            data, mime = _encode(run_on_main_thread(image.convertToFormat, QImage.Format.Format_RGB888))
            if self._stopped():
                return {"skipped": True}
            if not data:
                return {"failed": "render"}
            encoded = base64.b64encode(data).decode("ascii")
            request = {
                "image": f"data:{mime};base64," + encoded,

                "image_sha256": hashlib.sha256(encoded.encode("ascii")).hexdigest(),
                "prompt": job["prompt"], "threshold": job["floor"], "max_masks": MAX_MASKS,
                "pixel_size_m": round(job["mupp"], 5), "run_pixel_size_m": round(job["mupp"], 5),


                "tile_filters": TILE_FILTERS_VERSION, "prompt_mode": job.get("prompt_mode", "count"),

                "run_id": job["seg_run_id"], "zone_km2": job["zone_km2"], "crops_total": len(job["crops"])}
            del data, encoded, image
            while not self._slots.acquire(timeout=0.2):
                if self._stopped():
                    return {"skipped": True}
            try:
                if self._stopped():
                    return {"skipped": True}
                asked = time.monotonic()
                answer = _predict(TerraLabClient(), job["auth"], request, self._stopped)

                if answer.get("error") and answer.get("code") in _ENDS_RUN:
                    self._halt.set()
                waited = time.monotonic() - asked
            finally:
                self._slots.release()
            del request
            if answer.get("error"):
                return {"failed": str(answer.get("code") or "SEG_FAILED"), "answer": answer, "waited": waited}
            width = int(answer.get("width") or width)
            height = int(answer.get("height") or height)
            found = answer.get("masks")
            if not isinstance(found, list):
                return {"failed": "invalid_response", "waited": waited}
            pieces = []
            for mask in found:
                if self.isCanceled():
                    return {"skipped": True}
                score = float(mask.get("score") or 0)
                if score < job["floor"]:
                    continue
                shape = masks.polygon(mask.get("rle") or "", width, height, extent)
                if shape is not None:
                    pieces.append({"geometry": shape, "score": score, "crop": number + 1})
            return {"pieces": pieces, "capped": len(found) >= MAX_MASKS, "waited": waited}
        except Exception as exc:  # noqa: BLE001
            log_warning(f"segment_objects: crop {number + 1}: {exc}")
            return {"failed": "error"}

    def _crop_results(self, pool, limit):

        remaining = enumerate(self.job["crops"])
        ready = queue.SimpleQueue()
        pending = 0
        while True:
            while pending < limit and not self._stopped():
                crop = next(remaining, None)
                if crop is None:
                    break
                try:
                    future = pool.submit(self._one_crop, *crop)
                except (RuntimeError, OSError) as exc:
                    log_warning(f"segment_objects: no worker for crop {crop[0] + 1}: {type(exc).__name__}")
                    limit = 0
                    break
                future.add_done_callback(ready.put)
                del future
                pending += 1
            if not pending:
                return
            pending -= 1
            yield ready.get().result()

    def run(self) -> bool:
        job = self.job
        crops = job["crops"]
        try:
            self.live_id = run_on_main_thread(seg_live.open_layer, job["crs"], job["live_name"],
                                              job["run_token"], _tr(GROUP), timeout=20)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"segment_objects: live layer: {exc}")
        candidates, answered, refused, ended = [], 0, None, None
        facts, drawn, next_id, next_draw, outlines = run_facts(job), [], 1, 0.0, {}
        ahead = min(_AHEAD, max(1, (os.cpu_count() or 2) - 2))
        limit = job["concurrency"] + ahead
        pool = KeptThreadPool(limit, name="ai-agent-seg")
        try:
            for done, result in enumerate(self._crop_results(pool, limit), start=1):
                if result.get("skipped"):
                    continue
                self.wait_s += result.get("waited", 0.0)
                self._note(stage="detect", progress=5 + int(85 * done / len(crops)), crops_done=done)
                if result.get("failed"):
                    self.blank += result["failed"] == "blank"
                    refused = result.get("answer") or refused
                    if result["failed"] in _ENDS_RUN and ended is None:


                        ended = refusal(result["answer"])
                        self.job["facts"]["failure_kind"] = result["failed"]
                        self._halt.set()
                    continue
                answered += 1
                self.capped += bool(result.get("capped"))
                candidates.extend(result["pieces"])



                now = time.monotonic()
                if self.live_id and done < len(crops) and result["pieces"] and now >= next_draw:
                    if len(outlines) > 4096:
                        outlines.clear()
                    try:
                        objects, _ = seg_shapes.build(candidates, facts, job["applied"], self.isCanceled, outlines)
                    except Exception as exc:  # noqa: BLE001
                        log_warning(f"segment_objects: live build: {exc}")
                        objects = None
                    if objects is not None:
                        next_id = seg_live.keep_ids(objects, drawn, next_id)
                        drawn = objects
                        self._note(found=len(objects))
                        try:
                            run_on_main_thread(seg_live.show, self.live_id, objects, timeout=10)
                        except Exception as exc:  # noqa: BLE001
                            log_warning(f"segment_objects: live draw: {exc}")
                    cost = time.monotonic() - now
                    next_draw = time.monotonic() + max(_LIVE_EVERY_S, 3 * cost)
        finally:
            self._halt.set()
            pool.shutdown(wait=False, cancel_futures=True)

        self.failed = len(crops) - answered
        if self.isCanceled():
            return False
        if not answered:

            if ended:
                self.error = ended
            elif refused:

                if refused.get("code") == "CLIENT_ERROR":
                    too_large = refused.get("error") == REQUEST_TOO_LARGE
                    job["facts"]["failure_kind"] = "crop_too_large" if too_large else "client_request"
                self.error = refusal(refused)
            elif self.blank:
                self.job["facts"]["failure_kind"] = "blank_imagery"


                self.error = tool_error(
                    f"The imagery drew nothing on {self.blank} of {len(crops)} crops at "
                    f"{round(job['mupp'], 3)} m per pixel: the layer has no tiles at this detail here.",
                    "SEG_FAILED", hint="seg_failed", crops_blank=self.blank, ground_m_per_px=round(job["mupp"], 3))
            else:
                self.job["facts"]["failure_kind"] = "no_crop_answered"
                self.error = tool_error("No crop could be detected on.", "SEG_FAILED", hint="seg_failed")
            return False
        self._note(stage="vectorize", progress=92)
        self.stage, self.place_from = "convert", time.monotonic()
        try:
            objects, self.diagnostics = seg_shapes.build(candidates, facts, job["applied"], self.isCanceled, outlines)
            if objects is None:
                return False
            self.path = output_path(job["subject"])
            settings = run_settings(job, self._tiles())
            self.metadata, record = run_record(settings, [lineage(settings, "Detected")])
            seg_shapes.write(self.path, objects, candidates, job["prompt"], job["table"], job["crs"], job["context"],
                             self.metadata, record)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"segment_objects: GeoPackage: {exc}")
            self.job["facts"]["failure_kind"] = type(exc).__name__
            self.error = tool_error(f"The detected objects could not be written: {exc}", "SEG_FAILED",
                                    hint="seg_failed")
            return False
        if self.isCanceled():
            remove_quietly(self.path)
            return False
        self.objects = len(objects)
        self.setProgress(98)
        return True

    def _report(self, failure: dict | None) -> None:
        facts = self.job["facts"]
        facts.update(tiles_failed=self.failed, wait_ms=int(self.wait_s * 1000))
        if self.place_from:
            facts["place_ms"] = int((time.monotonic() - self.place_from) * 1000)
        if failure is None:
            facts["objects"] = self.objects
        report(facts, failure, self.stage)

    def finished(self, ok: bool) -> None:
        if self.live_id:
            seg_live.close(self.live_id)
        entry = self.entry
        if entry is None:
            return
        entry["task"] = None
        if self.error:
            entry.update(status="error", failure=self.error, error=self.error["_error"])
            self._report(self.error)
            return
        if not ok or entry.get("status") == "canceled":
            entry["status"] = "canceled"
            remove_quietly(self.path)
            self._report({"code": "CANCELLED"})
            return
        job = self.job
        self.stage = "place"
        diagnostics = {**self.diagnostics, **self._tiles(), "crops_blank": self.blank}
        try:
            layer = add_layer(self.path, job, self.metadata)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"segment_objects: layer: {exc}")
            job["facts"]["failure_kind"] = type(exc).__name__
            failure = tool_error(f"The detection layer could not be added: {exc}", "SEG_FAILED", hint="seg_failed")
            entry.update(status="error", failure=failure, error=failure["_error"])
            self._report(failure)
            return
        outputs = {"layer_id": layer.id(), "layer_name": layer.name(), "class": job["prompt"],
                   "objects": self.objects, "area_km2": job["area_km2"], "crops": len(job["crops"]),
                   "crops_failed": self.failed, "crops_capped": self.capped,
                   "crops_answered": len(job["crops"]) - self.failed, "partial": bool(self.failed),
                   "confidence": job["applied"]["confidence"], "crs": job["crs"].authid(),
                   "imagery": job.get("imagery") or [],
                   "extent": list(job["extent"]), "path": self.path, "diagnostics": diagnostics}
        entry.update(status="complete", progress=100, outputs=outputs, files_written=[self.path])
        self._report(None)


def run_settings(job: dict, tiles: dict) -> dict:

    return {
        "v": 1, "prompt": job["prompt"], "table": job["table"], "zone": job["zone"].asWkt(),
        "crs": job["crs"].authid(), "units_per_m": job["units_per_m"], "mupp": job["mupp"],
        "seam_min_dim": job["seam_min_dim"], "merge_rule": job["merge_rule"], "applied": job["applied"],
        "floor": job["floor"], "area_km2": job["area_km2"], "prompt_mode": job.get("prompt_mode", "count"),
        "crop_boxes": [[round(value, 3) for value in crop] for crop in job["crops"]],
        "extent": list(job["extent"]), "subject": job["subject"], "layer_name": job["layer_name"],
        "imagery": job.get("imagery") or [], "imagery_kind": job.get("imagery_kind", ""), "tiles": tiles,
    }


def lineage(settings: dict, verb: str) -> str:

    applied, tiles = settings["applied"], settings.get("tiles") or {}
    coverage = f"{tiles.get('crops', '?')} crops"
    if tiles.get("crops_failed"):
        coverage = f"{tiles['crops'] - tiles['crops_failed']} of {tiles['crops']} crops (partial coverage)"
    imagery = ", ".join(settings.get("imagery") or []) or settings.get("imagery_kind") or "?"
    return (f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {verb} by TerraLab AI Agent "
            f"{plugin_version()}: class \"{settings['prompt']}\", {coverage} at "
            f"{round(settings['mupp'], 3)} m per pixel (detail {tiles.get('detail', '?')}), imagery: {imagery}; "
            f"settings {json.dumps(applied, sort_keys=True)}.")


def run_record(settings: dict, history: list) -> tuple:


    applied = settings["applied"]
    metadata = QgsLayerMetadata()
    metadata.setTitle(settings["layer_name"])
    metadata.setType("dataset")
    metadata.setAbstract(f"Objects detected by AI (TerraLab AI Agent). Class: {settings['prompt']}; "
                         f"confidence at least {applied['confidence']}.")
    metadata.setKeywords({"AI": ["AI-detected", "object detection"]})
    metadata.setHistory(list(history))
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    record = {
        "stac_version": "1.1.0",
        "stac_extensions": [seg_shapes.RUN_STANDARD,
                            "https://stac-extensions.github.io/processing/v1.3.0/schema.json"],
        "properties": {
            "datetime": now, "gsd": round(settings["mupp"], 4), "proj:code": settings.get("crs"),
            "mlm:name": "TerraLab detection",
            "mlm:tasks": ["semantic-segmentation" if settings.get("prompt_mode") == "map" else "instance-segmentation"],
            "mlm:hyperparameters": {"prompt": settings["prompt"], "recall_floor": settings.get("floor"),
                                    "detail": (settings.get("tiles") or {}).get("detail"), **applied},
            "processing:datetime": now, "processing:software": {"TerraLab AI Agent": plugin_version()},
            "processing:lineage": "\n".join(history),
            "terralab:settings": settings,
        },
    }
    return metadata, record


def read_settings(layer) -> dict | None:

    if not isinstance(layer, QgsVectorLayer) or layer.providerType() != "ogr":
        return None
    path, _, options = layer.source().partition("|")
    table = next((part.split("=", 1)[1] for part in options.split("|") if part.startswith("layername=")), "")
    if not path.lower().endswith(".gpkg"):
        return None
    record = seg_shapes.read_run(path, table) or {}
    settings = (record.get("properties") or {}).get("terralab:settings")
    if not isinstance(settings, dict) or settings.get("v") != 1:
        return None
    return {**settings, "history": [line for line in str(
        record["properties"].get("processing:lineage") or "").split("\n") if line]}


def add_layer(path: str, job: dict, metadata: QgsLayerMetadata) -> QgsVectorLayer:


    layer = QgsVectorLayer(f"{path}|layername={job['table']}", job["layer_name"], "ogr")
    if not layer.isValid():
        raise RuntimeError("the GeoPackage does not open")
    layer.setMetadata(metadata)
    layer.setCustomProperty(SEG_MARK, True)
    seg_live.colour_by_object(layer, 70)
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    group_name = _tr(GROUP)
    with layer_order.adopted(job["run_token"]):
        project.addMapLayer(layer, False)
        (root.findGroup(group_name) or root.insertGroup(0, group_name)).insertLayer(0, layer)
    return layer
