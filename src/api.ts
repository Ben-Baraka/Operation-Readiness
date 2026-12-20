const TOKEN = "ors_token";
const PROJECT = "ors_project";

export function token(): string | null {
  return localStorage.getItem(TOKEN);
}

export function setToken(t: string | null) {
  if (t) localStorage.setItem(TOKEN, t);
  else localStorage.removeItem(TOKEN);
}

export function projectId(): string | null {
  return localStorage.getItem(PROJECT);
}

export function setProjectId(id: string | number | null) {
  if (id != null && id !== "") localStorage.setItem(PROJECT, String(id));
  else localStorage.removeItem(PROJECT);
}

function sessionHeaders(headers: Headers) {
  const t = token();
  if (t) headers.set("X-Session", t);
  const p = projectId();
  if (p) headers.set("X-Project-Id", p);
}

export async function apiUpload(path: string, file: File) {
  const headers = new Headers();
  sessionHeaders(headers);
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(path, { method: "POST", body, headers, credentials: "include" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

export function documentFileUrl(docId: string) {
  const q = new URLSearchParams();
  const t = token();
  const p = projectId();
  if (t) q.set("session", t);
  if (p) q.set("project", p);
  const qs = q.toString();
  return `/api/documents/${encodeURIComponent(docId)}/file${qs ? `?${qs}` : ""}`;
}

export async function api(path: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  sessionHeaders(headers);
  const res = await fetch(path, { ...init, headers, credentials: "include" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

export function backupDownloadUrl(projectIdValue: number, filename: string) {
  const q = new URLSearchParams();
  const t = token();
  if (t) q.set("session", t);
  return `/api/projects/${projectIdValue}/backups/${encodeURIComponent(filename)}?${q.toString()}`;
}
