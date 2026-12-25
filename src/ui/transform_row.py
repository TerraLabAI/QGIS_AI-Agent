# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later












from __future__ import annotations

import html
import math

from qgis.PyQt.QtCore import QLocale, Qt
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..core import datum_choice
from ..core.logger import log_warning
from ..core.qt_compat import qgis_iface, qt_deleted
from .cards_click import _ClickRow
from .icons import pixmap_for
from .style import (
    CARD_PADDING,
    FONT_MICRO,
    INK_2,
    INK_3,
    ORANGE,
    RADIUS_CHIP,
    SPACE_CARD,
    SPACE_TIGHT,
    TAGS,
    WEIGHT_MEDIUM,
    qcolor,
)
from .widgets import ChatLabel, ElidedLabel

GLYPH_PX = 13
CHEVRON_PX = 12

CRS_PAGE = "mProjOptsCRS"
TRANSFORMATIONS_PAGE = "mProjTransformations"


def _code(authid: str) -> str:

    return authid.split(":", 1)[1] if authid.upper().startswith("EPSG:") else authid


def _datum_steps(operation: str) -> str:



    steps = [step.removeprefix("Inverse of ") for step in operation.split(" + ") if " to " in step]
    return " + ".join(steps) or operation


def _metres(value) -> str:
    if not isinstance(value, (int, float)):
        return ""
    return f"{value:g}".replace(".", QLocale().decimalPoint()) + " m"


def _entry_missing_grid(entry: dict) -> bool:
    if bool(entry.get("missing_grid")) or bool(entry.get("missing_grids")):
        return True
    best = entry.get("best_accuracy_m")
    accuracy = entry.get("accuracy_m")
    if isinstance(best, (int, float)):
        return not isinstance(accuracy, (int, float)) or best < accuracy
    return False


def _entry_is_ballpark(entry: dict) -> bool:
    if bool(entry.get("is_ballpark")):
        return True
    if not isinstance(entry.get("accuracy_m"), (int, float)):
        return True
    return "ballpark" in str(entry.get("operation") or "").lower()


def _entry_has_warning(entry: dict) -> bool:
    return _entry_missing_grid(entry) or _entry_is_ballpark(entry)


def _clean_crs_change(project_crs) -> dict:
    if not isinstance(project_crs, dict):
        return {}
    before = str(project_crs.get("before") or "").strip()
    after = str(project_crs.get("after") or "").strip()
    if not before or not after or before == after:
        return {}
    return {
        "before": before,
        "before_name": str(project_crs.get("before_name") or "").strip(),
        "after": after,
        "after_name": str(project_crs.get("after_name") or "").strip(),
    }


class _Head(_ClickRow):


    def __init__(self, owner: TransformationRow):
        super().__init__(owner)
        self.clicked.connect(owner.toggle)


class TransformationRow(QFrame):


    def __init__(self, transformations, parent=None, project_crs=None):
        super().__init__(parent)
        self.entries = [x for x in (transformations or ()) if isinstance(x, dict) and x.get("operation")]
        self.project_crs = _clean_crs_change(project_crs)
        self.has_warning = any(_entry_has_warning(entry) for entry in self.entries)
        self.setObjectName("transformRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        if not self.entries and not self.project_crs:
            self.setVisible(False)
            return
        column = QVBoxLayout(self)
        column.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, SPACE_CARD)
        column.setSpacing(SPACE_TIGHT)

        self._head = _Head(self)
        line = QHBoxLayout(self._head)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_CARD)
        globe = QLabel(self._head)
        icon_name = "warning" if self.has_warning else "globe"
        icon_color = qcolor(ORANGE) if self.has_warning else qcolor(INK_2)
        globe.setPixmap(pixmap_for(globe, icon_name, GLYPH_PX, icon_color))
        globe.setFixedSize(GLYPH_PX, GLYPH_PX)
        line.addWidget(globe)
        if self.project_crs:
            heading = self.tr("Project CRS")
        elif len(self.entries) == 1:
            heading = self.tr("Transformation")
        else:
            heading = self.tr("{count} transformations").format(count=len(self.entries))
        title = QLabel(heading, self._head)
        title.setObjectName("transformTitle")
        line.addWidget(title)
        summary = ElidedLabel(self._summary(), self._head, Qt.TextElideMode.ElideRight)
        summary.setObjectName("transformHint")
        line.addWidget(summary, 1)
        self._warning_badge = None
        badge_text = self.warning_badge_text()
        if badge_text:
            from .font_scale import scale_qss_font_px

            badge_bg, badge_fg = TAGS["alert"]
            self._warning_badge = QLabel(badge_text, self._head)
            self._warning_badge.setObjectName("transformWarningBadge")
            self._warning_badge.setStyleSheet(scale_qss_font_px(
                f"QLabel#transformWarningBadge {{ background: {badge_bg}; color: {badge_fg};"
                f" border: none; border-radius: {RADIUS_CHIP}px; padding: 1px 6px;"
                f" font-size: {FONT_MICRO}px; font-weight: {WEIGHT_MEDIUM}; }}"
            ))
            self._warning_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            line.addWidget(self._warning_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self._chevron = QLabel(self._head)
        self._chevron.setFixedSize(CHEVRON_PX, CHEVRON_PX)
        line.addWidget(self._chevron)
        for label in (globe, title, summary, self._chevron):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        column.addWidget(self._head)

        self._body = QWidget(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE_TIGHT)
        if self.project_crs:
            crs_said = ChatLabel(self._crs_sentence(), self._body, wrap=True, selectable=True)
            crs_said.setObjectName("transformHint")
            body.addWidget(crs_said)
        for entry in self.entries:
            said = ChatLabel(self._sentence(entry), self._body, wrap=True, selectable=True)
            said.setObjectName("transformHint")
            said.setToolTip(str(entry.get("operation") or ""))
            body.addWidget(said)

        self._actions_label = QLabel(self._actions_html(), self._body)
        self._actions_label.setObjectName("transformLink")
        self._actions_label.setWordWrap(True)
        self._actions_label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                                    | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self._actions_label.linkActivated.connect(self._on_action)
        body.addWidget(self._actions_label)
        column.addWidget(self._body)
        self._open = False
        self._show_fold()
        said = (self.tr("Project CRS: {what}") if self.project_crs
                else self.tr("Coordinate transformation: {what}")).format(what=self._summary())
        self.setAccessibleName(said)
        self._head.setAccessibleName(said)

    def is_empty(self) -> bool:
        return not self.entries and not self.project_crs

    def warning_badge_text(self) -> str:

        if not self.has_warning:
            return ""
        if any(_entry_missing_grid(entry) for entry in self.entries):
            return self.tr("Missing grid")
        return self.tr("Approximate shift")

    def _summary(self) -> str:
        if self.project_crs:
            pair = f"{self.project_crs['before']} → {self.project_crs['after']}"
            after_name = self.project_crs.get("after_name") or ""
            if after_name:
                return f"{pair} ({after_name})"
            return pair
        first = self.entries[0]
        pair = f"{first.get('from', '')} → {_code(str(first.get('to', '')))}"
        accuracy = _metres(first.get("accuracy_m"))
        if accuracy and len(self.entries) == 1:
            return f"{pair} · {accuracy}"
        if not accuracy and len(self.entries) == 1 and _entry_is_ballpark(first):
            return f"{pair} · {self.tr('approximate')}"
        return pair

    def _crs_sentence(self) -> str:
        before = self.project_crs["before"]
        after = self.project_crs["after"]
        after_name = self.project_crs.get("after_name") or ""
        target = f"{after} ({after_name})" if after_name else after
        return self.tr(
            "Display CRS changed from {before} to {after}. Layer files were not modified."
        ).format(before=before, after=target)

    def _sentence(self, entry: dict) -> str:
        operation = _datum_steps(str(entry.get("operation") or ""))
        accuracy = entry.get("accuracy_m")
        is_ballpark = _entry_is_ballpark(entry)
        missing_grid = _entry_missing_grid(entry)
        grids = [str(g).strip() for g in (entry.get("missing_grids") or ()) if str(g).strip()]
        if isinstance(accuracy, (int, float)) and not is_ballpark:
            said = self.tr("{layer} goes from {source} to {target} through {operation}, accurate to about "
                           "{accuracy}.")
        else:
            said = self.tr("{layer} goes from {source} to {target} through {operation}, using an approximate "
                           "shift of unknown accuracy (positions may be off by 1 to 2 m or more).")
        said = said.format(layer=entry.get("layer", ""), source=entry.get("from", ""), target=entry.get("to", ""),
                           operation=operation, accuracy=_metres(accuracy))
        others = int(entry.get("candidates") or 1) - 1
        best = entry.get("best_accuracy_m")
        if missing_grid:
            better_known = isinstance(best, (int, float)) and (
                is_ballpark or not isinstance(accuracy, (int, float)) or best < accuracy
            )
            if better_known and grids:
                said += " " + self.tr(
                    "A more accurate one ({accuracy}) needs a grid file QGIS lacks ({grids})."
                ).format(accuracy=_metres(best), grids=", ".join(grids))
            elif better_known:
                said += " " + self.tr("A more accurate one ({accuracy}) needs a grid file QGIS lacks.").format(
                    accuracy=_metres(best))
            elif grids:
                said += " " + self.tr(
                    "An accurate shift needs a grid file QGIS lacks ({grids})."
                ).format(grids=", ".join(grids))
            else:
                said += " " + self.tr("An accurate shift needs a grid file QGIS lacks.")
        elif others == 1:
            said += " " + self.tr("The other option is no more accurate.")
        elif others > 1:
            said += " " + self.tr("The {count} other options are no more accurate.").format(count=others)
        return said

    def toggle(self) -> None:
        self._open = not self._open
        self._show_fold()

    def _show_fold(self) -> None:
        self._body.setVisible(self._open)
        self._chevron.setPixmap(pixmap_for(self._chevron, "chevron_down" if self._open else "chevron_right",
                                           CHEVRON_PX, qcolor(INK_3)))
        self._head.setToolTip(self.tr("Hide details") if self._open else self.tr("Show details"))
        self.updateGeometry()

    def _actions_html(self, restored: bool = False, status_note: str = "") -> str:
        parts = []
        if self.project_crs and self.entries:
            crs_label = html.escape(self.tr("CRS in Project Properties"))
            tr_label = html.escape(self.tr("Transformations"))
            parts.append(f'<a href="change_crs" style="color: {INK_2};">{crs_label}</a>')
            parts.append(f'<a href="change_transforms" style="color: {INK_2};">{tr_label}</a>')
        else:
            label = html.escape(self.tr("Change in Project Properties"))
            href = "change_crs" if self.project_crs else "change_transforms"
            parts.append(f'<a href="{href}" style="color: {INK_2};">{label}</a>')
        if self.project_crs:
            before = self.project_crs["before"]
            if status_note:
                parts.append(f'<span style="color: {INK_3};">{html.escape(status_note)}</span>')
            elif restored:
                text = html.escape(self.tr("Restored {crs}").format(crs=before))
                parts.append(f'<span style="color: {INK_3};">{text}</span>')
            else:
                text = html.escape(self.tr("Restore {crs}").format(crs=before))
                parts.append(f'<a href="restore" style="color: {INK_2};">{text}</a>')
        return " &nbsp;·&nbsp; ".join(parts)

    def _on_action(self, href: str = "") -> None:
        if href == "restore":
            self._restore_crs()
        elif href == "change_transforms":
            self._open_properties(TRANSFORMATIONS_PAGE)
        else:
            self._open_properties(CRS_PAGE if self.project_crs else TRANSFORMATIONS_PAGE)

    def _open_properties(self, page: str = "") -> None:
        iface = qgis_iface()
        if iface is None:
            return
        target = page or (CRS_PAGE if self.project_crs else TRANSFORMATIONS_PAGE)
        try:
            iface.showProjectPropertiesDialog(target)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Project Properties not opened on {target}: {exc}")

    def _set_actions_state(self, *, restored: bool = False, status_note: str = "") -> None:
        if not qt_deleted(self._actions_label):
            self._actions_label.setText(self._actions_html(restored=restored, status_note=status_note))

    def _restore_crs(self, _href: str = "") -> None:
        before = self.project_crs.get("before") or ""
        after = self.project_crs.get("after") or ""
        if not before:
            return
        try:
            from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsProject

            from ..core.context_layers import box_to_4326
            from ..core.follow import _CENTERED_MAX_SPAN_DEG, _MIN_HOLD_MARGIN_DEG, _crs_holds

            project = QgsProject.instance()
            current = project.crs()
            cur_id = current.authid() if current.isValid() else ""
            if after and cur_id.upper() != after.upper():
                self._set_actions_state(status_note=self.tr("Project CRS already changed"))
                return
            crs = QgsCoordinateReferenceSystem(before)
            if not crs.isValid():
                return
            iface = qgis_iface()
            canvas = iface.mapCanvas() if iface is not None else None
            if canvas is not None and project.mapLayers():
                extent = canvas.extent()
                canvas_crs = canvas.mapSettings().destinationCrs()
                if not extent.isNull() and canvas_crs.isValid() and canvas_crs != crs:
                    try:
                        projected = QgsCoordinateTransform(canvas_crs, crs, project).transformBoundingBox(extent)
                        corners = (projected.xMinimum(), projected.yMinimum(),
                                   projected.xMaximum(), projected.yMaximum())
                        if projected.isNull() or not all(math.isfinite(v) for v in corners):
                            self._set_actions_state(
                                status_note=self.tr("Move back to the original area before restoring {crs}").format(
                                    crs=before))
                            return
                        geo_rect = box_to_4326(extent, canvas_crs, project)
                        if geo_rect is not None and not _crs_holds(
                                crs, geo_rect, min_margin=_MIN_HOLD_MARGIN_DEG,
                                centered_max_span=_CENTERED_MAX_SPAN_DEG):
                            self._set_actions_state(
                                status_note=self.tr("Move back to the original area before restoring {crs}").format(
                                    crs=before))
                            return
                    except QgsCsException:
                        self._set_actions_state(
                            status_note=self.tr("Move back to the original area before restoring {crs}").format(
                                crs=before))
                        return
            with datum_choice.suppressed():
                project.setCrs(crs)
            if canvas is not None:
                canvas.refresh()
            self._set_actions_state(restored=True)
        except Exception as exc:  # noqa: BLE001
            log_warning(f"Project CRS not restored to {before}: {exc}")
