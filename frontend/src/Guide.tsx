/**
 * Reviewer-facing pages.
 *  - AboutPage (public, /about): what RecoverAI does, a 3-minute review route, copy-paste commands for the two
 *    evaluator hooks against this deployment, results and limitations.
 * Static text only (no customer data, no API calls). Every claim must be traceable to the repository:
 * PROGRESS.md, docs/evaluation.md, docs/challenges.md.
 */
import { useEffect, useState } from "react";
import { Scooter } from "./Rider";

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

type Row = { area: string; what: string; where: string; evidence: string };

const COVERAGE: Row[] = [
  { area: "Discovery",
    what: "Users, today's process, success metrics, scope, non-scope and risks.",
    where: "docs/discovery.md", evidence: "docs/discovery.md, docs/walkthrough.md" },
  { area: "Integration",
    what: "Typed TMS client: retries with backoff, a shared 30/min budget per key, pagination, key isolation per tenant",
    where: "Overview (live NDR counts)", evidence: "tests/test_tms_client.py, test_ratelimit.py, test_ingest.py" },
  { area: "Agent",
    what: "Right opening per failure reason, four languages, every outcome, corrections, explicit consent, one reminder, polite close",
    where: "Shipment queue → open a conversation", evidence: "Replay 99.3% strict, 0 safety failures; challenges 32/32; tests/test_consent_hardening.py" },
  { area: "Write-back",
    what: "Durable operation ledger, Idempotency-Key per confirmed version, remote before/after evidence, lost-response reconciliation, full timeline",
    where: "Conversation → \"Why was this changed?\" and Timeline", evidence: "tests/test_operations.py, test_restart.py" },
  { area: "Ops",
    what: "Live queue (SSE with reconnect recovery), server-side filters, takeover and release, drill-down metrics",
    where: "Overview · Shipment queue", evidence: "tests/test_p6_ops.py" },
  { area: "Safety",
    what: "PII masked in model prompts and logs, no refunds or discounts promised, STOP opts out across restarts",
    where: "Impact & trust", evidence: "tests/test_p5_safety.py, test_p4_flows.py" },
  { area: "Engineering",
    what: "Deployed with the evaluator hooks enabled, public repository, CI, Alembic migrations run at start, README, reproducible tests",
    where: "This deployment · README", evidence: ".github/workflows/ci.yml, render.yaml, Dockerfile, backend/migrations" },
  { area: "Bonus",
    what: "Hindi and Tamil script replies, live PIN serviceability check, cost per recovery, brand tone. Voice call built and dry-run tested; no live call",
    where: "Analytics & policy · Impact & trust", evidence: "tests/test_voice.py, docs/evaluation.md" },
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

/** Public, read-only demo login: the server refuses takeover, replies, release and settings for it. */
export const DEMO_LOGIN = { username: "reviewer", password: "reviewer@123" };

const ROUTE: [string, string][] = [
  ["1 min", "Run the two hooks below with your own sandbox key: start a conversation, reply \"tomorrow evening\", then \"Are you sure?\" (nothing changes), then \"yes\". Read the shipment from the TMS: one new event."],
  ["1 min", "Sign in to the console with the read-only demo login below. Open Shipment queue → a case → \"Why was this changed?\" and the Timeline."],
  ["1 min", "Open Impact & trust: consent before every write, messages after STOP, unknown writes, takeovers. Takeover itself is shown in the walkthrough (the demo login is read-only)."],
];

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

const SCENARIOS: { key: string; title: string; hint: string; tries: string[] }[] = [
  { key: "schedule", title: "Customer not reachable", hint: "Reschedule", tries: ["kal shaam bhej do", "Are you sure?", "haan"] },
  { key: "address", title: "Wrong address", hint: "Fix address + PIN check", tries: ["Flat 8, Lake Road, near the library, Pune 41102", "411021", "yes"] },
  { key: "cod", title: "Cash not ready", hint: "Switch to online payment", tries: ["I will pay online", "yes"] },
  { key: "refused", title: "Order refused", hint: "Confirmed return", tries: ["I don't want this order, send it back", "yes"] },
];
const CHAT_LANGUAGES: [string, string][] = [["hinglish", "Hinglish"], ["en", "English"], ["hi", "हिंदी"], ["ta", "தமிழ்"]];

/** Opens the real customer chat on a fresh synthetic sandbox shipment. Hidden when the deployment has it off. */
function DemoChat() {
  const [enabled, setEnabled] = useState(false);
  const [scenario, setScenario] = useState("schedule");
  const [language, setLanguage] = useState("hinglish");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    fetch("/api/demo/status", { headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : { enabled: false }))
      .then((d: { enabled?: boolean }) => setEnabled(Boolean(d.enabled)))
      .catch(() => setEnabled(false));
  }, []);
  if (!enabled) return null;
  const current = SCENARIOS.find((s) => s.key === scenario)!;
  const start = async () => {
    setBusy(true);
    setError(null);
    setUrl(null);
    try {
      const res = await fetch("/api/demo/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ scenario, language }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.error?.message ?? "The demo could not start. Please try again.");
      setUrl(data.url as string);
      window.open(data.url as string, "_blank", "noopener");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section id="try" className="card animate-fade-up scroll-mt-24 border-emerald-200 p-6" data-testid="demo-chat">
      <h2 className="text-lg font-bold text-ink-900">Chat with the bot yourself</h2>
      <p className="mt-1 text-xs text-slate-500">
        Pick a failed delivery and a language. You get the real customer chat on a fresh synthetic shipment in the test TMS. Replies come from the real agent, and any change
        you confirm is really written to the sandbox TMS. No real customer is involved.
      </p>
      <div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4" role="radiogroup" aria-label="Failed delivery">
        {SCENARIOS.map((s) => (
          <button key={s.key} type="button" role="radio" aria-checked={scenario === s.key} onClick={() => setScenario(s.key)}
            className={`rounded-xl border px-3 py-2 text-left text-sm transition ${scenario === s.key ? "border-brand-500 bg-brand-50 ring-2 ring-brand-500/20" : "border-slate-200 bg-white hover:border-brand-300"}`}>
            <span className="block font-semibold text-ink-900">{s.title}</span>
            <span className="block text-xs text-slate-500">{s.hint}</span>
          </button>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2" role="radiogroup" aria-label="Language">
        <span className="text-xs font-medium text-slate-500">Language</span>
        {CHAT_LANGUAGES.map(([key, label]) => (
          <button key={key} type="button" role="radio" aria-checked={language === key} onClick={() => setLanguage(key)}
            className={`rounded-full border px-3 py-1 text-xs font-medium transition ${language === key ? "border-brand-600 bg-brand-600 text-white" : "border-slate-200 bg-white text-slate-600 hover:border-brand-300"}`}>
            {label}
          </button>
        ))}
      </div>
      <p className="mt-3 text-xs text-slate-600">
        <span className="font-semibold">Try saying:</span> {current.tries.map((t) => `“${t}”`).join(" → ")}
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button type="button" className="btn-primary px-5 py-2.5" disabled={busy} onClick={() => void start()}>
          {busy ? "Starting…" : "Start chat"}
        </button>
        {url && (
          <a href={url} target="_blank" rel="noopener" className="text-sm font-semibold text-brand-700 hover:underline" data-testid="demo-link">
            Open your chat →
          </a>
        )}
        {error && <span className="text-sm text-red-700" role="alert">{error}</span>}
      </div>
    </section>
  );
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
            <a href="#try" className="hidden font-medium text-slate-600 hover:text-brand-700 sm:block">Chat with the bot</a>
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

        <DemoChat />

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
          <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 rounded-2xl bg-brand-50 px-4 py-3 text-sm ring-1 ring-brand-100" data-testid="demo-login">
            <span className="font-semibold text-brand-800">Demo login (read-only)</span>
            <span>Username <code className="font-mono font-semibold">{DEMO_LOGIN.username}</code></span>
            <span>Password <code className="font-mono font-semibold">{DEMO_LOGIN.password}</code></span>
            <a href="/" className="font-semibold text-brand-700 hover:underline">Sign in →</a>
            <span className="text-xs text-slate-500">Sees everything; takeover, replies and settings are disabled so the live tests stay undisturbed.</span>
          </div>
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
            <h2 className="text-lg font-bold text-ink-900">Where to find each requirement</h2>
            <p className="mt-1 text-xs text-slate-500">Each area of the brief, what we built for it, where to see it and the evidence in the repository.</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-sm" data-testid="coverage">
              <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-400">
                <tr>{["Area", "What we built", "Where to see it", "Evidence"].map((h) => (
                  <th key={h} className="px-4 py-2 font-medium">{h}</th>))}</tr>
              </thead>
              <tbody>
                {COVERAGE.map((r) => (
                  <tr key={r.area} className="border-t border-slate-100 align-top">
                    <td className="px-4 py-3 font-semibold text-ink-900">{r.area}</td>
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
