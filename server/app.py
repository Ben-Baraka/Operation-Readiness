"""Operational Readiness API — SQLite, sessions, Excel data model."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, request, Response, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename

import db as db_layer
import ops
import projects as proj
import runtime
import storage

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = runtime.sqlite_path()
MATRIX_PATH = ROOT / "src" / "data" / "matrix.json"
FILES_DIR = runtime.files_root()
DIST = ROOT / "dist"
TODAY = date(2026, 8, 25)

ADMIN_USER = os.environ.get("ORS_ADMIN_USER", "Admin")
ADMIN_PASSWORD = os.environ.get("ORS_ADMIN_PASSWORD", "Apex-Admin-2026")
ADMIN_EMAIL = "admin"

app = Flask(__name__)
app.secret_key = os.environ.get("ORS_SECRET", "apex-ors-local-dev")
_cors_origins = ["http://localhost:5174", "http://127.0.0.1:5174"]
_cors_origins.extend(x.strip() for x in os.environ.get("ORS_ORIGIN", "").split(",") if x.strip())
if os.environ.get("VERCEL_URL"):
    _cors_origins.append("https://" + os.environ["VERCEL_URL"].strip())
CORS(app, supports_credentials=True, origins=_cors_origins)

ROLES = [
    "Operator / Artisan",
    "Area Supervisor",
    "Maintenance Eng.",
    "Reliability Eng.",
    "Process Eng.",
    "Commissioning Mgr",
    "Project Eng. Manager",
    "HSE",
    "Warehouse / Planner",
    "Document Controller",
    "Executive (read-only)",
    "System Admin",
]


def gdb():
    """Global database: users, library, integration, project registry."""
    if "gdb" not in g:
        g.gdb = db_layer.connect_global()
    return g.gdb


def db() -> sqlite3.Connection:
    """Project DB when a project is bound; otherwise the global DB.

    Operational routes bind `g.pdb` in before_request. Never fall through to
    the global file for those paths — leftover plant tables must not leak.
    """
    pdb = g.get("pdb")
    if pdb is not None:
        return pdb
    path = getattr(request, "path", "") or ""
    if path and proj.needs_project(path):
        raise RuntimeError("project database is not bound")
    return gdb()


@app.teardown_appcontext
def close_db(_exc):
    for key in ("pdb", "gdb"):
        con = g.pop(key, None)
        if con is not None:
            con.close()


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def insert_named(con: sqlite3.Connection, table: str, data: dict, replace: bool = False) -> None:
    cols = [c for c in table_columns(con, table) if c in data]
    names = ", ".join(cols)
    ph = ", ".join("?" * len(cols))
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    con.execute(f"{verb} INTO {table} ({names}) VALUES ({ph})", [data[c] for c in cols])


def update_named(con: sqlite3.Connection, table: str, data: dict, key: str, value) -> None:
    cols = [c for c in table_columns(con, table) if c in data and c != key]
    sets = ", ".join(f"{c}=?" for c in cols)
    con.execute(f"UPDATE {table} SET {sets} WHERE {key}=?", [data[c] for c in cols] + [value])


def hseo_from_cat(cat: str) -> dict:
    c = (cat or "").lower()
    return {
        "cons_h": "Y" if "hidden" in c else "N",
        "cons_s": "Y" if "safety" in c or "health" in c else "N",
        "cons_e": "Y" if "env" in c else "N",
        "cons_o": "Y" if "prod" in c or "cost" in c or "oper" in c else "N",
    }


def parse_day(raw) -> date | None:
    s = str(raw or "").strip()
    if not s:
        return None
    s = s[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def hash_pw(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return f"{salt}${digest}"


def check_pw(password: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    return hash_pw(password, salt) == stored


def gen_password(n: int = 10) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(n))


def ensure_admin(con: sqlite3.Connection | None = None):
    con = con or db()
    rec = con.execute(
        "SELECT id FROM users WHERE lower(email)=? OR lower(name)=?",
        (ADMIN_EMAIL, ADMIN_USER.lower()),
    ).fetchone()
    if rec:
        return
    con.execute(
        "INSERT INTO users(name,email,password_hash,role,created_at) VALUES (?,?,?,?,?)",
        (ADMIN_USER, ADMIN_EMAIL, hash_pw(ADMIN_PASSWORD), "System Admin", datetime.utcnow().isoformat(timespec="seconds")),
    )


def class_from_rpn(s: int, o: int, rpn: int) -> str:
    if rpn >= 60 or (s == 5 and o >= 3):
        return "A - Critical"
    if rpn >= 30:
        return "B - Significant"
    if rpn >= 12:
        return "C - Moderate"
    return "D - Low"


def rag(pct: float) -> str:
    if pct >= 0.9:
        return "Green"
    if pct >= 0.7:
        return "Amber"
    return "Red"


def ageing(due: str | None, status: str | None) -> tuple[int, str]:
    if status in ("Closed", "Cancelled") or not due:
        return 0, "Closed" if status == "Closed" else "—"
    try:
        d = date.fromisoformat(due[:10])
    except ValueError:
        return 0, "—"
    delta = (d - TODAY).days
    if delta < 0:
        return delta, "OVERDUE"
    if delta <= 14:
        return delta, "Due soon"
    return delta, "On track"


def current_user():
    token = request.cookies.get("ors_session") or request.headers.get("X-Session") or request.args.get("session")
    if not token:
        return None
    rec = gdb().execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ? AND s.expires > ?",
        (token, datetime.utcnow().isoformat(timespec="seconds")),
    ).fetchone()
    return dict(rec) if rec else None


def auth_required(fn):
    @wraps(fn)
    def wrap(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"error": "Sign in required"}), 401
        g.user = user
        return fn(*args, **kwargs)

    return wrap


def admin_required(fn):
    @wraps(fn)
    def wrap(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"error": "Sign in required"}), 401
        if user.get("role") != "System Admin":
            return jsonify({"error": "System administrator only"}), 403
        g.user = user
        return fn(*args, **kwargs)

    return wrap


def field_diff(before: dict | None, after: dict | None) -> dict:
    if not before or not after:
        return {}
    skip = {"password_hash"}
    out = {}
    for k in set(before) | set(after):
        if k in skip:
            continue
        if before.get(k) != after.get(k):
            out[k] = {"from": before.get(k), "to": after.get(k)}
    return out


def audit(entity: str, record_id: str, action: str, detail: str = "", before: dict | None = None, after: dict | None = None, user: dict | None = None):
    rec = user if user is not None else getattr(g, "user", None) or {}
    uid = rec.get("id")
    user_name = rec.get("name") or rec.get("email") or ""
    ip = ""
    try:
        ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    except Exception:
        ip = ""
    diff = field_diff(before, after)
    payload = detail or ""
    if diff:
        payload = json.dumps({"note": detail or "", "diff": diff}, default=str)
    db().execute(
        "INSERT INTO audit_log(user_id, user_name, entity, record_id, action, detail, at, ip) VALUES (?,?,?,?,?,?,?,?)",
        (uid, user_name, entity, str(record_id), action, payload, ops.now_iso(), ip),
    )
    try:
        ops.change_notify(gdb(), action, entity, str(record_id), user_name or "system", payload)
    except Exception:
        pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  site TEXT,
  description TEXT,
  owner TEXT,
  status TEXT NOT NULL DEFAULT 'Active',
  seed TEXT,
  created_at TEXT NOT NULL,
  created_by TEXT
);
CREATE TABLE IF NOT EXISTS project_members (
  project_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  granted_at TEXT NOT NULL,
  granted_by TEXT,
  PRIMARY KEY (project_id, user_id)
);
CREATE TABLE IF NOT EXISTS picklists (
  list_name TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (list_name, value)
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER,
  user_name TEXT,
  entity TEXT,
  record_id TEXT,
  action TEXT,
  detail TEXT,
  at TEXT,
  ip TEXT
);
CREATE TABLE IF NOT EXISTS mail_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT,
  subject TEXT,
  body TEXT,
  to_email TEXT,
  status TEXT,
  error TEXT,
  created_at TEXT,
  sent_at TEXT
);
CREATE TABLE IF NOT EXISTS backup_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT,
  size_bytes INTEGER,
  status TEXT,
  triggered_by TEXT,
  at TEXT,
  note TEXT
);
CREATE TABLE IF NOT EXISTS ops_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT,
  status TEXT,
  detail TEXT,
  at TEXT
);
CREATE TABLE IF NOT EXISTS library_rows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  row_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  UNIQUE (kind, row_id)
);
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,
  v TEXT
);
"""


def load_matrix() -> dict:
    return json.loads(MATRIX_PATH.read_text(encoding="utf-8"))


def seed_picklists(con: sqlite3.Connection | None = None):
    con = con or gdb()
    if con.execute("SELECT v FROM meta WHERE k='picklists_seeded'").fetchone():
        return
    m = load_matrix()
    for name, values in (m.get("picklists") or {}).items():
        for v in values:
            if v:
                con.execute("INSERT OR IGNORE INTO picklists VALUES (?,?)", (name, str(v)))
    con.execute("INSERT OR IGNORE INTO meta VALUES ('picklists_seeded','1')")
    con.commit()


def seed(con: sqlite3.Connection | None = None, demo: bool = True):
    con = con or db()
    if con.execute("SELECT v FROM meta WHERE k='seeded'").fetchone():
        return
    m = load_matrix()
    dash = "-"

    def nz(v, default=""):
        if v in (None, dash):
            return default
        return v

    if demo:
        for a in m["assets"]:
            if not a.get("Asset ID"):
                continue
            con.execute(
                """INSERT OR REPLACE INTO assets VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    a["Asset ID"],
                    nz(a.get("Level")),
                    nz(a.get("Functional location")),
                    nz(a.get("Description")),
                    None if nz(a.get("Parent asset")) in ("", dash) else a.get("Parent asset"),
                    nz(a.get("Equipment class")),
                    nz(a.get("Manufacturer / model")),
                    nz(a.get("Key nameplate data")),
                    nz(a.get("Status"), "Operating"),
                    nz(a.get("Criticality")),
                    None,
                ),
            )
        for f in m["fmeca"]:
            if f.get("Line") is None or f.get("S") is None:
                continue
            s, o, d = int(f["S"]), int(f["O"]), int(f["D"])
            rpn = int(f.get("RPN") or s * o * d)
            con.execute(
                """INSERT OR REPLACE INTO fmeca (
                    line, func_loc, function, func_failure, failure_mode, mechanism, cause,
                    effect_local, effect_plant, consequence_cat, controls, detection_method,
                    severity, occurrence, detection, rpn, crit_class, rec_task, task_type,
                    interval, owner, status, failure_effect
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    int(f["Line"]),
                    nz(f.get("Functional location")),
                    nz(f.get("Function (with performance standard)")),
                    nz(f.get("Functional failure")),
                    nz(f.get("Failure mode")),
                    nz(f.get("Failure mechanism")),
                    nz(f.get("Failure cause")),
                    nz(f.get("Local effect")),
                    nz(f.get("Plant effect")),
                    nz(f.get("Consequence category")),
                    nz(f.get("Existing controls")),
                    nz(f.get("Detection method")),
                    s, o, d, rpn,
                    nz(f.get("Criticality class")),
                    nz(f.get("Recommended task")),
                    nz(f.get("Task type")),
                    nz(f.get("Interval")),
                    nz(f.get("Owner"), "Reliability Eng."),
                    nz(f.get("Status"), "Approved"),
                    nz(f.get("Plant effect")) or nz(f.get("Local effect")),
                ),
            )
        for t in m["tasks"]:
            tid = t.get("Task ID")
            if not tid:
                continue
            persons = float(t.get("Persons") or 1)
            hours = float(t.get("Man-hours") or 0)
            fyr = t.get("Total hrs/yr")
            con.execute(
                """INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    tid,
                    t.get("FMECA line"),
                    nz(t.get("Functional location")),
                    nz(t.get("Task description")),
                    nz(t.get("Task type")),
                    t.get("Freq. value"),
                    nz(t.get("Freq. unit")),
                    nz(t.get("P-F interval")),
                    nz(t.get("Trade")),
                    int(persons),
                    hours,
                    fyr,
                    nz(t.get("Shutdown"), "No"),
                    nz(t.get("Permit / isolation")),
                    nz(t.get("Spares required")),
                    nz(t.get("Procedure ref")),
                    nz(t.get("CMMS ref")),
                    nz(t.get("Status"), "Draft"),
                ),
            )
        for a in m["actions"]:
            aid = a.get("Action ID")
            if not aid or not str(aid).startswith("A-"):
                continue
            con.execute(
                """INSERT OR REPLACE INTO actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    aid,
                    nz(a.get("Source type")),
                    nz(a.get("Source ref")),
                    nz(a.get("Functional location")),
                    nz(a.get("Action description")),
                    nz(a.get("Category")),
                    nz(a.get("Priority")),
                    nz(a.get("Owner")),
                    nz(a.get("Raised date")),
                    nz(a.get("Due date")),
                    nz(a.get("Status"), "Open"),
                    float(a.get("% complete") or 0),
                    nz(a.get("Evidence of closure")),
                    a.get("Closed date"),
                ),
            )
        for c in m["inspection"]["checkpoints"]:
            if not isinstance(c.get("No."), int):
                continue
            con.execute(
                """INSERT OR REPLACE INTO inspection_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    c["No."],
                    nz(c.get("Source task")),
                    nz(c.get("Functional location")),
                    nz(c.get("Checkpoint")),
                    nz(c.get("Method")),
                    nz(c.get("Acceptance criteria")),
                    nz(c.get("Unit")),
                    c.get("Min"),
                    c.get("Max"),
                    c.get("Reading"),
                    nz(c.get("Result")),
                    nz(c.get("Photo req.")),
                    nz(c.get("Comment / defect")),
                    nz(c.get("Action raised")),
                ),
            )
        punches = [
            ("PN-001", "APEX-CON-CRU-CV05", "Mechanical", "A", "Additional guarding and pull-cord test regime at CV05 tail pulley", "HSE", "Area Manager", "2026-06-30", "Open"),
            ("PN-002", "APEX-HYD-SX-MS01", "Civil", "A", "Bund coating incomplete on E1 settler", "Commissioning", "Project Eng.", "2026-08-10", "Open"),
            ("PN-003", "APEX-CON-DEW-PF01", "Electrical", "B", "Local isolator label missing on filter press HPU", "Commissioning", "Electrical Eng.", "2026-09-15", "Open"),
            ("PN-004", "APEX-CON-FLO", "Process", "C", "Sample point SP-FLO-04 orientation to be reversed", "Process Eng.", "Process Eng.", "2026-10-01", "Open"),
            ("PN-005", "APEX-HYD-EW-RE01", "Electrical", "A", "DC earth fault relay not yet function-tested", "Commissioning", "Electrical Eng.", "2026-08-30", "Open"),
            ("PN-006", "APEX-CON-MIL-SP07", "Mechanical", "B", "Gland water strainer blocked — throatbush wear out of limit", "Operations", "Maintenance Eng.", "2026-08-26", "Open"),
        ]
        con.executemany("INSERT OR REPLACE INTO punches VALUES (?,?,?,?,?,?,?,?,?)", punches)
        spares = [
            ("SP-001", "Ball mill trunnion relief valve kit", "APEX-CON-MIL-BM01-LUB", "A", 1, 0, "Yes", 42, "A-12-04"),
            ("SP-002", "Warman 12/10 AH impeller", "APEX-CON-MIL-SP07", "A", 1, 1, "Yes", 90, "B-03-11"),
            ("SP-003", "Warman 12/10 AH throatbush", "APEX-CON-MIL-SP07", "A", 2, 0, "No", 60, "B-03-12"),
            ("SP-004", "CV05 splice kit", "APEX-CON-CRU-CV05", "A", 1, 1, "No", 21, "C-01-02"),
            ("SP-005", "Flotation cell V-belt set", "APEX-CON-FLO-CE01", "B", 2, 4, "No", 14, "C-08-01"),
            ("SP-006", "SX pump mechanical seal kit", "APEX-HYD-SX-PU12", "A", 2, 1, "Yes", 45, "D-02-09"),
            ("SP-007", "Filter press cloth set", "APEX-CON-DEW-PF01", "B", 1, 0, "Yes", 75, "E-04-01"),
            ("SP-008", "Filter press HPU", "APEX-CON-DEW-PF01", "A", 1, 0, "Yes", 180, "E-04-02"),
        ]
        con.executemany("INSERT OR REPLACE INTO spares VALUES (?,?,?,?,?,?,?,?,?)", spares)
        docs = [
            ("DOC-001", "PRO-MIL-014 Lube skid pressure check", "Procedure", "APEX-CON-MIL-BM01-LUB", "Mechanical", "Issued", "Maintenance Eng.", "Yes"),
            ("DOC-002", "PRO-PMP-007 Slurry pump wear inspection", "Procedure", "APEX-CON-MIL-SP07", "Mechanical", "Issued", "Maintenance Eng.", "Yes"),
            ("DOC-003", "As-built P&ID flotation 2025 upgrade", "P&ID", "APEX-CON-FLO", "Process", "In progress", "Document Ctrl.", "No"),
            ("DOC-004", "Larox PF vendor data book", "Manual", "APEX-CON-DEW-PF01", "Mechanical", "Partial", "Document Ctrl.", "No"),
            ("DOC-005", "EW rectifier protection settings", "Datasheet", "APEX-HYD-EW-RE01", "Electrical", "Issued", "Electrical Eng.", "Yes"),
            ("DOC-006", "SX mixer-settler HAZOP close-out", "HAZOP", "APEX-HYD-SX-MS01", "Process", "Issued", "Process Eng.", "Yes"),
            ("DOC-007", "Concentrator mass balance Rev C", "Design", "APEX-CON", "Process", "Approved", "Project Eng. Manager", "Yes"),
        ]
        con.executemany(
            """INSERT OR REPLACE INTO documents(doc_id, title, type, asset_id, discipline, status, owner, received)
               VALUES (?,?,?,?,?,?,?,?)""",
            docs,
        )
        train = [
            ("TR-001", "Operator cohort A (12)", "Filter press operator", "Vendor operation & isolation", "Yes", "In progress", "Training Supt.", None),
            ("TR-002", "Artisan — Mechanical", "Millwright", "Slurry pump change-out", "Yes", "Competent", "Maintenance Eng.", "2026-07-12"),
            ("TR-003", "Artisan — Electrical", "Electrician", "Arc-flash and rectifier LOTO", "Yes", "Gap", "Electrical Eng.", None),
            ("TR-004", "Area Superintendent — Milling", "Supervisor", "Operator care route OPR-RND-001", "Yes", "Competent", "Operations Manager", "2026-06-20"),
            ("TR-005", "Process technician — SX", "Process", "Organic spill / fire response", "Yes", "In progress", "HSE Manager", None),
        ]
        con.executemany("INSERT OR REPLACE INTO training VALUES (?,?,?,?,?,?,?,?)", train)

    for e in m["readinessElements"]:
        eid = e.get("Element ID")
        if not str(eid).startswith("RD-"):
            continue
        con.execute(
            """INSERT OR REPLACE INTO readiness VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                eid,
                nz(e.get("Category")),
                nz(e.get("Readiness element")),
                nz(e.get("Objective evidence required")),
                nz(e.get("Gate")),
                nz(e.get("Accountable")),
                int(e.get("Weight (1-5)") or 1),
                float(e.get("% complete") or 0) if demo else 0,
                e.get("Open action ref") if demo else None,
            ),
        )
    con.execute("INSERT INTO meta VALUES ('seeded','1')")
    con.commit()


def migrate(con: sqlite3.Connection):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "audit_log" in tables:
        cols = {r[1] for r in con.execute("PRAGMA table_info(audit_log)")}
        if "ip" not in cols:
            con.execute("ALTER TABLE audit_log ADD COLUMN ip TEXT")
        if "user_name" not in cols:
            con.execute("ALTER TABLE audit_log ADD COLUMN user_name TEXT")
    if "documents" in tables:
        dcols = {r[1] for r in con.execute("PRAGMA table_info(documents)")}
        for col in ("file_name", "file_mime", "stored_name"):
            if col not in dcols:
                con.execute(f"ALTER TABLE documents ADD COLUMN {col} TEXT")
    con.execute(
        """CREATE TABLE IF NOT EXISTS project_members (
          project_id INTEGER NOT NULL,
          user_id INTEGER NOT NULL,
          granted_at TEXT NOT NULL,
          granted_by TEXT,
          PRIMARY KEY (project_id, user_id)
        )"""
    )
    con.commit()


def seed_library(con: sqlite3.Connection):
    if con.execute("SELECT COUNT(*) n FROM library_rows").fetchone()["n"]:
        return
    m = load_matrix()
    seen: dict[str, set[str]] = {}
    for kind, spec in LIB_KINDS.items():
        seen[kind] = set()
        for raw in m.get(spec["source"], []):
            rid = str(raw.get(spec["id"]) or "").strip()
            if not rid.startswith(spec["prefix"]):
                continue
            if kind == "opContext":
                rid = f"{rid} · {raw.get('Option') or ''}".strip(" ·")
            if rid in seen[kind]:
                n = 2
                base = rid
                while f"{base} ({n})" in seen[kind]:
                    n += 1
                rid = f"{base} ({n})"
            seen[kind].add(rid)
            con.execute(
                "INSERT INTO library_rows(kind, row_id, payload) VALUES (?,?,?)",
                (kind, rid, json.dumps(raw, default=str)),
            )
    con.commit()


LIB_KINDS = {
    "equipment": {"source": "libEquipment", "id": "Class ID", "prefix": "EC-", "label": "Equipment"},
    "failureModes": {"source": "libFailureModes", "id": "FM ref", "prefix": "FM-", "label": "Failure modes"},
    "strategy": {"source": "libStrategy", "id": "Strategy ID", "prefix": "SP-", "label": "Strategy"},
    "opContext": {"source": "libOpContext", "id": "Factor ID", "prefix": "OC-", "label": "Operating context"},
    "actions": {"source": "libActions", "id": "Action ref", "prefix": "PA-", "label": "Proactive actions"},
    "instructions": {"source": "libInstructions", "id": "MI ref", "prefix": "MI-", "label": "Instructions"},
}


def lib_row(r) -> dict:
    payload = json.loads(r["payload"]) if isinstance(r["payload"], str) else (r["payload"] or {})
    if not isinstance(payload, dict):
        payload = {}
    return {**payload, "id": r["id"], "row_id": r["row_id"]}


def next_lib_id(kind: str) -> str:
    spec = LIB_KINDS[kind]
    recs = rows(gdb().execute("SELECT row_id FROM library_rows WHERE kind=?", (kind,)))
    n = 1
    for r in recs:
        try:
            n = max(n, int("".join(ch for ch in str(r["row_id"]).split("·")[0] if ch.isdigit())[-3:] or "0") + 1)
        except ValueError:
            pass
    return f"{spec['prefix']}{n:03d}"


def is_system_admin(user=None) -> bool:
    rec = user if user is not None else getattr(g, "user", None) or {}
    return rec.get("role") == "System Admin"


def can_access_project(pid: int, user=None) -> bool:
    rec = user if user is not None else getattr(g, "user", None)
    if not rec:
        return False
    if is_system_admin(rec):
        return True
    return bool(
        gdb().execute(
            "SELECT 1 FROM project_members WHERE project_id=? AND user_id=?",
            (int(pid), rec["id"]),
        ).fetchone()
    )


def grant_project(pid: int, user_id: int, granted_by: str = "") -> None:
    gdb().execute(
        "INSERT OR IGNORE INTO project_members(project_id, user_id, granted_at, granted_by) VALUES (?,?,?,?)",
        (int(pid), int(user_id), datetime.utcnow().isoformat(timespec="seconds"), granted_by or ""),
    )


def set_user_projects(user_id: int, project_ids: list, granted_by: str = "") -> None:
    wanted = {int(x) for x in project_ids if str(x).isdigit() or isinstance(x, int)}
    gdb().execute("DELETE FROM project_members WHERE user_id=?", (int(user_id),))
    for pid in wanted:
        if gdb().execute("SELECT id FROM projects WHERE id=?", (pid,)).fetchone():
            grant_project(pid, user_id, granted_by)


def user_project_ids(user_id: int) -> list[int]:
    return [r["project_id"] for r in rows(gdb().execute("SELECT project_id FROM project_members WHERE user_id=?", (user_id,)))]


def project_member_list(pid: int) -> list[dict]:
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "email": r["email"],
            "role": r["role"],
            "granted_at": r["granted_at"] or "",
            "granted_by": r["granted_by"] or "",
        }
        for r in rows(
            gdb().execute(
                """SELECT u.id, u.name, u.email, u.role, m.granted_at, m.granted_by
                   FROM project_members m JOIN users u ON u.id = m.user_id
                   WHERE m.project_id=? ORDER BY u.name""",
                (pid,),
            )
        )
    ]


def get_accessible_project(pid: int):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return None, (jsonify({"error": "Project not found"}), 404)
    if not can_access_project(pid):
        return None, (jsonify({"error": "You do not have access to this project"}), 403)
    return dict(rec), None


def bind_project():
    raw = (request.headers.get("X-Project-Id") or request.args.get("project") or "").strip()
    if not raw:
        return jsonify({"error": "Select a project", "code": "NO_PROJECT"}), 409
    try:
        pid = int(raw)
    except ValueError:
        return jsonify({"error": "Invalid project", "code": "NO_PROJECT"}), 400
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found", "code": "NO_PROJECT"}), 404
    user = getattr(g, "user", None) or current_user()
    if user:
        g.user = user
    if not can_access_project(pid, user):
        return jsonify({"error": "You do not have access to this project"}), 403
    g.project = dict(rec)
    g.pdb = proj.open_project_db(pid)
    return None


def migrate_legacy_project(con: sqlite3.Connection):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    n_assets = 0
    if "assets" in tables:
        n_assets = con.execute("SELECT COUNT(*) n FROM assets").fetchone()["n"]
    n_proj = con.execute("SELECT COUNT(*) n FROM projects").fetchone()["n"]
    if n_assets:
        pid = None
        if n_proj == 0:
            cur = con.execute(
                """INSERT INTO projects(code, name, site, description, owner, status, seed, created_at, created_by)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    "APEX",
                    "Apex Concentrator",
                    "Apex Industrial",
                    "Migrated from the original workspace.",
                    "System Admin",
                    "Active",
                    "demo",
                    datetime.utcnow().isoformat(timespec="seconds"),
                    "system",
                ),
            )
            pid = cur.lastrowid
            con.commit()
        else:
            pid = con.execute("SELECT id FROM projects ORDER BY id").fetchone()["id"]
        if pid and not proj.counts(pid).get("assets"):
            pdb = proj.open_project_db(pid)
            try:
                proj.copy_operational(con, pdb)
                proj.move_legacy_files(pid)
            finally:
                pdb.close()
    if con.execute("SELECT COUNT(*) n FROM projects").fetchone()["n"]:
        proj.drop_operational_from_global(con)
    con.commit()


def create_project_record(body: dict, user: dict) -> tuple[dict | None, tuple | None]:
    name = (body.get("name") or "").strip()
    code = proj.slug_code(body.get("code") or name)
    if not name:
        return None, (jsonify({"error": "Project name is required"}), 400)
    if not proj.valid_code(code):
        return None, (jsonify({"error": "Code must be 2–16 letters, numbers or hyphens"}), 400)
    site = (body.get("site") or "").strip()
    description = (body.get("description") or "").strip()
    owner = (body.get("owner") or user.get("name") or "").strip()
    mode = (body.get("seed") or "empty").strip().lower()
    if mode not in ("empty", "template", "demo"):
        mode = "template"
    try:
        cur = gdb().execute(
            """INSERT INTO projects(code, name, site, description, owner, status, seed, created_at, created_by)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (code, name, site, description, owner, "Active", mode, datetime.utcnow().isoformat(timespec="seconds"), user.get("name") or ""),
        )
    except sqlite3.IntegrityError:
        return None, (jsonify({"error": "That project code already exists"}), 409)
    pid = cur.lastrowid
    pdb = proj.open_project_db(pid)
    try:
        if mode == "demo":
            seed(pdb, demo=True)
        elif mode == "template":
            seed(pdb, demo=False)
        else:
            pdb.execute("INSERT OR IGNORE INTO meta VALUES ('seeded','1')")
            pdb.commit()
        pdb.execute("DELETE FROM readiness WHERE element_id NOT LIKE 'RD-%'")
        pdb.commit()
    finally:
        pdb.close()
    gdb().commit()
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if user.get("id"):
        grant_project(pid, user["id"], user.get("name") or "")
        gdb().commit()
    return proj.public_project(rec), None


_INIT_DONE = False


def init():
    global _INIT_DONE
    if _INIT_DONE:
        return
    holder = f"ors-{os.getpid()}-{threading.get_ident()}"
    locked = False
    if db_layer.using_postgres():
        locked = db_layer.acquire_init_lock(holder)
        if not locked:
            raise RuntimeError("Could not acquire schema init lock")
    try:
        if _INIT_DONE:
            return
        con = gdb()
        con.executescript(SCHEMA)
        con.commit()
        migrate(con)
        ensure_admin(con)
        seed_picklists(con)
        seed_library(con)
        migrate_legacy_project(con)
        con.commit()
        db_layer.mark_pg_ready()
        _INIT_DONE = True
    finally:
        if locked:
            db_layer.release_init_lock(holder)


@app.before_request
def _init():
    if not request.path.startswith("/api"):
        return
    init()
    if proj.needs_project(request.path):
        user = current_user()
        if not user:
            return jsonify({"error": "Sign in required"}), 401
        g.user = user
        return bind_project()


def files_dir() -> Path:
    pid = (g.get("project") or {}).get("id")
    if pid:
        return proj.project_files_dir(pid)
    if not storage.blob_enabled():
        FILES_DIR.mkdir(parents=True, exist_ok=True)
    return FILES_DIR


def current_project_id() -> int | None:
    pid = (g.get("project") or {}).get("id")
    return int(pid) if pid else None


def next_id(table: str, col: str, prefix: str) -> str:
    rec = db().execute(f"SELECT {col} FROM {table} WHERE {col} LIKE ? ORDER BY {col} DESC", (prefix + "%",)).fetchone()
    n = 1
    if rec:
        try:
            n = int(str(rec[0]).split("-")[-1]) + 1
        except ValueError:
            n = 1
    return f"{prefix}{n:03d}"


def public_user(u: dict, with_projects: bool = False) -> dict:
    out = {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"]}
    if with_projects:
        out["project_ids"] = user_project_ids(u["id"])
    return out


@app.post("/api/auth/register")
def register_disabled():
    return jsonify({"error": "Public sign-up is disabled. Ask an administrator to create your account."}), 403


@app.post("/api/auth/login")
def login():
    body = request.get_json(force=True) or {}
    ident = (body.get("username") or body.get("email") or body.get("name") or "").strip()
    password = body.get("password") or ""
    rec = db().execute(
        "SELECT * FROM users WHERE lower(email)=? OR lower(name)=?",
        (ident.lower(), ident.lower()),
    ).fetchone()
    if not rec or not check_pw(password, rec["password_hash"]):
        audit("session", ident, "login_failed", ip_note(), user={"name": ident})
        db().commit()
        return jsonify({"error": "Username or password is not correct"}), 401
    return issue_session(rec["id"])


def ip_note() -> str:
    try:
        return (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    except Exception:
        return ""


def issue_session(user_id: int):
    token = secrets.token_urlsafe(32)
    expires = (datetime.utcnow() + timedelta(days=14)).isoformat(timespec="seconds")
    db().execute("INSERT INTO sessions VALUES (?,?,?)", (token, user_id, expires))
    user = dict(db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
    audit("session", str(user_id), "login", user=user)
    db().commit()
    resp = jsonify({"user": public_user(user), "token": token})
    secure = request.is_secure or (request.headers.get("X-Forwarded-Proto") or "").lower() == "https"
    resp.set_cookie("ors_session", token, httponly=True, samesite="Lax", secure=secure, max_age=14 * 24 * 3600)
    return resp


@app.post("/api/auth/logout")
def logout():
    user = current_user()
    token = request.cookies.get("ors_session")
    if user:
        audit("session", str(user["id"]), "logout", user=user)
    if token:
        db().execute("DELETE FROM sessions WHERE token = ?", (token,))
    db().commit()
    resp = jsonify({"ok": True})
    resp.delete_cookie("ors_session")
    return resp


@app.get("/api/auth/me")
def me():
    user = current_user()
    if not user:
        return jsonify({"user": None})
    return jsonify({"user": public_user(user)})


@app.get("/api/picklists")
@auth_required
def picklists():
    con = gdb()
    out: dict[str, list[str]] = {}
    for r in rows(con.execute("SELECT list_name, value FROM picklists ORDER BY list_name, value")):
        out.setdefault(r["list_name"], []).append(r["value"])
    out["Roles"] = list(ROLES)

    def add(name: str, value: str | None):
        v = str(value or "").strip()
        if not v:
            return
        bucket = out.setdefault(name, [])
        if v not in bucket:
            bucket.append(v)

    for r in rows(con.execute("SELECT kind, payload FROM library_rows")):
        payload = json.loads(r["payload"]) if isinstance(r["payload"], str) else (r["payload"] or {})
        kind = r["kind"]
        if kind == "equipment":
            add("Equipment class (ISO 14224)", payload.get("Equipment class"))
            add("Criticality class", payload.get("Default criticality"))
        elif kind == "failureModes":
            add("Equipment class (ISO 14224)", payload.get("Equipment class"))
            add("Failure mechanism", payload.get("Mechanism") or payload.get("Failure mechanism"))
            add("Consequence category", payload.get("Typical consequence"))
            add("Task type", payload.get("Suggested task type"))
        elif kind == "strategy":
            add("Equipment class (ISO 14224)", payload.get("Equipment class"))
            add("Task type", payload.get("Task type"))
            add("Trade", payload.get("Trade"))
            add("Frequency unit", payload.get("Base freq. unit"))
        elif kind == "actions":
            add("Failure mechanism", payload.get("Failure mechanism"))
            add("Consequence category", payload.get("Consequence category"))
            add("Action category", payload.get("Action type") or payload.get("Lever"))
        elif kind == "instructions":
            add("Inspection method", payload.get("Method"))
    return jsonify(out)


@app.get("/api/assets")
@auth_required
def list_assets():
    return jsonify(rows(db().execute("SELECT * FROM assets ORDER BY asset_id")))


@app.post("/api/assets")
@auth_required
def create_asset():
    b = request.get_json(force=True)
    aid = (b.get("asset_id") or "").strip().upper()
    if not aid:
        return jsonify({"error": "Asset ID is required"}), 400
    db().execute(
        "INSERT INTO assets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            aid,
            b.get("level") or "5 - Equipment",
            b.get("func_loc") or aid,
            b.get("description") or "",
            b.get("parent_id") or None,
            b.get("equip_class") or "",
            b.get("oem_model") or "",
            b.get("nameplate") or "",
            b.get("status") or "Design",
            b.get("criticality") or "C - Moderate",
            b.get("commission_date"),
        ),
    )
    after = dict(db().execute("SELECT * FROM assets WHERE asset_id=?", (aid,)).fetchone())
    audit("asset", aid, "create", after=after, before={k: None for k in after})
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM assets WHERE asset_id=?", (aid,)).fetchone())), 201


@app.put("/api/assets/<aid>")
@auth_required
def update_asset(aid):
    b = request.get_json(force=True)
    before = dict(db().execute("SELECT * FROM assets WHERE asset_id=?", (aid,)).fetchone() or {})
    if not before:
        return jsonify({"error": "not found"}), 404
    db().execute(
        """UPDATE assets SET level=?, func_loc=?, description=?, parent_id=?, equip_class=?,
           oem_model=?, nameplate=?, status=?, criticality=?, commission_date=? WHERE asset_id=?""",
        (
            b.get("level"),
            b.get("func_loc"),
            b.get("description"),
            b.get("parent_id"),
            b.get("equip_class"),
            b.get("oem_model"),
            b.get("nameplate"),
            b.get("status"),
            b.get("criticality"),
            b.get("commission_date"),
            aid,
        ),
    )
    rec = db().execute("SELECT * FROM assets WHERE asset_id=?", (aid,)).fetchone()
    after = dict(rec) if rec else {}
    audit("asset", aid, "update", before=before, after=after)
    db().commit()
    return jsonify(after or {"error": "not found"})


@app.delete("/api/assets/<aid>")
@auth_required
def delete_asset(aid):
    db().execute("DELETE FROM assets WHERE asset_id=?", (aid,))
    audit("asset", aid, "delete")
    db().commit()
    return jsonify({"ok": True})


def loc_labels() -> dict[str, str]:
    out: dict[str, str] = {}
    for a in rows(db().execute("SELECT asset_id, func_loc, description FROM assets")):
        label = str(a.get("description") or a.get("asset_id") or "").strip()
        if a.get("func_loc"):
            out[str(a["func_loc"])] = label
        if a.get("asset_id"):
            out[str(a["asset_id"])] = label
    return out


def decorate_fmeca(r: dict, labels: dict[str, str] | None = None) -> dict:
    s, o, d = int(r["severity"] or 0), int(r["occurrence"] or 0), int(r["detection"] or 0)
    rpn = s * o * d
    r["rpn"] = rpn
    r["crit_class"] = class_from_rpn(s, o, rpn)
    if not str(r.get("failure_effect") or "").strip():
        r["failure_effect"] = str(r.get("effect_plant") or r.get("effect_local") or "")
    if not str(r.get("equipment") or "").strip() and labels is not None:
        r["equipment"] = labels.get(str(r.get("func_loc") or ""), "")
    flags = hseo_from_cat(str(r.get("consequence_cat") or ""))
    for key, val in flags.items():
        if not str(r.get(key) or "").strip():
            r[key] = val
    return r


def fmeca_payload(b: dict, line: int, user_name: str) -> dict:
    s, o, d = int(b.get("severity") or 3), int(b.get("occurrence") or 3), int(b.get("detection") or 3)
    rpn = s * o * d
    cat = b.get("consequence_cat") or "Production"
    flags = hseo_from_cat(str(cat))
    effect = str(b.get("failure_effect") or "").strip() or str(b.get("effect_plant") or b.get("effect_local") or "")
    data = {
        "line": line,
        "func_loc": b.get("func_loc") or "",
        "function": b.get("function") or "",
        "func_failure": b.get("func_failure") or "",
        "failure_mode": b.get("failure_mode") or "",
        "mechanism": b.get("mechanism") or "",
        "cause": b.get("cause") or "",
        "effect_local": b.get("effect_local") or "",
        "effect_plant": b.get("effect_plant") or "",
        "consequence_cat": cat,
        "controls": b.get("controls") or "",
        "detection_method": b.get("detection_method") or "",
        "severity": s,
        "occurrence": o,
        "detection": d,
        "rpn": rpn,
        "crit_class": class_from_rpn(s, o, rpn),
        "rec_task": b.get("rec_task") or "",
        "task_type": b.get("task_type") or "CBM",
        "interval": b.get("interval") or "",
        "owner": b.get("owner") or user_name,
        "status": b.get("status") or "Draft",
        "equipment": b.get("equipment") or "",
        "failure_effect": effect,
        "fm_ref": b.get("fm_ref") or "",
        "equip_condition": b.get("equip_condition") or "",
        "c1": b.get("c1") or ("C1" if str(b.get("task_type") or "CBM").upper().startswith("CBM") else ""),
    }
    for key in (
        "cons_h", "cons_s", "cons_e", "cons_o",
        "h1", "s1", "o1", "n1", "h2", "s2", "o2", "n2", "h3", "s3", "o3", "n3",
        "h4", "h5", "h6",
    ):
        val = b.get(key)
        data[key] = val if val not in (None, "") else flags.get(key, "")
    return data


def fmeca_action_ref(line) -> str:
    return f"Line {line}"


def fmeca_action_desc(rec: dict) -> str:
    rec_task = str(rec.get("rec_task") or "").strip()
    if rec_task:
        return rec_task
    parts = [str(rec.get("failure_mode") or "").strip(), str(rec.get("func_failure") or "").strip()]
    text = " — ".join(p for p in parts if p)
    return text or f"FMECA line {rec.get('line')}"


def ensure_fmeca_action(rec: dict) -> str:
    rec = decorate_fmeca(dict(rec))
    line = rec["line"]
    ref = fmeca_action_ref(line)
    loc = rec.get("func_loc") or ""
    desc = fmeca_action_desc(rec)
    crit = str(rec.get("crit_class") or "")
    pri = "P1" if crit.startswith("A") else "P2" if crit.startswith("B") else "P3"
    hit = db().execute(
        "SELECT * FROM actions WHERE source_type=? AND source_ref=?",
        ("FMECA", ref),
    ).fetchone()
    if hit:
        hit = dict(hit)
        db().execute("UPDATE actions SET func_loc=? WHERE action_id=?", (loc, hit["action_id"]))
        return hit["action_id"]
    aid = next_id("actions", "action_id", "A-")
    db().execute(
        "INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            aid, "FMECA", ref, loc, desc, "Maintenance", pri,
            rec.get("owner") or g.user["name"],
            TODAY.isoformat(), TODAY.isoformat(),
            "Open", 0, "", None,
        ),
    )
    audit("action", aid, "create", after={"source_type": "FMECA", "source_ref": ref, "from_fmeca": line})
    return aid


def fmeca_index():
    labels = loc_labels()
    out = {}
    for r in rows(db().execute("SELECT * FROM fmeca")):
        rec = decorate_fmeca(dict(r), labels)
        out[int(rec["line"])] = rec
    return out


def decorate_action(r: dict, fm_by_line: dict | None = None) -> dict:
    days, flag = ageing(r.get("due_date"), r.get("status"))
    r["days_to_due"] = days
    r["ageing"] = flag
    ref = str(r.get("source_ref") or "")
    m = re.match(r"Line\s+(\d+)$", ref, re.I)
    if m:
        r["fmeca_line"] = int(m.group(1))
        fm = (fm_by_line or {}).get(int(m.group(1)))
        if fm:
            r["failure_mode"] = fm.get("failure_mode") or ""
            r["mechanism"] = fm.get("mechanism") or ""
            r["crit_class"] = fm.get("crit_class") or ""
            r["function"] = fm.get("function") or ""
            if not r.get("func_loc"):
                r["func_loc"] = fm.get("func_loc") or ""
    return r


@app.get("/api/fmeca")
@auth_required
def list_fmeca():
    labels = loc_labels()
    return jsonify([decorate_fmeca(r, labels) for r in rows(db().execute("SELECT * FROM fmeca ORDER BY line"))])


@app.post("/api/fmeca")
@auth_required
def create_fmeca():
    b = request.get_json(force=True)
    nxt = (db().execute("SELECT COALESCE(MAX(line),0)+1 n FROM fmeca").fetchone()["n"])
    data = fmeca_payload(b, nxt, g.user["name"])
    insert_named(db(), "fmeca", data)
    audit("fmeca", str(nxt), "create")
    rec = dict(db().execute("SELECT * FROM fmeca WHERE line=?", (nxt,)).fetchone())
    ensure_fmeca_action(rec)
    db().commit()
    return jsonify(decorate_fmeca(rec, loc_labels())), 201


@app.put("/api/fmeca/<int:line>")
@auth_required
def update_fmeca(line):
    b = request.get_json(force=True)
    existing = db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    merged = dict(existing)
    merged.update({k: v for k, v in b.items() if k != "line"})
    data = fmeca_payload(merged, line, merged.get("owner") or g.user["name"])
    update_named(db(), "fmeca", data, "line", line)
    audit("fmeca", str(line), "update", before=dict(existing), after=data)
    ensure_fmeca_action(data)
    db().commit()
    return jsonify(decorate_fmeca(dict(db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()), loc_labels()))


@app.delete("/api/fmeca/<int:line>")
@auth_required
def delete_fmeca(line):
    db().execute("DELETE FROM fmeca WHERE line=?", (line,))
    audit("fmeca", str(line), "delete")
    db().commit()
    return jsonify({"ok": True})


@app.post("/api/fmeca/<int:line>/transition")
@auth_required
def fmeca_transition(line):
    to_status = request.get_json(force=True).get("to")
    rec = db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()
    if not rec:
        return jsonify({"error": "not found"}), 404
    rec = dict(rec)
    if to_status == "Approved" and rec["crit_class"].startswith(("A", "B")):
        task = db().execute("SELECT 1 FROM tasks WHERE line_id=?", (line,)).fetchone()
        action = db().execute(
            "SELECT 1 FROM actions WHERE source_ref=? OR (source_type='FMECA' AND source_ref=?)",
            (fmeca_action_ref(line), fmeca_action_ref(line)),
        ).fetchone()
        if not task and not action:
            ensure_fmeca_action(rec)
            action = True
        if not task and not action:
            return jsonify({"error": "Class A/B lines need a task or an action before approval"}), 400
    db().execute("UPDATE fmeca SET status=? WHERE line=?", (to_status, line))
    audit("fmeca", str(line), "transition", to_status)
    db().commit()
    return jsonify(decorate_fmeca(dict(db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone())))


def hours_yr(freq_val, freq_unit, persons, manhours) -> float:
    val = float(freq_val or 1)
    unit = (freq_unit or "Weekly").lower()
    occ = 52
    if "shift" in unit:
        occ = 365 * 3 / max(val, 1)
    elif "daily" in unit:
        occ = 365 / max(val, 1)
    elif "week" in unit:
        occ = 52 / max(val, 1)
    elif "month" in unit:
        occ = 12 / max(val, 1)
    elif "year" in unit:
        occ = 1 / max(val, 1)
    return round(float(persons or 1) * float(manhours or 0) * occ, 1)


@app.get("/api/tasks")
@auth_required
def list_tasks():
    out = []
    for r in rows(db().execute("SELECT * FROM tasks ORDER BY task_id")):
        r["hours_yr"] = hours_yr(r["freq_val"], r["freq_unit"], r["persons"], r["manhours"])
        out.append(r)
    return jsonify(out)


@app.post("/api/tasks")
@auth_required
def create_task():
    b = request.get_json(force=True)
    tid = b.get("task_id") or next_id("tasks", "task_id", "T-")
    hy = hours_yr(b.get("freq_val"), b.get("freq_unit"), b.get("persons"), b.get("manhours"))
    db().execute(
        "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            tid, b.get("line_id"), b.get("asset_id") or "", b.get("description") or "",
            b.get("task_type") or "TBM", b.get("freq_val") or 1, b.get("freq_unit") or "Weekly",
            b.get("pf_interval") or "", b.get("trade") or "Mechanical", int(b.get("persons") or 1),
            float(b.get("manhours") or 1), hy, b.get("shutdown") or "No", b.get("permit") or "None",
            b.get("spares") or "", b.get("doc_ref") or "", b.get("cmms_ref") or "", b.get("status") or "Draft",
        ),
    )
    audit("task", tid, "create")
    db().commit()
    rec = dict(db().execute("SELECT * FROM tasks WHERE task_id=?", (tid,)).fetchone())
    rec["hours_yr"] = hy
    return jsonify(rec), 201


@app.put("/api/tasks/<tid>")
@auth_required
def update_task(tid):
    b = request.get_json(force=True)
    existing = dict(db().execute("SELECT * FROM tasks WHERE task_id=?", (tid,)).fetchone() or {})
    if not existing:
        return jsonify({"error": "not found"}), 404
    before = dict(existing)
    existing.update(b)
    hy = hours_yr(existing.get("freq_val"), existing.get("freq_unit"), existing.get("persons"), existing.get("manhours"))
    db().execute(
        """UPDATE tasks SET line_id=?, asset_id=?, description=?, task_type=?, freq_val=?, freq_unit=?,
           pf_interval=?, trade=?, persons=?, manhours=?, hours_yr=?, shutdown=?, permit=?, spares=?,
           doc_ref=?, cmms_ref=?, status=? WHERE task_id=?""",
        (
            existing.get("line_id"), existing.get("asset_id"), existing.get("description"),
            existing.get("task_type"), existing.get("freq_val"), existing.get("freq_unit"),
            existing.get("pf_interval"), existing.get("trade"), existing.get("persons"),
            existing.get("manhours"), hy, existing.get("shutdown"), existing.get("permit"),
            existing.get("spares"), existing.get("doc_ref"), existing.get("cmms_ref"),
            existing.get("status"), tid,
        ),
    )
    audit("task", tid, "update", before=before, after=existing)
    db().commit()
    rec = dict(db().execute("SELECT * FROM tasks WHERE task_id=?", (tid,)).fetchone())
    rec["hours_yr"] = hy
    return jsonify(rec)


@app.delete("/api/tasks/<tid>")
@auth_required
def delete_task(tid):
    db().execute("DELETE FROM tasks WHERE task_id=?", (tid,))
    audit("task", tid, "delete")
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/actions")
@auth_required
def list_actions():
    fm = fmeca_index()
    return jsonify([decorate_action(r, fm) for r in rows(db().execute("SELECT * FROM actions ORDER BY action_id"))])


@app.post("/api/actions/sync-fmeca")
@auth_required
def sync_fmeca_actions():
    created = []
    for rec in rows(db().execute("SELECT * FROM fmeca ORDER BY line")):
        before = db().execute(
            "SELECT action_id FROM actions WHERE source_type=? AND source_ref=?",
            ("FMECA", fmeca_action_ref(rec["line"])),
        ).fetchone()
        aid = ensure_fmeca_action(dict(rec))
        if not before:
            created.append(aid)
    db().commit()
    fm = fmeca_index()
    return jsonify({
        "created": created,
        "actions": [decorate_action(r, fm) for r in rows(db().execute("SELECT * FROM actions ORDER BY action_id"))],
    })


@app.post("/api/fmeca/<int:line>/action")
@auth_required
def fmeca_raise_action(line):
    rec = db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()
    if not rec:
        return jsonify({"error": "not found"}), 404
    aid = ensure_fmeca_action(dict(rec))
    db().commit()
    fm = fmeca_index()
    row = dict(db().execute("SELECT * FROM actions WHERE action_id=?", (aid,)).fetchone())
    return jsonify(decorate_action(row, fm))


WO_FIELDS = (
    "hours", "priority", "generic_desc", "abc_indicator", "func_loc", "equipment_no",
    "loc_description", "system_status", "planner", "work_center", "activity_type",
    "notification", "tech_object_desc", "maint_plan", "maint_item", "group_code",
    "group_counter", "plant", "created_on", "created_by", "order_type", "basic_start",
    "failure_code", "sort_field", "description", "fmeca_line", "fm_ref", "failure_mode",
    "equip_class", "asset_id", "review_status",
)


def next_order_no() -> str:
    rec = db().execute("SELECT order_no FROM work_orders").fetchall()
    n = 20000001
    for row in rec:
        try:
            n = max(n, int(str(row["order_no"])) + 1)
        except (TypeError, ValueError):
            continue
    return str(n)


def work_order_payload(b: dict, order_no: str, existing: dict | None = None) -> dict:
    base = dict(existing or {})
    data = {"order_no": order_no}
    for key in WO_FIELDS:
        if key in b:
            data[key] = b[key]
        elif key in base:
            data[key] = base[key]
        else:
            data[key] = "" if key not in ("hours", "fmeca_line") else (0 if key == "hours" else None)
    if data.get("hours") in ("", None):
        data["hours"] = 0
    if data.get("fmeca_line") in ("", None):
        data["fmeca_line"] = None
    else:
        try:
            data["fmeca_line"] = int(data["fmeca_line"])
        except (TypeError, ValueError):
            data["fmeca_line"] = None
    if not data.get("created_on"):
        data["created_on"] = TODAY.isoformat()
    if not data.get("created_by"):
        data["created_by"] = g.user["name"]
    if not data.get("basic_start"):
        data["basic_start"] = data["created_on"]
    if not data.get("order_type"):
        data["order_type"] = "PM02"
    if not data.get("review_status"):
        data["review_status"] = "Proposed" if not existing else (base.get("review_status") or "Approved")
    if not data.get("system_status"):
        data["system_status"] = "CRTD" if data["review_status"] == "Proposed" else "REL"
    if not data.get("priority"):
        data["priority"] = "2"
    if not data.get("description") and data.get("tech_object_desc"):
        data["description"] = data["tech_object_desc"]
    if not data.get("tech_object_desc") and data.get("description"):
        data["tech_object_desc"] = data["description"]
    if not data.get("sort_field"):
        data["sort_field"] = data.get("asset_id") or data.get("equipment_no") or data.get("func_loc") or ""
    if not data.get("failure_code") and data.get("failure_mode"):
        data["failure_code"] = data["failure_mode"]
    return data


def list_ops(order_no: str) -> list[dict]:
    return [dict(r) for r in rows(db().execute(
        "SELECT * FROM work_order_ops WHERE order_no=? ORDER BY op_no, id",
        (order_no,),
    ))]


def next_op_no(order_no: str) -> str:
    rec = db().execute(
        "SELECT op_no FROM work_order_ops WHERE order_no=? ORDER BY op_no DESC",
        (order_no,),
    ).fetchone()
    n = 10
    if rec and rec["op_no"]:
        try:
            n = int(re.sub(r"\D", "", str(rec["op_no"])) or "0") + 10
        except ValueError:
            n = 10
    return f"{n:04d}"


def op_from_fmeca(rec: dict, order_no: str, op_no: str | None = None) -> dict:
    rec = decorate_fmeca(dict(rec), loc_labels())
    desc = rec.get("rec_task") or rec.get("failure_mode") or rec.get("failure_effect") or ""
    return {
        "order_no": order_no,
        "op_no": op_no or next_op_no(order_no),
        "description": desc,
        "hours": 0,
        "activity_type": "004" if str(rec.get("task_type") or "").upper().startswith("CBM") else "002",
        "fmeca_line": rec.get("line"),
        "failure_code": rec.get("mechanism") or rec.get("failure_mode") or "",
        "failure_mode": rec.get("failure_mode") or "",
        "fm_ref": rec.get("fm_ref") or "",
        "rec_task": rec.get("rec_task") or "",
        "interval": rec.get("interval") or "",
        "equip_condition": rec.get("equip_condition") or "",
    }


def insert_op(data: dict) -> dict:
    insert_named(db(), "work_order_ops", data)
    rec = db().execute("SELECT * FROM work_order_ops WHERE id=last_insert_rowid()").fetchone()
    return dict(rec) if rec else data


def decorate_wo(r: dict) -> dict:
    ops = list_ops(r["order_no"])
    r["ops"] = ops
    r["activity_count"] = len(ops) or (1 if r.get("fmeca_line") or r.get("tech_object_desc") else 0)
    r["review_status"] = r.get("review_status") or "Approved"
    if ops and not r.get("hours"):
        r["hours"] = sum(float(o.get("hours") or 0) for o in ops)
    return r


def live_orders() -> list[dict]:
    recs = [dict(r) for r in rows(db().execute("SELECT * FROM work_orders ORDER BY order_no"))]
    recs = [decorate_wo(r) for r in recs]
    live = [r for r in recs if r.get("review_status") != "Disregarded"]
    apply_tbf(live)
    by_no = {r["order_no"]: r for r in live}
    for r in recs:
        if r["order_no"] in by_no:
            r.update({k: by_no[r["order_no"]].get(k) for k in ("tbf", "tbf_avg", "tbf_months")})
        else:
            r["tbf"] = None
            r["tbf_avg"] = None
            r["tbf_months"] = None
    return recs


def taken_fmeca_lines() -> set[int]:
    taken: set[int] = set()
    for wo in rows(db().execute("SELECT order_no, fmeca_line, review_status FROM work_orders")):
        if str(wo.get("review_status") or "Approved") == "Disregarded":
            continue
        if wo.get("fmeca_line") not in (None, ""):
            try:
                taken.add(int(wo["fmeca_line"]))
            except (TypeError, ValueError):
                pass
        for op in list_ops(wo["order_no"]):
            if op.get("fmeca_line") not in (None, ""):
                try:
                    taken.add(int(op["fmeca_line"]))
                except (TypeError, ValueError):
                    pass
    return taken


def wo_priority_from_fmeca(lines: list[dict]) -> str:
    classes = [str(r.get("crit_class") or "") for r in lines]
    if any(c.startswith("A") for c in classes):
        return "1"
    if any(c.startswith("B") for c in classes):
        return "2"
    return "3"


def apply_tbf(orders: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for rec in orders:
        key = (
            str(rec.get("sort_field") or rec.get("func_loc") or rec.get("equipment_no") or ""),
            str(rec.get("failure_code") or rec.get("failure_mode") or "Unclassified"),
        )
        groups.setdefault(key, []).append(rec)
    for items in groups.values():
        dated = []
        for rec in items:
            rec["tbf"] = None
            d = parse_day(rec.get("basic_start") or rec.get("created_on"))
            dated.append((d, rec))
        dated.sort(key=lambda x: x[0] or date.min)
        prev = None
        tbfs: list[float] = []
        for d, rec in dated:
            if prev and d:
                rec["tbf"] = (d - prev).days
                tbfs.append(rec["tbf"])
            if d:
                prev = d
        avg = round(sum(tbfs) / len(tbfs), 2) if tbfs else None
        months = round(avg / 31, 4) if avg else None
        for rec in items:
            rec["tbf_avg"] = avg
            rec["tbf_months"] = months
    return orders


def tbf_analysis(orders: list[dict], sort_field: str = "", failure_code: str = "") -> list[dict]:
    apply_tbf(orders)
    buckets: dict[tuple[str, str], list[dict]] = {}
    for rec in orders:
        sf = str(rec.get("sort_field") or rec.get("func_loc") or rec.get("equipment_no") or "")
        fc = str(rec.get("failure_code") or rec.get("failure_mode") or "Unclassified")
        if sort_field and sf != sort_field:
            continue
        if failure_code and fc != failure_code:
            continue
        buckets.setdefault((sf, fc), []).append(rec)
    out = []
    for (sf, fc), items in sorted(buckets.items()):
        items = sorted(items, key=lambda r: str(r.get("basic_start") or r.get("created_on") or ""))
        tbfs = [r["tbf"] for r in items if r.get("tbf") not in (None, "")]
        avg = round(sum(tbfs) / len(tbfs), 2) if tbfs else None
        out.append({
            "sort_field": sf,
            "failure_code": fc,
            "count": len(items),
            "tbf_avg": avg,
            "tbf_months": round(avg / 31, 4) if avg else None,
            "rows": items,
        })
    return out


def work_order_from_fmeca(rec: dict, order_no: str | None = None) -> dict:
    rec = decorate_fmeca(dict(rec), loc_labels())
    loc = rec.get("func_loc") or ""
    labels = loc_labels()
    return work_order_payload({
        "func_loc": loc,
        "loc_description": rec.get("equipment") or labels.get(loc, ""),
        "sort_field": loc,
        "asset_id": loc,
        "equipment_no": loc,
        "failure_mode": rec.get("failure_mode") or "",
        "failure_code": rec.get("mechanism") or rec.get("failure_mode") or "",
        "fm_ref": rec.get("fm_ref") or "",
        "fmeca_line": rec.get("line"),
        "description": rec.get("rec_task") or rec.get("failure_mode") or "",
        "tech_object_desc": rec.get("rec_task") or rec.get("failure_effect") or "",
        "generic_desc": rec.get("task_type") or "FMECA",
        "order_type": "PM02",
        "priority": "1" if str(rec.get("crit_class") or "").startswith("A") else "2",
        "review_status": "Proposed",
        "system_status": "CRTD",
        "hours": 0,
        "basic_start": TODAY.isoformat(),
    }, order_no or next_order_no())


@app.get("/api/work-orders")
@auth_required
def list_work_orders():
    return jsonify(live_orders())


@app.get("/api/work-orders/analysis")
@auth_required
def work_order_analysis():
    recs = [r for r in live_orders() if r.get("review_status") != "Disregarded"]
    return jsonify(tbf_analysis(
        recs,
        str(request.args.get("sort_field") or ""),
        str(request.args.get("failure_code") or ""),
    ))


@app.post("/api/work-orders/scan-fmeca")
@auth_required
def scan_fmeca_work_orders():
    b = request.get_json(silent=True) or {}
    group = str(b.get("group") or "equipment").lower()
    if group not in ("equipment", "line"):
        group = "equipment"
    labels = loc_labels()
    taken = taken_fmeca_lines()
    candidates = []
    for rec in rows(db().execute("SELECT * FROM fmeca ORDER BY line")):
        rec = decorate_fmeca(dict(rec), labels)
        line = rec.get("line")
        if line in taken:
            continue
        if not (str(rec.get("rec_task") or "").strip() or str(rec.get("failure_mode") or "").strip()):
            continue
        candidates.append(rec)
    buckets: dict[str, list[dict]] = {}
    for rec in candidates:
        if group == "line":
            key = f"line:{rec['line']}"
        else:
            key = str(rec.get("func_loc") or rec.get("equipment") or f"line:{rec['line']}")
        buckets.setdefault(key, []).append(rec)
    created = []
    for items in buckets.values():
        order_no = next_order_no()
        first = items[0]
        loc = first.get("func_loc") or ""
        header_task = first.get("rec_task") or first.get("failure_mode") or ""
        if len(items) > 1:
            header_task = f"{len(items)} FMECA activities — {first.get('equipment') or loc or 'equipment'}"
        data = work_order_payload({
            "func_loc": loc,
            "loc_description": first.get("equipment") or labels.get(loc, ""),
            "sort_field": loc or first.get("equipment") or "",
            "asset_id": loc,
            "equipment_no": loc,
            "failure_mode": first.get("failure_mode") or "",
            "failure_code": first.get("mechanism") or first.get("failure_mode") or "",
            "fm_ref": first.get("fm_ref") or "",
            "fmeca_line": first.get("line") if len(items) == 1 else None,
            "description": header_task,
            "tech_object_desc": header_task,
            "generic_desc": "FMECA scan",
            "order_type": "PM02",
            "priority": wo_priority_from_fmeca(items),
            "review_status": "Proposed",
            "system_status": "CRTD",
            "hours": 0,
            "basic_start": TODAY.isoformat(),
        }, order_no)
        insert_named(db(), "work_orders", data)
        for rec in items:
            insert_op(op_from_fmeca(rec, order_no))
        audit("work_order", order_no, "create", after={"from_fmeca_scan": [r.get("line") for r in items], "group": group})
        created.append(order_no)
    db().commit()
    return jsonify({
        "created": created,
        "orders": len(created),
        "lines": sum(len(v) for v in buckets.values()),
        "skipped": len(taken),
        "group": group,
        "work_orders": live_orders(),
    }), 201 if created else 200


@app.get("/api/work-orders/<order_no>")
@auth_required
def get_work_order(order_no):
    rec = db().execute("SELECT * FROM work_orders WHERE order_no=?", (order_no,)).fetchone()
    if not rec:
        return jsonify({"error": "not found"}), 404
    peers = live_orders()
    match = next((p for p in peers if p["order_no"] == order_no), decorate_wo(dict(rec)))
    sf = str(match.get("sort_field") or match.get("func_loc") or "")
    live = [p for p in peers if p.get("review_status") != "Disregarded"]
    return jsonify({
        "order": match,
        "ops": match.get("ops") or [],
        "analysis": tbf_analysis(live, sf),
    })


@app.post("/api/work-orders")
@auth_required
def create_work_order():
    b = request.get_json(force=True) or {}
    order_no = str(b.get("order_no") or next_order_no())
    if db().execute("SELECT 1 FROM work_orders WHERE order_no=?", (order_no,)).fetchone():
        return jsonify({"error": "order already exists"}), 400
    data = work_order_payload(b, order_no)
    insert_named(db(), "work_orders", data)
    if b.get("fmeca_line") not in (None, ""):
        fm = db().execute("SELECT * FROM fmeca WHERE line=?", (b.get("fmeca_line"),)).fetchone()
        if fm:
            insert_op(op_from_fmeca(dict(fm), order_no, "0010"))
    elif data.get("tech_object_desc") or data.get("failure_mode"):
        insert_op({
            "order_no": order_no,
            "op_no": "0010",
            "description": data.get("tech_object_desc") or data.get("description") or "",
            "hours": data.get("hours") or 0,
            "activity_type": data.get("activity_type") or "002",
            "fmeca_line": data.get("fmeca_line"),
            "failure_code": data.get("failure_code") or "",
            "failure_mode": data.get("failure_mode") or "",
            "fm_ref": data.get("fm_ref") or "",
            "rec_task": data.get("tech_object_desc") or "",
            "interval": "",
            "equip_condition": "",
        })
    audit("work_order", order_no, "create")
    db().commit()
    recs = live_orders()
    return jsonify(next(r for r in recs if r["order_no"] == order_no)), 201


@app.put("/api/work-orders/<order_no>")
@auth_required
def update_work_order(order_no):
    existing = db().execute("SELECT * FROM work_orders WHERE order_no=?", (order_no,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    b = request.get_json(force=True) or {}
    data = work_order_payload(b, order_no, dict(existing))
    update_named(db(), "work_orders", data, "order_no", order_no)
    audit("work_order", order_no, "update", before=dict(existing), after=data)
    db().commit()
    recs = live_orders()
    return jsonify(next(r for r in recs if r["order_no"] == order_no))


@app.post("/api/work-orders/<order_no>/review")
@auth_required
def review_work_order(order_no):
    existing = db().execute("SELECT * FROM work_orders WHERE order_no=?", (order_no,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    to = str((request.get_json(force=True) or {}).get("to") or "")
    if to not in ("Approved", "Disregarded", "Proposed"):
        return jsonify({"error": "Review must be Approved, Disregarded or Proposed"}), 400
    status = "REL" if to == "Approved" else "NMAT" if to == "Disregarded" else "CRTD"
    db().execute(
        "UPDATE work_orders SET review_status=?, system_status=? WHERE order_no=?",
        (to, status, order_no),
    )
    audit("work_order", order_no, "transition", to)
    db().commit()
    recs = live_orders()
    return jsonify(next(r for r in recs if r["order_no"] == order_no))


@app.post("/api/work-orders/<order_no>/ops")
@auth_required
def add_work_order_op(order_no):
    existing = db().execute("SELECT * FROM work_orders WHERE order_no=?", (order_no,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    b = request.get_json(force=True) or {}
    line = b.get("fmeca_line")
    if line not in (None, ""):
        fm = db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()
        if not fm:
            return jsonify({"error": "FMECA line not found"}), 404
        if int(line) in taken_fmeca_lines() and str(dict(existing).get("review_status") or "") == "Disregarded":
            pass
        data = op_from_fmeca(dict(fm), order_no)
    else:
        data = {
            "order_no": order_no,
            "op_no": b.get("op_no") or next_op_no(order_no),
            "description": b.get("description") or b.get("rec_task") or "",
            "hours": b.get("hours") or 0,
            "activity_type": b.get("activity_type") or "002",
            "fmeca_line": None,
            "failure_code": b.get("failure_code") or "",
            "failure_mode": b.get("failure_mode") or "",
            "fm_ref": b.get("fm_ref") or "",
            "rec_task": b.get("rec_task") or b.get("description") or "",
            "interval": b.get("interval") or "",
            "equip_condition": b.get("equip_condition") or "",
        }
    op = insert_op(data)
    audit("work_order", order_no, "update", after={"add_op": op})
    db().commit()
    recs = live_orders()
    return jsonify(next(r for r in recs if r["order_no"] == order_no)), 201


@app.delete("/api/work-orders/<order_no>/ops/<int:op_id>")
@auth_required
def delete_work_order_op(order_no, op_id):
    db().execute("DELETE FROM work_order_ops WHERE id=? AND order_no=?", (op_id, order_no))
    audit("work_order", order_no, "update", after={"delete_op": op_id})
    db().commit()
    recs = live_orders()
    hit = next((r for r in recs if r["order_no"] == order_no), None)
    return jsonify(hit or {"ok": True})


@app.delete("/api/work-orders/<order_no>")
@auth_required
def delete_work_order(order_no):
    db().execute("DELETE FROM work_order_ops WHERE order_no=?", (order_no,))
    db().execute("DELETE FROM work_orders WHERE order_no=?", (order_no,))
    audit("work_order", order_no, "delete")
    db().commit()
    return jsonify({"ok": True})


@app.post("/api/fmeca/<int:line>/work-order")
@auth_required
def fmeca_raise_work_order(line):
    rec = db().execute("SELECT * FROM fmeca WHERE line=?", (line,)).fetchone()
    if not rec:
        return jsonify({"error": "not found"}), 404
    if line in taken_fmeca_lines():
        recs = live_orders()
        hit = next((r for r in recs if r.get("fmeca_line") == line or any(o.get("fmeca_line") == line for o in r.get("ops") or [])), None)
        if hit:
            return jsonify(hit)
    data = work_order_from_fmeca(dict(rec))
    insert_named(db(), "work_orders", data)
    insert_op(op_from_fmeca(dict(rec), data["order_no"], "0010"))
    audit("work_order", data["order_no"], "create", after={"from_fmeca": line})
    db().commit()
    recs = live_orders()
    return jsonify(next(r for r in recs if r["order_no"] == data["order_no"])), 201


@app.post("/api/actions")
@auth_required
def create_action():
    b = request.get_json(force=True)
    aid = b.get("action_id") or next_id("actions", "action_id", "A-")
    db().execute(
        "INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            aid, b.get("source_type") or "Other", b.get("source_ref") or "",
            b.get("func_loc") or "", b.get("description") or "", b.get("category") or "Maintenance",
            b.get("priority") or "P2", b.get("owner") or g.user["name"],
            b.get("raised_date") or TODAY.isoformat(), b.get("due_date") or TODAY.isoformat(),
            b.get("status") or "Open", float(b.get("pct_complete") or 0),
            b.get("evidence") or "", b.get("closed_date"),
        ),
    )
    audit("action", aid, "create")
    db().commit()
    return jsonify(decorate_action(dict(db().execute("SELECT * FROM actions WHERE action_id=?", (aid,)).fetchone()))), 201


@app.put("/api/actions/<aid>")
@auth_required
def update_action(aid):
    b = request.get_json(force=True)
    existing = dict(db().execute("SELECT * FROM actions WHERE action_id=?", (aid,)).fetchone() or {})
    if not existing:
        return jsonify({"error": "not found"}), 404
    before = dict(existing)
    existing.update(b)
    db().execute(
        """UPDATE actions SET source_type=?, source_ref=?, func_loc=?, description=?, category=?,
           priority=?, owner=?, raised_date=?, due_date=?, status=?, pct_complete=?, evidence=?,
           closed_date=? WHERE action_id=?""",
        (
            existing.get("source_type"), existing.get("source_ref"), existing.get("func_loc"),
            existing.get("description"), existing.get("category"), existing.get("priority"),
            existing.get("owner"), existing.get("raised_date"), existing.get("due_date"),
            existing.get("status"), existing.get("pct_complete"), existing.get("evidence"),
            existing.get("closed_date"), aid,
        ),
    )
    audit("action", aid, "update", before=before, after=existing)
    db().commit()
    return jsonify(decorate_action(dict(db().execute("SELECT * FROM actions WHERE action_id=?", (aid,)).fetchone())))


@app.delete("/api/actions/<aid>")
@auth_required
def delete_action(aid):
    db().execute("DELETE FROM actions WHERE action_id=?", (aid,))
    audit("action", aid, "delete")
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/inspections")
@auth_required
def list_insp():
    return jsonify(rows(db().execute("SELECT * FROM inspection_lines ORDER BY no")))


@app.put("/api/inspections/<int:no>")
@auth_required
def update_insp(no):
    b = request.get_json(force=True)
    existing = dict(db().execute("SELECT * FROM inspection_lines WHERE no=?", (no,)).fetchone() or {})
    if not existing:
        return jsonify({"error": "not found"}), 404
    before = dict(existing)
    existing.update(b)
    reading = existing.get("reading")
    result = existing.get("result")
    mn, mx = existing.get("min_val"), existing.get("max_val")
    if reading not in (None, "") and mn is not None and mx is not None:
        try:
            rv = float(reading)
            result = "Pass" if float(mn) <= rv <= float(mx) else "Fail"
            existing["reading"] = rv
        except (TypeError, ValueError):
            pass
    if result == "Fail" and not existing.get("action_raised"):
        aid = next_id("actions", "action_id", "A-")
        db().execute(
            "INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                aid, "Inspection", f"INS-{no}", existing.get("func_loc"),
                existing.get("comment") or f"Failed: {existing.get('checkpoint')}",
                "Maintenance", "P2", g.user["name"], TODAY.isoformat(),
                (TODAY + timedelta(days=7)).isoformat(), "Open", 0, "", None,
            ),
        )
        existing["action_raised"] = aid
    db().execute(
        """UPDATE inspection_lines SET task_id=?, func_loc=?, checkpoint=?, method=?, criteria=?,
           unit=?, min_val=?, max_val=?, reading=?, result=?, photo_req=?, comment=?, action_raised=?
           WHERE no=?""",
        (
            existing.get("task_id"), existing.get("func_loc"), existing.get("checkpoint"),
            existing.get("method"), existing.get("criteria"), existing.get("unit"),
            existing.get("min_val"), existing.get("max_val"), existing.get("reading"),
            result, existing.get("photo_req"), existing.get("comment"),
            existing.get("action_raised"), no,
        ),
    )
    audit("inspection", str(no), "update", before=before, after={**existing, "result": result})
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM inspection_lines WHERE no=?", (no,)).fetchone()))


@app.post("/api/inspections")
@auth_required
def create_insp():
    b = request.get_json(force=True)
    nxt = db().execute("SELECT COALESCE(MAX(no),0)+1 n FROM inspection_lines").fetchone()["n"]
    db().execute(
        "INSERT INTO inspection_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            nxt, b.get("task_id") or "", b.get("func_loc") or "", b.get("checkpoint") or "",
            b.get("method") or "Visual", b.get("criteria") or "", b.get("unit") or "-",
            b.get("min_val"), b.get("max_val"), b.get("reading"), b.get("result") or "",
            b.get("photo_req") or "No", b.get("comment") or "", b.get("action_raised") or "",
        ),
    )
    audit("inspection", str(nxt), "create")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM inspection_lines WHERE no=?", (nxt,)).fetchone())), 201


@app.delete("/api/inspections/<int:no>")
@auth_required
def delete_insp(no):
    db().execute("DELETE FROM inspection_lines WHERE no=?", (no,))
    audit("inspection", str(no), "delete")
    db().commit()
    return jsonify({"ok": True})


def readiness_rollup():
    items = rows(db().execute("SELECT * FROM readiness ORDER BY element_id"))
    for e in items:
        e["weighted"] = (e["weight"] or 0) * (e["pct_complete"] or 0)
        e["rag"] = rag(e["pct_complete"] or 0)
    by_cat: dict[str, list] = {}
    by_gate: dict[str, list] = {}
    for e in items:
        by_cat.setdefault(e["category"], []).append(e)
        by_gate.setdefault(e["gate"], []).append(e)

    def roll(group):
        w = sum(x["weight"] or 0 for x in group) or 1
        s = sum((x["weight"] or 0) * (x["pct_complete"] or 0) for x in group)
        p = s / w
        return {"elements": len(group), "weight": w, "score": round(s, 2), "pct": p, "rag": rag(p)}

    cats = [{"category": k, **roll(v)} for k, v in by_cat.items()]
    gates = [{"gate": k, **roll(v)} for k, v in by_gate.items()]
    overall = roll(items)
    return {"elements": items, "categories": cats, "gates": gates, "overall": overall}


@app.get("/api/readiness")
@auth_required
def list_readiness():
    return jsonify(readiness_rollup())


@app.put("/api/readiness/<eid>")
@auth_required
def update_readiness(eid):
    b = request.get_json(force=True)
    existing = dict(db().execute("SELECT * FROM readiness WHERE element_id=?", (eid,)).fetchone() or {})
    if not existing:
        return jsonify({"error": "not found"}), 404
    before = dict(existing)
    existing.update(b)
    db().execute(
        """UPDATE readiness SET category=?, description=?, evidence=?, gate=?, accountable=?,
           weight=?, pct_complete=?, action_ref=? WHERE element_id=?""",
        (
            existing.get("category"), existing.get("description"), existing.get("evidence"),
            existing.get("gate"), existing.get("accountable"), existing.get("weight"),
            existing.get("pct_complete"), existing.get("action_ref"), eid,
        ),
    )
    audit("readiness", eid, "update", before=before, after=existing)
    db().commit()
    return jsonify(readiness_rollup())


@app.post("/api/readiness")
@auth_required
def create_readiness():
    b = request.get_json(force=True)
    eid = b.get("element_id") or next_id("readiness", "element_id", "RD-")
    db().execute(
        "INSERT INTO readiness VALUES (?,?,?,?,?,?,?,?,?)",
        (
            eid, b.get("category") or "", b.get("description") or "", b.get("evidence") or "",
            b.get("gate") or "G4 Handover", b.get("accountable") or g.user["name"],
            int(b.get("weight") or 3), float(b.get("pct_complete") or 0), b.get("action_ref"),
        ),
    )
    audit("readiness", eid, "create")
    db().commit()
    return jsonify(readiness_rollup()), 201


def crud_list(table, order):
    @auth_required
    def fn():
        return jsonify(rows(db().execute(f"SELECT * FROM {table} ORDER BY {order}")))
    fn.__name__ = f"list_{table}"
    return fn


def crud_put(table, pk, fields, entity):
    @auth_required
    def fn(rid):
        b = request.get_json(force=True)
        existing = dict(db().execute(f"SELECT * FROM {table} WHERE {pk}=?", (rid,)).fetchone() or {})
        if not existing:
            return jsonify({"error": "not found"}), 404
        before = dict(existing)
        existing.update(b)
        sets = ", ".join(f"{f}=?" for f in fields)
        db().execute(
            f"UPDATE {table} SET {sets} WHERE {pk}=?",
            [existing.get(f) for f in fields] + [rid],
        )
        audit(entity, rid, "update", before=before, after=existing)
        db().commit()
        return jsonify(dict(db().execute(f"SELECT * FROM {table} WHERE {pk}=?", (rid,)).fetchone()))
    fn.__name__ = f"put_{table}"
    return fn


def crud_delete(table, pk, entity):
    @auth_required
    def fn(rid):
        db().execute(f"DELETE FROM {table} WHERE {pk}=?", (rid,))
        audit(entity, rid, "delete")
        db().commit()
        return jsonify({"ok": True})
    fn.__name__ = f"del_{table}"
    return fn


app.add_url_rule("/api/punches", view_func=crud_list("punches", "punch_id"), methods=["GET"])
app.add_url_rule("/api/punches/<rid>", view_func=crud_put("punches", "punch_id", ["system", "discipline", "class", "description", "raised_by", "owner", "due_date", "status"], "punch"), methods=["PUT"])
app.add_url_rule("/api/punches/<rid>", view_func=crud_delete("punches", "punch_id", "punch"), methods=["DELETE"])

app.add_url_rule("/api/spares", view_func=crud_list("spares", "material_id"), methods=["GET"])
app.add_url_rule("/api/spares/<rid>", view_func=crud_put("spares", "material_id", ["description", "asset_id", "criticality", "min_qty", "stock_qty", "insurance", "lead_days", "bin_loc"], "spare"), methods=["PUT"])
app.add_url_rule("/api/spares/<rid>", view_func=crud_delete("spares", "material_id", "spare"), methods=["DELETE"])

app.add_url_rule("/api/documents", view_func=crud_list("documents", "doc_id"), methods=["GET"])
app.add_url_rule("/api/documents/<rid>", view_func=crud_put("documents", "doc_id", ["title", "type", "asset_id", "discipline", "status", "owner", "received"], "document"), methods=["PUT"])

app.add_url_rule("/api/training", view_func=crud_list("training", "record_id"), methods=["GET"])
app.add_url_rule("/api/training/<rid>", view_func=crud_put("training", "record_id", ["person", "position", "competency", "required", "status", "assessor", "date_done"], "training"), methods=["PUT"])
app.add_url_rule("/api/training/<rid>", view_func=crud_delete("training", "record_id", "training"), methods=["DELETE"])


@app.post("/api/punches")
@auth_required
def create_punch():
    b = request.get_json(force=True)
    pid = b.get("punch_id") or next_id("punches", "punch_id", "PN-")
    db().execute(
        "INSERT INTO punches VALUES (?,?,?,?,?,?,?,?,?)",
        (
            pid, b.get("system") or "", b.get("discipline") or "", b.get("class") or "B",
            b.get("description") or "", b.get("raised_by") or g.user["name"],
            b.get("owner") or "", b.get("due_date") or TODAY.isoformat(), b.get("status") or "Open",
        ),
    )
    audit("punch", pid, "create")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM punches WHERE punch_id=?", (pid,)).fetchone())), 201


@app.post("/api/spares")
@auth_required
def create_spare():
    b = request.get_json(force=True)
    mid = b.get("material_id") or next_id("spares", "material_id", "SP-")
    db().execute(
        "INSERT INTO spares VALUES (?,?,?,?,?,?,?,?,?)",
        (
            mid, b.get("description") or "", b.get("asset_id") or "", b.get("criticality") or "B",
            int(b.get("min_qty") or 1), int(b.get("stock_qty") or 0), b.get("insurance") or "No",
            int(b.get("lead_days") or 30), b.get("bin_loc") or "",
        ),
    )
    audit("spare", mid, "create")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM spares WHERE material_id=?", (mid,)).fetchone())), 201


@app.post("/api/documents")
@auth_required
def create_doc():
    b = request.get_json(force=True)
    did = b.get("doc_id") or next_id("documents", "doc_id", "DOC-")
    db().execute(
        """INSERT INTO documents(doc_id, title, type, asset_id, discipline, status, owner, received)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            did, b.get("title") or "", b.get("type") or "Manual", b.get("asset_id") or "",
            b.get("discipline") or "", b.get("status") or "Missing", b.get("owner") or "",
            b.get("received") or "No",
        ),
    )
    audit("document", did, "create")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM documents WHERE doc_id=?", (did,)).fetchone())), 201


@app.post("/api/documents/<did>/file")
@auth_required
def upload_document_file(did):
    rec = db().execute("SELECT * FROM documents WHERE doc_id=?", (did,)).fetchone()
    if not rec:
        return jsonify({"error": "not found"}), 404
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Choose a file to store"}), 400
    safe = secure_filename(f.filename) or "document"
    stored = f"{did}-{secrets.token_hex(8)}-{safe}"
    payload = f.read()
    stored_ref = storage.save_bytes(current_project_id(), stored, payload, f.mimetype or "application/octet-stream")
    old = rec["stored_name"] if "stored_name" in rec.keys() else None
    if old:
        storage.delete_bytes(current_project_id(), old)
    db().execute(
        "UPDATE documents SET file_name=?, file_mime=?, stored_name=?, received=?, status=? WHERE doc_id=?",
        (safe, f.mimetype or "application/octet-stream", stored_ref, "Yes", rec["status"] if rec["status"] not in ("Missing", "") else "Issued", did),
    )
    audit("document", did, "update", detail=f"file:{safe}")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM documents WHERE doc_id=?", (did,)).fetchone()))


@app.get("/api/documents/<did>/file")
@auth_required
def open_document_file(did):
    rec = db().execute("SELECT * FROM documents WHERE doc_id=?", (did,)).fetchone()
    if not rec or not rec["stored_name"]:
        return jsonify({"error": "No file stored for this document"}), 404
    try:
        payload = storage.read_bytes(current_project_id(), rec["stored_name"])
    except FileNotFoundError:
        return jsonify({"error": "File is missing from disk"}), 404
    name = rec["file_name"] or Path(rec["stored_name"]).name
    mime = rec["file_mime"] or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime == "application/octet-stream":
        mime = mimetypes.guess_type(name)[0] or mime
    resp = Response(payload, mimetype=mime)
    resp.headers["Content-Disposition"] = f'inline; filename="{name}"'
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.delete("/api/documents/<did>")
@auth_required
def delete_doc(did):
    rec = db().execute("SELECT * FROM documents WHERE doc_id=?", (did,)).fetchone()
    if rec and rec["stored_name"]:
        storage.delete_bytes(current_project_id(), rec["stored_name"])
    db().execute("DELETE FROM documents WHERE doc_id=?", (did,))
    audit("document", did, "delete")
    db().commit()
    return jsonify({"ok": True})


@app.post("/api/training")
@auth_required
def create_train():
    b = request.get_json(force=True)
    rid = b.get("record_id") or next_id("training", "record_id", "TR-")
    db().execute(
        "INSERT INTO training VALUES (?,?,?,?,?,?,?,?)",
        (
            rid, b.get("person") or "", b.get("position") or "", b.get("competency") or "",
            b.get("required") or "Yes", b.get("status") or "Gap", b.get("assessor") or "",
            b.get("date_done"),
        ),
    )
    audit("training", rid, "create")
    db().commit()
    return jsonify(dict(db().execute("SELECT * FROM training WHERE record_id=?", (rid,)).fetchone())), 201


@app.get("/api/users")
@admin_required
def list_users():
    return jsonify([public_user(r, with_projects=True) for r in rows(gdb().execute("SELECT * FROM users ORDER BY name"))])


@app.post("/api/users")
@admin_required
def create_user():
    body = request.get_json(force=True) or {}
    name = (body.get("name") or "").strip()
    email = (body.get("email") or "").strip().lower()
    password = (body.get("password") or "").strip() or gen_password()
    role = body.get("role") or "Operator / Artisan"
    if role not in ROLES:
        role = "Operator / Artisan"
    if not name or not email:
        return jsonify({"error": "Name and email are required"}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400
    if email == ADMIN_EMAIL or name.lower() == ADMIN_USER.lower():
        return jsonify({"error": "That account is reserved for the built-in Admin"}), 409
    try:
        cur = gdb().execute(
            "INSERT INTO users(name,email,password_hash,role,created_at) VALUES (?,?,?,?,?)",
            (name, email, hash_pw(password), role, datetime.utcnow().isoformat(timespec="seconds")),
        )
    except sqlite3.IntegrityError:
        return jsonify({"error": "An account with that email already exists"}), 409
    user = dict(gdb().execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone())
    set_user_projects(user["id"], body.get("project_ids") or [], g.user.get("name") or "")
    audit("user", str(user["id"]), "create", user["email"])
    gdb().commit()
    out = public_user(user, with_projects=True)
    out["password"] = password
    return jsonify(out), 201


@app.put("/api/users/<int:uid>")
@admin_required
def update_user(uid):
    rec = gdb().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not rec:
        return jsonify({"error": "User not found"}), 404
    b = request.get_json(force=True) or {}
    reserved = str(rec["email"]).lower() == ADMIN_EMAIL
    role = b.get("role", rec["role"])
    if role not in ROLES:
        return jsonify({"error": "Unknown role"}), 400
    if reserved and role != "System Admin":
        return jsonify({"error": "The built-in Admin role cannot be changed"}), 403
    before = dict(rec)
    password = (b.get("password") or "").strip()
    if password:
        if len(password) < 8:
            return jsonify({"error": "Password must be at least 8 characters"}), 400
        gdb().execute("UPDATE users SET role=?, password_hash=? WHERE id=?", (role, hash_pw(password), uid))
        if uid != g.user["id"]:
            gdb().execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    else:
        gdb().execute("UPDATE users SET role=? WHERE id=?", (role, uid))
    after = dict(gdb().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
    if "project_ids" in b:
        set_user_projects(uid, b.get("project_ids") or [], g.user.get("name") or "")
    audit("user", str(uid), "update", before={"role": before.get("role")}, after={"role": after.get("role")})
    gdb().commit()
    out = public_user(after, with_projects=True)
    if password:
        out["password"] = password
    return jsonify(out)


@app.delete("/api/users/<int:uid>")
@admin_required
def delete_user(uid):
    rec = gdb().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not rec:
        return jsonify({"error": "User not found"}), 404
    if str(rec["email"]).lower() == ADMIN_EMAIL:
        return jsonify({"error": "The built-in Admin account cannot be deleted"}), 403
    if rec["id"] == g.user["id"]:
        return jsonify({"error": "You cannot delete your own account"}), 403
    gdb().execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    gdb().execute("DELETE FROM project_members WHERE user_id=?", (uid,))
    gdb().execute("DELETE FROM users WHERE id=?", (uid,))
    audit("user", str(uid), "delete", rec["email"])
    gdb().commit()
    return jsonify({"ok": True})


@app.get("/api/library")
@auth_required
def library():
    kind = request.args.get("kind") or ""
    klass = (request.args.get("class") or "").strip()
    q = (request.args.get("q") or "").strip().lower()
    mechanism = (request.args.get("mechanism") or "").strip()
    kinds = [kind] if kind in LIB_KINDS else list(LIB_KINDS)
    out: dict[str, list] = {}
    for k in kinds:
        items = [lib_row(r) for r in rows(gdb().execute("SELECT * FROM library_rows WHERE kind=? ORDER BY id", (k,)))]
        if klass:
            items = [r for r in items if str(r.get("Equipment class") or "") == klass]
        if mechanism:
            key = "Mechanism" if k == "failureModes" else "Failure mechanism"
            items = [r for r in items if str(r.get(key) or "") == mechanism]
        if q:
            items = [r for r in items if q in json.dumps(r, default=str).lower()]
        out[k] = items
    classes = sorted({str(r.get("Equipment class")) for r in out.get("equipment") or [lib_row(x) for x in rows(gdb().execute("SELECT * FROM library_rows WHERE kind='equipment'"))] if r.get("Equipment class")})
    mechs = sorted({str(r.get("Mechanism") or r.get("Failure mechanism")) for batch in out.values() for r in batch if r.get("Mechanism") or r.get("Failure mechanism")})
    return jsonify({"kinds": LIB_KINDS, "classes": classes, "mechanisms": mechs, **out})


@app.post("/api/library/<kind>")
@auth_required
def library_create(kind):
    if kind not in LIB_KINDS:
        return jsonify({"error": "Unknown library"}), 404
    spec = LIB_KINDS[kind]
    b = request.get_json(force=True) or {}
    rid = str(b.get("row_id") or b.get(spec["id"]) or next_lib_id(kind)).strip()
    b[spec["id"]] = b.get(spec["id"]) or rid
    if kind == "failureModes":
        s, o, d = int(b.get("S") or 3), int(b.get("O") or 3), int(b.get("D") or 3)
        b["S"], b["O"], b["D"] = s, o, d
        b["RPN"] = s * o * d
        b["Class"] = class_from_rpn(s, o, b["RPN"])
    try:
        cur = gdb().execute(
            "INSERT INTO library_rows(kind, row_id, payload) VALUES (?,?,?)",
            (kind, rid, json.dumps(b, default=str)),
        )
    except sqlite3.IntegrityError:
        return jsonify({"error": "That library ID already exists"}), 409
    audit("library", f"{kind}:{rid}", "create")
    gdb().commit()
    rec = gdb().execute("SELECT * FROM library_rows WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(lib_row(rec)), 201


@app.put("/api/library/<kind>/<int:lid>")
@auth_required
def library_update(kind, lid):
    if kind not in LIB_KINDS:
        return jsonify({"error": "Unknown library"}), 404
    existing = gdb().execute("SELECT * FROM library_rows WHERE id=? AND kind=?", (lid, kind)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    before = lib_row(existing)
    b = request.get_json(force=True) or {}
    merged = {k: v for k, v in before.items() if k not in ("id",)}
    merged.update({k: v for k, v in b.items() if k not in ("id",)})
    if kind == "failureModes":
        s, o, d = int(merged.get("S") or 0), int(merged.get("O") or 0), int(merged.get("D") or 0)
        merged["RPN"] = s * o * d
        merged["Class"] = class_from_rpn(s, o, merged["RPN"])
    spec = LIB_KINDS[kind]
    rid = str(merged.get("row_id") or merged.get(spec["id"]) or before["row_id"])
    merged["row_id"] = rid
    merged[spec["id"]] = merged.get(spec["id"]) or rid
    gdb().execute(
        "UPDATE library_rows SET row_id=?, payload=? WHERE id=?",
        (rid, json.dumps({k: v for k, v in merged.items() if k != "row_id"}, default=str), lid),
    )
    after = lib_row(gdb().execute("SELECT * FROM library_rows WHERE id=?", (lid,)).fetchone())
    audit("library", f"{kind}:{rid}", "update", before=before, after=after)
    gdb().commit()
    return jsonify(after)


@app.delete("/api/library/<kind>/<int:lid>")
@auth_required
def library_delete(kind, lid):
    rec = gdb().execute("SELECT * FROM library_rows WHERE id=? AND kind=?", (lid, kind)).fetchone()
    if rec:
        audit("library", f"{kind}:{rec['row_id']}", "delete")
        gdb().execute("DELETE FROM library_rows WHERE id=?", (lid,))
        gdb().commit()
    return jsonify({"ok": True})


@app.get("/api/library.csv")
@auth_required
def library_csv():
    kind = request.args.get("kind") or "failureModes"
    if kind not in LIB_KINDS:
        return jsonify({"error": "Unknown library"}), 404
    items = [lib_row(r) for r in rows(gdb().execute("SELECT * FROM library_rows WHERE kind=? ORDER BY id", (kind,)))]
    klass = (request.args.get("class") or "").strip()
    q = (request.args.get("q") or "").strip().lower()
    if klass:
        items = [r for r in items if str(r.get("Equipment class") or "") == klass]
    if q:
        items = [r for r in items if q in json.dumps(r, default=str).lower()]
    keys = []
    for r in items:
        for k in r:
            if k not in keys and k != "id":
                keys.append(k)
    def cell(v):
        s = "" if v is None else str(v)
        return '"' + s.replace('"', '""') + '"'
    lines = [",".join(cell(k) for k in keys)]
    for r in items:
        lines.append(",".join(cell(r.get(k)) for k in keys))
    name = f"ors-library-{kind}.csv"
    return Response("\ufeff" + "\n".join(lines), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})


@app.get("/api/spec")
@auth_required
def spec():
    m = load_matrix()
    return jsonify({
        "modules": m["modules"],
        "dataModel": m["dataModel"],
        "traceability": m["traceability"],
        "goldenThread": m.get("goldenThread"),
        "scoring": m["scoring"],
        "rcm": m["rcm"],
        "kpis": m["kpis"],
        "roles": m["roles"],
        "workflows": m["workflows"],
        "backlog": m["backlog"],
        "meta": m["meta"],
    })


@app.get("/api/dashboard")
@auth_required
def dashboard():
    rd = readiness_rollup()
    actions = [decorate_action(r) for r in rows(db().execute("SELECT * FROM actions"))]
    fm = [decorate_fmeca(r) for r in rows(db().execute("SELECT * FROM fmeca"))]
    tasks = rows(db().execute("SELECT * FROM tasks"))
    insp = rows(db().execute("SELECT * FROM inspection_lines"))
    punches = rows(db().execute("SELECT * FROM punches"))
    spares = rows(db().execute("SELECT * FROM spares"))
    ab = [f for f in fm if str(f["crit_class"]).startswith(("A", "B"))]
    return jsonify({
        "readiness": rd,
        "p1_open": sum(1 for a in actions if a["priority"] == "P1" and a["status"] not in ("Closed", "Cancelled")),
        "overdue": sum(1 for a in actions if a["ageing"] == "OVERDUE"),
        "fmeca_ab": len(ab),
        "fmeca_ab_covered": sum(1 for f in ab if f.get("rec_task")),
        "tasks": len(tasks),
        "tasks_cmms": sum(1 for t in tasks if t.get("cmms_ref")),
        "insp_fail": sum(1 for i in insp if i.get("result") == "Fail"),
        "insp_total": len(insp),
        "punch_a_open": sum(1 for p in punches if p["class"] == "A" and p["status"] != "Closed"),
        "spares_gap": sum(1 for s in spares if (s["stock_qty"] or 0) < (s["min_qty"] or 0)),
        "actions": actions,
        "kpis": load_matrix()["kpis"],
    })


def decode_detail(raw: str | None) -> dict:
    if not raw:
        return {"note": "", "diff": {}}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            data.setdefault("note", "")
            data.setdefault("diff", {})
            return data
    except (TypeError, json.JSONDecodeError):
        pass
    return {"note": raw, "diff": {}}


def audit_query():
    q = (request.args.get("q") or "").strip().lower()
    entity = (request.args.get("entity") or "").strip()
    action = (request.args.get("action") or "").strip()
    user_q = (request.args.get("user") or "").strip().lower()
    since = (request.args.get("from") or "").strip()
    until = (request.args.get("to") or "").strip()
    try:
        limit = min(int(request.args.get("limit") or 500), 2000)
    except ValueError:
        limit = 500
    sql = "SELECT * FROM audit_log WHERE 1=1"
    args: list = []
    if entity:
        sql += " AND entity = ?"
        args.append(entity)
    if action:
        sql += " AND action = ?"
        args.append(action)
    if since:
        sql += " AND at >= ?"
        args.append(since)
    if until:
        sql += " AND at <= ?"
        args.append(until if "T" in until else until + "T23:59:59Z")
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    users_by_id = {u["id"]: u for u in rows(gdb().execute("SELECT id, name, email, role FROM users"))}
    items = []
    for r in rows(db().execute(sql, args)):
        u = users_by_id.get(r.get("user_id")) or {}
        who = r.get("user_name") or u.get("name") or "system"
        email = u.get("email") or ""
        blob = decode_detail(r.get("detail"))
        hay = " ".join(str(x or "") for x in (who, email, r.get("entity"), r.get("record_id"), r.get("action"), r.get("detail"), r.get("ip"))).lower()
        if q and q not in hay:
            continue
        if user_q and user_q not in who.lower() and user_q not in email.lower():
            continue
        r["who"] = who
        r["email"] = email
        r["role"] = u.get("role") or ""
        r["changes"] = blob.get("diff") or {}
        r["note"] = blob.get("note") or ""
        items.append(r)
    return items


@app.get("/api/audit")
@auth_required
def audit_list():
    items = audit_query()
    today = ops.now().strftime("%Y-%m-%d")
    return jsonify({
        "items": items,
        "stats": {
            "shown": len(items),
            "today": sum(1 for r in items if str(r.get("at") or "").startswith(today)),
            "users": len({r["who"] for r in items}),
            "failed_logins": sum(1 for r in items if r.get("action") == "login_failed"),
        },
    })


@app.get("/api/audit.csv")
@auth_required
def audit_csv():
    items = audit_query()
    lines = ["when,user,email,role,entity,record,action,changes,ip"]
    for r in items:
        ch = "; ".join(f"{k}: {v.get('from')} → {v.get('to')}" for k, v in (r.get("changes") or {}).items())
        def cell(v):
            s = str(v or "").replace('"', '""')
            return f'"{s}"'
        lines.append(",".join(cell(r.get(k)) for k in ("at", "who", "email", "role", "entity", "record_id", "action")) + f",{cell(ch)},{cell(r.get('ip'))}")
    return Response("\n".join(lines), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=ors-change-log.csv"})


@app.get("/api/ops/status")
@auth_required
def ops_status():
    settings = ops.get_settings(db())
    return jsonify({
        "now": ops.now_iso(),
        "sntp": {
            "enabled": settings["sntp"]["enabled"],
            "host": settings["sntp"]["host"],
            "port": settings["sntp"]["port"],
            "last_at": settings.get("last_sntp_at"),
            "status": settings.get("last_sntp_status") or "never",
            "offset_ms": settings.get("sntp_offset_ms") or 0,
        },
        "backup": {
            "enabled": settings["backup"]["enabled"],
            "interval": settings["backup"]["interval"],
            "hour": settings["backup"]["hour"],
            "last_at": settings.get("last_backup_at"),
            "files": len(ops.list_backups()),
        },
        "mail": {
            "host": settings["smtp"]["host"] or "",
            "to": settings["smtp"]["to"] or "",
            "queued": db().execute("SELECT COUNT(*) n FROM mail_outbox WHERE status IN ('queued','error')").fetchone()["n"],
        },
    })


@app.get("/api/ops/settings")
@auth_required
def ops_settings_get():
    return jsonify(ops.public_settings(ops.get_settings(db())))


@app.put("/api/ops/settings")
@admin_required
def ops_settings_put():
    body = request.get_json(force=True) or {}
    current = ops.get_settings(db())
    incoming_pw = (body.get("smtp") or {}).get("password")
    if incoming_pw in ("", "••••••••", None):
        if "smtp" not in body:
            body["smtp"] = {}
        body["smtp"]["password"] = current["smtp"].get("password") or ""
    merged = ops.save_settings(db(), {**current, **body, "smtp": {**current["smtp"], **(body.get("smtp") or {})}, "backup": {**current["backup"], **(body.get("backup") or {})}, "notify": {**current["notify"], **(body.get("notify") or {})}, "sntp": {**current["sntp"], **(body.get("sntp") or {})}})
    audit("settings", "ops", "update")
    db().commit()
    return jsonify(ops.public_settings(merged))


@app.post("/api/ops/sntp/sync")
@admin_required
def ops_sntp_sync():
    result = ops.sync_sntp(db())
    audit("sntp", result.get("host") or "sntp", "sync", json.dumps(result, default=str))
    db().commit()
    return jsonify(result)


@app.post("/api/ops/backup")
@admin_required
def ops_backup_now():
    result = ops.run_backup(db(), triggered_by=g.user["name"])
    audit("backup", result.get("filename") or "", "create")
    db().commit()
    return jsonify(result)


@app.get("/api/ops/backups")
@auth_required
def ops_backups():
    return jsonify({"files": ops.list_backups(), "log": rows(db().execute("SELECT * FROM backup_log ORDER BY id DESC LIMIT 50"))})


@app.post("/api/ops/backup/restore")
@admin_required
def ops_restore():
    body = request.get_json(force=True) or {}
    name = body.get("filename") or ""
    result = ops.restore_backup(name)
    audit("backup", name, "restore")
    db().commit()
    return jsonify(result)


@app.get("/api/ops/mail")
@auth_required
def ops_mail():
    return jsonify(rows(db().execute("SELECT * FROM mail_outbox ORDER BY id DESC LIMIT 100")))


@app.post("/api/ops/mail/test")
@admin_required
def ops_mail_test():
    body = request.get_json(force=True) or {}
    to = body.get("to") or ops.get_settings(db())["smtp"].get("to")
    result = ops.queue_mail(
        db(),
        "test",
        "ORS test notification",
        f"Test message from Operational Readiness.\nTime (SNTP): {ops.now_iso()}\nSent by: {g.user['name']}",
        to_email=to,
    )
    audit("mail", str(result.get("id") or ""), "test", result.get("status") or "")
    db().commit()
    return jsonify(result)


@app.post("/api/ops/mail/digest")
@admin_required
def ops_mail_digest():
    result = ops.send_digest(db())
    audit("mail", "digest", "create")
    db().commit()
    return jsonify(result)


@app.get("/api/ops/log")
@auth_required
def ops_log():
    return jsonify(rows(db().execute("SELECT * FROM ops_log ORDER BY id DESC LIMIT 100")))


@app.get("/api/projects")
@auth_required
def list_projects():
    if is_system_admin(g.user):
        recs = rows(gdb().execute("SELECT * FROM projects WHERE status != 'Deleted' ORDER BY name"))
    else:
        recs = rows(
            gdb().execute(
                """SELECT p.* FROM projects p
                   JOIN project_members m ON m.project_id = p.id
                   WHERE m.user_id=? AND p.status != 'Deleted'
                   ORDER BY p.name""",
                (g.user["id"],),
            )
        )
    return jsonify([proj.public_project(r) for r in recs])


@app.post("/api/projects")
@admin_required
def create_project():
    body = request.get_json(force=True) or {}
    rec, err = create_project_record(body, g.user)
    if err:
        return err
    audit("project", str(rec["id"]), "create", rec["code"], user=g.user)
    gdb().commit()
    return jsonify(rec), 201


@app.get("/api/projects/<int:pid>")
@auth_required
def get_project(pid):
    rec, err = get_accessible_project(pid)
    if err:
        return err
    return jsonify(proj.public_project(rec))


@app.put("/api/projects/<int:pid>")
@admin_required
def update_project(pid):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found"}), 404
    b = request.get_json(force=True) or {}
    before = dict(rec)
    name = (b.get("name") or rec["name"]).strip()
    site = b.get("site") if "site" in b else rec["site"]
    description = b.get("description") if "description" in b else rec["description"]
    owner = b.get("owner") if "owner" in b else rec["owner"]
    status = b.get("status") if "status" in b else rec["status"]
    if status not in ("Active", "Archived"):
        status = rec["status"]
    gdb().execute(
        "UPDATE projects SET name=?, site=?, description=?, owner=?, status=? WHERE id=?",
        (name, site or "", description or "", owner or "", status, pid),
    )
    after = dict(gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone())
    audit("project", str(pid), "update", before=before, after=after, user=g.user)
    gdb().commit()
    return jsonify(proj.public_project(after))


@app.delete("/api/projects/<int:pid>")
@admin_required
def delete_project(pid):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found"}), 404
    gdb().execute("DELETE FROM project_members WHERE project_id=?", (pid,))
    gdb().execute("DELETE FROM projects WHERE id=?", (pid,))
    proj.delete_project_store(pid)
    audit("project", str(pid), "delete", rec["code"], user=g.user)
    gdb().commit()
    return jsonify({"ok": True})


@app.get("/api/projects/<int:pid>/members")
@auth_required
def list_project_members(pid):
    rec, err = get_accessible_project(pid)
    if err:
        return err
    return jsonify({"project": proj.public_project(rec, with_counts=False), "members": project_member_list(pid)})


@app.post("/api/projects/<int:pid>/members")
@admin_required
def add_project_member(pid):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found"}), 404
    body = request.get_json(force=True) or {}
    uid = body.get("user_id")
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return jsonify({"error": "user_id is required"}), 400
    person = gdb().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not person:
        return jsonify({"error": "User not found"}), 404
    grant_project(pid, uid, g.user.get("name") or "")
    audit("project", str(pid), "grant", person["email"], user=g.user)
    gdb().commit()
    return jsonify({"members": project_member_list(pid)}), 201


@app.delete("/api/projects/<int:pid>/members/<int:uid>")
@admin_required
def remove_project_member(pid, uid):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found"}), 404
    gdb().execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    audit("project", str(pid), "revoke", str(uid), user=g.user)
    gdb().commit()
    return jsonify({"members": project_member_list(pid)})


@app.post("/api/projects/<int:pid>/backup")
@auth_required
def backup_project(pid):
    rec, err = get_accessible_project(pid)
    if err:
        return err
    result = proj.write_backup(pid, rec, triggered_by=g.user["name"])
    audit("project-backup", str(pid), "create", result.get("filename") or "", user=g.user)
    gdb().commit()
    return jsonify({**result, "files": proj.list_backups(pid)})


@app.get("/api/projects/<int:pid>/backups")
@auth_required
def list_project_backups(pid):
    rec, err = get_accessible_project(pid)
    if err:
        return err
    return jsonify({"project": proj.public_project(rec, with_counts=False), "files": proj.list_backups(pid)})


@app.get("/api/projects/<int:pid>/backups/<filename>")
@auth_required
def download_project_backup(pid, filename):
    rec, err = get_accessible_project(pid)
    if err:
        return err
    try:
        path = proj.backup_file(pid, filename)
    except FileNotFoundError:
        return jsonify({"error": "Backup file not found"}), 404
    return send_file(path, as_attachment=True, download_name=path.name)


@app.post("/api/projects/<int:pid>/restore")
@admin_required
def restore_project(pid):
    rec = gdb().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not rec:
        return jsonify({"error": "Project not found"}), 404
    body = request.get_json(force=True) or {}
    name = body.get("filename") or ""
    try:
        result = proj.restore_backup(pid, name)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    audit("project-backup", str(pid), "restore", name, user=g.user)
    gdb().commit()
    return jsonify(result)


@app.route("/api/cron/ops", methods=["GET", "POST"])
def cron_ops():
    secret = (os.environ.get("CRON_SECRET") or "").strip()
    auth = request.headers.get("Authorization") or ""
    if not secret or auth != f"Bearer {secret}":
        return jsonify({"error": "Unauthorized"}), 401
    ops.tick(force=True)
    return jsonify({"ok": True, "ran_at": ops.now_iso()})


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def spa(path: str):
    if path.startswith("api/") or path == "api":
        return jsonify({"error": "Not found"}), 404
    if path and (DIST / path).is_file():
        return send_from_directory(DIST, path)
    index = DIST / "index.html"
    if index.is_file():
        return send_from_directory(DIST, "index.html")
    return jsonify({"service": "operational-readiness", "hint": "UI is not built yet"}), 200


if __name__ == "__main__":
    runtime.ensure_writable_dirs()
    with app.app_context():
        init()
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        ops.start_scheduler()
    app.run(host="127.0.0.1", port=8787, debug=True)
