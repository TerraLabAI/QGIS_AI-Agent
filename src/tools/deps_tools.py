# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later














from __future__ import annotations

import contextlib
import importlib
import importlib.util
import os
import site
import sys
import tempfile
import time
import uuid

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QThread

from ..core.logger import log
from ..core.policy import AGENT_HOME
from ..core.tool_registry import Tool, ToolRegistry, coded_fact, tool_error


OPTIONAL_DEPENDENCIES = {
    "earthengine": {
        "package": "earthengine-api",
        "import_name": "ee",
        "unlocks": "Google Earth Engine tools",

        "session_state": "earthengine_tools",

        "words": "earthengine_card",
    },



    "pdf": {
        "package": "pypdf",
        "import_name": "pypdf",
        "unlocks": "PDF pages in execute_code (pypdf)",
    },



    "images": {
        "package": "pillow",
        "import_name": "PIL",
        "unlocks": "PNG and JPEG files in execute_code (PIL)",
    },





    "learning": {
        "package": "scikit-learn",
        "import_name": "sklearn",
        "unlocks": "Random forest, SVM and accuracy scores in execute_code (scikit-learn)",
    },
}










ANALYSIS_LIBRARIES = {
    "arrays": "numpy",
    "geometry": "shapely",
    "projections": "pyproj",
    "raster": "rasterio",
    "gdal": "osgeo",
    "tables": "pandas",
    "geotables": "geopandas",
    "stats": "scipy",
    "charts": "matplotlib",
    "learning": "sklearn",
    "excel": "openpyxl",
    "graphs": "networkx",
    "xml": "lxml",
    "postgres": "psycopg2",
    "ogc": "owslib",
}





_IMPORTABLE: list = []


def importable_libraries() -> tuple[str, ...]:

    if not _IMPORTABLE:
        _ensure_deps_on_path()
        names = set(ANALYSIS_LIBRARIES.values())
        names.update(str(spec["import_name"]) for spec in OPTIONAL_DEPENDENCIES.values())
        _IMPORTABLE.append(tuple(sorted(name for name in names if _is_installed(name))))
    return _IMPORTABLE[0]


_INSTALL_TASKS: dict[str, dict] = {}
_WORKERS: list = []




_STALE_RUNNING_S = 15 * 60


_SWEEP_FINISHED_AFTER_S = 30 * 60







_INFLIGHT_PROPERTY = "terralab_ai_agent_dep_install"


def _is_installed(import_name: str) -> bool:

    try:
        return importlib.util.find_spec(import_name) is not None
    except Exception:  # nosec B110
        return False


def _resolve_feature(args: dict):






    allowed = sorted(OPTIONAL_DEPENDENCIES.keys())
    feature = (args.get("feature") or "").strip()
    if feature:
        spec = OPTIONAL_DEPENDENCIES.get(feature)
        if not spec:
            return None, tool_error(f"Unknown feature '{feature}'. Allowed features: {allowed}", "INVALID_ARGS")
        return feature, spec

    package = (args.get("package") or "").strip()
    if package:
        for key, spec in OPTIONAL_DEPENDENCIES.items():
            if spec["package"] == package:
                return key, spec
        return None, tool_error(f"Package '{package}' is not whitelisted. Allowed features: {allowed}",
                                "INVALID_ARGS", hint="dependency_package_not_whitelisted",
                                package=package, allowed=allowed)

    return None, tool_error(f"Needs 'feature' (one of {allowed}) or a whitelisted 'package'.",
                            "INVALID_ARGS", hint="dependency_args_missing", allowed=allowed)


def _pip_failure_message(rc: int, log_tail: str) -> tuple[str, dict]:














    held = ("winerror 5" in log_tail.lower() or "winerror 32" in log_tail.lower()
            or "access is denied" in log_tail.lower()
            or "used by another process" in log_tail.lower())
    if held:
        return ("This package is already partly installed and QGIS is holding one of its "
                "files open, so pip could not replace it."), coded_fact(hint="pip_file_held")
    return f"pip exited with code {rc}.", {}


_NETWORK_FAILURE = ("proxyerror", "sslerror", "certificate_verify_failed", "newconnectionerror",
                    "connecttimeout", "connection to pypi.org", "tunnel connection failed",
                    "could not fetch url", "max retries exceeded")


def _network_failure(pip_log: str) -> tuple[str, dict] | None:


    if not any(word in pip_log.lower() for word in _NETWORK_FAILURE):
        return None
    return ("pip could not reach pypi.org or files.pythonhosted.org (proxy, firewall or TLS "
            "inspection)."), coded_fact(hint="pip_network")


def _proxy_args(proxy: dict | None) -> tuple[list, list]:

    from urllib.parse import quote

    if not proxy or not proxy.get("host"):
        return [], []
    auth, secrets = "", []
    if proxy.get("user"):
        user, password = quote(str(proxy["user"]), safe=""), quote(str(proxy.get("password") or ""), safe="")
        auth = f"{user}:{password}@" if password else f"{user}@"
        secrets = [s for s in (str(proxy.get("password") or ""), password) if s]
    return ["--proxy", f"http://{auth}{proxy['host']}:{int(proxy.get('port') or 8080)}"], secrets


def _pip_network(target: str) -> tuple[list, str, list, object]:









    from ..core import ws_proxy

    args, secrets, ca_file, ask = [], [], "", None
    if not any(os.environ.get(name) for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")):
        proxy, ask = ws_proxy.deferred_proxy("pypi.org")
        args, secrets = _proxy_args(proxy)
    ca_pem, _insecure = ws_proxy.resolve_tls("pypi.org")
    if ca_pem:
        try:
            from pip._vendor import certifi

            with open(certifi.where(), "rb") as fh:
                bundle = fh.read()
            ca_file = os.path.join(target, f".pip-ca-{uuid.uuid4().hex[:8]}.pem")
            with open(ca_file, "wb") as fh:
                fh.write(bundle.rstrip(b"\n") + b"\n" + ca_pem)
            args += ["--cert", ca_file]
        except (ImportError, OSError) as e:
            log(f"pip keeps its own CA list: {type(e).__name__}")
            ca_file = ""
    return args, ca_file, secrets, ask


def deps_dir() -> str:










    return os.path.join(AGENT_HOME, "site-packages",
                        f"py{sys.version_info[0]}.{sys.version_info[1]}")


def _imported_from(folder: str) -> list[str]:

    root = os.path.normcase(os.path.abspath(folder)) + os.sep
    names = set()
    for name, module in list(sys.modules.items()):
        attrs = getattr(module, "__dict__", None)
        path = attrs.get("__file__") if isinstance(attrs, dict) else None
        if isinstance(path, str) and os.path.normcase(os.path.abspath(path)).startswith(root):
            names.add(name.partition(".")[0])
    return sorted(names)


def _refresh_user_site():






    for path in (deps_dir(), _legacy_user_site()):
        if path and path not in sys.path:
            sys.path.append(path)
    importlib.invalidate_caches()


def _ensure_deps_on_path() -> None:

    for path in (deps_dir(), _legacy_user_site()):
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)


def _legacy_user_site() -> str:

    try:
        return site.getusersitepackages() or ""
    except Exception:  # nosec B110
        return ""


def _application():






    try:
        return QCoreApplication.instance()
    except Exception:  # nosec B110
        return None


def _set_inflight(package: str) -> None:

    app = _application()
    if app is None:
        return
    try:
        app.setProperty(_INFLIGHT_PROPERTY, [str(package), time.monotonic()])
    except Exception as exc:  # noqa: BLE001
        log(f"Running install not recorded across the reload: {exc}")


def _clear_inflight() -> None:
    app = _application()
    if app is None:
        return
    with contextlib.suppress(Exception):
        app.setProperty(_INFLIGHT_PROPERTY, None)


def _inflight_package() -> str:






    app = _application()
    if app is None:
        return ""
    try:
        recorded = app.property(_INFLIGHT_PROPERTY)
        package, started = str(recorded[0]), float(recorded[1])
    except Exception:  # nosec B110
        return ""
    if time.monotonic() - started > _STALE_RUNNING_S:
        _clear_inflight()
        return ""
    return package


def shutdown() -> None:












    app = _application()
    for worker in list(_WORKERS):
        try:
            if not worker.isRunning():
                continue
            if app is not None:
                worker.setParent(app)
            worker.finished.connect(_clear_inflight)
            _set_inflight(getattr(worker, "_package", ""))
            log(f"Dependency install still running at unload: {getattr(worker, '_package', '?')}")
        except (RuntimeError, TypeError) as exc:
            log(f"Install worker not handed over on unload: {exc}")
    _WORKERS.clear()
    _INSTALL_TASKS.clear()


def _install_label(args: dict) -> str:

    if not args.get("feature") and args.get("package"):
        return QT_TRANSLATE_NOOP("AIAgent", "Install {package}")
    return ""


def register_deps_tools(registry: ToolRegistry):
    _ensure_deps_on_path()
    registry.register(Tool(
        name="check_optional_dependencies",
        danger="read",
        label=QT_TRANSLATE_NOOP("AIAgent", "Check the optional dependencies"),
        input_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        handler=_check,
    ))

    registry.register(Tool(
        name="install_dependency",
        danger="destructive",
        label=QT_TRANSLATE_NOOP("AIAgent", "Install {feature}"),
        label_for=_install_label,
        input_schema={
            "type": "object",
            "properties": {
                "feature": {
                    "type": "string",

                    "enum": sorted(OPTIONAL_DEPENDENCIES),
                },
                "package": {"type": "string"},
            },
            "required": [],
        },
        handler=_install,
        always_confirm=True,
    ))

    registry.register(Tool(
        name="install_dependency_status",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
            },
            "required": ["task_id"],
        },
        handler=_install_status,
    ))

    log("Optional-dependency tools registered")




_USER_CONTENT_PROVIDERS = frozenset({"model", "project", "script"})


def _qgis_capabilities() -> dict:












    out: dict = {}
    try:
        from qgis.core import QgsApplication

        registry = QgsApplication.processingRegistry()
        counts: dict = {}
        for alg in registry.algorithms():
            prefix = alg.id().split(":", 1)[0]
            counts[prefix] = counts.get(prefix, 0) + 1
        registered = sorted(p.id() for p in registry.providers())
        out["processing_providers"] = {name: counts.get(name, 0) for name in registered}





        empty = [name for name in registered
                 if not counts.get(name) and name not in _USER_CONTENT_PROVIDERS]
        if empty:
            out["providers_registered_but_empty"] = empty
        out["algorithms_total"] = sum(counts.values())
    except Exception as exc:  # noqa: BLE001
        out["processing_providers"] = f"not readable: {exc}"
    try:
        from qgis.core import QgsProviderRegistry

        out["data_providers"] = sorted(QgsProviderRegistry.instance().providerList())
    except Exception as exc:  # noqa: BLE001
        out["data_providers"] = f"not readable: {exc}"
    return out


def _session_state(spec: dict) -> dict:

    name = spec.get("session_state")
    if not name:
        return {}
    try:
        import importlib

        return dict(importlib.import_module(f"{__package__}.{name}").session_state())
    except Exception as exc:  # noqa: BLE001
        return {"state_unreadable": str(exc)[:160]}


def _check(args: dict) -> dict:
    deps = []
    installed_count = 0
    for feature, spec in OPTIONAL_DEPENDENCIES.items():
        installed = _is_installed(spec["import_name"])
        if installed:
            installed_count += 1
        deps.append({
            "feature": feature,
            "package": spec["package"],
            "installed": installed,
            "unlocks": spec["unlocks"],

            "unlocks_hint": "dependency_unlocks",
            **(_session_state(spec) if installed else {}),
            **coded_fact(hint="dependency_post_install", variant=spec.get("words", feature), package=spec["package"],
                         import_name=spec["import_name"]),
        })

    total = len(OPTIONAL_DEPENDENCIES)
    capabilities = _qgis_capabilities()
    out: dict = {
        "dependencies": deps,
        "qgis_capabilities": capabilities,
        "_summary": f"{installed_count} of {total} optional features installed",
    }
    empty = capabilities.get("providers_registered_but_empty")
    if empty:
        names = ", ".join(empty)
        out["_summary"] += (
            f"; {names} {'is' if len(empty) == 1 else 'are'} registered with no algorithms, "
            f"so an id under {'it' if len(empty) == 1 else 'them'} resolves to nothing here"
        )
    missing = [d["feature"] for d in deps if not d["installed"]]
    if missing:
        out.update(coded_fact(hint="dependency_install_next", feature=missing[0]))
    return out


class _InstallWorker(QThread):


    def __init__(self, task: dict, package: str, import_name: str, network: tuple = ([], "", [], None)):
        super().__init__()
        self._task = task
        self._package = package
        self._import_name = import_name
        self._network_args, self._ca_file, self._secrets, self._ask_proxy = network

    def _record(self, msg: str):
        t = self._task
        t["message"] = msg
        t["timeline"].append({"t": round(time.monotonic() - t["t0"], 1), "msg": msg})

    def run(self):
        t = self._task
        try:
            self._record("starting")
            try:
                from pip._internal.cli.main import main as _pip_main
            except Exception as e:
                t["status"] = "error"
                t["error"] = f"In-process pip unavailable ({e})."
                t["hint"] = "pip_unavailable"
                self._record("failed: pip unavailable")
                return

            if self._ask_proxy is not None:
                proxy_args, proxy_secrets = _proxy_args(self._ask_proxy())
                self._network_args = [*proxy_args, *self._network_args]
                self._secrets = [*self._secrets, *proxy_secrets]
            self._record("pip running")





            log_fd, log_path = tempfile.mkstemp(prefix="qgis_ai_agent_pip_", suffix=".log")
            os.close(log_fd)
            try:
                target = deps_dir()
                os.makedirs(target, exist_ok=True)





                in_use = _imported_from(target)
                if in_use:
                    t["kept_loaded"] = in_use
                rc = _pip_main([
                    "install", "--target", target, *([] if in_use else ["--upgrade"]),
                    "--disable-pip-version-check", *self._network_args,
                    "--no-input", "-q", "--log", log_path, self._package,
                ])
            except SystemExit as e:
                rc = int(e.code) if isinstance(e.code, int) else 1
            except Exception as e:
                t["error"] = f"pip raised: {e}"
                rc = 1

            t["return_code"] = rc
            try:


                with open(log_path, encoding="utf-8", errors="replace") as fh:
                    whole = fh.read()
                t["network_failure"] = _network_failure(whole)
                tail = whole[-2000:]
                for secret in self._secrets:
                    tail = tail.replace(secret, "****")
                t["output_tail"] = tail
            except OSError:
                t["output_tail"] = ""
            finally:
                for path in (log_path, self._ca_file):
                    if path:
                        with contextlib.suppress(OSError):
                            os.remove(path)

            self._record("verifying")
            _refresh_user_site()
            installed = _is_installed(self._import_name)

            if rc == 0 and installed:
                t["status"] = "complete"
                self._record("done")
            else:
                t["status"] = "error"
                if not t.get("error"):
                    if rc != 0:
                        t["error"], fact = (t.pop("network_failure", None)
                                            or _pip_failure_message(rc, t.get("output_tail") or ""))
                        t.update(fact)
                    elif t.get("kept_loaded"):
                        t["error"] = (f"pip finished but '{self._import_name}' still does not import: packages "
                                      "this QGIS already loaded were left as they are.")
                        t.update(coded_fact(hint="pip_file_held"))
                    else:
                        t["error"] = f"pip finished but '{self._import_name}' still does not import."
                self._record("failed")
        except Exception as e:
            import traceback
            t["status"] = "error"
            t["error"] = f"{e}\n{traceback.format_exc()}"
            self._record("failed: unexpected error")
        finally:
            t["finished_at"] = time.time()


def _sweep_finished_tasks():


    now = time.time()
    stale = [
        tid for tid, t in _INSTALL_TASKS.items()
        if t["status"] != "running" and t.get("finished_at") and (now - t["finished_at"]) > _SWEEP_FINISHED_AFTER_S
    ]
    for tid in stale:
        _INSTALL_TASKS.pop(tid, None)


def _install(args: dict) -> dict:
    feature, resolved = _resolve_feature(args)
    if feature is None:
        return resolved
    spec = resolved
    package = spec["package"]
    import_name = spec["import_name"]

    if _is_installed(import_name):
        return {"already_installed": True, "feature": feature, "package": package}



    try:
        os.makedirs(deps_dir(), exist_ok=True)
    except OSError as exc:
        return tool_error(f"Cannot create the folder optional packages install into: {exc}",
                          hint="dependency_folder_unwritable", package=package)

    orphan = _inflight_package()
    if orphan:
        return tool_error(f"An install of {orphan} started before the plugin was reloaded is still "
                          "running in this QGIS session.",
                          hint="dependency_install_in_flight", package=orphan)

    _sweep_finished_tasks()
    now = time.monotonic()
    for tid, t in _INSTALL_TASKS.items():
        if t["status"] != "running":
            continue



        if now - t.get("t0", now) > _STALE_RUNNING_S:
            t["status"] = "error"
            t["error"] = "timed out"
            t["finished_at"] = time.time()
            continue
        return tool_error(f"Install task {tid} is already running. Poll it or wait.")

    task_id = "depinstall-" + uuid.uuid4().hex[:8]
    task = {
        "status": "running", "message": "queued", "error": None,
        "feature": feature, "package": package, "import_name": import_name,
        "timeline": [], "return_code": None, "output_tail": None,
        "t0": time.monotonic(), "started_at": time.time(), "finished_at": None,
    }
    _INSTALL_TASKS[task_id] = task
    target = deps_dir()
    os.makedirs(target, exist_ok=True)
    worker = _InstallWorker(task, package, import_name, _pip_network(target))
    _WORKERS.append(worker)
    worker.finished.connect(lambda w=worker: _WORKERS.remove(w) if w in _WORKERS else None)
    worker.start()
    log(f"Dependency install task {task_id} started ({package})")
    return {
        "task_id": task_id,
        "status": "running",
        "package": package,
        **coded_fact(hint="dependency_install_started", task_id=task_id),
    }


def _install_status(args: dict) -> dict:
    t = _INSTALL_TASKS.get(args.get("task_id", ""))
    if not t:
        return {**tool_error("Unknown task_id", "INVALID_ARGS"), "known": list(_INSTALL_TASKS.keys())}

    elapsed = round((t["finished_at"] or time.time()) - t["started_at"], 1)
    installed_now = _is_installed(t["import_name"])
    out: dict = {
        "status": t["status"],
        "package": t["package"],
        "elapsed_s": elapsed,
        "return_code": t["return_code"],
        "installed_now": installed_now,
        "timeline": t["timeline"][-15:],
    }
    if t.get("output_tail"):
        out["output_tail"] = t["output_tail"]
    if t.get("kept_loaded"):
        out["kept_loaded"] = t["kept_loaded"]
    if t["error"]:
        out["error"] = t["error"]


        if t.get("hint"):
            out["hint"] = t["hint"]
    if t["status"] == "complete":
        words = OPTIONAL_DEPENDENCIES.get(t["feature"], {}).get("words", t["feature"])
        out.update(coded_fact(hint="dependency_post_install", variant=words, package=t["package"],
                              import_name=t["import_name"]))
    return out
