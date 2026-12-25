# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






def _drop_stale_modules() -> None:









    import sys

    prefix = __name__ + "."
    for name in [key for key in sys.modules if key.startswith(prefix)]:
        sys.modules.pop(name, None)


_drop_stale_modules()


def _read_ahead() -> None:











    import importlib.util
    import os
    import sys
    import threading
    import time

    if os.name != "nt":
        return
    from concurrent.futures import ThreadPoolExecutor
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
    try:
        compiled = os.path.exists(importlib.util.cache_from_source(os.path.join(src, "plugin.py")))
    except (NotImplementedError, ValueError):
        return

    suffix = f".{sys.implementation.cache_tag}.pyc" if compiled else ".py"

    def read_all() -> None:




        if sys.is_finalizing():
            return
        files = [os.path.join(folder, name) for folder, dirs, names in os.walk(src)
                 for name in names if name.endswith(suffix)]


        tools, ui = os.path.join(src, "tools") + os.sep, os.path.join(src, "ui") + os.sep
        files.sort(key=lambda path: 0 if path.startswith(tools) else 1 if path.startswith(ui) else 2)

        def read(path: str) -> None:
            try:
                with open(path, "rb") as handle:
                    handle.read()
            except OSError:
                pass

        if compiled:



            began = time.perf_counter()
            for path in files[:6]:
                read(path)
            if time.perf_counter() - began < 0.006:
                return
            files = files[6:]

        try:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="ai-agent-read-ahead") as pool:
                list(pool.map(read, files))
        except RuntimeError:
            return

    threading.Thread(target=read_all, name="ai-agent-read-ahead", daemon=True).start()


_read_ahead()


def classFactory(iface):
    from .src.plugin import AIAgentPlugin

    return AIAgentPlugin(iface)
