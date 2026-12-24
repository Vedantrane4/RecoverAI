// Same-origin console API. The session is an HttpOnly cookie; JavaScript never sees it.
const HEADERS = { Accept: "application/json", "X-Requested-With": "recoverai" };

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public extra: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api/ops${path}`, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? HEADERS : { ...HEADERS, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? `HTTP ${res.status}`, e);
  }
  return data as T;
}

export type Me = {
  username: string; display_name: string; role: string; all_tenants?: boolean;
  environment?: { tms: "fake" | "fake_http" | "http"; model: "fake" | "gemini"; voice: boolean };
};
export type Card = { value: number | null; rate?: number | null; label: string; note?: string; p90?: number | null; denominator?: string; kpi?: string };
export type BreakdownRow = { key: string; eligible: number; contacted: number; replied: number; resolved: number; recovery: number; rto: number; cost: number | null };
export type Overview = { generated_at: string; cards: Record<string, Card>; suppressed: number; missing_attempt_time: number; breakdown: Record<string, BreakdownRow[]> };
export type QueueItem = {
  conversation_id: string; tenant: string; brand: string; awb: string; reason: string; language: string | null;
  state: string; owner: string; opted_out: boolean; attempted_at: string | null; contacted_at: string | null;
  age_minutes: number | null; operation_status: string | null; operation_action: string | null;
  next_action: string; due_at: string | null; priority: number;
};
export type Change = {
  operation_ref: string; action: string; status: string; approved_fields: Record<string, unknown>;
  proposal_version: number; confirmed_at: string | null; confirmed_by: string | null; rule_checks: string[];
  attempts: number; reconcile_checks: number; remote_evidence: Record<string, unknown>; review_reason: string | null;
  resolved_at: string | null; operator_action: string | null;
};
export type TimelineEvent = { id: number; conversation_id: string | null; actor: string; event_type: string; data: Record<string, unknown>; at: string };
export type Conversation = {
  conversation_id: string; state: string; owner: string; opted_out: boolean; language: string | null; version: number;
  shipment: Record<string, string | number | null>;
  messages: { direction: string; sender: string; kind: string; text: string; at: string }[];
  timeline: TimelineEvent[];
  proposals: { version: number; action: string; status: string; fields: Record<string, unknown>; confirmed_at: string | null }[];
  changes: Change[];
};
export type Policy = { tenant_id: string; tenant: string; brand: string; version: number; allowed_actions: string[]; enabled_languages: string[]; tone: string; tones: string[]; support_contact: string | null; locked: string[] };

export type Impact = {
  generated_at: string;
  funnel: { key: string; label: string; value: number | null }[];
  outcomes: Record<"reattempt" | "address" | "prepaid" | "rto", number>;
  verified_recovery_actions: number | null;
  cost: { per_recovery_action_inr: number | null; total_known_inr: number; note: string };
  trust: {
    consent: { writes: number; with_confirmation: number };
    stop: { opted_out: number; receipts: number; messages_after_stop: number; synced_to_tms: number; sync_failed: number };
    writes: { verified: number; retries_same_key: number; unknown_outcomes: number; reconciled: number; open_checks: number | null };
    guardrails: { blocked: number; by_type: Record<string, number> };
    privacy: { model_calls: number; sensitive_redacted: number };
    humans: { takeovers: number; handoffs: number; operator_messages: number };
  };
};

export const api = {
  me: () => call<Me>("GET", "/me"),
  impact: () => call<Impact>("GET", "/impact"),
  login: (username: string, password: string) => call<Me>("POST", "/login", { username, password }),
  logout: () => call("POST", "/logout"),
  overview: () => call<Overview>("GET", "/overview"),
  queue: (filters: Record<string, string>) =>
    call<{ total: number; items: QueueItem[] }>("GET", `/queue?${new URLSearchParams(filters)}`),
  conversation: (id: string) => call<Conversation>("GET", `/conversations/${encodeURIComponent(id)}`),
  takeover: (id: string) => call<{ owner: string }>("POST", `/conversations/${encodeURIComponent(id)}/takeover`),
  release: (id: string) => call<{ owner: string; state: string }>("POST", `/conversations/${encodeURIComponent(id)}/release`),
  reply: (id: string, text: string) => call("POST", `/conversations/${encodeURIComponent(id)}/messages`, { text }),
  policies: () => call<{ policies: Policy[] }>("GET", "/policies"),
  savePolicy: (p: Policy, actions: string[], languages: string[], contact: string | null, tone: string) =>
    call<{ version: number }>("PUT", `/policies/${encodeURIComponent(p.tenant_id)}/${encodeURIComponent(p.brand)}`, {
      allowed_actions: actions, enabled_languages: languages, support_contact: contact, tone,
    }),
};
