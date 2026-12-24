/**
 * Project guide: what RecoverAI does, how it works, and where each requirement can be checked.
 * Static text only (no customer data, no API calls), so it can be shown on a public page.
 * Keep every claim here traceable to the repository: PROGRESS.md, docs/evaluation.md, docs/challenges.md.
 */
import { Scooter } from "./Rider";

type Status = "done" | "partial" | "pending";

const STATUS: Record<Status, { label: string; cls: string }> = {
  done: { label: "Done", cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  partial: { label: "Partly done", cls: "bg-amber-50 text-amber-800 ring-amber-200" },
  pending: { label: "Pending", cls: "bg-slate-100 text-slate-600 ring-slate-200" },
};

const STEPS = [
  { t: "Delivery fails", d: "The courier marks a failed attempt. The TMS records an NDR (non-delivery report)." },
  { t: "We pick it up fast", d: "Poll the TMS (webhooks are only hints), deduplicate by tenant and NDR ID, open a private chat within 30 minutes." },
  { t: "Customer replies", d: "In English, Hinglish, Hindi or Tamil. Rules understand most turns; Gemini helps on unclear ones, with personal data removed." },
  { t: "Read-back and yes", d: "The exact change is read back. Only an explicit yes counts. A correction creates a new version and voids the old one." },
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

const COVERAGE: { area: string; points: string; status: Status; what: string; where: string; evidence: string }[] = [
  { area: "Discovery", points: "10", status: "done",
    what: "Baseline (desk reaches ~35% by phone), goals, exclusions and open questions",
    where: "This guide · The problem", evidence: "docs/discovery.md" },
  { area: "Integration", points: "15", status: "done",
    what: "Typed TMS client with pagination, a shared rate budget per key, key isolation per tenant and safe retries",
    where: "Overview (live NDR counts)", evidence: "tests/test_tms_client.py, test_ratelimit.py, test_ingest.py" },
  { area: "Agent", points: "20", status: "done",
    what: "Four languages, every outcome, real corrections (new proposal version) and one reminder on silence",
    where: "Customer chat · Conversation view", evidence: "Replay 99.3% strict, 0 safety failures; challenges 32/32" },
  { area: "Write-back", points: "15", status: "done",
    what: "Durable operation ledger, Idempotency-Key per confirmed version, remote before/after evidence, lost-response reconciliation",
    where: "Conversation → \"Why was this changed?\" · Impact & trust", evidence: "tests/test_operations.py, test_restart.py" },
  { area: "Ops", points: "15", status: "done",
    what: "Live queue (SSE with reconnect recovery), server-side filters, takeover and release, timeline, drill-down KPIs",
    where: "Overview · Shipment queue · Conversation", evidence: "tests/test_p6_ops.py" },
  { area: "Safety", points: "10", status: "done",
    what: "PII canaries, no unauthorised promises, STOP across restarts, no bot message racing an operator",
    where: "Impact & trust", evidence: "tests/test_p5_safety.py, test_p4_flows.py" },
  { area: "Engineering", points: "15", status: "partial",
    what: "Public repository, CI, Alembic migrations, README, reproducible tests. Public deployment of the evaluator hooks is still to do",
    where: "README", evidence: ".github/workflows/ci.yml, backend/migrations, docker compose" },
  { area: "Bonus", points: "up to 30", status: "partial",
    what: "Native Devanagari and Tamil scripts, live PIN validation, cost per recovery, brand tone. Voice call built and dry-run tested; live call not run",
    where: "Customer chat · Analytics & policy · Impact & trust", evidence: "tests/test_voice.py, docs/evaluation.md" },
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
  "The voice call is built and guarded, but no live call was placed (the Twilio trial account has no number).",
  "Hindi and Tamil wording has not yet been reviewed by native speakers.",
];

export function ProjectGuide({ publicPage = false }: { publicPage?: boolean }) {
  return (
    <div className="space-y-8">
      {/* hero */}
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
            {publicPage && (
              <div className="mt-5 flex flex-wrap gap-3">
                <a href="/" className="btn-primary px-5 py-2.5">Open the operations console</a>
                <a href="#coverage" className="inline-flex items-center rounded-xl bg-white/10 px-5 py-2.5 text-sm font-semibold ring-1 ring-white/20 transition hover:bg-white/20">
                  What's covered
                </a>
              </div>
            )}
          </div>
          <Scooter className="hidden h-28 w-40 text-brand-200 md:block" />
        </div>
      </section>

      {/* problem */}
      <section className="grid gap-4 md:grid-cols-4" aria-label="The problem">
        <h2 className="sr-only">The problem</h2>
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
        <p className="text-[11px] text-slate-400 md:col-span-4">Source: the client brief (docs/discovery.md). These are the client's figures, not our measurements.</p>
      </section>

      {/* how it works */}
      <section className="card animate-fade-up p-6">
        <h2 className="text-lg font-bold text-ink-900">How it works</h2>
        <ol className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {STEPS.map((s, i) => (
            <li key={s.t} className="relative rounded-2xl border border-slate-200 bg-slate-50/60 p-4">
              <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-600 to-accent-500 text-sm font-bold text-white">
                {i + 1}
              </span>
              <p className="mt-3 font-semibold text-ink-900">{s.t}</p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">{s.d}</p>
            </li>
          ))}
        </ol>
      </section>

      {/* outcomes + users */}
      <section className="grid gap-4 lg:grid-cols-[1.3fr_1fr]">
        <div className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">What the customer can do</h2>
          <dl className="mt-4 grid gap-3 sm:grid-cols-2">
            {OUTCOMES.map(([t, d]) => (
              <div key={t} className="rounded-xl bg-brand-50/60 p-3 ring-1 ring-brand-100">
                <dt className="text-sm font-semibold text-brand-800">{t}</dt>
                <dd className="mt-0.5 text-xs text-slate-600">{d}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-3 text-[11px] text-slate-400">Never offered: refunds, discounts, free delivery or payment collection.</p>
        </div>
        <div className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">Who uses it</h2>
          <ul className="mt-4 space-y-3 text-sm">
            <li className="rounded-xl border border-slate-200 p-3">
              <p className="font-semibold text-ink-900">Customer · web chat</p>
              <p className="text-xs text-slate-600">A private link per failed delivery. Quick replies for language, day and time. Type STOP at any time.</p>
            </li>
            <li className="rounded-xl border border-slate-200 p-3">
              <p className="font-semibold text-ink-900">Desk operator · console</p>
              <p className="text-xs text-slate-600">Overview, live queue, conversation evidence, takeover and release.</p>
            </li>
            <li className="rounded-xl border border-slate-200 p-3">
              <p className="font-semibold text-ink-900">Admin · policy</p>
              <p className="text-xs text-slate-600">Per-brand actions, languages and tone. Safety rules can never be switched off.</p>
            </li>
          </ul>
        </div>
      </section>

      {/* coverage */}
      <section id="coverage" className="card animate-fade-up scroll-mt-24 overflow-hidden">
        <div className="border-b border-slate-100 bg-linear-to-r from-brand-50 to-white p-6">
          <h2 className="text-lg font-bold text-ink-900">Requirement coverage</h2>
          <p className="mt-1 text-xs text-slate-500">Mapped to the evaluator checklist (100 core points + up to 30 bonus). Each row says where to look and what proves it.</p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-sm" data-testid="coverage">
            <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-400">
              <tr>
                {["Area", "Points", "Status", "What we built", "Where to see it", "Evidence"].map((h) => (
                  <th key={h} className="px-4 py-2 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {COVERAGE.map((r) => (
                <tr key={r.area} className="border-t border-slate-100 align-top">
                  <td className="px-4 py-3 font-semibold text-ink-900">{r.area}</td>
                  <td className="px-4 py-3 text-slate-500">{r.points}</td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${STATUS[r.status].cls}`}>
                      {STATUS[r.status].label}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-700">{r.what}</td>
                  <td className="px-4 py-3 text-xs font-medium text-brand-700">{r.where}</td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-500">{r.evidence}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* results */}
      <section className="grid gap-4 md:grid-cols-3">
        {RESULTS.map(([n, t, d]) => (
          <div key={t} className="relative animate-fade-up overflow-hidden rounded-2xl bg-linear-to-br from-brand-700 to-brand-500 p-5 text-white shadow-lg shadow-brand-600/20">
            <div className="pointer-events-none absolute -right-8 -top-8 h-24 w-24 rounded-full bg-accent-500/30 blur-2xl" aria-hidden />
            <p className="relative text-3xl font-bold">{n}</p>
            <p className="relative mt-1 text-sm font-semibold">{t}</p>
            <p className="relative mt-1 text-[11px] text-brand-100/90">{d}</p>
          </div>
        ))}
        <p className="text-[11px] text-slate-400 md:col-span-3">REPLAY and FAKE results come from the repository (docs/evaluation.md, docs/challenges.md). LIVE counts are on the Overview and Impact &amp; trust pages.</p>
      </section>

      {/* data + limits */}
      <section className="grid gap-4 lg:grid-cols-2">
        <div className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">Which data you are seeing</h2>
          <ul className="mt-4 space-y-3 text-xs text-slate-600">
            <li><span className="mr-2 rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 ring-1 ring-emerald-200">LIVE</span>Synthetic shipments in the hackathon's Dellivery TMS sandbox, read and written through the real API.</li>
            <li><span className="mr-2 rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-800 ring-1 ring-amber-200">FAKE</span>Our in-process fake TMS, used for tests, CI and fault injection (crashes, lost responses).</li>
            <li><span className="mr-2 rounded-full bg-brand-50 px-2 py-0.5 font-semibold text-brand-700 ring-1 ring-brand-200">REPLAY</span>The 300 labelled sample conversations, scored offline. Labels are never used by the app.</li>
          </ul>
          <p className="mt-3 text-[11px] text-slate-400">No real customers. Keys stay server-side; the browser never talks to the TMS.</p>
        </div>
        <div className="card animate-fade-up p-6">
          <h2 className="text-lg font-bold text-ink-900">Known limitations</h2>
          <ul className="mt-4 list-disc space-y-2 pl-4 text-xs text-slate-600">
            {LIMITS.map((l) => <li key={l}>{l}</li>)}
          </ul>
        </div>
      </section>
    </div>
  );
}

/** Public page at /about for reviewers: no sign-in, no data. */
export default function AboutPage() {
  return (
    <div className="min-h-dvh bg-slate-50">
      <header className="sticky top-0 z-20 border-b border-slate-200/70 bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
          <a href="/about" className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-linear-to-br from-brand-500 to-accent-500 text-sm font-black text-white" aria-hidden>R</span>
            <span className="text-lg font-bold tracking-tight text-ink-900">Recover<span className="text-accent-500">AI</span></span>
          </a>
          <nav className="ml-auto flex items-center gap-4 text-sm">
            <a href="#coverage" className="hidden font-medium text-slate-600 hover:text-brand-700 sm:block">Coverage</a>
            <a href="/" className="btn-primary px-4 py-1.5">Sign in</a>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-6xl p-4 sm:p-6">
        <ProjectGuide publicPage />
        <p className="py-8 text-center text-[11px] text-slate-400">RecoverAI · hackathon pilot build. No real customer data is shown on this page.</p>
      </main>
    </div>
  );
}
