"""SQLite locally; PostgreSQL (Neon) when DATABASE_URL / DATABASE_URL_UNPOOLED is set.

The rest of the app speaks sqlite3: ``?`` placeholders, ``sqlite3.Row``,
``INSERT OR REPLACE``, ``PRAGMA table_info``, and ``lastrowid``. This module
keeps that surface and translates it for Postgres. Per-project tables live in
``ors_p_<id>`` schemas. Every Postgres statement runs in its own transaction
with ``SET LOCAL search_path`` so Neon transaction pooling cannot leak schema
state across clients.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from typing import Any, Iterable

import runtime

_INIT_LOCK = threading.Lock()
_PG_READY = False

GLOBAL_SERIAL = {
    "users",
    "projects",
    "audit_log",
    "mail_outbox",
    "backup_log",
    "ops_log",
    "library_rows",
}
PROJECT_SERIAL = {"audit_log", "work_order_ops"}

TABLE_PK = {
    "users": ["id"],
    "sessions": ["token"],
    "projects": ["id"],
    "project_members": ["project_id", "user_id"],
    "picklists": ["list_name", "value"],
    "audit_log": ["id"],
    "mail_outbox": ["id"],
    "backup_log": ["id"],
    "ops_log": ["id"],
    "library_rows": ["id"],
    "meta": ["k"],
    "assets": ["asset_id"],
    "fmeca": ["line"],
    "tasks": ["task_id"],
    "actions": ["action_id"],
    "inspection_lines": ["no"],
    "readiness": ["element_id"],
    "punches": ["punch_id"],
    "spares": ["material_id"],
    "documents": ["doc_id"],
    "training": ["record_id"],
    "work_orders": ["order_no"],
    "work_order_ops": ["id"],
    "ors_init_lock": ["id"],
}

TABLE_COLUMNS = {
    "users": ["id", "name", "email", "password_hash", "role", "created_at"],
    "sessions": ["token", "user_id", "expires"],
    "projects": ["id", "code", "name", "site", "description", "owner", "status", "seed", "created_at", "created_by"],
    "project_members": ["project_id", "user_id", "granted_at", "granted_by"],
    "picklists": ["list_name", "value"],
    "audit_log": ["id", "user_id", "user_name", "entity", "record_id", "action", "detail", "at", "ip"],
    "mail_outbox": ["id", "kind", "subject", "body", "to_email", "status", "error", "created_at", "sent_at"],
    "backup_log": ["id", "filename", "size_bytes", "status", "triggered_by", "at", "note"],
    "ops_log": ["id", "kind", "status", "detail", "at"],
    "library_rows": ["id", "kind", "row_id", "payload"],
    "meta": ["k", "v"],
    "assets": [
        "asset_id", "level", "func_loc", "description", "parent_id", "equip_class",
        "oem_model", "nameplate", "status", "criticality", "commission_date",
    ],
    "fmeca": [
        "line", "func_loc", "function", "func_failure", "failure_mode", "mechanism", "cause",
        "effect_local", "effect_plant", "consequence_cat", "controls", "detection_method",
        "severity", "occurrence", "detection", "rpn", "crit_class", "rec_task", "task_type",
        "interval", "owner", "status", "equipment", "failure_effect", "cons_h", "cons_s",
        "cons_e", "cons_o", "h1", "s1", "o1", "n1", "h2", "s2", "o2", "n2", "h3", "s3",
        "o3", "n3", "c1", "h4", "h5", "h6", "equip_condition", "fm_ref",
    ],
    "tasks": [
        "task_id", "line_id", "asset_id", "description", "task_type", "freq_val", "freq_unit",
        "pf_interval", "trade", "persons", "manhours", "hours_yr", "shutdown", "permit",
        "spares", "doc_ref", "cmms_ref", "status",
    ],
    "actions": [
        "action_id", "source_type", "source_ref", "func_loc", "description", "category",
        "priority", "owner", "raised_date", "due_date", "status", "pct_complete", "evidence",
        "closed_date",
    ],
    "inspection_lines": [
        "no", "task_id", "func_loc", "checkpoint", "method", "criteria", "unit", "min_val",
        "max_val", "reading", "result", "photo_req", "comment", "action_raised",
    ],
    "readiness": [
        "element_id", "category", "description", "evidence", "gate", "accountable", "weight",
        "pct_complete", "action_ref",
    ],
    "punches": [
        "punch_id", "system", "discipline", "class", "description", "raised_by", "owner",
        "due_date", "status",
    ],
    "spares": [
        "material_id", "description", "asset_id", "criticality", "min_qty", "stock_qty",
        "insurance", "lead_days", "bin_loc",
    ],
    "documents": [
        "doc_id", "title", "type", "asset_id", "discipline", "status", "owner", "received",
        "file_name", "file_mime", "stored_name",
    ],
    "training": ["record_id", "person", "position", "competency", "required", "status", "assessor", "date_done"],
    "work_orders": [
        "order_no", "hours", "priority", "generic_desc", "abc_indicator", "func_loc",
        "equipment_no", "loc_description", "system_status", "planner", "work_center",
        "activity_type", "notification", "tech_object_desc", "maint_plan", "maint_item",
        "group_code", "group_counter", "plant", "created_on", "created_by", "order_type",
        "basic_start", "failure_code", "sort_field", "description", "fmeca_line", "fm_ref",
        "failure_mode", "equip_class", "asset_id", "review_status",
    ],
    "work_order_ops": [
        "id", "order_no", "op_no", "description", "hours", "activity_type", "fmeca_line",
        "failure_code", "failure_mode", "fm_ref", "rec_task", "interval", "equip_condition",
    ],
}

RESERVED_IDENT = re.compile(r'(?<!")\b(interval)\b(?!")', re.IGNORECASE)
INSERT_RE = re.compile(
    r"^\s*INSERT\s+(OR\s+(?P<mode>REPLACE|IGNORE)\s+)?INTO\s+(?P<table>[A-Za-z_][A-Za-z0-9_]*)\s*"
    r"(?:\((?P<cols>[^)]*)\))?\s*VALUES\s*\((?P<vals>.*)\)\s*$",
    re.IGNORECASE | re.DOTALL,
)
PRAGMA_TABLE_RE = re.compile(r"^\s*PRAGMA\s+table_info\((\w+)\)\s*$", re.IGNORECASE)
SQLITE_MASTER_RE = re.compile(
    r"SELECT\s+name\s+FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'table'",
    re.IGNORECASE,
)


class Row(dict):
    """sqlite3.Row stand-in: index, key, dict(), and keys()."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)

    def keys(self):
        return super().keys()


class Cursor:
    def __init__(self, rows: list | None = None, lastrowid: int | None = None, rowcount: int = -1):
        self._rows = list(rows or [])
        self.lastrowid = lastrowid
        self.rowcount = rowcount
        self._i = 0

    def fetchone(self):
        if self._i >= len(self._rows):
            return None
        row = self._rows[self._i]
        self._i += 1
        return row

    def fetchall(self):
        rest = self._rows[self._i :]
        self._i = len(self._rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


def using_postgres() -> bool:
    return runtime.using_postgres()


def project_schema(pid: int) -> str:
    return f"ors_p_{int(pid)}"


def _quote_ident(sql: str) -> str:
    parts = re.split(r"('(?:''|[^'])*')", sql)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(part)
        else:
            out.append(RESERVED_IDENT.sub(lambda m: f'"{m.group(1).lower()}"', part))
    return "".join(out)


def _qmark_to_percent(sql: str) -> str:
    parts = re.split(r"('(?:''|[^'])*')", sql)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(part.replace("%", "%%"))
        else:
            out.append(part.replace("%", "%%").replace("?", "%s"))
    return "".join(out)


def sqlite_ddl_to_pg(script: str) -> list[str]:
    statements = []
    for raw in script.split(";"):
        stmt = raw.strip()
        if not stmt:
            continue
        stmt = re.sub(r"INTEGER PRIMARY KEY AUTOINCREMENT", "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", stmt, flags=re.I)
        stmt = re.sub(r"\bREAL\b", "DOUBLE PRECISION", stmt)
        statements.append(_quote_ident(stmt))
    return statements


def _parse_insert(sql: str):
    return INSERT_RE.match(sql.strip().rstrip(";"))


def translate_sql(sql: str, serial_tables: set[str]) -> tuple[str, str | None, bool]:
    """Return (pg_sql, returning_col, wants_rowid)."""
    stripped = sql.strip().rstrip(";")
    if stripped.upper().startswith("PRAGMA "):
        return stripped, None, False
    if SQLITE_MASTER_RE.search(stripped):
        return (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'",
            None,
            False,
        )
    insert = _parse_insert(stripped)
    returning = None
    wants_rowid = False
    if insert:
        table = insert.group("table")
        mode = (insert.group("mode") or "").upper()
        cols = insert.group("cols")
        vals = insert.group("vals")
        col_list = [c.strip().strip('"') for c in cols.split(",")] if cols else TABLE_COLUMNS.get(table, [])
        pk = TABLE_PK.get(table) or []
        quoted_cols = ", ".join(_quote_ident(c) for c in col_list) if col_list else ""
        target = f"INSERT INTO {table}"
        if quoted_cols:
            target += f" ({quoted_cols})"
        target += f" VALUES ({vals})"
        if mode == "IGNORE":
            target += " ON CONFLICT DO NOTHING"
        elif mode == "REPLACE" and pk:
            conflict = ", ".join(_quote_ident(c) for c in pk)
            updates = [c for c in col_list if c not in pk]
            if updates:
                set_sql = ", ".join(f"{_quote_ident(c)}=EXCLUDED.{_quote_ident(c)}" for c in updates)
                target += f" ON CONFLICT ({conflict}) DO UPDATE SET {set_sql}"
            else:
                target += f" ON CONFLICT ({conflict}) DO NOTHING"
        if table in serial_tables:
            returning = "id"
            wants_rowid = True
            target += " RETURNING id"
        return _qmark_to_percent(_quote_ident(target) if "INSERT INTO" not in target else target), returning, wants_rowid

    return _qmark_to_percent(_quote_ident(stripped)), None, False


class PgConnection:
    def __init__(self, raw, search_path: str, serial_tables: set[str]):
        self._raw = raw
        self.search_path = search_path
        self.serial_tables = serial_tables
        self.lastrowid = None
        self.row_factory = Row

    def _rows_from(self, cur) -> list:
        if cur.description is None:
            return []
        names = [d.name for d in cur.description]
        out = []
        for rec in cur.fetchall():
            if isinstance(rec, dict):
                out.append(Row(rec))
            else:
                out.append(Row({names[i]: rec[i] for i in range(len(names))}))
        return out

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> Cursor:
        params = list(params or [])
        pragma = PRAGMA_TABLE_RE.match(sql.strip())
        if pragma:
            return self._pragma_table_info(pragma.group(1))
        if sql.strip().upper().startswith("PRAGMA "):
            return Cursor()

        if "last_insert_rowid()" in sql.lower():
            sql = re.sub(r"last_insert_rowid\(\)", "?", sql, flags=re.I)
            params = [self.lastrowid] + params
        pg_sql, _returning, wants_rowid = translate_sql(sql, self.serial_tables)

        try:
            from psycopg.errors import IntegrityError as PgIntegrityError
            from psycopg.errors import UniqueViolation
        except Exception:  # pragma: no cover
            PgIntegrityError = Exception
            UniqueViolation = Exception

        try:
            with self._raw.transaction():
                self._raw.execute(f"SET LOCAL search_path TO {self.search_path}")
                cur = self._raw.execute(pg_sql, params)
                rows = self._rows_from(cur)
                lastrowid = None
                if wants_rowid and rows:
                    lastrowid = rows[0]["id"]
                    self.lastrowid = lastrowid
                return Cursor(rows, lastrowid=lastrowid, rowcount=cur.rowcount)
        except (UniqueViolation, PgIntegrityError) as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> Cursor:
        last = Cursor()
        for params in seq_of_params:
            last = self.execute(sql, params)
        return last

    def executescript(self, script: str) -> Cursor:
        last = Cursor()
        for stmt in sqlite_ddl_to_pg(script):
            last_exc = None
            for _ in range(6):
                try:
                    last = self.execute(stmt)
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    if "already exists" not in str(exc).lower() and "duplicate key" not in str(exc).lower():
                        raise
                    time.sleep(0.05)
            if last_exc:
                raise last_exc
        return last

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        try:
            self._raw.close()
        except Exception:
            pass

    def _pragma_table_info(self, table: str) -> Cursor:
        sql = """
            SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type,
                   CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull,
                   column_default AS dflt_value,
                   CASE WHEN EXISTS (
                     SELECT 1 FROM information_schema.key_column_usage k
                     JOIN information_schema.table_constraints t
                       ON t.constraint_name = k.constraint_name
                      AND t.table_schema = k.table_schema
                     WHERE t.constraint_type = 'PRIMARY KEY'
                       AND k.table_schema = c.table_schema
                       AND k.table_name = c.table_name
                       AND k.column_name = c.column_name
                   ) THEN 1 ELSE 0 END AS pk
            FROM information_schema.columns c
            WHERE table_schema = current_schema() AND table_name = %s
            ORDER BY ordinal_position
        """
        with self._raw.transaction():
            self._raw.execute(f"SET LOCAL search_path TO {self.search_path}")
            cur = self._raw.execute(sql, (table,))
            rows = []
            for rec in cur.fetchall():
                if isinstance(rec, dict):
                    rows.append((rec["cid"], rec["name"], rec["type"], rec["notnull"], rec["dflt_value"], rec["pk"]))
                else:
                    rows.append(tuple(rec))
            return Cursor(rows)


def _pg_connect():
    import psycopg
    from psycopg.rows import dict_row

    url = runtime.database_url()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    conn = psycopg.connect(url, row_factory=dict_row, autocommit=True)
    return conn


def connect_sqlite(path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def connect_global():
    if not runtime.using_postgres():
        runtime.ensure_writable_dirs()
        return connect_sqlite(runtime.sqlite_path())
    raw = _pg_connect()
    return PgConnection(raw, "public", GLOBAL_SERIAL)


def connect_project(pid: int):
    if not runtime.using_postgres():
        path = runtime.projects_root() / str(int(pid)) / "ors.sqlite"
        return connect_sqlite(path)
    schema = project_schema(pid)
    raw = _pg_connect()
    with raw.transaction():
        raw.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    return PgConnection(raw, f"{schema}, public", PROJECT_SERIAL)


def drop_project_schema(pid: int) -> None:
    if not runtime.using_postgres():
        return
    raw = _pg_connect()
    try:
        raw.execute(f"DROP SCHEMA IF EXISTS {project_schema(pid)} CASCADE")
    finally:
        raw.close()


def _ensure_lock_table(raw) -> None:
    last_exc = None
    for _ in range(8):
        try:
            raw.execute(
                """
                CREATE TABLE IF NOT EXISTS ors_init_lock (
                  id INTEGER PRIMARY KEY,
                  holder TEXT,
                  locked_until TIMESTAMPTZ
                )
                """
            )
            raw.execute(
                "INSERT INTO ors_init_lock(id, holder, locked_until) VALUES (1, NULL, NULL) ON CONFLICT (id) DO NOTHING"
            )
            return
        except Exception as exc:
            last_exc = exc
            time.sleep(0.05)
    if last_exc:
        raise last_exc


def acquire_init_lock(holder: str, timeout_s: float = 30.0) -> bool:
    """Durable lock so concurrent Vercel cold starts do not seed twice."""
    if not runtime.using_postgres():
        return True
    raw = _pg_connect()
    try:
        _ensure_lock_table(raw)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            with raw.transaction():
                cur = raw.execute(
                    """
                    UPDATE ors_init_lock
                       SET holder = %s,
                           locked_until = NOW() + INTERVAL '120 seconds'
                     WHERE id = 1
                       AND (holder IS NULL OR locked_until IS NULL OR locked_until < NOW() OR holder = %s)
                    RETURNING holder
                    """,
                    (holder, holder),
                )
                row = cur.fetchone()
                if row:
                    return True
            time.sleep(0.1)
        return False
    finally:
        raw.close()


def release_init_lock(holder: str) -> None:
    if not runtime.using_postgres():
        return
    raw = _pg_connect()
    try:
        raw.execute(
            "UPDATE ors_init_lock SET holder = NULL, locked_until = NULL WHERE id = 1 AND holder = %s",
            (holder,),
        )
    finally:
        raw.close()


def dump_tables(con, tables: list[str]) -> dict:
    payload = {}
    existing = {r[0] if not isinstance(r, dict) else r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for name in tables:
        if name not in existing:
            payload[name] = []
            continue
        payload[name] = [dict(r) for r in con.execute(f"SELECT * FROM {name}").fetchall()]
    return payload


def restore_tables(con, payload: dict, tables: list[str]) -> None:
    for name in tables:
        rows = payload.get(name) or []
        con.execute(f"DELETE FROM {name}")
        if not rows:
            continue
        cols = list(rows[0].keys())
        placeholders = ", ".join("?" * len(cols))
        col_sql = ", ".join(cols)
        for row in rows:
            con.execute(
                f"INSERT INTO {name} ({col_sql}) VALUES ({placeholders})",
                [row.get(c) for c in cols],
            )
    con.commit()


def mark_pg_ready() -> None:
    global _PG_READY
    _PG_READY = True


def pg_ready() -> bool:
    return _PG_READY
