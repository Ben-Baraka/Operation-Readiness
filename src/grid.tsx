import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

export type Row = Record<string, unknown>;

export type SelectOption = string | { value: string; label: string };

export type Col = {
  key: string;
  label: string;
  type?: "text" | "number" | "select" | "date" | "file";
  options?: SelectOption[] | ((row: Row) => SelectOption[]);
  readOnly?: boolean;
  wrap?: boolean;
  width?: number;
  list?: boolean;
  filter?: boolean;
};

function asOption(raw: SelectOption): { value: string; label: string } | null {
  if (raw == null || raw === "") return null;
  if (typeof raw === "string") return { value: raw, label: raw };
  const value = String(raw.value ?? "");
  const label = String(raw.label ?? raw.value ?? "");
  if (!value && !label) return null;
  return { value, label };
}

function optionsOf(c: Col, row: Row): { value: string; label: string }[] {
  const raw = typeof c.options === "function" ? c.options(row) : c.options;
  if (!Array.isArray(raw)) return [];
  return raw.map(asOption).filter((o): o is { value: string; label: string } => !!o);
}

function optionText(label: string) {
  const i = String(label).indexOf(" · ");
  return i >= 0 ? String(label).slice(i + 3) : String(label);
}

function selectOptions(c: Col, row: Row): { value: string; label: string }[] {
  const current = String(row[c.key] ?? "");
  const opts = optionsOf(c, row);
  const list: { value: string; label: string }[] = [{ value: "", label: "—" }];
  const seen = new Set<string>();
  const add = (value: string, label: string) => {
    const key = `${value}\0${label}`;
    if (seen.has(key)) return;
    seen.add(key);
    list.push({ value, label });
  };
  for (const o of opts) add(o.value, o.label);
  if (current && !list.some((o) => o.value === current || o.label === current || optionText(o.label) === current)) {
    add(current, current);
  }
  return list;
}

function selectValue(current: string, opts: { value: string; label: string }[]) {
  if (opts.some((o) => o.value === current)) return current;
  const hit = opts.find((o) => o.label === current || optionText(o.label) === current);
  return hit ? hit.value : current;
}

export function csvCell(value: unknown) {
  const s = value == null ? "" : String(value);
  return `"${s.replace(/"/g, '""')}"`;
}

export function rowsToCsv(columns: { key: string; label: string }[], rows: Row[]) {
  const head = columns.map((c) => csvCell(c.label)).join(",");
  const body = rows.map((r) => columns.map((c) => csvCell(r[c.key])).join(",")).join("\r\n");
  return `${head}\r\n${body}`;
}

export function downloadText(filename: string, text: string, mime: string) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function exportRows(name: string, columns: { key: string; label: string }[], rows: Row[], format: "csv" | "excel") {
  const base = name.replace(/\s+/g, "-").toLowerCase();
  const csv = rowsToCsv(columns, rows);
  if (format === "excel") {
    downloadText(`${base}.csv`, `\uFEFF${csv}`, "text/csv;charset=utf-8");
    return;
  }
  downloadText(`${base}.csv`, csv, "text/csv");
}

function readWidths(key: string): Record<string, number> {
  try {
    return JSON.parse(localStorage.getItem(key) || "{}") as Record<string, number>;
  } catch {
    return {};
  }
}

function defaultListKeys(columns: Col[]): string[] {
  const marked = columns.filter((c) => c.list).map((c) => c.key);
  if (marked.length) return marked;
  return columns.filter((c) => c.type !== "file").slice(0, 6).map((c) => c.key);
}

function readColKeys(storeKey: string, allowed: Set<string>, fallback: string[]): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(storeKey) || "null");
    if (!Array.isArray(parsed)) return fallback;
    const keep = parsed.filter((k) => typeof k === "string" && allowed.has(k));
    return keep.length ? keep : fallback;
  } catch {
    return fallback;
  }
}

export function Grid({
  columns,
  rows,
  rowKey,
  onChange,
  onDelete,
  onCreate,
  createTemplate,
  extra,
  exportName,
  titleKey,
  onFileUpload,
  fileUrl,
  onDraftChange,
  initialFilters,
}: {
  columns: Col[];
  rows: Row[];
  rowKey: string;
  onChange: (row: Row, key: string, value: unknown) => void | Promise<void>;
  onDelete?: (row: Row) => void | Promise<void>;
  onCreate?: (row: Row) => void | Promise<void | Row>;
  createTemplate?: Row | (() => Row);
  extra?: (row: Row) => ReactNode;
  exportName?: string;
  titleKey?: string;
  onFileUpload?: (row: Row, file: File) => void | Promise<void>;
  fileUrl?: (row: Row) => string;
  onDraftChange?: (draft: Row, key: string, value: unknown) => Row;
  initialFilters?: Record<string, string>;
}) {
  const widthKey = `ors_colw_${exportName || rowKey}`;
  const colStoreKey = `ors_cols_${exportName || rowKey}`;
  const [sel, setSel] = useState("");
  const [q, setQ] = useState("");
  const [colFlt, setColFlt] = useState<Record<string, string>>(() => ({ ...(initialFilters || {}) }));
  const [widths, setWidths] = useState<Record<string, number>>(() => readWidths(widthKey));
  const [shownKeys, setShownKeys] = useState<string[]>(() => {
    const allowed = new Set(columns.map((c) => c.key));
    return readColKeys(colStoreKey, allowed, defaultListKeys(columns));
  });
  const [colMenu, setColMenu] = useState(false);
  const colMenuRef = useRef<HTMLDivElement>(null);
  const [drawerW, setDrawerW] = useState(() => Number(localStorage.getItem("ors_drawer_w") || 420));
  const [draft, setDraft] = useState<Row | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const live = useRef(false);
  const widthsRef = useRef(widths);
  widthsRef.current = widths;

  useEffect(() => {
    const allowed = new Set(columns.map((c) => c.key));
    setShownKeys(readColKeys(colStoreKey, allowed, defaultListKeys(columns)));
  }, [colStoreKey]);

  useEffect(() => {
    if (!colMenu) return;
    function onDoc(ev: MouseEvent) {
      if (colMenuRef.current && !colMenuRef.current.contains(ev.target as Node)) setColMenu(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [colMenu]);

  const listCols = useMemo(() => {
    const byKey = new Map(columns.map((c) => [c.key, c]));
    const picked = shownKeys.map((k) => byKey.get(k)).filter((c): c is Col => !!c);
    if (picked.length) return picked;
    return columns.filter((c) => c.list).slice(0, 6);
  }, [columns, shownKeys]);

  const filterCols = useMemo(() => {
    const marked = columns.filter((c) => c.filter);
    if (marked.length) return marked;
    return listCols.filter((c) => {
      const uniq = new Set(rows.map((r) => String(r[c.key] ?? "")).filter(Boolean));
      return uniq.size >= 2 && uniq.size <= 24;
    }).slice(0, 5);
  }, [columns, listCols, rows]);

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase();
    return rows.filter((r) => {
      for (const [k, v] of Object.entries(colFlt)) {
        if (v && String(r[k] ?? "") !== v) return false;
      }
      if (!s) return true;
      return Object.values(r).some((v) => String(v ?? "").toLowerCase().includes(s));
    });
  }, [rows, q, colFlt]);

  const selected = draft || (sel ? rows.find((r) => String(r[rowKey] ?? "") === sel) : null);
  const open = !!selected;

  useEffect(() => {
    document.documentElement.style.setProperty("--inspector-w", open ? `${drawerW}px` : "0px");
    localStorage.setItem("ors_drawer_w", String(drawerW));
    return () => document.documentElement.style.setProperty("--inspector-w", "0px");
  }, [open, drawerW]);

  useEffect(() => {
    setWidths(readWidths(widthKey));
  }, [widthKey]);

  useEffect(() => {
    if (isNew) return;
    if (!sel) {
      setDraft(null);
      return;
    }
    const row = rows.find((r) => String(r[rowKey] ?? "") === sel);
    if (row) setDraft({ ...row });
    else {
      setSel("");
      setDraft(null);
    }
  }, [rows, sel, isNew, rowKey]);

  function colW(c: Col) {
    return widths[c.key] || c.width || (c.wrap ? 220 : 140);
  }

  function setFilter(key: string, value: string) {
    setColFlt((prev) => {
      const next = { ...prev };
      if (!value) delete next[key];
      else next[key] = value;
      return next;
    });
  }

  function persistCols(next: string[]) {
    localStorage.setItem(colStoreKey, JSON.stringify(next));
    setShownKeys(next);
  }

  function toggleCol(key: string) {
    if (shownKeys.includes(key)) {
      if (shownKeys.length <= 1) return;
      persistCols(shownKeys.filter((k) => k !== key));
      return;
    }
    persistCols([...shownKeys, key]);
  }

  function resetCols() {
    localStorage.removeItem(colStoreKey);
    setShownKeys(defaultListKeys(columns));
  }

  function openRow(row: Row) {
    setIsNew(false);
    setErr("");
    setSel(String(row[rowKey] ?? ""));
    setDraft({ ...row });
  }

  function startCreate() {
    const base = typeof createTemplate === "function" ? createTemplate() : { ...(createTemplate || {}) };
    setIsNew(true);
    setErr("");
    setSel("");
    setDraft({ ...base, [rowKey]: base[rowKey] ?? "" });
  }

  function close() {
    setIsNew(false);
    setSel("");
    setDraft(null);
    setErr("");
  }

  async function save() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      if (isNew) {
        if (!onCreate) throw new Error("Create is not available");
        const created = (await onCreate(draft)) || {};
        const id = String(created[rowKey] ?? draft[rowKey] ?? "");
        setIsNew(false);
        if (id) {
          setSel(id);
          setDraft({ ...draft, ...created, [rowKey]: id });
        } else {
          close();
        }
      } else {
        const original = rows.find((r) => String(r[rowKey] ?? "") === sel) || draft;
        for (const c of columns) {
          if (c.readOnly || c.type === "file") continue;
          if (original[c.key] !== draft[c.key]) await onChange(original, c.key, draft[c.key]);
        }
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function startColResize(key: string, startX: number, startW: number) {
    live.current = true;
    function move(ev: MouseEvent) {
      if (!live.current) return;
      setWidths((w) => ({ ...w, [key]: Math.max(72, startW + ev.clientX - startX) }));
    }
    function up() {
      live.current = false;
      localStorage.setItem(widthKey, JSON.stringify(widthsRef.current));
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    }
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }

  function startDrawerResize(startX: number, startW: number) {
    live.current = true;
    function move(ev: MouseEvent) {
      if (!live.current) return;
      setDrawerW(Math.min(760, Math.max(320, startW - (ev.clientX - startX))));
    }
    function up() {
      live.current = false;
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    }
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  }

  const heading = selected ? String(selected[titleKey || rowKey] || (isNew ? "New record" : "Record")) : "";
  const statusCol = columns.find((c) => /status|class|priority|rag/i.test(c.key));

  return (
    <div className="table-card">
      <div className="table-toolbar">
        <input className="search" value={q} placeholder="Filter this table" onChange={(e) => setQ(e.target.value)} />
        {filterCols.map((c) => {
          const opts = Array.from(new Set(rows.map((r) => String(r[c.key] ?? "")).filter(Boolean))).sort();
          return (
            <select key={c.key} className="search filter-select" value={colFlt[c.key] || ""} onChange={(e) => setFilter(c.key, e.target.value)}>
              <option value="">{c.label}</option>
              {opts.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          );
        })}
        <span className="count">{filtered.length} of {rows.length} rows</span>
        <div className="col-picker" ref={colMenuRef}>
          <button type="button" className="btn compact outline" aria-expanded={colMenu} onClick={() => setColMenu((v) => !v)}>
            Columns
          </button>
          {colMenu && (
            <div className="col-picker-menu" role="menu">
              <div className="col-picker-head">
                <span>Table headers</span>
                <button type="button" className="linkish" onClick={resetCols}>Reset</button>
              </div>
              {columns.map((c) => {
                const on = shownKeys.includes(c.key);
                return (
                  <label key={c.key}>
                    <input
                      type="checkbox"
                      checked={on}
                      disabled={on && shownKeys.length === 1}
                      onChange={() => toggleCol(c.key)}
                    />
                    {c.label}
                  </label>
                );
              })}
            </div>
          )}
        </div>
        {onCreate && createTemplate && (
          <button type="button" className="btn compact" onClick={startCreate}>Add</button>
        )}
        <ExportButtons name={exportName || `ors-${rowKey}`} columns={columns} rows={filtered} />
      </div>
      <div className="table-scroll">
        <table className="grid summary">
          <colgroup>
            {listCols.map((c) => (
              <col key={c.key} style={{ width: colW(c) }} />
            ))}
          </colgroup>
          <thead>
            <tr>
              {listCols.map((c) => (
                <th key={c.key} style={{ width: colW(c), minWidth: colW(c) }}>
                  {c.label}
                  <i
                    className="col-resizer"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      startColResize(c.key, e.clientX, colW(c));
                    }}
                  />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => {
              const id = String(row[rowKey] ?? "");
              return (
                <tr key={id} className={sel === id && !isNew ? "sel" : ""} onClick={() => openRow(row)}>
                  {listCols.map((c) => (
                    <td
                      key={c.key}
                      className={c.wrap ? "wrap" : "clip"}
                      style={{ width: colW(c) }}
                      title={String(row[c.key] ?? "")}
                    >
                      {c.type === "file" ? (
                        row[c.key] ? String(row[c.key]) : "—"
                      ) : looksLikeStatus(c.key) ? (
                        <Badge value={row[c.key]} />
                      ) : (
                        String(row[c.key] ?? "—")
                      )}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <aside className={`inspector${open ? " open" : ""}`} style={{ width: drawerW }} aria-hidden={!open}>
        <div
          className="inspector-resizer"
          onMouseDown={(e) => {
            e.preventDefault();
            startDrawerResize(e.clientX, drawerW);
          }}
        />
        {selected && draft && (
          <>
            <header className="inspector-head">
              <button type="button" className="inspector-close" onClick={close} title="Close">×</button>
              <div>
                <h2>{heading}</h2>
                {statusCol && <Badge value={draft[statusCol.key]} />}
              </div>
            </header>
            <div className="inspector-body">
              <div className="inspector-grid">
                {columns.map((c) => {
                  const long = String(draft[c.key] ?? "").length > 48;
                  const area = !!c.wrap || (c.type !== "select" && c.type !== "number" && c.type !== "date" && c.type !== "file" && long);
                  const setField = (value: unknown) => {
                    setDraft(onDraftChange ? onDraftChange(draft, c.key, value) : { ...draft, [c.key]: value });
                  };
                  const selOpts = c.type === "select" ? selectOptions(c, draft) : [];
                  return (
                    <label key={c.key} className={`insp-field${area || c.type === "file" ? " wide" : ""}`}>
                      <span>{c.label}</span>
                      {c.type === "file" ? (
                        <FileField
                          name={String(draft[c.key] || draft.file_name || "")}
                          url={fileUrl?.(isNew ? draft : { ...selected, ...draft })}
                          disabled={isNew}
                          onUpload={onFileUpload && !isNew ? async (file) => {
                            await onFileUpload(selected, file);
                          } : undefined}
                        />
                      ) : c.readOnly && !isNew ? (
                        <div className="insp-static">{String(draft[c.key] ?? "—")}</div>
                      ) : c.type === "select" ? (
                        <select
                          value={selectValue(String(draft[c.key] ?? ""), selOpts)}
                          onChange={(e) => setField(e.target.value)}
                        >
                          {selOpts.map((o, i) => (
                            <option key={`${o.value}:${i}`} value={o.value}>{o.label}</option>
                          ))}
                        </select>
                      ) : area ? (
                        <textarea
                          value={draft[c.key] == null ? "" : String(draft[c.key])}
                          onChange={(e) => setField(e.target.value)}
                        />
                      ) : (
                        <input
                          type={c.type === "number" ? "number" : c.type === "date" ? "date" : "text"}
                          value={draft[c.key] == null ? "" : String(draft[c.key])}
                          onChange={(e) =>
                            setField(c.type === "number" ? Number(e.target.value) : e.target.value)
                          }
                        />
                      )}
                    </label>
                  );
                })}
              </div>
              {err && <p className="err">{err}</p>}
            </div>
            <footer className="inspector-foot">
              {extra && !isNew && extra(draft)}
              {onDelete && !isNew && (
                <button type="button" className="btn compact danger" onClick={() => onDelete(draft)}>Delete</button>
              )}
              <span className="grow" />
              <button type="button" className="btn compact outline" onClick={close}>Cancel</button>
              <button type="button" className="btn compact" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button>
            </footer>
          </>
        )}
      </aside>
    </div>
  );
}

function FileField({
  name,
  url,
  disabled,
  onUpload,
}: {
  name: string;
  url?: string;
  disabled?: boolean;
  onUpload?: (file: File) => void | Promise<void>;
}) {
  return (
    <div className="file-field">
      {name && url ? (
        <a className="file-link" href={url} target="_blank" rel="noreferrer">{name}</a>
      ) : (
        <span className="insp-static">{name || "No file stored"}</span>
      )}
      {onUpload && !disabled && (
        <label className="btn compact outline file-btn">
          {name ? "Replace" : "Upload"}
          <input
            type="file"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onUpload(f);
              e.target.value = "";
            }}
          />
        </label>
      )}
      {disabled && <span className="muted">Save the record first, then attach a file.</span>}
    </div>
  );
}

export function ExportButtons({
  name,
  columns,
  rows,
}: {
  name: string;
  columns: { key: string; label: string }[];
  rows: Row[];
}) {
  return (
    <span className="export-group">
      <button type="button" className="btn compact outline" onClick={() => exportRows(name, columns, rows, "csv")}>CSV</button>
      <button type="button" className="btn compact outline" onClick={() => exportRows(name, columns, rows, "excel")}>Excel</button>
    </span>
  );
}

function looksLikeStatus(key: string) {
  return /status|class|priority|ageing|rag|result/i.test(key);
}

export function Badge({ value }: { value: unknown }) {
  const raw = String(value ?? "");
  const token = raw.split(/[\s-]/)[0] || "";
  return <span className={`badge ${token}`}>{raw || "—"}</span>;
}
