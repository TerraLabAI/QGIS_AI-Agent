# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later































from __future__ import annotations

import secrets

READ_TIMEOUT_MS = 15_000


_PLAIN_ERROR_CLASSES = ("22", "3F", "40", "53", "54", "57", "P0", "XX")
_NOT_PLAIN = ("42P11",)

WRITE, ERROR, UNKNOWN = "write", "error", "unknown"

_DEPENDENCIES = """
WITH RECURSIVE rel(oid) AS (
    SELECT %1$L::regclass::oid
  UNION
    SELECT x.oid FROM rel CROSS JOIN LATERAL (
        SELECT m[1]::oid AS oid
          FROM pg_catalog.pg_rewrite w JOIN pg_catalog.pg_class v ON v.oid = w.ev_class AND v.relkind = 'v',
               pg_catalog.regexp_matches(w.ev_action::text, ':relid ([0-9]{1,10})', 'g') m
         WHERE w.ev_class = rel.oid
        UNION ALL
        SELECT inhrelid FROM pg_catalog.pg_inherits WHERE inhparent = rel.oid
        UNION ALL
        SELECT m[1]::oid FROM pg_catalog.pg_policy p,
               pg_catalog.regexp_matches(coalesce(p.polqual::text, ''), ':relid ([0-9]{1,10})', 'g') m
         WHERE p.polrelid = rel.oid
    ) x
), tree(node) AS (
    SELECT w.ev_action::text
      FROM rel JOIN pg_catalog.pg_class v ON v.oid = rel.oid AND v.relkind = 'v' \
JOIN pg_catalog.pg_rewrite w ON w.ev_class = rel.oid
    UNION ALL
    SELECT p.polqual::text FROM rel JOIN pg_catalog.pg_policy p ON p.polrelid = rel.oid WHERE p.polqual IS NOT NULL
), num(n) AS (
    SELECT m[1]::bigint FROM tree, \
pg_catalog.regexp_matches(node, ':(?:funcid|opno|opfuncid|hashfuncid|negfuncid|eqop|sortop'
           '|aggfnoid|winfnoid|tsmhandler|startInRangeFunc|endInRangeFunc) ([0-9]{1,10})(?![0-9])', 'g') m
    UNION
    SELECT o::bigint FROM tree, pg_catalog.regexp_matches(node, ':opnos [(]o((?: [0-9]{1,10})+)[)]', 'g') l,
           pg_catalog.regexp_split_to_table(pg_catalog.btrim(l[1]), ' ') o
), fn(oid) AS (
    SELECT p.oid FROM num JOIN pg_catalog.pg_proc p ON p.oid = num.n::oid WHERE num.n < 4294967296
    UNION
    SELECT o.oprcode::oid FROM num JOIN pg_catalog.pg_operator o ON o.oid = num.n::oid WHERE num.n < 4294967296
), allfn(oid) AS (
    SELECT oid FROM fn
    UNION
    SELECT pg_catalog.unnest(ARRAY[a.aggtransfn::oid, a.aggfinalfn::oid, a.aggcombinefn::oid, a.aggserialfn::oid,
                        a.aggdeserialfn::oid, a.aggmtransfn::oid, a.aggminvtransfn::oid, a.aggmfinalfn::oid])
      FROM fn JOIN pg_catalog.pg_aggregate a ON a.aggfnoid = fn.oid
)
SELECT pg_catalog.string_agg(x, ', ' ORDER BY x) FROM (
    SELECT p.oid::regprocedure::text AS x FROM allfn JOIN pg_catalog.pg_proc p ON p.oid = allfn.oid
     WHERE p.provolatile = 'v'
    UNION
    SELECT 'foreign table ' || c.oid::regclass::text FROM rel JOIN pg_catalog.pg_class c ON c.oid = rel.oid
     WHERE c.relkind = 'f'
) s
"""



_MESSAGE = """SET LOCAL statement_timeout = {timeout};
DO $tlread$
DECLARE
  q text := pg_catalog.convert_from(pg_catalog.decode('{hex}', 'hex'), 'UTF8');
  c refcursor := 'tlread_{nonce}';
  step text := 'open';
  st text := '';
  msg text := '';
  calls text;
  mark text := 'tlread' || '-{nonce}';
BEGIN
  BEGIN
    PERFORM pg_catalog.set_config('transaction_read_only', 'on', true);
    OPEN c FOR EXECUTE q;
    CLOSE c;
    RAISE EXCEPTION USING ERRCODE = 'TLR01';
  EXCEPTION
    WHEN SQLSTATE 'TLR01' THEN NULL;
    WHEN OTHERS THEN GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, msg = MESSAGE_TEXT;
  END;
  IF st = '' THEN
    step := 'calls';
    BEGIN
      EXECUTE 'CREATE TEMP VIEW tlread_{nonce} AS SELECT 1 FROM ('
        || pg_catalog.rtrim(q, ' ;' || pg_catalog.chr(9) || pg_catalog.chr(10) || pg_catalog.chr(13)) || ') tlread_q';
      EXECUTE pg_catalog.format($dep${deps}$dep$, 'pg_temp.tlread_{nonce}') INTO calls;
      RAISE EXCEPTION USING ERRCODE = 'TLR02';
    EXCEPTION
      WHEN SQLSTATE 'TLR02' THEN NULL;
      WHEN OTHERS THEN GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, msg = MESSAGE_TEXT;
    END;
    IF calls IS NOT NULL THEN
      RAISE EXCEPTION '% write:calls:%', mark, calls;
    END IF;
  END IF;
  IF st = '' THEN
    step := 'read';
    PERFORM pg_catalog.set_config('transaction_read_only', 'on', true);
    IF pg_catalog.current_setting('transaction_read_only') <> 'on' THEN
      RAISE EXCEPTION '% write:not-read-only:', mark;
    END IF;
    BEGIN
      OPEN c SCROLL FOR EXECUTE q;
      MOVE FORWARD {limit} IN c;
      MOVE ABSOLUTE 0 IN c;
    EXCEPTION
      WHEN query_canceled THEN st := '57014'; msg := 'timed out';
      WHEN OTHERS THEN GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, msg = MESSAGE_TEXT;
    END;
  END IF;
  IF st <> '' THEN
    RAISE EXCEPTION '% %:%:%', mark, step, st, msg;
  END IF;
END
$tlread$;
FETCH FORWARD {limit} FROM tlread_{nonce};"""


def message(sql: str, limit: int, timeout_ms: int = READ_TIMEOUT_MS) -> tuple[str, str]:

    nonce = secrets.token_hex(8)
    text = _MESSAGE.format(timeout=int(timeout_ms), hex=sql.encode("utf-8").hex(), nonce=nonce,
                           limit=int(limit), deps=_DEPENDENCIES)
    return text, nonce


def verdict(error_text: str, nonce: str) -> tuple[str, str, str]:







    marker = f"tlread-{nonce} "


    at = error_text.find(marker)
    if at < 0:

        if "canceling statement due to statement timeout" in error_text:
            return ERROR, "57014", "canceling statement due to statement timeout"
        return UNKNOWN, "", error_text
    step, _, rest = error_text[at + len(marker):].partition(":")
    code, _, text = rest.partition(":")
    text = text.split("\n")[0].strip()
    if step == WRITE:
        return WRITE, code, text
    if step == "calls" or code in _NOT_PLAIN:
        return WRITE, code, text
    if code.startswith(_PLAIN_ERROR_CLASSES) or (code.startswith("42") and code not in _NOT_PLAIN):
        return ERROR, code, text
    return WRITE, code, text



_SQL_FILTER_PROVIDERS = ("mssql", "oracle", "hana", "db2", "postgresraster")


_FILTER_TIMEOUT_MS = 2_000


def filter_needs_card(provider: str, source: str, subset: str) -> str:







    provider = str(provider or "")
    if not str(subset or "").strip():
        return ""
    if provider == "ogr":
        from ..core.snapshot_paths import names_connection


        return ("sends a filter as SQL to the database it opens, which cannot prove it only reads"
                if names_connection(source) else "")
    if provider not in ("postgres",) + _SQL_FILTER_PROVIDERS:
        return ""
    if provider != "postgres":
        return f"sends a filter as SQL to its {provider} database, which cannot prove it only reads"
    from qgis.core import QgsDataSourceUri, QgsProviderRegistry

    uri = QgsDataSourceUri(str(source or ""))

    table = f"{uri.table()} AS tl_filter" if uri.table().startswith("(") else uri.quotedTablename()

    sql = f"SELECT 1 FROM {table} WHERE {subset}"  # nosec B608
    text, nonce = message(sql, 0, _FILTER_TIMEOUT_MS)
    from ..core.quiet_credentials import no_login_prompt

    try:
        with no_login_prompt():
            conn = QgsProviderRegistry.instance().providerMetadata("postgres").createConnection(str(source or ""), {})
            conn.execSql(text)
        return ""
    except Exception as exc:  # noqa: BLE001
        said = str(exc)
        kind, code, _ = verdict(said, nonce)





        proven = f"tlread-{nonce} read:" in said
        fails_alone = (f"tlread-{nonce} open:" in said and ";" not in sql and code.startswith(("22", "42")))
        if kind == ERROR and code != "42601" and (proven or fails_alone):
            return ""

        return "sends a filter its database does not prove only reads"
