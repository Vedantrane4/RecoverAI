import { useCallback, useEffect, useRef, useState } from "react";
import { getChat, sendChat, type ChatView } from "./chatApi";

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
    bottom.current?.scrollIntoView?.({ block: "end" });
  }, [view?.messages.length]);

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
    return <Shell title="Loading…">{error ? "Could not load the chat." : "Loading your chat…"}</Shell>;
  }

  const locked = view.opted_out || view.state === "OPTED_OUT";
  return (
    <div className="mx-auto flex h-dvh max-w-md flex-col bg-[#efeae2]">
      <header className="flex items-center gap-3 bg-emerald-700 px-4 py-3 text-white">
        <div className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-900 font-semibold" aria-hidden>
          {view.brand.slice(0, 1)}
        </div>
        <div className="min-w-0">
          <h1 className="truncate font-semibold">{view.brand}</h1>
          <p className="text-xs text-emerald-100" data-testid="awb">
            Order {view.awb}
            {view.human_owner ? " · Delivery team is replying" : ""}
          </p>
        </div>
      </header>

      <main className="flex-1 space-y-2 overflow-y-auto px-3 py-4" aria-live="polite">
        {view.messages.map((m, i) => (
          <div key={i} className={`flex ${m.direction === "in" ? "justify-end" : "justify-start"}`}>
            <p
              className={`max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm shadow-sm ${
                m.direction === "in" ? "bg-[#d9fdd3]" : "bg-white"
              }`}
              data-testid={m.direction === "in" ? "msg-in" : "msg-out"}
            >
              {m.text}
            </p>
          </div>
        ))}
        <div ref={bottom} />
      </main>

      {!locked && (
        <section className="space-y-2 border-t border-slate-200 bg-white px-3 py-2" aria-label="Quick replies">
          <Chips label="Language" options={view.quick.languages} onPick={send} disabled={sending} />
          <Chips label="Day" options={view.quick.days} onPick={send} disabled={sending} />
          <Chips label="Time" options={view.quick.slots} onPick={send} disabled={sending} />
        </section>
      )}

      <form
        className="flex gap-2 bg-white px-3 pb-4 pt-2"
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
          className="flex-1 rounded-full border border-slate-300 px-4 py-2 text-sm outline-none focus:border-emerald-600"
          placeholder={locked ? "Messages are turned off" : "Type a message"}
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={locked || sending}
          maxLength={1000}
        />
        <button
          type="submit"
          className="rounded-full bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
          disabled={locked || sending || !text.trim()}
        >
          Send
        </button>
      </form>
      {error === "send" && <p className="bg-white px-4 pb-3 text-xs text-red-700">Message not sent. Please try again.</p>}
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
  return (
    <div className="flex items-center gap-2 overflow-x-auto" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          onClick={() => onPick(o.value)}
          disabled={disabled}
          className="shrink-0 rounded-full border border-emerald-700 px-3 py-1 text-xs text-emerald-800 disabled:opacity-50"
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="mx-auto max-w-md p-6">
      <h1 className="text-lg font-semibold">{title}</h1>
      <p className="mt-2 text-sm text-slate-600">{children}</p>
    </main>
  );
}
