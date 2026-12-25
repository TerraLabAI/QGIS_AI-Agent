# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later




from __future__ import annotations

import errno
import json
import os
import time
import uuid

from qgis.core import QgsProject, QgsVectorLayer, QgsVirtualLayerDefinition, QgsWkbTypes
from qgis.PyQt.QtCore import QUrl

from ..core import security
from ..core.attribute_tables import close_tables, reopen_tables
from ..core.host_platform import IS_WINDOWS, file_holders, release_pooled_handles, remove_quietly, retry_file_op
from ..core.layer_order import canvas_frozen
from ..core.layer_release import remove_layers
from ..core.logger import log_warning
from ..core.qt_compat import qt_deleted
from ..core.snapshot_files import _sidecars
from ..core.tool_registry import tool_error


def same_file(a: str, b: str) -> bool:


    try:
        if os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b)):
            return True

        return ("~" in a or "~" in b) and os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except Exception:
        return False




_READ_WITH_THE_FILE = ("-wal", "-shm", "-journal", ".aux.xml", ".ovr", ".msk")


def companions(path: str) -> list:









    return _sidecars(path)[1:] + [path + tail for tail in _READ_WITH_THE_FILE if os.path.isfile(path + tail)]


def saves_the_open_project(path) -> bool:

    full, open_file = os.path.abspath(os.path.expanduser(os.fsdecode(path))), QgsProject.instance().fileName()
    return same_file(full, open_file) if open_file else not os.path.exists(full)


def source_file(source: str) -> str:


    source = source or ""
    return QUrl(source).toLocalFile() if source[:5].lower() == "file:" else source.split("|", 1)[0]


def layers_reading(path: str) -> list:

    found = []
    for layer in QgsProject.instance().mapLayers().values():
        file_part = source_file(layer.source())
        if file_part and same_file(file_part, path):
            found.append(layer)
    return found


def sources_behind(layer) -> list:






    project, found, seen, waiting = QgsProject.instance(), [], {layer.id()}, [layer]
    while waiting:
        current = waiting.pop()
        ids = []
        if isinstance(current, QgsVectorLayer):

            provider = current.dataProvider()
            ids = [dependency.layerId() for dependency in provider.dependencies()] if provider is not None else []
            ids += [join.joinLayerId() for join in current.vectorJoins()]
            if current.providerType() == "virtual":
                definition = QgsVirtualLayerDefinition.fromUrl(QUrl.fromEncoded(current.source().encode("utf-8")))
                for table in definition.sourceLayers():
                    if table.isReferenced():
                        ids.append(table.reference())
                    elif table.source():
                        found.append(table.source())
        for behind in (project.mapLayer(one) for one in ids if one not in seen):
            if behind is not None and behind.id() not in seen:
                seen.add(behind.id())
                waiting.append(behind)
                found.append(behind.source() or "")
    return found


def reads_file(layer, path: str) -> bool:

    return any(file and same_file(file, path)
               for file in map(source_file, [layer.source(), *sources_behind(layer)]))


def release_layers_at_path(path: str, skip_ids=None, delete_existing: bool = False) -> list:











    if not os.path.exists(path):
        return []
    removed = []
    skip_ids = set(skip_ids or ())
    for layer in layers_reading(path):
        layer_id = layer.id()
        if layer_id in skip_ids:
            continue



        release_pooled_handles(layer)
        removed += remove_layers([layer_id])

    if not delete_existing:
        return removed







    if not layers_reading(path):
        left = companions(path)
        if delete_with_retry(path):
            for part in left:
                remove_quietly(part)
    return removed


def staging_path(path: str) -> str:






    directory = os.path.dirname(path) or "."
    finish_interrupted(directory)
    stem, ext = os.path.splitext(os.path.basename(path))
    tag = uuid.uuid4().hex[:8]



    staging = os.path.join(directory, f".ai-agent-{tag}-{stem}.partial{ext}")





    if security.fits_path(staging, 8):
        return staging
    staging = os.path.join(directory, f".ai-{tag}.partial{ext}")
    if security.fits_path(staging, 8):
        return staging




    room = security.MAX_PATH - 1 - len(directory) - 1 - len(ext)


    short = _spare_stem(directory, room - 8 if room > 8 else min(len(stem), room))
    return os.path.join(directory, short + ext) if short else staging


def _spare_stem(directory: str, length: int) -> str:


    try:
        taken = {os.path.splitext(name)[0].casefold() for name in os.listdir(directory)}
    except OSError:
        taken = set()
    for _ in range(64):
        fresh = uuid.uuid4().hex
        stem = ("~" + fresh)[:min(length, 9)] if length > 1 else fresh[:max(length, 0)]
        if stem and stem.casefold() not in taken:
            return stem
    return ""


def _staged_files(staging: str) -> list:

    directory = os.path.dirname(staging) or "."
    stem = os.path.splitext(os.path.basename(staging))[0]
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return [os.path.join(directory, name) for name in names
            if os.path.splitext(name)[0] == stem and os.path.isfile(os.path.join(directory, name))]


def gpkg_revision(path: str) -> tuple:

    parts = []
    for suffix in ("", "-wal", "-journal"):
        try:
            info = os.stat(path + suffix)
        except FileNotFoundError:
            continue

        if not suffix or info.st_size:
            parts.append((suffix, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    if parts and parts[0][0]:
        raise OSError("A journal remains without its GeoPackage. Recover the file before exporting.")
    return tuple(parts)


def publish_staged_write(staging: str, path: str, *, gpkg_before: tuple | None = None) -> str:






    if not os.path.isfile(staging):
        return f"the writer produced no file at {os.path.basename(staging)}"

    produced = _staged_files(staging) or [staging]
    if gpkg_before is not None:
        try:

            if gpkg_revision(path) != gpkg_before:
                return "The GeoPackage changed during export. Retry from the updated file."
            if not gpkg_before:
                if len(produced) != 1 or companions(path):
                    return "The new GeoPackage has companion files. Choose a different name."
                if IS_WINDOWS:
                    retry_file_op(os.rename, staging, path)
                else:

                    try:
                        os.link(staging, path)
                    except OSError as exc:


                        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS) or os.path.lexists(path):
                            raise
                        return swap_in([(staging, path)])
                    remove_quietly(staging)
                return ""
        except OSError as exc:
            return _refusal(exc)
    target_stem = os.path.splitext(path)[0]
    moves = [(part, f"{target_stem}{os.path.splitext(part)[1]}") for part in produced]
    written = {os.path.normcase(final) for _part, final in moves}


    return swap_in(moves, [part for part in companions(path) if os.path.normcase(part) not in written])


def _refusal(exc: OSError) -> str:

    holders = file_holders([exc.filename, exc.filename2]) if isinstance(exc, PermissionError) else []
    return f"{exc}; the file is open in {', '.join(holders)}" if holders else str(exc)


def swap_in(moves: list, stale: list = ()) -> str:









    if not moves:
        return "the writer left no file to put in place"
    try:
        if len(moves) == 1 and not stale:


            retry_file_op(os.replace, moves[0][0], moves[0][1])
            return ""
    except OSError as exc:
        return _refusal(exc)
    parked: list[tuple[str, str]] = []
    placed: list[str] = []
    tag = uuid.uuid4().hex[:8]
    journal = ""
    try:
        leaving = [final for _new, final in moves if os.path.lexists(final)] + list(stale)
        for final in leaving:


            if IS_WINDOWS and not os.access(final, os.W_OK):
                raise PermissionError(errno.EACCES, "The file is read-only", final)
        asides = []
        for number, final in enumerate(leaving):
            folder = os.path.dirname(final) or "."
            aside = os.path.join(folder, f".ai-{tag}-{number}.old")
            if not security.fits_path(aside):

                aside = os.path.join(folder, _spare_stem(folder, len(os.path.basename(final))))
            asides.append((final, aside))



        journal = os.path.join(_swap_notes(), f".ai-{tag}.swap") if asides else ""
        if journal and security.fits_path(journal):
            were = {os.path.normcase(final) for final in leaving}
            try:
                os.makedirs(os.path.dirname(journal), exist_ok=True)
                with open(journal, "w", encoding="utf-8") as handle:
                    json.dump({"folder": _folder_key(os.path.dirname(moves[0][1])),
                               "back": [[aside, final] for final, aside in asides],
                               "new": [final for _new, final in moves if os.path.normcase(final) not in were]},
                              handle)
            except OSError:
                remove_quietly(journal)
                journal = ""
        else:
            journal = ""
        for final, aside in asides:
            retry_file_op(os.replace, final, aside)
            parked.append((final, aside))
        for new, final in moves:
            retry_file_op(os.replace, new, final)
            placed.append(final)
    except OSError as exc:
        kept = {final for final, _aside in parked}
        for final in placed:
            if final not in kept:
                remove_quietly(final)
        for final, aside in reversed(parked):
            try:
                retry_file_op(os.replace, aside, final)
            except OSError as back:
                log_warning(f"{os.path.basename(final)} left as {aside}: it could not take its name back: {back}")
                journal = ""
        if journal:
            remove_quietly(journal)
        return _refusal(exc)
    if journal:
        remove_quietly(journal)
    for _final, aside in parked:
        remove_quietly(aside)
    return ""




_SWAP_ABANDONED_S = 60
_STAGED_ABANDONED_S = 600


def _swap_notes() -> str:




    from ..core.policy import state_dir

    return os.path.join(state_dir(), "swaps")


def _folder_key(folder: str) -> str:
    return os.path.normcase(os.path.abspath(folder or "."))


def finish_interrupted(directory: str) -> None:







    now = time.time()
    notes = _swap_notes()
    try:
        journals = [name for name in os.listdir(notes) if name.startswith(".ai-") and name.endswith(".swap")]
    except OSError:
        journals = []
    folder = _folder_key(directory)
    for name in journals:
        full = os.path.join(notes, name)
        try:
            if now - os.path.getmtime(full) <= _SWAP_ABANDONED_S:
                continue
            with open(full, encoding="utf-8") as handle:
                note = json.load(handle)
            if note["folder"] != folder:
                continue
            for aside, final in note["back"]:
                if os.path.lexists(aside):
                    retry_file_op(os.replace, aside, final)
            for final in note["new"]:
                remove_quietly(final)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log_warning(f"{name}: an interrupted export could not be put back: {exc}")
            continue
        remove_quietly(full)
    try:
        names = os.listdir(directory)
    except OSError:
        return
    for name in names:
        if not name.startswith(".") or ".partial" not in name or not (name.startswith(".ai-") or ".ai-agent-" in name):
            continue
        full = os.path.join(directory, name)
        try:
            age = now - os.path.getmtime(full)
        except OSError:
            continue
        if age > _STAGED_ABANDONED_S:
            remove_quietly(full)


def detach_vector_layers_at_path(path: str) -> tuple[list[dict], dict]:








    from qgis.core import QgsMapLayerStyle

    matches = []
    for layer in QgsProject.instance().mapLayers().values():
        source = layer.source() or ""
        file_part = source.split("|", 1)[0]
        if not file_part or not same_file(file_part, path):
            continue
        if not isinstance(layer, QgsVectorLayer):
            return [], tool_error(f"A non-vector layer named '{layer.name()}' is using {os.path.basename(path)}.",
                                  hint="export_target_non_vector_layer", layer=layer.name(),
                                  file=os.path.basename(path))
        if layer.isEditable() or layer.isModified():
            return [], tool_error(f"Layer '{layer.name()}' has unsaved edits in {os.path.basename(path)}.",
                                  hint="export_target_unsaved_edits", layer=layer.name(),
                                  file=os.path.basename(path))
        style = QgsMapLayerStyle()
        style.readFromLayer(layer)
        matches.append({
            "layer": layer,
            "source": source,
            "name": layer.name(),
            "provider": layer.providerType(),
            "style": style,
            "selection": list(layer.selectedFeatureIds()),
            "subset": layer.subsetString(),
        })

    detached = []
    try:
        for state in matches:
            layer = state["layer"]
            if qt_deleted(layer):
                continue

            crs = layer.crs().authid()
            parts = [f"crs={crs}"] if crs else []
            parts += [f"field={bytes(QUrl.toPercentEncoding(field.name())).decode('ascii')}:string"
                      for field in layer.dataProvider().fields()]
            temporary = f"{QgsWkbTypes.displayString(layer.wkbType()) or 'None'}?{'&'.join(parts)}"
            state["tables"] = close_tables(layer)
            detached.append(state)


            release_pooled_handles(layer)
            layer.setDataSource(temporary, state["name"], "memory")
            if not layer.isValid() or layer.providerType() != "memory":
                raise RuntimeError("The temporary provider did not open")
    except Exception:

        failed = restore_detached_layers(detached)
        message = f"Could not release layer '{state['name']}' before replacing {os.path.basename(path)}."
        if failed:
            message += f" Could not restore: {', '.join(failed)}."
        return [], tool_error(message)
    return detached, {}


def restore_detached_layers(states: list[dict]) -> list[str]:

    failed = []
    with canvas_frozen():
        for state in states:
            layer = state["layer"]
            if qt_deleted(layer):
                continue
            try:
                layer.setDataSource(state["source"], state["name"], state["provider"])
                if not layer.isValid():
                    failed.append(state["name"])
                    continue
                if state["subset"]:
                    layer.setSubsetString(state["subset"])
                state["style"].writeToLayer(layer)
                if state["selection"]:
                    layer.selectByIds(state["selection"])
                layer.triggerRepaint()
                reopen_tables(layer, state.get("tables") or [])
            except Exception:
                failed.append(state["name"])
    return failed


def discard_staged_write(staging: str) -> None:

    for produced_path in _staged_files(staging):
        remove_quietly(produced_path)


def delete_with_retry(path: str, attempts: int = 8, pause: float = 0.02) -> bool:



















    max_pause = 0.15


    try:
        from osgeo import gdal
    except Exception:
        gdal = None

    for attempt in range(attempts):
        if not os.path.exists(path):
            return True
        if gdal is not None:
            try:
                gdal.Unlink(path)
            except Exception:  # nosec B110
                pass
            if not os.path.exists(path):
                return True
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt == attempts - 1:
                return False
            time.sleep(min(pause * (2 ** attempt), max_pause))
    return False
