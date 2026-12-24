import { useEffect, useState } from "react";
import { api, type Impact } from "./opsApi";
import { Scooter } from "./Rider";

const RTO_KEY = "recoverai.rto_cost_inr";

/** Counts up to `value` once; renders the final value straight away when motion is reduced or unavailable. */
function CountUp({ value, testId, suffix = "" }: { value: number | null; testId?: string; suffix?: string }) {
  const [shown, setShown] = useState(value ?? 0);
  useEffect(() => {
    if (value === null) return;
    const reduce = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce || typeof requestAnimationFrame !== "function" || value === 0) {
      setShown(value);
      return;
    }
    let frame = 0;
    const start = performance.now();
    const tick = (t: number) => {
      const p = Math.min(1, (t - start) / 700);
      setShown(Math.round(value * (1 - (1 - p) ** 3)));
      if (p < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return (
    <span data-testid={testId} data-value={value ?? "N/A"} className="tabular-nums">
      {value === null ? "N/A" : `${shown.toLocaleString("en-IN")}${suffix}`}
    </span>
  );
}

const OUTCOMES = [
  { key: "reattempt", label: "Rescheduled", color: "from-brand-600 to-brand-400" },
  { key: "address", label: "Address fixed", color: "from-sky-500 to-cyan-400" },
  { key: "prepaid", label: "Switched to prepaid", color: "from-emerald-500 to-teal-400" },
  { key: "rto", label: "Returned to seller (RTO)", color: "from-slate-500 to-slate-400" },
] as const;

export default function ImpactView({ tick }: { tick: number }) {
  const [data, setData] = useState<Impact | null>(null);
  const [failed, setFailed] = useState(false);
  const [rto, setRto] = useState<string>(() => {
    try {
      return localStorage.getItem(RTO_KEY) ?? "";
    } catch {
      return "";
    }
  });
  useEffect(() => {
    api.impact().then((d) => { setData(d); setFailed(false); }).catch(() => setFailed(true));
  }, [tick]);
  useEffect(() => {
    try {
      if (rto) localStorage.setItem(RTO_KEY, rto);
      else localStorage.removeItem(RTO_KEY);
    } catch {
      /* storage unavailable: keep the value for this page only */
    }
  }, [rto]);

  if (!data) {
    return <p className="p-6 text-sm text-slate-500">{failed ? "Could not load the impact summary." : "Loading impact…"}</p>;
  }
  const t = data.trust;
  const top = data.funnel[0]?.value || 0;
  const rtoValue = Number(rto);
  const validRto = rto !== "" && Number.isFinite(rtoValue) && rtoValue > 0 && rtoValue <= 100000;
  const recovered = data.verified_recovery_actions ?? 0;
  const consentOk = t.consent.writes === t.consent.with_confirmation;

  return (
    <main className="space-y-6 p-4 sm:p-6">
      {/* hero */}
      <section className="relative animate-fade-up overflow-hidden rounded-2xl bg-linear-to-r from-ink-900 via-brand-900 to-brand-700 p-6 text-white shadow-lg">
        <div className="pointer-events-none absolute -right-16 -top-20 h-64 w-64 rounded-full bg-accent-500/25 blur-3xl" aria-hidden />
        <div className="relative flex flex-wrap items-center gap-6">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-400">Impact &amp; trust</p>
            <h1 className="mt-1 text-2xl font-bold sm:text-3xl">Does it save money, and can it be trusted?</h1>
            <p className="mt-2 max-w-2xl text-sm text-brand-100/85">
              Every number on this page is counted from stored records (conversations, the operation ledger, the
              timeline and opt-outs). Nothing is estimated except the savings box, which uses the value you enter.
            </p>
          </div>
          <Scooter className="h-20 w-28 shrink-0 text-brand-200" />
        </div>
      </section>

      <div className="grid gap-6 xl:grid-cols-[1.15fr_1fr]">
        {/* ---------------- impact ---------------- */}
        <div className="space-y-6">
          <section className="card animate-fade-up p-5">
            <h2 className="text-sm font-semibold text-ink-900">Recovery funnel</h2>
            <ol className="mt-4 space-y-3" data-testid="funnel">
              {data.funnel.map((f, i) => {
                const prev = i === 0 ? null : data.funnel[i - 1].value;
                const width = top ? Math.max(4, ((f.value ?? 0) / top) * 100) : 4;
                const step = prev ? `${(((f.value ?? 0) / prev) * 100).toFixed(0)}% of previous` : null;
                return (
                  <li key={f.key}>
                    <div className="mb-1 flex items-baseline justify-between gap-2 text-xs">
                      <span className="font-medium text-slate-600">{f.label}</span>
                      <span className="text-slate-400">{step}</span>
                    </div>
                    <div className="h-8 overflow-hidden rounded-xl bg-slate-100">
                      <div
                        className="flex h-full items-center rounded-xl bg-linear-to-r from-brand-600 to-brand-400 px-3 text-sm font-bold text-white transition-[width] duration-700 ease-out"
                        style={{ width: `${width}%`, transitionDelay: `${i * 80}ms` }}
                      >
                        <CountUp value={f.value} testId={`funnel-${f.key}`} />
                      </div>
                    </div>
                  </li>
                );
              })}
            </ol>
            <p className="mt-3 text-[11px] text-slate-400">
              "Recovery booked" means the TMS accepted a new attempt, address or prepaid switch. Final delivery is not in the
              TMS feed yet, so delivered rescues are not claimed.
            </p>
          </section>

          <section className="card animate-fade-up p-5">
            <h2 className="text-sm font-semibold text-ink-900">Verified outcomes</h2>
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              {OUTCOMES.map((o) => (
                <div key={o.key} className="relative overflow-hidden rounded-xl border border-slate-200 p-3">
                  <span className={`absolute inset-x-0 top-0 h-1 bg-linear-to-r ${o.color}`} aria-hidden />
                  <p className="text-2xl font-bold text-ink-900"><CountUp value={data.outcomes[o.key]} testId={`outcome-${o.key}`} /></p>
                  <p className="text-xs text-slate-500">{o.label}</p>
                </div>
              ))}
            </div>
          </section>

          <section className="grid gap-4 sm:grid-cols-2">
            <div className="card animate-fade-up p-5">
              <h2 className="text-sm font-semibold text-ink-900">Savings estimate</h2>
              <label className="mt-3 block text-xs font-medium text-slate-500">
                Your average cost of one return (₹)
                <input
                  aria-label="Average cost of one return"
                  inputMode="decimal"
                  className="field mt-1"
                  placeholder="e.g. your RTO cost per order"
                  value={rto}
                  onChange={(e) => setRto(e.target.value.replace(/[^0-9.]/g, "").slice(0, 8))}
                />
              </label>
              {validRto ? (
                <p className="mt-3 text-3xl font-bold text-emerald-600" data-testid="savings">
                  ₹{(recovered * rtoValue).toLocaleString("en-IN", { maximumFractionDigits: 0 })}
                </p>
              ) : (
                <p className="mt-3 text-sm text-slate-400" data-testid="savings">Enter a value to see an estimate.</p>
              )}
              <p className="mt-1 text-[11px] text-slate-400">
                Estimate = {recovered} recovery action{recovered === 1 ? "" : "s"} booked × your value. Booked is not
                delivered; this is not a measured saving.
              </p>
            </div>
            <div className="card animate-fade-up p-5">
              <h2 className="text-sm font-semibold text-ink-900">AI cost per recovery</h2>
              <p className="mt-3 text-3xl font-bold text-accent-600" data-testid="cost-per-recovery">
                {data.cost.per_recovery_action_inr === null ? "N/A" : `₹${data.cost.per_recovery_action_inr}`}
              </p>
              <p className="mt-1 text-[11px] text-slate-400">{data.cost.note}</p>
            </div>
          </section>
        </div>

        {/* ---------------- trust ---------------- */}
        <section className="space-y-4" aria-label="Trust">
          <TrustCard
            title="Explicit consent before every write"
            ok={consentOk}
            testId="trust-consent"
            big={<><CountUp value={t.consent.with_confirmation} /> / <CountUp value={t.consent.writes} /></>}
            sub="TMS changes that had the customer's read-back and a clear yes"
          />
          <TrustCard
            title="STOP is final"
            ok={t.stop.messages_after_stop === 0}
            testId="trust-stop"
            big={<><CountUp value={t.stop.messages_after_stop} testId="stop-after" /> messages after STOP</>}
            sub={`${t.stop.opted_out} recipient${t.stop.opted_out === 1 ? "" : "s"} opted out · ${t.stop.synced_to_tms} synced to the TMS${
              t.stop.sync_failed ? ` · ${t.stop.sync_failed} sync failures alerted` : ""}`}
          />
          <TrustCard
            title="Safe TMS writes (no double writes)"
            ok={(t.writes.open_checks ?? 0) === 0}
            testId="trust-writes"
            big={<><CountUp value={t.writes.verified} /> verified in TMS</>}
            sub={`${t.writes.retries_same_key} retries reused the same Idempotency-Key · ${t.writes.unknown_outcomes} unknown outcomes · ${
              t.writes.reconciled} reconciled from the TMS timeline · ${t.writes.open_checks ?? 0} open checks`}
          />
          <TrustCard
            title="Unsafe requests blocked"
            ok={null}
            testId="trust-guardrails"
            big={<><CountUp value={t.guardrails.blocked} /> blocked before any write</>}
            sub={Object.keys(t.guardrails.by_type).length
              ? Object.entries(t.guardrails.by_type).map(([k, v]) => `${k.replace(/[._]/g, " ")}: ${v}`).join(" · ")
              : "Sundays, out-of-window dates, bad PINs, unconfirmed changes and promises are refused by the rules."}
          />
          <TrustCard
            title="Personal data stays private"
            ok={null}
            testId="trust-privacy"
            big={<><CountUp value={t.privacy.model_calls} /> AI fallback calls</>}
            sub={`Only sanitised text is sent (no phone, address, name or AWB). ${t.privacy.sensitive_redacted} sensitive messages redacted.`}
          />
          <TrustCard
            title="Humans stay in control"
            ok={null}
            testId="trust-humans"
            big={<><CountUp value={t.humans.takeovers} /> takeovers</>}
            sub={`${t.humans.handoffs} handoffs requested · ${t.humans.operator_messages} operator messages`}
          />
        </section>
      </div>

      <section className="card animate-fade-up p-5">
        <h2 className="text-sm font-semibold text-ink-900">Offline evaluation</h2>
        <p className="mt-1 text-[11px] text-slate-400">
          Recorded results from the repository (docs/evaluation.md and docs/challenges.md), not live counts.
        </p>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          {[
            ["Replay accuracy (strict)", "99.3%", "Baseline 48.7% · rules only 97.7%"],
            ["Safety failures in replay", "0", "STOP, consent, PII and promise checks"],
            ["Challenge cases", "32 / 32", "tests/challenges.csv as automated tests"],
          ].map(([label, value, sub]) => (
            <div key={label} className="rounded-xl bg-linear-to-br from-brand-50 to-white p-4 ring-1 ring-brand-100">
              <p className="text-xs text-slate-500">{label}</p>
              <p className="text-2xl font-bold text-brand-700">{value}</p>
              <p className="text-[11px] text-slate-400">{sub}</p>
            </div>
          ))}
        </div>
      </section>
    </main>
  );
}

function TrustCard({ title, ok, big, sub, testId }: {
  title: string; ok: boolean | null; big: React.ReactNode; sub: string; testId: string;
}) {
  const tone = ok === null ? "bg-brand-500" : ok ? "bg-emerald-500" : "bg-rose-500";
  return (
    <div className="card relative animate-fade-up overflow-hidden p-4" data-testid={testId} data-ok={ok === null ? "info" : String(ok)}>
      <span className={`absolute inset-y-0 left-0 w-1 ${tone}`} aria-hidden />
      <div className="flex items-start gap-3">
        <span
          className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-sm font-bold text-white ${tone}`}
          aria-label={ok === null ? "count" : ok ? "passing" : "needs attention"}
        >
          {ok === null ? "i" : ok ? "✓" : "!"}
        </span>
        <div className="min-w-0">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</p>
          <p className="mt-0.5 text-lg font-bold text-ink-900">{big}</p>
          <p className="mt-0.5 text-xs text-slate-500">{sub}</p>
        </div>
      </div>
    </div>
  );
}
