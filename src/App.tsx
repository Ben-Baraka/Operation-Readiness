import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { api, apiUpload, backupDownloadUrl, documentFileUrl, projectId, setProjectId, setToken } from "./api";
import { Badge, ExportButtons, Grid, type Col } from "./grid";

type User = { id: number; name: string; email: string; role: string; project_ids?: number[] };
type Project = {
  id: number;
  code: string;
  name: string;
  site: string;
  description: string;
  owner: string;
  status: string;
  seed: string;
  created_at: string;
  created_by: string;
  counts?: { assets: number; fmeca: number; actions: number; readiness: number; documents: number };
};

const PROJECT_PAGES = new Set([
  "dashboard", "assets", "asset", "fmeca", "tasks", "inspect", "actions", "orders", "order", "woanalysis", "readiness",
  "punches", "spares", "documents", "training", "changelog",
]);

type Route = { page: string; assetId: string; className: string; actionLine: string; orderNo: string };

function parseRoute(hash: string): Route {
  const h = (hash || "").replace(/^#/, "") || "projects";
  const decode = (s: string) => {
    try { return decodeURIComponent(s); } catch { return s; }
  };
  const empty = { assetId: "", className: "", actionLine: "", orderNo: "" };
  if (h.startsWith("asset/")) {
    return { page: "asset", ...empty, assetId: decode(h.slice(6)) };
  }
  if (h.startsWith("order/")) {
    return { page: "order", ...empty, orderNo: decode(h.slice(6)) };
  }
  if (h === "orders/analysis" || h === "woanalysis") {
    return { page: "woanalysis", ...empty };
  }
  const cls = h.match(/^assets\/class\/(.+)$/);
  if (cls) return { page: "assets", ...empty, className: decode(cls[1]) };
  const line = h.match(/^actions\/line\/(\d+)$/);
  if (line) return { page: "actions", ...empty, actionLine: line[1] };
  return { page: h, ...empty };
}

function equipmentOf(assets: any[]) {
  const eq = assets.filter((a) => String(a.level || "").startsWith("5"));
  if (eq.length) return eq;
  return assets.filter((a) => {
    const lvl = String(a.level || "");
    return !/^[1-4]/.test(lvl) && !lvl.startsWith("6");
  });
}

function classFamily(equipClass: string) {
  const raw = String(equipClass || "").trim() || "Unclassified";
  return (raw.split(/\s+[-–—]\s+/)[0] || raw).trim();
}

function matchesClassFamily(equipClass: string, filter: string) {
  if (!filter) return true;
  const raw = String(equipClass || "").trim();
  return raw === filter || classFamily(raw) === filter || classFamily(raw) === classFamily(filter);
}

function classGroups(assets: any[]) {
  const map = new Map<string, any[]>();
  for (const a of equipmentOf(assets)) {
    const k = classFamily(a.equip_class);
    if (!map.has(k)) map.set(k, []);
    map.get(k)!.push(a);
  }
  for (const list of map.values()) {
    list.sort((a, b) => String(a.asset_id || "").localeCompare(String(b.asset_id || "")));
  }
  return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

type ProjView = "list" | "small" | "medium" | "large";

const NAV = [
  {
    id: "overview",
    group: "Overview",
    items: [
      { id: "guide", label: "Guide", code: "START", icon: "guide" },
      { id: "projects", label: "Projects", code: "PJ", icon: "proj" },
      { id: "dashboard", label: "Dashboard", code: "M11", icon: "dash" },
    ],
  },
  {
    id: "ops",
    group: "Operations",
    items: [
      { id: "assets", label: "Assets", code: "M01", icon: "assets" },
      { id: "fmeca", label: "FMECA", code: "M02", icon: "fmeca" },
      { id: "tasks", label: "Strategy", code: "M03", icon: "tasks" },
      { id: "inspect", label: "Inspect", code: "M04", icon: "inspect" },
      { id: "orders", label: "Work orders", code: "M14", icon: "orders" },
      { id: "actions", label: "Actions", code: "M05", icon: "actions" },
      { id: "readiness", label: "Readiness", code: "M06", icon: "ready" },
    ],
  },
  {
    id: "handover",
    group: "Handover",
    items: [
      { id: "punches", label: "Punches", code: "M07", icon: "punch" },
      { id: "spares", label: "Spares", code: "M08", icon: "spares" },
      { id: "documents", label: "Documents", code: "M09", icon: "docs" },
      { id: "training", label: "Training", code: "M10", icon: "train" },
    ],
  },
  {
    id: "system",
    group: "System",
    items: [
      { id: "admin", label: "Admin", code: "M12", icon: "admin" },
      { id: "changelog", label: "Change log", code: "RPT", icon: "log" },
      { id: "integration", label: "Integration", code: "M13", icon: "integ" },
      { id: "library", label: "Library", code: "L1–6", icon: "lib" },
      { id: "scoring", label: "Scoring", code: "RCM", icon: "score" },
      { id: "spec", label: "Spec", code: "WF", icon: "spec" },
    ],
  },
];

function useTheme() {
  const [theme, setTheme] = useState(() => localStorage.getItem("ors_theme") || "day");
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("ors_theme", theme);
  }, [theme]);
  return { theme, toggle: () => setTheme(theme === "day" ? "night" : "day") };
}

export default function App() {
  const { theme, toggle } = useTheme();
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [page, setPage] = useState(() => location.hash.slice(1) || "projects");
  const [picks, setPicks] = useState<Record<string, string[]>>({});
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [lib, setLib] = useState<any>(null);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("ors_dock") === "1");
  const [mobileNav, setMobileNav] = useState(false);
  const [userMenu, setUserMenu] = useState(false);
  const [navAssets, setNavAssets] = useState<any[]>([]);
  const [assetNavOpen, setAssetNavOpen] = useState(true);
  const [orderNavOpen, setOrderNavOpen] = useState(true);
  const [openEqClasses, setOpenEqClasses] = useState<Record<string, boolean>>({});
  const clock = useClock();
  const ops = useOpsStatus(!!user);
  const route = useMemo(() => parseRoute(page), [page]);

  useEffect(() => {
    api("/api/auth/me")
      .then((d) => setUser(d.user))
      .catch(() => setUser(null))
      .finally(() => setReady(true));
  }, []);

  useEffect(() => {
    const onHash = () => setPage(location.hash.slice(1) || "projects");
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    if (!user) return;
    setProject(null);
    setProjectId(null);
    location.hash = "projects";
    setPage("projects");
    api("/api/picklists").then(setPicks).catch(() => {});
    api("/api/library").then(setLib).catch(() => {});
    api("/api/projects")
      .then((list: Project[]) => setProjects(list))
      .catch(() => {});
  }, [user]);

  useEffect(() => {
    localStorage.setItem("ors_dock", collapsed ? "1" : "0");
  }, [collapsed]);

  useEffect(() => {
    if (!project) {
      setNavAssets([]);
      return;
    }
    api("/api/assets").then(setNavAssets).catch(() => setNavAssets([]));
  }, [project?.id]);

  function refreshAssets() {
    if (!project) {
      setNavAssets([]);
      return;
    }
    api("/api/assets").then(setNavAssets).catch(() => setNavAssets([]));
  }

  const isAdmin = user?.role === "System Admin";
  const nav = useMemo(() => {
    if (!project) {
      const items = [
        { id: "projects", label: "Projects", code: "PJ", icon: "proj" },
        ...(isAdmin ? [{ id: "admin", label: "Admin", code: "M12", icon: "admin" }] : []),
      ];
      return [{ id: "lobby", group: "Workspace", items }];
    }
    return isAdmin ? NAV : NAV.map((g) => ({ ...g, items: g.items.filter((it) => it.id !== "admin") }));
  }, [isAdmin, project]);
  const current = useMemo(() => {
    const id = route.page === "asset" ? "assets" : (route.page === "order" || route.page === "woanalysis") ? "orders" : route.page;
    return nav.flatMap((g) => g.items).find((it) => it.id === id);
  }, [nav, route.page]);
  const assetGroups = useMemo(() => classGroups(navAssets), [navAssets]);
  const workTitle = route.page === "asset"
    ? (navAssets.find((a) => a.asset_id === route.assetId)?.asset_id || "Equipment")
    : route.page === "order"
      ? (route.orderNo || "Work order")
      : route.page === "woanalysis"
        ? "Analysis"
        : route.className || current?.label || "Projects";

  function go(id: string) {
    location.hash = id;
    setPage(id);
    setMobileNav(false);
  }

  function chooseProject(p: Project) {
    setProjectId(p.id);
    setProject(p);
  }

  function leaveProject() {
    setProject(null);
    setProjectId(null);
    go("projects");
  }

  async function reloadProjects(selectId?: number) {
    const list: Project[] = await api("/api/projects");
    setProjects(list);
    const id = selectId || Number(projectId() || 0);
    const match = list.find((p) => p.id === id) || null;
    if (match) {
      setProjectId(match.id);
      setProject(match);
    } else {
      setProject(null);
      setProjectId(null);
    }
    return list;
  }

  async function signOut() {
    await api("/api/auth/logout", { method: "POST" });
    setToken(null);
    setProjectId(null);
    setProject(null);
    setUser(null);
  }

  if (!ready) {
    return (
      <div className="auth">
        <div className="auth-card">
          <p className="eyebrow">Kamoto Copper Company</p>
          <h1>Operational Readiness</h1>
          <p className="lede">Loading workspace…</p>
        </div>
      </div>
    );
  }
  if (!user) return <Auth onIn={(u, t) => { setToken(t); setUser(u); setProject(null); setProjectId(null); location.hash = "projects"; setPage("projects"); }} theme={theme} toggle={toggle} />;

  const initials = user.name.split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase();

  return (
    <div className="app">
      <div className={`app-body${collapsed ? " collapsed" : ""}${mobileNav ? " show-nav" : ""}`}>
        <nav className="nav-dock">
          <div className="nav-top">
            <div className="nav-brand">
              <span className="nav-mark" aria-hidden="true"><BrandMark /></span>
              <div className="nav-site">{project ? project.name : "Operational Readiness"}</div>
              <button
                type="button"
                className="nav-collapse"
                title={collapsed ? "Expand menu" : "Collapse menu"}
                onClick={() => {
                  if (window.innerWidth < 960) setMobileNav((v) => !v);
                  else setCollapsed((v) => !v);
                }}
              >
                <CollapseIcon />
              </button>
            </div>
            <button
              type="button"
              className="nav-home"
              onClick={() => { if (project) leaveProject(); else go("projects"); }}
              title={project ? "Sign out of project" : "Projects"}
            >
              <HomeIcon />
              <span>{project ? "Sign out of project" : "Projects"}</span>
            </button>
          </div>
          <div className="nav-mid">
            {nav.map((g) => (
              <div className="nav-section" key={g.id}>
                {g.group && <div className="nav-group">{g.group}</div>}
                {g.items.map((it) => {
                  const assetActive = it.id === "assets" && (route.page === "assets" || route.page === "asset");
                  const orderActive = it.id === "orders" && (route.page === "orders" || route.page === "order" || route.page === "woanalysis");
                  return (
                    <div key={it.id}>
                      <button
                        type="button"
                        title={it.label}
                        className={`nav-item${route.page === it.id || assetActive || orderActive ? " active" : ""}${it.id === "assets" || it.id === "orders" ? " nav-parent" : ""}`}
                        onClick={() => go(it.id)}
                      >
                        <NavIcon name={it.icon} />
                        <span>{it.label}</span>
                        {it.id === "assets" && project && (
                          <span
                            className="nav-chevron"
                            title={assetNavOpen ? "Hide equipment" : "Show equipment"}
                            onClick={(e) => { e.stopPropagation(); setAssetNavOpen((v) => !v); }}
                          >
                            <ChevronIcon open={assetNavOpen} />
                          </span>
                        )}
                        {it.id === "orders" && project && (
                          <span
                            className="nav-chevron"
                            title={orderNavOpen ? "Hide work-order pages" : "Show work-order pages"}
                            onClick={(e) => { e.stopPropagation(); setOrderNavOpen((v) => !v); }}
                          >
                            <ChevronIcon open={orderNavOpen} />
                          </span>
                        )}
                      </button>
                      {it.id === "assets" && project && assetNavOpen && (
                        <div className="nav-sub">
                          {assetGroups.map(([cls, items]) => {
                            const classActive = (route.page === "assets" && !!route.className && (route.className === cls || classFamily(route.className) === cls))
                              || (route.page === "asset" && items.some((a) => a.asset_id === route.assetId));
                            const classOpen = openEqClasses[cls] !== undefined ? openEqClasses[cls] : classActive;
                            return (
                              <div key={cls}>
                                <button
                                  type="button"
                                  className={`nav-sub-head${classActive ? " active" : ""}`}
                                  title={cls}
                                  onClick={() => go(`assets/class/${cls}`)}
                                >
                                  <span
                                    className="nav-chevron"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setOpenEqClasses((prev) => ({ ...prev, [cls]: !classOpen }));
                                    }}
                                  >
                                    <ChevronIcon open={classOpen} />
                                  </span>
                                  {cls}
                                </button>
                                {classOpen && items.map((a) => (
                                  <button
                                    key={a.asset_id}
                                    type="button"
                                    title={a.description || a.asset_id}
                                    className={`nav-sub-item${route.assetId === a.asset_id ? " active" : ""}`}
                                    onClick={() => go(`asset/${a.asset_id}`)}
                                  >
                                    <span>{a.asset_id}{a.description ? ` · ${a.description}` : ""}</span>
                                  </button>
                                ))}
                              </div>
                            );
                          })}
                          {!assetGroups.length && <div className="nav-sub-head">No equipment yet</div>}
                        </div>
                      )}
                      {it.id === "orders" && project && orderNavOpen && (
                        <div className="nav-sub">
                          <button
                            type="button"
                            className={`nav-sub-item${route.page === "orders" ? " active" : ""}`}
                            onClick={() => go("orders")}
                          >
                            <span>Orders</span>
                          </button>
                          <button
                            type="button"
                            className={`nav-sub-item${route.page === "woanalysis" ? " active" : ""}`}
                            onClick={() => go("orders/analysis")}
                          >
                            <span>Analysis</span>
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
          <div className="nav-bottom">
            {userMenu && (
              <div className="nav-user-menu">
                {ops && (
                  <button type="button" onClick={() => { go("integration"); setUserMenu(false); }}>
                    SNTP {ops.sntp?.status === "ok" ? `${ops.sntp.offset_ms} ms` : "offline"}
                  </button>
                )}
                <button type="button" onClick={() => { toggle(); setUserMenu(false); }}>
                  {theme === "night" ? "Night on" : "Night off"}
                </button>
                <button type="button" onClick={signOut}>Sign out</button>
              </div>
            )}
            <div className="nav-user">
              <span className="avatar">{initials}</span>
              <div className="nav-user-text">
                <b>{user.name}</b>
                <small>{user.role}</small>
              </div>
              <button type="button" className="nav-kebab" title="Account" onClick={() => setUserMenu((v) => !v)}>
                <KebabIcon />
              </button>
            </div>
          </div>
        </nav>
        <main className="workspace">
          <div className="work-head">
            <button
              type="button"
              className="nav-collapse"
              title="Menu"
              onClick={() => {
                if (window.innerWidth < 960) setMobileNav((v) => !v);
                else setCollapsed((v) => !v);
              }}
            >
              <MenuIcon />
            </button>
            <span className="work-title">{workTitle}</span>
            <div className="header-right">
              {project && (
                <select
                  className="project-switch"
                  value={project.id}
                  title="Current project"
                  onChange={(e) => {
                    if (!e.target.value) {
                      leaveProject();
                      return;
                    }
                    const next = projects.find((p) => String(p.id) === e.target.value);
                    if (next) chooseProject(next);
                  }}
                >
                  <option value="">Sign out of project</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>{p.code} — {p.name}</option>
                  ))}
                </select>
              )}
              <span className="clock">{clock}</span>
            </div>
          </div>
          {route.page === "guide" && project && <Guide go={go} name={user.name} isAdmin={isAdmin} />}
          {route.page === "projects" && (
            <Projects
              isAdmin={isAdmin}
              current={project}
              projects={projects}
              onOpen={(p) => { chooseProject(p); go("dashboard"); }}
              onLeave={leaveProject}
              onReload={reloadProjects}
            />
          )}
          {PROJECT_PAGES.has(route.page) && !project && <NeedProject onGo={() => go("projects")} />}
          {project && route.page === "dashboard" && <Dashboard key={project.id} go={go} />}
          {project && route.page === "assets" && (
            <Assets
              key={`${project.id}:${route.className}`}
              picks={picks}
              lib={lib}
              classFilter={route.className}
              go={go}
              onChanged={refreshAssets}
            />
          )}
          {project && route.page === "asset" && (
            <AssetWindow
              key={route.assetId}
              assetId={route.assetId}
              picks={picks}
              lib={lib}
              go={go}
              onChanged={refreshAssets}
            />
          )}
          {project && route.page === "fmeca" && <Fmeca key={project.id} picks={picks} lib={lib} go={go} />}
          {project && route.page === "orders" && <WorkOrders key={project.id} lib={lib} go={go} />}
          {project && route.page === "woanalysis" && <OrderAnalysis key={project.id} go={go} />}
          {project && route.page === "order" && (
            <WorkOrderWindow key={route.orderNo} orderNo={route.orderNo} picks={picks} lib={lib} go={go} />
          )}
          {project && route.page === "tasks" && <Tasks key={project.id} picks={picks} lib={lib} />}
          {project && route.page === "inspect" && <Inspect key={project.id} picks={picks} lib={lib} />}
          {project && route.page === "actions" && (
            <Actions key={`${project.id}:${route.actionLine}`} picks={picks} lib={lib} go={go} lineFilter={route.actionLine} />
          )}
          {project && route.page === "readiness" && <Readiness key={project.id} />}
          {project && route.page === "punches" && <Punches key={project.id} />}
          {project && route.page === "spares" && <Spares key={project.id} />}
          {project && route.page === "documents" && <Documents key={project.id} />}
          {project && route.page === "training" && <Training key={project.id} />}
          {route.page === "admin" && isAdmin && <Admin />}
          {project && route.page === "changelog" && <ChangeLog key={project.id} />}
          {project && route.page === "integration" && <Integration user={user} />}
          {project && route.page === "library" && <Library />}
          {project && route.page === "scoring" && <Scoring />}
          {project && route.page === "spec" && <Spec />}
        </main>
      </div>
    </div>
  );
}

function useClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  return now.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

function useOpsStatus(enabled: boolean) {
  const [s, setS] = useState<any>(null);
  useEffect(() => {
    if (!enabled) return;
    const load = () => api("/api/ops/status").then(setS).catch(() => {});
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [enabled]);
  return s;
}

function PageHead({ kicker, title, lede, extra }: { kicker: string; title: string; lede?: string; extra?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <p className="eyebrow">{kicker}</p>
        <h1>{title}</h1>
        {lede && <p className="lede">{lede}</p>}
      </div>
      {extra}
    </div>
  );
}

function Guide({ go, name, isAdmin }: { go: (id: string) => void; name: string; isAdmin: boolean }) {
  const modules: { id: string; code: string; title: string; text: string }[] = [
    { id: "projects", code: "PJ", title: "Projects", text: "Add a plant or contract. Operational registers are unique per project. Users, library, scoring and integration stay shared. Backup and restore a single project from this page." },
    { id: "dashboard", code: "M11", title: "Dashboard", text: "Plant score, open P1 actions, overdue work, FMECA coverage, CMMS load, inspection fails, punch A items and spares gaps. Use it as the daily snapshot, then jump into the register that needs work." },
    { id: "assets", code: "M01", title: "Asset register", text: "ISO 14224 equipment hierarchy. The Assets submenu groups tags under a broad type (Pump, Mill, Conveyor) — not slurry vs centrifugal. Click a row to edit description, parent, class, status and criticality in the inspector." },
    { id: "fmeca", code: "M02", title: "FMECA", text: "RCM worksheet: specific equipment, function, functional failure, failure mode, effect, Hidden/Safety/Environment/Operational flags, decision-tree answers, proactive task, P-F interval and equipment condition. Functional failure and failure mode stay linked to the shared library." },
    { id: "tasks", code: "M03", title: "Maintenance strategy", text: "SAE JA1011 tasks that come out of FMECA. Frequency, trade, persons and man-hours calculate annual hours. This is the living strategy loaded to CMMS when the status is set." },
    { id: "inspect", code: "M04", title: "Inspect", text: "Route-sheet checkpoints. Record a pass/fail or a reading against min/max. A fail or out-of-range value raises an action automatically. Edit the sheet in the inspector like any other register." },
    { id: "orders", code: "M14", title: "Work orders", text: "Scan FMECA to raise proposed orders. Same equipment shares one order with several activities. Approve, disregard, or open the order window to add another FMECA line as a second activity." },
    { id: "orders/analysis", code: "M14", title: "Failure analysis", text: "TBF by tag and failure code. Opened from Work orders → Analysis. Mean TBF in months is the yellow figure on each card." },
    { id: "actions", code: "M05", title: "Actions", text: "Single proactive action register. Ageing is calculated from today. P1 and overdue items also appear on the dashboard. Capture owner, due date, evidence and percent complete in the inspector." },
    { id: "readiness", code: "M06", title: "Readiness", text: "ISO 55001 gate elements. Percent complete is the working input and must be evidence-backed. Overall score and RAG recalculate on every save. Open an element to attach evidence and an action reference." },
    { id: "punches", code: "M07", title: "Punches", text: "Commissioning defect list. Class A items block start-up. Keep owner, due date and status current so handover is honest." },
    { id: "spares", code: "M08", title: "Spares", text: "Warehouse readiness. Stock below minimum is a gap. Insurance spares and lead days live on the same line." },
    { id: "documents", code: "M09", title: "Documents", text: "Document register that stores the real file. Save the record first, then Upload in the inspector. Click the file name to open it in the browser (PDF and images in a tab)." },
    { id: "training", code: "M10", title: "Training", text: "People readiness. Track required competencies, gaps and assessor evidence so the plant is not started with untrained crews." },
    { id: "changelog", code: "RPT", title: "Change log", text: "Who changed what. Every create, edit, delete, login and restore is stored against the signed-in user, with field diffs where they exist. Filter by person, date, entity or action." },
    { id: "integration", code: "M13", title: "Integration", text: "SNTP clock, scheduled SQLite backup and mail. Only a system administrator can change these settings. Status of the time source is also shown in the top bar." },
    { id: "library", code: "L1–6", title: "Library", text: "Workshop defaults for equipment classes, failure modes, strategy, context, actions and instructions. Edit, add and export. Scores here are a starting point for the site workshop, not a substitute for it." },
    { id: "scoring", code: "RCM", title: "Scoring", text: "Severity, occurrence and detection conventions plus the RCM decision rules that pick Inspection, CBM, TBM, FF, RTF or Redesign." },
    { id: "spec", code: "WF", title: "Spec", text: "The written workflow and matrix notes that this system was built from. Read it when you need the original rule, not a working register." },
  ];
  if (isAdmin) {
    const i = Math.max(modules.findIndex((m) => m.id === "changelog"), 0);
    modules.splice(i, 0, {
      id: "admin",
      code: "M12",
      title: "Admin",
      text: "Only System Admin can add users and grant them specific projects. There is no public sign-up. Name, email/username, role, project access and a generated password (editable) are set here.",
    });
  }

  return (
    <article className="guide">
      <p className="eyebrow">Start here</p>
      <h1>How to use Operational Readiness</h1>
      <p className="lede">Welcome, {name}. Scroll this page like a short manual. Open Guide from the menu any time you need it again. Sign in to a project you have been given; registers belong to that plant. Library, scoring and integration stay shared.</p>

      <div className="guide-toc">
        {[
          ["guide-projects", "Projects"],
          ["guide-screen", "The screen"],
          ["guide-work", "Working a register"],
          ["guide-modules", "Modules"],
          ["guide-accounts", "Accounts"],
        ].map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" })}
          >
            {label}
          </button>
        ))}
      </div>

      <section id="guide-projects">
        <h2>Projects</h2>
        <p>Each plant or contract is a project. Assets, FMECA, strategy, inspections, actions, readiness, punches, spares, documents, training and the change log are unique to that project. The workshop library, scoring, spec and the SNTP/mail host settings stay shared. People only see the projects an administrator has granted them.</p>
        <p>Sign in to a project from <b>Projects</b> to work its registers. Sign out of the project (header or the project card) to return to the list. System Admin can add a plant, assign people, and take backups. Restore replaces that project’s data, not other projects and not the user list.</p>
        <p>
          <button type="button" className="btn" onClick={() => go("projects")}>Open Projects</button>
        </p>
      </section>

      <section id="guide-screen">
        <h2>The screen</h2>
        <p>The left dock is the map of the plant system. The centre is a summary table — only the useful columns. Click a row and a dark inspector sticks to the right with every field. Nothing is selected, the inspector stays hidden. Night on/off is in the top bar; the header and menu stay dark in both themes, the centre follows night mode when it is on.</p>
        <ul>
          <li><b>Filter</b> the table with the search box or the dropdowns.</li>
          <li><b>Columns</b> chooses which headers the table shows. The inspector still has every field.</li>
          <li><b>Drag</b> a column edge to resize. Widths are remembered.</li>
          <li><b>Add</b> opens a blank record in the inspector. Fill it, then Save.</li>
          <li><b>CSV / Excel</b> export the filtered rows. There is no JSON export.</li>
        </ul>
      </section>

      <section id="guide-work">
        <h2>Working a register</h2>
        <p>Do not edit inside the grid. Select the line, change values in the inspector, then Save. Long text grows in a resizable box. Delete is in the inspector footer and asks for confirmation where it matters.</p>
        <p>Documents are the exception for files: create or open the row, Save if it is new, then Upload. The stored file opens in the browser when you click its name.</p>
        <p>
          <button type="button" className="btn" onClick={() => go("dashboard")}>Open the dashboard</button>
        </p>
      </section>

      <section id="guide-modules">
        <h2>Modules</h2>
        <p>Work in this order for a new plant: assets → FMECA → strategy → inspect and actions → readiness gates → punches, spares, documents and training. Libraries and scoring feed the workshop. The change log is the audit trail.</p>
        <div className="guide-mods">
          {modules.map((m) => (
            <button type="button" className="guide-mod" key={m.id} onClick={() => go(m.id)}>
              <span className="eyebrow">{m.code}</span>
              <strong>{m.title}</strong>
              <span>{m.text}</span>
            </button>
          ))}
        </div>
      </section>

      <section id="guide-accounts">
        <h2>Accounts</h2>
        <p>Sign-in is username plus password. The built-in administrator is <b>Admin</b>. Only that administrator (System Admin) can create more people and grant them specific projects. New accounts get a generated password you can edit before you save — copy it and give it to the user. They sign in with their email or name, then only the assigned plants appear.</p>
        {isAdmin ? (
          <p><button type="button" className="btn outline" onClick={() => go("admin")}>Open Admin to add a user</button></p>
        ) : (
          <p>If you cannot sign in, ask an administrator to issue an account. There is no self-registration.</p>
        )}
      </section>
    </article>
  );
}

function NeedProject({ onGo }: { onGo: () => void }) {
  return (
    <div className="page-head">
      <div>
        <p className="eyebrow">Project required</p>
        <h1>Select a project</h1>
        <p className="lede">Registers are stored per project. Sign in to a project you have been given — you will not see another plant’s assets, FMECA or actions.</p>
        <p><button type="button" className="btn" onClick={onGo}>Open Projects</button></p>
      </div>
    </div>
  );
}

function ProjectPeople({ project }: { project: Project }) {
  const [members, setMembers] = useState<User[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);

  async function reload() {
    const data = await api(`/api/projects/${project.id}/members`);
    setMembers(data.members || []);
    setUsers(await api("/api/users"));
  }
  useEffect(() => { reload().catch(() => { setMembers([]); setUsers([]); }); }, [project.id]);

  const available = users.filter((u) => u.role !== "System Admin" && !members.some((m) => m.id === u.id));

  async function grant() {
    if (!pick) return;
    setBusy(true);
    try {
      const data = await api(`/api/projects/${project.id}/members`, { method: "POST", body: JSON.stringify({ user_id: Number(pick) }) });
      setMembers(data.members || []);
      setPick("");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(uid: number) {
    setBusy(true);
    try {
      const data = await api(`/api/projects/${project.id}/members/${uid}`, { method: "DELETE" });
      setMembers(data.members || []);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="project-people">
      <span className="eyebrow">Access</span>
      <p className="lede" style={{ margin: "4px 0 8px" }}>System Admin can always sign in. Grant everyone else below.</p>
      {members.length ? (
        <ul className="people-list">
          {members.map((m) => (
            <li key={m.id}>
              <span>{m.name} · {m.email}</span>
              <button type="button" className="btn compact outline" disabled={busy} onClick={() => revoke(m.id)}>Remove</button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="lede">No named people yet — only System Admin can sign in until you grant someone.</p>
      )}
      {available.length > 0 && (
        <div className="form-actions" style={{ marginTop: 8 }}>
          <select className="search" value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">Add a person…</option>
            {available.map((u) => (
              <option key={u.id} value={u.id}>{u.name} · {u.email}</option>
            ))}
          </select>
          <button type="button" className="btn compact" disabled={!pick || busy} onClick={grant}>Grant access</button>
        </div>
      )}
    </div>
  );
}

function Projects({
  isAdmin,
  current,
  projects,
  onOpen,
  onLeave,
  onReload,
}: {
  isAdmin: boolean;
  current: Project | null;
  projects: Project[];
  onOpen: (p: Project) => void;
  onLeave: () => void;
  onReload: (selectId?: number) => Promise<Project[]>;
}) {
  const [accessFor, setAccessFor] = useState<number | null>(null);
  const [view, setView] = useState<ProjView>(() => {
    const v = localStorage.getItem("ors_proj_view");
    return v === "list" || v === "small" || v === "medium" || v === "large" ? v : "list";
  });

  useEffect(() => {
    localStorage.setItem("ors_proj_view", view);
  }, [view]);
  const [form, setForm] = useState({ name: "", code: "", site: "", description: "", owner: "", seed: "empty" });
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [edit, setEdit] = useState<Project | null>(null);
  const [backups, setBackups] = useState<any[]>([]);
  const [backupFor, setBackupFor] = useState<Project | null>(current);

  async function loadBackups(p: Project) {
    setBackupFor(p);
    const data = await api(`/api/projects/${p.id}/backups`);
    setBackups(data.files || []);
  }

  useEffect(() => {
    if (current) loadBackups(current).catch(() => setBackups([]));
  }, [current?.id]);

  async function create(e: FormEvent) {
    e.preventDefault();
    setErr("");
    setBusy("create");
    try {
      const created = await api("/api/projects", { method: "POST", body: JSON.stringify(form) });
      setForm({ name: "", code: "", site: "", description: "", owner: "", seed: "empty" });
      await onReload();
      if (created?.id) {
        const p = (await api("/api/projects")) as Project[];
        const row = p.find((x) => x.id === created.id);
        if (row) await loadBackups(row);
      }
      await loadBackups(created);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy("");
    }
  }

  async function saveEdit(e: FormEvent) {
    e.preventDefault();
    if (!edit) return;
    setBusy("edit");
    try {
      await api(`/api/projects/${edit.id}`, { method: "PUT", body: JSON.stringify(edit) });
      setEdit(null);
      await onReload(edit.id);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy("");
    }
  }

  async function remove(p: Project) {
    if (!confirm(`Delete project ${p.code}? This removes its registers, files and backups.`)) return;
    setBusy("del");
    try {
      await api(`/api/projects/${p.id}`, { method: "DELETE" });
      await onReload();
      setBackups([]);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy("");
    }
  }

  async function runBackup(p: Project) {
    setBusy("bak");
    setErr("");
    try {
      const r = await api(`/api/projects/${p.id}/backup`, { method: "POST", body: JSON.stringify({}) });
      setBackups(r.files || []);
      setBackupFor(p);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy("");
    }
  }

  async function restore(p: Project, filename: string) {
    if (!confirm(`Restore ${filename} into ${p.code}? This replaces that project’s data only.`)) return;
    setBusy("rst");
    try {
      await api(`/api/projects/${p.id}/restore`, { method: "POST", body: JSON.stringify({ filename }) });
      await onReload(p.id);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <PageHead
        kicker="Projects"
        title="Plant projects"
        lede="Sign in to a project you have been given. Registers (M01–M10) belong to that plant only. Sign out of the project to return here. System Admin grants people to specific projects — access is not global."
        extra={<ViewSwitch value={view} onChange={setView} />}
      />
      {err && <p className="err">{err}</p>}
      {!projects.length && <p className="lede">{isAdmin ? "No projects yet. Create the first one below." : "No projects have been assigned to you yet. Ask an administrator to grant access."}</p>}
      {view === "list" && (
        <div className="proj-list">
          {projects.map((p) => (
            <div key={p.id}>
              <div className={`proj-row${current?.id === p.id ? " on" : ""}`}>
                <span className="code">{p.code}{current?.id === p.id ? " · in" : ""}</span>
                <strong title={p.name}>{p.name}</strong>
                <span className="muted site">{p.site || "—"}</span>
                <span className="muted counts">{p.counts?.assets ?? 0} assets · {p.counts?.fmeca ?? 0} FMECA · {p.counts?.actions ?? 0} actions</span>
                <div className="form-actions">
                  <button type="button" className="btn compact" onClick={() => onOpen(p)}>Sign in</button>
                  {current?.id === p.id && <button type="button" className="btn compact outline" onClick={onLeave}>Sign out</button>}
                  <button type="button" className="btn compact outline" onClick={() => runBackup(p)} disabled={!!busy}>Backup</button>
                  {isAdmin && <button type="button" className="btn compact outline" onClick={() => setEdit(p)}>Edit</button>}
                  {isAdmin && <button type="button" className="btn compact outline" onClick={() => setAccessFor(accessFor === p.id ? null : p.id)}>{accessFor === p.id ? "Hide access" : "Access"}</button>}
                  {isAdmin && <button type="button" className="btn compact outline" onClick={() => remove(p)} disabled={!!busy}>Delete</button>}
                </div>
              </div>
              {isAdmin && accessFor === p.id && <ProjectPeople project={p} />}
            </div>
          ))}
        </div>
      )}
      {view !== "list" && (
        <div className={`proj-grid ${view}`}>
          {projects.map((p) => (
            <div
              className={`proj-card ${view}${current?.id === p.id ? " on" : ""}`}
              key={p.id}
              onClick={view === "small" ? () => onOpen(p) : undefined}
              role={view === "small" ? "button" : undefined}
            >
              <span className="eyebrow">{p.code}{current?.id === p.id ? " · current" : ""}</span>
              <strong>{p.name}</strong>
              {view !== "small" && <span className="muted">{[p.site, p.description].filter(Boolean).join(" — ") || "No description yet."}</span>}
              {view !== "small" && (
                <span className="muted">
                  {p.counts?.assets ?? 0} assets · {p.counts?.fmeca ?? 0} FMECA · {p.counts?.actions ?? 0} actions · {p.counts?.documents ?? 0} docs
                </span>
              )}
              {view !== "small" && (
                <div className="form-actions" style={{ marginTop: 8 }} onClick={(e) => e.stopPropagation()}>
                  <button type="button" className="btn compact" onClick={() => onOpen(p)}>Sign in to project</button>
                  {current?.id === p.id && <button type="button" className="btn compact outline" onClick={onLeave}>Sign out of project</button>}
                  <button type="button" className="btn compact outline" onClick={() => runBackup(p)} disabled={!!busy}>Backup</button>
                  {isAdmin && <button type="button" className="btn compact outline" onClick={() => setEdit(p)}>Edit</button>}
                  {isAdmin && <button type="button" className="btn compact outline" onClick={() => remove(p)} disabled={!!busy}>Delete</button>}
                </div>
              )}
              {isAdmin && view === "large" && <ProjectPeople project={p} />}
            </div>
          ))}
        </div>
      )}

      {isAdmin && (
        <form className="detail" onSubmit={create}>
          <p className="eyebrow">New project</p>
          <h2>Add a project</h2>
          <p className="lede">Name the plant, then choose starting data. Empty is a blank register. Template copies readiness gates at 0%. Demo copies the KCC example — only use that if you want sample rows, not a live second plant.</p>
          <div className="form-grid">
            <label className="field"><span>Name</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required placeholder="KCC Concentrator" /></label>
            <label className="field"><span>Code</span><input value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase() })} placeholder="KCC" /></label>
            <label className="field"><span>Site</span><input value={form.site} onChange={(e) => setForm({ ...form, site: e.target.value })} placeholder="Kamoto Copper Company" /></label>
            <label className="field"><span>Owner</span><input value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })} /></label>
            <label className="field" style={{ gridColumn: "1 / -1" }}><span>Description</span><textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={3} /></label>
            <label className="field"><span>Starting data</span>
              <select value={form.seed} onChange={(e) => setForm({ ...form, seed: e.target.value })}>
                <option value="empty">Empty registers</option>
                <option value="template">Readiness template (blank scores)</option>
                <option value="demo">KCC demo data (sample only)</option>
              </select>
            </label>
          </div>
          <div className="form-actions">
            <button className="btn" type="submit" disabled={!!busy}>{busy === "create" ? "Creating…" : "Create project"}</button>
          </div>
        </form>
      )}

      {edit && isAdmin && (
        <form className="detail" onSubmit={saveEdit}>
          <p className="eyebrow">Edit {edit.code}</p>
          <h2>Project details</h2>
          <div className="form-grid">
            <label className="field"><span>Name</span><input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} required /></label>
            <label className="field"><span>Site</span><input value={edit.site} onChange={(e) => setEdit({ ...edit, site: e.target.value })} /></label>
            <label className="field"><span>Owner</span><input value={edit.owner} onChange={(e) => setEdit({ ...edit, owner: e.target.value })} /></label>
            <label className="field" style={{ gridColumn: "1 / -1" }}><span>Description</span><textarea value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} rows={3} /></label>
          </div>
          <div className="form-actions">
            <button className="btn" type="submit" disabled={!!busy}>Save</button>
            <button className="btn outline" type="button" onClick={() => setEdit(null)}>Cancel</button>
          </div>
        </form>
      )}

      <div className="detail">
        <p className="eyebrow">Project backup</p>
        <h2>Backup {backupFor ? backupFor.code : ""}</h2>
        <p className="lede">A zip of this project’s SQLite file and stored documents. Restore does not touch users or other projects. Host-level backups of the user database stay on Integration.</p>
        {backupFor && (
          <div className="form-actions">
            <button type="button" className="btn" onClick={() => runBackup(backupFor)} disabled={!!busy}>{busy === "bak" ? "Writing…" : "Backup this project"}</button>
          </div>
        )}
        <TableCard maxHeight={280}>
          <table className="grid">
            <thead><tr><th>File</th><th>Size</th><th>Written</th><th /></tr></thead>
            <tbody>
              {backups.map((f: any) => (
                <tr key={f.filename}>
                  <td>{f.filename}</td>
                  <td>{Math.round((f.size_bytes || 0) / 1024)} KB</td>
                  <td>{f.mtime}</td>
                  <td className="actions">
                    {backupFor && <a className="btn compact outline" href={backupDownloadUrl(backupFor.id, f.filename)}>Download</a>}
                    {isAdmin && backupFor && (
                      <button type="button" className="btn compact outline" onClick={() => restore(backupFor, f.filename)}>Restore</button>
                    )}
                  </td>
                </tr>
              ))}
              {!backups.length && <tr><td colSpan={4}>No project backups yet.</td></tr>}
            </tbody>
          </table>
        </TableCard>
      </div>
    </>
  );
}

function TableCard({ children, maxHeight }: { children: ReactNode; maxHeight?: number }) {
  return (
    <div className="table-card">
      <div className="table-scroll" style={maxHeight ? { maxHeight } : undefined}>
        {children}
      </div>
    </div>
  );
}

function MenuIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="M4 6h16M4 12h16M4 18h16" />
    </svg>
  );
}

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" style={{ transform: open ? "rotate(90deg)" : "none", transition: "transform 0.12s ease" }}>
      <path d="M9 6l6 6-6 6" />
    </svg>
  );
}

function ViewIcon({ kind }: { kind: ProjView }) {
  if (kind === "list") {
    return (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
        <path d="M4 7h16M4 12h16M4 17h16" />
      </svg>
    );
  }
  const n = kind === "small" ? 3 : kind === "medium" ? 2 : 1;
  const size = n === 1 ? 14 : n === 2 ? 6 : 3.5;
  const gap = n === 1 ? 0 : n === 2 ? 3 : 2;
  const cells = n * n;
  const origin = (24 - (n * size + (n - 1) * gap)) / 2;
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
      {Array.from({ length: cells }, (_, i) => {
        const c = i % n;
        const r = Math.floor(i / n);
        return <rect key={i} x={origin + c * (size + gap)} y={origin + r * (size + gap)} width={size} height={size} rx="0.8" />;
      })}
    </svg>
  );
}

function ViewSwitch({ value, onChange }: { value: ProjView; onChange: (v: ProjView) => void }) {
  const opts: { id: ProjView; title: string }[] = [
    { id: "list", title: "List" },
    { id: "small", title: "Small icons" },
    { id: "medium", title: "Medium icons" },
    { id: "large", title: "Large icons" },
  ];
  return (
    <div className="view-switch" role="group" aria-label="Change view">
      {opts.map((o) => (
        <button key={o.id} type="button" className={value === o.id ? "on" : ""} title={o.title} onClick={() => onChange(o.id)}>
          <ViewIcon kind={o.id} />
        </button>
      ))}
    </div>
  );
}

function BrandMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
      <circle cx="12" cy="12" r="3.1" />
      <path d="M12 3.2v2M12 18.8v2M4.9 6.3l1.5 1.5M17.6 16.2l1.5 1.5M3.2 12h2M18.8 12h2M4.9 17.7l1.5-1.5M17.6 7.8l1.5-1.5" />
    </svg>
  );
}

function CollapseIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 5v14" />
      <path d="M13 12H5M8 8l-4 4 4 4" />
    </svg>
  );
}

function HomeIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 11l9-8 9 8" />
      <path d="M5 10v10h14V10" />
    </svg>
  );
}

function KebabIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
      <circle cx="12" cy="5" r="1.6" />
      <circle cx="12" cy="12" r="1.6" />
      <circle cx="12" cy="19" r="1.6" />
    </svg>
  );
}

function NavIcon({ name }: { name: string }) {
  const d: Record<string, string> = {
    dash: "M4 13h6V4H4v9zm10 7h6V4h-6v16zM4 20h6v-5H4v5zm10-9h6V4h-6v7z",
    guide: "M4 19.5A2.5 2.5 0 016.5 17H20M4 4.5A2.5 2.5 0 016.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15z",
    proj: "M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z",
    assets: "M12 2L2 7l10 5 10-5-10-5zm0 9l-10 5 10 5 10-5-10-5z",
    fmeca: "M12 2l3 7h7l-5.5 4.5L18 21l-6-4-6 4 1.5-7.5L2 9h7z",
    tasks: "M9 11l3 3L22 4M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11",
    inspect: "M21 21l-4.3-4.3M11 19a8 8 0 100-16 8 8 0 000 16z",
    orders: "M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2M9 14h6M9 10h6",
    actions: "M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4",
    ready: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
    punch: "M12 9v4m0 4h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h16.9a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z",
    spares: "M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z",
    docs: "M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8zM14 2v6h6",
    train: "M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75",
    admin: "M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 15a7.7 7.7 0 00.1-1l2-1.5-2-3.5-2.4 1a7.4 7.4 0 00-1.7-1L15 6h-4l-.4 2.5a7.4 7.4 0 00-1.7 1L6.5 8.5l-2 3.5 2 1.5a7.7 7.7 0 000 2l-2 1.5 2 3.5 2.4-1a7.4 7.4 0 001.7 1L11 22h4l.4-2.5a7.4 7.4 0 001.7-1l2.4 1 2-3.5-2-1.5z",
    lib: "M4 19.5A2.5 2.5 0 016.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z",
    score: "M3 3v18h18M7 14l4-4 4 4 5-6",
    spec: "M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8zM14 2v6h6M16 13H8M16 17H8M10 9H8",
    log: "M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8zM14 2v6h6M8 13h8M8 17h5",
    integ: "M10 13a5 5 0 007.54.54l3-3a5 5 0 00-7.07-7.07l-1.72 1.71M14 11a5 5 0 00-7.54-.54l-3 3a5 5 0 007.07 7.07l1.71-1.71",
  };
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={d[name] || d.dash} />
    </svg>
  );
}

function genPassword() {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
  return Array.from({ length: 10 }, () => chars[Math.floor(Math.random() * chars.length)]).join("");
}

function Auth({
  onIn,
  theme,
  toggle,
}: {
  onIn: (u: User, t: string) => void;
  theme: string;
  toggle: () => void;
}) {
  const [err, setErr] = useState("");
  const [form, setForm] = useState({ username: "", password: "" });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      const data = await api("/api/auth/login", { method: "POST", body: JSON.stringify(form) });
      onIn(data.user, data.token);
    } catch (ex) {
      setErr(String(ex instanceof Error ? ex.message : ex));
    }
  }

  return (
    <div className="auth">
      <form className="auth-card" onSubmit={submit}>
        <p className="eyebrow">Kamoto Copper Company</p>
        <h1>Sign in</h1>
        <p className="lede">Operational readiness workspace. Accounts are issued by an administrator.</p>
        <label className="field">
          <span>Username</span>
          <input
            autoComplete="username"
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
            required
          />
        </label>
        <label className="field">
          <span>Password</span>
          <input
            type="password"
            autoComplete="current-password"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            required
          />
        </label>
        {err && <p className="err">{err}</p>}
        <button className="btn" type="submit">Sign in</button>
        <p className="switch">
          <button type="button" onClick={toggle}>{theme === "day" ? "Night mode" : "Day mode"}</button>
        </p>
      </form>
    </div>
  );
}

function Dashboard({ go }: { go: (id: string) => void }) {
  const [d, setD] = useState<any>(null);
  const pid = projectId();
  useEffect(() => {
    setD(null);
    if (!pid) return;
    api("/api/dashboard").then(setD).catch(() => setD(null));
  }, [pid]);
  if (!d) return <p>Loading…</p>;
  const pct = Math.round((d.readiness.overall.pct || 0) * 100);
  return (
    <>
      <PageHead kicker="M11 · Executive dashboard" title="Plant readiness" lede="Weighted score from 11_Readiness_Elements. Gate rules still test individual stopper elements." />
      <div className="kpis">
        <div><label>Readiness</label><b>{pct}%</b></div>
        <div><label>P1 open</label><b>{d.p1_open}</b></div>
        <div><label>Overdue actions</label><b style={{ color: "var(--danger)" }}>{d.overdue}</b></div>
        <div><label>Class A/B with a task</label><b>{d.fmeca_ab_covered}/{d.fmeca_ab}</b></div>
        <div><label>Tasks in CMMS</label><b>{d.tasks_cmms}/{d.tasks}</b></div>
        <div><label>Inspection fails</label><b>{d.insp_fail}/{d.insp_total}</b></div>
        <div><label>Punch A open</label><b>{d.punch_a_open}</b></div>
        <div><label>Spares below min</label><b>{d.spares_gap}</b></div>
      </div>
      <h2 className="section-title">Readiness by category</h2>
      <div className="detail">
        <div className="bars">
          {d.readiness.categories.map((c: any) => (
            <div className="bar-row" key={c.category}>
              <span>{String(c.category).replace(/^\d+\s/, "")}</span>
              <div className="track"><div className={`fill ${c.rag}`} style={{ width: `${c.pct * 100}%` }} /></div>
              <span>{Math.round(c.pct * 100)}%</span>
            </div>
          ))}
        </div>
      </div>
      <h2 className="section-title">Action ageing</h2>
      <TableCard maxHeight={320}>
        <table className="grid">
          <thead>
            <tr><th>ID</th><th>Priority</th><th>Action</th><th>Owner</th><th>Due</th><th>Ageing</th><th>%</th></tr>
          </thead>
          <tbody>
            {d.actions.map((a: any) => (
              <tr key={a.action_id} onClick={() => go("actions")}>
                <td>{a.action_id}</td>
                <td><Badge value={a.priority} /></td>
                <td className="wrap">{a.description}</td>
                <td>{a.owner}</td>
                <td>{a.due_date}</td>
                <td><Badge value={a.ageing} /></td>
                <td>{Math.round((a.pct_complete || 0) * 100)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableCard>
    </>
  );
}

function uniq(values: (string | undefined | null)[]) {
  return [...new Set(values.map((v) => String(v || "").trim()).filter(Boolean))];
}

function libVal(row: any, ...keys: string[]) {
  if (!row || typeof row !== "object") return "";
  for (const k of keys) {
    const v = String(row?.[k] ?? "").trim();
    if (v && v !== "null" && v !== "undefined") return v;
  }
  const lower: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(row)) lower[k.toLowerCase()] = v;
  for (const k of keys) {
    const v = String(lower[k.toLowerCase()] ?? "").trim();
    if (v && v !== "null" && v !== "undefined") return v;
  }
  return "";
}

function libRowId(row: any) {
  return libVal(row, "FM ref", "Class ID", "Strategy ID", "Action ref", "MI ref", "Factor ID", "row_id");
}

function libTag(id: string, text: string) {
  const i = String(id || "").trim();
  const t = String(text || "").trim();
  if (i && t) return `${i} · ${t}`;
  return i || t || "";
}

function libChoice(raw: unknown): { id: string; text: string } {
  const s = String(raw ?? "").trim();
  const m = s.match(/^([A-Za-z]{1,8}-\d+)\s*·\s*(.*)$/);
  if (m) return { id: m[1], text: (m[2] || "").trim() };
  return { id: "", text: s };
}

function libClassOptions(lib: any, extra: (string | undefined | null)[] = []) {
  const opts: { value: string; label: string }[] = [];
  const seen = new Set<string>();
  for (const r of (lib?.equipment || []) as any[]) {
    const name = libVal(r, "Equipment class");
    if (!name || seen.has(name)) continue;
    seen.add(name);
    opts.push({ value: name, label: libTag(libVal(r, "Class ID", "row_id"), name) || name });
  }
  for (const n of extra) {
    const name = String(n || "").trim();
    if (!name || seen.has(name)) continue;
    seen.add(name);
    opts.push({ value: name, label: name });
  }
  return opts;
}

function libFailureModes(lib: any): any[] {
  return ((lib?.failureModes || []) as any[]).filter((r) => libVal(r, "Failure mode", "Functional failure", "FM ref"));
}

function libSelectOptions(
  rows: any[],
  idKey: string,
  textKeys: string[],
  currentText: string,
  prefer?: (row: any) => boolean,
) {
  const current = String(currentText || "").trim();
  let picked = -1;
  if (current) {
    if (prefer) picked = rows.findIndex((r) => prefer(r) && libVal(r, ...textKeys) === current);
    if (picked < 0) picked = rows.findIndex((r) => libVal(r, ...textKeys) === current);
  }
  const opts: { value: string; label: string }[] = [];
  rows.forEach((r, i) => {
    const id = libVal(r, idKey, "row_id");
    const text = libVal(r, ...textKeys);
    if (!id && !text) return;
    const label = libTag(id, text) || text || id;
    opts.push({ value: i === picked ? text : label, label });
  });
  return opts;
}

function libPickKey(row: any, index: number) {
  const rid = libRowId(row);
  const id = row?.id != null && String(row.id) !== "" ? String(row.id) : "";
  return `${id || rid || "row"}:${index}`;
}

function libActionText(lib: any, r: any) {
  const mech = libVal(r, "Mechanism", "Failure mechanism");
  const mode = libVal(r, "Failure mode");
  const acts = (lib?.actions || []) as any[];
  const hit = acts.find((a) => libVal(a, "Failure mechanism") === mech)
    || acts.find((a) => String(a["Proactive action to consider"] || "").toLowerCase().includes(mode.toLowerCase()) && mode);
  return hit ? libVal(hit, "Proactive action to consider") : "";
}

function hseoFromCat(cat: string) {
  const c = String(cat || "").toLowerCase();
  return {
    cons_h: c.includes("hidden") ? "Y" : "N",
    cons_s: c.includes("safety") || c.includes("health") ? "Y" : "N",
    cons_e: c.includes("env") ? "Y" : "N",
    cons_o: c.includes("prod") || c.includes("cost") || c.includes("oper") ? "Y" : "N",
  };
}

function fmPayload(r: any, extra: Record<string, unknown> = {}, lib?: any) {
  const cat = r["Typical consequence"] || "";
  const flags = hseoFromCat(cat);
  const task = r["Suggested task type"] || "";
  const rec = libActionText(lib, r) || r["Proactive action to consider"] || task;
  const effect = [r["Plant effect"], r["Local effect"], r["Typical consequence"]].filter(Boolean).join(" — ");
  return {
    function: r.Function || "",
    func_failure: r["Functional failure"] || "",
    failure_mode: r["Failure mode"] || "",
    mechanism: r.Mechanism || r["Failure mechanism"] || "",
    cause: r["Typical cause"] || "",
    effect_local: r["Local effect"] || "",
    effect_plant: r["Plant effect"] || "",
    failure_effect: effect,
    consequence_cat: cat,
    detection_method: r["Detection technique"] || "",
    severity: r.S ?? 3,
    occurrence: r.O ?? 3,
    detection: r.D ?? 3,
    rec_task: rec,
    task_type: task || "CBM",
    interval: r["Typical P-F interval"] || "",
    fm_ref: r["FM ref"] || r.row_id || "",
    c1: String(task).toUpperCase().startsWith("CBM") ? "C1" : "",
    status: "Draft",
    ...flags,
    ...extra,
  };
}

function assetClass(assets: any[], loc: string) {
  const key = String(loc || "").trim();
  if (!key) return "";
  const hit = assets.find((a) => a.func_loc === key || a.asset_id === key);
  return String(hit?.equip_class || "").trim();
}

function assetLoc(a: any) {
  return String(a.func_loc || a.asset_id || "").trim();
}

function matchLibFm(lib: any, draft: Record<string, unknown>, assets: any[]) {
  const cls = assetClass(assets, String(draft.func_loc || ""));
  const ff = String(draft.func_failure || "").trim();
  const mode = String(draft.failure_mode || "").trim();
  return libFailureModes(lib).filter((r) => {
    const rCls = libVal(r, "Equipment class");
    if (cls && rCls && rCls !== cls) return false;
    if (ff && libVal(r, "Functional failure") !== ff) return false;
    if (mode && libVal(r, "Failure mode") !== mode) return false;
    return true;
  });
}

function LibraryPick({
  label,
  items,
  getLabel,
  onApply,
  extra,
}: {
  label: string;
  items: any[];
  getLabel: (row: any) => string;
  onApply: (row: any) => void | Promise<void>;
  extra?: ReactNode;
}) {
  const [q, setQ] = useState("");
  const [id, setId] = useState("");
  const filtered = items
    .map((r, i) => ({ r, i, key: libPickKey(r, i) }))
    .filter(({ r }) => getLabel(r).toLowerCase().includes(q.toLowerCase()))
    .slice(0, 200);
  return (
    <div className="toolbar lib-pick">
      <span className="eyebrow" style={{ marginBottom: 0 }}>{label}</span>
      <input className="search" placeholder="Filter shared library…" value={q} onChange={(e) => setQ(e.target.value)} />
      <select className="search" value={id} onChange={(e) => setId(e.target.value)}>
        <option value="">{filtered.length ? "Select a library row" : "No matching library rows"}</option>
        {filtered.map(({ r, key }, i) => (
          <option key={`${key}:${i}`} value={key}>{getLabel(r)}</option>
        ))}
      </select>
      <button
        type="button"
        className="btn compact outline"
        disabled={!id}
        onClick={async () => {
          const hit = filtered.find((x) => x.key === id);
          if (hit) await onApply(hit.r);
        }}
      >
        Use in this project
      </button>
      {extra}
    </div>
  );
}

function useList(path: string) {
  const pid = projectId();
  const [rows, setRows] = useState<any[]>([]);
  const reload = () => api(path).then(setRows).catch(() => setRows([]));
  useEffect(() => {
    setRows([]);
    if (!pid) return;
    reload();
  }, [path, pid]);
  return { rows, setRows, reload };
}

function Assets({
  picks,
  lib,
  classFilter,
  go,
  onChanged,
}: {
  picks: Record<string, string[]>;
  lib?: any;
  classFilter?: string;
  go: (id: string) => void;
  onChanged?: () => void;
}) {
  const { rows, reload } = useList("/api/assets");
  const classOpts = libClassOptions(lib, picks["Equipment class (ISO 14224)"]);
  const shown = classFilter ? rows.filter((r) => matchesClassFamily(r.equip_class, classFilter)) : rows;
  async function touch() {
    await reload();
    onChanged?.();
  }
  const cols: Col[] = [
    { key: "asset_id", label: "Asset ID", readOnly: true, width: 160, list: true },
    { key: "level", label: "Level", type: "select", options: picks["Asset status"] ? ["1 - Site", "2 - Plant", "3 - Area", "4 - System", "5 - Equipment", "6 - Component"] : ["1 - Site", "2 - Plant", "3 - Area", "5 - Equipment", "6 - Component"] },
    { key: "func_loc", label: "Functional location", width: 180, list: true },
    { key: "description", label: "Description", wrap: true, width: 260, list: true },
    { key: "parent_id", label: "Parent" },
    { key: "equip_class", label: "Equipment class", type: "select", options: classOpts, list: true },
    { key: "oem_model", label: "Manufacturer / model", width: 180 },
    { key: "nameplate", label: "Nameplate", wrap: true },
    { key: "status", label: "Status", type: "select", options: picks["Asset status"], list: true },
    { key: "criticality", label: "Criticality", type: "select", options: uniq([...(picks["Criticality class"] || []), ...((lib?.equipment || []) as any[]).map((r) => r["Default criticality"])]), list: true },
    { key: "commission_date", label: "Commissioning", type: "date" },
  ];
  return (
    <>
      <PageHead
        kicker="M01 · ISO 14224"
        title={classFilter ? classFilter : "Asset register"}
        lede={classFilter
          ? `Equipment under ${classFilter}. Sub-types such as slurry or centrifugal sit in this same group.`
          : "Only this project’s equipment. The Assets submenu groups tags by a broad type — Pump, Mill, Conveyor — not the hyphenated ISO subtype."}
      />
      {classFilter && (
        <div className="form-actions" style={{ marginTop: 0, marginBottom: 12 }}>
          <button type="button" className="btn compact outline" onClick={() => go("assets")}>All assets</button>
        </div>
      )}
      <LibraryPick
        label="Library · equipment class"
        items={(lib?.equipment || []).filter((r: any) => !classFilter || matchesClassFamily(libVal(r, "Equipment class"), classFilter))}
        getLabel={(r) => libTag(libVal(r, "Class ID", "row_id"), libVal(r, "Equipment class")) || "(untitled)"}
        onApply={async (r) => {
          await api("/api/assets", {
            method: "POST",
            body: JSON.stringify({
              description: r["Primary function"] || r["Equipment class"] || "New asset",
              func_loc: "",
              level: "5 - Equipment",
              equip_class: r["Equipment class"] || classFilter || "",
              status: "Design",
              criticality: r["Default criticality"] || "B - Significant",
              nameplate: r["Typical operating context"] || "",
            }),
          });
          await touch();
        }}
      />
      <Grid
        columns={cols}
        rows={shown}
        rowKey="asset_id"
        titleKey="asset_id"
        exportName="ors-assets"
        extra={(row) => (
          <button type="button" className="btn compact outline" onClick={() => go(`asset/${String(row.asset_id)}`)}>Open equipment</button>
        )}
        createTemplate={{ asset_id: "", parent_id: "", description: "", func_loc: "", level: "5 - Equipment", status: "Design", criticality: "B - Significant", equip_class: classFilter || "" }}
        onCreate={async (row) => { const created = await api("/api/assets", { method: "POST", body: JSON.stringify(row) }); await touch(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/assets/${row.asset_id}`, { method: "PUT", body: JSON.stringify({ ...row, [key]: value }) }); await touch(); }}
        onDelete={async (row) => { if (confirm(`Delete ${row.asset_id}?`)) { await api(`/api/assets/${row.asset_id}`, { method: "DELETE" }); await touch(); } }}
      />
    </>
  );
}

function AssetWindow({
  assetId,
  picks,
  lib,
  go,
  onChanged,
}: {
  assetId: string;
  picks: Record<string, string[]>;
  lib?: any;
  go: (id: string) => void;
  onChanged?: () => void;
}) {
  const { rows, reload } = useList("/api/assets");
  const { rows: fmeca } = useList("/api/fmeca");
  const { rows: tasks } = useList("/api/tasks");
  const { rows: docs } = useList("/api/documents");
  const { rows: punches } = useList("/api/punches");
  const { rows: spares } = useList("/api/spares");
  const { rows: orders } = useList("/api/work-orders");
  const classOpts = libClassOptions(lib, picks["Equipment class (ISO 14224)"]);
  const levels = ["1 - Site", "2 - Plant", "3 - Area", "4 - System", "5 - Equipment", "6 - Component"];
  const critOpts = uniq([...(picks["Criticality class"] || []), ...((lib?.equipment || []) as any[]).map((r) => r["Default criticality"])]);
  const asset = rows.find((a) => a.asset_id === assetId);
  const [draft, setDraft] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (asset) setDraft({ ...asset });
  }, [asset]);

  const children = rows.filter((a) => a.parent_id === assetId);
  const loc = assetLoc(asset || {});
  const linkedFm = fmeca.filter((r) => r.func_loc === loc || r.func_loc === assetId);
  const linkedTasks = tasks.filter((r) => r.asset_id === assetId);
  const linkedDocs = docs.filter((r) => r.asset_id === assetId);
  const linkedPunches = punches.filter((r) => r.asset_id === assetId || r.func_loc === loc);
  const linkedSpares = spares.filter((r) => r.asset_id === assetId);
  const linkedOrders = orders.filter((r) => r.asset_id === assetId || r.func_loc === loc || r.sort_field === assetId || r.equipment_no === assetId);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      await api(`/api/assets/${assetId}`, { method: "PUT", body: JSON.stringify(draft) });
      await reload();
      onChanged?.();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  }

  if (!rows.length && !asset) {
    return <PageHead kicker="M01 · Equipment" title={assetId} lede="Loading equipment…" />;
  }
  if (!asset) {
    return (
      <>
        <PageHead kicker="M01 · Equipment" title={assetId} lede="This tag is not in the project register." />
        <button type="button" className="btn compact outline" onClick={() => go("assets")}>Back to assets</button>
      </>
    );
  }

  const set = (key: string, value: string) => setDraft((d: any) => ({ ...d, [key]: value }));

  return (
    <div className="asset-win">
      <PageHead
        kicker={`M01 · ${asset.equip_class || "Equipment"}`}
        title={asset.asset_id}
        lede={asset.description || "Equipment record for this plant."}
      />
      <div className="form-actions" style={{ marginTop: 0, marginBottom: 8 }}>
        <button type="button" className="btn compact outline" onClick={() => go("assets")}>All assets</button>
        {asset.equip_class && (
          <button type="button" className="btn compact outline" onClick={() => go(`assets/class/${classFamily(asset.equip_class)}`)}>
            {classFamily(asset.equip_class)}
          </button>
        )}
      </div>
      <div className="asset-meta">
        <Badge value={asset.criticality} />
        <Badge value={asset.status} />
        <Badge value={asset.level} />
      </div>
      {err && <p className="err">{err}</p>}
      <form className="detail" onSubmit={save}>
        <p className="eyebrow">Equipment</p>
        <h2>{draft?.description || asset.asset_id}</h2>
        <div className="form-grid">
          <label className="field"><span>Description</span><input value={draft?.description || ""} onChange={(e) => set("description", e.target.value)} /></label>
          <label className="field"><span>Functional location</span><input value={draft?.func_loc || ""} onChange={(e) => set("func_loc", e.target.value)} /></label>
          <label className="field"><span>Level</span>
            <select value={draft?.level || ""} onChange={(e) => set("level", e.target.value)}>
              {levels.map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Parent</span><input value={draft?.parent_id || ""} onChange={(e) => set("parent_id", e.target.value)} /></label>
          <label className="field"><span>Equipment class</span>
            <select value={draft?.equip_class || ""} onChange={(e) => set("equip_class", e.target.value)}>
              <option value="">—</option>
              {classOpts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
          <label className="field"><span>Status</span>
            <select value={draft?.status || ""} onChange={(e) => set("status", e.target.value)}>
              {(picks["Asset status"] || []).map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Criticality</span>
            <select value={draft?.criticality || ""} onChange={(e) => set("criticality", e.target.value)}>
              {critOpts.map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Manufacturer / model</span><input value={draft?.oem_model || ""} onChange={(e) => set("oem_model", e.target.value)} /></label>
          <label className="field" style={{ gridColumn: "1 / -1" }}><span>Nameplate</span><textarea value={draft?.nameplate || ""} onChange={(e) => set("nameplate", e.target.value)} rows={3} /></label>
          <label className="field"><span>Commissioning</span><input type="date" value={draft?.commission_date || ""} onChange={(e) => set("commission_date", e.target.value)} /></label>
        </div>
        <div className="form-actions">
          <button className="btn" type="submit" disabled={busy}>{busy ? "Saving…" : "Save equipment"}</button>
        </div>
      </form>

      <div className="linked">
        <h2>Components</h2>
        {children.length ? (
          <TableCard>
            <table className="grid">
              <thead><tr><th>Asset ID</th><th>Description</th><th>Class</th><th /></tr></thead>
              <tbody>
                {children.map((c) => (
                  <tr key={c.asset_id}>
                    <td>{c.asset_id}</td>
                    <td>{c.description}</td>
                    <td>{c.equip_class}</td>
                    <td className="actions">
                      <button type="button" className="btn compact outline" onClick={() => go(`asset/${c.asset_id}`)}>Open</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableCard>
        ) : (
          <p className="lede">No child components with this tag as parent.</p>
        )}
      </div>

      <div className="linked">
        <h2>Linked work</h2>
        <div className="kpis">
          <button type="button" onClick={() => go("fmeca")}><label>FMECA</label><b>{linkedFm.length}</b></button>
          <button type="button" onClick={() => go("tasks")}><label>Strategy</label><b>{linkedTasks.length}</b></button>
          <button type="button" onClick={() => go("orders")}><label>Work orders</label><b>{linkedOrders.length}</b></button>
          <button type="button" onClick={() => go("documents")}><label>Documents</label><b>{linkedDocs.length}</b></button>
          <button type="button" onClick={() => go("punches")}><label>Punches</label><b>{linkedPunches.length}</b></button>
          <button type="button" onClick={() => go("spares")}><label>Spares</label><b>{linkedSpares.length}</b></button>
        </div>
        {!!linkedFm.length && (
          <TableCard maxHeight={220}>
            <table className="grid">
              <thead><tr><th>Failure mode</th><th>Function</th><th>Status</th></tr></thead>
              <tbody>
                {linkedFm.slice(0, 12).map((r: any) => (
                  <tr key={r.line || r.id}>
                    <td>{r.failure_mode}</td>
                    <td>{r.function}</td>
                    <td>{r.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableCard>
        )}
      </div>
    </div>
  );
}

function Fmeca({ picks, lib, go }: { picks: Record<string, string[]>; lib?: any; go: (id: string) => void }) {
  const { rows, reload } = useList("/api/fmeca");
  const { rows: assets } = useList("/api/assets");
  const [scanClass, setScanClass] = useState("");
  const [scanning, setScanning] = useState(false);
  const library = libFailureModes(lib);
  const classOpts = libClassOptions(lib, assets.map((a) => a.equip_class));
  const mechs = uniq([
    ...(picks["Failure mechanism"] || []),
    ...library.map((r) => r.Mechanism || r["Failure mechanism"]),
  ]);
  const libItems = scanClass ? library.filter((r) => libVal(r, "Equipment class") === scanClass) : library;

  function optionsFor(draft: Record<string, unknown>, field: "func_failure" | "failure_mode" | "mechanism") {
    const scoped = scanClass ? library.filter((r) => libVal(r, "Equipment class") === scanClass) : library;
    const ff = String(draft.func_failure || "");
    const mode = String(draft.failure_mode || "");
    if (field === "func_failure") {
      return libSelectOptions(scoped, "FM ref", ["Functional failure"], ff, (r) => !mode || libVal(r, "Failure mode") === mode);
    }
    if (field === "failure_mode") {
      return libSelectOptions(scoped, "FM ref", ["Failure mode"], mode, (r) => !ff || libVal(r, "Functional failure") === ff);
    }
    return uniq([
      ...scoped.map((r) => libVal(r, "Mechanism", "Failure mechanism")),
      ...mechs,
    ]);
  }

  function applyLibraryFields(draft: Record<string, unknown>, key: string, value: unknown) {
    const parsed = libChoice(value);
    const next: Record<string, unknown> = { ...draft, [key]: (key === "func_failure" || key === "failure_mode") ? parsed.text : value };
    if (key === "func_failure") {
      const modes = optionsFor(next, "failure_mode").map((o) => typeof o === "string" ? o : libChoice(o.label).text || o.value);
      if (next.failure_mode && !modes.includes(String(next.failure_mode))) {
        next.failure_mode = modes.length === 1 ? modes[0] : "";
        next.mechanism = "";
      }
    }
    if (key === "func_loc") {
      const cls = assetClass(assets, String(value || ""));
      const asset = assets.find((a) => a.func_loc === value || a.asset_id === value);
      const eq = ((lib?.equipment || []) as any[]).find((r) => libVal(r, "Equipment class") === cls);
      if (eq && !next.function) next.function = eq["Primary function"] || "";
      if (asset) next.equipment = asset.description || asset.asset_id || next.equipment;
    }
    const byId = parsed.id ? library.find((x) => libVal(x, "FM ref", "row_id") === parsed.id) : null;
    const hits = matchLibFm(lib, next, assets);
    const exact = byId || hits.find((r) => libVal(r, "Failure mode") === String(next.failure_mode || "")) || (hits.length === 1 ? hits[0] : null);
    if (exact && (key === "failure_mode" || key === "func_failure" || (key === "func_loc" && hits.length === 1))) {
      return { ...next, ...fmPayload(exact, { func_loc: next.func_loc, equipment: next.equipment, status: next.status || "Draft", line: next.line }, lib) };
    }
    if (key === "failure_mode") {
      const r = byId || library.find((x) => libVal(x, "Failure mode") === String(next.failure_mode || ""));
      if (r) return { ...next, ...fmPayload(r, { func_loc: next.func_loc, equipment: next.equipment, status: next.status || "Draft", line: next.line }, lib) };
    }
    return next;
  }

  async function scanFromAssets() {
    if (scanning) return;
    const candidates: { loc: string; r: any }[] = [];
    const tagged = assets.filter((a) => assetLoc(a) && a.equip_class && (!scanClass || a.equip_class === scanClass));
    if (tagged.length) {
      for (const asset of tagged) {
        const loc = assetLoc(asset);
        for (const r of library.filter((x) => libVal(x, "Equipment class") === asset.equip_class)) {
          const mode = libVal(r, "Failure mode");
          if (rows.some((row) => row.func_loc === loc && row.failure_mode === mode)) continue;
          candidates.push({ loc, r });
        }
      }
    } else {
      const pool = scanClass ? libItems : [];
      for (const r of pool) {
        const mode = libVal(r, "Failure mode");
        if (rows.some((row) => !row.func_loc && row.failure_mode === mode)) continue;
        candidates.push({ loc: "", r });
      }
    }
    if (!candidates.length) {
      alert(scanClass || assets.length
        ? "No new library failure modes to add for this equipment class."
        : "Add assets with an equipment class, or choose a class, then scan.");
      return;
    }
    if (!confirm(`Add ${candidates.length} library failure mode${candidates.length === 1 ? "" : "s"} for this equipment type?`)) return;
    setScanning(true);
    try {
      for (const { loc, r } of candidates) {
        await api("/api/fmeca", { method: "POST", body: JSON.stringify(fmPayload(r, { func_loc: loc, equipment: assets.find((a) => assetLoc(a) === loc)?.description || "" }, lib)) });
      }
      await reload();
    } finally {
      setScanning(false);
    }
  }

  const yn = ["Y", "N"];
  const cols: Col[] = [
    { key: "line", label: "Line", readOnly: true, list: true, width: 64 },
    { key: "equipment", label: "Specific equipment", width: 160, list: true },
    { key: "func_loc", label: "Functional location", width: 180 },
    { key: "function", label: "Function", wrap: true, width: 240 },
    { key: "func_failure", label: "Functional failure", type: "select", wrap: true, width: 240, options: (row) => optionsFor(row, "func_failure") },
    { key: "failure_mode", label: "Failure mode", type: "select", wrap: true, width: 240, list: true, options: (row) => optionsFor(row, "failure_mode") },
    { key: "failure_effect", label: "Failure effect", wrap: true, width: 280 },
    { key: "cons_h", label: "H", type: "select", options: yn, width: 52, filter: true },
    { key: "cons_s", label: "S", type: "select", options: yn, width: 52, filter: true },
    { key: "cons_e", label: "E", type: "select", options: yn, width: 52, filter: true },
    { key: "cons_o", label: "O", type: "select", options: yn, width: 52, filter: true },
    { key: "h1", label: "H1", type: "select", options: yn, width: 52 },
    { key: "s1", label: "S1", type: "select", options: yn, width: 52 },
    { key: "o1", label: "O1", type: "select", options: yn, width: 52 },
    { key: "n1", label: "N1", type: "select", options: yn, width: 52 },
    { key: "h2", label: "H2", type: "select", options: yn, width: 52 },
    { key: "s2", label: "S2", type: "select", options: yn, width: 52 },
    { key: "o2", label: "O2", type: "select", options: yn, width: 52 },
    { key: "n2", label: "N2", type: "select", options: yn, width: 52 },
    { key: "h3", label: "H3", type: "select", options: yn, width: 52 },
    { key: "s3", label: "S3", type: "select", options: yn, width: 52 },
    { key: "o3", label: "O3", type: "select", options: yn, width: 52 },
    { key: "n3", label: "N3", type: "select", options: yn, width: 52 },
    { key: "c1", label: "C1", width: 64 },
    { key: "h4", label: "H4", type: "select", options: yn, width: 52 },
    { key: "h5", label: "H5", type: "select", options: yn, width: 52 },
    { key: "h6", label: "H6", type: "select", options: yn, width: 52 },
    { key: "rec_task", label: "Proactive maintenance task", wrap: true, width: 280, list: true },
    { key: "interval", label: "P-F interval or average life", width: 140 },
    { key: "equip_condition", label: "Equipment condition", type: "select", options: ["Online", "Offline work"] },
    { key: "mechanism", label: "Mechanism", type: "select", options: (row) => optionsFor(row, "mechanism") },
    { key: "cause", label: "Cause", wrap: true },
    { key: "fm_ref", label: "Library ref", readOnly: true },
    { key: "consequence_cat", label: "Consequence", type: "select", options: picks["Consequence category"] },
    { key: "controls", label: "Existing controls", wrap: true },
    { key: "detection_method", label: "Detection" },
    { key: "severity", label: "Sev", type: "number" },
    { key: "occurrence", label: "Occ", type: "number" },
    { key: "detection", label: "Det", type: "number" },
    { key: "rpn", label: "RPN", readOnly: true },
    { key: "crit_class", label: "Class", readOnly: true, list: true },
    { key: "task_type", label: "Task type", type: "select", options: picks["Task type"] },
    { key: "owner", label: "Owner" },
    { key: "status", label: "Status", type: "select", options: picks["FMECA status"], list: true },
  ];
  return (
    <>
      <PageHead kicker="M02 · RCM worksheet" title="FMECA" lede="Specific equipment, function, functional failure, failure mode and effect sit in one row. H/S/E/O are Hidden, Safety, Environment and Operational. Decision-tree answers and default action (C1) stay on the line. Failure mode and function still come from the shared library." />
      <LibraryPick
        label="Library · failure modes"
        items={libItems}
        getLabel={(r) => libTag(libVal(r, "FM ref", "row_id"), [libVal(r, "Equipment class"), libVal(r, "Failure mode")].filter(Boolean).join(" · ")) || "(untitled)"}
        onApply={async (r) => {
          await api("/api/fmeca", { method: "POST", body: JSON.stringify(fmPayload(r, {}, lib)) });
          reload();
        }}
        extra={
          <>
            <select className="search" value={scanClass} onChange={(e) => setScanClass(e.target.value)} title="Equipment class">
              <option value="">All equipment classes</option>
              {classOpts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            <button type="button" className="btn compact" disabled={scanning} onClick={scanFromAssets}>
              {scanning ? "Scanning…" : "Scan by equipment type"}
            </button>
          </>
        }
      />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="line"
        titleKey="failure_mode"
        exportName="ors-fmeca"
        createTemplate={{ severity: 3, occurrence: 3, detection: 3, status: "Draft" }}
        onDraftChange={applyLibraryFields}
        onCreate={async (row) => { const created = await api("/api/fmeca", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/fmeca/${row.line}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { if (confirm(`Delete line ${row.line}?`)) { await api(`/api/fmeca/${row.line}`, { method: "DELETE" }); reload(); } }}
        extra={(row) => (
          <>
            <button
              type="button"
              className="btn outline compact"
              onClick={async () => {
                try {
                  await api(`/api/fmeca/${row.line}/action`, { method: "POST" });
                  go(`actions/line/${row.line}`);
                } catch (e) {
                  alert(e instanceof Error ? e.message : e);
                }
              }}
            >Open action</button>
            <button
              type="button"
              className="btn outline compact"
              onClick={async () => {
                try {
                  const wo = await api(`/api/fmeca/${row.line}/work-order`, { method: "POST" });
                  go(`order/${wo.order_no}`);
                } catch (e) {
                  alert(e instanceof Error ? e.message : e);
                }
              }}
            >Raise work order</button>
            {row.status !== "Approved" && (
              <button type="button" className="btn outline compact" onClick={async () => {
                try { await api(`/api/fmeca/${row.line}/transition`, { method: "POST", body: JSON.stringify({ to: "Approved" }) }); reload(); }
                catch (e) { alert(e instanceof Error ? e.message : e); }
              }}>Approve</button>
            )}
          </>
        )}
      />
    </>
  );
}

function woFromLibrary(r: any, lib?: any) {
  const mode = libVal(r, "Failure mode");
  const item = libVal(r, "Maintainable item") || libVal(r, "Mechanism", "Failure mechanism") || mode;
  return {
    failure_mode: mode,
    failure_code: item,
    fm_ref: libVal(r, "FM ref", "row_id"),
    equip_class: libVal(r, "Equipment class"),
    description: mode,
    tech_object_desc: libActionText(lib, r) || libVal(r, "Suggested task type") || mode,
    generic_desc: libVal(r, "Suggested task type") || "FMECA",
  };
}

function TbfPanels({ groups, go }: { groups: any[]; go?: (id: string) => void }) {
  if (!groups.length) return <p className="lede">No work-order history yet. Add orders against a tag and failure code to build TBF.</p>;
  return (
    <div className="wo-analysis">
      {groups.map((g) => (
        <div className="wo-panel" key={`${g.sort_field}:${g.failure_code}`}>
          <div className="wo-panel-head">
            <div>
              <p className="eyebrow">{g.sort_field || "Unassigned"}</p>
              <h3>{g.failure_code || "Unclassified"} failure mode analysis</h3>
            </div>
            <div className="tbf-kpi" title="Mean TBF in months">
              {g.tbf_months != null ? g.tbf_months : "—"}
            </div>
          </div>
          <TableCard>
            <table className="grid">
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Basic start date</th>
                  <th>TBF</th>
                  <th>Sort field</th>
                  <th>Failure code</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {(g.rows || []).map((r: any) => (
                  <tr key={r.order_no}>
                    <td>
                      {go ? (
                        <button type="button" className="linkish" onClick={() => go(`order/${r.order_no}`)}>{r.order_no}</button>
                      ) : r.order_no}
                    </td>
                    <td>{r.basic_start || r.created_on}</td>
                    <td>{r.tbf != null ? Number(r.tbf).toFixed(2) : ""}</td>
                    <td>{r.sort_field}</td>
                    <td>{r.failure_code}</td>
                    <td className="wrap">{r.description || r.tech_object_desc}</td>
                  </tr>
                ))}
                <tr>
                  <td>Total</td>
                  <td />
                  <td>{g.tbf_avg != null ? Number(g.tbf_avg).toFixed(2) : ""}</td>
                  <td colSpan={3}>{g.count} order{g.count === 1 ? "" : "s"}</td>
                </tr>
              </tbody>
            </table>
          </TableCard>
        </div>
      ))}
    </div>
  );
}

function OrderAnalysis({ go }: { go: (id: string) => void }) {
  const [groups, setGroups] = useState<any[]>([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    api("/api/work-orders/analysis")
      .then(setGroups)
      .catch((ex) => {
        setGroups([]);
        setErr(ex instanceof Error ? ex.message : String(ex));
      });
  }, []);
  return (
    <>
      <PageHead
        kicker="M14 · Failure analysis"
        title="Failure mode analysis"
        lede="Time between failures is calculated from basic start date, grouped by sort field (tag) and failure code — the same split used on impeller vs throatbush history."
        extra={<button type="button" className="btn compact outline" onClick={() => go("orders")}>Work orders</button>}
      />
      {err && <p className="lede">{err}</p>}
      <TbfPanels groups={groups} go={go} />
    </>
  );
}

function WorkOrders({ lib, go }: { lib?: any; go: (id: string) => void }) {
  const { rows, setRows, reload } = useList("/api/work-orders");
  const { rows: assets } = useList("/api/assets");
  const { rows: fmeca } = useList("/api/fmeca");
  const [scanning, setScanning] = useState(false);
  const [group, setGroup] = useState<"equipment" | "line">("equipment");
  const library = libFailureModes(lib);
  const locOpts = uniq(assets.map((a) => a.func_loc || a.asset_id));
  const lineOpts = uniq(fmeca.map((r) => (r.line != null ? String(r.line) : "")));
  const classOpts = libClassOptions(lib, assets.map((a) => a.equip_class));
  const proposed = rows.filter((r) => r.review_status === "Proposed").length;

  async function scanFmeca() {
    if (scanning) return;
    const msg = group === "equipment"
      ? "Scan FMECA and raise proposed work orders? Lines on the same equipment share one order with multiple activities. You can approve or disregard each order."
      : "Scan FMECA and raise one proposed work order per line? You can approve or disregard each order.";
    if (!confirm(msg)) return;
    setScanning(true);
    try {
      const data = await api("/api/work-orders/scan-fmeca", { method: "POST", body: JSON.stringify({ group }) });
      if (Array.isArray(data?.work_orders)) setRows(data.work_orders);
      else await reload();
      const n = data?.orders ?? 0;
      const lines = data?.lines ?? 0;
      alert(n ? `Raised ${n} proposed order${n === 1 ? "" : "s"} covering ${lines} FMECA line${lines === 1 ? "" : "s"}.` : "Every FMECA line already has a proposed or approved order.");
    } catch (e) {
      alert(e instanceof Error ? e.message : e);
    } finally {
      setScanning(false);
    }
  }

  async function review(row: any, to: "Approved" | "Disregarded") {
    try {
      await api(`/api/work-orders/${row.order_no}/review`, { method: "POST", body: JSON.stringify({ to }) });
      await reload();
    } catch (e) {
      alert(e instanceof Error ? e.message : e);
    }
  }

  function applyLibraryFields(draft: Record<string, unknown>, key: string, value: unknown) {
    const next: Record<string, unknown> = { ...draft, [key]: value };
    if (key === "func_loc" || key === "asset_id" || key === "sort_field") {
      const loc = String(next.func_loc || next.asset_id || next.sort_field || "");
      const asset = assets.find((a) => a.func_loc === loc || a.asset_id === loc);
      if (asset) {
        next.loc_description = asset.description || next.loc_description;
        next.equip_class = asset.equip_class || next.equip_class;
        next.asset_id = asset.asset_id;
        next.equipment_no = next.equipment_no || asset.asset_id;
        next.sort_field = next.sort_field || asset.asset_id;
        next.func_loc = next.func_loc || asset.func_loc || asset.asset_id;
      }
    }
    if (key === "fmeca_line") {
      const fm = fmeca.find((r) => String(r.line) === String(value));
      if (fm) {
        next.failure_mode = fm.failure_mode || next.failure_mode;
        next.failure_code = fm.mechanism || fm.failure_mode || next.failure_code;
        next.fm_ref = fm.fm_ref || next.fm_ref;
        next.func_loc = next.func_loc || fm.func_loc;
        next.description = next.description || fm.rec_task || fm.failure_mode;
        next.tech_object_desc = next.tech_object_desc || fm.rec_task || fm.failure_effect;
      }
    }
    if (key === "failure_mode" || key === "failure_code") {
      const parsed = libChoice(value);
      const hit = parsed.id
        ? library.find((x) => libVal(x, "FM ref", "row_id") === parsed.id)
        : library.find((x) => libVal(x, "Failure mode") === parsed.text || libVal(x, "Maintainable item") === parsed.text);
      if (hit) Object.assign(next, woFromLibrary(hit, lib));
    }
    return next;
  }

  const modeOpts = libSelectOptions(library, "FM ref", ["Failure mode"], "");
  const codeOpts = uniq([
    ...library.map((r) => libVal(r, "Maintainable item")),
    ...library.map((r) => libVal(r, "Mechanism", "Failure mechanism")),
    ...rows.map((r) => r.failure_code),
  ]);

  const cols: Col[] = [
    { key: "order_no", label: "Order", list: true, width: 110 },
    { key: "review_status", label: "Review", type: "select", options: ["Proposed", "Approved", "Disregarded"], list: true, filter: true, width: 110 },
    { key: "activity_count", label: "Activities", readOnly: true, list: true, width: 90 },
    { key: "hours", label: "Total actual hours", type: "number", width: 90 },
    { key: "priority", label: "Priority", type: "select", options: ["1", "2", "3", "4"], list: true, filter: true, width: 80 },
    { key: "generic_desc", label: "Generic description", width: 140 },
    { key: "abc_indicator", label: "ABC indicator", type: "select", options: ["A", "B", "C", "U"], width: 80 },
    { key: "func_loc", label: "Functional location", type: "select", options: locOpts, list: true, width: 200 },
    { key: "equipment_no", label: "Equipment", width: 120 },
    { key: "loc_description", label: "Location", list: true, width: 220 },
    { key: "system_status", label: "System status", width: 160 },
    { key: "planner", label: "Maint. planner", width: 120 },
    { key: "work_center", label: "Main work center", width: 120 },
    { key: "activity_type", label: "Activity type/cat", type: "select", options: ["001", "002", "003", "004"], width: 90 },
    { key: "notification", label: "Notification", width: 110 },
    { key: "tech_object_desc", label: "Description of technical object", wrap: true, width: 240 },
    { key: "maint_plan", label: "Maintenance plan" },
    { key: "maint_item", label: "Maintenance item" },
    { key: "group_code", label: "Group" },
    { key: "group_counter", label: "Group counter" },
    { key: "plant", label: "Plant", width: 80 },
    { key: "created_on", label: "Created on", type: "date" },
    { key: "created_by", label: "Entered by" },
    { key: "order_type", label: "Order type", type: "select", options: ["PM01", "PM02", "PM03"], filter: true },
    { key: "basic_start", label: "Basic start date", type: "date" },
    { key: "sort_field", label: "Sort field" },
    { key: "failure_code", label: "Failure code", type: "select", options: codeOpts, list: true, filter: true },
    { key: "failure_mode", label: "Failure mode", type: "select", options: modeOpts },
    { key: "fm_ref", label: "Library ref", readOnly: true },
    { key: "fmeca_line", label: "FMECA line", type: "select", options: lineOpts },
    { key: "equip_class", label: "Equipment class", type: "select", options: classOpts },
    { key: "description", label: "Description", wrap: true },
    { key: "tbf", label: "TBF", readOnly: true },
  ];

  return (
    <>
      <PageHead
        kicker="M14 · CMMS orders"
        title="Work orders"
        lede="Scan FMECA to raise proposed orders. Same tag shares one order with several activities. Approve to release, disregard to drop, or open an order to add another FMECA line as a second activity."
        extra={<button type="button" className="btn compact outline" onClick={() => go("orders/analysis")}>Failure analysis</button>}
      />
      <LibraryPick
        label="Library · failure modes"
        items={library}
        getLabel={(r) => libTag(libVal(r, "FM ref", "row_id"), [libVal(r, "Equipment class"), libVal(r, "Maintainable item"), libVal(r, "Failure mode")].filter(Boolean).join(" · ")) || "(untitled)"}
        onApply={async (r) => {
          await api("/api/work-orders", { method: "POST", body: JSON.stringify({ ...woFromLibrary(r, lib), review_status: "Proposed" }) });
          reload();
        }}
        extra={
          <>
            <select className="search" value={group} onChange={(e) => setGroup(e.target.value as "equipment" | "line")} title="How to group FMECA lines">
              <option value="equipment">One order per equipment (multiple activities)</option>
              <option value="line">One order per FMECA line</option>
            </select>
            <button type="button" className="btn compact" disabled={scanning} onClick={scanFmeca}>
              {scanning ? "Scanning…" : "Scan FMECA"}
            </button>
            {!!proposed && <span className="count">{proposed} to review</span>}
          </>
        }
      />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="order_no"
        titleKey="order_no"
        exportName="ors-work-orders"
        initialFilters={{ review_status: "Proposed" }}
        createTemplate={{ order_type: "PM02", priority: "2", system_status: "CRTD", hours: 0, review_status: "Proposed" }}
        onDraftChange={applyLibraryFields}
        extra={(row) => (
          <>
            <button type="button" className="btn compact outline" onClick={() => go(`order/${row.order_no}`)}>Open work order</button>
            {row.review_status !== "Approved" && (
              <button type="button" className="btn compact" onClick={() => review(row, "Approved")}>Approve</button>
            )}
            {row.review_status !== "Disregarded" && (
              <button type="button" className="btn compact outline" onClick={() => review(row, "Disregarded")}>Disregard</button>
            )}
          </>
        )}
        onCreate={async (row) => { const created = await api("/api/work-orders", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/work-orders/${row.order_no}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { if (confirm(`Delete order ${row.order_no}?`)) { await api(`/api/work-orders/${row.order_no}`, { method: "DELETE" }); reload(); } }}
      />
    </>
  );
}

function WorkOrderWindow({
  orderNo,
  picks,
  lib,
  go,
}: {
  orderNo: string;
  picks: Record<string, string[]>;
  lib?: any;
  go: (id: string) => void;
}) {
  const { rows, reload } = useList("/api/work-orders");
  const { rows: assets } = useList("/api/assets");
  const { rows: fmeca } = useList("/api/fmeca");
  const [draft, setDraft] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [addLine, setAddLine] = useState("");
  const order = rows.find((r) => String(r.order_no) === String(orderNo));
  const library = libFailureModes(lib);
  const locOpts = uniq(assets.map((a) => a.func_loc || a.asset_id));
  const classOpts = libClassOptions(lib, picks["Equipment class (ISO 14224)"]);
  const modeOpts = libSelectOptions(library, "FM ref", ["Failure mode"], String(draft?.failure_mode || order?.failure_mode || ""));
  const lineOpts = uniq(fmeca.map((r) => (r.line != null ? String(r.line) : "")));

  useEffect(() => {
    if (order) setDraft({ ...order });
  }, [order]);

  useEffect(() => {
    if (!orderNo) return;
    api(`/api/work-orders/${encodeURIComponent(orderNo)}`)
      .then((d) => {
        if (d.order) setDraft((cur: any) => ({ ...(cur || {}), ...d.order, ops: d.ops || d.order.ops || [] }));
      })
      .catch(() => {});
  }, [orderNo, rows.length]);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      await api(`/api/work-orders/${orderNo}`, { method: "PUT", body: JSON.stringify(draft) });
      await reload();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  }

  function set(key: string, value: string) {
    setDraft((d: any) => {
      const next = { ...d, [key]: value };
      if (key === "func_loc" || key === "asset_id") {
        const loc = next.func_loc || next.asset_id;
        const asset = assets.find((a) => a.func_loc === loc || a.asset_id === loc);
        if (asset) {
          next.loc_description = asset.description || next.loc_description;
          next.equip_class = asset.equip_class || next.equip_class;
          next.asset_id = asset.asset_id;
          next.sort_field = next.sort_field || asset.asset_id;
        }
      }
      if (key === "fmeca_line") {
        const fm = fmeca.find((r) => String(r.line) === String(value));
        if (fm) {
          next.failure_mode = fm.failure_mode || next.failure_mode;
          next.failure_code = fm.mechanism || fm.failure_mode || next.failure_code;
          next.fm_ref = fm.fm_ref || next.fm_ref;
          next.func_loc = next.func_loc || fm.func_loc;
          next.tech_object_desc = next.tech_object_desc || fm.rec_task;
        }
      }
      if (key === "failure_mode") {
        const parsed = libChoice(value);
        const hit = parsed.id
          ? library.find((x) => libVal(x, "FM ref", "row_id") === parsed.id)
          : library.find((x) => libVal(x, "Failure mode") === parsed.text);
        if (hit) Object.assign(next, woFromLibrary(hit, lib));
      }
      return next;
    });
  }

  if (!rows.length && !order) {
    return <PageHead kicker="M14 · Work order" title={orderNo} lede="Loading work order…" />;
  }
  if (!order && !draft) {
    return (
      <>
        <PageHead kicker="M14 · Work order" title={orderNo} lede="This order is not in the project register." />
        <button type="button" className="btn compact outline" onClick={() => go("orders")}>Back to work orders</button>
      </>
    );
  }

  const rec = draft || order;
  const ops = (rec?.ops || []) as any[];
  const usedLines = new Set(ops.map((o) => String(o.fmeca_line ?? "")).filter((x) => x && x !== "null" && x !== "undefined"));
  if (rec?.fmeca_line != null && rec.fmeca_line !== "") usedLines.add(String(rec.fmeca_line));
  const addOpts = fmeca.filter((r) => !usedLines.has(String(r.line))).sort((a, b) => {
    const loc = String(rec?.func_loc || "");
    const aHit = loc && a.func_loc === loc ? 0 : 1;
    const bHit = loc && b.func_loc === loc ? 0 : 1;
    return aHit - bHit || Number(a.line) - Number(b.line);
  });
  const linkedFm = fmeca.filter((r) => usedLines.has(String(r.line)) || (rec?.func_loc && r.func_loc === rec.func_loc && r.failure_mode === rec.failure_mode));

  return (
    <div className="wo-win">
      <PageHead
        kicker={`M14 · ${rec.order_type || "PM02"}`}
        title={`Order ${rec.order_no}`}
        lede={rec.tech_object_desc || rec.description || "Work order for this plant."}
      />
      <div className="form-actions" style={{ marginTop: 0, marginBottom: 8 }}>
        <button type="button" className="btn compact outline" onClick={() => go("orders")}>All work orders</button>
        <button type="button" className="btn compact outline" onClick={() => go("orders/analysis")}>Failure analysis</button>
        {rec.func_loc && (
          <button type="button" className="btn compact outline" onClick={() => go(`asset/${rec.asset_id || rec.func_loc}`)}>Open equipment</button>
        )}
        {rec.fmeca_line != null && rec.fmeca_line !== "" && (
          <button type="button" className="btn compact outline" onClick={() => go("fmeca")}>Open FMECA</button>
        )}
        {rec.review_status !== "Approved" && (
          <button type="button" className="btn compact" onClick={async () => {
            try { await api(`/api/work-orders/${orderNo}/review`, { method: "POST", body: JSON.stringify({ to: "Approved" }) }); await reload(); }
            catch (ex) { setErr(ex instanceof Error ? ex.message : String(ex)); }
          }}>Approve</button>
        )}
        {rec.review_status !== "Disregarded" && (
          <button type="button" className="btn compact outline" onClick={async () => {
            try { await api(`/api/work-orders/${orderNo}/review`, { method: "POST", body: JSON.stringify({ to: "Disregarded" }) }); await reload(); }
            catch (ex) { setErr(ex instanceof Error ? ex.message : String(ex)); }
          }}>Disregard</button>
        )}
      </div>
      <div className="asset-meta">
        <Badge value={rec.review_status} />
        <Badge value={rec.order_type} />
        <Badge value={rec.system_status} />
        <Badge value={rec.priority ? `Priority ${rec.priority}` : ""} />
        <Badge value={rec.failure_code} />
      </div>
      {err && <p className="err">{err}</p>}
      <form className="detail" onSubmit={save}>
        <p className="eyebrow">Work order</p>
        <h2>{rec.tech_object_desc || rec.description || rec.order_no}</h2>
        <div className="form-grid">
          <label className="field"><span>Order</span><input value={rec.order_no || ""} readOnly /></label>
          <label className="field"><span>Order type</span>
            <select value={rec.order_type || ""} onChange={(e) => set("order_type", e.target.value)}>
              {["PM01", "PM02", "PM03"].map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Priority</span>
            <select value={rec.priority || ""} onChange={(e) => set("priority", e.target.value)}>
              {["1", "2", "3", "4"].map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>System status</span><input value={rec.system_status || ""} onChange={(e) => set("system_status", e.target.value)} /></label>
          <label className="field"><span>Total actual hours</span><input type="number" step="0.01" value={rec.hours ?? ""} onChange={(e) => set("hours", e.target.value)} /></label>
          <label className="field"><span>Generic description</span><input value={rec.generic_desc || ""} onChange={(e) => set("generic_desc", e.target.value)} /></label>
          <label className="field"><span>ABC indicator</span>
            <select value={rec.abc_indicator || ""} onChange={(e) => set("abc_indicator", e.target.value)}>
              <option value="">—</option>
              {["A", "B", "C", "U"].map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Functional location</span>
            <select value={rec.func_loc || ""} onChange={(e) => set("func_loc", e.target.value)}>
              <option value="">—</option>
              {locOpts.map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Equipment</span><input value={rec.equipment_no || ""} onChange={(e) => set("equipment_no", e.target.value)} /></label>
          <label className="field"><span>Description of functional location</span><input value={rec.loc_description || ""} onChange={(e) => set("loc_description", e.target.value)} /></label>
          <label className="field"><span>Maint. planner</span><input value={rec.planner || ""} onChange={(e) => set("planner", e.target.value)} /></label>
          <label className="field"><span>Main work center</span><input value={rec.work_center || ""} onChange={(e) => set("work_center", e.target.value)} /></label>
          <label className="field"><span>Activity type/cat</span>
            <select value={rec.activity_type || ""} onChange={(e) => set("activity_type", e.target.value)}>
              <option value="">—</option>
              {["001", "002", "003", "004"].map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
          <label className="field"><span>Notification</span><input value={rec.notification || ""} onChange={(e) => set("notification", e.target.value)} /></label>
          <label className="field" style={{ gridColumn: "1 / -1" }}><span>Description of technical object</span><textarea value={rec.tech_object_desc || ""} onChange={(e) => set("tech_object_desc", e.target.value)} rows={3} /></label>
          <label className="field"><span>Maintenance plan</span><input value={rec.maint_plan || ""} onChange={(e) => set("maint_plan", e.target.value)} /></label>
          <label className="field"><span>Maintenance item</span><input value={rec.maint_item || ""} onChange={(e) => set("maint_item", e.target.value)} /></label>
          <label className="field"><span>Group</span><input value={rec.group_code || ""} onChange={(e) => set("group_code", e.target.value)} /></label>
          <label className="field"><span>Group counter</span><input value={rec.group_counter || ""} onChange={(e) => set("group_counter", e.target.value)} /></label>
          <label className="field"><span>Plant</span><input value={rec.plant || ""} onChange={(e) => set("plant", e.target.value)} /></label>
          <label className="field"><span>Created on</span><input type="date" value={String(rec.created_on || "").slice(0, 10)} onChange={(e) => set("created_on", e.target.value)} /></label>
          <label className="field"><span>Entered by</span><input value={rec.created_by || ""} onChange={(e) => set("created_by", e.target.value)} /></label>
          <label className="field"><span>Basic start date</span><input type="date" value={String(rec.basic_start || "").slice(0, 10)} onChange={(e) => set("basic_start", e.target.value)} /></label>
          <label className="field"><span>Sort field</span><input value={rec.sort_field || ""} onChange={(e) => set("sort_field", e.target.value)} /></label>
          <label className="field"><span>Failure code</span><input value={rec.failure_code || ""} onChange={(e) => set("failure_code", e.target.value)} /></label>
          <label className="field"><span>Failure mode</span>
            <select value={selectLibValue(rec.failure_mode || "", modeOpts)} onChange={(e) => set("failure_mode", e.target.value)}>
              <option value="">—</option>
              {modeOpts.map((o) => <option key={o.value} value={typeof o === "string" ? o : o.value}>{typeof o === "string" ? o : o.label}</option>)}
            </select>
          </label>
          <label className="field"><span>Library ref</span><input value={rec.fm_ref || ""} readOnly /></label>
          <label className="field"><span>FMECA line</span>
            <select value={rec.fmeca_line ?? ""} onChange={(e) => set("fmeca_line", e.target.value)}>
              <option value="">—</option>
              {lineOpts.map((x) => <option key={x} value={x}>Line {x}</option>)}
            </select>
          </label>
          <label className="field"><span>Equipment class</span>
            <select value={rec.equip_class || ""} onChange={(e) => set("equip_class", e.target.value)}>
              <option value="">—</option>
              {classOpts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
          <label className="field" style={{ gridColumn: "1 / -1" }}><span>Description</span><textarea value={rec.description || ""} onChange={(e) => set("description", e.target.value)} rows={2} /></label>
        </div>
        <div className="form-actions">
          <button className="btn" type="submit" disabled={busy}>{busy ? "Saving…" : "Save work order"}</button>
        </div>
      </form>

      <div className="linked">
        <h2>Activities</h2>
        <p className="lede">One work order can carry several FMECA tasks. Add another line from the same plant, then approve the order when the pack is right.</p>
        {ops.length ? (
          <TableCard>
            <table className="grid">
              <thead>
                <tr>
                  <th>Op</th>
                  <th>FMECA line</th>
                  <th>Failure mode</th>
                  <th>Failure code</th>
                  <th>Activity</th>
                  <th>Hours</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {ops.map((o: any) => (
                  <tr key={o.id || o.op_no}>
                    <td>{o.op_no}</td>
                    <td>{o.fmeca_line || "—"}</td>
                    <td>{o.failure_mode}</td>
                    <td>{o.failure_code}</td>
                    <td className="wrap">{o.description || o.rec_task}</td>
                    <td>{o.hours || 0}</td>
                    <td className="actions">
                      <button
                        type="button"
                        className="btn compact outline"
                        onClick={async () => {
                          if (!confirm(`Remove activity ${o.op_no}?`)) return;
                          try {
                            await api(`/api/work-orders/${orderNo}/ops/${o.id}`, { method: "DELETE" });
                            await reload();
                          } catch (ex) {
                            setErr(ex instanceof Error ? ex.message : String(ex));
                          }
                        }}
                      >Remove</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableCard>
        ) : (
          <p className="lede">No activities yet. Add a FMECA line below.</p>
        )}
        <div className="toolbar lib-pick" style={{ marginTop: 10 }}>
          <span className="eyebrow" style={{ marginBottom: 0 }}>Add FMECA activity</span>
          <select className="search" value={addLine} onChange={(e) => setAddLine(e.target.value)}>
            <option value="">{addOpts.length ? "Select a FMECA line" : "All FMECA lines are already on an order"}</option>
            {addOpts.map((r) => (
              <option key={r.line} value={r.line}>
                Line {r.line} · {r.func_loc || r.equipment || "—"} · {r.failure_mode || r.rec_task || "line"}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn compact"
            disabled={!addLine}
            onClick={async () => {
              try {
                await api(`/api/work-orders/${orderNo}/ops`, { method: "POST", body: JSON.stringify({ fmeca_line: addLine }) });
                setAddLine("");
                await reload();
              } catch (ex) {
                setErr(ex instanceof Error ? ex.message : String(ex));
              }
            }}
          >Add activity</button>
        </div>
      </div>

      {!!linkedFm.length && (
        <div className="linked">
          <h2>Linked FMECA</h2>
          <TableCard>
            <table className="grid">
              <thead><tr><th>Line</th><th>Failure mode</th><th>Function</th><th>Library</th><th>Class</th></tr></thead>
              <tbody>
                {linkedFm.map((r: any) => (
                  <tr key={r.line}>
                    <td>{r.line}</td>
                    <td>{r.failure_mode}</td>
                    <td>{r.function}</td>
                    <td>{r.fm_ref}</td>
                    <td>{r.crit_class}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableCard>
        </div>
      )}

    </div>
  );
}

function selectLibValue(current: string, opts: { value: string; label: string }[] | string[]) {
  const list = opts.map((o) => typeof o === "string" ? { value: o, label: o } : o);
  if (list.some((o) => o.value === current)) return current;
  const hit = list.find((o) => o.label === current || o.label.endsWith(` · ${current}`));
  return hit ? hit.value : current;
}

function Tasks({ picks, lib }: { picks: Record<string, string[]>; lib?: any }) {
  const { rows, reload } = useList("/api/tasks");
  const cols: Col[] = [
    { key: "task_id", label: "Task ID", readOnly: true, list: true },
    { key: "line_id", label: "FMECA line", type: "number" },
    { key: "asset_id", label: "Functional location", width: 180, list: true },
    { key: "description", label: "Task description", wrap: true, width: 280, list: true },
    { key: "task_type", label: "Type", type: "select", options: uniq([...(picks["Task type"] || []), ...((lib?.strategy || []) as any[]).map((r) => r["Task type"])]), list: true },
    { key: "freq_val", label: "Freq.", type: "number" },
    { key: "freq_unit", label: "Unit", type: "select", options: uniq([...(picks["Frequency unit"] || []), ...((lib?.strategy || []) as any[]).map((r) => r["Base freq. unit"])]) },
    { key: "pf_interval", label: "P-F interval" },
    { key: "trade", label: "Trade", type: "select", options: uniq([...(picks["Trade"] || []), ...((lib?.strategy || []) as any[]).map((r) => r.Trade)]) },
    { key: "persons", label: "Persons", type: "number" },
    { key: "manhours", label: "Man-hours", type: "number" },
    { key: "hours_yr", label: "Hrs/yr", readOnly: true },
    { key: "shutdown", label: "Shutdown", type: "select", options: ["Yes", "No"] },
    { key: "permit", label: "Permit", type: "select", options: picks["Permit / isolation"] },
    { key: "spares", label: "Spares", wrap: true },
    { key: "doc_ref", label: "Procedure" },
    { key: "cmms_ref", label: "CMMS" },
    { key: "status", label: "Status", type: "select", options: ["Draft", "Approved", "Loaded to CMMS", "Withdrawn"], list: true },
  ];
  return (
    <>
      <PageHead kicker="M03 · SAE JA1011" title="Maintenance strategy" lede="Only this project’s tasks. Strategy rows can be copied from the shared library, then adjusted for this plant." />
      <LibraryPick
        label="Library · strategy"
        items={lib?.strategy || []}
        getLabel={(r) => libTag(libVal(r, "Strategy ID", "row_id"), [libVal(r, "Task type"), libVal(r, "Task description")].filter(Boolean).join(" · ")) || "(untitled)"}
        onApply={async (r) => {
          await api("/api/tasks", {
            method: "POST",
            body: JSON.stringify({
              description: r["Task description"] || "Library task",
              task_type: r["Task type"] || "TBM",
              freq_val: r["Base freq. value"] || 1,
              freq_unit: r["Base freq. unit"] || "Weekly",
              trade: r.Trade || "",
              persons: r.Persons || 1,
              manhours: r["Man-hours"] || 1,
              shutdown: r["Shutdown required"] || "No",
            }),
          });
          reload();
        }}
      />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="task_id"
        titleKey="description"
        exportName="ors-tasks"
        createTemplate={{ description: "New task", task_type: "TBM", freq_val: 1, freq_unit: "Weekly", persons: 1, manhours: 1 }}
        onCreate={async (row) => { const created = await api("/api/tasks", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/tasks/${row.task_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { if (confirm(`Delete ${row.task_id}?`)) { await api(`/api/tasks/${row.task_id}`, { method: "DELETE" }); reload(); } }}
      />
    </>
  );
}

function Inspect({ picks, lib }: { picks: Record<string, string[]>; lib?: any }) {
  const { rows, reload } = useList("/api/inspections");
  const [idx, setIdx] = useState(0);
  const current = rows[idx];
  const cols: Col[] = [
    { key: "no", label: "No.", readOnly: true, list: true },
    { key: "task_id", label: "Source task" },
    { key: "func_loc", label: "Functional location", width: 180, list: true },
    { key: "checkpoint", label: "Checkpoint", wrap: true, width: 240, list: true },
    { key: "method", label: "Method", type: "select", options: picks["Inspection method"] },
    { key: "criteria", label: "Acceptance criteria", wrap: true },
    { key: "unit", label: "Unit" },
    { key: "min_val", label: "Min", type: "number" },
    { key: "max_val", label: "Max", type: "number" },
    { key: "reading", label: "Reading", type: "number" },
    { key: "result", label: "Result", type: "select", options: picks["Inspection result"], list: true },
    { key: "photo_req", label: "Photo", type: "select", options: ["Yes", "No"] },
    { key: "comment", label: "Comment / defect", wrap: true },
    { key: "action_raised", label: "Action", readOnly: true },
  ];
  async function record(result?: string, reading?: number) {
    if (!current) return;
    await api(`/api/inspections/${current.no}`, { method: "PUT", body: JSON.stringify({ result, reading }) });
    reload();
    if (idx < rows.length - 1) setIdx(idx + 1);
  }
  return (
    <>
      <PageHead kicker="M04 · Route sheet" title="Inspection & routines" lede="Only this project’s checkpoints. Instruction library rows can be added as checkpoints when you need them." />
      <LibraryPick
        label="Library · instructions"
        items={lib?.instructions || []}
        getLabel={(r) => libTag(libVal(r, "MI ref", "row_id"), libVal(r, "Instruction title", "Title")) || "(untitled)"}
        onApply={async (r) => {
          await api("/api/inspections", {
            method: "POST",
            body: JSON.stringify({
              checkpoint: r["Instruction title"] || r.Title || "Library checkpoint",
              method: r.Method || "Visual",
              criteria: r["What good looks like"] || r["Acceptance criteria"] || r["Instruction body"] || "",
            }),
          });
          reload();
        }}
      />
      {current && (
        <div className="detail">
          <p className="eyebrow">Checkpoint {idx + 1} of {rows.length} · {current.task_id} · {current.method}</p>
          <h2>{current.checkpoint}</h2>
          <p className="lede">{current.criteria} {current.min_val != null ? `(${current.min_val}–${current.max_val} ${current.unit})` : ""}</p>
          <div className="toolbar">
            {current.min_val != null ? (
              <>
                <input className="search" style={{ flex: "0 0 120px" }} type="number" defaultValue={current.reading ?? ""} id="rdg" />
                <button className="btn" type="button" onClick={() => record(undefined, Number((document.getElementById("rdg") as HTMLInputElement).value))}>Record reading</button>
              </>
            ) : (
              <>
                <button className="btn" type="button" onClick={() => record("Pass")}>Pass</button>
                <button className="btn danger" type="button" onClick={() => record("Fail")}>Fail</button>
              </>
            )}
            <button className="btn outline" type="button" disabled={idx === 0} onClick={() => setIdx(idx - 1)}>Previous</button>
            <button className="btn outline" type="button" disabled={idx >= rows.length - 1} onClick={() => setIdx(idx + 1)}>Next</button>
          </div>
        </div>
      )}
      <Grid
        columns={cols}
        rows={rows}
        rowKey="no"
        titleKey="checkpoint"
        exportName="ors-inspections"
        createTemplate={{ checkpoint: "New checkpoint", method: "Visual", criteria: "Define acceptance criteria" }}
        onCreate={async (row) => { const created = await api("/api/inspections", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/inspections/${row.no}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/inspections/${row.no}`, { method: "DELETE" }); reload(); }}
      />
    </>
  );
}

function Actions({
  picks,
  lib,
  go,
  lineFilter,
}: {
  picks: Record<string, string[]>;
  lib?: any;
  go: (id: string) => void;
  lineFilter?: string;
}) {
  const { rows, setRows, reload } = useList("/api/actions");
  const { rows: fmeca } = useList("/api/fmeca");

  useEffect(() => {
    let live = true;
    api("/api/actions/sync-fmeca", { method: "POST" })
      .then((data) => {
        if (!live) return;
        if (Array.isArray(data?.actions)) setRows(data.actions);
        else reload();
      })
      .catch(() => { if (live) reload(); });
    return () => { live = false; };
  }, []);

  const lineOpts = uniq(fmeca.map((r) => (r.line != null ? `Line ${r.line}` : "")));
  const locOpts = uniq(fmeca.map((r) => r.func_loc));
  const modeOpts = uniq(fmeca.map((r) => r.failure_mode));
  const classOpts = uniq(fmeca.map((r) => r.crit_class));
  const initialFilters: Record<string, string> = { source_type: "FMECA" };
  if (lineFilter) initialFilters.source_ref = `Line ${lineFilter}`;

  const cols: Col[] = [
    { key: "action_id", label: "Action ID", readOnly: true, list: true },
    { key: "source_type", label: "Source", type: "select", options: ["FMECA", "Inspection", "Incident", "Audit", "Readiness", "Other"], filter: true },
    { key: "source_ref", label: "FMECA line", type: "select", options: lineOpts, filter: true },
    { key: "func_loc", label: "Functional location", width: 180, list: true, filter: true, options: locOpts },
    { key: "failure_mode", label: "Failure mode", readOnly: true, wrap: true, width: 200, filter: true, options: modeOpts },
    { key: "crit_class", label: "FMECA class", readOnly: true, filter: true, options: classOpts },
    { key: "description", label: "Action description", wrap: true, width: 280, list: true },
    { key: "category", label: "Category", type: "select", options: uniq([...(picks["Action category"] || []), ...((lib?.actions || []) as any[]).map((r) => r["Action type"] || r.Lever)]) },
    { key: "priority", label: "Priority", type: "select", options: picks["Action priority"], list: true, filter: true },
    { key: "owner", label: "Owner" },
    { key: "raised_date", label: "Raised", type: "date" },
    { key: "due_date", label: "Due", type: "date" },
    { key: "status", label: "Status", type: "select", options: picks["Action status"], list: true, filter: true },
    { key: "days_to_due", label: "Days", readOnly: true },
    { key: "ageing", label: "Ageing", readOnly: true, list: true, filter: true },
    { key: "pct_complete", label: "% complete", type: "number" },
    { key: "evidence", label: "Evidence", wrap: true },
  ];
  return (
    <>
      <PageHead
        kicker="M05 · Linked to FMECA"
        title="Proactive action register"
        lede="Actions are raised from logged FMECA lines. Filter by source, FMECA line, location, failure mode and class. Inspection and other sources stay in the same register — clear Source to see them."
      />
      {lineFilter && (
        <div className="form-actions" style={{ marginTop: 0, marginBottom: 12 }}>
          <button type="button" className="btn compact outline" onClick={() => go("fmeca")}>Back to FMECA</button>
          <button type="button" className="btn compact outline" onClick={() => go("actions")}>All FMECA actions</button>
        </div>
      )}
      <LibraryPick
        label="Library · proactive actions"
        items={lib?.actions || []}
        getLabel={(r) => libTag(libVal(r, "Action ref", "row_id"), [libVal(r, "Failure mechanism"), libVal(r, "Proactive action to consider")].filter(Boolean).join(" · ")) || "(untitled)"}
        onApply={async (r) => {
          const line = lineFilter || "";
          const fm = line ? fmeca.find((x) => String(x.line) === line) : null;
          await api("/api/actions", {
            method: "POST",
            body: JSON.stringify({
              source_type: "FMECA",
              source_ref: line ? `Line ${line}` : "",
              func_loc: fm?.func_loc || "",
              description: r["Proactive action to consider"] || "Library action",
              category: r["Action type"] || r.Lever || "",
              priority: "P2",
              owner: r["Typical owner"] || "",
              status: "Open",
            }),
          });
          reload();
        }}
      />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="action_id"
        titleKey="description"
        exportName="ors-actions"
        initialFilters={initialFilters}
        createTemplate={{ source_type: "FMECA", source_ref: lineFilter ? `Line ${lineFilter}` : "", description: "New action", priority: "P2", status: "Open" }}
        extra={(row) => row.fmeca_line != null ? (
          <button type="button" className="btn compact outline" onClick={() => go("fmeca")}>Open FMECA</button>
        ) : null}
        onCreate={async (row) => { const created = await api("/api/actions", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/actions/${row.action_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/actions/${row.action_id}`, { method: "DELETE" }); reload(); }}
      />
    </>
  );
}

function Readiness() {
  const [data, setData] = useState<any>(null);
  const reload = () => {
    const pid = projectId();
    if (!pid) { setData(null); return; }
    api("/api/readiness").then(setData).catch(() => setData(null));
  };
  useEffect(() => { reload(); }, [projectId()]);
  if (!data) return <p>Loading…</p>;
  const cols: Col[] = [
    { key: "element_id", label: "Element ID", readOnly: true, list: true },
    { key: "category", label: "Category", wrap: true, width: 180, list: true },
    { key: "description", label: "Readiness element", wrap: true, width: 280, list: true },
    { key: "evidence", label: "Objective evidence", wrap: true, width: 240 },
    { key: "gate", label: "Gate" },
    { key: "accountable", label: "Accountable" },
    { key: "weight", label: "Weight", type: "number" },
    { key: "pct_complete", label: "% complete", type: "number", list: true },
    { key: "rag", label: "RAG", readOnly: true, list: true },
    { key: "action_ref", label: "Open action" },
  ];
  return (
    <>
      <PageHead kicker="M06 · ISO 55001 gates" title="Operational readiness" lede="Percent complete is the working input and must be evidence-backed. The score and RAG recalculate on every save." />
      <div className="kpis">
        <div><label>Overall</label><b>{Math.round(data.overall.pct * 100)}%</b></div>
        {data.gates.map((g: any) => (
          <div key={g.gate}><label>{g.gate}</label><b>{Math.round(g.pct * 100)}%</b></div>
        ))}
      </div>
      <Grid columns={cols} rows={data.elements} rowKey="element_id" titleKey="description" exportName="ors-readiness" onChange={async (row, key, value) => { await api(`/api/readiness/${row.element_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }} />
    </>
  );
}

function Punches() {
  const { rows, reload } = useList("/api/punches");
  const cols: Col[] = [
    { key: "punch_id", label: "Punch ID", readOnly: true, list: true },
    { key: "system", label: "System / location", width: 180, list: true },
    { key: "discipline", label: "Discipline" },
    { key: "class", label: "Class", type: "select", options: ["A", "B", "C"], list: true },
    { key: "description", label: "Description", wrap: true, width: 280, list: true },
    { key: "raised_by", label: "Raised by" },
    { key: "owner", label: "Owner" },
    { key: "due_date", label: "Due", type: "date" },
    { key: "status", label: "Status", type: "select", options: ["Open", "In progress", "Cleared"], list: true },
  ];
  return (
    <>
      <PageHead kicker="M07 · Commissioning" title="Defect / punch list" lede="Select a punch item. A items block start-up." />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="punch_id"
        titleKey="description"
        exportName="ors-punches"
        createTemplate={{ description: "New punch item", class: "B" }}
        onCreate={async (row) => { const created = await api("/api/punches", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/punches/${row.punch_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/punches/${row.punch_id}`, { method: "DELETE" }); reload(); }}
      />
    </>
  );
}

function Spares() {
  const { rows, reload } = useList("/api/spares");
  const cols: Col[] = [
    { key: "material_id", label: "Material ID", readOnly: true, list: true },
    { key: "description", label: "Description", wrap: true, width: 240, list: true },
    { key: "asset_id", label: "Asset", list: true },
    { key: "criticality", label: "Criticality" },
    { key: "min_qty", label: "Min", type: "number", list: true },
    { key: "stock_qty", label: "Stock", type: "number", list: true },
    { key: "insurance", label: "Insurance spare", type: "select", options: ["Yes", "No"] },
    { key: "lead_days", label: "Lead days", type: "number" },
    { key: "bin_loc", label: "Bin" },
  ];
  return (
    <>
      <PageHead kicker="M08 · Warehouse readiness" title="Spares & materials" lede="Select a spare line. Stock below min is a readiness gap." />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="material_id"
        titleKey="description"
        exportName="ors-spares"
        createTemplate={{ description: "New spare" }}
        onCreate={async (row) => { const created = await api("/api/spares", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/spares/${row.material_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/spares/${row.material_id}`, { method: "DELETE" }); reload(); }}
      />
    </>
  );
}

function Documents() {
  const { rows, reload } = useList("/api/documents");
  const cols: Col[] = [
    { key: "doc_id", label: "Doc ID", readOnly: true, list: true },
    { key: "title", label: "Title", wrap: true, width: 280, list: true },
    { key: "type", label: "Type", list: true },
    { key: "asset_id", label: "Asset / area" },
    { key: "discipline", label: "Discipline" },
    { key: "status", label: "Status", type: "select", options: ["Missing", "Partial", "In progress", "Issued", "Approved"], list: true },
    { key: "owner", label: "Owner" },
    { key: "received", label: "Received", type: "select", options: ["Yes", "No"] },
    { key: "file_name", label: "File", type: "file", list: true },
  ];
  return (
    <>
      <PageHead kicker="M09 · Document register" title="Documentation" lede="Store the actual file on a record. Click the file name in the inspector to open it in Chrome." />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="doc_id"
        titleKey="title"
        exportName="ors-documents"
        createTemplate={{ title: "New document", type: "Manual", status: "Missing", received: "No" }}
        onCreate={async (row) => { const created = await api("/api/documents", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/documents/${row.doc_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/documents/${row.doc_id}`, { method: "DELETE" }); reload(); }}
        onFileUpload={async (row, file) => { await apiUpload(`/api/documents/${row.doc_id}/file`, file); reload(); }}
        fileUrl={(row) => row.stored_name ? documentFileUrl(String(row.doc_id)) : ""}
      />
    </>
  );
}

function Training() {
  const { rows, reload } = useList("/api/training");
  const cols: Col[] = [
    { key: "record_id", label: "ID", readOnly: true, list: true },
    { key: "person", label: "Person / cohort", wrap: true, list: true },
    { key: "position", label: "Position" },
    { key: "competency", label: "Competency", wrap: true, width: 240, list: true },
    { key: "required", label: "Required", type: "select", options: ["Yes", "No"] },
    { key: "status", label: "Status", type: "select", options: ["Gap", "In progress", "Competent"], list: true },
    { key: "assessor", label: "Assessor" },
    { key: "date_done", label: "Date", type: "date" },
  ];
  return (
    <>
      <PageHead kicker="M10 · People readiness" title="Training & competency" lede="Select a competency record to edit gaps and evidence." />
      <Grid
        columns={cols}
        rows={rows}
        rowKey="record_id"
        titleKey="person"
        exportName="ors-training"
        createTemplate={{ person: "New person", competency: "Define competency" }}
        onCreate={async (row) => { const created = await api("/api/training", { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={async (row, key, value) => { await api(`/api/training/${row.record_id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) }); reload(); }}
        onDelete={async (row) => { await api(`/api/training/${row.record_id}`, { method: "DELETE" }); reload(); }}
      />
    </>
  );
}

function Admin() {
  const [users, setUsers] = useState<User[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [form, setForm] = useState({ name: "", email: "", role: "Reliability Eng.", password: genPassword(), project_ids: [] as number[] });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [issued, setIssued] = useState<{ name: string; email: string; password: string } | null>(null);

  async function reload() {
    const [u, p] = await Promise.all([api("/api/users"), api("/api/projects")]);
    setUsers(u);
    setProjects(p);
  }
  useEffect(() => { reload(); }, []);

  async function addUser(e: FormEvent) {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      const created = await api("/api/users", { method: "POST", body: JSON.stringify(form) });
      setIssued({ name: created.name, email: created.email, password: created.password });
      setForm({ name: "", email: "", role: "Reliability Eng.", password: genPassword(), project_ids: [] });
      await reload();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  }

  function toggleFormProject(id: number, on: boolean) {
    setForm((f) => ({
      ...f,
      project_ids: on ? [...f.project_ids, id] : f.project_ids.filter((x) => x !== id),
    }));
  }

  async function saveUserProjects(u: User, id: number, on: boolean) {
    const ids = new Set(u.project_ids || []);
    if (on) ids.add(id);
    else ids.delete(id);
    await api(`/api/users/${u.id}`, { method: "PUT", body: JSON.stringify({ project_ids: [...ids] }) });
    setUsers(await api("/api/users"));
  }

  async function resetPassword(u: User) {
    const password = genPassword();
    if (!confirm(`Set a new password for ${u.name} (${u.email})? They will need this to sign in.`)) return;
    setErr("");
    setBusy(true);
    try {
      const updated = await api(`/api/users/${u.id}`, { method: "PUT", body: JSON.stringify({ password }) });
      setIssued({ name: updated.name, email: updated.email, password: updated.password || password });
      await reload();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  }

  async function removeUser(u: User) {
    if (u.email === "admin") return;
    if (!confirm(`Delete ${u.name} (${u.email})? They will lose access immediately.`)) return;
    setErr("");
    setBusy(true);
    try {
      await api(`/api/users/${u.id}`, { method: "DELETE" });
      await reload();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHead kicker="M12 · Users and roles" title="Admin & configuration" lede="Create accounts, grant plants, reset passwords, or delete people. The built-in Admin account cannot be deleted." />
      <h2 className="section-title">Add user</h2>
      <form className="detail" onSubmit={addUser}>
        <div className="form-grid">
          <label className="field">
            <span>Name</span>
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          </label>
          <label className="field">
            <span>Email / username</span>
            <input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
          </label>
          <label className="field">
            <span>Role</span>
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              {["Operator / Artisan", "Area Supervisor", "Maintenance Eng.", "Reliability Eng.", "Process Eng.", "Commissioning Mgr", "Project Eng. Manager", "HSE", "Warehouse / Planner", "Document Controller", "Executive (read-only)", "System Admin"].map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Password</span>
            <div className="pw-row">
              <input value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={8} />
              <button type="button" className="btn outline compact" onClick={() => setForm({ ...form, password: genPassword() })}>Generate</button>
            </div>
          </label>
        </div>
        {form.role !== "System Admin" && (
          <div className="access-picks">
            <span className="eyebrow">Project access</span>
            {projects.length ? projects.map((p) => (
              <label key={p.id} className="check">
                <input type="checkbox" checked={form.project_ids.includes(p.id)} onChange={(e) => toggleFormProject(p.id, e.target.checked)} />
                {p.code} — {p.name}
              </label>
            )) : <p className="lede">Create a project first, then grant it here.</p>}
          </div>
        )}
        {err && <p className="err">{err}</p>}
        <div className="form-actions">
          <button className="btn" type="submit" disabled={busy}>{busy ? "Adding…" : "Add user"}</button>
        </div>
        {issued && (
          <p className="issued">
            Password for <b>{issued.name}</b> ({issued.email}): <code>{issued.password}</code>
          </p>
        )}
      </form>
      <h2 className="section-title">Users</h2>
      <TableCard maxHeight={520}>
        <table className="grid">
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Projects</th><th /></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.name}</td>
                <td>{u.email}</td>
                <td>
                  {u.email === "admin" ? (
                    u.role
                  ) : (
                    <select className="cell-input" value={u.role} onChange={async (e) => {
                      await api(`/api/users/${u.id}`, { method: "PUT", body: JSON.stringify({ role: e.target.value }) });
                      setUsers(await api("/api/users"));
                    }}>
                      {["Operator / Artisan", "Area Supervisor", "Maintenance Eng.", "Reliability Eng.", "Process Eng.", "Commissioning Mgr", "Project Eng. Manager", "HSE", "Warehouse / Planner", "Document Controller", "Executive (read-only)", "System Admin"].map((r) => <option key={r}>{r}</option>)}
                    </select>
                  )}
                </td>
                <td>
                  {u.role === "System Admin" ? (
                    <span className="muted">All projects</span>
                  ) : (
                    <div className="access-picks compact">
                      {projects.map((p) => (
                        <label key={p.id} className="check">
                          <input
                            type="checkbox"
                            checked={(u.project_ids || []).includes(p.id)}
                            onChange={(e) => saveUserProjects(u, p.id, e.target.checked)}
                          />
                          {p.code}
                        </label>
                      ))}
                      {!projects.length && <span className="muted">None</span>}
                    </div>
                  )}
                </td>
                <td className="actions">
                  <button type="button" className="btn compact outline" disabled={busy} onClick={() => resetPassword(u)}>Reset password</button>
                  {u.email !== "admin" && (
                    <button type="button" className="btn compact outline" disabled={busy} onClick={() => removeUser(u)}>Delete</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableCard>
    </>
  );
}

function fmtDiff(changes: Record<string, { from?: unknown; to?: unknown }>) {
  const keys = Object.keys(changes || {});
  if (!keys.length) return "—";
  return keys.map((k) => `${k}: ${changes[k]?.from ?? "∅"} → ${changes[k]?.to ?? "∅"}`).join(" · ");
}

function ChangeLog() {
  const [data, setData] = useState<any>({ items: [], stats: {} });
  const [flt, setFlt] = useState({ q: "", entity: "", action: "", user: "", from: "", to: "" });
  const qs = useMemo(() => {
    const p = new URLSearchParams();
    Object.entries(flt).forEach(([k, v]) => { if (v) p.set(k, v); });
    p.set("limit", "500");
    return p.toString();
  }, [flt]);
  useEffect(() => { api(`/api/audit?${qs}`).then(setData).catch(() => setData({ items: [], stats: {} })); }, [qs, projectId()]);
  const st = data.stats || {};
  return (
    <>
      <PageHead kicker="Report log · who changed what" title="Change log" lede="Creates and edits in this project are recorded against the signed-in user. Times follow the SNTP clock when the integrator is online." />
      <div className="kpis">
        <div><label>Rows shown</label><b>{st.shown ?? 0}</b></div>
        <div><label>Today</label><b>{st.today ?? 0}</b></div>
        <div><label>People</label><b>{st.users ?? 0}</b></div>
        <div><label>Failed logins</label><b>{st.failed_logins ?? 0}</b></div>
      </div>
      <div className="toolbar">
        <input className="search" placeholder="Search user, record, field…" value={flt.q} onChange={(e) => setFlt({ ...flt, q: e.target.value })} />
        <input className="search" style={{ flex: "0 0 160px", minWidth: 120 }} placeholder="User" value={flt.user} onChange={(e) => setFlt({ ...flt, user: e.target.value })} />
        <input className="search" style={{ flex: "0 0 150px", minWidth: 130 }} type="date" value={flt.from} onChange={(e) => setFlt({ ...flt, from: e.target.value })} title="From date" />
        <input className="search" style={{ flex: "0 0 150px", minWidth: 130 }} type="date" value={flt.to} onChange={(e) => setFlt({ ...flt, to: e.target.value })} title="To date" />
        <select className="search" style={{ flex: "0 0 150px", minWidth: 120 }} value={flt.entity} onChange={(e) => setFlt({ ...flt, entity: e.target.value })}>
          <option value="">All entities</option>
          {["asset", "fmeca", "task", "inspection", "action", "work_order", "readiness", "punch", "spare", "document", "training", "user", "session", "backup", "sntp", "mail", "settings", "library"].map((x) => <option key={x}>{x}</option>)}
        </select>
        <select className="search" style={{ flex: "0 0 150px", minWidth: 120 }} value={flt.action} onChange={(e) => setFlt({ ...flt, action: e.target.value })}>
          <option value="">All actions</option>
          {["create", "update", "delete", "transition", "login", "logout", "login_failed", "sync", "restore", "test"].map((x) => <option key={x}>{x}</option>)}
        </select>
        <ExportButtons
          name="ors-change-log"
          columns={[
            { key: "at", label: "When" },
            { key: "who", label: "Who" },
            { key: "email", label: "Email" },
            { key: "role", label: "Role" },
            { key: "action", label: "Action" },
            { key: "entity", label: "Entity" },
            { key: "record_id", label: "Record" },
            { key: "ip", label: "IP" },
          ]}
          rows={(data.items || []).map((a: any) => ({ ...a, changes: fmtDiff(a.changes) }))}
        />
      </div>
      <TableCard>
        <table className="grid">
          <thead>
            <tr><th>When</th><th>Who</th><th>Role</th><th>Action</th><th>Entity</th><th>Record</th><th>Changes</th><th>IP</th></tr>
          </thead>
          <tbody>
            {(data.items || []).map((a: any) => (
              <tr key={a.id}>
                <td>{a.at}</td>
                <td>{a.who}{a.email ? <div className="muted">{a.email}</div> : null}</td>
                <td>{a.role || "—"}</td>
                <td><Badge value={a.action} /></td>
                <td>{a.entity}</td>
                <td>{a.record_id}</td>
                <td className="wrap">{fmtDiff(a.changes)}{a.note ? ` ${a.note}` : ""}</td>
                <td>{a.ip || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableCard>
    </>
  );
}

function Integration({ user }: { user: User }) {
  const admin = user.role === "System Admin";
  const [cfg, setCfg] = useState<any>(null);
  const [backups, setBackups] = useState<any>({ files: [], log: [] });
  const [mail, setMail] = useState<any[]>([]);
  const [msg, setMsg] = useState("");
  const reload = () => {
    api("/api/ops/settings").then(setCfg);
    api("/api/ops/backups").then(setBackups);
    api("/api/ops/mail").then(setMail);
  };
  useEffect(() => { reload(); }, []);
  async function save() {
    setMsg("");
    try {
      setCfg(await api("/api/ops/settings", { method: "PUT", body: JSON.stringify(cfg) }));
      setMsg("Settings saved.");
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  async function run(path: string, body?: unknown) {
    setMsg("");
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
      setMsg(r.error ? String(r.error) : r.filename ? `Backup ${r.filename}` : r.status || "Done.");
      reload();
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  }
  if (!cfg) return <p>Loading…</p>;
  return (
    <>
      <PageHead kicker="M13 · Integration layer" title="Backup, mail and SNTP" lede="Plant time comes from the SNTP server. The database is copied on a schedule. Notifications go out through SMTP, or stay in the local outbox if a mail host is not set." />
      {msg && <p className={/fail|error/i.test(msg) ? "err" : "lede"}>{msg}</p>}

      <div className="detail">
        <p className="eyebrow">SNTP server</p>
        <h2>Time synchronisation</h2>
        <p className="lede">Audit stamps use this clock. Set the plant time server, or leave pool.ntp.org for a public source.</p>
        <div className="form-grid">
          <label className="field"><span>Server host</span><input value={cfg.sntp.host} disabled={!admin} onChange={(e) => setCfg({ ...cfg, sntp: { ...cfg.sntp, host: e.target.value } })} /></label>
          <label className="field"><span>Port</span><input type="number" value={cfg.sntp.port} disabled={!admin} onChange={(e) => setCfg({ ...cfg, sntp: { ...cfg.sntp, port: Number(e.target.value) } })} /></label>
          <label className="field"><span>Interval (minutes)</span><input type="number" value={cfg.sntp.interval_min} disabled={!admin} onChange={(e) => setCfg({ ...cfg, sntp: { ...cfg.sntp, interval_min: Number(e.target.value) } })} /></label>
        </div>
        <label className="check"><input type="checkbox" checked={!!cfg.sntp.enabled} disabled={!admin} onChange={(e) => setCfg({ ...cfg, sntp: { ...cfg.sntp, enabled: e.target.checked } })} /> Enable scheduled SNTP sync</label>
        <p className="lede">Last sync: {cfg.last_sntp_at || "never"} · Offset {cfg.sntp_offset_ms || 0} ms · {cfg.last_sntp_status || "—"}</p>
        <div className="form-actions">
          {admin && <button type="button" className="btn" onClick={() => run("/api/ops/sntp/sync")}>Sync now</button>}
          {admin && <button type="button" className="btn outline" onClick={save}>Save settings</button>}
        </div>
      </div>

      <div className="detail">
        <p className="eyebrow">Scheduled backup</p>
        <h2>SQLite copies</h2>
        <p className="lede">A file copy of the user / library / settings database is written to data/backups. This does not replace a project backup — those live on the Projects page and download only that plant’s registers.</p>
        <div className="form-grid">
          <label className="field"><span>Interval</span>
            <select value={cfg.backup.interval} disabled={!admin} onChange={(e) => setCfg({ ...cfg, backup: { ...cfg.backup, interval: e.target.value } })}>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
            </select>
          </label>
          <label className="field"><span>Hour (local)</span><input type="number" min={0} max={23} value={cfg.backup.hour} disabled={!admin} onChange={(e) => setCfg({ ...cfg, backup: { ...cfg.backup, hour: Number(e.target.value) } })} /></label>
          <label className="field"><span>Keep last</span><input type="number" min={1} max={90} value={cfg.backup.keep} disabled={!admin} onChange={(e) => setCfg({ ...cfg, backup: { ...cfg.backup, keep: Number(e.target.value) } })} /></label>
        </div>
        <label className="check"><input type="checkbox" checked={!!cfg.backup.enabled} disabled={!admin} onChange={(e) => setCfg({ ...cfg, backup: { ...cfg.backup, enabled: e.target.checked } })} /> Enable scheduled backup</label>
        <p className="lede">Last backup: {cfg.last_backup_at || "never"}</p>
        <div className="form-actions">
          {admin && <button type="button" className="btn" onClick={() => run("/api/ops/backup")}>Backup now</button>}
          {admin && <button type="button" className="btn outline" onClick={save}>Save settings</button>}
        </div>
        <h2 className="section-title">Backup files</h2>
        <TableCard maxHeight={240}>
          <table className="grid">
            <thead><tr><th>File</th><th>Size</th><th>Written</th>{admin && <th />}</tr></thead>
            <tbody>
              {(backups.files || []).map((f: any) => (
                <tr key={f.filename}>
                  <td>{f.filename}</td>
                  <td>{Math.round((f.size_bytes || 0) / 1024)} KB</td>
                  <td>{f.mtime}</td>
                  {admin && (
                    <td className="actions">
                      <button type="button" className="btn compact outline" onClick={() => { if (confirm(`Restore ${f.filename}? This replaces the live database.`)) run("/api/ops/backup/restore", { filename: f.filename }); }}>Restore</button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </TableCard>
      </div>

      <div className="detail">
        <p className="eyebrow">Email notifications</p>
        <h2>SMTP and outbox</h2>
        <p className="lede">If SMTP is blank, messages are kept locally so you can still see what would have been sent. Creates and deletes notify immediately; a daily digest covers the rest.</p>
        <div className="form-grid">
          <label className="field"><span>SMTP host</span><input value={cfg.smtp.host} disabled={!admin} placeholder="smtp.plant.local" onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, host: e.target.value } })} /></label>
          <label className="field"><span>Port</span><input type="number" value={cfg.smtp.port} disabled={!admin} onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, port: Number(e.target.value) } })} /></label>
          <label className="field"><span>From</span><input value={cfg.smtp.from_addr} disabled={!admin} onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, from_addr: e.target.value } })} /></label>
          <label className="field"><span>Notify to</span><input value={cfg.smtp.to} disabled={!admin} placeholder="reliability@kcc.local" onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, to: e.target.value } })} /></label>
          <label className="field"><span>Username</span><input value={cfg.smtp.user} disabled={!admin} onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, user: e.target.value } })} /></label>
          <label className="field"><span>Password</span><input type="password" value={cfg.smtp.password} disabled={!admin} onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, password: e.target.value } })} /></label>
          <label className="field"><span>Digest hour</span><input type="number" min={0} max={23} value={cfg.notify.digest_hour} disabled={!admin} onChange={(e) => setCfg({ ...cfg, notify: { ...cfg.notify, digest_hour: Number(e.target.value) } })} /></label>
        </div>
        <label className="check"><input type="checkbox" checked={!!cfg.smtp.tls} disabled={!admin} onChange={(e) => setCfg({ ...cfg, smtp: { ...cfg.smtp, tls: e.target.checked } })} /> STARTTLS</label>
        <label className="check"><input type="checkbox" checked={!!cfg.notify.on_create_delete} disabled={!admin} onChange={(e) => setCfg({ ...cfg, notify: { ...cfg.notify, on_create_delete: e.target.checked } })} /> Email on create / delete</label>
        <label className="check"><input type="checkbox" checked={!!cfg.notify.on_change} disabled={!admin} onChange={(e) => setCfg({ ...cfg, notify: { ...cfg.notify, on_change: e.target.checked } })} /> Email on every field edit</label>
        <label className="check"><input type="checkbox" checked={!!cfg.notify.on_backup} disabled={!admin} onChange={(e) => setCfg({ ...cfg, notify: { ...cfg.notify, on_backup: e.target.checked } })} /> Email when a backup finishes</label>
        <label className="check"><input type="checkbox" checked={!!cfg.notify.on_sntp_fail} disabled={!admin} onChange={(e) => setCfg({ ...cfg, notify: { ...cfg.notify, on_sntp_fail: e.target.checked } })} /> Email if SNTP fails</label>
        <div className="form-actions">
          {admin && <button type="button" className="btn outline" onClick={save}>Save settings</button>}
          {admin && <button type="button" className="btn" onClick={() => run("/api/ops/mail/test", { to: cfg.smtp.to })}>Send test</button>}
          {admin && <button type="button" className="btn secondary" onClick={() => run("/api/ops/mail/digest")}>Send digest now</button>}
        </div>
        <h2 className="section-title">Outbox</h2>
        <TableCard maxHeight={280}>
          <table className="grid">
            <thead><tr><th>When</th><th>Kind</th><th>To</th><th>Subject</th><th>Status</th><th>Error</th></tr></thead>
            <tbody>
              {mail.map((m: any) => (
                <tr key={m.id}>
                  <td>{m.created_at}</td>
                  <td>{m.kind}</td>
                  <td>{m.to_email || "—"}</td>
                  <td className="wrap">{m.subject}</td>
                  <td><Badge value={m.status} /></td>
                  <td className="wrap">{m.error || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableCard>
      </div>
    </>
  );
}

function Library() {
  const [data, setData] = useState<any>(null);
  const [kind, setKind] = useState("failureModes");
  const [klass, setKlass] = useState("");
  const [mech, setMech] = useState("");
  const reload = () => api("/api/library").then(setData);
  useEffect(() => { reload(); }, []);
  if (!data) return <p>Loading…</p>;

  const tabs = [
    { id: "equipment", label: "Equipment" },
    { id: "failureModes", label: "Failure modes" },
    { id: "strategy", label: "Strategy" },
    { id: "opContext", label: "Context" },
    { id: "actions", label: "Actions" },
    { id: "instructions", label: "Instructions" },
  ];
  const cols = libraryColumns(kind, data);
  const idField = { equipment: "Class ID", failureModes: "FM ref", strategy: "Strategy ID", opContext: "Factor ID", actions: "Action ref", instructions: "MI ref" }[kind] as string;
  let rows = (data[kind] || []) as any[];
  if (klass) rows = rows.filter((r) => String(r["Equipment class"] || "") === klass);
  if (mech) rows = rows.filter((r) => String(r.Mechanism || r["Failure mechanism"] || "") === mech);

  async function save(row: any, key: string, value: unknown) {
    await api(`/api/library/${kind}/${row.id}`, { method: "PUT", body: JSON.stringify({ [key]: value }) });
    reload();
  }

  return (
    <>
      <PageHead kicker="Libraries 1–6 · editable" title="Equipment library" lede="Workshop defaults for failure modes, strategy, actions and instructions. Select a row to edit it in the inspector." />
      <div className="tabs">
        {tabs.map((t) => (
          <button key={t.id} type="button" className={kind === t.id ? "active" : ""} onClick={() => { setKind(t.id); setMech(""); }}>
            {t.label}
            <em>{(data[t.id] || []).length}</em>
          </button>
        ))}
      </div>
      <div className="toolbar">
        <select className="search" style={{ flex: "0 0 220px" }} value={klass} onChange={(e) => setKlass(e.target.value)}>
          <option value="">All equipment classes</option>
          {(data.classes || []).map((c: string) => <option key={c}>{c}</option>)}
        </select>
        {(kind === "failureModes" || kind === "actions") && (
          <select className="search" style={{ flex: "0 0 200px" }} value={mech} onChange={(e) => setMech(e.target.value)}>
            <option value="">All mechanisms</option>
            {(data.mechanisms || []).map((c: string) => <option key={c}>{c}</option>)}
          </select>
        )}
      </div>
      <Grid
        columns={cols}
        rows={rows}
        rowKey="id"
        titleKey={idField}
        exportName={`ors-library-${kind}`}
        createTemplate={() => {
          const blank: Record<string, unknown> = {};
          cols.forEach((c) => { if (!c.readOnly) blank[c.key] = c.type === "number" ? 3 : ""; });
          if (klass) blank["Equipment class"] = klass;
          if (kind === "failureModes") blank["Failure mode"] = "New failure mode";
          if (kind === "strategy") blank["Task description"] = "New strategy task";
          if (kind === "actions") blank["Proactive action to consider"] = "New proactive action";
          if (kind === "instructions") blank["Instruction title"] = "New instruction";
          if (kind === "equipment") blank["Equipment class"] = "New equipment class";
          if (kind === "opContext") blank["Context factor"] = "New context factor";
          return blank;
        }}
        onCreate={async (row) => { const created = await api(`/api/library/${kind}`, { method: "POST", body: JSON.stringify(row) }); await reload(); return created; }}
        onChange={save}
        onDelete={async (row) => {
          if (confirm(`Delete ${row[idField] || row.row_id}?`)) {
            await api(`/api/library/${kind}/${row.id}`, { method: "DELETE" });
            reload();
          }
        }}
      />
    </>
  );
}

function libraryColumns(kind: string, data: any): Col[] {
  const classes = data.classes || [];
  const mechs = data.mechanisms || [];
  const tasks = ["Inspection", "CBM", "TBM", "FF", "RTF", "Redesign"];
  if (kind === "equipment") {
    return [
      { key: "Class ID", label: "Class ID", width: 90, list: true },
      { key: "Equipment class", label: "Equipment class", wrap: true, width: 180, list: true },
      { key: "Maintainable items / sub-units", label: "Maintainable items", wrap: true, width: 240, list: true },
      { key: "Primary function", label: "Function", wrap: true, width: 220, list: true },
      { key: "Typical operating context", label: "Operating context", wrap: true },
      { key: "Dominant failure pattern", label: "Failure pattern" },
      { key: "Key failure drivers", label: "Failure drivers", wrap: true },
      { key: "Default criticality", label: "Criticality", type: "select", options: ["A - Critical", "B - Significant", "C - Moderate", "D - Low"], list: true },
      { key: "Strategy profile ref", label: "Profile" },
      { key: "Applicable condition monitoring", label: "Condition monitoring", wrap: true },
    ];
  }
  if (kind === "failureModes") {
    return [
      { key: "FM ref", label: "Ref", readOnly: true, width: 90, list: true },
      { key: "Equipment class", label: "Class", type: "select", options: classes, width: 160, list: true },
      { key: "Maintainable item", label: "Item", width: 140 },
      { key: "Function", label: "Function", wrap: true, width: 200 },
      { key: "Functional failure", label: "Functional failure", wrap: true },
      { key: "Failure mode", label: "Failure mode", wrap: true, width: 220, list: true },
      { key: "Mechanism", label: "Mechanism", type: "select", options: mechs },
      { key: "Typical cause", label: "Cause", wrap: true },
      { key: "Typical consequence", label: "Consequence", type: "select", options: ["Safety", "Environment", "Production", "Cost"] },
      { key: "S", label: "S", type: "number", width: 60 },
      { key: "O", label: "O", type: "number", width: 60 },
      { key: "D", label: "D", type: "number", width: 60 },
      { key: "RPN", label: "RPN", readOnly: true, list: true },
      { key: "Class", label: "Risk class", readOnly: true, list: true },
      { key: "Suggested task type", label: "Task", type: "select", options: tasks },
      { key: "Typical P-F interval", label: "P-F" },
    ];
  }
  if (kind === "strategy") {
    return [
      { key: "Strategy ID", label: "ID", readOnly: true, width: 140, list: true },
      { key: "Equipment class", label: "Class", type: "select", options: classes, width: 160, list: true },
      { key: "Task type", label: "Type", type: "select", options: tasks, list: true },
      { key: "Task description", label: "Task", wrap: true, width: 280, list: true },
      { key: "Base freq. value", label: "Freq.", type: "number" },
      { key: "Base freq. unit", label: "Unit" },
      { key: "Trade", label: "Trade" },
      { key: "Persons", label: "Persons", type: "number" },
      { key: "Man-hours", label: "Hours", type: "number" },
      { key: "Shutdown required", label: "Shutdown", type: "select", options: ["Yes", "No"] },
      { key: "Addresses failure modes", label: "Failure modes", wrap: true },
    ];
  }
  if (kind === "opContext") {
    return [
      { key: "Factor ID", label: "ID", width: 90, list: true },
      { key: "Context factor", label: "Factor", wrap: true, width: 180, list: true },
      { key: "Option", label: "Option", wrap: true, width: 200, list: true },
      { key: "What it means", label: "Meaning", wrap: true, width: 240, list: true },
      { key: "Interval multiplier", label: "Multiplier", type: "number" },
      { key: "Effect on criticality", label: "Criticality effect" },
      { key: "Strategy implication", label: "Strategy implication", wrap: true, width: 260 },
    ];
  }
  if (kind === "actions") {
    return [
      { key: "Action ref", label: "Ref", readOnly: true, width: 90, list: true },
      { key: "Failure mechanism", label: "Mechanism", type: "select", options: mechs, list: true },
      { key: "Consequence category", label: "Consequence", type: "select", options: ["Safety", "Environment", "Production", "Cost"] },
      { key: "Proactive action to consider", label: "Action", wrap: true, width: 280, list: true },
      { key: "Lever", label: "Lever" },
      { key: "Action type", label: "Type" },
      { key: "Typical owner", label: "Owner" },
      { key: "Effort", label: "Effort", type: "select", options: ["Low", "Medium", "High"] },
      { key: "Expected effect", label: "Effect", wrap: true },
      { key: "When to prefer it", label: "When to prefer", wrap: true },
    ];
  }
  return [
    { key: "MI ref", label: "Ref", readOnly: true, width: 120, list: true },
    { key: "Equipment class", label: "Class", type: "select", options: classes, width: 160, list: true },
    { key: "Linked strategy ID", label: "Strategy" },
    { key: "Task type", label: "Type", type: "select", options: tasks, list: true },
    { key: "Instruction title", label: "Title", wrap: true, width: 280, list: true },
    { key: "Trade", label: "Trade" },
    { key: "Duration (h)", label: "Hours", type: "number" },
    { key: "Permits / isolation", label: "Permits", wrap: true },
    { key: "Steps", label: "Steps", type: "number" },
    { key: "Tools and instruments", label: "Tools", wrap: true },
    { key: "Revision", label: "Rev" },
    { key: "Status", label: "Status", type: "select", options: ["Draft", "In review", "Approved"], list: true },
  ];
}

function Scoring() {
  const [spec, setSpec] = useState<any>(null);
  useEffect(() => { api("/api/spec").then(setSpec); }, []);
  if (!spec) return <p>Loading…</p>;
  return (
    <>
      <PageHead kicker="06 Risk scoring · 07 RCM logic" title="Scoring and decision rules" lede={spec.meta.scoringConvention} />
      <TableCard>
        <table className="grid">
          <thead><tr><th>Score</th><th>Rating</th><th>Safety / health</th><th>Environment</th><th>Production</th><th>Cost</th></tr></thead>
          <tbody>
            {spec.scoring.severity.map((s: any) => (
              <tr key={s.Score}><td>{s.Score}</td><td>{s.Rating}</td><td className="wrap">{s["Safety / health"]}</td><td className="wrap">{s.Environment}</td><td className="wrap">{s.Production}</td><td>{s["Cost of the event"]}</td></tr>
            ))}
          </tbody>
        </table>
      </TableCard>
      <h2 className="section-title">RCM rules</h2>
      <TableCard>
        <table className="grid">
          <thead><tr><th>Rule</th><th>Question</th><th>Result</th><th>Basis</th></tr></thead>
          <tbody>
            {spec.rcm.rules.map((r: any) => (
              <tr key={r.Rule}><td>{r.Rule}</td><td className="wrap">{r.Question}</td><td className="wrap">{r["Resulting task type"]}</td><td className="wrap">{r["Engineering basis"]}</td></tr>
            ))}
          </tbody>
        </table>
      </TableCard>
    </>
  );
}

function Spec() {
  const [spec, setSpec] = useState<any>(null);
  useEffect(() => { api("/api/spec").then(setSpec); }, []);
  if (!spec) return <p>Loading…</p>;
  return (
    <>
      <PageHead kicker="02 Data model · 13 Roles · 14 Workflows · 17 Backlog" title="Build specification" lede={spec.goldenThread} />
      <h2 className="section-title">Modules</h2>
      <TableCard maxHeight={360}>
        <table className="grid">
          <thead><tr><th>Ref</th><th>Module</th><th>Purpose</th><th>Screens</th><th>Owner</th><th>Phase</th></tr></thead>
          <tbody>
            {spec.modules.map((m: any) => (
              <tr key={m.Ref}><td>{m.Ref}</td><td>{m.Module}</td><td className="wrap">{m.Purpose}</td><td className="wrap">{m.Screens}</td><td>{m["Process owner"]}</td><td>{m.Phase}</td></tr>
            ))}
          </tbody>
        </table>
      </TableCard>
      <h2 className="section-title">Workflows</h2>
      <TableCard maxHeight={320}>
        <table className="grid">
          <thead><tr><th>Record</th><th>From</th><th>To</th><th>Who</th><th>Precondition</th></tr></thead>
          <tbody>
            {spec.workflows.map((w: any, i: number) => (
              <tr key={i}><td>{w["Record type"]}</td><td>{w["From status"]}</td><td>{w["To status"]}</td><td>{w["Who can do it"]}</td><td className="wrap">{w["Precondition enforced by the system"]}</td></tr>
            ))}
          </tbody>
        </table>
      </TableCard>
    </>
  );
}
