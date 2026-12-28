// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import Console, { ConversationView, OverviewView } from "./Console";

type Handler = (url: string, init?: RequestInit) => unknown;
let handler: Handler;
const calls: { url: string; init?: RequestInit }[] = [];

beforeEach(() => {
  calls.length = 0;
  window.history.replaceState(null, "", "/");
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const out = handler(url, init) as { status?: number; body: unknown };
    return new Response(JSON.stringify(out.body), { status: out.status ?? 200 });
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const me = { username: "fatima", display_name: "Fatima", role: "admin" };
const conv = {
  conversation_id: "c1", state: "COLLECTING", owner: "bot", opted_out: false, language: "en", version: 1,
  shipment: { brand: "SyntheticBrand", awb: "…0001", reason: "CUSTOMER_NOT_REACHABLE" },
  messages: [{ direction: "out", sender: "bot", kind: "opening.schedule", text: "Hi from SyntheticBrand.", at: "" }],
  timeline: [{ id: 1, conversation_id: "c1", actor: "bot", event_type: "opening.sent", data: {}, at: "" }],
  proposals: [],
  changes: [{ operation_ref: "abcd1234", action: "reattempt", status: "UNKNOWN", approved_fields: { date: "2026-12-22", slot: "evening" },
    proposal_version: 2, confirmed_at: "2026-12-21T04:31:00Z", confirmed_by: "customer", rule_checks: ["not a Sunday"],
    attempts: 1, reconcile_checks: 1, remote_evidence: {}, review_reason: null, resolved_at: null, operator_action: "Check TMS" }],
};

describe("Console", () => {
  it("shows the sign-in form when there is no session and sends the CSRF header", async () => {
    handler = (url) => (url.endsWith("/me") ? { status: 401, body: { error: { code: "unauthenticated", message: "Please sign in." } } }
      : { body: me });
    render(<Console />);
    fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "fatima" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByText("Sign in"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/ops/login")).toBe(true));
    const login = calls.find((c) => c.url === "/api/ops/login")!;
    expect((login.init!.headers as Record<string, string>)["X-Requested-With"]).toBe("recoverai");
    expect(login.init!.credentials).toBe("same-origin");
  });

  it("login page offers the read-only demo login and fills it in with one click", async () => {
    handler = () => ({ status: 401, body: { error: { code: "unauthenticated", message: "Please sign in." } } });
    render(<Console />);
    expect((await screen.findByTestId("demo-login-card")).textContent).toContain("reviewer@123");
    fireEvent.click(screen.getByText("Fill in the demo login"));
    expect((screen.getByLabelText("Username") as HTMLInputElement).value).toBe("reviewer");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("reviewer@123");
  });

  it("header labels which data the desk is looking at", async () => {
    handler = (url) => (url.endsWith("/me") ? { body: { ...me, environment: { tms: "http", model: "gemini", voice: false } } }
      : url.includes("/overview") ? { body: { generated_at: "", suppressed: 0, missing_attempt_time: 0, breakdown: {},
        cards: { eligible: { value: 0, label: "Eligible" } } } } : { body: {} });
    render(<Console />);
    expect((await screen.findByTestId("env")).textContent).toContain("LIVE sandbox TMS");
  });

  it("KPI cards open the underlying queue", async () => {
    handler = () => ({ body: { generated_at: "", suppressed: 0, missing_attempt_time: 0, breakdown: {},
      cards: Object.fromEntries(["eligible", "contacted", "replied", "resolved", "recovery", "verified_rescues",
        "median_resolution_minutes", "nearing", "breached", "unknown", "rto", "outreach_within_30",
        "unresolved_age_minutes", "cost_per_recovery", "cost_per_rescue"].map((k) => [k, { value: k === "verified_rescues" ? null : 3, label: k }])) } });
    const go = vi.fn();
    render(<OverviewView tick={0} go={go} />);
    fireEvent.click(await screen.findByTestId("card-resolved"));
    expect(go).toHaveBeenCalledWith({ view: "queue", filters: { kpi: "resolved" } });
    expect(screen.getByTestId("card-verified_rescues").textContent).toContain("N/A");
  });

  it("UNKNOWN shows Check TMS, offers no fresh write, and takeover enables the reply box", async () => {
    let owner = "bot";
    handler = (url, init) => {
      if (url.endsWith("/takeover") && init?.method === "POST") owner = "operator:fatima";
      if (url.includes("/queue")) return { body: { total: 0, items: [] } };
      return { body: { ...conv, owner } };
    };
    render(<ConversationView id="c1" me={me} tick={0} filters={{}} go={vi.fn()} />);
    expect((await screen.findByTestId("change")).textContent).toContain("Check TMS (no fresh write offered)");
    expect(screen.queryByText(/retry write|resend/i)).toBeNull();
    expect((screen.getByLabelText("Reply") as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("Take over"));
    await waitFor(() => expect(screen.getByTestId("owner").textContent).toBe("Owner: fatima"));
    expect((screen.getByLabelText("Reply") as HTMLInputElement).disabled).toBe(false);
    expect(screen.getByText("Release to bot")).toBeTruthy();
  });

  it("shows who won when a takeover loses the race", async () => {
    handler = (url, init) => {
      if (url.endsWith("/takeover") && init?.method === "POST")
        return { status: 409, body: { error: { code: "already_owned", message: "x", owner: "operator:karan" } } };
      if (url.includes("/queue")) return { body: { total: 0, items: [] } };
      return { body: conv };
    };
    render(<ConversationView id="c1" me={me} tick={0} filters={{}} go={vi.fn()} />);
    fireEvent.click(await screen.findByText("Take over"));
    expect((await screen.findByRole("alert")).textContent).toBe("Already owned by karan");
  });

  it("read-only demo account sees no takeover button and cannot reply", async () => {
    handler = (url) => (url.includes("/queue") ? { body: { total: 0, items: [] } } : { body: conv });
    render(<ConversationView id="c1" me={{ ...me, role: "viewer" }} tick={0} filters={{}} go={vi.fn()} />);
    await screen.findByTestId("change");
    expect(screen.queryByText("Take over")).toBeNull();
    expect((screen.getByLabelText("Reply") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByLabelText("Reply") as HTMLInputElement).placeholder).toContain("Read-only");
  });
});