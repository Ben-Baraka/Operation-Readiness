# Operational Readiness

Working system from the Operational Readiness System Matrix.

Local development stores data in SQLite (`data/ors.sqlite`) and uploaded files in `data/files/`. On Vercel, set `DATABASE_URL` (Neon Postgres) and `BLOB_READ_WRITE_TOKEN` (Vercel Blob) so data and files persist across serverless invocations.

## Sign in

There is no public sign-up. Use the built-in administrator:

- Username: `Admin`
- Password: `Apex-Admin-2026` unless you set `ORS_ADMIN_PASSWORD`

Only Admin can add users (Admin page). A password is generated for each new account and can be edited before save.

## Run locally

```bat
python -m pip install -r requirements.txt
npm install
run.bat
```

Open http://localhost:5174

SQLite is used when `DATABASE_URL` and `DATABASE_URL_UNPOOLED` are unset. Local uploads stay on disk unless `BLOB_READ_WRITE_TOKEN` is set.

## Vercel (Hobby)

This repo is a Vite React UI plus a Flask API.

1. Import `Ben-Baraka/Operation-Readiness` into Vercel.
2. Framework Preset can stay at the values in `vercel.json` (`framework: null`, build `npm run build`, output `dist`).
3. Attach Neon Postgres from the Vercel Marketplace and a Vercel Blob store.
4. Set the environment variables below, then deploy.

The production build writes the UI to `dist`. Vercel serves those static files with an SPA fallback. `/api` and `/api/*` rewrite to the Flask function in `api/index.py`, which restores the original `/api/...` path.

Python is pinned to 3.12 in `.python-version`.

On Vercel the in-process scheduler is disabled. A Hobby cron hits `/api/cron/ops` once a day at 02:00 UTC (`0 2 * * *`). The request must send `Authorization: Bearer <CRON_SECRET>`.

Backup and restore working files are written under `/tmp` on Vercel because the deployment filesystem is read-only. Durable copies of backups go to Blob when `BLOB_READ_WRITE_TOKEN` is set.

### Environment variables

| Name | Required on Vercel | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Required for persistent data | Neon pooled Postgres URL from the Vercel Marketplace. Used when `DATABASE_URL_UNPOOLED` is unset. |
| `DATABASE_URL_UNPOOLED` | Optional, preferred when present | Direct Neon URL. Schema init, locking, and queries prefer this value. |
| `BLOB_READ_WRITE_TOKEN` | Required for persistent uploads | Vercel Blob read-write token. Uploads, authenticated Flask downloads, and deletes use Blob when this is set. |
| `ORS_ADMIN_PASSWORD` | Required | Password for the built-in Admin account. |
| `ORS_SECRET` | Required | Flask secret key. Use a long random string. |
| `CRON_SECRET` | Required | Shared secret for `/api/cron/ops`. Vercel sends it as `Authorization: Bearer …`. |
| `ORS_ADMIN_USER` | Optional | Admin username. Defaults to `Admin`. |
| `ORS_ORIGIN` | Optional | Extra CORS origins, comma-separated, if the UI is served from another host. |

`DATABASE_URL` / `DATABASE_URL_UNPOOLED` and `BLOB_READ_WRITE_TOKEN` are optional for local development.

## Google Cloud Run

The repo includes a `Dockerfile`. In Cloud Run, deploy from GitHub and choose **Dockerfile** (not Buildpacks). First build compiles the React UI, then starts Flask with gunicorn on `$PORT`.

Use **1 instance** (min and max). SQLite lives on the container disk and is not shared across instances.

```bat
gcloud run deploy operational-readiness --source . --region us-central1 --allow-unauthenticated
```

## cPanel

Use `deploy/Operational-Readiness-cPanel.zip` and follow `INSTALL.txt` inside the zip.
The host must provide **Setup Python App** (Passenger). PHP-only hosting will not run this system.
