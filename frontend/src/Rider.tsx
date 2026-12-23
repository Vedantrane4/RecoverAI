/**
 * Delivery rider illustration (inline SVG + CSS only: no images, no third-party requests).
 * The chat strip only reflects the server's conversation state; it never claims a delivery happened.
 */

export type RiderMode = "riding" | "fast" | "waiting" | "arrived" | "off";

export function riderMode(state: string, optedOut: boolean): RiderMode {
  if (optedOut || state === "OPTED_OUT") return "off";
  if (state === "VERIFIED") return "arrived";
  if (state === "APPLYING") return "fast";
  if (["REVIEW", "HANDOFF", "HUMAN", "CLOSED"].includes(state)) return "waiting";
  return "riding";
}

const LABEL: Record<RiderMode, string> = {
  riding: "Finding the best way to deliver your order",
  fast: "Updating your delivery with the courier…",
  waiting: "Our delivery team is looking at your order",
  arrived: "Confirmed with the courier",
  off: "Messages turned off",
};

const WHEEL = "[transform-box:fill-box] origin-center";

export function Scooter({ moving = true, fast = false, className = "" }: { moving?: boolean; fast?: boolean; className?: string }) {
  const spin = moving ? (fast ? "animate-wheel-fast" : "animate-wheel") : "";
  return (
    <svg viewBox="0 0 72 52" className={className} aria-hidden>
      {/* speed lines */}
      {moving && (
        <g className="animate-speed" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity="0.5">
          <path d="M1 26h7" /><path d="M3 32h6" /><path d="M0 38h7" />
        </g>
      )}
      <g className={moving ? "animate-bob" : ""}>
        {/* delivery box */}
        <rect x="9" y="13" width="17" height="15" rx="2.5" fill="var(--color-accent-500)" />
        <path d="M17.5 13v15M9 19h17" stroke="#fff" strokeOpacity="0.55" strokeWidth="1.3" />
        {/* scooter body */}
        <path d="M12 38h26c3 0 5-2 6-5l5-13" fill="none" stroke="var(--color-brand-600)" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M40 38c2-7 7-10 13-9" fill="none" stroke="var(--color-brand-500)" strokeWidth="4" strokeLinecap="round" />
        <path d="M47 19h6" stroke="var(--color-ink-800)" strokeWidth="3" strokeLinecap="round" />
        <rect x="24" y="29" width="13" height="4" rx="2" fill="var(--color-ink-800)" />
        {/* rider */}
        <path d="M30 30c-1-6 1-11 6-12l5-1" fill="none" stroke="var(--color-brand-800)" strokeWidth="5" strokeLinecap="round" />
        <path d="M38 18l9 1.5" stroke="var(--color-brand-800)" strokeWidth="3.2" strokeLinecap="round" />
        <path d="M31 31l7 1 2 6" fill="none" stroke="var(--color-ink-800)" strokeWidth="3.6" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="37" cy="9.5" r="5.5" fill="#f2c7a5" />
        <path d="M31.3 9.5a5.8 5.8 0 0 1 11.4-1.6l-11.4 1.6z" fill="var(--color-brand-600)" />
        <path d="M31 9.6l12.5-1.8" stroke="var(--color-accent-500)" strokeWidth="1.6" strokeLinecap="round" />
      </g>
      {/* wheels */}
      {[15, 54].map((cx) => (
        <g key={cx}>
          <circle cx={cx} cy="42" r="7" fill="var(--color-ink-900)" />
          <g className={`${WHEEL} ${spin}`}>
            <circle cx={cx} cy="42" r="3.2" fill="#e2e8f0" />
            <path d={`M${cx - 3} 42h6M${cx} 39v6`} stroke="var(--color-ink-700)" strokeWidth="1.2" />
          </g>
        </g>
      ))}
    </svg>
  );
}

function House({ done }: { done: boolean }) {
  return (
    <svg viewBox="0 0 40 40" className="h-10 w-10 shrink-0" aria-hidden>
      <path d="M5 19L20 6l15 13" fill="none" stroke="var(--color-brand-200)" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      <rect x="9" y="18" width="22" height="18" rx="2" fill="#fff" />
      <rect x="17" y="25" width="7" height="11" rx="1" fill="var(--color-brand-300)" />
      <rect x="11.5" y="21" width="4.5" height="4.5" rx="0.8" fill="var(--color-accent-400)" />
      {done && (
        <g className="animate-pop [transform-box:fill-box] origin-center">
          <circle cx="31" cy="11" r="7.5" fill="#10b981" stroke="#fff" strokeWidth="1.5" />
          <path d="M27.5 11l2.5 2.5 4.5-5" fill="none" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </g>
      )}
    </svg>
  );
}

/** Thin animated road shown under the chat header. */
export function DeliveryRoad({ mode }: { mode: RiderMode }) {
  if (mode === "off") return null;
  const moving = mode === "riding" || mode === "fast";
  const arrived = mode === "arrived";
  return (
    <div className="relative bg-linear-to-r from-brand-700 via-brand-600 to-brand-500 px-4 pb-3 text-white" data-testid="rider" data-mode={mode}>
      <div className="relative flex h-14 items-end overflow-hidden rounded-2xl bg-white/10 px-2 ring-1 ring-white/15">
        {/* road with moving dashes */}
        <div className="absolute inset-x-0 bottom-2 h-1.5 bg-ink-900/40" aria-hidden />
        <div
          className={`absolute inset-x-0 bottom-2.5 h-0.5 bg-[repeating-linear-gradient(90deg,rgb(255_255_255/0.7)_0_10px,transparent_10px_22px)] ${
            moving ? (mode === "fast" ? "animate-road-fast" : "animate-road") : ""}`}
          aria-hidden
        />
        <div
          className={`absolute bottom-1.5 z-10 transition-[left] duration-[1400ms] ease-out ${arrived ? "left-[calc(100%-7.25rem)]" : "left-2"}`}
        >
          <Scooter moving={moving} fast={mode === "fast"} className="h-10 w-14 text-white" />
        </div>
        <div className="absolute bottom-1 right-2 z-10">
          <House done={arrived} />
        </div>
        <p className={`absolute top-2 z-10 truncate text-[11px] font-medium text-white/90 ${arrived ? "left-3 right-32" : "left-20 right-14"}`} aria-live="polite">
          {LABEL[mode]}
        </p>
      </div>
    </div>
  );
}

/** Decorative loop for the console sign-in panel. */
export function RiderLoop() {
  return (
    <div className="pointer-events-none relative mt-10 h-24 overflow-hidden" aria-hidden>
      <div className="absolute bottom-6 left-0 right-0 flex justify-between px-6 opacity-70">
        {[0, 1, 2].map((i) => (
          <svg key={i} viewBox="0 0 40 40" className="h-12 w-12">
            <path d="M5 19L20 6l15 13" fill="none" stroke="var(--color-brand-300)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
            <rect x="9" y="18" width="22" height="18" rx="2" fill="rgb(255 255 255 / 0.12)" stroke="rgb(255 255 255 / 0.25)" />
            <rect x="17" y="25" width="7" height="11" rx="1" fill="var(--color-accent-500)" opacity="0.8" />
          </svg>
        ))}
      </div>
      <div className="absolute bottom-3 left-0 right-0 h-1.5 rounded-full bg-white/10" />
      <div className="absolute bottom-3.5 left-0 right-0 h-0.5 bg-[repeating-linear-gradient(90deg,rgb(255_255_255/0.45)_0_12px,transparent_12px_26px)]" />
      <div className="absolute bottom-4 animate-ride-across">
        <Scooter className="h-14 w-20 text-brand-200" />
      </div>
    </div>
  );
}
