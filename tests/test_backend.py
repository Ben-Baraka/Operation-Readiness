"""Backend coverage: SQLite, Blob mock, Postgres pooling/lock, /tmp restore, cron, scheduler."""
from __future__ import annotations

import importlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
for extra in (str(ROOT), str(SERVER)):
    if extra not in sys.path:
        sys.path.insert(0, extra)


def _reload_stack():
    for name in ("app", "ops", "projects", "storage", "db", "runtime"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
        else:
            importlib.import_module(name)
    import app as ors

    ors._INIT_DONE = False
    return ors


class SqliteApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
        os.environ.pop("VERCEL", None)
        os.environ["ORS_DATA_DIR"] = self.tmp.name
        os.environ["ORS_ADMIN_PASSWORD"] = "Apex-Admin-2026"
        self.ors = _reload_stack()
        self.client = self.ors.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def _login(self):
        res = self.client.post("/api/auth/login", json={"username": "Admin", "password": "Apex-Admin-2026"})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        token = res.get_json().get("token") or res.get_json().get("session")
        if not token:
            cookie = res.headers.get("Set-Cookie") or ""
            self.assertIn("ors_session", cookie)
            return {}
        return {"X-Session": token}

    def test_health_and_login_and_project_flow(self):
        headers = self._login()
        projects = self.client.get("/api/projects", headers=headers)
        self.assertEqual(projects.status_code, 200)
        created = self.client.post(
            "/api/projects",
            headers=headers,
            json={"name": "Test Plant", "code": "TEST-1", "seed": "empty"},
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        pid = created.get_json()["id"]
        headers = {**headers, "X-Project-Id": str(pid)}
        assets = self.client.get("/api/assets", headers=headers)
        self.assertEqual(assets.status_code, 200)
        added = self.client.post("/api/assets", headers=headers, json={"asset_id": "A-1", "description": "Pump"})
        self.assertEqual(added.status_code, 201, added.get_data(as_text=True))
        listed = self.client.get("/api/assets", headers=headers).get_json()
        self.assertTrue(any(r["asset_id"] == "A-1" for r in listed))

    def test_document_upload_download_delete_local(self):
        headers = self._login()
        created = self.client.post(
            "/api/projects",
            headers=headers,
            json={"name": "Docs", "code": "DOCS-1", "seed": "empty"},
        )
        pid = created.get_json()["id"]
        headers = {**headers, "X-Project-Id": str(pid)}
        doc = self.client.post("/api/documents", headers=headers, json={"title": "Manual", "doc_id": "DOC-T1"})
        self.assertEqual(doc.status_code, 201, doc.get_data(as_text=True))
        upload = self.client.post(
            "/api/documents/DOC-T1/file",
            headers=headers,
            data={"file": (io.BytesIO(b"hello-ors"), "note.txt")},
        )
        self.assertEqual(upload.status_code, 200, upload.get_data(as_text=True))
        opened = self.client.get("/api/documents/DOC-T1/file", headers=headers)
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.data, b"hello-ors")
        deleted = self.client.delete("/api/documents/DOC-T1", headers=headers)
        self.assertEqual(deleted.status_code, 200)


class BlobMockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        os.environ["ORS_DATA_DIR"] = self.tmp.name
        os.environ["BLOB_READ_WRITE_TOKEN"] = "vercel_blob_rw_teststore_secret"
        os.environ["ORS_ADMIN_PASSWORD"] = "Apex-Admin-2026"
        self.store: dict[str, bytes] = {}
        self.ors = _reload_stack()
        import storage

        def fake_put(pathname, data, content_type="application/octet-stream"):
            url = f"https://teststore.private.blob.vercel-storage.com/{pathname}"
            self.store[url] = data
            return url

        def fake_get(url_or_path):
            if url_or_path in self.store:
                return self.store[url_or_path]
            for key, value in self.store.items():
                if key.endswith(url_or_path) or url_or_path.endswith(key.split(".com/")[-1]):
                    return value
            raise FileNotFoundError(url_or_path)

        def fake_delete(url_or_path):
            self.store.pop(url_or_path, None)

        self.patches = [
            mock.patch.object(storage, "blob_put", side_effect=fake_put),
            mock.patch.object(storage, "blob_get", side_effect=fake_get),
            mock.patch.object(storage, "blob_delete", side_effect=fake_delete),
        ]
        for p in self.patches:
            p.start()
        self.client = self.ors.app.test_client()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
        self.tmp.cleanup()

    def test_blob_upload_download_delete(self):
        login = self.client.post("/api/auth/login", json={"username": "Admin", "password": "Apex-Admin-2026"})
        self.assertEqual(login.status_code, 200, login.get_data(as_text=True))
        token = login.get_json().get("token")
        headers = {"X-Session": token} if token else {}
        created = self.client.post("/api/projects", headers=headers, json={"name": "Blob", "code": "BLOB-1", "seed": "empty"})
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        pid = created.get_json()["id"]
        headers["X-Project-Id"] = str(pid)
        self.client.post("/api/documents", headers=headers, json={"title": "Blob doc", "doc_id": "DOC-B1"})
        upload = self.client.post(
            "/api/documents/DOC-B1/file",
            headers=headers,
            data={"file": (io.BytesIO(b"blob-bytes"), "blob.txt")},
        )
        self.assertEqual(upload.status_code, 200, upload.get_data(as_text=True))
        stored = upload.get_json()["stored_name"]
        self.assertTrue(stored.startswith("blob:") or "blob.vercel-storage.com" in stored)
        opened = self.client.get("/api/documents/DOC-B1/file", headers=headers)
        self.assertEqual(opened.data, b"blob-bytes")
        self.client.delete("/api/documents/DOC-B1", headers=headers)
        self.assertFalse(self.store)


class CronAndSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ORS_DATA_DIR"] = self.tmp.name
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        os.environ["CRON_SECRET"] = "cron-secret-value"
        os.environ["VERCEL"] = "1"
        self.ors = _reload_stack()
        self.client = self.ors.app.test_client()

    def tearDown(self):
        os.environ.pop("VERCEL", None)
        os.environ.pop("CRON_SECRET", None)
        self.tmp.cleanup()

    def test_cron_requires_bearer(self):
        denied = self.client.get("/api/cron/ops")
        self.assertEqual(denied.status_code, 401)
        bad = self.client.get("/api/cron/ops", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(bad.status_code, 401)
        ok = self.client.get("/api/cron/ops", headers={"Authorization": "Bearer cron-secret-value"})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        self.assertTrue(ok.get_json()["ok"])

    def test_scheduler_skipped_on_vercel(self):
        import ops

        ops._started = False
        ops.start_scheduler()
        self.assertFalse(ops._started)


class PathRestoreTests(unittest.TestCase):
    def test_restore_ors_path(self):
        sys.path.insert(0, str(ROOT / "api"))
        import index as vercel_index

        environ = {"PATH_INFO": "/api/index", "QUERY_STRING": "ors_path=/api/projects&x=1"}
        vercel_index._restore_path(environ)
        self.assertEqual(environ["PATH_INFO"], "/api/projects")
        self.assertEqual(environ["QUERY_STRING"], "x=1")


class BackupRestoreTmpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ORS_DATA_DIR"] = self.tmp.name
        os.environ["VERCEL"] = "1"
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
        self.ors = _reload_stack()
        self.client = self.ors.app.test_client()

    def tearDown(self):
        os.environ.pop("VERCEL", None)
        self.tmp.cleanup()

    def test_restore_extracts_under_tmp(self):
        import projects as proj
        import runtime

        login = self.client.post("/api/auth/login", json={"username": "Admin", "password": "Apex-Admin-2026"})
        token = login.get_json().get("token")
        headers = {"X-Session": token} if token else {}
        created = self.client.post("/api/projects", headers=headers, json={"name": "Bak", "code": "BAK-1", "seed": "empty"})
        pid = created.get_json()["id"]
        headers["X-Project-Id"] = str(pid)
        self.client.post("/api/assets", headers=headers, json={"asset_id": "BK-1", "description": "Keep"})
        rec = {"code": "BAK-1", "name": "Bak"}
        backup = proj.write_backup(pid, rec, triggered_by="test")
        seen = {}
        real_mkdtemp = tempfile.mkdtemp

        def spy_mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            seen["dir"] = kwargs.get("dir")
            seen["path"] = path
            return path

        with mock.patch("projects.tempfile.mkdtemp", side_effect=spy_mkdtemp):
            result = proj.restore_backup(pid, backup["filename"])
        self.assertTrue(result["ok"])
        self.assertEqual(seen.get("dir"), "/tmp")
        self.assertTrue(str(seen.get("path", "")).startswith("/tmp"))
        self.assertEqual(runtime.restore_tmp_root(), Path("/tmp"))


@unittest.skipUnless(
    os.environ.get("ORS_TEST_DATABASE_URL")
    or True,
    "postgres",
)
class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ.get("ORS_TEST_DATABASE_URL") or "postgresql://ors:ors@127.0.0.1:5432/ors"
        try:
            import psycopg

            conn = psycopg.connect(cls.url)
            conn.close()
            cls.available = True
        except Exception:
            cls.available = False

    def setUp(self):
        if not self.available:
            self.skipTest("PostgreSQL is not available")
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
            conn.execute("CREATE SCHEMA public")
            conn.execute("GRANT ALL ON SCHEMA public TO ors")
            conn.execute("GRANT ALL ON SCHEMA public TO public")
            rows = conn.execute("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'ors_p_%'").fetchall()
            for row in rows:
                name = row[0] if not isinstance(row, dict) else row["schema_name"]
                conn.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ORS_DATA_DIR"] = self.tmp.name
        os.environ["DATABASE_URL"] = "postgresql://pooled.example/ors"
        os.environ["DATABASE_URL_UNPOOLED"] = self.url
        os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
        os.environ.pop("VERCEL", None)
        os.environ["ORS_ADMIN_PASSWORD"] = "Apex-Admin-2026"
        self.ors = _reload_stack()
        self.client = self.ors.app.test_client()

    def tearDown(self):
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        self.tmp.cleanup()

    def test_prefers_unpooled_url(self):
        import runtime

        self.assertEqual(runtime.database_url(), self.url)

    def test_set_local_search_path_and_project_isolation(self):
        import db as db_layer

        login = self.client.post("/api/auth/login", json={"username": "Admin", "password": "Apex-Admin-2026"})
        self.assertEqual(login.status_code, 200, login.get_data(as_text=True))
        token = login.get_json().get("token")
        headers = {"X-Session": token} if token else {}
        a = self.client.post("/api/projects", headers=headers, json={"name": "Alpha", "code": "ALP-1", "seed": "empty"})
        b = self.client.post("/api/projects", headers=headers, json={"name": "Beta", "code": "BET-1", "seed": "empty"})
        self.assertEqual(a.status_code, 201, a.get_data(as_text=True))
        self.assertEqual(b.status_code, 201, b.get_data(as_text=True))
        pid_a, pid_b = a.get_json()["id"], b.get_json()["id"]
        ha = {**headers, "X-Project-Id": str(pid_a)}
        hb = {**headers, "X-Project-Id": str(pid_b)}
        self.assertEqual(self.client.post("/api/assets", headers=ha, json={"asset_id": "ONLY-A"}).status_code, 201)
        listed_b = self.client.get("/api/assets", headers=hb).get_json()
        self.assertFalse(any(r["asset_id"] == "ONLY-A" for r in listed_b))
        con = db_layer.connect_project(pid_a)
        try:
            seen = {}
            real_execute = con._raw.execute

            def wrapped(sql, params=None):
                if isinstance(sql, str) and sql.startswith("SET LOCAL search_path"):
                    seen["sql"] = sql
                return real_execute(sql, params)

            con._raw.execute = wrapped
            con.execute("SELECT COUNT(*) n FROM assets")
            self.assertIn("SET LOCAL search_path TO ors_p_", seen.get("sql", ""))
        finally:
            con.close()

    def test_init_lock_serializes(self):
        import db as db_layer

        self.ors._INIT_DONE = False
        errors = []

        def worker():
            try:
                with self.ors.app.app_context():
                    self.ors.init()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        con = db_layer.connect_global()
        try:
            n = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            self.assertGreaterEqual(n, 1)
        finally:
            con.close()

    def test_import_without_database_url_does_not_crash(self):
        os.environ.pop("DATABASE_URL", None)
        os.environ.pop("DATABASE_URL_UNPOOLED", None)
        import runtime

        importlib.reload(runtime)
        self.assertFalse(runtime.using_postgres())
        import db as db_layer

        importlib.reload(db_layer)
        self.assertFalse(db_layer.using_postgres())


if __name__ == "__main__":
    unittest.main()
