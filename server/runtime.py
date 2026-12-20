"""Runtime paths and environment flags for local, Docker, and Vercel."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def on_vercel() -> bool:
    return bool(os.environ.get("VERCEL"))


def database_url() -> str:
    """Prefer the unpooled Neon URL when present so DDL and locks stay reliable."""
    return (os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL") or "").strip()


def using_postgres() -> bool:
    return bool(database_url())


def blob_token() -> str:
    return (os.environ.get("BLOB_READ_WRITE_TOKEN") or "").strip()


def using_blob() -> bool:
    return bool(blob_token())


def data_root() -> Path:
    override = (os.environ.get("ORS_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    if on_vercel():
        return Path("/tmp/ors-data")
    return ROOT / "data"


def sqlite_path() -> Path:
    return data_root() / "ors.sqlite"


def files_root() -> Path:
    return data_root() / "files"


def backups_root() -> Path:
    return data_root() / "backups"


def projects_root() -> Path:
    return data_root() / "projects"


def restore_tmp_root() -> Path:
    if on_vercel():
        return Path("/tmp")
    return data_root() / "tmp"


def ensure_writable_dirs() -> None:
    for path in (data_root(), files_root(), backups_root(), projects_root(), restore_tmp_root()):
        path.mkdir(parents=True, exist_ok=True)
