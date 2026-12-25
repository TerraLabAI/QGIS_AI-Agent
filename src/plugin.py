# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import contextlib
import importlib
import os
import sys
import time

from qgis.core import Qgis, QgsApplication
from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer
from qgis.PyQt.QtGui import QIcon, QKeySequence
from qgis.PyQt.QtWidgets import QAction, QApplication, QDockWidget, QMenu

from . import LOADED_AT, plugin_self_update
from .api.terralab_client import HARD_CONNECTIVITY_CODES
from .core import i18n, policy, telemetry, tuning
from .core import telemetry_events as ev
from .core.logger import log, log_warning, start_log_capture, stop_log_capture
from .core.qt_compat import disconnect_quietly, enum_member, qt_deleted
from .core.served_state import PRODUCT_ID, set_server_config
from .core.settings import Settings
from .core.task_start import add_task
from .ui.shared import TOGGLE_DOCK_OBJECT, TOGGLE_PANEL_KEYS
from .ui.terralab_menu import (
    add_plugin_to_menu,
    add_to_plugins_menu,
    get_or_create_terralab_menu,
    remove_from_plugins_menu,
    remove_plugin_from_menu,
)
from .ui.terralab_toolbar import add_action_to_toolbar, get_or_create_terralab_toolbar, remove_action_from_toolbar

PLUGIN_NAME = "AI Agent"


DEFAULT_SHORTCUT = TOGGLE_PANEL_KEYS
_DOCK_AREA = getattr(getattr(Qt, "DockWidgetArea", Qt), "RightDockWidgetArea", getattr(Qt, "RightDockWidgetArea", 2))



_DOCK_MIN_HEIGHT_SHARE = 0.5
_DOCK_HEIGHT_SHARE = 0.85
_DOCK_WIDTH_PX = 400








_CONFIG_REFRESH_MS = 30 * 60 * 1000
_CONFIG_MIN_GAP_S = 60.0



_CONFIG_REFRESH_MS_RANGE = (60_000, 24 * 60 * 60 * 1000)
_CONFIG_MIN_GAP_S_RANGE = (5.0, 3600.0)


_CARD_RECALL_S = 60

_RELEASE_READ_DELAY_MS = 3000


def tr(text: str) -> str:
    return QCoreApplication.translate("AIAgentPlugin", text)





_NEXT_TURN_MS = 1


_IMPORT_SLICE_S = 0.04


_PANEL_MODULES = ("ui.bubbles", "ui.chat_panel", "ui.dock", "agent.controller")



def _close_live_detections() -> None:
    from .geoai import seg_live

    seg_live.close_all()

class AIAgentPlugin:
    def __init__(self, iface):
        self.iface = iface

        from .core import crash_note
        crash_note.start()

        from .core import datum_choice
        datum_choice.restore_after_crash()
        self.plugin_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


        from .core.host_platform import plugin_version
        plugin_version()
        self.action = None
        self.dock = None
        self.controller = None
        self.map_hooks = None
        self.locator_filter = None
        self.options_factory = None
        self.registry = None
        self.terralab_toolbar = None
        self.terralab_menu = None
        self._settings = None
        self._unloading = False
        self._config_task = None
        self._config_again = False
        self._shortcut_registered = False
        self._config_refresh_timer = None
        self._approval_waits = False
        self._recall_timer = None
        self._shown_update_version = ""
        self._suppressed_update_versions: set[str] = set()
        self._update_refresh_requested = False
        self._update_no_repository = False
        self._update_list_waits = 0
        self._update_refresh_timer = None
        self._released_version = ""
        self._release_reply = None
        self._config_failure_reported = False
        self._loaded_at = time.monotonic()
        self._config_asked_at = None
        self._startup_watch = None
        self._palette_filter = None
        self._dock_wired = False

        self._click_open_pending = False

        self._ahead: list | None = None
        self._ahead_then: list = []
        self._ahead_tools_s = 0.0
        self._ahead_panel_s = 0.0
        self._telemetry_started = False
        self._early_account = None


        self._load_ms = None
        self._open_began = 0.0
        self._open_facts: dict = {}

    def _register_shortcut(self, sequence: str) -> bool:

        register = getattr(self.iface, "registerMainWindowAction", None)
        if register is None:
            return False
        try:
            register(self.action, sequence)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shortcut not registered with QGIS: {exc}")
            return False
        self._shortcut_registered = True
        return True

    def _unregister_shortcut(self) -> None:
        if not self._shortcut_registered:
            return
        self._shortcut_registered = False
        unregister = getattr(self.iface, "unregisterMainWindowAction", None)
        if unregister is None:
            return
        try:
            unregister(self.action)
        except Exception:  # nosec B110
            pass



    @property
    def panel(self):

        return self.dock.panel if self.dock is not None else None

    def initGui(self):
        i18n.install()
        start_log_capture()
        with contextlib.suppress(Exception):
            from .core.telemetry_errors import install_excepthooks

            install_excepthooks()


        try:
            from .core import stalls

            stalls.start_from_environment()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Stall profiler not started: {exc}")
        try:
            from .core import vsi

            vsi.size_block_cache()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Remote block cache not sized: {exc}")
        try:
            from osgeo import osr

            from .core.crs_ref import ensure_osr_proj_paths



            ensure_osr_proj_paths(osr)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"PROJ search paths not synced: {exc}")
        icon_path = os.path.join(self.plugin_dir, "icons", "icon.png")
        try:
            icon = QIcon(icon_path) if os.path.exists(icon_path) else QgsApplication.getThemeIcon("/mActionOptions.svg")

            large = os.path.join(self.plugin_dir, "icons", "icon@4x.png")
            if os.path.exists(icon_path) and os.path.exists(large):
                icon.addFile(large)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Plugin icon not loaded: {exc}")
            icon = QIcon()
        self.action = QAction(icon, PLUGIN_NAME, self.iface.mainWindow())
        self.action.setObjectName(TOGGLE_DOCK_OBJECT)
        self.action.setToolTip("AI Agent by TerraLab\n" + tr("Your AI agent inside QGIS"))
        self.action.setWhatsThis(tr("Open AI Agent: ask, and it does the work in QGIS."))



        if not self._register_shortcut(DEFAULT_SHORTCUT):
            self.action.setShortcut(QKeySequence(DEFAULT_SHORTCUT))
            shortcut_context = getattr(getattr(Qt, "ShortcutContext", Qt), "ApplicationShortcut", None)
            if shortcut_context is not None:
                self.action.setShortcutContext(shortcut_context)
        self.action.triggered.connect(self.toggle_dock)
        try:
            from .tools.save_guard import SaveGuard

            self._save_guard = SaveGuard(self.iface, busy=self._run_open, keep_layers=self._keep_layers,
                                         writing=self._layers_writing)
            self._save_guard.install()
        except Exception as exc:  # noqa: BLE001
            self._save_guard = None
            log_warning(f"Save and quit guard not installed: {exc}")
        self._install_host_hooks()
        try:



            from qgis.core import QgsProject

            QgsProject.instance().writeProject.connect(self._on_project_write_zone)
            QgsProject.instance().readProject.connect(self._on_project_read_zone)
            QgsProject.instance().readProject.connect(self._on_project_read_recovery)
            QgsProject.instance().cleared.connect(self._on_project_cleared_recovery)
            self._on_project_read_zone()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shared zone hooks not installed: {exc}")
        try:
            from .ui.locator import register as register_locator

            self.locator_filter = register_locator(self.iface, self._show_dock, self._prefill_composer)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Locator filter not installed: {exc}")
        try:
            from .ui.options_page import register as register_options

            self.options_factory = register_options(self.iface, icon, self._show_dock, self.open_settings)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Options page not installed: {exc}")

        try:
            self.terralab_toolbar = get_or_create_terralab_toolbar(self.iface)
            add_action_to_toolbar(self.terralab_toolbar, self.action, PRODUCT_ID)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shared toolbar unavailable: {exc}")
            self.terralab_toolbar = None
        if self.terralab_toolbar is None:
            self.iface.addToolBarIcon(self.action)

        try:
            self.terralab_menu = get_or_create_terralab_menu(self.iface.mainWindow())
            add_plugin_to_menu(self.terralab_menu, self.action, PRODUCT_ID)
            add_to_plugins_menu(self.iface, self.action)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shared menu unavailable: {exc}")
            self.terralab_menu = None
        if self.terralab_menu is None:
            self.iface.addPluginToMenu("AI Agent by TerraLab", self.action)
        self._note_version_change()
        settings = self._settings or Settings()
        if settings.dock_visible:


            try:
                from .core.ws_client import prewarm_tls

                prewarm_tls(settings.server_url)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"TLS context not prepared ahead: {exc}")




        try:
            import threading

            from .core.security import temp_roots

            threading.Thread(target=temp_roots, name="ai-agent-temp-roots", daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Temp roots not read ahead: {exc}")



        self._open_once_started()
        QTimer.singleShot(_RELEASE_READ_DELAY_MS, self._read_released)
        QTimer.singleShot(_RELEASE_READ_DELAY_MS, self._tidy_folders)


        self._load_ms = int((time.monotonic() - LOADED_AT) * 1000)

    def _tidy_folders(self) -> None:

        if self._unloading:
            return
        try:
            from .core import background

            policy.prune_agent_scratch_dirs(run_off_thread=background.run_off_thread)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Scratch folder prune not started: {exc}")
        try:



            from .core.snapshot import prune_soon

            prune_soon()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Snapshot prune not started: {exc}")
        try:



            from .ui.shared import drop_legacy_cache_dir

            drop_legacy_cache_dir()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Old cache folder not cleared: {exc}")
        self._on_project_read_recovery()

    def _open_once_started(self) -> None:










        if not self._qgis_started():
            signal = getattr(self.iface, "initializationCompleted", None)
            try:
                signal.connect(self._on_initialization_completed)
                self._startup_watch = signal
                return
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Start-up wait not installed: {exc}")
        QTimer.singleShot(0, self._open_at_startup)

    def _qgis_started(self) -> bool:






        from qgis.PyQt.QtCore import QThread

        try:
            if QThread.currentThread().loopLevel() > 0:
                return True
        except Exception:  # nosec B110
            pass
        try:
            return bool(self.iface.mainWindow().isVisible())
        except Exception:  # noqa: BLE001
            return True

    def _on_initialization_completed(self) -> None:
        self._drop_startup_watch()
        QTimer.singleShot(0, self._open_at_startup)

    def _drop_startup_watch(self) -> None:


        signal, self._startup_watch = self._startup_watch, None
        if signal is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                signal.disconnect(self._on_initialization_completed)

    def _note_version_change(self) -> None:





        try:
            from .core.host_platform import plugin_version

            settings = self._settings or Settings()
            self._settings = settings
            current = plugin_version()
            previous = settings.last_run_version
            if previous != current:
                if previous:
                    telemetry.track(ev.PLUGIN_UPDATED, {
                        "previous_version": previous,
                        "via": "one_click" if settings.update_pressed == current else "other"})
                settings.update_pressed = ""
                settings.last_run_version = current
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Version bookkeeping skipped: {exc}")

    def _open_at_startup(self, registry_turn_done: bool = False):


        if self._unloading:
            return
        settings = self._settings or Settings()
        if self.dock is None and not settings.dock_visible and not self._panel_returns(settings):
            self._start_hidden()
            return
        self._mark_open("startup")
        if not registry_turn_done and self.registry is None and self.dock is None:



            self._import_then(lambda: self._build_then(lambda: self._open_at_startup(True)))
            return
        created = self.dock is None
        self._ensure_dock()
        if self.dock is None:
            return
        settings = self._settings or Settings()


        if created:
            self.dock.setVisible(settings.dock_visible)
        self._wire_dock()

    @staticmethod
    def _panel_returns(settings) -> bool:






        until = settings.panel_return_until
        if not until:
            return False
        settings.panel_return_until = 0
        if time.time() > until:
            return False
        settings.dock_visible = True
        return True

    def _start_hidden(self) -> None:










        began = time.monotonic()
        self._settings = self._settings or Settings()
        self._install_map_hooks()
        try:
            from .api.account import Account

            account = Account(self._settings)
            telemetry.set_auth_provider(account.get_auth_header)
            telemetry.new_session()
            telemetry.start_flush_timer()
            self._telemetry_started = True


            signed_in = account.has_activation_key
            telemetry.track(ev.PLUGIN_OPENED, {"signed_in": signed_in, "panel_visible": False,
                                               "load_ms": self._load_ms,
                                               "start_ms": int((time.monotonic() - began) * 1000)})
            self._early_account = account
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Session telemetry not started: {exc}")

    def _wire_dock(self) -> None:

        if self.dock is None or self._dock_wired:
            return
        self._dock_wired = True
        self.dock.visibilityChanged.connect(self._remember_visibility)
        self.dock.visibilityChanged.connect(self._on_dock_visibility_changed)
        if not self.dock.isHidden():


            self._remember_visibility()
        if self.dock.isVisible():
            self._on_dock_visibility_changed(True)

    def _remember_visibility(self, _visible: bool = False):








        if (self._unloading or self._settings is None or self.dock is None
                or not self.iface.mainWindow().isVisible()):
            return
        try:
            self._settings.dock_visible = not self.dock.isHidden()
        except RuntimeError:  # nosec B110
            pass

    def _on_dock_visibility_changed(self, visible: bool) -> None:






        if self._unloading:
            return
        if not visible:
            if self._config_refresh_timer is not None:
                self._config_refresh_timer.stop()
            return

        QTimer.singleShot(0, self._fit_dock)
        min_gap_s = tuning.threshold("config_min_gap_s", _CONFIG_MIN_GAP_S, *_CONFIG_MIN_GAP_S_RANGE)
        asked = self._config_asked_at
        if asked is None or time.monotonic() - asked >= min_gap_s:
            self._refresh_server_config()

        plugin_self_update.offer_upgradeable_update(self)
        if self._config_refresh_timer is None:
            self._config_refresh_timer = QTimer(self.dock)
            self._config_refresh_timer.timeout.connect(self._refresh_server_config)
        self._config_refresh_timer.setInterval(
            tuning.threshold("config_refresh_ms", _CONFIG_REFRESH_MS, *_CONFIG_REFRESH_MS_RANGE))
        if not self._config_refresh_timer.isActive():
            self._config_refresh_timer.start()

    def _fit_dock(self) -> None:











        dock = self.dock
        if dock is None or self._unloading:
            return
        try:
            window = self.iface.mainWindow()
            if dock.isFloating() or not dock.isVisible() or window is None:
                return
            from .ui.font_scale import scale_px_length

            area = window.dockWidgetArea(dock)
            left, right = dock.x(), dock.x() + dock.width()



            direct = enum_member(Qt, "FindChildOption", "FindDirectChildrenOnly")
            column = [QDockWidget.geometry(other)
                      for other in window.findChildren(QDockWidget, options=direct)
                      if not qt_deleted(other) and QDockWidget.isVisible(other)
                      and not QDockWidget.isFloating(other) and window.dockWidgetArea(other) == area]
            column = [g for g in column if g.x() < right and left < g.x() + g.width()]
            if not column:
                return
            height = max(g.y() + g.height() for g in column) - min(g.y() for g in column)
            if dock.height() < height * _DOCK_MIN_HEIGHT_SHARE:
                window.resizeDocks([dock], [int(height * _DOCK_HEIGHT_SHARE)],
                                   enum_member(Qt, "Orientation", "Vertical"))
            width = scale_px_length(_DOCK_WIDTH_PX)
            if dock.width() < width:
                window.resizeDocks([dock], [width], enum_member(Qt, "Orientation", "Horizontal"))
        except (RuntimeError, AttributeError, ValueError, TypeError) as exc:
            log_warning(f"Panel size not adjusted: {exc}")

    def _on_account_changed(self, *_args) -> None:


        if self._unloading:
            return
        if self._config_task is not None and self._config_task.is_active():
            self._config_again = True
            return
        self._refresh_server_config()

    def _refresh_server_config(self) -> None:
        if self._config_task is not None and self._config_task.is_active():
            return
        self._config_again = False
        self._config_asked_at = time.monotonic()
        try:
            from .api.account import GenericRequestTask
            from .api.terralab_client import TerraLabClient

            locale = self._settings.locale if self._settings is not None else ""
            account = self.controller.account if self.controller is not None else None
            auth = account.get_auth_header() if account is not None else {}
            task = GenericRequestTask(
                tr("Refreshing AI Agent settings"),
                lambda: TerraLabClient().get_config(lang=locale, auth=auth),
                hidden=True,
            )
            task.succeeded.connect(self._on_server_config_loaded)
            task.failed.connect(self._on_server_config_failed)
            self._config_task = task
            add_task(task)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Could not refresh AI Agent settings: {exc}")

    def _on_server_config_failed(self, message: str, code: str) -> None:

        if self._unloading:
            return
        log_warning(f"AI Agent settings not refreshed ({code}): {message}")
        if self._config_again:
            QTimer.singleShot(0, self._refresh_server_config)



        if str(code or "") in HARD_CONNECTIVITY_CODES:
            return
        if not self._config_failure_reported:
            self._config_failure_reported = True
            from .core.telemetry_errors import track_plugin_error

            track_plugin_error("config_refresh", str(code or "UNKNOWN"))

    def _on_server_config_loaded(self, payload: object) -> None:




        if self._unloading or not isinstance(payload, dict):
            return

        set_server_config(payload)
        if self.panel is not None:
            self.panel.apply_server_config(payload)
        plugin_self_update.offer_upgradeable_update(self, payload)
        if self._config_again:

            QTimer.singleShot(0, self._refresh_server_config)

    def _read_released(self) -> None:



        plugin_self_update.read_released_once(self)

    def _on_plugin_repository_checked(self) -> None:




        plugin_self_update.on_plugin_repository_checked(self)

    @staticmethod
    def _forget_network_state() -> None:









        for module, name in (("net", "clear_cache"), ("net", "politeness_reset"),
                             ("net", "forget_link_state"), ("net", "close_idle_connections"),
                             ("security_urls", "forget_resolved_hosts"), ("security", "forget_resolved_roots")):
            try:
                target = __import__(f"{__package__}.core.{module}", fromlist=[name])
                getattr(target, name)()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Network state not cleared on unload ({module}.{name}): {exc}")

    @staticmethod
    def _stop_report_bridge() -> None:

        from .core import report_bridge

        report_bridge.shutdown()

    @staticmethod
    def _stop_profiler() -> None:


        from .core import stalls

        stalls.stop()

    @staticmethod
    def _stop_snapshot_jobs() -> None:
        from .core import snapshot

        snapshot.shutdown()

    @staticmethod
    def _stop_style_watch() -> None:
        from .core import snapshot_style

        snapshot_style.shutdown()

    @staticmethod
    def _stop_snapshot_watch() -> None:
        from .core import snapshot_watch

        snapshot_watch.shutdown()

    @staticmethod
    def _stop_crash_recovery() -> None:
        from .core import crash_recovery

        crash_recovery.shutdown()

    @staticmethod
    def _stop_code_runtime() -> None:
        from .tools import code_runtime

        code_runtime.shutdown()

        isolated = sys.modules.get(f"{__package__}.tools.isolated_code")
        if isolated is not None:
            isolated.shutdown()

        layouts = sys.modules.get(f"{__package__}.tools.layout_child")
        if layouts is not None:
            layouts.shutdown()

    def _stop_save_guard(self) -> None:
        guard, self._save_guard = getattr(self, "_save_guard", None), None
        if guard is not None:
            guard.uninstall()

    def _run_open(self) -> bool:
        runs = getattr(self.controller, "_runs", None)
        return bool(runs is not None and runs.busy())

    @staticmethod
    def _layers_writing() -> int:
        scan = sys.modules.get(f"{__package__}.tools.scratch_scan")
        return len(scan.writing()) if scan is not None else 0

    def _keep_layers(self, layers, then) -> dict:
        from .tools.persist_tools import store_in_background


        return store_in_background(layers, self._run_open, save=True, then=then)




    _HOST_HOOKS = (
        ("3D view guard", "core.view3d_guard", "install", "shutdown"),

        ("layer removal watch", "core.layer_release", "watch_layer_removals", "stop_watching_layer_removals"),
        ("layout designer guard", "core.designer_guard", "install", "shutdown"),

        ("layout repair", "core.layout_repair", "install", "shutdown"),

        ("Processing run holds", "core.processing_holds", "install", "shutdown"),

        ("scratch layer fields", "core.memory_fields", "install", "shutdown"),

        ("half-way saves", "core.failed_save", "install", "shutdown"),

        ("CSV reads before a save", "core.file_opens", "install", "shutdown"),

        ("project read watch", "core.project_read", "install", "shutdown"),
        ("streamed raster fallback", "tools.stream_fallback", "install", "shutdown"),

        ("vector tile scale limit", "core.vector_tile_scale", "install", "shutdown"),


        ("data key", "core.data_access", "install", "uninstall"),

        ("fetch timings", "core.net_timing", "install", "uninstall"),

        ("account paths in GDAL", "core.accounts", "forget_gdal", "forget_gdal"),
    )

    def _install_host_hooks(self) -> None:
        for what, module, install, _remove in self._HOST_HOOKS:
            try:
                getattr(importlib.import_module(f"{__package__}.{module}"), install)()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"{what} not installed: {exc}")

    def _remove_host_hooks(self) -> None:
        for what, module, _install, remove in reversed(self._HOST_HOOKS):
            try:
                getattr(importlib.import_module(f"{__package__}.{module}"), remove)()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Unload ({what}): {exc}")

    @staticmethod
    def _stop_dependency_installs() -> None:



        from .tools import deps_tools

        deps_tools.shutdown()

    @staticmethod
    def _stop_processing_tasks() -> None:






        import sys



        module = sys.modules.get(__package__ + ".tools.processing_run")
        if module is None:
            return
        asked = module.shutdown()
        if asked:
            log_warning(f"Unload: asked {asked} background algorithm(s) to stop")

    @staticmethod
    def _stop_geocode_tasks() -> None:

        import sys

        module = sys.modules.get(__package__ + ".tools.gis_case_tools")
        if module is None:
            return
        asked = module.shutdown()
        if asked:
            log_warning(f"Unload: asked {asked} geocode task(s) to stop")

    def _install_palette_filter(self, check) -> None:

        from qgis.PyQt.QtCore import QEvent, QObject

        kinds = (QEvent.Type.ApplicationPaletteChange, QEvent.Type.PaletteChange)

        class _PaletteFilter(QObject):
            def eventFilter(self, _watched, event):  # noqa: N802
                if event.type() in kinds:
                    check()
                return False

        window = self.iface.mainWindow()
        palette_filter = _PaletteFilter(window)
        window.installEventFilter(palette_filter)
        self._palette_filter = palette_filter

    def _remove_palette_filter(self) -> None:
        palette_filter = getattr(self, "_palette_filter", None)
        self._palette_filter = None
        if palette_filter is None:
            return
        with contextlib.suppress(AttributeError, RuntimeError):
            self.iface.mainWindow().removeEventFilter(palette_filter)
            palette_filter.deleteLater()

    def _drop_window_watches(self, dock) -> None:









        from qgis.PyQt.QtGui import QGuiApplication

        check = getattr(dock, "_theme_watch", None)
        if check is not None:
            with contextlib.suppress(AttributeError, TypeError, RuntimeError):
                QGuiApplication.instance().paletteChanged.disconnect(check)
            with contextlib.suppress(AttributeError, TypeError, RuntimeError):
                QGuiApplication.styleHints().colorSchemeChanged.disconnect(check)
        self._remove_palette_filter()
        repaint = getattr(dock, "_screen_watch", None)
        if repaint is None:
            return
        handles = []
        with contextlib.suppress(AttributeError, RuntimeError):
            handles.append(dock.window().windowHandle())
        with contextlib.suppress(AttributeError, RuntimeError):
            handles.append(self.iface.mainWindow().windowHandle())
        for handle in {id(h): h for h in handles if h is not None}.values():
            with contextlib.suppress(TypeError, RuntimeError):
                handle.screenChanged.disconnect(repaint)

    @staticmethod
    def _drop_package_modules() -> None:











        import sys

        root = __name__.partition(".")[0]
        for name in [key for key in sys.modules if key == root or key.startswith(root + ".")]:
            sys.modules.pop(name, None)



    _UNLOAD_STOPS = (
        ("stall profiler", "_stop_profiler"),
        ("snapshot jobs", "_stop_snapshot_jobs"),
        ("style watch", "_stop_style_watch"),
        ("snapshot watch", "_stop_snapshot_watch"),
        ("host hooks", "_remove_host_hooks"),
        ("save and quit guard", "_stop_save_guard"),
        ("dependency installs", "_stop_dependency_installs"),
        ("background algorithms", "_stop_processing_tasks"),
        ("geocode tasks", "_stop_geocode_tasks"),
        ("report bridge", "_stop_report_bridge"),
        ("code runtime", "_stop_code_runtime"),
        ("crash recovery copy", "_stop_crash_recovery"),
    )

    def unload(self):
        self._unloading = True
        with contextlib.suppress(Exception):
            from .core import crash_note
            crash_note.stop()
        with contextlib.suppress(Exception):

            from .core import canvas_glide
            canvas_glide.stop()
        try:
            from .core import crash_note

            telemetry.track(ev.PLUGIN_UNLOADED, {
                "session_ms": int((time.monotonic() - self._loaded_at) * 1000),
                "reason": "qgis_quit" if crash_note.quitting() else "unloaded"})
            telemetry.flush(final=True)
        except Exception:  # nosec B110
            pass
        stop_log_capture()
        with contextlib.suppress(Exception):
            from .core.telemetry_errors import restore_excepthooks

            restore_excepthooks()
        with contextlib.suppress(Exception):
            self._on_approval_waiting(False)
        with contextlib.suppress(Exception):
            self._drop_bar_item("_finished_bar_item")
        with contextlib.suppress(Exception):
            from .core import notify_sound
            notify_sound.release()
        for _what, name in self._UNLOAD_STOPS:
            try:
                getattr(self, name)()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Unload: {exc}")
        self._forget_network_state()
        with contextlib.suppress(Exception):

            from .core import sibling_sign_in
            sibling_sign_in.cancel(PRODUCT_ID)
        if self._update_refresh_requested:

            with contextlib.suppress(Exception):
                from pyplugin_installer.installer_data import repositories

                repositories.checkingDone.disconnect(self._on_plugin_repository_checked)
        if self._update_refresh_timer is not None:
            with contextlib.suppress(RuntimeError):
                self._update_refresh_timer.stop()
            self._update_refresh_timer = None
        with contextlib.suppress(Exception):
            from .ui.plugin_self_update import cancel_pending_updates
            cancel_pending_updates()
        with contextlib.suppress(Exception):
            from .ui.library import pictures
            pictures.shutdown()
        if self._release_reply is not None:

            with contextlib.suppress(RuntimeError, TypeError):
                self._release_reply.finished.disconnect()
            with contextlib.suppress(RuntimeError):
                self._release_reply.abort()
            with contextlib.suppress(RuntimeError):
                self._release_reply.deleteLater()
            self._release_reply = None
        if self._config_refresh_timer is not None:
            with contextlib.suppress(RuntimeError):
                self._config_refresh_timer.stop()
            self._config_refresh_timer = None
        if self._config_task is not None:


            disconnect_quietly(self._config_task, "succeeded", self._on_server_config_loaded)
            disconnect_quietly(self._config_task, "failed", self._on_server_config_failed)
            try:
                self._config_task.cancel()
            except Exception:  # nosec B110
                pass
            self._config_task = None






        for label, step in (
            ("start-up wait", self._drop_startup_watch),
            ("i18n", i18n.uninstall),
            ("layer address check", self._remove_layer_egress),
            ("shared zone hooks", self._remove_zone_hooks),
            ("map hooks", self._remove_map_hooks),
            ("locator", self._remove_locator),
            ("options page", self._remove_options_page),
            ("live detection layers", _close_live_detections),
        ):
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Unload ({label}): {exc}")
        if self.controller is not None:
            try:
                self.controller.shutdown()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Controller shutdown: {exc}")
        elif self._telemetry_started:


            with contextlib.suppress(Exception):
                telemetry.shutdown()
        self._early_account = None
        if self.dock is not None:
            self._drop_window_watches(self.dock)
            for slot in (self._remember_visibility, self._on_dock_visibility_changed):
                disconnect_quietly(self.dock, "visibilityChanged", slot)
            try:
                self.dock.cleanup()
            except (RuntimeError, AttributeError) as exc:
                log_warning(f"Dock cleanup: {exc}")
            try:
                self.iface.removeDockWidget(self.dock)
                self.dock.deleteLater()
            except (RuntimeError, AttributeError):
                pass
            self.dock = None
        self.controller = None
        if self.action is None:
            self._drop_package_modules()
            return
        self._unregister_shortcut()
        disconnect_quietly(self.action, "triggered", self.toggle_dock)
        if self.terralab_menu is not None:
            for fn in (lambda: remove_from_plugins_menu(self.iface, self.action),
                       lambda: remove_plugin_from_menu(self.terralab_menu, self.action, self.iface.mainWindow())):
                try:
                    fn()
                except (RuntimeError, AttributeError):
                    pass
            self.terralab_menu = None
        else:
            try:
                self.iface.removePluginMenu("AI Agent by TerraLab", self.action)
            except (RuntimeError, AttributeError) as exc:
                log_warning(f"Unload (plugin menu): {exc}")
        if self.terralab_toolbar is not None:
            try:
                remove_action_from_toolbar(self.terralab_toolbar, self.action, self.iface.mainWindow())
            except (RuntimeError, AttributeError):
                pass
            self.terralab_toolbar = None
        else:
            try:
                self.iface.removeToolBarIcon(self.action)
            except (RuntimeError, AttributeError) as exc:
                log_warning(f"Unload (toolbar icon): {exc}")
        try:
            self.action.deleteLater()
        except (RuntimeError, AttributeError):  # nosec B110
            pass
        self.action = None
        self._drop_package_modules()

    @staticmethod
    def _remove_layer_egress() -> None:
        from .core import layer_egress

        layer_egress.uninstall()

    @staticmethod
    def _on_project_read_zone(*_args) -> None:

        try:
            from .core import zone_of_interest

            zone_of_interest.restore_zone_layer()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shared zone not restored: {exc}")

    def _on_project_read_recovery(self, *_args) -> None:

        if self._unloading:
            return
        try:
            from .core import crash_recovery

            crash_recovery.offer(self.iface)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Recovery not offered: {exc}")

    @staticmethod
    def _on_project_cleared_recovery(*_args) -> None:
        with contextlib.suppress(Exception):
            from .core import crash_recovery

            crash_recovery.project_cleared()

    @staticmethod
    def _on_project_write_zone(*_args) -> None:

        try:
            from .core import zone_of_interest

            zone_of_interest.store_project_zone_shapes()
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Shared zone not stored: {exc}")

    def _remove_zone_hooks(self) -> None:
        from qgis.core import QgsProject

        project = QgsProject.instance()
        for signal, slot in ((project.writeProject, self._on_project_write_zone),
                             (project.readProject, self._on_project_read_zone),
                             (project.readProject, self._on_project_read_recovery),
                             (project.cleared, self._on_project_cleared_recovery)):
            with contextlib.suppress(TypeError, RuntimeError):
                signal.disconnect(slot)

    def _remove_map_hooks(self) -> None:
        hooks, self.map_hooks = self.map_hooks, None
        if hooks is not None:
            hooks.remove()

    def _remove_locator(self) -> None:
        located, self.locator_filter = self.locator_filter, None
        if located is not None:
            from .ui.locator import deregister as deregister_locator

            deregister_locator(self.iface, located)

    def _remove_options_page(self) -> None:
        factory, self.options_factory = self.options_factory, None
        if factory is not None:
            from .ui.options_page import deregister as deregister_options

            deregister_options(self.iface, factory)



    def _mark_open(self, how: str) -> None:


        if self.dock is None and not self._open_began:
            self._open_began = time.monotonic()
            self._open_facts["opened_by"] = how

    def _show_dock(self):

        self._mark_open("show")
        self._ensure_dock()
        if self.dock is None:
            return
        self.dock.show()
        self.dock.raise_()
        self._wire_dock()
        if self.panel is not None:
            self.panel.composer.focus_input()

    def _prefill_composer(self, text: str, chip=None):

        if self.panel is not None:
            self.panel.composer.add_prompt(text, chip)

    def _pin_chip(self, chip: dict):
        if self.panel is not None:
            self.panel.add_context_chip(chip)

    def toggle_dock(self):
        if self._click_open_pending:
            return
        if self.dock is None and self.registry is None and not self._unloading:





            self._mark_open("click")
            self._click_open_pending = True
            self._import_then(lambda: self._build_then(self._finish_click_open))
            return
        created = self.dock is None
        self._mark_open("click")
        self._ensure_dock()
        if self.dock is None:
            return

        if self.dock.isVisible() and not created:
            self.dock.hide()
            return
        self.dock.show()
        self.dock.raise_()
        self._wire_dock()

    def _finish_click_open(self) -> None:

        self._click_open_pending = False
        if self._unloading:
            return
        self._ensure_dock()
        if self.dock is None:
            return
        self.dock.show()
        self.dock.raise_()
        self._wire_dock()

    def _import_then(self, then) -> None:












        self._ahead_then.append(then)
        if self._ahead is not None:
            return
        names: list = []
        try:
            from . import tools

            names = tools.module_names(self._debug_tools())
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Tool modules not listed ahead: {exc}")
        self._ahead = [f"{__package__}.{name}" for name in reversed(_PANEL_MODULES)] + names[::-1]
        self._import_slice()

    def _import_slice(self) -> None:
        if self._unloading or self._ahead is None:
            return
        began = time.perf_counter()
        at = began
        while self._ahead and at - began < _IMPORT_SLICE_S:
            name = self._ahead.pop()
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001
                log_warning(f"{name} not imported ahead: {exc}")
            now = time.perf_counter()


            if len(self._ahead) < len(_PANEL_MODULES):
                self._ahead_panel_s += now - at
            else:
                self._ahead_tools_s += now - at
            at = now
        if self._ahead:
            QTimer.singleShot(_NEXT_TURN_MS, self._import_slice)
            return
        self._ahead = None
        thens, self._ahead_then = self._ahead_then, []
        for then in thens:
            then()

    def _build_then(self, finish) -> None:

        if self._unloading:
            return
        if self.registry is None:
            try:
                self.registry = self._build_registry()
            except Exception as exc:  # noqa: BLE001
                log_warning(f"Tool registry not built ahead of the panel: {exc}")
        QTimer.singleShot(_NEXT_TURN_MS, finish)

    @staticmethod
    def _debug_tools() -> bool:





        return os.environ.get("AI_AGENT_DEBUG_TOOLS", "") == "1"

    def _build_registry(self):
        began = time.monotonic()
        from .tools import build_registry

        include_debug = self._debug_tools()
        registry = build_registry(include_debug=include_debug)

        self._open_facts["registry_ms"] = int((time.monotonic() - began + self._ahead_tools_s) * 1000)
        log(f"Tool registry built: {len(registry.visible_names())} visible tools, "
            f"debug={include_debug}")
        return registry

    def _ensure_dock(self):
        if self.dock is not None or self._unloading:
            return
        dock = None
        try:
            if self.registry is None:
                self.registry = self._build_registry()
            began = time.monotonic()
            from .ui.dock import AIAgentDock

            try:
                dock = AIAgentDock(self.iface.mainWindow())
            except TypeError:
                dock = AIAgentDock()
            self._open_facts["dock_ms"] = int((time.monotonic() - began + self._ahead_panel_s) * 1000)
            began = time.monotonic()
            from .agent.controller import AgentController

            self._settings = Settings()
            self.controller = AgentController(self.iface, dock.panel, self.registry, self._settings)
            self.controller.layer_action_requested.connect(self._on_layer_action)
            self.controller.settings_requested.connect(self.open_settings)
            self.controller.settings_page_requested.connect(self.open_settings)
            self.controller.notice.connect(self._on_notice)
            self.controller.approval_waiting.connect(self._on_approval_waiting)
            self.controller.run_finished.connect(self._on_run_finished)
            self.controller.account.paired.connect(self._on_account_changed)
            self.controller.account.signed_out.connect(self._on_account_changed)
            self._add_dock(dock)
            self.dock = dock
            self._watch_screen(dock)
            self._watch_theme(dock)
            self._apply_send_shortcut(self._settings.send_shortcut)
            self._install_map_hooks()


            self.controller.start()
            self._open_facts["controller_ms"] = int((time.monotonic() - began) * 1000)
            if self._open_began:


                self._open_facts["open_ms"] = int((time.monotonic() - self._open_began) * 1000)

            self.controller.open_stamps(dict(self._open_facts, load_ms=self._load_ms), self._open_began)
            self._early_account = None
        except Exception as exc:  # noqa: BLE001
            from .core.telemetry_errors import report_exception


            report_exception(exc, "panel_open", __name__, slot="open_panel")
            log_warning(f"AI Agent could not open its panel: {exc}")
            if self.dock is None and self.controller is not None:

                try:
                    self.controller.shutdown()
                except Exception as stop_exc:  # noqa: BLE001
                    log_warning(f"AI Agent's controller did not stop: {stop_exc}")
                self.controller = None
            if self.dock is None and dock is not None:


                try:
                    dock.deleteLater()
                except RuntimeError:
                    pass
            if isinstance(exc, ImportError) and exc.name == "_sqlite3":
                message = tr("QGIS could not load SQLite. Restart QGIS. "
                             "If the problem persists, repair your QGIS installation.")
            else:
                message = tr("AI Agent could not open its panel: {error}").format(error=exc)
            self._push(message, "warning")

    def _add_dock(self, dock) -> None:










        window = self.iface.mainWindow()
        try:
            restored = bool(window.restoreDockWidget(dock))
        except (AttributeError, RuntimeError, TypeError):
            restored = False
        if not restored:
            self.iface.addDockWidget(_DOCK_AREA, dock)
            return
        menu = window.findChild(QMenu, "mPanelMenu")
        if menu is not None:
            menu.addAction(dock.toggleViewAction())

    def _install_map_hooks(self) -> None:
        if self.map_hooks is not None:
            return
        try:
            from .ui.map_hooks import MapHooks
            self.map_hooks = MapHooks(self.iface, self._show_dock, self._pin_chip)
            self.map_hooks.install()
        except Exception as exc:  # noqa: BLE001
            self.map_hooks = None
            log_warning(f"Map hooks unavailable: {exc}")

    def _on_notice(self, kind: str, message: str) -> None:









        composer = self.panel.composer if self.panel is not None else None
        try:
            shown = (composer is not None
                     and composer.isVisible() and QApplication.activeModalWidget() is None)
        except RuntimeError:
            shown = False
        if shown:
            try:
                if kind == "warning":
                    composer.show_warning(message)
                else:
                    composer.show_hint(message)
                return
            except (AttributeError, RuntimeError):
                pass
        self._push(message, kind)

    def _where_is_the_user(self):

        dock = self.dock
        try:
            main_window = self.iface.mainWindow()
            dock_seen = bool(dock is not None and dock.isVisible() and not dock.visibleRegion().isEmpty())


            window_active = bool(main_window is not None and QApplication.activeWindow() is not None
                                 and not main_window.isMinimized())
        except RuntimeError:
            return None
        return main_window, window_active, dock_seen

    def _call_user(self, attr: str, message: str, level, sound: str, kind: str, run_id: str = "",
                   again: bool = False) -> None:







        seen = self._where_is_the_user()
        if seen is None:
            return
        main_window, window_active, dock_seen = seen
        settings = self._settings or Settings()
        mode = settings.notify_mode
        if mode != "off" and not window_active and main_window is not None:
            with contextlib.suppress(RuntimeError, AttributeError):
                QApplication.alert(main_window, 0)
        player = "none"
        if mode == "sound" and (again or not window_active):
            from .core import notify_sound

            player = notify_sound.play(sound)
        channel = "sound" if player != "none" else "icon" if mode != "off" and not window_active else "none"
        props = {"kind": kind, "channel": channel, "mode": mode, "window_active": bool(window_active),
                 "panel_seen": bool(dock_seen), "player": player}
        if run_id:
            props["run_id"] = run_id
        telemetry.track(ev.AGENT_NOTIFICATION_FIRED, props)
        if (dock_seen and not again) or getattr(self, attr, None) is not None:
            return
        try:
            from qgis.PyQt.QtWidgets import QPushButton

            bar = self.iface.messageBar()
            item = bar.createMessage(PLUGIN_NAME, message)
            button = QPushButton(tr("Show"), item)
            button.clicked.connect(lambda _=False, attr=attr: (self._drop_bar_item(attr), self._show_dock(),
                                                               self._show_waiting_card()))
            item.layout().addWidget(button)
            setattr(self, attr, bar.pushWidget(item, level, 0) or item)
        except (RuntimeError, AttributeError, TypeError) as exc:
            log_warning(f"Reminder not shown: {exc}")

    def _show_waiting_card(self) -> None:
        if self.panel is not None and self._approval_waits:
            self.panel.show_pending_card()

    def _drop_bar_item(self, attr: str) -> None:
        bar_item = getattr(self, attr, None)
        setattr(self, attr, None)
        if bar_item is not None:
            with contextlib.suppress(RuntimeError, AttributeError, TypeError):
                self.iface.messageBar().popWidget(bar_item)

    def _on_approval_waiting(self, waiting: bool) -> None:













        self._approval_waits = waiting
        if self._recall_timer is not None:
            self._recall_timer.stop()
        if not waiting:
            self._drop_bar_item("_approval_bar_item")
            return
        self._drop_bar_item("_finished_bar_item")
        self._call_for_answer("waiting")
        if self._recall_timer is None:
            self._recall_timer = QTimer(self.dock)
            self._recall_timer.setSingleShot(True)
            self._recall_timer.timeout.connect(self._call_again)
        self._recall_timer.start(1000 * tuning.threshold("card_recall_s", _CARD_RECALL_S, 20, 600))

    def _call_again(self) -> None:
        if self._approval_waits:
            self._call_for_answer("waiting_again", again=True)

    def _call_for_answer(self, kind: str, again: bool = False) -> None:
        run = getattr(getattr(self.controller, "_runs", None), "current", None) or {}
        self._call_user("_approval_bar_item", tr("The AI agent is waiting for your answer."),
                        Qgis.MessageLevel.Warning, (self._settings or Settings()).notify_sound_waiting,
                        kind, str(run.get("run_id") or ""), again)

    def _on_run_finished(self, status: str, run_id: str = "") -> None:






        self._drop_bar_item("_finished_bar_item")
        if status == "cancelled":
            return
        if status == "done":
            message, level = tr("The AI agent finished."), Qgis.MessageLevel.Success
        else:
            message, level = tr("The AI agent stopped before finishing."), Qgis.MessageLevel.Warning
        self._call_user("_finished_bar_item", message, level, (self._settings or Settings()).notify_sound_finished,
                        "finished", run_id)

    def _push(self, message: str, kind: str = "info", duration: int = 8):
        level = Qgis.MessageLevel.Warning if kind == "warning" else Qgis.MessageLevel.Info
        try:
            self.iface.messageBar().pushMessage(PLUGIN_NAME, message, level=level, duration=duration)
        except (RuntimeError, AttributeError):
            log(message)

    def _push_action(self, message: str, button_label: str, on_click, duration: int = 6) -> None:

        try:
            from qgis.PyQt.QtWidgets import QPushButton

            bar = self.iface.messageBar()
            item = bar.createMessage(PLUGIN_NAME, message)
            button = QPushButton(button_label, item)

            def trigger():
                try:
                    bar.popWidget(item)
                except (RuntimeError, AttributeError):
                    pass
                on_click()

            button.clicked.connect(trigger)
            item.layout().addWidget(button)
            bar.pushWidget(item, Qgis.MessageLevel.Info, duration=duration)
        except (RuntimeError, AttributeError):
            self._push(message, "info", duration=duration)



    def _watch_screen(self, dock, tries: int = 5) -> None:







        try:
            if self._unloading or self.dock is not dock:
                return
            from .ui.shared import watch_screen_changes

            if watch_screen_changes(dock) or tries <= 0:
                return
            QTimer.singleShot(400, lambda: self._watch_screen(dock, tries - 1))
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Screen change watch not installed: {exc}")

    def _watch_theme(self, dock) -> None:












        try:
            from qgis.PyQt.QtGui import QGuiApplication

            from .ui import style

            def check(_palette=None):
                try:



                    if style._dark_ui() == style.DARK:
                        return
                except Exception:  # noqa: BLE001
                    return


                if getattr(self, "_theme_notice_shown", False):
                    return
                self._theme_notice_shown = True
                self._push(tr("QGIS changed theme. Reload AI Agent to follow it."), "warning")

            app = QGuiApplication.instance()
            if app is None:
                return








            signal = getattr(app, "paletteChanged", None)
            if signal is not None:
                signal.connect(check)
            else:
                self._install_palette_filter(check)
            scheme = getattr(QGuiApplication.styleHints(), "colorSchemeChanged", None)
            if scheme is not None:
                scheme.connect(check)

            dock._theme_watch = check
        except (AttributeError, TypeError, RuntimeError) as exc:


            log_warning(f"Theme change watch not installed: {exc}")

    def open_settings(self, page: str = ""):









        try:
            from . import plugin_settings

            plugin_settings.open_settings_dialog(self, page)
        except ImportError as exc:
            log_warning(f"Settings dialog import failed: {exc}")
            self._push(tr("AI Agent was updated. Restart QGIS to open its settings."), "warning")
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Settings dialog failed to open: {exc}")
            self._push(tr("AI Agent could not open its settings: {error}").format(error=exc),
                       "warning")

    def _apply_send_shortcut(self, value: str) -> None:

        if self.panel is None:
            return
        composer = self.panel.composer
        try:
            composer.set_send_shortcut(str(value))
        except (AttributeError, RuntimeError):
            pass

    def _on_layer_action(self, layer_id: str, action: str) -> None:

        from qgis.core import QgsProject, QgsVectorLayer
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        if layer is None:
            self._push(tr("This layer is no longer in the project."), "warning")
            return
        iface = self.iface
        try:
            iface.setActiveLayer(layer)
            view = iface.layerTreeView()
            if view is not None:
                view.setCurrentLayer(layer)
            if action in ("show", "zoom"):
                self._show_layers_panel()
            if action == "show":
                from .ui.map_preview import flash_native

                lid = layer.id()
                status = flash_native(lid)
                if status == "hidden":
                    self._push_action(
                        tr("{name} is hidden in the Layers panel.").format(name=layer.name()),
                        tr("Show layer"),
                        lambda target_id=lid: self._reveal_hidden_layer(target_id),
                    )
                elif status == "offscreen":
                    self._zoom_to_layer_id(lid)
            if action == "zoom":
                self._zoom_to_layer_id(layer.id())
            elif action == "table":
                if isinstance(layer, QgsVectorLayer):
                    iface.showAttributeTable(layer)
                else:
                    iface.showLayerProperties(layer)
            elif action == "properties":
                iface.showLayerProperties(layer)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Layer action {action} failed: {exc}")
            self._push(tr("QGIS could not open that layer: {error}").format(error=exc), "warning")

    def _reveal_hidden_layer(self, layer_id: str) -> None:

        from qgis.core import QgsProject

        project = QgsProject.instance()
        layer = project.mapLayer(layer_id) if layer_id else None
        if layer is None:
            return
        node = project.layerTreeRoot().findLayer(layer.id())
        if node is not None:
            node.setItemVisibilityCheckedParentRecursive(True)
        canvas = self.iface.mapCanvas()
        if canvas is not None:
            canvas.refresh()
        from .ui.map_preview import flash_native

        if flash_native(layer.id()) == "offscreen":
            self._zoom_to_layer_id(layer.id())

    def _zoom_to_layer_id(self, layer_id: str) -> None:

        from qgis.core import QgsCoordinateTransform, QgsProject

        from .core.layer_order import extent_known, source_gone

        project = QgsProject.instance()
        layer = project.mapLayer(layer_id) if layer_id else None
        if layer is None:
            return
        if source_gone(layer):
            self._push(tr("Can't zoom: this layer's file can no longer be read."), "warning")
            return
        self.iface.setActiveLayer(layer)
        canvas = self.iface.mapCanvas()
        if canvas is not None:
            from .core import canvas_glide
            from .tools.project_tools import _frame_layer_extent
            from .ui.map_preview import flash_after_glide

            framed = None
            extent = extent_known(layer)
            if extent is not None and not extent.isNull():
                try:
                    dest_crs = canvas.mapSettings().destinationCrs()
                    box = extent
                    if layer.crs().isValid() and dest_crs.isValid() and layer.crs() != dest_crs:
                        box = QgsCoordinateTransform(layer.crs(), dest_crs, project).transformBoundingBox(extent)
                    framed = _frame_layer_extent(box, dest_crs)
                except Exception:  # noqa: BLE001
                    framed = None
            with canvas_glide.gliding(canvas):
                if framed is not None:
                    canvas.setExtent(framed)
                    canvas.refresh()
                else:
                    self.iface.zoomToActiveLayer()
            flash_after_glide(layer.id())
        else:
            self.iface.zoomToActiveLayer()

    def _show_layers_panel(self) -> None:
        window = self.iface.mainWindow()
        panel = window.findChild(QDockWidget, "Layers") if window is not None else None
        if panel is None:
            return
        panel.show()
        panel.raise_()
