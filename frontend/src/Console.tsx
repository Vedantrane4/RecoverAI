import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type Conversation, type Me, type Overview, type Policy, type QueueItem } from "./opsApi";
import { DEMO_LOGIN } from "./Guide";
import ImpactView from "./Impact";
import { RiderLoop } from "./Rider";

type View = "overview" | "impact" | "queue" | "policy";
type Route = { view: View; filters: Record<string, string>; c?: string };
const VIEWS: View[] = ["overview", "impact", "queue", "policy"];

function readRoute(): Route {
  const q = new URLSearchParams(window.location.search);
  const view = (q.get("view") as Route["view"]) || "overview";
  const c = q.get("c") || undefined;
  const filters: Record<string, string> = {};
  q.forEach((v, k) => {
    if (!["view", "c"].includes(k) && v) filters[k] = v;
  });
  return { view: VIEWS.includes(view) ? view : "overview", filters, c };
}

function writeRoute(r: Route) {
  const q = new URLSearchParams({ view: r.view, ...r.filters });
  if (r.c) q.set("c", r.c);
  window.history.pushState(null, "", `${window.location.pathname}?${q}`);
}

const fmtTime = (s: string | null | undefined) => (s ? new Date(s).toLocaleString() : "—");
const pct = (r: number | null | undefined) => (r === null || r === undefined ? "" : ` · ${(r * 100).toFixed(1)}%`);

/* ---------- small presentational pieces ---------- */

function Logo({ light = false }: { light?: boolean }) {
  return (
    <span className="flex items-center gap-2">
      <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-accent-500 text-sm font-black text-white shadow-md shadow-brand-600/30" aria-hidden>
        R
      </span>
      <span className={`text-lg font-bold tracking-tight ${light ? "text-white" : "text-ink-900"}`}>
        Recover<span className="text-accent-500">AI</span>
      </span>
    </span>
  );
}

const STATE_STYLE: Record<string, string> = {
  COLLECTING: "bg-sky-50 text-sky-700 ring-sky-200",
  AWAITING_CONFIRMATION: "bg-brand-50 text-brand-700 ring-brand-200",
  APPLYING: "bg-violet-50 text-violet-700 ring-violet-200",
  VERIFIED: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  REVIEW: "bg-amber-50 text-amber-800 ring-amber-200",
  HANDOFF: "bg-orange-50 text-orange-700 ring-orange-200",
  HUMAN: "bg-accent-500/10 text-accent-600 ring-accent-400/40",
  CLOSED: "bg-slate-100 text-slate-600 ring-slate-200",
  OPTED_OUT: "bg-rose-50 text-rose-700 ring-rose-200",
};

function Pill({ children, tone }: { children: React.ReactNode; tone?: string }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${tone ?? "bg-slate-100 text-slate-600 ring-slate-200"}`}>
      {children}
    </span>
  );
}

/** One-line explanation at the top of each view: what it is for and which requirement it covers. */
function PageIntro({ title, children, covers }: { title: string; children: React.ReactNode; covers: string }) {
  return (
    <div className="flex flex-wrap items-start gap-x-4 gap-y-2 animate-fade-up">
      <div className="min-w-0 flex-1">
        <h1 className="text-xl font-bold text-ink-900">{title}</h1>
        <p className="mt-0.5 max-w-3xl text-sm text-slate-500">{children}</p>
      </div>
      <span className="rounded-full bg-brand-50 px-3 py-1 text-[11px] font-medium text-brand-700 ring-1 ring-brand-100">
        Covers: {covers}
      </span>
    </div>
  );
}

function EnvBadge({ env }: { env: Me["environment"] }) {
  if (!env) return null;
  const live = env.tms === "http";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold ring-1 ${
        live ? "bg-emerald-400/10 text-emerald-300 ring-emerald-400/30" : "bg-amber-400/10 text-amber-300 ring-amber-400/30"}`}
      data-testid="env"
      title={`TMS: ${env.tms} · model: ${env.model} · voice: ${env.voice ? "on" : "off"}`}
    >
      {live ? "LIVE sandbox TMS" : "FAKE TMS (synthetic)"}
      <span className="font-normal opacity-80">· AI: {env.model === "gemini" ? "rules + Gemini" : "rules only"}</span>
    </span>
  );
}

function Loading({ label }: { label: string }) {
  return (
    <p className="flex items-center gap-2 p-6 text-sm text-slate-500">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-brand-200 border-t-brand-600" aria-hidden />
      {label}
    </p>
  );
}

/* ---------- auth ---------- */

export default function Console() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  useEffect(() => {
    api.me().then(setMe).catch(() => setMe(null));
  }, []);
  if (me === undefined) return <Loading label="Loading…" />;
  if (me === null) return <Login onDone={setMe} />;
  return <Shell me={me} onLogout={() => api.logout().finally(() => setMe(null))} />;
}

export function Login({ onDone }: { onDone: (m: Me) => void }) {
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="grid min-h-dvh lg:grid-cols-[1.1fr_1fr]">
      <section className="relative hidden overflow-hidden bg-linear-to-br from-ink-900 via-brand-950 to-brand-800 p-12 text-white lg:flex lg:flex-col">
        <div className="pointer-events-none absolute -left-24 top-1/3 h-80 w-80 rounded-full bg-brand-500/30 blur-3xl" aria-hidden />
        <div className="pointer-events-none absolute -bottom-24 right-0 h-72 w-72 rounded-full bg-accent-500/25 blur-3xl" aria-hidden />
        <Logo light />
        <div className="relative mt-auto max-w-md animate-fade-up">
          <p className="text-xs font-semibold uppercase tracking-[0.2em] text-accent-400">Failed delivery recovery</p>
          <h2 className="mt-3 text-4xl font-bold leading-tight">
            Turn every missed delivery into a <span className="bg-linear-to-r from-brand-300 to-accent-400 bg-clip-text text-transparent">second chance</span>.
          </h2>
          <p className="mt-4 text-sm leading-relaxed text-brand-100/80">
            Customers reschedule, fix addresses or switch to prepaid in English, Hinglish, Hindi and Tamil. Your team steps in
            only when it matters.
          </p>
          <ul className="mt-8 grid grid-cols-3 gap-3 text-xs">
            {["Live queue", "Human takeover", "Audit trail"].map((t) => (
              <li key={t} className="rounded-xl bg-white/5 px-3 py-2 ring-1 ring-white/10 backdrop-blur">{t}</li>
            ))}
          </ul>
          <RiderLoop />
        </div>
      </section>
      <main className="flex items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-sm animate-pop">
          <div className="mb-8 lg:hidden"><Logo /></div>
          <h1 className="text-2xl font-bold text-ink-900">RecoverAI desk</h1>
          <p className="mt-1 text-sm text-slate-500">Sign in to the operations console.</p>
          <form
            className="card mt-6 space-y-4 p-6"
            onSubmit={(e) => {
              e.preventDefault();
              setError(null);
              setBusy(true);
              api.login(username, password).then(onDone).catch((err: ApiError) => setError(err.message)).finally(() => setBusy(false));
            }}
          >
            <label className="block text-sm font-medium text-slate-700">
              Username
              <input className="field mt-1.5" autoComplete="username" value={username} onChange={(e) => setU(e.target.value)} />
            </label>
            <label className="block text-sm font-medium text-slate-700">
              Password
              <input type="password" autoComplete="current-password" className="field mt-1.5" value={password} onChange={(e) => setP(e.target.value)} />
            </label>
            {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700" role="alert">{error}</p>}
            <button className="btn-primary w-full py-2.5" type="submit" disabled={busy}>
              Sign in
            </button>
          </form>
          <div className="mt-4 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4" data-testid="demo-login-card">
            <p className="text-sm font-semibold text-emerald-900">Reviewing this project? Use the demo login</p>
            <p className="mt-1 text-xs text-emerald-800">
              Username <code className="font-mono font-semibold">{DEMO_LOGIN.username}</code> · Password{" "}
              <code className="font-mono font-semibold">{DEMO_LOGIN.password}</code>
            </p>
            <p className="mt-1 text-[11px] text-emerald-700">Read-only: you can see everything; takeover, replies and settings are disabled.</p>
            <button type="button" className="btn-ghost mt-3 w-full border-emerald-300 text-emerald-800"
              onClick={() => { setU(DEMO_LOGIN.username); setP(DEMO_LOGIN.password); }}>
              Fill in the demo login
            </button>
          </div>
          <a href="/about" className="mt-4 flex items-center justify-between rounded-2xl border border-brand-100 bg-brand-50/60 px-4 py-3 text-sm transition hover:border-brand-300 hover:bg-brand-50">
            <span>
              <span className="block font-semibold text-brand-800">Reviewing this project? Start here</span>
              <span className="block text-xs text-slate-500">3-minute review route, evaluator hook commands and where to find each requirement. No sign-in needed.</span>
            </span>
            <span className="text-brand-600" aria-hidden>→</span>
          </a>
        </div>
      </main>
    </div>
  );
}

/** Live updates over SSE. On reconnect the browser resends Last-Event-ID; we also reload authoritative state. */
function useLive(onChange: () => void): "live" | "reconnecting" | "connecting" {
  const [status, setStatus] = useState<"live" | "reconnecting" | "connecting">("connecting");
  const cb = useRef(onChange);
  cb.current = onChange;
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const es = new EventSource("/api/ops/stream", { withCredentials: true });
    let timer: ReturnType<typeof setTimeout> | undefined;
    const bump = () => {
      clearTimeout(timer);
      timer = setTimeout(() => cb.current(), 250);
    };
    es.addEventListener("timeline", bump);
    es.onopen = () => {
      setStatus("live");
      bump(); // recover anything missed while disconnected
    };
    es.onerror = () => setStatus("reconnecting");
    return () => {
      clearTimeout(timer);
      es.close();
    };
  }, []);
  return status;
}

const NAV = [
  { v: "overview", label: "Overview" },
  { v: "impact", label: "Impact & trust" },
  { v: "queue", label: "Shipment queue" },
  { v: "policy", label: "Analytics & policy" },
] as const;

function Shell({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const [route, setRoute] = useState<Route>(readRoute);
  const [tick, setTick] = useState(0);
  const live = useLive(() => setTick((t) => t + 1));
  useEffect(() => {
    const pop = () => setRoute(readRoute());
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, []);
  const go = useCallback((r: Route) => {
    writeRoute(r);
    setRoute(r);
  }, []);

  return (
    <div className="min-h-dvh bg-slate-50">
      <header className="sticky top-0 z-20 bg-linear-to-r from-ink-900 via-brand-950 to-ink-900 text-white shadow-lg shadow-ink-900/20">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <Logo light />
          <nav className="flex max-w-full gap-1 overflow-x-auto rounded-xl bg-white/5 p-1 text-sm ring-1 ring-white/10 [scrollbar-width:none]">
            {NAV.map(({ v, label }) => {
              const active = route.view === v && !route.c;
              return (
                <button
                  key={v}
                  onClick={() => go({ view: v, filters: {} })}
                  className={`shrink-0 whitespace-nowrap rounded-lg px-3 py-1.5 font-medium transition ${
                    active ? "bg-white text-brand-800 shadow" : "text-brand-100/80 hover:bg-white/10 hover:text-white"}`}
                >
                  {label}
                </button>
              );
            })}
          </nav>
          <span className="ml-auto" />
          <EnvBadge env={me.environment} />
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ${
              live === "live" ? "bg-emerald-400/10 text-emerald-300 ring-emerald-400/30" : "bg-amber-400/10 text-amber-300 ring-amber-400/30"}`}
            data-testid="live"
          >
            <span className={`h-1.5 w-1.5 rounded-full ${live === "live" ? "animate-pulse bg-emerald-400" : "bg-amber-400"}`} aria-hidden />
            {live === "live" ? "Live" : live === "reconnecting" ? "Reconnecting…" : "Connecting…"}
          </span>
          <span className="flex items-center gap-2 text-sm">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-accent-500 text-xs font-bold" aria-hidden>
              {me.display_name.slice(0, 1).toUpperCase()}
            </span>
            <span className="hidden sm:block">
              <span className="block leading-tight">{me.display_name}</span>
              <span className="block text-[10px] uppercase tracking-wide text-brand-200/70">{me.role}</span>
            </span>
          </span>
          <button className="text-xs font-medium text-brand-100/80 underline-offset-4 hover:text-white hover:underline" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </header>
      {me.role === "viewer" && (
        <p className="bg-amber-50 px-4 py-2 text-center text-xs font-medium text-amber-800" data-testid="read-only">
          Read-only demo account: you can see everything, but takeover, replies and settings are disabled.
        </p>
      )}
      <div className="mx-auto max-w-[1600px]">
        {route.c ? (
          <ConversationView id={route.c} me={me} tick={tick} filters={route.filters} go={go} />
        ) : route.view === "overview" ? (
          <OverviewView tick={tick} go={go} />
        ) : route.view === "impact" ? (
          <ImpactView tick={tick} />
        ) : route.view === "queue" ? (
          <QueueView tick={tick} filters={route.filters} go={go} />
        ) : (
          <PolicyView me={me} tick={tick} />
        )}
      </div>
    </div>
  );
}

/* ---------- overview ---------- */

const CARD_GROUPS = [
  { title: "Reach", hint: "Did we contact customers fast enough?",
    keys: ["contacted", "replied", "outreach_within_30", "nearing", "breached"] },
  { title: "Outcomes", hint: "What changed in the TMS, verified",
    keys: ["resolved", "recovery", "verified_rescues", "rto", "median_resolution_minutes"] },
  { title: "Risk and cost", hint: "What needs attention, and what it costs",
    keys: ["unknown", "unresolved_age_minutes", "cost_per_recovery", "cost_per_rescue"] },
];

const CARD_ACCENT: Record<string, string> = {
  resolved: "from-emerald-500 to-emerald-400",
  recovery: "from-emerald-500 to-teal-400",
  verified_rescues: "from-emerald-500 to-teal-400",
  nearing: "from-amber-500 to-amber-300",
  breached: "from-rose-500 to-rose-400",
  unknown: "from-amber-500 to-orange-400",
  rto: "from-slate-500 to-slate-400",
  cost_per_recovery: "from-accent-500 to-accent-400",
  cost_per_rescue: "from-accent-500 to-accent-400",
};

export function OverviewView({ tick, go }: { tick: number; go: (r: Route) => void }) {
  const [data, setData] = useState<Overview | null>(null);
  useEffect(() => {
    api.overview().then(setData).catch(() => undefined);
  }, [tick]);
  if (!data) return <Loading label="Loading metrics…" />;
  const renderCard = (key: string, idx: number) => {
          const card = data.cards[key];
          if (!card) return null;
          const kpi = card.kpi ?? (["median_resolution_minutes", "unresolved_age_minutes", "cost_per_recovery",
            "verified_rescues", "outreach_within_30", "cost_per_rescue"].includes(key) ? undefined : key);
          const value = card.value === null || card.value === undefined ? "N/A" : key.endsWith("minutes") ? `${card.value} min`
            : key.startsWith("cost") ? `₹${card.value}` : String(card.value);
          return (
            <button
              key={key}
              disabled={!kpi}
              onClick={() => kpi && go({ view: "queue", filters: { kpi } })}
              style={{ animationDelay: `${idx * 25}ms` }}
              className="card group relative animate-fade-up overflow-hidden p-4 text-left transition enabled:hover:-translate-y-0.5 enabled:hover:border-brand-300 enabled:hover:shadow-lg enabled:hover:shadow-brand-600/10 disabled:cursor-default"
              data-testid={`card-${key}`}
            >
              <span className={`absolute inset-x-0 top-0 h-1 bg-linear-to-r ${CARD_ACCENT[key] ?? "from-brand-600 to-brand-400"}`} aria-hidden />
              <p className="text-xs font-medium text-slate-500">{card.label}</p>
              <p className="mt-1.5 text-2xl font-bold text-ink-900">
                {value}
                <span className="text-sm font-medium text-slate-500">{pct(card.rate)}</span>
              </p>
              {card.p90 != null && <p className="text-xs text-slate-500">p90 {card.p90} min</p>}
              {card.note && <p className="mt-1 text-xs text-amber-700">{card.note}</p>}
              {card.denominator && <p className="text-xs text-slate-400">of {card.denominator}</p>}
              {kpi && (
                <span className="absolute bottom-3 right-3 text-xs text-brand-500 opacity-0 transition group-hover:opacity-100" aria-hidden>
                  View →
                </span>
              )}
            </button>
          );
  };
  return (
    <main className="space-y-6 p-4 sm:p-6">
      <PageIntro title="Overview" covers="Ops · drill-down metrics">
        Today's recovery numbers. Every card with "View →" opens the exact shipments behind it, and each rate shows its
        denominator.
      </PageIntro>
      <section className="relative animate-fade-up overflow-hidden rounded-2xl bg-linear-to-r from-brand-700 via-brand-600 to-brand-500 p-6 text-white shadow-lg shadow-brand-600/20">
        <div className="pointer-events-none absolute -right-10 -top-16 h-56 w-56 rounded-full bg-accent-500/30 blur-3xl" aria-hidden />
        <p className="relative text-xs font-semibold uppercase tracking-[0.18em] text-brand-100">Recovery overview</p>
        <p className="relative mt-1 text-3xl font-bold">
          {data.cards.eligible.value} <span className="text-base font-medium text-brand-100">eligible NDRs</span>
        </p>
        <p className="relative mt-2 text-xs text-brand-100/90">
          Eligible NDRs: {data.cards.eligible.value} · suppressed {data.suppressed} · missing attempt time{" "}
          {data.missing_attempt_time}. Targets are client goals, not measured results.
        </p>
      </section>
      {CARD_GROUPS.map((g, gi) => (
        <section key={g.title} aria-label={g.title}>
          <div className="mb-2 flex items-baseline gap-2">
            <h2 className="text-sm font-semibold text-ink-900">{g.title}</h2>
            <p className="text-xs text-slate-400">{g.hint}</p>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
            {g.keys.map((key, idx) => renderCard(key, gi * 5 + idx))}
          </div>
        </section>
      ))}
      <div className="grid gap-4 xl:grid-cols-3">
        {(["language", "brand", "reason"] as const).map((k) => (
          <Breakdown key={k} title={`By ${k}`} rows={data.breakdown[k] ?? []} onPick={(v) => go({ view: "queue", filters: { [k]: v } })} />
        ))}
      </div>
    </main>
  );
}

function Breakdown({ title, rows, onPick }: { title: string; rows: Overview["breakdown"][string]; onPick: (v: string) => void }) {
  return (
    <section className="card animate-fade-up overflow-x-auto p-4">
      <h2 className="mb-3 text-sm font-semibold capitalize text-ink-900">{title}</h2>
      <table className="w-full text-left text-sm">
        <thead className="text-[11px] uppercase tracking-wide text-slate-400">
          <tr>
            {["", "Eligible", "Contacted", "Replied", "Resolved", "Recovery", "RTO", "Cost"].map((h) => (
              <th key={h} className="pb-2 pr-2 font-medium">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className="border-t border-slate-100 transition hover:bg-brand-50/50">
              <td className="py-1.5 pr-2">
                <button className="font-medium text-brand-700 hover:underline" onClick={() => onPick(r.key === "unknown" ? "unknown" : r.key)}>
                  {r.key}
                </button>
              </td>
              <td>{r.eligible}</td><td>{r.contacted}</td><td>{r.replied}</td><td>{r.resolved}</td><td>{r.recovery}</td>
              <td>{r.rto}</td><td className="text-slate-400">N/A</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/* ---------- queue ---------- */

const FILTERS: { key: string; label: string; options?: string[] }[] = [
  { key: "awb", label: "AWB" },
  { key: "brand", label: "Brand" },
  { key: "reason", label: "Reason", options: ["CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"] },
  { key: "language", label: "Language", options: ["en", "hinglish", "hi", "ta", "unknown"] },
  { key: "state", label: "Status", options: ["COLLECTING", "AWAITING_CONFIRMATION", "APPLYING", "VERIFIED", "REVIEW", "HANDOFF", "HUMAN", "CLOSED", "OPTED_OUT"] },
  { key: "owner", label: "Owner", options: ["bot", "human"] },
  { key: "min_age_hours", label: "Min age (h)" },
  { key: "max_age_hours", label: "Max age (h)" },
];

export function QueueView({ tick, filters, go, compact = false, selected }: {
  tick: number; filters: Record<string, string>; go: (r: Route) => void; compact?: boolean; selected?: string;
}) {
  const [data, setData] = useState<{ total: number; items: QueueItem[] } | null>(null);
  const [draft, setDraft] = useState(filters);
  const key = useMemo(() => JSON.stringify(filters), [filters]);
  useEffect(() => setDraft(filters), [key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    api.queue(filters).then(setData).catch(() => undefined);
  }, [key, tick]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <main className={compact ? "" : "space-y-4 p-4 sm:p-6"}>
      {!compact && (
        <PageIntro title="Shipment queue" covers="Ops · queue, filters, next action">
          Every failed delivery, sorted by what needs doing first: unknown TMS writes, then cases close to the 30-minute
          outreach target. Click a row to open the conversation.
        </PageIntro>
      )}
      {!compact && (
        <form
          className="card flex flex-wrap items-end gap-3 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            go({ view: "queue", filters: Object.fromEntries(Object.entries(draft).filter(([, v]) => v)) });
          }}
        >
          {filters.kpi && (
            <span className="self-center rounded-full bg-brand-50 px-3 py-1 text-xs font-medium text-brand-700 ring-1 ring-brand-200">KPI: {filters.kpi}</span>
          )}
          {FILTERS.map((f) => (
            <label key={f.key} className="text-xs font-medium text-slate-500">
              {f.label}
              {f.options ? (
                <select className="field mt-1 block py-1.5" value={draft[f.key] ?? ""}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}>
                  <option value="">Any</option>
                  {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              ) : (
                <input className="field mt-1 block w-28 py-1.5" value={draft[f.key] ?? ""}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} />
              )}
            </label>
          ))}
          <button className="btn-primary" type="submit">Filter</button>
        </form>
      )}
      {!data ? (
        <Loading label="Loading queue…" />
      ) : (
        <>
          <p className="mb-2 text-xs font-medium text-slate-500" data-testid="queue-total">{data.total} cases</p>
          <ul className="card divide-y divide-slate-100 overflow-hidden">
            {!compact && data.items.length > 0 && (
              <li className="hidden grid-cols-6 gap-2 border-l-4 border-transparent bg-slate-50 px-3 py-2 text-[11px] font-medium uppercase tracking-wide text-slate-400 md:grid" aria-hidden>
                <span>Brand · AWB</span><span>Next action</span><span>Failure reason</span><span>Language · status</span>
                <span>Owner</span><span>Due</span>
              </li>
            )}
            {data.items.length === 0 && <li className="p-6 text-center text-sm text-slate-400">No cases match these filters.</li>}
            {data.items.map((i) => {
              const active = selected === i.conversation_id;
              return (
                <li key={i.conversation_id}>
                  <button
                    onClick={() => go({ view: "queue", filters, c: i.conversation_id })}
                    className={`grid w-full grid-cols-2 items-center gap-2 border-l-4 px-3 py-2.5 text-left text-sm transition hover:bg-brand-50/60 ${
                      compact ? "" : "md:grid-cols-6"} ${active ? "border-brand-600 bg-brand-50" : "border-transparent"}`}
                  >
                    <span className="font-semibold text-ink-900">{i.brand} <span className="font-mono text-xs text-slate-500">{i.awb}</span></span>
                    <span className={i.priority === 0 ? "font-semibold text-rose-600" : "text-slate-700"}>{i.next_action}</span>
                    {!compact && <span className="truncate text-xs text-slate-500">{i.reason}</span>}
                    {!compact && (
                      <span className="flex flex-wrap items-center gap-1">
                        <Pill>{i.language ?? "unknown"}</Pill>
                        <Pill tone={STATE_STYLE[i.state]}>{i.state}</Pill>
                      </span>
                    )}
                    {!compact && (
                      <span className={`text-xs ${i.owner === "bot" ? "text-slate-500" : "font-medium text-accent-600"}`}>
                        {i.owner === "bot" ? "Bot" : i.owner.split(":")[1]}
                      </span>
                    )}
                    {!compact && <span className="text-xs text-slate-500">due {fmtTime(i.due_at)}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </main>
  );
}

/* ---------- conversation ---------- */

export function ConversationView({ id, me, tick, filters, go }: {
  id: string; me: Me; tick: number; filters: Record<string, string>; go: (r: Route) => void;
}) {
  const [c, setC] = useState<Conversation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [tab, setTab] = useState<"thread" | "evidence" | "timeline">("thread");
  const load = useCallback(() => api.conversation(id).then(setC).catch((e: ApiError) => setError(e.message)), [id]);
  useEffect(() => {
    void load();
  }, [load, tick]);
  const mine = c?.owner === `operator:${me.username}`;
  const viewer = me.role === "viewer";
  const act = (p: Promise<unknown>) => p.then(load).catch((e: ApiError) => setError(
    e.code === "already_owned" ? `Already owned by ${String(e.extra.owner ?? "someone").split(":")[1]}` : e.message));

  if (!c) return error ? <p className="p-6 text-sm text-slate-500">{error}</p> : <Loading label="Loading conversation…" />;
  const ownerLabel = c.owner === "bot" ? "Bot" : c.owner.split(":")[1];
  return (
    <div className="grid gap-4 p-3 sm:p-4 md:grid-cols-[18rem_1fr_22rem]">
      <aside className="hidden md:block">
        <button className="mb-2 text-sm font-medium text-brand-700 hover:underline" onClick={() => go({ view: "queue", filters })}>← Queue</button>
        <QueueView tick={tick} filters={filters} go={go} compact selected={id} />
      </aside>
      <div className="flex gap-1 md:hidden" role="tablist">
        <button className="mr-2 text-sm font-medium text-brand-700" onClick={() => go({ view: "queue", filters })}>← Queue</button>
        {(["thread", "evidence", "timeline"] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`rounded-lg px-3 py-1 text-sm capitalize ${tab === t ? "bg-brand-600 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200"}`}>{t}</button>
        ))}
      </div>
      <section className={`${tab === "thread" ? "" : "hidden"} card flex animate-fade-up flex-col overflow-hidden md:flex`}>
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 bg-linear-to-r from-brand-50 to-white px-4 py-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-linear-to-br from-brand-600 to-brand-400 text-sm font-bold text-white" aria-hidden>
            {String(c.shipment.brand).slice(0, 1)}
          </div>
          <div>
            <h2 className="font-semibold text-ink-900">{String(c.shipment.brand)} {String(c.shipment.awb)}</h2>
            <span className="flex flex-wrap gap-1">
              <Pill tone={STATE_STYLE[c.state]}>{c.state}</Pill>
              <Pill>{c.language ?? "language unknown"}</Pill>
              {c.opted_out && <Pill tone={STATE_STYLE.OPTED_OUT}>STOP</Pill>}
            </span>
          </div>
          <span className="ml-auto rounded-full bg-white px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200" data-testid="owner">Owner: {ownerLabel}</span>
          {c.owner === "bot" && !viewer && (
            <button className="rounded-xl bg-linear-to-r from-accent-500 to-accent-400 px-3 py-1.5 text-xs font-semibold text-white shadow-md shadow-accent-500/30 transition hover:brightness-110 active:scale-95" onClick={() => act(api.takeover(id))}>Take over</button>
          )}
          {mine && (
            <button className="btn-ghost py-1 text-xs" onClick={() => act(api.release(id))}>Release to bot</button>
          )}
        </div>
        {error && <p className="bg-red-50 px-4 py-1.5 text-xs text-red-700" role="alert">{error}</p>}
        <p className="flex flex-wrap gap-3 border-b border-slate-100 px-4 py-1.5 text-[11px] text-slate-400" aria-hidden>
          <span><span className="mr-1 inline-block h-2 w-2 rounded-full border border-slate-300 bg-white" />Customer</span>
          <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-brand-600" />Bot</span>
          <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-accent-500" />Operator</span>
          <span className="ml-auto">{c.owner === "bot" ? "Take over to pause the bot and reply yourself." : "The bot is paused while a person owns this chat."}</span>
        </p>
        <div className="max-h-[60vh] flex-1 space-y-2.5 overflow-y-auto bg-slate-50/60 p-4">
          {c.messages.map((m, i) => (
            <div key={i} className={`flex animate-fade-up ${m.direction === "in" ? "justify-start" : "justify-end"}`}>
              <p className={`max-w-[80%] px-3.5 py-2 text-sm shadow-sm ${m.direction === "in"
                ? "rounded-2xl rounded-bl-md border border-slate-200 bg-white"
                : m.sender === "bot" ? "rounded-2xl rounded-br-md bg-brand-600 text-white" : "rounded-2xl rounded-br-md bg-accent-500 text-white"}`}>
                <span className={`mb-0.5 block text-[10px] uppercase tracking-wide ${m.direction === "in" ? "text-slate-400" : "text-white/70"}`}>{m.sender} · {m.kind}</span>
                {m.text}
              </p>
            </div>
          ))}
        </div>
        <form className="flex gap-2 border-t border-slate-100 bg-white p-3" onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) act(api.reply(id, text.trim()).then(() => setText("")));
        }}>
          <input aria-label="Reply" className="field flex-1" value={text} onChange={(e) => setText(e.target.value)}
            disabled={viewer || !mine || c.opted_out} placeholder={viewer ? "Read-only demo account: replies are disabled" : c.opted_out ? "Customer opted out: no messages" : mine ? "Reply as yourself" : "Take over to reply"} />
          <button className="btn-primary" disabled={viewer || !mine || c.opted_out}>Send</button>
        </form>
      </section>
      <aside className={`${tab === "thread" ? "hidden" : ""} space-y-4 md:block`}>
        <div className={`${tab === "timeline" ? "hidden md:block" : ""} card animate-fade-up p-4 text-sm`}>
          <h3 className="mb-2 font-semibold text-ink-900">Shipment</h3>
          <dl className="grid grid-cols-2 gap-x-2 gap-y-1 text-xs">
            {Object.entries(c.shipment).map(([k, v]) => (
              <Fragment key={k}><dt className="text-slate-500">{k}</dt><dd className="break-words font-medium text-slate-800">{v === null ? "—" : String(v)}</dd></Fragment>
            ))}
          </dl>
          <h3 className="mb-2 mt-4 font-semibold text-ink-900">Why was this changed?</h3>
          {c.changes.length === 0 && <p className="text-xs text-slate-500">No shipment change yet.</p>}
          {c.changes.map((ch) => (
            <div key={ch.operation_ref} className="mb-2 space-y-0.5 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs" data-testid="change">
              <p className="font-semibold text-ink-900">{ch.action} · {ch.status} · ref {ch.operation_ref}</p>
              {ch.operator_action && <p className="font-semibold text-rose-600">{ch.operator_action} (no fresh write offered)</p>}
              <p>Approved: {JSON.stringify(ch.approved_fields)} (proposal v{ch.proposal_version})</p>
              <p>Confirmed {fmtTime(ch.confirmed_at)} by {ch.confirmed_by ?? "—"}</p>
              <p>Checks: {ch.rule_checks.join("; ")}</p>
              <p>Attempts {ch.attempts} · reconcile checks {ch.reconcile_checks}{ch.review_reason ? ` · ${ch.review_reason}` : ""}</p>
              <p className="break-all text-slate-500">Remote evidence: {JSON.stringify(ch.remote_evidence)}</p>
            </div>
          ))}
          <h3 className="mb-2 mt-4 font-semibold text-ink-900">Proposals</h3>
          {c.proposals.map((p) => (
            <p key={p.version} className="text-xs">v{p.version} {p.action} {JSON.stringify(p.fields)} · {p.status}</p>
          ))}
        </div>
        <div className={`${tab === "evidence" ? "hidden md:block" : ""} card animate-fade-up p-4`}>
          <h3 className="mb-2 text-sm font-semibold text-ink-900">Timeline</h3>
          <ol className="max-h-80 space-y-2 overflow-y-auto border-l-2 border-brand-100 pl-3 text-xs" data-testid="timeline">
            {c.timeline.map((e) => (
              <li key={e.id} className="relative">
                <span className="absolute -left-[17px] top-1 h-2 w-2 rounded-full bg-brand-500 ring-2 ring-white" aria-hidden />
                <span className="text-slate-400">#{e.id} {fmtTime(e.at)}</span> <b className="text-ink-900">{e.actor}</b> {e.event_type}
              </li>
            ))}
          </ol>
        </div>
      </aside>
    </div>
  );
}

/* ---------- policy ---------- */

const ACTIONS = ["reattempt", "address", "prepaid", "rto"];
const LANGS = ["en", "hinglish", "hi", "ta"];

export function PolicyView({ me, tick }: { me: Me; tick: number }) {
  const [rows, setRows] = useState<Policy[] | null>(null);
  useEffect(() => {
    api.policies().then((r) => setRows(r.policies)).catch(() => undefined);
  }, [tick]);
  if (!rows) return <Loading label="Loading policies…" />;
  return (
    <main className="space-y-4 p-4 sm:p-6">
      <PageIntro title="Analytics & policy" covers="Ops · brand policy · tone (bonus)">
        Per-brand settings: which actions the bot may offer, which languages it uses and its tone. Comparisons by
        language, brand and reason are on the Overview.
      </PageIntro>
      <p className="rounded-xl bg-brand-50 px-4 py-3 text-xs text-brand-900 ring-1 ring-brand-100">
        Brand settings can restrict actions and languages. They can never weaken STOP, consent, the date window or PIN checks.
        {me.role !== "admin" && " Only an admin can save changes."}
      </p>
      <div className="grid gap-4 lg:grid-cols-2">
        {rows.map((p) => <PolicyRow key={`${p.tenant_id}/${p.brand}`} p={p} canEdit={me.role === "admin"} />)}
      </div>
    </main>
  );
}

function Toggle({ on, disabled, onChange, children }: { on: boolean; disabled: boolean; onChange: () => void; children: React.ReactNode }) {
  return (
    <label className={`mr-2 mt-1 inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ring-1 transition ${
      on ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-slate-600 ring-slate-200 hover:ring-brand-300"} ${disabled ? "cursor-default opacity-80" : ""}`}>
      <input type="checkbox" className="sr-only" disabled={disabled} checked={on} onChange={onChange} />
      {children}
    </label>
  );
}

function PolicyRow({ p, canEdit }: { p: Policy; canEdit: boolean }) {
  const [actions, setActions] = useState(p.allowed_actions);
  const [langs, setLangs] = useState(p.enabled_languages);
  const [tone, setTone] = useState(p.tone ?? "friendly");
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  return (
    <section className="card animate-fade-up p-5 text-sm">
      <h2 className="flex items-center gap-2 font-semibold text-ink-900">
        <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-600 to-accent-500 text-xs font-bold text-white" aria-hidden>
          {p.brand.slice(0, 1)}
        </span>
        {p.brand} <span className="text-xs font-normal text-slate-400">{p.tenant} · v{p.version}</span>
      </h2>
      <div className="mt-3 space-y-3">
        <fieldset><legend className="text-xs font-medium text-slate-500">Allowed actions</legend>
          {ACTIONS.map((a) => (
            <Toggle key={a} on={actions.includes(a)} disabled={!canEdit} onChange={() => setActions(toggle(actions, a))}>{a}</Toggle>
          ))}
        </fieldset>
        <fieldset><legend className="text-xs font-medium text-slate-500">Languages</legend>
          {LANGS.map((l) => (
            <Toggle key={l} on={langs.includes(l)} disabled={!canEdit} onChange={() => setLangs(toggle(langs, l))}>{l}</Toggle>
          ))}
        </fieldset>
        <label className="block text-xs font-medium text-slate-500">Tone
          <select aria-label={`Tone for ${p.brand}`} className="field ml-2 inline-block w-auto py-1" disabled={!canEdit}
            value={tone} onChange={(e) => setTone(e.target.value)}>
            {(p.tones ?? ["friendly", "formal"]).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
      </div>
      <p className="mt-3 text-xs text-slate-500">Tone changes greetings, reminders and polite closes only. Always on: {p.locked.join(" · ")}</p>
      <div className="mt-3 flex items-center gap-3">
        {canEdit && (
          <button className="btn-primary px-4 py-1.5 text-xs" onClick={() =>
            api.savePolicy(p, actions, langs, p.support_contact, tone).then((r) => setMsg(`Saved v${r.version}`)).catch((e: ApiError) => setMsg(e.message))}>
            Save
          </button>
        )}
        {msg && <span className={`text-xs font-medium ${msg.startsWith("Saved") ? "text-emerald-700" : "text-rose-600"}`}>{msg}</span>}
      </div>
    </section>
  );
}
