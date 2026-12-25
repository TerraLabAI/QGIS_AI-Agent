# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later











from __future__ import annotations

from qgis.PyQt.QtCore import QCoreApplication

from .core import improve, telemetry
from .core import telemetry_events as ev
from .core.logger import log_warning
from .core.qt_compat import disconnect_quietly
from .core.served_state import get_pricing_url, get_pro_offer
from .core.settings import Settings
from .ui.external_links import open_external_url
from .ui.settings_dialog import SettingsDialog
from .ui.shared import exec_dialog


def tr(text: str) -> str:

    return QCoreApplication.translate("AIAgentPlugin", text)


def open_settings_dialog(plugin, page: str = ""):



    if plugin.dock is None:


        plugin._mark_open("settings")
        plugin._ensure_dock()
        if plugin.dock is not None:
            plugin.dock.setVisible(False)
            plugin._wire_dock()
    settings = plugin._settings or Settings()
    plugin._settings = settings
    account = plugin.controller.account if plugin.controller is not None else None
    if not improve.follows_default() and telemetry.is_telemetry_enabled() != improve.is_improve_enabled():




        telemetry.set_telemetry_enabled(False)
        improve_choice(False)
    info = {"telemetry_enabled": telemetry.is_telemetry_enabled(),
            "improve_enabled": improve.is_improve_enabled()}
    if account is not None and account.has_activation_key:
        info["loading"] = True
    else:
        info["error"], info["error_code"] = tr("Sign in to see your account."), "SIGNED_OUT"
    values = {"mode": settings.mode, "approval": settings.approval, "server_url": settings.server_url,
              "settings": settings,
              "chat_open": plugin.controller is not None and plugin.controller.has_chat()}
    dialog = SettingsDialog(plugin.iface.mainWindow(), info, values)
    dialog.telemetry_toggled.connect(telemetry.set_telemetry_enabled)




    dialog.improve_toggled.connect(improve_choice)
    dialog.values_changed.connect(lambda values: apply_settings_values(plugin, values))
    dialog.upgrade_requested.connect(lambda d=dialog: open_plans_from_settings(plugin, d))

    if plugin.panel is not None:
        dialog.help_requested.connect(plugin.panel.open_help)




    dialog.prompt_chosen.connect(lambda text, chip=None: take_settings_prompt(plugin, text, chip))
    dialog.example_chosen.connect(lambda slug: settings_example_chosen(plugin, slug))
    dialog.export_chat_requested.connect(lambda d=dialog: export_chat_from_settings(plugin, d))



    session = getattr(plugin.controller, "session", None) if plugin.controller is not None else None
    connected_repaint = None
    if session is not None:
        def repaint_plan(_frame=None):
            try:
                dialog.apply_plan()
            except RuntimeError:
                pass
        try:
            session.session_started.connect(repaint_plan)
        except (AttributeError, TypeError):
            pass
        else:
            connected_repaint = repaint_plan
    if account is not None:
        def failed(message, code):
            dialog.set_account_info({"error": message, "error_code": code})

        account.paired.connect(dialog.reload_account)
        account.signed_out.connect(dialog.reload_account)
        account.session_expired.connect(dialog.reload_account)
        account.account_loaded.connect(dialog.set_account_info)
        account.account_failed.connect(failed)
        account.usage_refreshed.connect(dialog.refresh_plan)
        dialog.usage_details_requested.connect(lambda: account.open_dashboard("plugin_settings_usage"))
        dialog.refresh_requested.connect(account.fetch_account_async)

        dialog.sign_out_requested.connect(lambda: plugin.controller._on_sign_out("settings"))


        dialog.sign_in_requested.connect(plugin.controller._on_sign_in)
        dialog.delete_account_requested.connect(account.delete_account_async)
        if account.has_activation_key:
            account.fetch_account_async()
    if page:
        dialog.open_on(page)
    try:
        exec_dialog(dialog)
    finally:
        if connected_repaint is not None:
            disconnect_quietly(session, "session_started", connected_repaint)
        if account is not None:
            for name in ("paired", "signed_out", "session_expired"):
                disconnect_quietly(account, name, dialog.reload_account)
            disconnect_quietly(account, "account_loaded", dialog.set_account_info)
            disconnect_quietly(account, "account_failed", failed)
            disconnect_quietly(account, "usage_refreshed", dialog.refresh_plan)
        dialog.deleteLater()


def export_chat_from_settings(plugin, dialog) -> None:

    if plugin.controller is None:
        return
    try:
        paths = plugin.controller.export_chat(dialog)
    except OSError as exc:
        dialog.show_chat_exported([], exc.strerror or str(exc))
        return
    dialog.show_chat_exported(paths)


def open_plans_from_settings(plugin, dialog) -> None:


    surface = "settings_" + getattr(dialog, "upgrade_surface", "account")

    def report(link: str) -> None:
        telemetry.track(ev.SUBSCRIBE_LINK_CLICKED,
                        {"source": "settings", "where": surface, "checkout_link": link,
                         "offer": get_pro_offer()})

    account = plugin.controller.account if plugin.controller is not None else None
    if account is not None:

        account.open_plans(f"plugin_{surface}", on_outcome=report,
                           trial_surface=surface if getattr(dialog, "trial_offered", False) else "")
        return
    report("fallback")
    open_external_url(get_pricing_url(), parent=dialog)


def improve_choice(on: bool) -> None:

    if not improve.set_improve_enabled(bool(on)):
        log_warning("Help improve preference not written to the profile; it holds for this session.")


def apply_settings_values(plugin, values: dict) -> None:
    settings = plugin._settings or Settings()
    plugin._settings = settings
    settings.mode = str(values.get("mode") or settings.mode)
    settings.approval = str(values.get("approval") or settings.approval)
    shortcut = str(values.get("send_shortcut") or "").strip()
    if shortcut:
        settings.send_shortcut = shortcut
        plugin._apply_send_shortcut(settings.send_shortcut)
    old_url = settings.server_url
    new_url = str(values.get("server_url") or "").strip() or old_url
    settings.server_url = new_url
    if plugin.controller is not None and new_url != old_url:
        plugin.controller.session.disconnect_from_server()
        plugin.controller.session.forget_session()
        plugin.controller.session.connect_to_server()


def take_settings_prompt(plugin, text: str, chip=None) -> None:


    plugin._show_dock()
    if plugin.panel is not None:
        plugin.panel.composer.add_prompt(text, chip)


def settings_example_chosen(plugin, slug: str) -> None:
    if plugin.panel is not None:
        plugin.panel.composer.example_chosen.emit(slug)
