"""SNTP time sync, scheduled SQLite backup, and email outbox."""
from __future__ import annotations

import json
import os
import smtplib
import socket
import sqlite3
import struct
import threading
import time
import traceback
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import db as db_layer
import runtime
import storage

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = runtime.sqlite_path()
BACKUP_DIR = runtime.backups_root()

NTP_EPOCH = 2208988800
_offset_s = 0.0
_lock = threading.Lock()
_started = False

DEFAULTS = {
    "backup": {"enabled": True, "interval": "daily", "hour": 2, "keep": 14},
    "smtp": {
        "host": "",
        "port": 587,
        "tls": True,
        "user": "",
        "password": "",
        "from_addr": "ors@apex.local",
        "to": "",
    },
    "notify": {
        "on_change": False,
        "on_create_delete": True,
        "on_backup": True,
        "on_sntp_fail": True,
        "digest": "daily",
        "digest_hour": 6,
    },
    "sntp": {"enabled": True, "host": "pool.ntp.org", "port": 123, "interval_min": 15},
    "last_backup_at": "",
    "last_sntp_at": "",
    "last_sntp_status": "",
    "last_digest_at": "",
    "sntp_offset_ms": 0,
}


def now() -> datetime:
    return datetime.utcnow() + timedelta(seconds=_offset_s)


def now_iso() -> str:
    return now().isoformat(timespec="seconds") + "Z"


def apply_offset(seconds: float) -> None:
    global _offset_s
    _offset_s = seconds


def connect():
    return db_layer.connect_global()


def _merge(base: dict, overlay: dict) -> dict:
    out = dict(base)
    for k, v in (overlay or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def get_settings(con: sqlite3.Connection) -> dict:
    rec = con.execute("SELECT v FROM meta WHERE k='ops_settings'").fetchone()
    data = json.loads(rec["v"]) if rec and rec["v"] else {}
    settings = _merge(DEFAULTS, data)
    apply_offset((settings.get("sntp_offset_ms") or 0) / 1000.0)
    return settings


def save_settings(con: sqlite3.Connection, settings: dict) -> dict:
    merged = _merge(DEFAULTS, settings)
    rec = con.execute("SELECT v FROM meta WHERE k='ops_settings'").fetchone()
    payload = json.dumps(merged)
    if rec:
        con.execute("UPDATE meta SET v=? WHERE k='ops_settings'", (payload,))
    else:
        con.execute("INSERT INTO meta VALUES ('ops_settings', ?)", (payload,))
    con.commit()
    apply_offset((merged.get("sntp_offset_ms") or 0) / 1000.0)
    return merged


def public_settings(settings: dict) -> dict:
    out = json.loads(json.dumps(settings))
    pwd = out.get("smtp", {}).get("password") or ""
    out["smtp"]["password"] = "••••••••" if pwd else ""
    out["smtp"]["has_password"] = bool(pwd)
    return out


def sntp_query(host: str, port: int = 123, timeout: float = 3.0) -> dict:
    req = bytearray(48)
    req[0] = 0x1B
    t0 = time.time()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(req, (host, int(port)))
        data, _ = sock.recvfrom(512)
    t3 = time.time()
    if len(data) < 48:
        raise RuntimeError("Short SNTP packet")
    tx_int, tx_frac = struct.unpack("!II", data[40:48])
    server = tx_int - NTP_EPOCH + tx_frac / 2**32
    rtt = t3 - t0
    offset = (server - t3) + rtt / 2
    return {
        "host": host,
        "port": int(port),
        "server_utc": datetime.utcfromtimestamp(server).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "offset_ms": round(offset * 1000, 1),
        "rtt_ms": round(rtt * 1000, 1),
    }


def log_ops(con: sqlite3.Connection, kind: str, status: str, detail: str = "") -> None:
    con.execute(
        "INSERT INTO ops_log(kind, status, detail, at) VALUES (?,?,?,?)",
        (kind, status, detail, now_iso()),
    )


def sync_sntp(con: sqlite3.Connection, settings: dict | None = None) -> dict:
    settings = settings or get_settings(con)
    cfg = settings["sntp"]
    try:
        result = sntp_query(cfg["host"], int(cfg.get("port") or 123))
        apply_offset(result["offset_ms"] / 1000.0)
        settings["last_sntp_at"] = now_iso()
        settings["last_sntp_status"] = "ok"
        settings["sntp_offset_ms"] = result["offset_ms"]
        save_settings(con, settings)
        log_ops(con, "sntp", "ok", json.dumps(result))
        con.commit()
        return {"ok": True, **result, "synced_at": settings["last_sntp_at"]}
    except Exception as exc:
        settings["last_sntp_at"] = now_iso()
        settings["last_sntp_status"] = f"error: {exc}"
        save_settings(con, settings)
        log_ops(con, "sntp", "error", str(exc))
        con.commit()
        if settings["notify"].get("on_sntp_fail"):
            queue_mail(
                con,
                "sntp",
                "ORS SNTP sync failed",
                f"Could not reach {cfg['host']}:{cfg.get('port') or 123}\n\n{exc}",
                settings=settings,
            )
        return {"ok": False, "error": str(exc), "host": cfg["host"]}


def backup_dir() -> Path:
    path = runtime.backups_root()
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_backup(con, triggered_by: str = "schedule") -> dict:
    dest_dir = backup_dir()
    stamp = now().strftime("%Y%m%d-%H%M%S")
    if db_layer.using_postgres():
        name = f"ors-{stamp}.json"
        dest = dest_dir / name
        tables = [
            "users", "sessions", "projects", "project_members", "picklists", "audit_log",
            "mail_outbox", "backup_log", "ops_log", "library_rows", "meta",
        ]
        dest.write_text(json.dumps(db_layer.dump_tables(con, tables), default=str), encoding="utf-8")
    else:
        name = f"ors-{stamp}.sqlite"
        dest = dest_dir / name
        src = sqlite3.connect(runtime.sqlite_path())
        try:
            dst = sqlite3.connect(dest)
            with dst:
                src.backup(dst)
            dst.close()
        finally:
            src.close()
    if storage.blob_enabled():
        storage.blob_put(f"backups/global/{name}", dest.read_bytes(), "application/octet-stream")
    size = dest.stat().st_size
    con.execute(
        "INSERT INTO backup_log(filename, size_bytes, status, triggered_by, at, note) VALUES (?,?,?,?,?,?)",
        (name, size, "ok", triggered_by, now_iso(), ""),
    )
    settings = get_settings(con)
    settings["last_backup_at"] = now_iso()
    save_settings(con, settings)
    keep = int(settings["backup"].get("keep") or 14)
    files = sorted(list(dest_dir.glob("ors-*.sqlite")) + list(dest_dir.glob("ors-*.json")), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in files[keep:]:
        try:
            stale.unlink()
            con.execute(
                "INSERT INTO backup_log(filename, size_bytes, status, triggered_by, at, note) VALUES (?,?,?,?,?,?)",
                (stale.name, 0, "pruned", triggered_by, now_iso(), "retention"),
            )
        except OSError:
            pass
    log_ops(con, "backup", "ok", name)
    con.commit()
    if settings["notify"].get("on_backup"):
        queue_mail(
            con,
            "backup",
            f"ORS backup completed — {name}",
            f"File: {name}\nSize: {size} bytes\nTriggered by: {triggered_by}\nTime (SNTP): {now_iso()}",
            settings=settings,
        )
    return {"ok": True, "filename": name, "size_bytes": size, "at": settings["last_backup_at"]}


def restore_backup(filename: str) -> dict:
    dest_dir = backup_dir()
    src_path = (dest_dir / Path(filename).name).resolve()
    if not str(src_path).startswith(str(dest_dir.resolve())) or not src_path.exists():
        if storage.blob_enabled():
            try:
                src_path = storage.load_backup_file("global", Path(filename).name)
            except FileNotFoundError as exc:
                raise FileNotFoundError("Backup file not found") from exc
        else:
            raise FileNotFoundError("Backup file not found")
    if src_path.suffix == ".json" or db_layer.using_postgres():
        payload = json.loads(src_path.read_text(encoding="utf-8"))
        live = connect()
        try:
            db_layer.restore_tables(
                live,
                payload,
                ["users", "sessions", "projects", "project_members", "picklists", "audit_log", "mail_outbox", "backup_log", "ops_log", "library_rows", "meta"],
            )
        finally:
            live.close()
        return {"ok": True, "filename": src_path.name}
    src = sqlite3.connect(src_path)
    live = sqlite3.connect(runtime.sqlite_path())
    try:
        with live:
            src.backup(live)
    finally:
        src.close()
        live.close()
    return {"ok": True, "filename": src_path.name}


def list_backups() -> list[dict]:
    dest_dir = backup_dir()
    items = []
    files = list(dest_dir.glob("ors-*.sqlite")) + list(dest_dir.glob("ors-*.json"))
    for p in sorted(files, key=lambda x: x.stat().st_mtime, reverse=True):
        items.append({"filename": p.name, "size_bytes": p.stat().st_size, "mtime": datetime.utcfromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") + "Z"})
    return items


def queue_mail(
    con: sqlite3.Connection,
    kind: str,
    subject: str,
    body: str,
    to_email: str | None = None,
    settings: dict | None = None,
) -> dict:
    settings = settings or get_settings(con)
    to_email = (to_email or settings["smtp"].get("to") or "").strip()
    rec = {
        "kind": kind,
        "subject": subject,
        "body": body,
        "to_email": to_email,
        "status": "queued",
        "error": "",
        "created_at": now_iso(),
        "sent_at": None,
    }
    cur = con.execute(
        "INSERT INTO mail_outbox(kind, subject, body, to_email, status, error, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
        (rec["kind"], rec["subject"], rec["body"], rec["to_email"], rec["status"], rec["error"], rec["created_at"], rec["sent_at"]),
    )
    rec["id"] = cur.lastrowid
    con.commit()
    return deliver_mail(con, rec["id"], settings)


def deliver_mail(con: sqlite3.Connection, mail_id: int, settings: dict | None = None) -> dict:
    settings = settings or get_settings(con)
    rec = dict(con.execute("SELECT * FROM mail_outbox WHERE id=?", (mail_id,)).fetchone())
    smtp = settings["smtp"]
    if not rec.get("to_email"):
        con.execute(
            "UPDATE mail_outbox SET status=?, error=? WHERE id=?",
            ("held", "No recipient configured", mail_id),
        )
        con.commit()
        rec["status"] = "held"
        rec["error"] = "No recipient configured"
        return rec
    if not smtp.get("host"):
        con.execute(
            "UPDATE mail_outbox SET status=?, error=?, sent_at=? WHERE id=?",
            ("local", "SMTP host not set — kept in outbox", now_iso(), mail_id),
        )
        con.commit()
        rec["status"] = "local"
        rec["error"] = "SMTP host not set — kept in outbox"
        return rec
    try:
        msg = EmailMessage()
        msg["Subject"] = rec["subject"]
        msg["From"] = smtp.get("from_addr") or "ors@apex.local"
        msg["To"] = rec["to_email"]
        msg.set_content(rec["body"])
        with smtplib.SMTP(smtp["host"], int(smtp.get("port") or 587), timeout=12) as server:
            if smtp.get("tls"):
                server.starttls()
            if smtp.get("user"):
                server.login(smtp.get("user") or "", smtp.get("password") or "")
            server.send_message(msg)
        con.execute(
            "UPDATE mail_outbox SET status=?, error=?, sent_at=? WHERE id=?",
            ("sent", "", now_iso(), mail_id),
        )
        con.commit()
        rec["status"] = "sent"
        rec["error"] = ""
        log_ops(con, "mail", "sent", rec["subject"])
        con.commit()
    except Exception as exc:
        con.execute(
            "UPDATE mail_outbox SET status=?, error=? WHERE id=?",
            ("error", str(exc), mail_id),
        )
        con.commit()
        rec["status"] = "error"
        rec["error"] = str(exc)
    return rec


def change_notify(con: sqlite3.Connection, action: str, entity: str, record_id: str, user_name: str, detail: str) -> None:
    settings = get_settings(con)
    n = settings["notify"]
    if action in ("create", "delete") and n.get("on_create_delete"):
        queue_mail(
            con,
            "change",
            f"ORS {action}: {entity} {record_id}",
            f"User: {user_name}\nEntity: {entity}\nRecord: {record_id}\nAction: {action}\nTime: {now_iso()}\n\n{detail}",
            settings=settings,
        )
    elif n.get("on_change") and action in ("update", "transition", "create", "delete"):
        queue_mail(
            con,
            "change",
            f"ORS {action}: {entity} {record_id}",
            f"User: {user_name}\nEntity: {entity}\nRecord: {record_id}\nAction: {action}\nTime: {now_iso()}\n\n{detail}",
            settings=settings,
        )


def send_digest(con: sqlite3.Connection, settings: dict | None = None) -> dict:
    settings = settings or get_settings(con)
    since = settings.get("last_digest_at") or (now() - timedelta(days=1)).isoformat()
    rows = con.execute(
        """SELECT a.at, a.action, a.entity, a.record_id, a.detail,
                  COALESCE(a.user_name, u.name, 'system') AS who
           FROM audit_log a LEFT JOIN users u ON u.id = a.user_id
           WHERE a.at >= ? ORDER BY a.id""",
        (since,),
    ).fetchall()
    lines = [f"{r['at']}  {r['who']}  {r['action']}  {r['entity']} {r['record_id']}" for r in rows]
    body = f"Operational Readiness change digest\nWindow from {since}\nEvents: {len(lines)}\n\n" + (
        "\n".join(lines) if lines else "No changes in this window."
    )
    result = queue_mail(con, "digest", f"ORS daily change digest ({len(lines)} events)", body, settings=settings)
    settings["last_digest_at"] = now_iso()
    save_settings(con, settings)
    return result


def _due_hour(last_at: str, hour: int, interval: str) -> bool:
    local = datetime.now()
    if local.hour != int(hour):
        return False
    if last_at:
        try:
            last = datetime.fromisoformat(last_at.replace("Z", ""))
            if interval == "weekly":
                return (local.date() - last.date()).days >= 7
            return last.date() != local.date()
        except ValueError:
            return True
    return True


def tick(force: bool = False) -> None:
    con = connect()
    try:
        settings = get_settings(con)
        sntp = settings["sntp"]
        if sntp.get("enabled"):
            last = settings.get("last_sntp_at") or ""
            due = True
            if last and not force:
                try:
                    due = now() - datetime.fromisoformat(last.replace("Z", "")) >= timedelta(minutes=int(sntp.get("interval_min") or 15))
                except ValueError:
                    due = True
            if due:
                sync_sntp(con, settings)
                settings = get_settings(con)
        b = settings["backup"]
        backup_due = force or _due_hour(settings.get("last_backup_at") or "", int(b.get("hour") or 2), b.get("interval") or "daily")
        if b.get("enabled") and backup_due:
            run_backup(con, "schedule")
            settings = get_settings(con)
        n = settings["notify"]
        digest_due = force or _due_hour(settings.get("last_digest_at") or "", int(n.get("digest_hour") or 6), "daily")
        if n.get("digest") == "daily" and digest_due:
            send_digest(con, settings)
        pending = con.execute("SELECT id FROM mail_outbox WHERE status='queued'").fetchall()
        for row in pending:
            deliver_mail(con, row["id"], settings)
    finally:
        con.close()


def start_scheduler() -> None:
    global _started
    with _lock:
        if _started:
            return
        if os.environ.get("VERCEL"):
            return
        if os.environ.get("WERKZEUG_RUN_MAIN") == "false":
            return
        _started = True

    def loop():
        time.sleep(2)
        while True:
            try:
                tick()
            except Exception:
                traceback.print_exc()
            time.sleep(20)

    threading.Thread(target=loop, daemon=True, name="ors-ops").start()
