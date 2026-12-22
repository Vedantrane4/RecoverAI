export type ChatMessage = { direction: "in" | "out"; text: string; at: string };
export type Option = { value: string; label: string };
export type ChatView = {
  brand: string;
  awb: string;
  language: string | null;
  state: string;
  human_owner: boolean;
  opted_out: boolean;
  messages: ChatMessage[];
  quick: { languages: Option[]; days: Option[]; slots: Option[] };
};

// Same-origin only; the link token is the only credential the browser ever holds.
export async function getChat(token: string, f: typeof fetch = fetch): Promise<ChatView> {
  const res = await f(`/api/chat/${encodeURIComponent(token)}`, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(res.status === 404 ? "expired" : `chat ${res.status}`);
  return (await res.json()) as ChatView;
}

export async function sendChat(
  token: string,
  text: string,
  clientMessageId: string,
  f: typeof fetch = fetch,
): Promise<{ messages: { text: string }[]; view: ChatView }> {
  const res = await f(`/api/chat/${encodeURIComponent(token)}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ text, client_message_id: clientMessageId }),
  });
  if (!res.ok) throw new Error(res.status === 404 ? "expired" : `send ${res.status}`);
  return await res.json();
}
