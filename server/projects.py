"""Per-project SQLite files, document folders, and zip backups.

Users, library, scoring/spec and integration stay in the global database.
Operational registers live in data/projects/<id>/ors.sqlite.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import db as db_layer
import runtime
import storage

ROOT = Path(__file__).resolve().parents[1]
PROJECTS_DIR = runtime.projects_root()
FILES_ROOT = runtime.files_root()
BACKUP_ROOT = runtime.backups_root() / "projects"

OP_TABLES = [
    "assets",
    "fmeca",
    "tasks",
    "actions",
    "inspection_lines",
    "readiness",
    "punches",
    "spares",
    "documents",
    "training",
    "work_orders",
    "work_order_ops",
    "audit_log",
]

PROJECT_SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
  asset_id TEXT PRIMARY KEY,
  level TEXT,
  func_loc TEXT,
  description TEXT,
  parent_id TEXT,
  equip_class TEXT,
  oem_model TEXT,
  nameplate TEXT,
  status TEXT,
  criticality TEXT,
  commission_date TEXT
);
CREATE TABLE IF NOT EXISTS fmeca (
  line INTEGER PRIMARY KEY,
  func_loc TEXT,
  function TEXT,
  func_failure TEXT,
  failure_mode TEXT,
  mechanism TEXT,
  cause TEXT,
  effect_local TEXT,
  effect_plant TEXT,
  consequence_cat TEXT,
  controls TEXT,
  detection_method TEXT,
  severity INTEGER,
  occurrence INTEGER,
  detection INTEGER,
  rpn INTEGER,
  crit_class TEXT,
  rec_task TEXT,
  task_type TEXT,
  interval TEXT,
  owner TEXT,
  status TEXT,
  equipment TEXT,
  failure_effect TEXT,
  cons_h TEXT,
  cons_s TEXT,
  cons_e TEXT,
  cons_o TEXT,
  h1 TEXT,
  s1 TEXT,
  o1 TEXT,
  n1 TEXT,
  h2 TEXT,
  s2 TEXT,
  o2 TEXT,
  n2 TEXT,
  h3 TEXT,
  s3 TEXT,
  o3 TEXT,
  n3 TEXT,
  c1 TEXT,
  h4 TEXT,
  h5 TEXT,
  h6 TEXT,
  equip_condition TEXT,
  fm_ref TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY,
  line_id INTEGER,
  asset_id TEXT,
  description TEXT,
  task_type TEXT,
  freq_val INTEGER,
  freq_unit TEXT,
  pf_interval TEXT,
  trade TEXT,
  persons INTEGER,
  manhours REAL,
  hours_yr REAL,
  shutdown TEXT,
  permit TEXT,
  spares TEXT,
  doc_ref TEXT,
  cmms_ref TEXT,
  status TEXT
);
CREATE TABLE IF NOT EXISTS actions (
  action_id TEXT PRIMARY KEY,
  source_type TEXT,
  source_ref TEXT,
  func_loc TEXT,
  description TEXT,
  category TEXT,
  priority TEXT,
  owner TEXT,
  raised_date TEXT,
  due_date TEXT,
  status TEXT,
  pct_complete REAL,
  evidence TEXT,
  closed_date TEXT
);
CREATE TABLE IF NOT EXISTS inspection_lines (
  no INTEGER PRIMARY KEY,
  task_id TEXT,
  func_loc TEXT,
  checkpoint TEXT,
  method TEXT,
  criteria TEXT,
  unit TEXT,
  min_val REAL,
  max_val REAL,
  reading REAL,
  result TEXT,
  photo_req TEXT,
  comment TEXT,
  action_raised TEXT
);
CREATE TABLE IF NOT EXISTS readiness (
  element_id TEXT PRIMARY KEY,
  category TEXT,
  description TEXT,
  evidence TEXT,
  gate TEXT,
  accountable TEXT,
  weight INTEGER,
  pct_complete REAL,
  action_ref TEXT
);
CREATE TABLE IF NOT EXISTS punches (
  punch_id TEXT PRIMARY KEY,
  system TEXT,
  discipline TEXT,
  class TEXT,
  description TEXT,
  raised_by TEXT,
  owner TEXT,
  due_date TEXT,
  status TEXT
);
CREATE TABLE IF NOT EXISTS spares (
  material_id TEXT PRIMARY KEY,
  description TEXT,
  asset_id TEXT,
  criticality TEXT,
  min_qty INTEGER,
  stock_qty INTEGER,
  insurance TEXT,
  lead_days INTEGER,
  bin_loc TEXT
);
CREATE TABLE IF NOT EXISTS documents (
  doc_id TEXT PRIMARY KEY,
  title TEXT,
  type TEXT,
  asset_id TEXT,
  discipline TEXT,
  status TEXT,
  owner TEXT,
  received TEXT,
  file_name TEXT,
  file_mime TEXT,
  stored_name TEXT
);
CREATE TABLE IF NOT EXISTS training (
  record_id TEXT PRIMARY KEY,
  person TEXT,
  position TEXT,
  competency TEXT,
  required TEXT,
  status TEXT,
  assessor TEXT,
  date_done TEXT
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
CREATE TABLE IF NOT EXISTS work_orders (
  order_no TEXT PRIMARY KEY,
  hours REAL,
  priority TEXT,
  generic_desc TEXT,
  abc_indicator TEXT,
  func_loc TEXT,
  equipment_no TEXT,
  loc_description TEXT,
  system_status TEXT,
  planner TEXT,
  work_center TEXT,
  activity_type TEXT,
  notification TEXT,
  tech_object_desc TEXT,
  maint_plan TEXT,
  maint_item TEXT,
  group_code TEXT,
  group_counter TEXT,
  plant TEXT,
  created_on TEXT,
  created_by TEXT,
  order_type TEXT,
  basic_start TEXT,
  failure_code TEXT,
  sort_field TEXT,
  description TEXT,
  fmeca_line INTEGER,
  fm_ref TEXT,
  failure_mode TEXT,
  equip_class TEXT,
  asset_id TEXT,
  review_status TEXT
);
CREATE TABLE IF NOT EXISTS work_order_ops (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_no TEXT NOT NULL,
  op_no TEXT,
  description TEXT,
  hours REAL,
  activity_type TEXT,
  fmeca_line INTEGER,
  failure_code TEXT,
  failure_mode TEXT,
  fm_ref TEXT,
  rec_task TEXT,
  interval TEXT,
  equip_condition TEXT
);
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,
  v TEXT
);
"""

PROJECTS_DDL = """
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
"""

CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,15}$")

PROJECT_PATHS = (
    "/api/assets",
    "/api/fmeca",
    "/api/tasks",
    "/api/actions",
    "/api/inspections",
    "/api/readiness",
    "/api/punches",
    "/api/spares",
    "/api/documents",
    "/api/training",
    "/api/work-orders",
    "/api/dashboard",
    "/api/audit",
)


def needs_project(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") or path.startswith(p + ".") for p in PROJECT_PATHS)


def slug_code(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9-]+", "-", (raw or "").strip()).strip("-").upper()
    return s[:16]


def valid_code(code: str) -> bool:
    return bool(CODE_RE.match(code or ""))


def project_dir(pid: int) -> Path:
    return runtime.projects_root() / str(int(pid))


def project_db_path(pid: int) -> Path:
    return project_dir(pid) / "ors.sqlite"


def project_files_dir(pid: int) -> Path:
    p = runtime.files_root() / str(int(pid))
    if not storage.blob_enabled():
        p.mkdir(parents=True, exist_ok=True)
    return p


def project_backup_dir(pid: int) -> Path:
    p = runtime.backups_root() / "projects" / str(int(pid))
    p.mkdir(parents=True, exist_ok=True)
    return p


FMECA_EXTRA_COLS = [
    "equipment", "failure_effect", "cons_h", "cons_s", "cons_e", "cons_o",
    "h1", "s1", "o1", "n1", "h2", "s2", "o2", "n2", "h3", "s3", "o3", "n3",
    "c1", "h4", "h5", "h6", "equip_condition", "fm_ref",
]


def ensure_columns(con: sqlite3.Connection, table: str, columns: list[str], typ: str = "TEXT") -> None:
    existing = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    for col in columns:
        if col not in existing:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def migrate_project_db(con: sqlite3.Connection) -> None:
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
    if "fmeca" in tables:
        ensure_columns(con, "fmeca", FMECA_EXTRA_COLS)
    if "work_orders" in tables:
        ensure_columns(con, "work_orders", ["review_status"])
        con.execute("UPDATE work_orders SET review_status='Approved' WHERE review_status IS NULL OR review_status=''")
    con.commit()


def open_project_db(pid: int):
    if not db_layer.using_postgres():
        path = project_db_path(pid)
        path.parent.mkdir(parents=True, exist_ok=True)
    con = db_layer.connect_project(pid)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(PROJECT_SCHEMA)
    migrate_project_db(con)
    return con


def copy_table(src: sqlite3.Connection, dst: sqlite3.Connection, name: str) -> int:
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if name not in tables:
        return 0
    src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({name})")]
    dst_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({name})")]
    common = [c for c in src_cols if c in dst_cols]
    if not common:
        return 0
    qcols = ", ".join(common)
    ph = ", ".join("?" * len(common))
    n = 0
    for row in src.execute(f"SELECT {qcols} FROM {name}"):
        dst.execute(f"INSERT OR REPLACE INTO {name} ({qcols}) VALUES ({ph})", tuple(row))
        n += 1
    return n


def copy_operational(src: sqlite3.Connection, dst: sqlite3.Connection) -> dict:
    counts = {}
    for name in OP_TABLES:
        counts[name] = copy_table(src, dst, name)
    dst.commit()
    return counts


def drop_operational_from_global(con: sqlite3.Connection) -> None:
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for name in OP_TABLES:
        if name in tables and name != "audit_log":
            con.execute(f"DROP TABLE IF EXISTS {name}")
    con.commit()


def move_legacy_files(pid: int) -> int:
    dest = project_files_dir(pid)
    root = runtime.files_root()
    if not root.exists():
        return 0
    n = 0
    for p in root.iterdir():
        if p.is_file():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), dest / p.name)
            n += 1
    return n


def counts(pid: int) -> dict:
    out = {"assets": 0, "fmeca": 0, "actions": 0, "readiness": 0, "documents": 0}
    if not db_layer.using_postgres() and not project_db_path(pid).exists():
        return out
    try:
        con = open_project_db(pid)
    except Exception:
        return out
    try:
        for table, key in (("assets", "assets"), ("fmeca", "fmeca"), ("actions", "actions"), ("readiness", "readiness"), ("documents", "documents")):
            try:
                rec = con.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()
                out[key] = rec[0] if rec is not None else 0
            except Exception:
                out[key] = 0
    finally:
        con.close()
    return out


def public_project(row: sqlite3.Row | dict, with_counts: bool = True) -> dict:
    d = dict(row)
    out = {
        "id": d["id"],
        "code": d["code"],
        "name": d["name"],
        "site": d.get("site") or "",
        "description": d.get("description") or "",
        "owner": d.get("owner") or "",
        "status": d.get("status") or "Active",
        "seed": d.get("seed") or "",
        "created_at": d.get("created_at") or "",
        "created_by": d.get("created_by") or "",
    }
    if with_counts:
        out["counts"] = counts(d["id"])
    return out


def write_backup(pid: int, meta: dict, triggered_by: str = "") -> dict:
    dest_dir = project_backup_dir(pid)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    code = slug_code(meta.get("code") or f"P{pid}") or f"P{pid}"
    name = f"{code}-{stamp}.zip"
    dest = dest_dir / name
    tmp = dest_dir / f".tmp-{name}"
    info = {
        "id": pid,
        "code": meta.get("code"),
        "name": meta.get("name"),
        "site": meta.get("site"),
        "description": meta.get("description"),
        "backed_up_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "triggered_by": triggered_by,
        "engine": "postgres" if db_layer.using_postgres() else "sqlite",
    }
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps(info, indent=2))
        if db_layer.using_postgres():
            con = open_project_db(pid)
            try:
                payload = db_layer.dump_tables(con, OP_TABLES + ["meta"])
            finally:
                con.close()
            zf.writestr("ors.json", json.dumps(payload, default=str))
        else:
            src_db = project_db_path(pid)
            if not src_db.exists():
                raise FileNotFoundError("Project database is missing")
            snap = dest_dir / f".snap-{stamp}.sqlite"
            src = sqlite3.connect(src_db)
            try:
                dst = sqlite3.connect(snap)
                with dst:
                    src.backup(dst)
                dst.close()
            finally:
                src.close()
            zf.write(snap, "ors.sqlite")
            try:
                snap.unlink()
            except OSError:
                pass
        _add_project_files_to_zip(zf, pid)
    tmp.replace(dest)
    if storage.blob_enabled():
        storage.blob_put(f"backups/projects/{int(pid)}/{name}", dest.read_bytes(), "application/zip")
    keep = 20
    files = sorted(dest_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in files[keep:]:
        try:
            stale.unlink()
        except OSError:
            pass
    return {"ok": True, "filename": name, "size_bytes": dest.stat().st_size, "path": str(dest)}


def _add_project_files_to_zip(zf: zipfile.ZipFile, pid: int) -> None:
    if storage.blob_enabled():
        con = open_project_db(pid)
        try:
            rows = con.execute("SELECT stored_name, file_name FROM documents").fetchall()
        finally:
            con.close()
        for rec in rows:
            stored = rec["stored_name"] if rec["stored_name"] else None
            if not stored:
                continue
            try:
                data = storage.read_bytes(pid, stored)
            except FileNotFoundError:
                continue
            arc = Path("files") / Path(storage.blob_url(stored) if storage.is_blob_ref(stored) else stored).name
            zf.writestr(str(arc), data)
        return
    files_dir = runtime.files_root() / str(int(pid))
    if files_dir.exists():
        for p in files_dir.rglob("*"):
            if p.is_file():
                zf.write(p, Path("files") / p.relative_to(files_dir))


def list_backups(pid: int) -> list[dict]:
    dest_dir = project_backup_dir(pid)
    items = []
    for p in sorted(dest_dir.glob("*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
        items.append(
            {
                "filename": p.name,
                "size_bytes": p.stat().st_size,
                "mtime": datetime.utcfromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") + "Z",
            }
        )
    return items


def backup_file(pid: int, filename: str) -> Path:
    dest_dir = project_backup_dir(pid)
    path = (dest_dir / Path(filename).name).resolve()
    if str(path).startswith(str(dest_dir.resolve())) and path.is_file():
        return path
    if storage.blob_enabled():
        try:
            data = storage.blob_get(
                f"https://{runtime.blob_token().split('_')[3]}.{os_blob_access()}.blob.vercel-storage.com/backups/projects/{int(pid)}/{Path(filename).name}"
            )
            path.write_bytes(data)
            return path
        except Exception:
            pass
    raise FileNotFoundError("Backup file not found")


def os_blob_access() -> str:
    import os

    return os.environ.get("ORS_BLOB_ACCESS", "private")


def restore_backup(pid: int, filename: str) -> dict:
    zpath = backup_file(pid, filename)
    dest = project_dir(pid)
    dest.mkdir(parents=True, exist_ok=True)
    files_dir = project_files_dir(pid)
    tmp_root = runtime.restore_tmp_root()
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"ors-restore-{int(pid)}-", dir=str(tmp_root)))
    try:
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(tmp)
        json_snap = tmp / "ors.json"
        snap = tmp / "ors.sqlite"
        if json_snap.exists():
            payload = json.loads(json_snap.read_text(encoding="utf-8"))
            live = open_project_db(pid)
            try:
                db_layer.restore_tables(live, payload, OP_TABLES + ["meta"])
            finally:
                live.close()
        elif snap.exists():
            if db_layer.using_postgres():
                src = sqlite3.connect(snap)
                src.row_factory = sqlite3.Row
                try:
                    payload = {}
                    for name in OP_TABLES + ["meta"]:
                        try:
                            payload[name] = [dict(r) for r in src.execute(f"SELECT * FROM {name}").fetchall()]
                        except sqlite3.Error:
                            payload[name] = []
                finally:
                    src.close()
                live = open_project_db(pid)
                try:
                    db_layer.restore_tables(live, payload, OP_TABLES + ["meta"])
                finally:
                    live.close()
            else:
                live = sqlite3.connect(project_db_path(pid))
                src = sqlite3.connect(snap)
                try:
                    with live:
                        src.backup(live)
                finally:
                    src.close()
                    live.close()
        else:
            raise FileNotFoundError("Backup does not contain ors.sqlite")
        unpacked = tmp / "files"
        if not storage.blob_enabled() and files_dir.exists():
            for p in files_dir.iterdir():
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
        if unpacked.exists():
            for p in unpacked.rglob("*"):
                if p.is_file():
                    storage.save_bytes(pid, p.name, p.read_bytes())
        return {"ok": True, "filename": zpath.name}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def delete_project_store(pid: int) -> None:
    if db_layer.using_postgres():
        db_layer.drop_project_schema(pid)
    d = project_dir(pid)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    f = runtime.files_root() / str(int(pid))
    if f.exists():
        shutil.rmtree(f, ignore_errors=True)
