"use client";
import { useEffect, useState, useRef, type FormEvent } from "react";
import {
  LayoutDashboard,
  Users,
  ClipboardList,
  Layers,
  ChartNoAxesCombined,
  ArrowLeft,
  ArrowUpRight,
  ArrowRight,
  RefreshCw,
  LogOut,
  Plus,
  Search,
  Download,
  CheckCircle2,
  ChevronRight,
  Upload,
  UserRoundCheck,
} from "lucide-react";
import { Brand } from "@/components/Brand";
import { ThemeSwitch } from "@/components/ThemeSwitch";
import {
  request,
  download,
  mutate,
  configured,
  retryOnce,
  whileWaking,
  SIGNED_OUT,
  type LiveTask,
  type LivePack,
} from "@/lib/live-api";
import { professions } from "@/lib/professions";

type Person = {
  id: string;
  name: string;
  role: string;
  email?: string;
  verified?: boolean;
  profession?: string;
  qualification?: string;
  joined?: string;
  provider?: string;
};
type Pack = Pick<LivePack, "id" | "title" | "version" | "synthetic"> & {
  taskType?: string;
};
type Task = LiveTask & {
  assignee: string;
  assigneeId: string;
  reviewerId: string;
  managerName?: string;
  createdAt: string;
  updatedAt: string;
  audit: { id: string; action: string; role: string; at: string }[];
};
const sections = [
  "Overview",
  "Assignments",
  "Submissions",
  "Workers",

  "Templates",
  "Analytics",
];
const icons = [
  LayoutDashboard,
  ClipboardList,
  UserRoundCheck,
  Users,

  Layers,
  ChartNoAxesCombined,
];
const when = (s?: string | null) =>
  s
    ? new Date(s).toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
      })
    : "—";
const initials = (s: string) =>
  s
    .split(" ")
    .slice(0, 2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
const status = (t: Task) =>
  t.state === "Reviewed"
    ? "Approved"
    : t.state === "Expert Review"
      ? "Awaiting review"
      : t.state === "In Progress" && t.reviewer.remarks
        ? "Changes requested"
        : t.state;
const packKey = (p: Pack) => p.id + "@" + p.version;
const packPath = (id: string, v: string) =>
  "/api/v1/packs/" + encodeURIComponent(id) + "/" + encodeURIComponent(v);
const post = (path: string, data: unknown) =>
  request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
function Logout() {
  return (
    <form method="post" action="/api/logout">
      <button className="ad-logout" aria-label="Log out">
        <LogOut size={17} /> Log out
      </button>
    </form>
  );
}

export default function Console() {
  const [me, setMe] = useState<Person>(),
    [people, setPeople] = useState<Person[]>([]),
    [packs, setPacks] = useState<Pack[]>([]),
    [tasks, setTasks] = useState<Task[]>([]);
  const [view, setView] = useState("Overview"),
    [previous, setPrevious] = useState("Overview"),
    [query, search] = useState(""),
    [filter, choose] = useState("All");
  const [detail, setDetail] = useState<Task>(),
    [pack, setPack] = useState<LivePack>(),
    [person, setPerson] = useState<Person>();
  const [busy, wait] = useState(false),
    [error, fail] = useState(""),
    [notice, notify] = useState("");
  const mounted = useRef(false);
  const [revision, setRevision] = useState<{ id: string; version: number }>();
  const [updatesPaused, setUpdatesPaused] = useState(false);
  // Two taps can land before the screen shows it is busy.
  const inFlight = useRef(false);
  const stale = !!(
    detail &&
    revision?.id === detail.id &&
    revision.version > detail.version
  );
  const admin = me?.role === "admin";
  // Guests from before practice was kept separate cannot sign back in for a task.
  const workers = people.filter(
    (u) => u.role === "worker" && (u.email || u.name !== "Guest worker"),
  );
  const pending = tasks.filter((t) => t.state === "Expert Review"),
    approved = tasks.filter((t) => t.state === "Reviewed");
  const late = tasks.filter(
    (t) =>
      t.state !== "Reviewed" && t.dueAt && Date.parse(t.dueAt) < Date.now(),
  );
  const signed = approved.filter((t) => t.reviewer.signedAt);
  const averageHours =
    signed.reduce(
      (sum, t) =>
        sum + Date.parse(t.reviewer.signedAt!) - Date.parse(t.createdAt),
      0,
    ) /
    3600000 /
    signed.length;
  const returned = tasks.filter((t) =>
    t.audit.some((a) => a.action === "Task returned"),
  );
  const percent = tasks.length
    ? Math.round((100 * approved.length) / tasks.length)
    : 0;
  const nameOf = (id: string) => people.find((u) => u.id === id)?.name;
  function go(next: string) {
    setView(next);
    search("");
    choose("All");
    fail("");
    notify("");
    window.scrollTo(0, 0);
  }
  async function run(fn: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    wait(true);
    fail("");
    notify("");
    try {
      await fn();
    } catch (e) {
      fail(
        e instanceof Error &&
          (e.name === "TimeoutError" || e instanceof TypeError)
          ? "Connection interrupted. Refresh the console to check what was saved."
          : e instanceof Error
            ? e.message
            : "Please try again.",
      );
    } finally {
      inFlight.current = false;
      wait(false);
    }
  }
  async function refresh() {
    if (!configured())
      throw Error("The team console needs a connected backend.");
    const all = Promise.all([
      request<Task[]>("/api/v1/tasks"),
      request<Pack[]>("/api/v1/packs"),
      request<Person[]>("/api/v1/users"),
    ]);
    // Who is asking decides what to do, so a refusal here is handled below.
    all.catch(() => {});
    const user = await request<Person>("/api/v1/me");
    if (user.role === "worker") {
      window.location.replace("/app/live");
      return;
    }
    if (user.role !== "admin")
      throw Error("This account has no console access.");
    const [rows, library, directory] = await all;
    setMe(user);
    setPeople(directory);
    setPacks(library);
    setTasks(rows);
  }
  // The server answers a change with the saved task, so nothing needs reloading.
  function keep(saved: Task) {
    setTasks((old) => [saved, ...old.filter((t) => t.id !== saved.id)]);
  }
  useEffect(() => {
    if (!mounted.current) {
      mounted.current = true;
      void run(() => whileWaking(refresh));
    }
  }, []);
  useEffect(() => {
    if (!me || busy || (!sections.includes(view) && view !== "Task details"))
      return;
    let active = true;
    let polling = false;
    const poll = async () => {
      if (document.hidden || polling) return;
      polling = true;
      try {
        const revisions = await request<{ id: string; version: number }[]>(
          "/api/v1/tasks/versions",
        );
        if (!active) return;
        setUpdatesPaused(false);
        if (view === "Task details" && detail) {
          const latest = revisions.find((r) => r.id === detail.id);
          if (latest && latest.version > detail.version) setRevision(latest);
          return;
        }
        if (
          revisions.length !== tasks.length ||
          revisions.some(
            (r) => !tasks.some((t) => t.id === r.id && t.version === r.version),
          )
        ) {
          const rows = await request<Task[]>("/api/v1/tasks");
          if (active) setTasks(rows);
        }
      } catch {
        if (active) setUpdatesPaused(true);
      } finally {
        polling = false;
      }
    };
    const timer = setInterval(poll, 15000);
    window.addEventListener("focus", poll);
    document.addEventListener("visibilitychange", poll);
    window.addEventListener("online", poll);
    return () => {
      active = false;
      clearInterval(timer);
      window.removeEventListener("focus", poll);
      document.removeEventListener("visibilitychange", poll);
      window.removeEventListener("online", poll);
    };
  }, [me, busy, view, tasks, detail]);
  async function loadLatest() {
    if (!detail) return;
    const next = await request<Task>("/api/v1/tasks/" + detail.id);
    setDetail(next);
    setTasks((current) => current.map((t) => (t.id === next.id ? next : t)));
    setUpdatesPaused(false);
    notify("Latest report loaded. Check the evidence before deciding.");
  }
  function open(t: Task) {
    void run(async () => {
      const [row, spec] = await Promise.all([
        request<Task>("/api/v1/tasks/" + t.id),
        request<LivePack>(packPath(t.packId, t.packVersion)),
      ]);
      setDetail(row);
      setPack(spec);
      setPrevious(view);
      go("Task details");
    });
  }
  function assign(u?: Person) {
    setPerson(u);
    setPrevious(view);
    go("Assign task");
  }
  function back() {
    go(previous);
  }
  function match(...items: (string | undefined)[]) {
    return items.join(" ").toLowerCase().includes(query.trim().toLowerCase());
  }
  const list = tasks.filter(
    (t) =>
      (view !== "Submissions" ||
        ["Awaiting review", "Changes requested", "Approved"].includes(
          status(t),
        )) &&
      (filter === "All" || status(t) === filter) &&
      match(t.title, t.code, t.assignee, t.site),
  );
  const peopleList = workers.filter((u) =>
    match(u.name, u.email, u.profession, u.qualification),
  );
  const heading = (title: string, extra?: React.ReactNode) => (
    <div className="ad-line">
      <h2>{title}</h2>
      {extra}
    </div>
  );
  const toolbar = (
    <div className="ad-tools">
      <label>
        <Search size={18} />
        <input
          aria-label="Search"
          placeholder="Search by name or keyword"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      </label>
      {["Assignments", "Submissions"].includes(view) && (
        <select
          aria-label="Filter by status"
          value={filter}
          onChange={(e) => choose(e.target.value)}
        >
          {[
            "All",
            "Assigned",
            "In Progress",
            "Changes requested",
            "Awaiting review",
            "Approved",
          ]
            .filter(
              (x) =>
                view !== "Submissions" ||
                !["Assigned", "In Progress"].includes(x),
            )
            .map((x) => (
              <option key={x} value={x}>
                {x === "All" ? "All statuses" : x}
              </option>
            ))}
        </select>
      )}
    </div>
  );
  const rows = (items: Task[]) => (
    <div className="ad-list">
      {items.map((t) => (
        <button
          className="ad-row"
          key={t.id}
          onClick={() => open(t)}
          disabled={busy}
        >
          <span className="ad-icon">
            <ClipboardList size={20} />
          </span>
          <span>
            <b>{t.title}</b>
            <small>
              {t.code} · {t.assignee}
              {t.site ? " · " + t.site : ""}
            </small>
          </span>
          <span className="ad-date">
            {late.includes(t)
              ? "Overdue"
              : t.dueAt
                ? "Due " + when(t.dueAt)
                : when(t.updatedAt)}
          </span>
          <span className="ad-badge" data-state={status(t)}>
            {status(t)}
          </span>
          <ChevronRight size={18} />
        </button>
      ))}
      {!items.length && (
        <p className="ad-empty">
          {query || filter !== "All"
            ? "No matches. Try a different search or status."
            : view === "Submissions"
              ? "Reports will appear here after submission."
              : "No assignments yet."}
        </p>
      )}
    </div>
  );
  const stats = [
    ["Total tasks", tasks.length],
    ["Awaiting review", pending.length],
    ["Approved", approved.length],
    ["Overdue", late.length],
  ] as const;
  if (!me)
    return (
      <main className="ad ad-wait">
        <Brand />
        <p role="status">{error || "Opening your workspace…"}</p>
        {error && (
          <>
            <button className="ad-primary" onClick={() => run(refresh)}>
              Retry loading assignments
            </button>
            <Logout />
          </>
        )}
      </main>
    );
  return (
    <div className="ad">
      <aside>
        <div className="ad-logo">
          <Brand />
          <small>ADMIN</small>
        </div>
        <nav aria-label="Team console">
          {sections.map((item, i) => {
            const Icon = icons[i];
            return (
              (admin || i < 3) && (
                <button
                  key={item}
                  aria-label={item}
                  aria-current={view === item ? "page" : undefined}
                  onClick={() => go(item)}
                  disabled={busy}
                >
                  <Icon size={18} />
                  {item}
                  {i === 2 && pending.length > 0 && <em>{pending.length}</em>}
                </button>
              )
            );
          })}
        </nav>
        <div className="ad-id">
          <span className="ad-avatar">{initials(me.name)}</span>
          <span>
            <b>{me.name}</b>
            <small>Manager</small>
          </span>
        </div>
        <Logout />
      </aside>
      <main>
        <header>
          <span>Admin console / {view}</span>
          <div>
            <button
              aria-label="Refresh console"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await refresh();
                  setUpdatesPaused(false);
                  if (view === "Task details" && detail) await loadLatest();
                  else notify("Up to date");
                })
              }
            >
              <RefreshCw size={17} />
            </button>
            <ThemeSwitch />
            <Logout />
          </div>
        </header>
        <div className="ad-body">
          {!sections.includes(view) && (
            <button className="ad-back" onClick={back}>
              <ArrowLeft size={16} /> {previous}
            </button>
          )}
          <div className="ad-line">
            <h1>
              {view === "Overview"
                ? "Hello, " + me.name.split(" ")[0]
                : view === "Task details"
                  ? detail?.title
                  : view}
            </h1>
            {admin && ["Overview", "Assignments", "Workers"].includes(view) && (
              <button className="ad-primary" onClick={() => assign()}>
                <Plus size={19} />
                Assign task
              </button>
            )}
          </div>
          {busy && <small role="status">Updating…</small>}
          {updatesPaused && (
            <p role="status" className="ad-error">
              Live updates paused. Refresh to reconnect.
            </p>
          )}
          {view === "Task details" && stale && (
            <div role="status" className="ad-revision">
              <strong>This report has changed.</strong>
              <button
                className="ad-primary"
                disabled={busy}
                onClick={() => run(loadLatest)}
              >
                View latest report
              </button>
            </div>
          )}
          {error && (
            <p className="ad-error" role="alert">
              {error}
              {error === SIGNED_OUT && (
                <>
                  {" "}
                  <a
                    href="/login?mode=admin"
                    target="_blank"
                    rel="noreferrer"
                    style={{ textDecoration: "underline" }}
                  >
                    Sign in
                  </a>{" "}
                  in a new tab, then try again here.
                </>
              )}
            </p>
          )}
          {notice && (
            <p className="ad-success" role="status">
              {notice}
            </p>
          )}
          {view === "Overview" && (
            <>
              <section className="ad-hero">
                <div>
                  <small>WORKSPACE PULSE</small>
                  <h2>
                    {pending.length
                      ? pending.length + " awaiting review"
                      : late.length
                        ? late.length + " past due"
                        : "You’re all caught up"}
                  </h2>
                  <p>
                    {workers.length}{" "}
                    {workers.length === 1 ? "worker" : "workers"} ·{" "}
                    {tasks.length - approved.length} open tasks
                  </p>
                  <button
                    onClick={() =>
                      go(pending.length ? "Submissions" : "Assignments")
                    }
                  >
                    {pending.length ? "Open submissions" : "See assignments"}{" "}
                    <ArrowUpRight size={17} />
                  </button>
                </div>
                <div
                  className="ad-ring"
                  style={{
                    background:
                      "conic-gradient(#ffe600 " + percent + "%,#45454c 0)",
                  }}
                >
                  <div>
                    <b>{percent}%</b>
                    <small>Approved</small>
                  </div>
                </div>
              </section>
              <div className="ad-stats">
                {stats.map(([s, n]) => (
                  <article key={s}>
                    <small>{s}</small>
                    <strong>{n}</strong>
                  </article>
                ))}
              </div>
              {heading(
                "Recent assignments",
                <button onClick={() => go("Assignments")}>
                  View all <ArrowRight size={15} />
                </button>,
              )}
              {rows(tasks.slice(0, 6))}
            </>
          )}
          {["Submissions", "Assignments"].includes(view) && (
            <>
              {toolbar}
              {rows(list)}
            </>
          )}
          {admin && view === "Workers" && (
            <>
              {toolbar}
              <div className="ad-list">
                {peopleList.map((u) => (
                  <button
                    className="ad-row"
                    key={u.id}
                    onClick={() => {
                      setPerson(u);
                      setPrevious(view);
                      go("Team member");
                    }}
                  >
                    <span className="ad-avatar">{initials(u.name)}</span>
                    <span>
                      <b>{u.name}</b>
                      <small>
                        {u.email || "Email unavailable"} · {u.provider}
                        {u.verified ? " · Verified" : ""}
                      </small>
                    </span>
                    <span className="ad-date">Joined {when(u.joined)}</span>
                    <span className="ad-badge">
                      {u.qualification || u.profession || "Setup pending"}
                    </span>
                    <ChevronRight size={18} />
                  </button>
                ))}
                {!peopleList.length && (
                  <p className="ad-empty">No matching team members.</p>
                )}
              </div>
            </>
          )}
          {view === "Team member" && person && (
            <>
              <section className="ad-card">
                {heading(
                  person.name,
                  person.role === "worker" && (
                    <button
                      className="ad-primary"
                      onClick={() => assign(person)}
                    >
                      Assign task
                    </button>
                  ),
                )}
                <p>
                  {person.email} · {person.profession || person.qualification} ·
                  Joined {when(person.joined)}
                </p>
              </section>
              {heading("Assignment history")}
              {rows(tasks.filter((t) => t.assigneeId === person.id))}
            </>
          )}
          {view === "Assign task" && (
            <Assign
              workers={workers}

              packs={packs}
              initial={person}
              busy={busy}
              save={(body) =>
                run(async () => {
                  const saved = await retryOnce(() =>
                    post("/api/v1/tasks", body),
                  );
                  keep(saved as Task);
                  go("Assignments");
                  notify("Task assigned");
                })
              }
            />
          )}
          {view === "Task details" && detail && pack && (
            <Details
              key={detail.id}
              t={detail}
              p={pack}
              canDecide={detail.reviewerId === me.id}
              stale={stale}
              managerName={detail.managerName || nameOf(detail.reviewerId)}
              busy={busy}
              downloadFile={(path, file) => run(() => download(path, file))}
              decide={(body) =>
                run(async () => {
                  const id = crypto.randomUUID();
                  const updated = await retryOnce(() =>
                    mutate(detail, "/review", body, id),
                  );
                  setDetail(updated as Task);
                  keep(updated as Task);
                  notify(
                    body.decision === "return"
                      ? "Changes requested"
                      : "Report approved",
                  );
                })
              }
            />
          )}
          {view === "Templates" && admin && (
            <Templates
              packs={packs}
              busy={busy}
              publish={(spec) =>
                run(async () => {
                  await post("/api/v1/packs", spec);
                  await refresh();
                  notify("Template published");
                })
              }
            />
          )}
          {view === "Analytics" && (
            <>
              <div className="ad-stats">
                {stats.map(([s, n]) => (
                  <article key={s}>
                    <small>{s}</small>
                    <strong>{n}</strong>
                  </article>
                ))}
              </div>
              <section className="ad-card">
                {heading("Review performance")}
                <p>
                  Average time from assignment to approval ·{" "}
                  <b>
                    {signed.length
                      ? averageHours < 1
                        ? Math.round(averageHours * 60) + " min"
                        : averageHours.toFixed(1) + " hours"
                      : "No approvals yet"}
                  </b>
                </p>
                <p>
                  Tasks returned for correction · <b>{returned.length}</b>
                </p>
                <p>
                  Open evidence conflicts ·{" "}
                  <b>
                    {tasks.reduce(
                      (n, t) =>
                        n + t.conflicts.filter((c) => !c.resolved).length,
                      0,
                    )}
                  </b>
                </p>
              </section>
              <section className="ad-card">
                {heading("Completion by worker")}
                {workers.map((w) => {
                  const all = tasks.filter((t) => t.assigneeId === w.id),
                    done = all.filter((t) => t.state === "Reviewed").length;
                  return (
                    <div key={w.id} className="ad-bar">
                      <b>{w.name}</b>
                      <progress value={done} max={all.length || 1} />
                      <span>
                        {done} / {all.length}
                      </span>
                    </div>
                  );
                })}
              </section>
              {heading("Overdue tasks")}
              {late.length ? rows(late) : <p>No overdue tasks.</p>}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

type SaveProps = {
  busy: boolean;
  save: (body: Record<string, unknown>) => Promise<void>;
};
function Assign({
  workers,

  packs,
  initial,
  busy,
  save,
}: SaveProps & {
  workers: Person[];

  packs: Pack[];
  initial?: Person;
}) {
  const [id, setId] = useState(initial?.id || ""),
    [key, setKey] = useState("");
  const role = workers.find((w) => w.id === id)?.profession;
  const sorted = [...packs].sort(
    (a, b) => Number(b.taskType === role) - Number(a.taskType === role),
  );
  const selected = sorted.find((p) => packKey(p) === key);
  const [code] = useState(
    () => "KA-" + crypto.randomUUID().slice(0, 8).toUpperCase(),
  );
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!selected) return;
    const fields = Object.fromEntries(new FormData(e.currentTarget));
    void save({
      ...fields,
      code,
      packId: selected.id,
      packVersion: selected.version,
      assigneeId: id,
      dueAt: fields.dueAt ? new Date(String(fields.dueAt)).toISOString() : null,
    });
  }
  return (
    <form className="ad-card ad-form" onSubmit={submit}>
      <h2>Assignment · {code}</h2>
      {(!workers.length || !packs.length) && (
        <p>Add a worker and publish a template to assign work.</p>
      )}
      <label>
        Worker
        <select
          aria-label="Worker"
          required
          value={id}
          onChange={(e) => {
            setId(e.target.value);
            setKey("");
          }}
        >
          <option value="">Select worker</option>
          {workers.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name} · {w.profession || "Setup pending"} ·{" "}
              {w.email || w.id.slice(0, 6)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Checklist
        <select
          aria-label="Checklist"
          required
          value={key}
          onChange={(e) => setKey(e.target.value)}
        >
          <option value="">Select template</option>
          {sorted.map((p) => (
            <option key={packKey(p)} value={packKey(p)}>
              {role && role === p.taskType ? "Recommended · " : ""}
              {p.title} · v{p.version}
              {p.synthetic ? " · Practice" : ""}
            </option>
          ))}
        </select>
      </label>
      <label>
        Task title
        <input
          key={key}
          required
          maxLength={240}
          defaultValue={selected?.title}
          name="title"
          placeholder="Name the work"
        />
      </label>

      <label>
        Site
        <input name="site" maxLength={200} placeholder="Location or site ID" />
      </label>
      <label>
        Due date and time
        <input name="dueAt" type="datetime-local" />
      </label>
      <label>
        Priority
        <select name="priority" defaultValue="normal">
          <option value="normal">Normal</option>
          <option value="high">High</option>
          <option value="low">Low</option>
        </select>
      </label>
      <button className="ad-primary" disabled={busy}>
        Send assignment <ArrowRight size={18} />
      </button>
    </form>
  );
}

function Details({
  t,
  p,
  canDecide,
  stale,
  managerName,
  busy,
  decide,
  downloadFile,
}: {
  t: Task;
  p: LivePack;
  busy: boolean;
  canDecide: boolean;
  stale: boolean;
  managerName?: string;
  decide: SaveProps["save"];
  downloadFile: (path: string, file: string) => void;
}) {
  const [decision, select] = useState("");
  const base = "/api/v1/tasks/" + t.id;
  return (
    <>
      <section className="ad-card">
        <div className="ad-line">
          <b>
            {t.code} · {status(t)}
          </b>
          <small>
            {t.synthetic ? "Practice · " : ""}
            {t.priority} priority
          </small>
        </div>
        <p>
          {t.assignee} · {t.site || "No site specified"}
          {t.dueAt ? " · Due " + new Date(t.dueAt).toLocaleString() : ""}
        </p>
        <p>Assigned by · {managerName}</p>
        {t.reviewer.remarks && (
          <p className="ad-note">
            {t.reviewer.remarks} {t.reviewer.conclusion}
          </p>
        )}
        {["Expert Review", "Reviewed"].includes(t.state) && (
          <div className="ad-line">
            {["pdf", "json"].map((ext) => (
              <button
                className="ad-secondary"
                key={ext}
                onClick={() =>
                  downloadFile(base + "/dossier." + ext, t.code + "." + ext)
                }
              >
                <Download size={16} />
                {ext.toUpperCase()} report
              </button>
            ))}
          </div>
        )}
      </section>
      <section className="ad-card">
        <h2>Observations & evidence</h2>
        {p.steps.map((s, i) => (
          <article key={s.id} className="ad-step">
            <small>
              Step {i + 1} · {t.stepStatus[s.id]}
            </small>
            <h3>{s.title}</h3>
            {p.fields
              .filter((f) => f.stepId === s.id)
              .map((f) => {
                const v = t.fields[f.id];
                return (
                  <div key={f.id} className="ad-fact">
                    <b>{f.label}</b>
                    <span>
                      {String(v?.value ?? "Missing")} {v?.unit}
                    </span>
                    <small>
                      {v?.state}{" "}
                      {v?.confidence != null
                        ? Math.round(v.confidence * 100) + "%"
                        : ""}{" "}
                      {v?.evidenceId && (
                        <a href={"#proof-" + v.evidenceId}>View source</a>
                      )}
                    </small>
                  </div>
                );
              })}
            {t.evidence
              .filter((e) => e.stepId === s.id)
              .map((e) => (
                <div className="ad-proof" id={"proof-" + e.id} key={e.id}>
                  <small>
                    {e.label} · {e.quality} {e.supersededBy ? "· Replaced" : ""}
                  </small>
                  {e.mime?.startsWith("image/") && e.dataUrl && (
                    <img src={e.dataUrl} alt={e.label} />
                  )}
                  {e.type === "audio" && e.dataUrl && (
                    <audio controls src={e.dataUrl} />
                  )}
                  {e.transcript && <p>{e.transcript}</p>}
                  {["audio", "photo", "document", "form"].includes(e.type) && (
                    <button
                      onClick={() =>
                        downloadFile(
                          base + "/evidence/" + e.id + "/file",
                          e.label,
                        )
                      }
                    >
                      <Download size={15} /> Original file
                    </button>
                  )}
                </div>
              ))}
          </article>
        ))}
        {!!t.calculations?.length && (
          <article className="ad-step">
            <h3>Calculations</h3>
            {t.calculations.map((c) => (
              <div key={c.id} className="ad-fact">
                <b>{c.label}</b>
                <span>{c.value ?? "Not available"}</span>
                <small>Calculated from the readings above</small>
              </div>
            ))}
          </article>
        )}
        {t.validation
          .filter((r) => r.result !== "pass")
          .map((r) => (
            <p key={r.ruleId} className="ad-note">
              {r.reason}
            </p>
          ))}
        {t.conflicts
          .filter((c) => !c.resolved)
          .map((c) => (
            <p className="ad-note" key={c.id}>
              Unresolved conflict ·{" "}
              {p.fields.find((f) => f.id === c.fieldId)?.label ?? c.fieldId} ·{" "}
              {c.values.map((v) => String(v.value)).join(" / ")}
            </p>
          ))}
        {t.escalations.map((e) => (
          <p className="ad-note" key={e.id}>
            {e.status} · {e.workerRequest}
          </p>
        ))}
      </section>
      {canDecide && t.state === "Expert Review" && (
        <section className="ad-card">
          <h2>Review decision</h2>
          <fieldset disabled={stale || busy}>
            {stale && (
              <p role="status">Load the latest report above before deciding.</p>
            )}
            <p>Check the sources before recording your decision.</p>
            <div className="ad-line">
              <button className="ad-secondary" onClick={() => select("return")}>
                Request changes
              </button>
              <button className="ad-primary" onClick={() => select("sign_off")}>
                <CheckCircle2 size={18} />
                Approve report
              </button>
            </div>
            {decision && (
              <form
                className="ad-form"
                key={decision}
                onSubmit={(e) => {
                  e.preventDefault();
                  if (stale || busy) return;
                  void decide({
                    ...Object.fromEntries(new FormData(e.currentTarget)),
                    decision,
                  });
                }}
              >
                {decision === "return" ? (
                  <label>
                    Step to correct
                    <select name="stepId">
                      {p.steps.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.title}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <p>
                    Approve the record only. Any open professional questions
                    remain unresolved.
                  </p>
                )}
                <label>
                  Feedback to worker
                  <textarea required name="remarks" />
                </label>
                <button type="button" onClick={() => select("")}>
                  Cancel
                </button>
                <button disabled={busy} className="ad-primary">
                  {decision === "return" ? "Send feedback" : "Confirm approval"}
                </button>
              </form>
            )}
          </fieldset>
        </section>
      )}
      <details className="ad-card">
        <summary>Activity history · {t.audit.length}</summary>
        {t.audit.map((a) => (
          <p key={a.id}>
            {a.action} · {a.role} · {new Date(a.at).toLocaleString()}
          </p>
        ))}
      </details>
    </>
  );
}

function Templates({
  packs,
  publish,
  busy,
}: {
  packs: Pack[];
  publish: SaveProps["save"];
  busy: boolean;
}) {
  const [steps, change] = useState([{ label: "", photo: false }]),
    [error, fail] = useState("");
  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    if (steps.some((s) => !s.label.trim()))
      return fail("Enter each observation label.");
    fail("");
    void publish({
      id: "check-" + crypto.randomUUID(),
      version: "1",
      title: form.get("title"),
      taskType: form.get("role"),
      synthetic: form.has("practice"),
      organizer: "Team console",
      steps: steps.map((s, i) => ({
        id: "step" + i,
        order: i + 1,
        title: s.label,
        instruction: "Record " + s.label + " from the supplied evidence.",
        fieldIds: ["field" + i],
        dependsOn: i ? ["step" + (i - 1)] : [],
        evidenceRequired: s.photo
          ? [{ type: "photo", label: s.label, min: 1 }]
          : [],
      })),
      fields: steps.map((s, i) => ({
        id: "field" + i,
        stepId: "step" + i,
        label: s.label,
        type: "text",
        required: true,
        sourceKind: "reported",
      })),
    });
  }
  return (
    <>
      <details className="ad-card">
        <summary>Create checklist</summary>
        <form onSubmit={create} className="ad-form">
          <label>
            Template title
            <input name="title" required maxLength={160} />
          </label>
          <label>
            Profession
            <select name="role">
              {professions.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          </label>
          {steps.map((s, i) => (
            <div className="ad-pair" key={i}>
              <label>
                Observation {i + 1}
                <input
                  required
                  maxLength={90}
                  value={s.label}
                  onChange={(e) =>
                    change(
                      steps.map((v, j) =>
                        i === j ? { ...s, label: e.target.value } : v,
                      ),
                    )
                  }
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={s.photo}
                  onChange={(e) =>
                    change(
                      steps.map((v, j) =>
                        i === j ? { ...s, photo: e.target.checked } : v,
                      ),
                    )
                  }
                />
                Require photo
              </label>
              {steps.length > 1 && (
                <button
                  type="button"
                  onClick={() => change(steps.filter((_, j) => i !== j))}
                >
                  Remove
                </button>
              )}
            </div>
          ))}
          <button
            className="ad-secondary"
            type="button"
            onClick={() => change([...steps, { label: "", photo: false }])}
          >
            Add step
          </button>
          <label>
            <input type="checkbox" name="practice" defaultChecked />
            Practice only
          </label>
          <button className="ad-primary" disabled={busy}>
            Publish checklist
          </button>
        </form>
      </details>
      <section className="ad-card">
        <h2>Import organizer pack</h2>
        <p>
          Use JSON for custom rules, calculations and evidence requirements.
        </p>
        <form
          className="ad-line"
          onSubmit={async (e) => {
            e.preventDefault();
            const file = new FormData(e.currentTarget).get("file") as File;
            try {
              fail("");
              await publish(JSON.parse(await file.text()));
            } catch {
              fail("Choose a valid JSON file.");
            }
          }}
        >
          <input
            name="file"
            type="file"
            aria-label="Organizer pack"
            required
            accept=".json"
          />
          <button disabled={busy} className="ad-secondary">
            <Upload size={17} />
            Import pack
          </button>
        </form>
      </section>
      {error && <p className="ad-error">{error}</p>}
      <div className="ad-list">
        {packs.map((p) => (
          <article key={packKey(p)} className="ad-line">
            <b>{p.title}</b>
            <small>
              {p.taskType} · v{p.version} ·{" "}
              {p.synthetic ? "Practice" : "Organizer"}
            </small>
          </article>
        ))}
      </div>
    </>
  );
}
