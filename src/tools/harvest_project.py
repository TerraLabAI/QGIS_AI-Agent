# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later






from __future__ import annotations

import os
import re
import socket

from qgis.core import (
    QgsAbstractDatabaseProviderConnection,
    QgsApplication,
    QgsDataSourceUri,
    QgsExpressionContextUtils,
    QgsMapThemeCollection,
    QgsProject,
    QgsProviderRegistry,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP
from qgis.utils import iface

from ..core import accounts
from ..core.attribute_tables import tables_closed
from ..core.crs_ref import crs_ref
from ..core.numbers import as_int
from ..core.quiet_credentials import no_login_prompt
from ..core.tool_registry import Tool, ToolRegistry, tool_error
from . import pg_read
from ._compat import enum_value
from ._layers import error_summary
from .layer_lookup import _jsonable_value


def _runs_own_sql(args: dict) -> bool:






    return bool(str(args.get("sql") or "").strip())


_PG_MODES = ["endpoint_using_auth_manager", "service_using_auth_manager", "service_only"]
_PG_SSL_MODES = ["prefer", "disable", "allow", "require", "verify-ca", "verify-full"]
_SCALAR = {"type": ["string", "number", "boolean"]}


def register_harvest_project_tools(registry: ToolRegistry):
    registry.register(Tool(
        name="list_connections",
        danger="read",
        catalog=True,
        input_schema={
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
            },
            "required": [],
        },
        handler=_list_connections,
    ))

    registry.register(Tool(
        name="create_postgresql_connection",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "connection_mode": {"type": "string", "enum": _PG_MODES},
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "database": {"type": "string"},
                "auth_config_id": {"type": "string"},
                "ssl_mode": {"type": "string", "enum": _PG_SSL_MODES},
                "service": {"type": "string"},
            },
            "required": ["name", "connection_mode"],

            "x-sign-in": True,
        },
        handler=_create_postgresql_connection,


        always_confirm=lambda args: bool(args.get("auth_config_id") or str(args.get("host") or "").strip()),
    ))

    registry.register(Tool(
        name="list_connection_tables",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "connection": {"type": "string"},
                "schema": {"type": "string"},
            },
            "required": ["provider", "connection"],
        },
        handler=_list_connection_tables,
    ))

    registry.register(Tool(
        name="add_layer_from_connection",
        danger="write",
        loads_source=True,
        label=QT_TRANSLATE_NOOP("AIAgent", "Add {table} from {connection}"),
        input_schema={
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "connection": {"type": "string"},
                "table": {"type": "string"},
                "schema": {"type": "string"},
                "sql": {"type": "string"},
                "geometry_column": {"type": "string"},
                "primary_key": {"type": "string"},
                "name": {"type": "string"},
            },
            "required": ["provider", "connection"],
        },
        handler=_add_layer_from_connection,
        destructive_when=_runs_own_sql,

        always_confirm=_runs_own_sql,
    ))

    registry.register(Tool(
        name="execute_connection_sql",




        danger="destructive",
        reads_first=True,
        label=QT_TRANSLATE_NOOP("AIAgent", "Run SQL on {connection}"),
        input_schema={
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "connection": {"type": "string"},
                "sql": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": _CONNECTION_SQL_MAX_ROWS},
            },
            "required": ["provider", "connection", "sql"],
        },
        handler=_execute_connection_sql,
    ))

    registry.register(Tool(
        name="get_bookmarks",
        danger="read",
        input_schema={
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["all", "project", "user"]},
            },
            "required": [],
        },
        handler=_get_bookmarks,
    ))

    registry.register(Tool(
        name="get_map_themes",
        danger="read",
        input_schema={"type": "object", "properties": {}, "required": []},
        handler=_get_map_themes,
    ))

    registry.register(Tool(
        name="add_map_theme",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=_add_map_theme,
    ))

    registry.register(Tool(
        name="apply_map_theme",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=_apply_map_theme,
    ))

    registry.register(Tool(
        name="set_project_variable",
        danger="write",
        input_schema={
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "value": dict(_SCALAR),
            },
            "required": ["key", "value"],
        },
        handler=_set_project_variable,
    ))







_SECRET_NAMES = ("sslpassword", "password", "pass", "pwd")


def _quoted_run(quote: str) -> str:
    return f"{quote}(?:\\\\.|[^{quote}\\\\])*{quote}"


_URI_SECRET_RE = re.compile(
    r"\b(" + "|".join(_SECRET_NAMES) + ")=(" + "|".join((_quoted_run("'"), _quoted_run('"'), r"\S*")) + ")",
    re.IGNORECASE,
)


def _has_flag(flags, flag) -> bool:
    if flag is None:
        return False
    try:
        return bool(flags & flag)
    except TypeError:
        return False


def _redact_uri(uri: str) -> str:
    return _URI_SECRET_RE.sub(r"\1=***", uri or "")





_URI_KEPT = frozenset({"host", "hostaddr", "port", "dbname", "database", "service", "sslmode", "schema",
                       "table", "type", "path", "srid", "zmin", "zmax", "crs", "format", "layers", "styles",
                       "version", "mode"})
_URI_PAIR_RE = re.compile(r"([A-Za-z][\w:.-]*)=('(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|[^\s&]*)")


def _bare_url(value: str) -> str:

    from urllib.parse import unquote, urlsplit

    text = unquote(value.strip("'\""))
    try:
        parts = urlsplit(text)
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.hostname or ''}{port}{parts.path}" if parts.scheme else ""


def _listed_uri(uri: str) -> str:

    text = (uri or "").strip()
    if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", text):
        return _bare_url(text)
    if "=" not in text:
        return text
    kept = []
    for key, value in _URI_PAIR_RE.findall(text):
        name = key.lower()
        if name == "url":
            kept.append(f"url={_bare_url(value)}")
        elif name in _URI_KEPT:
            kept.append(f"{key}={value}")
    return " ".join(kept)


class _NoConnections(Exception):


    def __init__(self, unknown: bool, reason=None):
        super().__init__(str(reason))
        self.unknown = unknown
        self.reason = reason


def _connections_by_name(provider: str) -> dict:

    metadata = QgsProviderRegistry.instance().providerMetadata(provider)
    if metadata is None:
        raise _NoConnections(unknown=True)
    try:
        return metadata.connections(False)
    except Exception as exc:
        raise _NoConnections(unknown=False, reason=exc) from exc


def _saved_connection(provider: str, connection: str):

    try:
        available = _connections_by_name(provider)
    except _NoConnections as missing:
        if missing.unknown:
            return None, tool_error(f"Unknown data provider: {provider!r}", "INVALID_ARGS",
                                    hint="connection_provider_unknown")
        return None, tool_error(f"Provider {provider!r} has no saved-connection support: {missing.reason}",
                                "INVALID_ARGS", hint="connection_database_providers")
    found = available.get(connection)
    if found is not None:
        return found, None
    return None, tool_error(f"No saved {provider!r} connection named {connection!r} (available: {sorted(available)})",
                            "INVALID_ARGS", hint="connection_unknown")


def _saved_database(provider: str, connection: str, not_a_database: str):

    conn, error = _saved_connection(provider, connection)
    if error is None and not isinstance(conn, QgsAbstractDatabaseProviderConnection):
        error = tool_error(not_a_database, "INVALID_ARGS", hint="connection_database_providers")
    return (None, error) if error else (conn, None)


def _bookmark_summary(bookmark, scope: str) -> dict:
    box = bookmark.extent()
    crs = box.crs()
    corners = zip(("xmin", "ymin", "xmax", "ymax"),
                  (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))
    return {"id": bookmark.id(), "name": bookmark.name(), "group": bookmark.group(), "scope": scope,
            "extent": dict(corners), "crs": crs.authid() if crs.isValid() else None}


def _bookmark_managers(scope: str) -> list:
    managers = []
    if scope in ("project", "all"):
        managers.append(("project", QgsProject.instance().bookmarkManager()))
    if scope in ("user", "all"):
        managers.append(("user", QgsApplication.bookmarkManager()))
    return managers


def _theme_not_found(name: str) -> dict:
    existing = QgsProject.instance().mapThemeCollection().mapThemes()
    return tool_error(
        f"Map theme not found: {name!r}. Existing themes: {existing}",
        "INVALID_ARGS", hint="layout_theme_not_found", theme=name,
    )


def _connection_rows(provider: str) -> list:

    try:
        available = _connections_by_name(provider)
    except _NoConnections:
        return []
    rows = []
    for label, conn in available.items():
        row = {"provider": provider, "name": label}
        try:
            row["uri"] = _listed_uri(conn.uri())
        except Exception:  # nosec B110
            pass
        rows.append(row)
    return rows


def _list_connections(args: dict) -> dict:
    registry = QgsProviderRegistry.instance()
    only = args.get("provider")
    if only and registry.providerMetadata(only) is None:
        return tool_error(f"Unknown data provider: {only!r}", "INVALID_ARGS",
                          f"one of: {', '.join(sorted(registry.providerList()))}")
    rows = [row for key in ([only] if only else registry.providerList()) for row in _connection_rows(key)]
    return {"connections": rows, "count": len(rows)}




_PG_MODE_PARAMS = {
    "endpoint_using_auth_manager": ("host", "port", "database", "auth_config_id"),
    "service_using_auth_manager": ("service", "auth_config_id"),
    "service_only": ("service",),
}








_PG_CONNECT_TIMEOUT_S = 5


_PG_TEXT_ARGS = ("name", "host", "port", "database", "auth_config_id", "service")


def _pg_settings(args: dict):






    mode = args["connection_mode"]
    needs = _PG_MODE_PARAMS[mode]
    settings = {key: "" if args.get(key) is None else str(args.get(key)).strip() for key in _PG_TEXT_ARGS}


    required = tuple(key for key in needs if not (key == "auth_config_id" and "host" in needs))
    missing = next((key for key in ("name", *required) if not settings[key]), None)
    if missing:
        return None, tool_error(f"{missing} is required for connection_mode {mode!r}", "INVALID_ARGS",
                                hint="pg_mode_needs", mode=mode, needs=list(needs))
    stray = next((key for key in _PG_TEXT_ARGS if settings[key] and key not in {"name", "database", *needs}), None)
    if stray:
        return None, tool_error(f"{stray} is not used by connection_mode {mode!r}", "INVALID_ARGS")
    port = None
    if "port" in needs:
        port = as_int(settings["port"], 0)
        if port < 1 or port > 65535:
            return None, tool_error("PostgreSQL port must be an integer from 1 to 65535", "INVALID_ARGS",
                                    hint="pg_port_default")
    settings["port"] = port

    ssl_mode = str(args.get("ssl_mode") or "prefer").strip().lower().replace("_", "-")
    member = "Ssl" + "".join(word.capitalize() for word in ssl_mode.split("-"))
    ssl = (enum_value((QgsDataSourceUri, f"SslMode.{member}"), (QgsDataSourceUri, member))
           if ssl_mode in _PG_SSL_MODES else None)
    if ssl is None:
        return None, tool_error(f"Unknown SSL mode: {ssl_mode!r}", "INVALID_ARGS",
                                    hint="pg_ssl_modes", modes=list(_PG_SSL_MODES))
    settings.update(mode=mode, ssl_mode=ssl_mode, ssl=ssl)
    auth = settings["auth_config_id"]
    if auth and auth not in QgsApplication.authManager().configIds():
        return None, tool_error(f"Authentication configuration {auth!r} does not exist", "INVALID_ARGS",
                                hint="pg_auth_config_missing")
    return settings, None


def _port_answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=2):
            return True
    except (OSError, ValueError):
        return False


def _create_postgresql_connection(args: dict) -> dict:
    settings, refusal = _pg_settings(args)
    if refusal:
        return refusal
    name = settings["name"]
    postgres = QgsProviderRegistry.instance().providerMetadata("postgres")
    if postgres is None:
        return tool_error("The PostgreSQL provider is not available in this QGIS installation")
    try:
        taken = name in postgres.connections(False)
    except Exception as e:
        return tool_error(f"PostgreSQL saved connections are unavailable: {e}")
    if taken:
        return tool_error(f"A saved PostgreSQL connection named {name!r} already exists", "INVALID_ARGS",
                          hint="pg_connection_name_taken")

    uri = QgsDataSourceUri()
    host, port, database, service = settings["host"], settings["port"], settings["database"], settings["service"]

    address = f"postgresql://{host}:{port}/" if host and not service else ""
    from_vault = False
    if address and not settings["auth_config_id"]:


        asked = accounts.check(address, f"Save the QGIS connection {name!r} to the database {database}, "
                                        "with your sign-in kept in it")
        if asked:
            return asked
        settings["auth_config_id"] = accounts.authcfg_for(address)
        from_vault = bool(settings["auth_config_id"])
    if service:
        uri.setConnection(service, database, "", "", settings["ssl"], settings["auth_config_id"])
        where = f"service {service!r}"
    else:
        uri.setConnection(host, str(port), database, "", "", settings["ssl"], settings["auth_config_id"])
        where = f"{host}:{port}/{database}"



    uri.setParam("connect_timeout", str(_PG_CONNECT_TIMEOUT_S))




    try:
        with no_login_prompt():
            opened = postgres.createConnection(uri.uri(False), {})
            opened.executeSql("SELECT 1")
    except Exception as e:
        failure = tool_error(f"Failed to connect to PostgreSQL ({where}): {e}", "EXECUTION_FAILED",
                             hint="pg_connect_failed")


        if address and not args.get("auth_config_id") and _port_answers(host, port):
            return accounts.refused(address, 401, failure, "PostgreSQL")
        return failure
    postgres.saveConnection(opened, name)

    answer = {"provider": "postgres", "name": name, "connection_mode": settings["mode"]}
    answer.update((key, settings[key]) for key in ("host", "database", "auth_config_id", "service")
                  if settings[key] and not (key == "auth_config_id" and from_vault))
    if from_vault:
        answer["signed_in"] = "the user's saved sign-in, kept in this connection"
    if port is not None:
        answer["port"] = port
    answer.update(ssl_mode=settings["ssl_mode"], validated=True)
    return answer


_DB = QgsAbstractDatabaseProviderConnection

_TABLE_KINDS = (("vector", "Vector"), ("raster", "Raster"), ("view", "View"), ("aspatial", "Aspatial"))


def _can(conn, capability: str) -> bool:
    return _has_flag(conn.capabilities(), enum_value((_DB, f"Capability.{capability}"), (_DB, capability)))


def _table_row(table, flag_by_label: dict) -> dict:
    try:
        crs = [c.authid() for c in table.crsList() if c.authid()]
    except Exception:
        crs = []
    flags = table.flags()
    return {"name": table.tableName(), "schema": table.schema() or None,
            "geometry_column": table.geometryColumn() or None, "primary_key": list(table.primaryKeyColumns()),
            "comment": table.comment() or None, "crs": crs,
            "kinds": [label for label, flag in flag_by_label.items() if _has_flag(flags, flag)]}


def _tables_failure(conn, connection: str, exc) -> dict:

    try:
        uri = conn.uri() or ""
    except Exception:  # nosec B110
        uri = ""
    names_a_file = uri and not uri.startswith(("http", "dbname", "service", "host"))
    if names_a_file and not os.path.exists(uri.split("|")[0]):
        return tool_error(f"The file behind connection {connection!r} is missing: {uri}", "EXECUTION_FAILED",
                          hint="connection_file_missing")
    locked = "authcfg=" in uri and not QgsApplication.authManager().masterPasswordIsSet()
    return tool_error(f"Could not list the tables of {connection!r}: {_redact_uri(str(exc))}"
                      + (". The connection's login is in QGIS's password vault, which is locked in this"
                         " session: it opens when the user enters QGIS's master password." if locked else ""),
                      "EXECUTION_FAILED", hint="connection_tables_unlisted")


def _list_connection_tables(args: dict) -> dict:
    provider, connection, schema = args["provider"], args["connection"], args.get("schema")
    conn, refusal = _saved_database(provider, connection,
                                    f"Connection {connection!r} is not a database connection, it has no tables")
    if refusal:
        return refusal
    schemas = []
    if _can(conn, "Schemas"):
        try:
            with no_login_prompt():
                schemas = list(conn.schemas())
        except Exception:  # nosec B110
            schemas = []
    head = {"provider": provider, "connection": connection}
    if schemas and schema is None:
        return {**head, "schemas": schemas, "message": "schema lists the tables of one of these schemas"}
    try:
        with no_login_prompt():
            found = conn.tables(schema or "")
    except Exception as e:
        return _tables_failure(conn, connection, e)
    flag_by_label = {label: enum_value((_DB, f"TableFlag.{member}"), (_DB, member)) for label, member in _TABLE_KINDS}
    rows = [_table_row(table, flag_by_label) for table in found]
    return {**head, "schema": schema, "schemas": schemas, "tables": rows, "count": len(rows)}


def _query_layer(conn, provider: str, sql: str, args: dict):

    if not _can(conn, "SqlLayers"):
        return None, tool_error(f"Provider {provider!r} cannot build layers from SQL queries", "INVALID_ARGS",
                                hint="connection_no_sql_layers")
    request = _DB.SqlVectorLayerOptions()
    request.sql = sql
    request.layerName = args.get("name") or "query"
    if args.get("geometry_column"):
        request.geometryColumn = args["geometry_column"]
    if args.get("primary_key"):
        request.primaryKeyColumns = [args["primary_key"]]
    return conn.createSqlVectorLayer(request), f"query {sql[:80]!r}"


def _add_layer_from_connection(args: dict) -> dict:
    provider, connection = args["provider"], args["connection"]
    table, sql = args.get("table"), args.get("sql")
    conn, refusal = _saved_database(provider, connection, f"Connection {connection!r} is not a database connection")
    if refusal:
        return refusal
    if sql:
        with no_login_prompt():
            layer, what = _query_layer(conn, provider, sql, args)
        if layer is None and isinstance(what, dict):
            return what
    elif table:
        with no_login_prompt():
            layer = QgsVectorLayer(conn.tableUri(args.get("schema") or "", table), args.get("name") or table,
                                   conn.providerKey())
        what = f"table {table!r}"
    else:
        return tool_error("Either table or sql must be provided", "INVALID_ARGS", hint="connection_table_or_sql")

    if layer is None or not layer.isValid():
        source = layer.dataProvider() if layer is not None else None
        detail = error_summary(source) if source is not None else ""
        return tool_error(f"Failed to load {what} from {connection!r}: {detail}", "EXECUTION_FAILED",
                          hint="connection_layer_load_failed")

    QgsProject.instance().addMapLayer(layer)
    return {
        "layer_id": layer.id(),
        "name": layer.name(),
        "provider": layer.providerType(),
        "geometry_type": QgsWkbTypes.displayString(layer.wkbType()),
        "feature_count": layer.featureCount(),
        "crs": crs_ref(layer.crs()),
    }


_CONNECTION_SQL_MAX_ROWS = 1000


def _execute_connection_sql(args: dict) -> dict:









    provider, connection, sql = args["provider"], args["connection"], str(args.get("sql") or "").strip()
    if not sql:
        return tool_error("sql is empty", "INVALID_ARGS")
    limit = max(1, min(int(args.get("limit") or 100), _CONNECTION_SQL_MAX_ROWS))
    conn, refusal = _saved_database(provider, connection, f"Connection {connection!r} is not a database connection")
    if refusal:
        return refusal
    execute_cap = enum_value((_DB, "Capability.ExecuteSql"), (_DB, "ExecuteSql"))
    if execute_cap is not None and not _has_flag(conn.capabilities(), execute_cap):
        return tool_error(f"Provider {provider!r} cannot run SQL on its connections", "INVALID_ARGS",
                          hint="connection_no_execute_sql")
    from .code_runtime import current

    if not current().card_allowed:
        return _read_only(conn, provider, connection, sql, limit)

    columns: list[str] = []
    try:
        with no_login_prompt():
            if hasattr(conn, "execSql"):
                result = conn.execSql(sql)
                columns = [str(c) for c in result.columns()]
                rows, truncated = _first_rows(result, limit)
            else:
                every = conn.executeSql(sql) or []
                rows, truncated = every[:limit], len(every) > limit
    except Exception as e:
        locked = "authcfg=" in str(conn.uri()) and not QgsApplication.authManager().masterPasswordIsSet()
        return tool_error(f"The database refused the SQL: {_redact_uri(str(e))}"
                          + (". The connection's login is in QGIS's password vault, which is locked in this"
                             " session: it opens when the user enters QGIS's master password." if locked else ""),
                          "EXECUTION_FAILED", hint="connection_sql_refused")

    refreshed = _refresh_layers_of(conn)
    response = {
        "provider": provider,
        "connection": connection,
        "columns": columns,
        "rows": [[_sql_cell(v) for v in row] for row in rows],
        "count": len(rows),
        "truncated": truncated,
    }
    if truncated:
        response["message"] = (f"Only the first {limit} rows are shown; add a WHERE, an aggregate or a "
                               f"LIMIT, or raise limit up to {_CONNECTION_SQL_MAX_ROWS}.")
    if refreshed:
        response["refreshed_layers"] = refreshed
    return response


def _read_only(conn, provider: str, connection: str, sql: str, limit: int) -> dict:


    if conn.providerKey() != "postgres" or not hasattr(conn, "execSql"):
        return _sql_needs_card(f"a {conn.providerKey()} connection cannot prove that SQL only reads")
    text, nonce = pg_read.message(sql, limit + 1)
    try:
        with no_login_prompt():
            result = conn.execSql(text)
            columns = [str(c) for c in result.columns()]
            rows, truncated = _first_rows(result, limit)
    except Exception as e:
        kind, code, detail = pg_read.verdict(str(e), nonce)
        detail = _redact_uri(detail)
        if kind == pg_read.ERROR:
            slow = code == "57014"
            return tool_error(
                (f"The query ran past {pg_read.READ_TIMEOUT_MS // 1000} s and was stopped; nothing changed."
                 if slow else f"The database refused the SQL: {detail}"),
                "EXECUTION_FAILED", hint="connection_sql_timeout" if slow else "connection_sql_refused",
                sqlstate=code)
        if kind == pg_read.WRITE and code == "calls":
            reason = f"calls {detail}, which the database does not declare free of side effects"
        elif kind == pg_read.WRITE:
            reason = f"is not a plain read for the database ({code}: {detail})"
        else:
            reason = "could not be run as a proven read"
        return _sql_needs_card(reason)
    response = {"provider": provider, "connection": connection, "columns": columns,
                "rows": [[_sql_cell(v) for v in row] for row in rows], "count": len(rows),
                "truncated": truncated, "read_only": True}
    if truncated:
        response["message"] = (f"Only the first {limit} rows are shown; add a WHERE, an aggregate or a "
                               f"LIMIT, or raise limit up to {_CONNECTION_SQL_MAX_ROWS}.")
    return response


def _sql_needs_card(reason: str) -> dict:
    return tool_error(f"The SQL {reason}, so it needs the user's permission. Nothing ran.",
                      "NEEDS_PERMISSION", hint="sql_needs_permission", executed=False,
                      needs_permission={"reason": reason, "server": True})


def _first_rows(result, limit: int):

    rows: list = []
    while result.hasNextRow():
        row = result.nextRow()
        if len(rows) == limit:
            return rows, True
        rows.append(row)
    return rows, False


_SQL_CELL_MAX_CHARS = 1000


def _sql_cell(value):
    if isinstance(value, (bytes, bytearray)) or type(value).__name__ == "QByteArray":
        return f"<{len(value)} bytes>"
    value = _jsonable_value(value)


    if isinstance(value, str) and len(value) > _SQL_CELL_MAX_CHARS:
        return f"{value[:_SQL_CELL_MAX_CHARS]}... ({len(value)} characters; select ST_AsText or a measure instead)"
    return value


def _refresh_layers_of(conn) -> list[str]:

    try:
        uri = conn.uri() or ""
    except Exception:  # nosec B110
        return []
    target = QgsDataSourceUri(uri)


    key = (target.database(), target.host(), target.service())
    path = os.path.normcase(os.path.abspath(uri.split("|")[0])) if not any(key) else ""
    names = []
    for layer in QgsProject.instance().mapLayers().values():
        if layer.providerType() != conn.providerKey():
            continue
        if any(key):
            source = QgsDataSourceUri(layer.source())
            if (source.database(), source.host(), source.service()) != key:
                continue
        elif not path or os.path.normcase(os.path.abspath(layer.source().split("|")[0])) != path:
            continue

        with tables_closed(layer):
            layer.reload()
        layer.triggerRepaint()
        names.append(layer.name())
    return names


def _get_bookmarks(args: dict) -> dict:
    scope = args.get("scope") or "all"
    bookmarks = []
    for label, manager in _bookmark_managers(scope):
        bookmarks.extend(_bookmark_summary(b, label) for b in manager.bookmarks())
    return {"bookmarks": bookmarks, "count": len(bookmarks)}


def _themes():
    return QgsProject.instance().mapThemeCollection()


def _visible_count(name: str) -> int:
    return len(_themes().mapThemeVisibleLayerIds(name))


def _layer_panel():

    return QgsProject.instance().layerTreeRoot(), iface.layerTreeView().layerTreeModel()


def _get_map_themes(args: dict) -> dict:
    project = QgsProject.instance()

    def described(name):
        ids = _themes().mapThemeVisibleLayerIds(name)
        shown = []
        for layer_id in ids:
            layer = project.mapLayer(layer_id)
            shown.append(layer.name() if layer else layer_id)
        return {"name": name, "visible_layer_count": len(ids), "visible_layers": shown, "visible_layer_ids": ids}

    themes = [described(name) for name in _themes().mapThemes()]
    return {"themes": themes, "count": len(themes)}


def _add_map_theme(args: dict) -> dict:
    name = args["name"]
    snapshot = QgsMapThemeCollection.createThemeFromCurrentState(*_layer_panel())
    replacing = _themes().hasMapTheme(name)
    (_themes().update if replacing else _themes().insert)(name, snapshot)
    return {"name": name, "action": "updated" if replacing else "created", "visible_layer_count": _visible_count(name),
            "object": {"kind": "theme", "name": name}}


def _apply_map_theme(args: dict) -> dict:
    name = args["name"]
    if not _themes().hasMapTheme(name):
        return _theme_not_found(name)
    _themes().applyTheme(name, *_layer_panel())
    iface.mapCanvas().refresh()
    return {"applied": name, "visible_layer_count": _visible_count(name), "object": {"kind": "theme", "name": name}}


def _set_project_variable(args: dict) -> dict:
    key, value = args["key"], args["value"]
    if not str(key).strip():
        return tool_error("key must not be empty", "INVALID_ARGS", hint="project_variable_key")
    project = QgsProject.instance()
    previous = project.customVariables().get(key)
    QgsExpressionContextUtils.setProjectVariable(project, key, value)
    return {"key": key, "value": _jsonable_value(value), "previous": _jsonable_value(previous),
            "expression": f"@{key}"}


