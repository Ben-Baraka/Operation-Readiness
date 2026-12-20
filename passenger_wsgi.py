"""cPanel / Phusion Passenger entry point."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

import app as ors  # noqa: E402

application = ors.app

with application.app_context():
    ors.init()

try:
    if not __import__("os").environ.get("VERCEL"):
        ors.ops.start_scheduler()
except Exception:
    pass
