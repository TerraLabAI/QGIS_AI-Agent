# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager

_PDF_CHILD_S = 170.0



DRIVER_LOCK = threading.Lock()
CHILD_LIMIT = threading.Semaphore(2)
WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workers",
                      "pdf_page_worker.py")


def acquire(lock, cancelled) -> bool:

    while True:
        if cancelled is not None and cancelled():
            return False
        if lock.acquire(timeout=0.1):
            return True


@contextmanager
def child_workspace(cancelled):

    from ..core.host_platform import remove_tree
    from ..core.policy import create_managed_temp_dir

    if not acquire(CHILD_LIMIT, cancelled):
        yield None
        return
    work = None
    try:
        work = create_managed_temp_dir("pdfpage-")
        yield work
    finally:
        CHILD_LIMIT.release()
        if work:
            remove_tree(work)


def child_options(python, work):
    import subprocess  # nosec B404

    from ..core.host_platform import IS_WINDOWS
    from .child_python import environment

    env = environment(python, work)
    env["GDAL_PAM_ENABLED"] = "NO"
    options = {"cwd": work, "env": env, "stdin": subprocess.DEVNULL, "stderr": subprocess.STDOUT}
    if IS_WINDOWS:
        options["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                    | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    return options


@contextmanager
def pdf_document():

    from qgis.PyQt.QtCore import QSize

    binding = QSize.__module__.rpartition(".")[0]
    for module in dict.fromkeys(("qgis.PyQt.QtPdf", f"{binding}.QtPdf")):
        try:
            document_class = __import__(module, fromlist=["QPdfDocument"]).QPdfDocument
            break
        except (ImportError, AttributeError):
            continue
    else:
        yield None
        return
    try:
        document = document_class(None)
    except TypeError:
        document = document_class()
    try:
        yield document
    finally:
        close = getattr(document, "close", None)
        if callable(close):
            close()


def draw_pdf_page(path: str, width: int, height: int = 0, dpi: float = 0, page: int = 1, *, preview_pixels: int = 0):








    import json
    import subprocess  # nosec B404

    from qgis.PyQt.QtGui import QImage

    from ..core.background import run_on_main_thread
    from .child_python import _tail, exit_name, python_for_child, start_refused
    from .render_wait import stop_requested

    python = run_on_main_thread(python_for_child, timeout=10)
    if not python:
        return None, 0, ""
    with child_workspace(stop_requested) as work:
        if not work:
            return None, 0, "the page was stopped"
        out_png, log_path = os.path.join(work, "page.png"), os.path.join(work, "worker.log")
        report = os.path.join(work, "page.json")
        if preview_pixels:
            args = ["--preview", path, str(page), str(width), str(preview_pixels), out_png, report]
        else:
            args = [path, out_png, str(int(width)), str(int(height)), f"{dpi:.3f}", str(int(page))]
        kwargs = child_options(python, work)
        with open(log_path, "wb") as log_handle:
            try:
                process = subprocess.Popen(  # nosec B603
                    [python, "-s", WORKER, *args],
                    stdout=log_handle, **kwargs)
            except OSError as exc:
                if preview_pixels:

                    return None, 0, "could not start the PDF preview"
                start_refused(exc)
                return None, 0, ""
            started = time.monotonic()
            while process.poll() is None:
                if stop_requested() or time.monotonic() - started > _PDF_CHILD_S:
                    process.kill()
                    process.wait()
                    return None, 0, ("the page was stopped" if stop_requested()
                                  else f"GDAL drew nothing in {int(_PDF_CHILD_S)} s")
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
        code = process.returncode
        if code != 0 or not os.path.isfile(out_png):
            name = exit_name(code)
            return None, 0, ("GDAL's PDF driver ended without a page" + (f" ({name})" if name else "")
                          + (f": {_tail(log_path, 300)}" if not name and _tail(log_path, 300) else ""))
        image = QImage(out_png)
        if image.isNull():
            return None, 0, "the page GDAL drew did not decode"
        pages = 0
        if preview_pixels:
            with open(report, encoding="utf-8") as handle:
                pages = int(json.load(handle)["pages"])
        return image, pages, ""
