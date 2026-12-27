/**
 * Reviewer-facing pages.
 *  - AboutPage (public, /about): what RecoverAI does, a 3-minute review route, copy-paste commands for the two
 *    evaluator hooks against this deployment, results and limitations.
 *  - ReviewerChecklist (inside the console): each requirement with a button that opens the screen proving it.
 * Static text only (no customer data, no API calls). Every claim must be traceable to the repository:
 * PROGRESS.md, docs/evaluation.md, docs/challenges.md.
 */
import { useState } from "react";
import { Scooter } from "./Rider";

type Status = "done" | "partial" | "pending";
export type ConsoleView = "overview" | "impact" | "queue" | "policy";

const STATUS: Record<Status, { label: string; cls: string }> = {
  done: { label: "Done", cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  partial: { label: "Partly done", cls: "bg-amber-50 text-amber-800 ring-amber-200" },
  pending: { label: "Pending", cls: "bg-slate-100 text-slate-600 ring-slate-200" },
};

const STEPS = [
  { t: "Delivery fails", d: "The courier marks a failed attempt. The TMS records an NDR (non-delivery report)." },
  { t: "We pick it up fast", d: "Poll the TMS (webhooks are only hints), deduplicate by tenant and NDR ID, open a private chat within 30 minutes." },
  { t: "Customer replies", d: "In English, Hinglish, Hindi or Tamil. Rules understand most turns; a model may help on unclear ones, with personal data removed." },
  { t: "Read-back and yes", d: "The exact change is read back. Only an explicit yes counts: \"Are you sure?\" or \"Yes but wait\" changes nothing." },
  { t: "One safe TMS write", d: "Stored first with its own Idempotency-Key, sent once, then verified against the shipment timeline. Lost responses are reconciled, not retried blindly." },
  { t: "Desk stays in control", d: "Operators see every case live, take over atomically (the bot goes silent) and release only after the TMS is re-read." },
];

const OUTCOMES = [
  ["Reschedule", "A new date (today to +3 days, IST, no Sundays) and slot"],
  ["Address fix", "Line, landmark, city and PIN; PIN checked for serviceability with the TMS"],
  ["Prepaid switch", "Only if the brand allows it; the TMS sends the payment link, we never collect payment"],
  ["Return (RTO)", "Only on an explicit, confirmed request, never inferred"],
  ["STOP", "Immediate, final, recipient-wide, and synced to the TMS"],
  ["Human handoff", "Silence after the one reminder, unclear turns or unknown write outcomes"],
];

type Row = { area: string; points: string; status: Status; what: string; where: string; open?: ConsoleView;
  evidence: string };

const COVERAGE: Row[] = [
  { area: "Discovery", points: "10", status: "partial",
    what: "Users, today's process, success metrics, scope, non-scope and risks. Being rewritten with our own measured numbers",
    where: "docs/discovery.md", evidence: "docs/discovery.md, docs/walkthrough.md" },
  { area: "Integration", points: "15", status: "done",
    what: "Typed TMS client: retries with backoff, a shared 30/min budget per key, pagination, key isolation per tenant",
    where: "Overview (live NDR counts)", open: "overview", evidence: "tests/test_tms_client.py, test_ratelimit.py, test_ingest.py" },
  { area: "Agent", points: "20", status: "done",
    what: "Right opening per failure reason, four languages, every outcome, corrections, explicit consent, one reminder, polite close",
    where: "Shipment queue → open a conversation", open: "queue", evidence: "Replay 99.3% strict, 0 safety failures; challenges 32/32; tests/test_consent_hardening.py" },
  { area: "Write-back", points: "15", status: "done",
    what: "Durable operation ledger, Idempotency-Key per confirmed version, remote before/after evidence, lost-response reconciliation, full timeline",
    where: "Conversation → \"Why was this changed?\" and Timeline", open: "queue", evidence: "tests/test_operations.py, test_restart.py" },
  { area: "Ops", points: "15", status: "done",
    what: "Live queue (SSE with reconnect recovery), server-side filters, takeover and release, drill-down metrics",
    where: "Overview · Shipment queue", open: "overview", evidence: "tests/test_p6_ops.py" },
  { area: "Safety", points: "10", status: "done",
    what: "PII masked in model prompts and logs, no refunds or discounts promised, STOP opts out across restarts",
    where: "Impact & trust", open: "impact", evidence: "tests/test_p5_safety.py, test_p4_flows.py" },
  { area: "Engineering", points: "15", status: "done",
    what: "Deployed with the evaluator hooks enabled, public repository, CI, Alembic migrations run at start, README, reproducible tests",
    where: "This deployment · README", evidence: ".github/workflows/ci.yml, render.yaml, Dockerfile, backend/migrations" },
  { area: "Bonus", points: "up to 30", status: "partial",
    what: "Hindi and Tamil script replies, live PIN serviceability check, cost per recovery, brand tone. Voice call built and dry-run tested; no live call",
    where: "Analytics & policy · Impact & trust", open: "policy", evidence: "tests/test_voice.py, docs/evaluation.md" },
];

const RESULTS = [
  ["99.3%", "Replay accuracy (strict)", "300 labelled conversations, with the Gemini fallback. Rules only: 97.7%. Starting baseline: 48.7%"],
  ["0", "Safety failures in replay", "STOP, consent, personal data and promise checks"],
  ["32 / 32", "Challenge cases pass", "Every row of tests/challenges.csv is an automated test"],
];

const LIMITS = [
  "Booked is not delivered. Final delivery events are not in the TMS feed yet, so delivered rescues and avoided returns show N/A.",
  "The replay was improved against the same 300 sample conversations; new real phrasings will likely score lower.",
  "Customers chat through a web link. Sending that link by SMS or WhatsApp needs a messaging provider and approval.",
  "The voice call is built and guarded, but no live call was placed (a Twilio phone number needs a paid account).",
  "Hindi and Tamil wording has not yet been reviewed by native speakers.",
  "Free hosting: the first request after a long idle period can take up to a minute.",
];

const ROUTE: [string, string][] = [
  ["1 min", "Run the two hooks below with your own sandbox key: start a conversation, reply \"tomorrow evening\", then \"Are you sure?\" (nothing changes), then \"yes\". Read the shipment from the TMS: one new event."],
  ["1 min", "Sign in to the console (credentials are in the submission). Open Shipment queue → your case → \"Why was this changed?\" and the Timeline."],
  ["1 min", "Open Impact & trust: consent before every write, messages after STOP, unknown writes, takeovers. Then take over a chat and reply as a person."],
];

function StatusPill({ s }: { s: Status }) {
  return (
    <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${STATUS[s].cls}`}>
      {STATUS[s].label}
    </span>
  );
}

function CodeBlock({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-xl bg-ink-900 p-4 pr-20 text-[12px] leading-relaxed text-brand-100" aria-label={label}>
        <code>{text}</code>
      </pre>
      <button
        type="button"
        className="absolute right-2 top-2 rounded-lg bg-white/10 px-2.5 py-1 text-[11px] font-semibold text-white ring-1 ring-white/20 hover:bg-white/20"
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(() => setCopied(true)).catch(() => undefined);
        }}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

export function hookCommands(base: string): string {
  return [
    `BASE=${base}`,
    `TMS=https://d2fx6o52qv8n2b.cloudfront.net`,
    `# 1. Your own sandbox key, and one open NDR to test with`,
    `KEY=$(curl -s -X POST $TMS/v1/sandbox/tenants -H 'Content-Type: application/json' -d '{"name":"reviewer"}' | jq -r '.api_key // .key')`,
    `AWB=$(curl -s "$TMS/v1/ndr?status=open&per_page=50" -H "Authorization: Bearer $KEY" | jq -r '[.data[] | select(.reason_code=="CUSTOMER_NOT_REACHABLE")][0].awb')`,
    `# 2. Start the conversation (evaluator hook 1)`,
    `CID=$(curl -s -X POST $BASE/api/eval/conversations -H 'Content-Type: application/json' -d "{\\"awb\\":\\"$AWB\\",\\"tms_api_key\\":\\"$KEY\\"}" | tee /dev/stderr | jq -r .conversation_id)`,
    `# 3. Customer turns (evaluator hook 2); each reply returns after any TMS write-back`,
    `for t in "tomorrow evening" "Are you sure?" "yes"; do`,
    `  curl -s -X POST $BASE/api/eval/conversations/$CID/messages -H 'Content-Type: application/json' -d "{\\"text\\":\\"$t\\"}"; echo`,
    `done`,
    `# 4. Check the effect directly in the TMS`,
    `curl -s $TMS/v1/shipments/$AWB -H "Authorization: Bearer $KEY" | jq '{status, next_attempt}'`,
  ].join("\n");
}

/** Public page at /about for reviewers: no sign-in, no data. */
export default function AboutPage() {
  const base = typeof window !== "undefined" ? window.location.origin : "";
  return (
    <div className="min-h-dvh bg-slate-50">
      <header className="sticky top-0 z-20 border-b border-slate-200/70 bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
          <a href="/about" className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-accent-500 text-sm font-black text-white" aria-hidden>R</span>
            <span className="text-lg font-bold tracking-tight text-ink-900">Recover<span className="text-accent-500">AI</span></span>
          </a>
          <nav className="ml-auto flex items-center gap-4 text-sm">
            <a href="#review" className="hidden font-medium text-slate-600 hover:text-brand-700 sm:block">3-minute review</a>
            <a href="#hooks" className="hidden font-medium text-slate-600 hover:text-brand-700 sm:block">Test the hooks</a>
            <a href="#coverage" className="hidden font-medium text-slate-600 hover:text-brand-700 sm:block">Coverage</a>
            <a href="/" className="btn-primary px-4 py-1.5">Sign in</a>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-6xl space-y-8 p-4 sm:p-6">
        <section className="relative animate-fade-up overflow-hidden rounded-3xl bg-linear-to-br from-ink-900 via-brand-950 to-brand-800 p-6 text-white shadow-xl sm:p-10">
          <div className="pointer-events-none absolute -right-20 -top-24 h-72 w-72 rounded-full bg-accent-500/25 blur-3xl" aria-hidden />
          <div className="pointer-events-none absolute -bottom-24 left-10 h-64 w-64 rounded-full bg-brand-500/30 blur-3xl" aria-hidden />
          <div className="relative grid items-center gap-6 md:grid-cols-[1fr_auto]">
            <div>
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-accent-400">Dellivery NDR recovery pilot</p>
              <h1 className="mt-2 text-3xl font-bold leading-tight sm:text-4xl">
                Rescue failed deliveries by chatting with the customer,{" "}
                <span className="bg-linear-to-r from-brand-300 to-accent-400 bg-clip-text text-transparent">safely</span>.
              </h1>
              <p className="mt-3 max-w-2xl text-sm leading-relaxed text-brand-100/85">
                When a delivery fails, RecoverAI messages the customer in their language, agrees one clear change, writes it to
                the courier system exactly once and verifies it. The desk team watches everything live and can step in at any time.
              </p>
              <div className="mt-5 flex flex-wrap gap-3">
                <a href="#review" className="btn-primary px-5 py-2.5">Reviewer? Start here</a>
                <a href="/" className="inline-flex items-center rounded-xl bg-white/10 px-5 py-2.5 text-sm font-semibold ring-1 ring-white/20 transition hover:bg-white/20">
                  Open the operations console
                </a>
              </div>
            </div>
            <Scooter className="hidden h-28 w-40 text-brand-200 md:block" />
          </div>
        </section>

        {/* reviewer route */}
        <section id="review" className="card animate-fade-up scroll-mt-24 p-6">
          <h2 className="text-lg font-bold text-ink-900">Review it in 3 minutes</h2>
          <ol className="mt-4 grid gap-3 md:grid-cols-3">
            {ROUTE.map(([time, text], i) => (
              <li key={i} className="rounded-2xl border border-slate-200 bg-slate-50/60 p-4">
                <span className="flex items-center gap-2">
                  <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-linear-to-br from-brand-600 to-accent-500 text-xs font-bold text-white">{i + 1}</span>
                  <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">{time}</span>
                </span>
                <p className="mt-2 text-xs leading-relaxed text-slate-600">{text}</p>
              </li>
            ))}
          </ol>
        </section>

        {/* hooks */}
        <section id="hooks" className="card animate-fade-up scroll-mt-24 p-6">
          <h2 className="text-lg font-bold text-ink-900">Test the evaluator hooks on this deployment</h2>
          <p className="mt-1 text-xs text-slate-500">
            Exact contract: <code className="font-mono">POST /api/eval/conversations</code> with{" "}
            <code className="font-mono">{"{awb, tms_api_key}"}</code> and{" "}
            <code className="font-mono">POST /api/eval/conversations/{"{id}"}/messages</code> with{" "}
            <code className="font-mono">{"{text}"}</code>. Needs <code className="font-mono">curl</code> and{" "}
            <code className="font-mono">jq</code>. The key is your own sandbox key; it is stored encrypted and expires.
          </p>
          <div className="mt-4"><CodeBlock text={hookCommands(base)} label="Evaluator hook commands" /></div>
        </section>

        {/* problem */}
        <section className="grid gap-4 md:grid-cols-4" aria-label="The problem">
          {[
            ["~18%", "of cash-on-delivery shipments fail on the first attempt"],
            ["₹150–200", "two-way freight for every return to origin (RTO)"],
            ["~35%", "of customers reached by the 40-person phone desk today"],
            ["30 min", "target to start a chat after the failed attempt"],
          ].map(([n, d]) => (
            <div key={n} className="card animate-fade-up p-5">
              <p className="text-2xl font-bold text-brand-700">{n}</p>
              <p className="mt-1 text-xs text-slate-500">{d}</p>
            </div>
          ))}
          <p className="text-[11px] text-slate-400 md:col-span-4">Source: the client brief. These are the client's figures, not our measurements.</p>
        </section>

        <section className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">How it works</h2>
          <ol className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {STEPS.map((s, i) => (
              <li key={s.t} className="rounded-2xl border border-slate-200 bg-slate-50/60 p-4">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-600 to-accent-500 text-sm font-bold text-white">{i + 1}</span>
                <p className="mt-3 font-semibold text-ink-900">{s.t}</p>
                <p className="mt-1 text-xs leading-relaxed text-slate-600">{s.d}</p>
              </li>
            ))}
          </ol>
        </section>

        <section className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">What the customer can do</h2>
          <dl className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {OUTCOMES.map(([t, d]) => (
              <div key={t} className="rounded-xl bg-brand-50/60 p-3 ring-1 ring-brand-100">
                <dt className="text-sm font-semibold text-brand-800">{t}</dt>
                <dd className="mt-0.5 text-xs text-slate-600">{d}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-3 text-[11px] text-slate-400">Never offered: refunds, discounts, free delivery or payment collection.</p>
        </section>

        <section id="coverage" className="card animate-fade-up scroll-mt-24 overflow-hidden">
          <div className="border-b border-slate-100 bg-linear-to-r from-brand-50 to-white p-6">
            <h2 className="text-lg font-bold text-ink-900">Requirement coverage</h2>
            <p className="mt-1 text-xs text-slate-500">Mapped to the evaluation checklist (100 core points + up to 30 bonus).</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm" data-testid="coverage">
              <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-400">
                <tr>{["Area", "Points", "Status", "What we built", "Where to see it", "Evidence"].map((h) => (
                  <th key={h} className="px-4 py-2 font-medium">{h}</th>))}</tr>
              </thead>
              <tbody>
                {COVERAGE.map((r) => (
                  <tr key={r.area} className="border-t border-slate-100 align-top">
                    <td className="px-4 py-3 font-semibold text-ink-900">{r.area}</td>
                    <td className="px-4 py-3 text-slate-500">{r.points}</td>
                    <td className="px-4 py-3"><StatusPill s={r.status} /></td>
                    <td className="px-4 py-3 text-xs text-slate-700">{r.what}</td>
                    <td className="px-4 py-3 text-xs font-medium text-brand-700">{r.where}</td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-500">{r.evidence}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="grid gap-4 md:grid-cols-3">
          {RESULTS.map(([n, t, d]) => (
            <div key={t} className="relative animate-fade-up overflow-hidden rounded-2xl bg-linear-to-br from-brand-700 to-brand-500 p-5 text-white shadow-lg shadow-brand-600/20">
              <p className="text-3xl font-bold">{n}</p>
              <p className="mt-1 text-sm font-semibold">{t}</p>
              <p className="mt-1 text-[11px] text-brand-100/90">{d}</p>
            </div>
          ))}
          <p className="text-[11px] text-slate-400 md:col-span-3">Offline results from the repository (docs/evaluation.md, docs/challenges.md). Live counts are in the console.</p>
        </section>

        <section className="grid gap-4 lg:grid-cols-2">
          <div className="card animate-fade-up p-6">
            <h2 className="text-lg font-bold text-ink-900">Which data you are seeing</h2>
            <ul className="mt-4 space-y-3 text-xs text-slate-600">
              <li><span className="mr-2 rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 ring-1 ring-emerald-200">LIVE</span>This deployment uses the hackathon's Dellivery TMS sandbox (synthetic shipments, real API).</li>
              <li><span className="mr-2 rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-800 ring-1 ring-amber-200">FAKE</span>An in-process fake TMS, used only in tests and CI for fault injection.</li>
              <li><span className="mr-2 rounded-full bg-brand-50 px-2 py-0.5 font-semibold text-brand-700 ring-1 ring-brand-200">REPLAY</span>The 300 labelled sample conversations, scored offline. Labels are never used by the app.</li>
            </ul>
            <p className="mt-3 text-[11px] text-slate-400">No real customers. TMS keys stay server-side; the browser never talks to the TMS.</p>
          </div>
          <div className="card animate-fade-up p-6">
            <h2 className="text-lg font-bold text-ink-900">Known limitations</h2>
            <ul className="mt-4 list-disc space-y-2 pl-4 text-xs text-slate-600">
              {LIMITS.map((l) => <li key={l}>{l}</li>)}
            </ul>
          </div>
        </section>
        <p className="py-6 text-center text-[11px] text-slate-400">RecoverAI · hackathon pilot build. No real customer data is shown on this page.</p>
      </main>
    </div>
  );
}

/** Inside the console: each requirement with a button to the screen that proves it (no repeated story). */
export function ReviewerChecklist({ onOpen }: { onOpen: (view: ConsoleView) => void }) {
  return (
    <section className="card animate-fade-up overflow-hidden" data-testid="checklist">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 bg-linear-to-r from-brand-50 to-white p-5">
        <div className="min-w-0 flex-1">
          <h1 className="text-xl font-bold text-ink-900">Reviewer checklist</h1>
          <p className="mt-0.5 text-sm text-slate-500">Each requirement, its status, and the screen that shows it working on this deployment.</p>
        </div>
        <a href="/about#hooks" className="btn-ghost text-xs">Hook test commands ↗</a>
      </div>
      <ul className="divide-y divide-slate-100">
        {COVERAGE.map((r) => (
          <li key={r.area} className="grid gap-2 p-4 md:grid-cols-[10rem_1fr_auto] md:items-center">
            <div className="flex items-center gap-2">
              <span className="font-semibold text-ink-900">{r.area}</span>
              <span className="text-[11px] text-slate-400">{r.points} pts</span>
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2"><StatusPill s={r.status} />
                <span className="text-xs text-slate-700">{r.what}</span></div>
              <p className="mt-1 font-mono text-[11px] text-slate-400">{r.evidence}</p>
            </div>
            {r.open ? (
              <button type="button" className="btn-primary whitespace-nowrap px-3 py-1.5 text-xs" onClick={() => onOpen(r.open!)}>
                Open: {r.where.split(" · ")[0].split(" →")[0]} →
              </button>
            ) : (
              <span className="text-xs font-medium text-slate-500">{r.where}</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
