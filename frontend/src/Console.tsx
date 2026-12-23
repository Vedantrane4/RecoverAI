import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type Conversation, type Me, type Overview, type Policy, type QueueItem } from "./opsApi";

type Route = { view: "overview" | "queue" | "policy"; filters: Record<string, string>; c?: string };

function readRoute(): Route {
  const q = new URLSearchParams(window.location.search);
  const view = (q.get("view") as Route["view"]) || "overview";
  const c = q.get("c") || undefined;
  const filters: Record<string, string> = {};
  q.forEach((v, k) => {
    if (!["view", "c"].includes(k) && v) filters[k] = v;
  });
  return { view: ["overview", "queue", "policy"].includes(view) ? view : "overview", filters, c };
}

function writeRoute(r: Route) {
  const q = new URLSearchParams({ view: r.view, ...r.filters });
  if (r.c) q.set("c", r.c);
  window.history.pushState(null, "", `${window.location.pathname}?${q}`);
}

const fmtTime = (s: string | null | undefined) => (s ? new Date(s).toLocaleString() : "—");
const pct = (r: number | null | undefined) => (r === null || r === undefined ? "" : ` · ${(r * 100).toFixed(1)}%`);

export default function Console() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  useEffect(() => {
    api.me().then(setMe).catch(() => setMe(null));
  }, []);
  if (me === undefined) return <p className="p-6 text-sm text-slate-500">Loading…</p>;
  if (me === null) return <Login onDone={setMe} />;
  return <Shell me={me} onLogout={() => api.logout().finally(() => setMe(null))} />;
}

export function Login({ onDone }: { onDone: (m: Me) => void }) {
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [error, setError] = useState<string | null>(null);
  return (
    <main className="mx-auto mt-24 max-w-sm rounded-lg border border-slate-200 bg-white p-6">
      <h1 className="text-xl font-semibold">RecoverAI desk</h1>
      <p className="mt-1 text-sm text-slate-500">Sign in to the operations console.</p>
      <form
        className="mt-4 space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          setError(null);
          api.login(username, password).then(onDone).catch((err: ApiError) => setError(err.message));
        }}
      >
        <label className="block text-sm">
          Username
          <input className="mt-1 w-full rounded border px-3 py-2" value={username} onChange={(e) => setU(e.target.value)} />
        </label>
        <label className="block text-sm">
          Password
          <input type="password" className="mt-1 w-full rounded border px-3 py-2" value={password} onChange={(e) => setP(e.target.value)} />
        </label>
        {error && <p className="text-sm text-red-700" role="alert">{error}</p>}
        <button className="w-full rounded bg-emerald-700 py-2 text-sm font-medium text-white" type="submit">
          Sign in
        </button>
      </form>
    </main>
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
      <header className="flex flex-wrap items-center gap-4 border-b bg-white px-4 py-3">
        <h1 className="font-semibold">RecoverAI desk</h1>
        <nav className="flex gap-1 text-sm">
          {(["overview", "queue", "policy"] as const).map((v) => (
            <button
              key={v}
              onClick={() => go({ view: v, filters: {} })}
              className={`rounded px-3 py-1 ${route.view === v && !route.c ? "bg-emerald-700 text-white" : "hover:bg-slate-100"}`}
            >
              {v === "overview" ? "Overview" : v === "queue" ? "Shipment queue" : "Analytics & policy"}
            </button>
          ))}
        </nav>
        <span className={`ml-auto text-xs ${live === "live" ? "text-emerald-700" : "text-amber-700"}`} data-testid="live">
          ● {live === "live" ? "Live" : live === "reconnecting" ? "Reconnecting…" : "Connecting…"}
        </span>
        <span className="text-sm text-slate-600">{me.display_name}</span>
        <button className="text-sm text-slate-500 underline" onClick={onLogout}>
          Sign out
        </button>
      </header>
      {route.c ? (
        <ConversationView id={route.c} me={me} tick={tick} filters={route.filters} go={go} />
      ) : route.view === "overview" ? (
        <OverviewView tick={tick} go={go} />
      ) : route.view === "queue" ? (
        <QueueView tick={tick} filters={route.filters} go={go} />
      ) : (
        <PolicyView me={me} tick={tick} />
      )}
    </div>
  );
}

const CARD_ORDER = ["contacted", "replied", "resolved", "recovery", "verified_rescues", "median_resolution_minutes",
  "nearing", "breached", "unknown", "rto", "outreach_within_30", "unresolved_age_minutes", "cost_per_recovery",
  "cost_per_rescue"];

export function OverviewView({ tick, go }: { tick: number; go: (r: Route) => void }) {
  const [data, setData] = useState<Overview | null>(null);
  useEffect(() => {
    api.overview().then(setData).catch(() => undefined);
  }, [tick]);
  if (!data) return <p className="p-6 text-sm text-slate-500">Loading metrics…</p>;
  return (
    <main className="space-y-6 p-4">
      <p className="text-xs text-slate-500">
        Eligible NDRs: {data.cards.eligible.value} · suppressed {data.suppressed} · missing attempt time{" "}
        {data.missing_attempt_time}. Targets are client goals, not measured results.
      </p>
      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {CARD_ORDER.map((key) => {
          const card = data.cards[key];
          const kpi = card.kpi ?? (["median_resolution_minutes", "unresolved_age_minutes", "cost_per_recovery",
            "verified_rescues", "outreach_within_30", "cost_per_rescue"].includes(key) ? undefined : key);
          const value = card.value === null || card.value === undefined ? "N/A" : key.endsWith("minutes") ? `${card.value} min`
            : key.startsWith("cost") ? `₹${card.value}` : String(card.value);
          return (
            <button
              key={key}
              disabled={!kpi}
              onClick={() => kpi && go({ view: "queue", filters: { kpi } })}
              className="rounded-lg border bg-white p-4 text-left enabled:hover:border-emerald-600 disabled:cursor-default"
              data-testid={`card-${key}`}
            >
              <p className="text-xs text-slate-500">{card.label}</p>
              <p className="mt-1 text-2xl font-semibold">
                {value}
                <span className="text-sm font-normal text-slate-500">{pct(card.rate)}</span>
              </p>
              {card.p90 != null && <p className="text-xs text-slate-500">p90 {card.p90} min</p>}
              {card.note && <p className="mt-1 text-xs text-amber-700">{card.note}</p>}
              {card.denominator && <p className="text-xs text-slate-400">of {card.denominator}</p>}
            </button>
          );
        })}
      </section>
      {(["language", "brand", "reason"] as const).map((k) => (
        <Breakdown key={k} title={`By ${k}`} rows={data.breakdown[k] ?? []} onPick={(v) => go({ view: "queue", filters: { [k]: v } })} />
      ))}
    </main>
  );
}

function Breakdown({ title, rows, onPick }: { title: string; rows: Overview["breakdown"][string]; onPick: (v: string) => void }) {
  return (
    <section className="rounded-lg border bg-white p-4">
      <h2 className="mb-2 text-sm font-medium">{title}</h2>
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            {["", "Eligible", "Contacted", "Replied", "Resolved", "Recovery", "RTO", "Cost"].map((h) => (
              <th key={h} className="py-1">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className="border-t">
              <td className="py-1">
                <button className="text-emerald-800 underline" onClick={() => onPick(r.key === "unknown" ? "unknown" : r.key)}>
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
    <main className={compact ? "" : "p-4"}>
      {!compact && (
        <form
          className="mb-3 flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            go({ view: "queue", filters: Object.fromEntries(Object.entries(draft).filter(([, v]) => v)) });
          }}
        >
          {filters.kpi && (
            <span className="rounded bg-emerald-50 px-2 py-1 text-xs text-emerald-800">KPI: {filters.kpi}</span>
          )}
          {FILTERS.map((f) => (
            <label key={f.key} className="text-xs text-slate-600">
              {f.label}
              {f.options ? (
                <select className="mt-1 block rounded border px-2 py-1 text-sm" value={draft[f.key] ?? ""}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}>
                  <option value="">Any</option>
                  {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              ) : (
                <input className="mt-1 block w-28 rounded border px-2 py-1 text-sm" value={draft[f.key] ?? ""}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} />
              )}
            </label>
          ))}
          <button className="rounded bg-emerald-700 px-3 py-1.5 text-sm text-white" type="submit">Filter</button>
        </form>
      )}
      {!data ? (
        <p className="text-sm text-slate-500">Loading queue…</p>
      ) : (
        <>
          <p className="mb-2 text-xs text-slate-500" data-testid="queue-total">{data.total} cases</p>
          <ul className="divide-y rounded-lg border bg-white">
            {data.items.map((i) => (
              <li key={i.conversation_id}>
                <button
                  onClick={() => go({ view: "queue", filters, c: i.conversation_id })}
                  className={`grid w-full grid-cols-2 gap-1 px-3 py-2 text-left text-sm hover:bg-slate-50 ${
                    compact ? "" : "md:grid-cols-6"} ${selected === i.conversation_id ? "bg-emerald-50" : ""}`}
                >
                  <span className="font-medium">{i.brand} {i.awb}</span>
                  <span className={i.priority === 0 ? "font-semibold text-red-700" : ""}>{i.next_action}</span>
                  {!compact && <span className="text-slate-500">{i.reason}</span>}
                  {!compact && <span className="text-slate-500">{i.language ?? "unknown"} · {i.state}</span>}
                  {!compact && <span className="text-slate-500">{i.owner === "bot" ? "Bot" : i.owner.split(":")[1]}</span>}
                  {!compact && <span className="text-slate-500">due {fmtTime(i.due_at)}</span>}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </main>
  );
}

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
  const act = (p: Promise<unknown>) => p.then(load).catch((e: ApiError) => setError(
    e.code === "already_owned" ? `Already owned by ${String(e.extra.owner ?? "someone").split(":")[1]}` : e.message));

  if (!c) return <p className="p-6 text-sm text-slate-500">{error ?? "Loading conversation…"}</p>;
  const ownerLabel = c.owner === "bot" ? "Bot" : c.owner.split(":")[1];
  return (
    <div className="grid gap-3 p-3 md:grid-cols-[18rem_1fr_22rem]">
      <aside className="hidden md:block">
        <button className="mb-2 text-sm text-emerald-800 underline" onClick={() => go({ view: "queue", filters })}>← Queue</button>
        <QueueView tick={tick} filters={filters} go={go} compact selected={id} />
      </aside>
      <div className="flex gap-1 md:hidden" role="tablist">
        <button className="mr-2 text-sm text-emerald-800 underline" onClick={() => go({ view: "queue", filters })}>← Queue</button>
        {(["thread", "evidence", "timeline"] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`rounded px-3 py-1 text-sm ${tab === t ? "bg-emerald-700 text-white" : "bg-white"}`}>{t}</button>
        ))}
      </div>
      <section className={`${tab === "thread" ? "" : "hidden"} rounded-lg border bg-white md:block`}>
        <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
          <h2 className="font-medium">{String(c.shipment.brand)} {String(c.shipment.awb)}</h2>
          <span className="text-xs text-slate-500">{c.state} · {c.language ?? "language unknown"}</span>
          <span className="ml-auto text-xs" data-testid="owner">Owner: {ownerLabel}</span>
          {c.owner === "bot" && (
            <button className="rounded bg-amber-600 px-3 py-1 text-xs text-white" onClick={() => act(api.takeover(id))}>Take over</button>
          )}
          {mine && (
            <button className="rounded border px-3 py-1 text-xs" onClick={() => act(api.release(id))}>Release to bot</button>
          )}
        </div>
        {error && <p className="px-3 py-1 text-xs text-red-700" role="alert">{error}</p>}
        <div className="max-h-[60vh] space-y-2 overflow-y-auto p-3">
          {c.messages.map((m, i) => (
            <div key={i} className={`flex ${m.direction === "in" ? "justify-start" : "justify-end"}`}>
              <p className={`max-w-[80%] rounded-lg px-3 py-2 text-sm ${m.direction === "in" ? "bg-slate-100" : m.sender === "bot" ? "bg-emerald-50" : "bg-amber-50"}`}>
                <span className="block text-[10px] uppercase text-slate-400">{m.sender} · {m.kind}</span>
                {m.text}
              </p>
            </div>
          ))}
        </div>
        <form className="flex gap-2 border-t p-3" onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) act(api.reply(id, text.trim()).then(() => setText("")));
        }}>
          <input aria-label="Reply" className="flex-1 rounded border px-3 py-2 text-sm" value={text} onChange={(e) => setText(e.target.value)}
            disabled={!mine || c.opted_out} placeholder={c.opted_out ? "Customer opted out: no messages" : mine ? "Reply as yourself" : "Take over to reply"} />
          <button className="rounded bg-emerald-700 px-3 py-2 text-sm text-white disabled:opacity-50" disabled={!mine || c.opted_out}>Send</button>
        </form>
      </section>
      <aside className={`${tab === "thread" ? "hidden" : ""} space-y-3 md:block`}>
        <div className={`${tab === "timeline" ? "hidden md:block" : ""} rounded-lg border bg-white p-3 text-sm`}>
          <h3 className="mb-1 font-medium">Shipment</h3>
          <dl className="grid grid-cols-2 gap-x-2 text-xs">
            {Object.entries(c.shipment).map(([k, v]) => (
              <Fragment key={k}><dt className="text-slate-500">{k}</dt><dd>{v === null ? "—" : String(v)}</dd></Fragment>
            ))}
          </dl>
          <h3 className="mb-1 mt-3 font-medium">Why was this changed?</h3>
          {c.changes.length === 0 && <p className="text-xs text-slate-500">No shipment change yet.</p>}
          {c.changes.map((ch) => (
            <div key={ch.operation_ref} className="mb-2 rounded border p-2 text-xs" data-testid="change">
              <p className="font-medium">{ch.action} · {ch.status} · ref {ch.operation_ref}</p>
              {ch.operator_action && <p className="font-semibold text-red-700">{ch.operator_action} (no fresh write offered)</p>}
              <p>Approved: {JSON.stringify(ch.approved_fields)} (proposal v{ch.proposal_version})</p>
              <p>Confirmed {fmtTime(ch.confirmed_at)} by {ch.confirmed_by ?? "—"}</p>
              <p>Checks: {ch.rule_checks.join("; ")}</p>
              <p>Attempts {ch.attempts} · reconcile checks {ch.reconcile_checks}{ch.review_reason ? ` · ${ch.review_reason}` : ""}</p>
              <p>Remote evidence: {JSON.stringify(ch.remote_evidence)}</p>
            </div>
          ))}
          <h3 className="mb-1 mt-3 font-medium">Proposals</h3>
          {c.proposals.map((p) => (
            <p key={p.version} className="text-xs">v{p.version} {p.action} {JSON.stringify(p.fields)} · {p.status}</p>
          ))}
        </div>
        <div className={`${tab === "evidence" ? "hidden md:block" : ""} rounded-lg border bg-white p-3`}>
          <h3 className="mb-1 text-sm font-medium">Timeline</h3>
          <ol className="max-h-80 space-y-1 overflow-y-auto text-xs" data-testid="timeline">
            {c.timeline.map((e) => (
              <li key={e.id}><span className="text-slate-400">#{e.id} {fmtTime(e.at)}</span> <b>{e.actor}</b> {e.event_type}</li>
            ))}
          </ol>
        </div>
      </aside>
    </div>
  );
}

const ACTIONS = ["reattempt", "address", "prepaid", "rto"];
const LANGS = ["en", "hinglish", "hi", "ta"];

export function PolicyView({ me, tick }: { me: Me; tick: number }) {
  const [rows, setRows] = useState<Policy[] | null>(null);
  useEffect(() => {
    api.policies().then((r) => setRows(r.policies)).catch(() => undefined);
  }, [tick]);
  if (!rows) return <p className="p-6 text-sm text-slate-500">Loading policies…</p>;
  return (
    <main className="space-y-3 p-4">
      <p className="text-xs text-slate-500">
        Brand settings can restrict actions and languages. They can never weaken STOP, consent, the date window or PIN checks.
        {me.role !== "admin" && " Only an admin can save changes."}
      </p>
      {rows.map((p) => <PolicyRow key={`${p.tenant_id}/${p.brand}`} p={p} canEdit={me.role === "admin"} />)}
    </main>
  );
}

function PolicyRow({ p, canEdit }: { p: Policy; canEdit: boolean }) {
  const [actions, setActions] = useState(p.allowed_actions);
  const [langs, setLangs] = useState(p.enabled_languages);
  const [tone, setTone] = useState(p.tone ?? "friendly");
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  return (
    <section className="rounded-lg border bg-white p-3 text-sm">
      <h2 className="font-medium">{p.brand} <span className="text-xs text-slate-400">{p.tenant} · v{p.version}</span></h2>
      <div className="mt-2 flex flex-wrap gap-4">
        <fieldset><legend className="text-xs text-slate-500">Allowed actions</legend>
          {ACTIONS.map((a) => (
            <label key={a} className="mr-3"><input type="checkbox" disabled={!canEdit} checked={actions.includes(a)} onChange={() => setActions(toggle(actions, a))} /> {a}</label>
          ))}
        </fieldset>
        <fieldset><legend className="text-xs text-slate-500">Languages</legend>
          {LANGS.map((l) => (
            <label key={l} className="mr-3"><input type="checkbox" disabled={!canEdit} checked={langs.includes(l)} onChange={() => setLangs(toggle(langs, l))} /> {l}</label>
          ))}
        </fieldset>
        <label className="text-xs text-slate-500">Tone
          <select aria-label={`Tone for ${p.brand}`} className="ml-2 rounded border px-2 py-1 text-sm" disabled={!canEdit}
            value={tone} onChange={(e) => setTone(e.target.value)}>
            {(p.tones ?? ["friendly", "formal"]).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
      </div>
      <p className="mt-1 text-xs text-slate-500">Tone changes greetings, reminders and polite closes only. Always on: {p.locked.join(" · ")}</p>
      {canEdit && (
        <button className="mt-2 rounded bg-emerald-700 px-3 py-1 text-xs text-white" onClick={() =>
          api.savePolicy(p, actions, langs, p.support_contact, tone).then((r) => setMsg(`Saved v${r.version}`)).catch((e: ApiError) => setMsg(e.message))}>
          Save
        </button>
      )}
      {msg && <span className="ml-2 text-xs">{msg}</span>}
    </section>
  );
}
