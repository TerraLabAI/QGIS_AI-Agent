# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

import uuid

from qgis.PyQt.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPolygonF
from qgis.PyQt.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.background import run_on_main_thread
from ..core.i18n import layout_direction
from ..ui.card_controls import _BTN_GHOST_PILL, _BTN_PRIMARY_PILL, _pill
from ..ui.font_scale import scale_px_length
from ..ui.shared import QShortcut, paint_styled_ground, round_popup_corners, show_popped
from ..ui.style import (
    FONT_HINT,
    HOVER_ON,
    INK,
    INK_2,
    INK_3,
    INSET,
    LINE,
    LINE_STRONG,
    PAGE,
    RADIUS_CARD,
    RADIUS_CHIP,
    SPACE_CARD,
    SPACE_OUTER,
    SURFACE,
)
from ..ui.tokens import MENU_PADDING
from ..ui.widgets import ElidedLabel, IconButton


COLOURS = ("#E600E6", "#F5A623", "#FFE14D", "#22D3EE")

_WIDTH_AT_1024 = 4.5
_PIN_AT_1024 = 11.0
_KEPT: dict = {}
_KEPT_MAX = 20


def _tr(text: str) -> str:
    return QCoreApplication.translate("ImageMarkup", text)


def keep(marks: dict) -> str:

    if len(_KEPT) >= _KEPT_MAX:
        _KEPT.pop(next(iter(_KEPT)))
    key = "m" + uuid.uuid4().hex[:12]
    _KEPT[key] = marks
    return key


def take(key) -> dict | None:
    return _KEPT.pop(str(key or ""), None)


def count(marks: dict | None) -> tuple:

    marks = marks or {}
    return len(marks.get("strokes") or ()), sum(1 for c in marks.get("comments") or () if c[2].strip())


def notes(marks: dict | None) -> str:

    from ..core import tool_rules

    said = [c[2].strip() for c in (marks or {}).get("comments") or () if c[2].strip()]
    if not said:
        return ""
    lines = "\n".join(f"{n}. {text}" for n, text in enumerate(said, 1))
    header = str(tool_rules.section("geoai").get("markup_notes_header") or "Pinned notes:")
    return f"{header}\n{lines}"


def _rings_path(rings, sx: float, sy: float, dx: float = 0, dy: float = 0) -> QPainterPath | None:
    if not rings:
        return None
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for ring in rings:
        path.addPolygon(QPolygonF([QPointF(dx + x * sx, dy + y * sy) for x, y in ring]))
        path.closeSubpath()
    return path


def _draw(p: QPainter, marks: dict, rect: QRectF, long_side: float, clip: QPainterPath | None,
          pin_scale: float = 0.0, words: bool = False) -> None:


    scale = long_side / 1024
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if clip is not None:
        p.setClipPath(clip)
    for colour, points in marks.get("strokes") or ():
        pen = QPen(QColor(colour), _WIDTH_AT_1024 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        pts = [QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()) for x, y in points]
        if len(pts) == 1:
            p.drawPoint(pts[0])
            continue
        path = QPainterPath(pts[0])
        for point in pts[1:]:
            path.lineTo(point)
        p.drawPath(path)
    p.setClipping(False)
    radius = _PIN_AT_1024 * (pin_scale or scale)
    font = p.font()
    font.setPixelSize(max(8, round(radius * 1.1)))
    font.setBold(True)
    p.setFont(font)
    for n, (x, y, _text) in enumerate(marks.get("comments") or (), 1):
        at = QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height())
        r = QRectF(at.x() - radius, at.y() - radius, 2 * radius, 2 * radius)
        p.setPen(QPen(QColor("white"), max(1.5, radius / 5)))
        p.setBrush(QColor(COLOURS[0]))
        p.drawEllipse(r)
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, str(n))
        if words and _text.strip():
            p.save()
            small = p.font()
            small.setBold(False)
            small.setPixelSize(FONT_HINT)
            p.setFont(small)
            edge = p.device().width() / p.device().devicePixelRatioF()
            cap = max(80.0, edge * 0.6)
            width = p.fontMetrics().horizontalAdvance(_text) + 22
            text = _text
            if width > cap:
                width = cap
                text = p.fontMetrics().elidedText(_text, Qt.TextElideMode.ElideRight, int(cap - 22))

            left = r.right() + 6 if r.right() + 6 + width <= edge - 4 else r.left() - 6 - width
            bubble = QRectF(max(4.0, left), at.y() - 13, width, 26)
            p.setPen(QPen(QColor(LINE_STRONG), 1))
            p.setBrush(QColor(SURFACE))
            p.drawRoundedRect(bubble, 13, 13)
            p.setPen(QColor(INK))
            p.drawText(bubble.adjusted(11, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, text)
            p.restore()
    p.restore()


def paint(image: QImage, marks: dict, rings=()) -> QImage:


    out = run_on_main_thread(image.convertToFormat, QImage.Format.Format_ARGB32)
    p = QPainter(out)
    try:
        _draw(p, marks, QRectF(0, 0, out.width(), out.height()), max(out.width(), out.height()),
              _rings_path(rings, 1, 1))
    finally:
        p.end()
    return out


def cutout(image: QImage, rings) -> QImage:

    out = run_on_main_thread(image.convertToFormat, QImage.Format.Format_ARGB32)
    if not rings:
        return out
    clip = _rings_path(rings, 1, 1)
    if clip is None:
        return out
    clear = QImage(out.size(), QImage.Format.Format_ARGB32)
    clear.fill(Qt.GlobalColor.transparent)
    p = QPainter(clear)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setClipPath(clip)
        p.drawImage(0, 0, out)
    finally:
        p.end()
    return clear


class _NoteEdit(QLineEdit):



    def keyPressEvent(self, event):  # noqa: N802
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()


class _Board(QWidget):





    changed = pyqtSignal()
    zoomed = pyqtSignal(float)

    def __init__(self, picture: QImage, rings, marks: dict, parent=None):
        super().__init__(parent)
        self._picture = picture
        self._rings = rings or ()
        self.marks = {"strokes": [list(s) for s in marks.get("strokes") or ()],
                      "comments": [list(c) for c in marks.get("comments") or ()]}
        self.mode = "draw"
        self.colour = COLOURS[0]
        self._history: list = []
        self._editor: QLineEdit | None = None
        self._k = 1.0
        self._at = QPointF(0, 0)
        self._fitted = True
        self._space = False
        self._grab: QPointF | None = None
        self.setMinimumSize(320, 240)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(_tr("Image to mark"))
        self._cursor()



    def _fit_k(self) -> float:
        return min(self.width() / self._picture.width(), self.height() / self._picture.height())

    def zoom(self) -> float:

        return self._k

    def fit(self) -> None:
        self._fitted = True
        self._k = self._fit_k()
        w, h = self._picture.width() * self._k, self._picture.height() * self._k
        self._at = QPointF((self.width() - w) / 2, (self.height() - h) / 2)
        self._view_changed()

    def zoom_to(self, k: float, around: QPointF | None = None) -> None:

        low, high = min(self._fit_k(), 1.0) * 0.5, max(8.0, self._fit_k() * 16)
        k = max(low, min(high, k))
        around = QPointF(self.width() / 2, self.height() / 2) if around is None else QPointF(around)
        x = (around.x() - self._at.x()) / self._k
        y = (around.y() - self._at.y()) / self._k
        self._k = k
        self._at = QPointF(around.x() - x * k, around.y() - y * k)
        self._fitted = False
        self._keep_in_view()
        self._view_changed()

    def zoom_by(self, factor: float, around: QPointF | None = None) -> None:
        self.zoom_to(self._k * factor, around)

    def pan_by(self, dx: float, dy: float) -> None:
        self._at += QPointF(dx, dy)
        self._fitted = False
        self._keep_in_view()
        self._view_changed()

    def _keep_in_view(self) -> None:


        w, h = self._picture.width() * self._k, self._picture.height() * self._k
        x, y = self._at.x(), self._at.y()
        x = (self.width() - w) / 2 if w <= self.width() else min(0.0, max(self.width() - w, x))
        y = (self.height() - h) / 2 if h <= self.height() else min(0.0, max(self.height() - h, y))
        self._at = QPointF(x, y)

    def _view_changed(self) -> None:
        self._place_editor()
        self.update()
        self.zoomed.emit(self._k)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self._fitted:
            self.fit()
        else:
            self._keep_in_view()
            self._view_changed()

    def _place(self) -> QRectF:
        return QRectF(self._at.x(), self._at.y(), self._picture.width() * self._k,
                      self._picture.height() * self._k)

    def _clip(self, rect: QRectF):
        return _rings_path(self._rings, rect.width() / self._picture.width(),
                           rect.height() / self._picture.height(), rect.left(), rect.top())

    def _fraction(self, pos) -> tuple | None:
        rect = self._place()
        if not rect.contains(QPointF(pos)):
            return None
        return ((pos.x() - rect.left()) / rect.width(), (pos.y() - rect.top()) / rect.height())



    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._k < 2)
        rect = self._place()
        clip = self._clip(rect)

        p.save()
        if clip is not None:
            p.setClipPath(clip)
        p.drawImage(rect, self._picture)
        p.restore()
        editing = self._editor.property("index") if self._editor is not None else -1
        shown = {"strokes": self.marks["strokes"],
                 "comments": [c if i != editing else (c[0], c[1], "") for i, c in enumerate(self.marks["comments"])]}
        _draw(p, shown, rect, max(rect.width(), rect.height()), clip, pin_scale=1.0, words=True)
        p.end()



    def _panning(self) -> bool:
        return self.mode == "pan" or self._space

    def _cursor(self) -> None:
        if self._grab is not None:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._panning():
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.mode == "comment":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)

    def set_mode(self, mode: str) -> None:
        self._commit_editor()
        self.mode = mode
        self._cursor()

    def wheelEvent(self, event):  # noqa: N802
        event.accept()
        at = event.position() if hasattr(event, "position") else QPointF(event.pos())
        pixels, angle = event.pixelDelta(), event.angleDelta()
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)





        sideways = angle.y() == 0 and angle.x() != 0
        if not ctrl and (not pixels.isNull() or sideways):
            delta = pixels if not pixels.isNull() else angle / 2
            self.pan_by(delta.x(), delta.y())
            return
        steps = (angle.y() or angle.x()) / 120.0
        if steps:
            self.zoom_by(1.25 ** steps, at)

    def event(self, event):  # noqa: D401

        if event.type() == QEvent.Type.NativeGesture:
            gesture = event.gestureType()
            if gesture == Qt.NativeGestureType.ZoomNativeGesture:
                at = event.position() if hasattr(event, "position") else QPointF(event.pos())
                self.zoom_by(1.0 + event.value(), at)
                return True
            if gesture == Qt.NativeGestureType.SmartZoomNativeGesture:
                self.fit()
                return True
        return super().event(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat() and self._editor is None:
            self._space = True
            self._cursor()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):  # noqa: N802

        self._space = False
        self._cursor()
        super().focusOutEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
        middle = event.button() == Qt.MouseButton.MiddleButton
        if middle or (event.button() == Qt.MouseButton.LeftButton and self._panning()):
            event.accept()
            self._commit_editor()
            self._grab = QPointF(pos)
            self._cursor()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        at = self._fraction(pos)
        if at is None:
            return
        event.accept()
        self._commit_editor()
        if self.mode == "comment":
            self.marks["comments"].append([at[0], at[1], ""])
            self._history.append("comment")
            self.update()
            self._open_editor(len(self.marks["comments"]) - 1)
            return
        self.marks["strokes"].append([self.colour, [at]])
        self._history.append("stroke")
        self.update()

    def mouseMoveEvent(self, event):  # noqa: N802
        pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
        if self._grab is not None:
            delta = pos - self._grab
            self._grab = QPointF(pos)
            self.pan_by(delta.x(), delta.y())
            return
        if self.mode != "draw" or self._space or not self._history or self._history[-1] != "stroke":
            return
        if not event.buttons() & Qt.MouseButton.LeftButton:
            return
        at = self._fraction(pos)
        if at is not None:
            self.marks["strokes"][-1][1].append(at)
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        event.accept()
        if self._grab is not None:
            self._grab = None
            self._cursor()
            return
        self.changed.emit()



    def _place_editor(self) -> None:
        editor = self._editor
        if editor is None:
            return
        rect = self._place()
        x, y, _text = self.marks["comments"][editor.property("index")]
        pin = rect.left() + x * rect.width()
        left = pin + 16
        if left + editor.width() > self.width() - 4:

            left = pin - 16 - editor.width()
        editor.move(int(max(4, left)),
                    int(rect.top() + y * rect.height() - editor.height() / 2))

    def _open_editor(self, index: int) -> None:
        editor = _NoteEdit(self.marks["comments"][index][2], self)
        editor.setPlaceholderText(_tr("Add a comment…"))
        editor.setStyleSheet(f"QLineEdit {{ background: {SURFACE}; color: {INK}; border: 1px solid {LINE_STRONG};"
                             f" border-radius: 13px; padding: 2px 10px; font-size: {FONT_HINT}px; }}")
        editor.setFixedSize(min(220, max(140, self.width() - 40)), 26)
        editor.setProperty("index", index)
        editor.returnPressed.connect(self._commit_editor)
        self._editor = editor
        self._place_editor()
        editor.show()
        editor.setFocus()

    def _commit_editor(self) -> None:
        editor, self._editor = self._editor, None
        if editor is None:
            return
        index = editor.property("index")
        text = editor.text().strip()
        editor.hide()
        editor.deleteLater()
        if 0 <= index < len(self.marks["comments"]):
            if text:
                self.marks["comments"][index][2] = text
            else:

                self.marks["comments"].pop(index)
                if "comment" in self._history:
                    self._history.reverse()
                    self._history.remove("comment")
                    self._history.reverse()
        self.update()
        self.changed.emit()

    def undo(self) -> None:
        self._commit_editor()
        if not self._history:
            return
        kind = self._history.pop()
        key = "strokes" if kind == "stroke" else "comments"
        if self.marks[key]:
            self.marks[key].pop()
        self.update()
        self.changed.emit()

    def finished_marks(self) -> dict:
        self._commit_editor()
        return {"strokes": [(c, tuple(points)) for c, points in self.marks["strokes"]],
                "comments": [tuple(c) for c in self.marks["comments"] if c[2].strip()]}


class _Swatch(QAbstractButton):


    def __init__(self, colour: str, diameter: int, parent=None):
        super().__init__(parent)
        self.colour = colour
        self._d = diameter
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(diameter + 14, diameter + 14)
        self.setAccessibleName(_tr("Colour") + " " + colour)

    def set_colour(self, colour: str) -> None:
        self.colour = colour
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF((self.width() - self._d) / 2, (self.height() - self._d) / 2, self._d, self._d)
        if self.underMouse():

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(HOVER_ON))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), RADIUS_CHIP, RADIUS_CHIP)
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(QColor(INK), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r.adjusted(-3.5, -3.5, 3.5, 3.5))
        p.setPen(QPen(QColor(0, 0, 0, 50), 1))
        p.setBrush(QColor(self.colour))
        p.drawEllipse(r)
        p.end()

    def enterEvent(self, event):  # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):  # noqa: N802
        super().leaveEvent(event)
        self.update()


class _ColourPopover(QFrame):



    picked = pyqtSignal(str)

    def __init__(self, current: str, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setLayoutDirection(layout_direction())
        round_popup_corners(self)
        self.setObjectName("markupColours")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setStyleSheet(f"QFrame#markupColours {{ background: {SURFACE}; border: 1px solid {LINE_STRONG};"
                           f" border-radius: {RADIUS_CARD}px; }}")
        pad = scale_px_length(MENU_PADDING)
        row = QHBoxLayout(self)
        row.setContentsMargins(pad, pad, pad, pad)
        row.setSpacing(0)
        for colour in COLOURS:
            dot = _Swatch(colour, 18, self)
            dot.setChecked(colour == current)
            dot.clicked.connect(lambda _checked=False, c=colour: self._pick(c))
            row.addWidget(dot)
            if colour == current:
                self.setFocusProxy(dot)

    def _pick(self, colour: str) -> None:
        self.picked.emit(colour)
        self.close()

    def paintEvent(self, _event):  # noqa: N802
        paint_styled_ground(self)


def _sources_row(parent, sources) -> QWidget:


    from qgis.PyQt.QtGui import QPixmap

    host = QWidget(parent)
    row = QHBoxLayout(host)
    row.setContentsMargins(SPACE_OUTER, SPACE_CARD, SPACE_OUTER, 0)
    row.setSpacing(SPACE_CARD)
    for name, role, thumb in sources:
        chip = QFrame(host)
        chip.setObjectName("markupSource")
        chip.setStyleSheet(f"QFrame#markupSource {{ background: {SURFACE}; border: 1px solid {LINE};"
                           f" border-radius: {RADIUS_CHIP}px; }}")
        line = QHBoxLayout(chip)
        line.setContentsMargins(4, 3, 8, 3)
        line.setSpacing(6)
        if isinstance(thumb, QImage) and not thumb.isNull():
            picture = QLabel(chip)
            ratio = chip.devicePixelRatioF()
            pixmap = QPixmap.fromImage(thumb.scaled(int(20 * ratio), int(20 * ratio),
                                                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                    Qt.TransformationMode.SmoothTransformation))
            pixmap.setDevicePixelRatio(ratio)
            picture.setPixmap(pixmap)
            picture.setFixedSize(20, 20)
            line.addWidget(picture)
        label = ElidedLabel(str(name), chip)
        label.setStyleSheet(f"color: {INK}; font-size: {FONT_HINT}px; background: transparent; border: none;")
        label.setMaximumWidth(180)
        line.addWidget(label)
        kind = QLabel(_tr("Edited") if role == "edited" else _tr("Reference"), chip)
        kind.setStyleSheet(f"color: {INK_3}; font-size: {FONT_HINT}px; background: transparent; border: none;")
        line.addWidget(kind)
        row.addWidget(chip)
    row.addStretch(1)
    return host


class MarkupDialog(QDialog):






    marked = pyqtSignal(dict)

    def __init__(self, picture: QImage, rings, marks: dict | None = None, parent=None, sources=()):
        super().__init__(parent)
        self.setLayoutDirection(layout_direction())
        self.setWindowTitle(_tr("Edit before generating"))
        self.setObjectName("imageMarkup")
        self.setStyleSheet(f"QDialog#imageMarkup {{ background: {PAGE}; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, SPACE_OUTER)
        col.setSpacing(SPACE_OUTER)
        if sources:
            col.addWidget(_sources_row(self, sources))
        self.board = _Board(picture, rings, marks or {}, self)
        self.board.zoomed.connect(self._show_zoom)
        col.addWidget(self.board, 1)

        pill = QFrame(self)
        pill.setObjectName("markupTools")
        pill.setStyleSheet(f"QFrame#markupTools {{ background: {SURFACE}; border: 1px solid {LINE};"
                           f" border-radius: 18px; }}")
        lift = QGraphicsDropShadowEffect(pill)
        lift.setBlurRadius(18)
        lift.setOffset(0, 2)
        lift.setColor(QColor(0, 0, 0, 30))
        pill.setGraphicsEffect(lift)
        tools = QHBoxLayout(pill)
        tools.setContentsMargins(6, 2, 6, 2)
        tools.setSpacing(2)
        self._draw = IconButton(pill, "lu.pencil", 16, _tr("Draw"))
        self._comment = IconButton(pill, "lu.message-circle", 16, _tr("Comment"))
        self._hand = IconButton(pill, "lu.hand", 16, _tr("Move the image (or hold Space)"))
        self._draw.clicked.connect(lambda _checked=False: self._mode("draw"))
        self._comment.clicked.connect(lambda _checked=False: self._mode("comment"))
        self._hand.clicked.connect(lambda _checked=False: self._mode("pan"))
        self._dot = _Swatch(self.board.colour, 16, pill)
        self._dot.setToolTip(_tr("Colour"))
        self._dot.setAccessibleName(_tr("Colour"))
        self._dot.clicked.connect(self._pick_colour)
        self._hint = QLabel(_tr("Click the image to comment"), pill)
        self._hint.setStyleSheet(f"color: {INK_2}; font-size: {FONT_HINT}px; background: transparent;"
                                 " border: none; padding: 0 6px;")
        undo = IconButton(pill, "lu.undo-2", 16, _tr("Undo"))
        undo.clicked.connect(self.board.undo)
        out = IconButton(pill, "lu.minus", 16, _tr("Zoom out"))
        out.clicked.connect(lambda _checked=False: self.board.zoom_by(1 / 1.25))
        self._zoom = QPushButton(pill)
        self._zoom.setObjectName("markupZoom")
        self._zoom.setToolTip(_tr("Fit to window"))
        self._zoom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._zoom.setStyleSheet(
            f"QPushButton#markupZoom {{ background: transparent; border: none; color: {INK};"
            f" font-size: {FONT_HINT}px; padding: 0 2px; border-radius: 8px; }}"
            f"QPushButton#markupZoom:hover {{ background: {INSET}; }}")
        self._zoom.setFixedHeight(28)
        self._zoom.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._zoom.clicked.connect(lambda _checked=False: (self.board.fit(), self.board.setFocus()))
        zoom_in = IconButton(pill, "lu.plus", 16, _tr("Zoom in"))
        zoom_in.clicked.connect(lambda _checked=False: self.board.zoom_by(1.25))
        for widget in (self._draw, self._comment, self._hand, None, self._dot, self._hint, None, undo, None,
                       out, self._zoom, zoom_in):
            if widget is None:
                line = QFrame(pill)
                line.setFixedSize(1, 16)
                line.setStyleSheet(f"background: {LINE}; border: none;")
                tools.addWidget(line)
            else:
                tools.addWidget(widget)
        row = QHBoxLayout()
        row.setContentsMargins(SPACE_OUTER, 0, SPACE_OUTER, 0)
        row.addStretch(1)
        row.addWidget(pill)
        row.addStretch(1)
        col.addLayout(row)

        cancel = _pill(QPushButton(_tr("Cancel"), self))
        cancel.setStyleSheet(_BTN_GHOST_PILL)
        cancel.clicked.connect(self.reject)
        use = _pill(QPushButton(_tr("Use"), self))
        use.setObjectName("agentMarkupUse")
        use.setStyleSheet(_BTN_PRIMARY_PILL)
        use.setDefault(True)
        use.clicked.connect(self._use)
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_OUTER, 0, SPACE_OUTER, 0)
        foot.setSpacing(SPACE_CARD)
        foot.addStretch(1)
        foot.addWidget(cancel)
        foot.addWidget(use)
        col.addLayout(foot)
        for keys, slot in ((QKeySequence.StandardKey.Undo, self.board.undo),
                           (QKeySequence.StandardKey.ZoomIn, lambda: self.board.zoom_by(1.25)),
                           (QKeySequence.StandardKey.ZoomOut, lambda: self.board.zoom_by(1 / 1.25)),
                           ("Ctrl+0", self.board.fit)):
            QShortcut(QKeySequence(keys), self).activated.connect(slot)
        self._zoom.ensurePolished()
        widest = max(self._zoom.fontMetrics().horizontalAdvance(t) for t in (_tr("Fit"), "1600 %"))
        self._zoom.setFixedWidth(widest + 12)
        self._mode("draw")
        self._size_to(picture)
        self.board.setFocus()

    def _size_to(self, picture: QImage) -> None:

        screen = self.screen().availableGeometry() if self.screen() is not None else None
        max_w = 900 if screen is None else min(900, int(screen.width() * 0.85))
        max_h = 760 if screen is None else min(760, int(screen.height() * 0.85))
        chrome = 120
        k = min((max_h - chrome) / picture.height(), max_w / picture.width())
        self.resize(max(min(520, max_w), int(picture.width() * k)), int(picture.height() * k) + chrome)

    def _mode(self, mode: str) -> None:
        self.board.set_mode(mode)
        self._draw.set_active(mode == "draw")
        self._comment.set_active(mode == "comment")
        self._hand.set_active(mode == "pan")


        self._hint.setVisible(mode == "comment")
        self._dot.setVisible(mode != "comment")
        self.board.setFocus()

    def _show_zoom(self, k: float) -> None:
        self._zoom.setText(_tr("Fit") if self.board._fitted else f"{round(k * 100)} %")

    def _pick_colour(self, _checked=False) -> None:
        self._dot.setChecked(False)
        popover = _ColourPopover(self.board.colour, self)
        popover.picked.connect(self._set_colour)
        popover.adjustSize()
        at = self._dot.mapToGlobal(QPoint(self._dot.width() // 2, 0))
        popover.move(at.x() - popover.width() // 2, at.y() - popover.height() - 8)
        show_popped(popover, below=False)
        popover.setFocus()

    def _set_colour(self, colour: str) -> None:
        self.board.colour = colour
        self._dot.set_colour(colour)
        self._mode("draw")

    def _use(self) -> None:
        self.marked.emit(self.board.finished_marks())
        self.accept()
