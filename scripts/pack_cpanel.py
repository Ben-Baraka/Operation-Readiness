"""Build a zip you can extract into a cPanel Python application root."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "deploy" / "ors-cpanel"
ZIP_PATH = ROOT / "deploy" / "Operational-Readiness-cPanel.zip"


def copy(src: Path, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        shutil.copy2(src, dest)


def main():
    dist = ROOT / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("dist/ is missing. Run npm run build first.")

    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)

    copy(ROOT / "passenger_wsgi.py", STAGE / "passenger_wsgi.py")
    copy(ROOT / ".htaccess", STAGE / ".htaccess")
    copy(ROOT / "INSTALL.txt", STAGE / "INSTALL.txt")
    copy(ROOT / "requirements.txt", STAGE / "requirements.txt")
    copy(ROOT / "server" / "app.py", STAGE / "server" / "app.py")
    copy(ROOT / "server" / "ops.py", STAGE / "server" / "ops.py")
    copy(ROOT / "src" / "data" / "matrix.json", STAGE / "src" / "data" / "matrix.json")
    copy(dist, STAGE / "dist")
    copy(dist, STAGE / "public")
    (STAGE / "data" / "files").mkdir(parents=True, exist_ok=True)
    (STAGE / "data" / "backups").mkdir(parents=True, exist_ok=True)
    (STAGE / "tmp").mkdir(parents=True, exist_ok=True)
    (STAGE / "data" / ".gitkeep").write_text("", encoding="utf-8")

    ZIP_PATH.parent.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for path in STAGE.rglob("*"):
            if path.is_file():
                z.write(path, path.relative_to(STAGE))
    print(f"Wrote {ZIP_PATH} ({ZIP_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
