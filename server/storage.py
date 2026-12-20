"""Document and backup bytes: Vercel Blob when configured, otherwise local disk."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import runtime

BLOB_API = os.environ.get("ORS_BLOB_API", "https://vercel.com/api/blob")
BLOB_PREFIX = "blob:"


def blob_enabled() -> bool:
    return runtime.using_blob()


def _token() -> str:
    token = runtime.blob_token()
    if not token:
        raise RuntimeError("BLOB_READ_WRITE_TOKEN is not set")
    return token


def _headers(extra: dict | None = None) -> dict:
    headers = {
        "Authorization": f"Bearer {_token()}",
        "x-api-version": "12",
    }
    if extra:
        headers.update(extra)
    return headers


def _request(method: str, url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 60):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers), body
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"Vercel Blob {method} {exc.code}: {detail}") from exc


def blob_put(pathname: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    pathname = pathname.lstrip("/")
    query = urllib.parse.urlencode({"pathname": pathname})
    url = f"{BLOB_API.rstrip('/')}/?{query}"
    status, _hdrs, body = _request(
        "PUT",
        url,
        data=data,
        headers=_headers(
            {
                "x-vercel-blob-access": os.environ.get("ORS_BLOB_ACCESS", "private"),
                "x-content-type": content_type or "application/octet-stream",
                "x-add-random-suffix": "0",
                "x-allow-overwrite": "1",
                "content-type": content_type or "application/octet-stream",
            }
        ),
    )
    if status >= 300:
        raise RuntimeError(f"Vercel Blob upload failed ({status})")
    payload = json.loads(body.decode("utf-8") or "{}")
    blob_url = payload.get("url") or payload.get("downloadUrl")
    if not blob_url:
        raise RuntimeError("Vercel Blob upload did not return a URL")
    return blob_url


def blob_get(url_or_path: str) -> bytes:
    target = url_or_path
    if not target.startswith("http"):
        store_id = (_token().split("_")[3] if _token().count("_") >= 3 else "")
        access = os.environ.get("ORS_BLOB_ACCESS", "private")
        target = f"https://{store_id}.{access}.blob.vercel-storage.com/{target.lstrip('/')}"
    _status, _hdrs, body = _request("GET", target, headers=_headers())
    return body


def blob_delete(url_or_path: str) -> None:
    if not url_or_path:
        return
    payload = json.dumps({"urls": [url_or_path]}).encode("utf-8")
    _request(
        "POST",
        f"{BLOB_API.rstrip('/')}/delete",
        data=payload,
        headers=_headers({"Content-Type": "application/json"}),
    )


def is_blob_ref(stored_name: str | None) -> bool:
    value = stored_name or ""
    return value.startswith(BLOB_PREFIX) or value.startswith("https://") and ".blob.vercel-storage.com" in value


def blob_ref(url: str) -> str:
    return url if url.startswith(BLOB_PREFIX) else f"{BLOB_PREFIX}{url}"


def blob_url(stored_name: str) -> str:
    if stored_name.startswith(BLOB_PREFIX):
        return stored_name[len(BLOB_PREFIX) :]
    return stored_name


def local_path(pid: int | None, stored_name: str) -> Path:
    root = runtime.files_root()
    if pid:
        folder = root / str(int(pid))
        folder.mkdir(parents=True, exist_ok=True)
        return folder / Path(stored_name).name
    root.mkdir(parents=True, exist_ok=True)
    return root / Path(stored_name).name


def save_bytes(pid: int | None, stored_name: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    if blob_enabled():
        prefix = f"projects/{int(pid)}" if pid else "files"
        url = blob_put(f"{prefix}/{Path(stored_name).name}", data, content_type)
        return blob_ref(url)
    path = local_path(pid, stored_name)
    path.write_bytes(data)
    return Path(stored_name).name


def read_bytes(pid: int | None, stored_name: str) -> bytes:
    if is_blob_ref(stored_name):
        return blob_get(blob_url(stored_name))
    path = local_path(pid, stored_name)
    if not path.is_file():
        raise FileNotFoundError(stored_name)
    return path.read_bytes()


def delete_bytes(pid: int | None, stored_name: str) -> None:
    if not stored_name:
        return
    if is_blob_ref(stored_name):
        try:
            blob_delete(blob_url(stored_name))
        except Exception:
            pass
        return
    path = local_path(pid, stored_name)
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def list_local_files(pid: int | None) -> list[Path]:
    root = runtime.files_root() / str(int(pid)) if pid else runtime.files_root()
    if not root.exists():
        return []
    return [p for p in root.rglob("*") if p.is_file()]


def save_backup_file(kind: str, filename: str, data: bytes) -> Path:
    """Persist a backup archive. Blob keeps a durable copy; disk/tmp is the working copy."""
    folder = runtime.backups_root() / kind
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / Path(filename).name
    dest.write_bytes(data)
    if blob_enabled():
        blob_put(f"backups/{kind}/{dest.name}", data, "application/octet-stream")
    return dest


def load_backup_file(kind: str, filename: str) -> Path:
    folder = runtime.backups_root() / kind
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / Path(filename).name
    if dest.is_file():
        return dest
    if blob_enabled():
        store_id = runtime.blob_token().split("_")[3] if runtime.blob_token().count("_") >= 3 else ""
        access = os.environ.get("ORS_BLOB_ACCESS", "private")
        url = f"https://{store_id}.{access}.blob.vercel-storage.com/backups/{kind}/{Path(filename).name}"
        dest.write_bytes(blob_get(url))
        return dest
    raise FileNotFoundError(filename)


def list_backup_files(kind: str, suffix: str) -> list[Path]:
    folder = runtime.backups_root() / kind
    folder.mkdir(parents=True, exist_ok=True)
    return sorted(folder.glob(f"*{suffix}"), key=lambda p: p.stat().st_mtime, reverse=True)
