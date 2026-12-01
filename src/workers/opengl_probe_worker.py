# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






import json
import os
import sys
import time

from qgis.PyQt.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext, QSurfaceFormat


def main() -> None:
    major, minor, profile, renderable, depth, stencil, samples = (int(value) for value in sys.argv[1:8])
    app = QGuiApplication(["opengl-probe"])
    wanted = QSurfaceFormat()
    wanted.setVersion(major, minor)
    wanted.setProfile(QSurfaceFormat.OpenGLContextProfile(profile))
    wanted.setRenderableType(QSurfaceFormat.RenderableType(renderable))
    wanted.setDepthBufferSize(depth)
    wanted.setStencilBufferSize(stencil)
    wanted.setSamples(samples)
    context = QOpenGLContext()
    context.setFormat(wanted)

    print("creating", flush=True)
    created = context.create()
    if created:
        surface = QOffscreenSurface()
        surface.setFormat(context.format())
        surface.create()
        if context.makeCurrent(surface):
            context.doneCurrent()

    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.05)
    found = context.format()
    print(json.dumps({"created": bool(created), "major": found.majorVersion(), "minor": found.minorVersion()}))
    sys.stdout.flush()

    os._exit(0)


if __name__ == "__main__":
    main()
