"""Vercel serverless entry: restore the original /api path, then hand off to Flask."""
from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

ROOT = Path(__file__).resolve().parents[1]
for extra in (str(ROOT), str(ROOT / "server")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import app as ors  # noqa: E402

_INDEX_PATHS = {"/api/index", "/api/index.py", "/api/index/", "/api/index.py/"}


def _restore_path(environ: dict) -> None:
    query = environ.get("QUERY_STRING") or ""
    pairs = parse_qsl(query, keep_blank_values=True)
    ors_path = None
    kept = []
    for key, value in pairs:
        if key == "ors_path" and ors_path is None:
            ors_path = value
        else:
            kept.append((key, value))
    path = environ.get("PATH_INFO") or ""
    if ors_path:
        if not ors_path.startswith("/"):
            ors_path = "/" + ors_path
        environ["PATH_INFO"] = ors_path
        environ["QUERY_STRING"] = urlencode(kept)
        environ["RAW_URI"] = ors_path + (("?" + environ["QUERY_STRING"]) if environ["QUERY_STRING"] else "")
    elif path in _INDEX_PATHS or path.rstrip("/") in {"/api/index", "/api/index.py"}:
        environ["PATH_INFO"] = "/api"
        environ["QUERY_STRING"] = urlencode(kept)


class RestoreApiPath:
    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        _restore_path(environ)
        return self.wsgi_app(environ, start_response)


app = RestoreApiPath(ors.app)
application = app
