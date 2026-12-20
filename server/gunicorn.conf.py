import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8080')}"
workers = 1
threads = 8
timeout = 180
graceful_timeout = 30
keepalive = 5
accesslog = "-"
errorlog = "-"
capture_output = True


def post_fork(server, worker):
    from pathlib import Path

    import ops
    from app import DB_PATH, FILES_DIR, app, init
    import projects as proj

    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    Path(FILES_DIR).mkdir(parents=True, exist_ok=True)
    Path(proj.PROJECTS_DIR).mkdir(parents=True, exist_ok=True)
    Path(proj.BACKUP_ROOT).mkdir(parents=True, exist_ok=True)
    with app.app_context():
        init()
    if not os.environ.get("VERCEL"):
        try:
            ops.start_scheduler()
        except Exception:
            server.log.warning("scheduler did not start")
