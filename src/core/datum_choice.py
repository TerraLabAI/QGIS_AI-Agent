# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





















from __future__ import annotations

import contextlib
import os

from qgis.core import QgsDatumTransform, QgsProject, QgsSettings

from .logger import log_warning

PROMPT_KEY = "projections/promptWhenMultipleTransformsExist"


HELD_KEY = "TerraLab/AIAgent/datum_prompt_held"

_depth = 0


_choosing = 0

_suppressed = 0
_turned_off = False
_connected = False
_chosen: list[dict] = []
_runs: set[str] = set()


def _prompting(settings: QgsSettings) -> bool:
    value = settings.value(PROMPT_KEY, False, section=QgsSettings.Section.App)
    return str(value).lower() in ("true", "1")


def _put_back(settings: QgsSettings) -> None:

    settings.remove(PROMPT_KEY, QgsSettings.Section.App)
    if not _prompting(settings):
        settings.setValue(PROMPT_KEY, True, QgsSettings.Section.App)
    settings.remove(HELD_KEY)


def restore_after_crash() -> None:

    with contextlib.suppress(Exception):
        settings = QgsSettings()
        if settings.value(HELD_KEY, False, type=bool):
            _put_back(settings)


def _missing_grids(operations) -> list[str]:

    names: list[str] = []
    for op in operations:
        for grid in getattr(op, "grids", None) or ():
            if getattr(grid, "isAvailable", True):
                continue
            raw = str(getattr(grid, "shortName", "") or getattr(grid, "fullName", "") or "").strip()

            name = os.path.basename(raw.replace("\\", "/")) if raw else ""
            if name and name not in names:
                names.append(name)
    return names


def _is_ballpark_op(op) -> bool:

    if op is None:
        return True
    if bool(getattr(op, "isBallpark", False)) or bool(getattr(op, "hasBallparkDefinition", False)):
        return True
    accuracy = getattr(op, "accuracy", None)
    if accuracy is None or accuracy < 0:
        return True
    return "ballpark" in str(getattr(op, "name", "") or "").lower()


def _strictly_better_unavailable(operations: list, chosen, is_ballpark: bool) -> list:

    chosen_idx = operations.index(chosen) if chosen is not None else len(operations)
    chosen_acc = (
        chosen.accuracy
        if (chosen is not None and isinstance(getattr(chosen, "accuracy", None), (int, float))
            and chosen.accuracy >= 0)
        else None
    )
    better = []
    for idx, op in enumerate(operations):
        if getattr(op, "isAvailable", True):
            continue
        if chosen is None or is_ballpark:
            better.append(op)
            continue
        op_acc = getattr(op, "accuracy", None)
        if isinstance(op_acc, (int, float)) and op_acc >= 0:
            if chosen_acc is None or op_acc < chosen_acc:
                better.append(op)
        elif idx < chosen_idx:

            better.append(op)
    return better


def _on_crs_changed() -> None:
    if _choosing <= 0 or _suppressed > 0:
        return
    project = QgsProject.instance()
    target = project.crs()
    if not target.isValid():
        return
    context = project.transformContext()
    seen: set[str] = set()
    added = []
    context_changed = False
    for layer in project.mapLayers().values():
        source = layer.crs()
        key = source.toWkt()
        if not source.isValid() or source == target or key in seen:
            continue
        seen.add(key)
        if context.hasTransform(source, target):
            continue
        operations = list(QgsDatumTransform.operations(source, target) or ())
        if not operations:
            continue
        chosen = next((op for op in operations if getattr(op, "isAvailable", True)), None)
        is_ballpark = _is_ballpark_op(chosen)
        better_unavailable = _strictly_better_unavailable(operations, chosen, is_ballpark)
        missing_grids = _missing_grids(better_unavailable)
        missing_grid = bool(better_unavailable)


        if len(operations) < 2 and not is_ballpark and not missing_grid:
            continue
        if chosen is not None and getattr(chosen, "proj", ""):
            context.addCoordinateOperation(source, target, chosen.proj, True)
            context_changed = True
        op_name = (
            (str(getattr(chosen, "name", "") or "").strip() if chosen is not None else "")
            or str(getattr(operations[0], "name", "") or "").strip()
            or "Ballpark transformation"
        )
        accuracy = (chosen.accuracy if (chosen is not None and isinstance(chosen.accuracy, (int, float))
                                        and chosen.accuracy >= 0) else None)
        best_accuracy = min(
            (op.accuracy for op in operations if isinstance(getattr(op, "accuracy", None), (int, float))
             and op.accuracy >= 0),
            default=None,
        )
        entry = {
            "layer": layer.name(),
            "from": source.authid() or source.description(),
            "from_name": source.description(),
            "to": target.authid() or target.description(),
            "to_name": target.description(),
            "operation": op_name,
            "accuracy_m": accuracy,
            "candidates": len(operations),
            "best_accuracy_m": best_accuracy,
            "is_ballpark": is_ballpark,
            "missing_grid": missing_grid,
        }
        if missing_grids:
            entry["missing_grids"] = missing_grids
        added.append(entry)
    if added:
        if context_changed:
            project.setTransformContext(context)
        _chosen.extend(added)


def _begin() -> None:
    global _turned_off, _connected
    settings = QgsSettings()
    if _prompting(settings):
        settings.setValue(HELD_KEY, True)
        settings.setValue(PROMPT_KEY, False, QgsSettings.Section.App)
        _turned_off = True
    QgsProject.instance().crsChanged.connect(_on_crs_changed)
    _connected = True


def _end() -> None:
    global _turned_off, _connected
    if _connected:
        with contextlib.suppress(TypeError, RuntimeError):
            QgsProject.instance().crsChanged.disconnect(_on_crs_changed)
        _connected = False
    if _turned_off:
        _turned_off = False
        _put_back(QgsSettings())


def _enter() -> None:
    global _depth
    if _depth == 0:
        try:
            _begin()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Datum transformation question not held: {exc}")
    _depth += 1


def _leave() -> None:
    global _depth
    _depth -= 1
    if _depth == 0:
        try:
            _end()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Datum transformation question not given back: {exc}")


@contextlib.contextmanager
def held(choose: bool = True):

    global _choosing
    _enter()
    _choosing += 1 if choose else 0
    try:
        yield
    finally:
        _choosing -= 1 if choose else 0
        _leave()


@contextlib.contextmanager
def suppressed():


    global _suppressed
    _enter()
    _suppressed += 1
    try:
        yield
    finally:
        _suppressed -= 1
        _leave()


def run_began(run_id: str) -> None:







    if run_id and run_id not in _runs:
        _runs.add(run_id)
        _enter()


def run_ended(run_id: str = "") -> None:

    for done in ([run_id] if run_id else list(_runs)):
        if done in _runs:
            _runs.discard(done)
            _leave()


def take() -> list[dict]:

    out = list(_chosen)
    _chosen.clear()
    return out
