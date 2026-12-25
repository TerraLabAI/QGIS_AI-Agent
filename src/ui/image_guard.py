# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later








from __future__ import annotations

from typing import Callable

from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QImage, QImageReader, QPainter


def read_bounded_image(source, max_pixels: int,
                       scaled: Callable[[QSize], QSize | None] | None = None,
                       *, scale_formats: tuple[bytes, ...] = ()) -> QImage | None:





    try:
        if isinstance(source, (bytes, bytearray)):
            buffer = QBuffer()
            buffer.setData(QByteArray(bytes(source)))
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
        else:
            reader = QImageReader(str(source))
        size = reader.size()
        if size.isValid():
            if size.width() * size.height() > max_pixels:
                return None
            can_scale = not scale_formats or bytes(reader.format()).lower() in scale_formats
            target = scaled(size) if scaled is not None and can_scale else None
            if target is not None:
                reader.setScaledSize(target)
        image = reader.read()
        if image.isNull() or image.width() * image.height() > max_pixels:
            return None
        return image
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return None


def cover_image(image: QImage, width: int, height: int) -> QImage:

    if image.isNull() or width < 1 or height < 1:
        return QImage()
    w, h = image.width(), image.height()
    if w * height == h * width:
        return image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)
    scale = min(w / width, h / height)
    if scale >= 1:

        cw, ch = round(width * scale), round(height * scale)
        crop = image.copy((w - cw) // 2, (h - ch) // 2, cw, ch)
        return crop.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)

    sw, sh = width * scale, height * scale
    source = QRectF((w - sw) / 2, (h - sh) / 2, sw, sh)
    result = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if result.isNull():
        return result
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(QRectF(0, 0, width, height), image, source)
    finally:
        painter.end()
    return result
