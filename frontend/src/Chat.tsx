import { useCallback, useEffect, useRef, useState } from "react";
import { getChat, sendChat, type ChatView } from "./chatApi";
import { DeliveryRoad, riderMode } from "./Rider";

type Api = { get: typeof getChat; send: typeof sendChat };

function newId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export default function Chat({ token, api = { get: getChat, send: sendChat } }: { token: string; api?: Api }) {
  const [view, setView] = useState<ChatView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.get(token).then(setView).catch((e: Error) => setError(e.message));
  }, [api, token]);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end", behavior: "smooth" });
  }, [view?.messages.length, sending]);

  const send = useCallback(
    async (value: string) => {
      const trimmed = value.trim();
      if (!trimmed || sending) return;
      setSending(true);
      setError(null);
      // Optimistic echo of the customer's own message only; replies come from the server.
      setView((v) => v && { ...v, messages: [...v.messages, { direction: "in", text: trimmed, at: "" }] });
      try {
        const result = await api.send(token, trimmed, newId());
        setView(result.view);
        setText("");
      } catch (e) {
        setError((e as Error).message === "expired" ? "expired" : "send");
        api.get(token).then(setView).catch(() => undefined);
      } finally {
        setSending(false);
      }
    },
    [api, sending, token],
  );

  if (error === "expired" && !view) {
    return <Shell title="Chat link expired">This chat link is invalid or has expired.</Shell>;
  }
  if (!view) {
    return <Shell title="Loading…" busy={!error}>{error ? "Could not load the chat." : "Loading your chat…"}</Shell>;
  }

  const locked = view.opted_out || view.state === "OPTED_OUT";
  return (
    <div className="min-h-dvh bg-linear-to-br from-ink-900 via-brand-950 to-ink-800 sm:py-6">
      <div className="mx-auto flex h-dvh max-w-md flex-col overflow-hidden bg-slate-50 shadow-2xl sm:h-[calc(100dvh-3rem)] sm:rounded-3xl">
        <header className="relative overflow-hidden bg-linear-to-r from-brand-700 via-brand-600 to-brand-500 px-4 pb-3 pt-4 text-white">
          <div className="pointer-events-none absolute -right-10 -top-12 h-36 w-36 rounded-full bg-accent-500/30 blur-2xl" aria-hidden />
          <div className="relative flex items-center gap-3">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-white/15 text-lg font-bold ring-1 ring-white/30 backdrop-blur" aria-hidden>
              {view.brand.slice(0, 1)}
            </div>
            <div className="min-w-0 flex-1">
              <h1 className="truncate text-base font-semibold">{view.brand}</h1>
              <p className="flex items-center gap-1.5 text-xs text-brand-100" data-testid="awb">
                <span className={`inline-block h-2 w-2 rounded-full ${view.human_owner ? "bg-accent-400" : "bg-emerald-400"}`} aria-hidden />
                Order {view.awb}
                {view.human_owner ? " · Delivery team is replying" : ""}
              </p>
            </div>
            <span className="rounded-full bg-white/15 px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wide ring-1 ring-white/25">
              Delivery help
            </span>
          </div>
        </header>
        <DeliveryRoad mode={riderMode(view.state, view.opted_out)} />

        <main
          className="flex-1 space-y-2.5 overflow-y-auto bg-[radial-gradient(circle_at_1px_1px,rgb(99_96_243/0.08)_1px,transparent_0)] bg-size-[18px_18px] px-3 py-4"
          aria-live="polite"
        >
          {view.messages.map((m, i) => (
            <div key={i} className={`flex animate-fade-up ${m.direction === "in" ? "justify-end" : "justify-start"}`}>
              <p
                className={`max-w-[85%] whitespace-pre-wrap px-3.5 py-2 text-sm leading-relaxed shadow-sm ${
                  m.direction === "in"
                    ? "rounded-2xl rounded-br-md bg-linear-to-br from-brand-600 to-brand-500 text-white"
                    : "rounded-2xl rounded-bl-md border border-slate-200/70 bg-white text-slate-800"
                }`}
                data-testid={m.direction === "in" ? "msg-in" : "msg-out"}
              >
                {m.text}
              </p>
            </div>
          ))}
          {sending && (
            <div className="flex justify-start animate-fade-up" aria-label="Replying">
              <span className="flex gap-1 rounded-2xl rounded-bl-md border border-slate-200/70 bg-white px-3.5 py-3 shadow-sm">
                {[0, 1, 2].map((d) => (
                  <span key={d} className="h-1.5 w-1.5 animate-blink rounded-full bg-brand-500" style={{ animationDelay: `${d * 0.18}s` }} />
                ))}
              </span>
            </div>
          )}
          <div ref={bottom} />
        </main>

        {!locked && (
          <section className="space-y-2 border-t border-slate-200 bg-white/90 px-3 py-2.5 backdrop-blur" aria-label="Quick replies">
            <Chips label="Language" options={view.quick.languages} onPick={send} disabled={sending} />
            <Chips label="Day" options={view.quick.days} onPick={send} disabled={sending} />
            <Chips label="Time" options={view.quick.slots} onPick={send} disabled={sending} />
          </section>
        )}

        <form
          className="flex items-center gap-2 bg-white px-3 pb-3 pt-2"
          onSubmit={(e) => {
            e.preventDefault();
            void send(text);
          }}
        >
          <label htmlFor="msg" className="sr-only">
            Message
          </label>
          <input
            id="msg"
            className="flex-1 rounded-full border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm outline-none transition focus:border-brand-500 focus:bg-white focus:ring-4 focus:ring-brand-500/15 disabled:text-slate-400"
            placeholder={locked ? "Messages are turned off" : "Type a message"}
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={locked || sending}
            maxLength={1000}
          />
          <button
            type="submit"
            className="rounded-full bg-linear-to-r from-brand-600 to-brand-500 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-brand-600/30 transition hover:brightness-110 active:scale-95 disabled:opacity-40 disabled:shadow-none"
            disabled={locked || sending || !text.trim()}
          >
            Send
          </button>
        </form>
        {error === "send" && <p className="bg-white px-4 pb-2 text-xs text-red-600">Message not sent. Please try again.</p>}
        <p className="bg-white pb-2 text-center text-[10px] text-slate-400">
          Secured by <span className="font-semibold text-brand-600">Recover</span><span className="font-semibold text-accent-500">AI</span>
        </p>
      </div>
    </div>
  );
}

function Chips({
  label,
  options,
  onPick,
  disabled,
}: {
  label: string;
  options: { value: string; label: string }[];
  onPick: (v: string) => void;
  disabled: boolean;
}) {
  if (options.length === 0) return null;
  return (
    <div className="flex items-center gap-2 overflow-x-auto pb-0.5 [scrollbar-width:none]" role="group" aria-label={label}>
      <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wide text-slate-400" aria-hidden>
        {label}
      </span>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          onClick={() => onPick(o.value)}
          disabled={disabled}
          className="shrink-0 rounded-full border border-brand-200 bg-brand-50 px-3 py-1 text-xs font-medium text-brand-700 transition hover:-translate-y-px hover:border-brand-400 hover:bg-brand-100 active:scale-95 disabled:opacity-50"
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Shell({ title, children, busy = false }: { title: string; children: React.ReactNode; busy?: boolean }) {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-linear-to-br from-ink-900 via-brand-950 to-ink-800 p-6">
      <main className="w-full max-w-sm animate-pop rounded-3xl bg-white p-6 text-center shadow-2xl">
        <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-linear-to-br from-brand-600 to-accent-500 text-white" aria-hidden>
          {busy ? <span className="h-5 w-5 animate-spin rounded-full border-2 border-white/40 border-t-white" /> : "!"}
        </div>
        <h1 className="text-lg font-semibold">{title}</h1>
        <p className="mt-2 text-sm text-slate-600">{children}</p>
      </main>
    </div>
  );
}
