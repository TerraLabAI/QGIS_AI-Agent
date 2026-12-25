# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later
















from __future__ import annotations

import os
import re
import time
import zipfile

from qgis.core import QgsAuxiliaryStorage, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QCoreApplication, QDir, QEvent, QObject

from ..core import policy, qgz_hold, telemetry
from ..core import telemetry_events as ev
from ..core.logger import log, log_warning
from ..core.qt_compat import disconnect_quietly, enum_member, one_shot, qt_deleted
from ..core.zone_of_interest import ZONE_PROPERTY
from .scratch_scan import scratch_layers






_ERRORS = (
    ("Unable to save to file %1. Your project may be corrupted on disk. Try clearing some space on the "
     "volume and check file permissions before pressing save again.", "write_incomplete"),
    ("%1 is not writable. Please adjust permissions (if possible) and try again.", "not_writable"),
    ("Unable to write temporary qgs file", "temp_unwritable"),
    ("Unable to perform zip", "zip_unwritable"),
    ("Unable to save auxiliary storage file ('%1'). The project has been saved but the latest changes to "
     "auxiliary data cannot be recovered. It is recommended to reload the project.", "auxiliary_storage"),
    ("Unable to save auxiliary storage ('%1')", "auxiliary_storage"),
    ("Unable to save attachments archive", "attachments"),
    ("Unable to create backup file %1", "backup_unwritable"),
    ("Unable to save project to storage %1", "storage"),
    ("Unable to read file %1", "storage"),
    ("Unable to save to file %1", "file_unwritable"),
)



_OS_ERRORS = (
    ("ENOSPC", ("no space left on device", "not enough space on the disk", "disk is full")),
    ("EDQUOT", ("quota exceeded", "quota was exceeded")),
    ("EROFS", ("read-only file system", "media is write protected")),
    ("EACCES", ("permission denied", "access is denied")),
    ("EPERM", ("operation not permitted",)),
    ("EBUSY", ("device or resource busy", "resource busy", "being used by another process",
               "has locked a portion of the file")),
    ("ENAMETOOLONG", ("file name too long", "filename or extension is too long")),
    ("ENOENT", ("no such file or directory", "cannot find the file specified",
                "cannot find the path specified")),
    ("EEXIST", ("file exists", "file already exists")),
    ("EIO", ("input/output error", "i/o device error")),
    ("ETIMEDOUT", ("timed out", "semaphore timeout period has expired")),
)
_OS_ERROR_NAMES = re.compile(r"\b(" + "|".join(name for name, _ in _OS_ERRORS) + r")\b")
_SAVE_ACTIONS = ("mActionSaveProject", "mActionSaveProjectAs", "mActionExit")


def tr(text: str) -> str:
    return QCoreApplication.translate("SaveGuard", text)


def _says(text: str, source: str) -> bool:


    for form in {source, QCoreApplication.translate("QgsProject", source)}:
        parts = [part.strip() for part in form.split("%1") if part.strip()]
        at = 0
        for part in parts:
            at = text.find(part, at)
            if at < 0:
                break
            at += len(part)
        else:
            if parts:
                return True
    return False


def error_code(text: str, path: str = "") -> str:




    if not text:
        return ""
    code = next((code for source, code in _ERRORS if _says(text, source)), "other")
    if path and code in ("zip_unwritable", "file_unwritable", "other"):
        if not os.path.isdir(os.path.dirname(path)):
            return "folder_missing"
        if os.path.exists(path) and not os.access(path, os.W_OK):
            return "not_writable"
    return code


def error_class(text: str) -> str:


    named = _OS_ERROR_NAMES.search(text)
    if named:
        return named.group(1)
    lowered = text.lower()
    return next((name for name, words in _OS_ERRORS if any(w in lowered for w in words)), "other")


def _temp_path() -> str:


    global _known_temp
    path = QDir.tempPath()
    if path:
        _known_temp = path
        return path
    env = next((os.environ[k] for k in ("TMPDIR", "TMP", "TEMP") if os.environ.get(k)), "")
    return _known_temp or env.rstrip("/\\")


_known_temp = ""


def temp_folder_ready(where: str) -> bool:








    global unsaved_aux_edits
    path = _temp_path()
    made = []
    if path and not os.path.isdir(path):
        made.append(path)
    project = QgsProject.instance()
    files = _project_temp_files(project)
    _note_held(files)

    gone = [name for name in files if not os.path.lexists(name)]
    if not made and not gone:
        return False
    ok = True
    sources: dict = {}
    for name in made + gone:
        try:
            if name == path:
                _own_folder(path)
                continue
            source = _bring_back(name, project)
            sources[source] = sources.get(source, 0) + 1
        except (OSError, zipfile.BadZipFile) as exc:
            ok = False
            log_warning(f"Not made again in QGIS's temp folder ({name}): {exc}")
    if any(_is_auxiliary(name) for name in gone):
        unsaved_aux_edits = _pending_aux_edits(project)
    if ok and gone:
        log_warning(f"QGIS's temp folder or the project's files in it were gone, made again so the project "
                    f"can be saved ({len(gone)} file(s): {sources}): {path}")
    telemetry.track(ev.QGIS_TEMP_FOLDER_RESTORED, {
        "where": where, "ok": ok, "root": bool(made), "files": len(gone),
        "from_open": sources.get("open", 0), "from_disk": sources.get("disk", 0),
        "empty": sources.get("empty", 0), "aux_edits_unsaved": unsaved_aux_edits}, flush_now=True)
    return True



_held: dict = {}


unsaved_aux_edits = 0


def forget_held() -> None:

    global unsaved_aux_edits
    _held.clear()
    unsaved_aux_edits = 0


def _project_temp_files(project) -> list:
    files = [name for name in project.attachedFiles() if name]
    storage = project.auxiliaryStorage()
    if storage is not None and storage.currentFileName():
        files.append(storage.currentFileName())
    return files


def _note_held(files: list) -> None:
    for name in files:
        try:
            st = os.stat(name)
        except OSError:
            continue
        _held[name] = (st.st_dev, st.st_ino)


def _open_descriptor(ident):


    if ident is None:
        return None
    for folder in ("/proc/self/fd", "/dev/fd"):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for entry in names:
            if not entry.isdigit():
                continue
            try:
                st = os.fstat(int(entry))
            except OSError:
                continue
            if (st.st_dev, st.st_ino) == ident:
                return int(entry)
        return None
    return None


def _own_folder(folder: str) -> None:






    os.makedirs(folder, mode=policy.PRIVATE_DIR_MODE, exist_ok=True)
    st = os.lstat(folder)
    getuid = getattr(os, "getuid", None)
    if not os.path.isdir(folder) or os.path.islink(folder) or (
            getuid is not None and (st.st_uid != getuid() or st.st_mode & 0o002)):
        raise OSError(f"{folder} is not this user's own folder")


def _create_new(name: str):

    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    return os.fdopen(os.open(name, flags, 0o600), "wb")


def _write_whole(name: str, read) -> None:
    from ..core.host_platform import remove_quietly, retry_file_op

    _own_folder(os.path.dirname(name))
    part = name + ".part"
    remove_quietly(part)
    with _create_new(part) as out:
        while True:
            chunk = read()
            if not chunk:
                break
            out.write(chunk)
    retry_file_op(os.replace, part, name)


def _bring_back(name: str, project) -> str:

    fd = _open_descriptor(_held.get(name))
    if fd is not None:
        offset = [0]

        def read():
            chunk = os.pread(fd, 1 << 20, offset[0])
            offset[0] += len(chunk)
            return chunk

        _write_whole(name, read)
        return "open"
    return _from_disk(name, project)


def _from_disk(name: str, project) -> str:



    disk = project.fileName() or ""
    if not disk:
        _empty_file(name)
        return "empty"
    if project.projectStorage() is not None or not os.path.isfile(disk):
        raise OSError(f"the saved project ({disk}) is not a file here")
    aux = _is_auxiliary(name)
    ext = "." + QgsAuxiliaryStorage.extension().lower()
    stem = os.path.splitext(os.path.basename(disk))[0]
    if zipfile.is_zipfile(disk):
        archive = disk
    elif aux:
        sibling = os.path.join(os.path.dirname(disk), stem + ext)
        if not os.path.isfile(sibling):
            _empty_file(name)
            return "empty"
        with open(sibling, "rb") as src:
            _write_whole(name, lambda: src.read(1 << 20))
        return "disk"
    else:
        archive = os.path.join(os.path.dirname(disk), stem + "_attachments.zip")
        if not os.path.isfile(archive):
            _empty_file(name)
            return "empty"
    base = os.path.basename(name).lower()
    with zipfile.ZipFile(archive) as zf:
        member = next((m for m in zf.namelist()
                       if (m.lower().endswith(ext) if aux else os.path.basename(m).lower() == base)), None)
        if member is None:
            _empty_file(name)
            return "empty"
        with zf.open(member) as src:
            _write_whole(name, lambda: src.read(1 << 20))
    return "disk"


def _is_auxiliary(name: str) -> bool:
    storage = QgsProject.instance().auxiliaryStorage()
    current = storage.currentFileName() if storage is not None else ""
    return bool(current) and _key(name) == _key(current)


def _pending_aux_edits(project) -> int:
    count = 0
    for layer in project.mapLayers().values():
        aux = layer.auxiliaryLayer() if hasattr(layer, "auxiliaryLayer") else None
        if aux is not None and aux.isModified():
            count += 1
    return count


def _empty_file(name: str) -> None:


    if name.lower().endswith("_styles.db"):
        try:
            from qgis.core import QgsStyle

            if QgsStyle().createDatabase(name):
                return
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Style database not created, an empty file stands in ({name}): {exc}")
    _own_folder(os.path.dirname(name))
    with _create_new(name):
        pass



_SETTLE_LIMIT_S = 5.0


class SaveGuard(QObject):


    def __init__(self, iface, busy=None, keep_layers=None, writing=None):
        super().__init__()
        self._iface = iface
        self._close_event = enum_member(QEvent, "Type", "Close")
        self._save_events = tuple(enum_member(QEvent, "Type", name)
                                  for name in ("Shortcut", "MouseButtonPress", "Show"))
        self._busy = busy or (lambda: False)
        self._keep_layers = keep_layers
        self._writing = writing or (lambda: 0)
        self._watched: list = []
        self._menus: list = []
        self._app = None
        self._blocker = None
        self._pending: dict | None = None
        self._quitting = False
        self._restored = self._restored_for_write = False
        self._bar_item = None
        self._button = None
        self._offered = set()
        self._project = None
        self._project_token = object()
        self._settle_timer = one_shot(self, self._settle, 0)
        self._quit_timer = one_shot(self, self._end_quit_turn, 0)


    def install(self) -> None:
        _temp_path()
        _note_held(_project_temp_files(QgsProject.instance()))
        window = self._iface.mainWindow()
        self._watch(window)
        for name in _SAVE_ACTIONS:
            action = window.findChild(_qaction(), name) if window is not None else None
            if action is None:
                continue
            self._watch(action)
            widgets = getattr(action, "associatedWidgets", None) or getattr(action, "associatedObjects", None)
            for widget in (widgets() if widgets else []):
                self._watch(widget)

                show = getattr(widget, "aboutToShow", None)
                if show is not None and widget not in self._menus:
                    show.connect(self._before_menu)
                    self._menus.append(widget)
        app = QCoreApplication.instance()
        if app is not None and hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(self._on_app_state)
            self._app = app
        self._project = project = QgsProject.instance()
        project.cleared.connect(self._clear_project)
        project.writeProject.connect(self._on_write)
        project.readProject.connect(self._on_read)
        try:
            from qgis.gui import QgsApplicationExitBlockerInterface

            guard = self

            class _RunBlocker(QgsApplicationExitBlockerInterface):
                def allowExit(self):  # noqa: N802
                    return guard.allow_exit()

            self._blocker = _RunBlocker()
            self._iface.registerApplicationExitBlocker(self._blocker)
        except Exception as exc:  # noqa: BLE001
            self._blocker = None
            log_warning(f"Quit question not installed: {exc}")

    def uninstall(self) -> None:
        for obj in self._watched:
            try:
                obj.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched = []
        for menu in self._menus:
            disconnect_quietly(menu, "aboutToShow", self._before_menu)
        self._menus = []
        if self._app is not None:
            disconnect_quietly(self._app, "applicationStateChanged", self._on_app_state)
            self._app = None
        project, self._project = self._project, None
        if not qt_deleted(project):
            disconnect_quietly(project, "cleared", self._clear_project)
            disconnect_quietly(project, "writeProject", self._on_write)
            disconnect_quietly(project, "readProject", self._on_read)
        if self._blocker is not None:
            try:
                self._iface.unregisterApplicationExitBlocker(self._blocker)
            except Exception:  # nosec B110
                pass
            self._blocker = None
        self._clear_project()

    def _clear_project(self) -> None:
        self._project_token = object()
        self._settle_timer.stop()
        self._quit_timer.stop()
        self._pending = None
        qgz_hold.end()
        self._restored = self._restored_for_write = self._quitting = False
        self._drop_bar()

    def _watch(self, obj) -> None:
        if obj is not None and obj not in self._watched:
            obj.installEventFilter(self)
            self._watched.append(obj)


    def eventFilter(self, obj, event):  # noqa: N802
        try:
            kind = event.type()
            if kind == self._close_event and obj is self._iface.mainWindow():
                self._quitting = True
                self._check_temp("quit")

                self._quit_timer.start()
            elif kind in self._save_events:
                now = time.monotonic()
                if now - getattr(self, "_last_temp_check", 0.0) >= 5.0:
                    self._last_temp_check = now
                    self._check_temp("save")
        except Exception:  # nosec B110
            pass
        return False

    def _check_temp(self, where: str) -> None:
        if temp_folder_ready(where):
            self._restored = self._restored_for_write = True

    def _before_menu(self) -> None:
        self._check_temp("save")

    def _on_app_state(self, state) -> None:
        from qgis.PyQt.QtCore import Qt

        if state == Qt.ApplicationState.ApplicationActive:
            self._check_temp("focus")

    def _end_quit_turn(self) -> None:
        self._quitting = False

    def _on_write(self, doc=None) -> None:
        project = QgsProject.instance()
        name = project.fileName() or ""
        if _is_own_copy(name) or _gathered_sections(doc):
            return
        self._check_temp("write")
        qgz_hold.begin(name, _temp_path, keep=self._project.projectStorage() is None)
        self._write_level = self.thread().loopLevel()
        if self._pending is None:
            self._settle_timer.start(0)


        previous = self._pending
        busy = bool(self._busy())
        extension = os.path.splitext(name)[1].lower().lstrip(".")
        self._pending = {
            "at": time.monotonic(), "during_run": busy, "while_quitting": self._quitting,
            "format": (extension if extension in ("qgz", "qgs") else "other") if name else "none",
            "restored": self._restored_for_write,
            "offer_layers": previous["offer_layers"] if previous is not None else not busy and not self._quitting,
        }
        self._restored_for_write = False

    def _save_over(self, error: bool) -> bool:
        over = qgz_hold.over(error)
        inside = self.thread().loopLevel() > self._write_level
        if over is None:
            return not inside

        return over or (not inside and time.monotonic() - self._pending["at"] > _SETTLE_LIMIT_S)

    def _settle(self) -> None:
        project = self._project
        if self._pending is None or qt_deleted(project):
            self._pending = None
            qgz_hold.end()
            return
        error = project.error() or ""
        if not self._save_over(bool(error)):
            self._settle_timer.start(50)
            return
        pending, self._pending = self._pending, None
        cut_short = qgz_hold.end(failed=bool(error)) and not error
        if cut_short:
            error = "The archive was cut short"
            self._iface.messageBar().pushCritical(
                tr("Project not saved"),
                tr("QGIS could not write the whole file: the disk may be full. The file you saved before is back. "
                   "Free some space, then save again."))
        if qgz_hold.kept:
            folder, qgz_hold.kept = qgz_hold.kept, ""
            self._iface.messageBar().pushCritical(
                tr("Project not saved"),
                tr("The project's file is damaged or gone. What is left of the last save is in {folder}").format(
                    folder=os.path.normpath(folder)))
        on_disk = project.fileName() if error and project.projectStorage() is None else ""
        temporary = self._temporary_layers()
        props = {
            "ok": not error, "error_code": error_code(error, on_disk), "during_run": pending["during_run"],
            "while_quitting": pending["while_quitting"], "format": pending["format"],
            "temp_folder_restored": pending["restored"], "agent_temp_layers": len(temporary),
            "qgis_temp_layers": _in_qgis_temp(project),
            "duration_ms": int((time.monotonic() - pending["at"]) * 1000),
        }
        if error:
            props["error_class"] = error_class(error)
        self._restored = False
        telemetry.track(ev.PROJECT_SAVE_FINISHED, props, flush_now=bool(error))
        global unsaved_aux_edits
        if unsaved_aux_edits:
            unsaved_aux_edits = 0
            self._iface.messageBar().pushWarning(
                tr("Label positions not saved"),
                tr("QGIS's temporary folder was deleted: labels or diagrams moved since the last save were not saved. "
                   "Move them again, then save."))
        if error:
            log_warning(f"QGIS could not save the project: {error}")
        elif temporary and pending["offer_layers"]:
            self._name_temporary(temporary)
        elif not temporary:


            self._drop_bar()


    def _temporary_layers(self) -> list:



        from ..core.snapshot_features import held_features

        memory, scratch = scratch_layers(QgsProject.instance())
        kept = []
        for layer in memory:
            if layer.customProperty(ZONE_PROPERTY) or layer.customProperty("skipMemoryLayersCheck"):
                continue
            if layer.featureCount() != 0 or (layer.subsetString() and held_features(layer) != 0):
                kept.append(layer)
        return kept + list(scratch)

    def _name_temporary(self, layers: list, failed=False) -> None:
        names = ", ".join(layer.name() for layer in layers[:3]) + ("..." if len(layers) > 3 else "")
        text = tr("{n} temporary layer(s) ({names}) are not on disk: they are lost when the project "
                  "closes.").format(n=len(layers), names=names)
        if any(isinstance(layer, QgsVectorLayer) and layer.isEditable() for layer in layers):
            text += " " + tr("Finish editing the layers you want to keep, then try again.")
        bar = self._iface.messageBar()
        try:
            from qgis.core import Qgis
            from qgis.PyQt.QtWidgets import QPushButton

            self._drop_bar()
            item = bar.createMessage(tr("Temporary layers not kept") if failed else tr("Project saved"), text)
            if self._keep_layers is not None and not self._busy():
                button = QPushButton(tr("Keep them in a file"))
                self._button = button
                self._offered = {layer.id() for layer in layers}
                button.clicked.connect(self._keep)
                item.layout().addWidget(button)
            self._bar_item = bar.pushWidget(item, Qgis.MessageLevel.Warning, 0)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Temporary layers not shown: {exc}")
        log(f"Saved with temporary layers: {names}")

    def _keep(self) -> None:
        if self._button is None or self.sender() is not self._button:
            return
        if self._busy():
            return

        offered = self._offered
        self._drop_bar()
        layers = [layer for layer in self._temporary_layers() if layer.id() in offered]
        if not layers:
            return
        requested = {layer.id() for layer in layers}
        token = self._project_token

        def finished():
            nonlocal token
            if token is not self._project_token:
                return
            token = None

            remaining = self._temporary_layers()
            failed = any(layer.id() in requested for layer in remaining)
            if failed:
                self._name_temporary(remaining, failed=True)
            elif any(not layer or not layer.isValid() for layer in map(self._project.mapLayer, requested)):
                return
            telemetry.track(ev.NOTICE_SHOWN, {"surface": "save_temp_bar", "kind": "info",
                                              "action": "keep_failed" if failed else "kept"})

        try:
            queued = self._keep_layers(layers, finished)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Temporary layers not queued: {exc}")
            queued = False
        if not queued:
            finished()

    def _drop_bar(self) -> None:
        self._button = None
        self._offered = set()
        item, self._bar_item = self._bar_item, None
        if item is not None:
            try:
                self._iface.messageBar().popWidget(item)
            except RuntimeError:
                pass


    def allow_exit(self) -> bool:


        self._check_temp("quit")
        busy = bool(self._busy())
        decision = "quit"
        if busy:
            from qgis.PyQt.QtWidgets import QMessageBox

            answer = QMessageBox.question(
                self._iface.mainWindow(), tr("AI Agent is still working"),
                tr("Your request is not finished. Quit QGIS and stop it?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            decision = "quit" if answer == QMessageBox.StandardButton.Yes else "stay"
        elif self._writing():


            from qgis.PyQt.QtWidgets import QMessageBox

            answer = QMessageBox.question(
                self._iface.mainWindow(), tr("AI Agent is still saving layers"),
                tr("{n} layer(s) are still being written beside the project. Quitting now loses them. Quit "
                   "anyway?").format(n=self._writing()),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            decision = "quit" if answer == QMessageBox.StandardButton.Yes else "stay"
        project = QgsProject.instance()
        telemetry.track(ev.QGIS_QUIT, {
            "run_active": busy, "decision": decision, "project_dirty": bool(project.isDirty()),
            "project_saved_once": bool(project.fileName()), "temp_folder_restored": self._restored,
            "agent_temp_layers": len(self._temporary_layers())}, flush_now=True)
        return decision == "quit"


    def _on_read(self, _doc=None) -> None:
        self._clear_project()
        project = QgsProject.instance()
        forget_held()
        _note_held(_project_temp_files(project))
        if _is_own_copy(project.fileName() or ""):
            return
        layers = list(project.mapLayers().values())
        dead = [layer for layer in layers if not layer.isValid()]
        if not dead:
            return
        roots = _temp_roots()
        in_temp = sum(1 for layer in dead if _under(str(layer.source() or ""), roots))
        in_scratch = sum(1 for layer in dead if _under(str(layer.source() or ""), roots[:1]))
        telemetry.track(ev.PROJECT_OPENED_DEAD_PATHS, {
            "layers": len(layers), "dead": len(dead), "dead_in_temp": in_temp,
            "dead_in_agent_tmp": in_scratch})


def _in_qgis_temp(project) -> int:



    root = _temp_path()
    if not root:
        return 0
    roots = [_key(root).rstrip("/") + "/"]
    scratch = [_key(policy.AGENT_TMP_DIR).rstrip("/") + "/"]
    count = 0
    for layer in project.mapLayers().values():
        source = str(layer.source() or "")
        if _under(source, roots) and not _under(source, scratch):
            count += 1
    return count


def _qaction():
    from qgis.PyQt.QtWidgets import QAction

    return QAction


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).replace("\\", "/")


def _temp_roots() -> list:

    roots = [policy.AGENT_TMP_DIR, _temp_path()]
    return [_key(root).rstrip("/") + "/" for root in roots if root]


def _under(source: str, roots: list) -> bool:
    path = _key(source.split("|", 1)[0])
    return any(path.startswith(root) for root in roots)


def _gathered_sections(doc) -> bool:




    try:
        return doc is not None and not doc.documentElement().hasAttribute("version")
    except Exception:  # noqa: BLE001
        return False


def _is_own_copy(file_name: str) -> bool:

    if not file_name:
        return False
    try:
        from ..core.settings import account_dir

        return _key(file_name).startswith(_key(os.path.dirname(account_dir())).rstrip("/") + "/")
    except Exception:  # noqa: BLE001
        return False
