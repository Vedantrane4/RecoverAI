// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ImpactView from "./Impact";

const impact = {
  generated_at: "",
  funnel: [
    { key: "eligible", label: "Failed deliveries (NDRs)", value: 10 },
    { key: "contacted", label: "Contacted", value: 8 },
    { key: "replied", label: "Replied", value: 6 },
    { key: "resolved", label: "Resolved and verified in TMS", value: 4 },
    { key: "recovery", label: "Recovery booked in TMS (not yet delivered)", value: 3 },
  ],
  outcomes: { reattempt: 2, address: 1, prepaid: 0, rto: 1 },
  verified_recovery_actions: 3,
  cost: { per_recovery_action_inr: 0.02, total_known_inr: 0.06, note: "Model cost from recorded token counts." },
  trust: {
    consent: { writes: 4, with_confirmation: 4 },
    stop: { opted_out: 1, receipts: 1, messages_after_stop: 0, synced_to_tms: 1, sync_failed: 0 },
    writes: { verified: 4, retries_same_key: 1, unknown_outcomes: 1, reconciled: 1, open_checks: 0 },
    guardrails: { blocked: 2, by_type: { "date.rejected": 2 } },
    privacy: { model_calls: 3, sensitive_redacted: 0 },
    humans: { takeovers: 1, handoffs: 2, operator_messages: 1 },
  },
};

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(impact), { status: 200 })));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Impact & trust", () => {
  it("shows the server's counts and marks the safety checks", async () => {
    render(<ImpactView tick={0} />);
    expect((await screen.findByTestId("funnel-eligible")).dataset.value).toBe("10");
    expect(screen.getByTestId("funnel-recovery").dataset.value).toBe("3");
    expect(screen.getByTestId("outcome-rto").dataset.value).toBe("1");
    expect(screen.getByTestId("trust-consent").dataset.ok).toBe("true");
    expect(screen.getByTestId("trust-stop").dataset.ok).toBe("true");
    expect(screen.getByTestId("stop-after").dataset.value).toBe("0");
    expect(screen.getByTestId("trust-guardrails").dataset.ok).toBe("info");
    expect(screen.getByTestId("cost-per-recovery").textContent).toBe("₹0.02");
  });

  it("flags a broken guarantee instead of hiding it", async () => {
    const bad = { ...impact, trust: { ...impact.trust, consent: { writes: 4, with_confirmation: 3 },
      stop: { ...impact.trust.stop, messages_after_stop: 1 } } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(bad), { status: 200 })));
    render(<ImpactView tick={0} />);
    expect((await screen.findByTestId("trust-consent")).dataset.ok).toBe("false");
    expect(screen.getByTestId("trust-stop").dataset.ok).toBe("false");
  });

  it("savings appear only after the operator enters a return cost", async () => {
    render(<ImpactView tick={0} />);
    expect((await screen.findByTestId("savings")).textContent).toContain("Enter a value");
    fireEvent.change(screen.getByLabelText("Average cost of one return"), { target: { value: "150" } });
    expect(screen.getByTestId("savings").textContent).toBe("₹450");
    expect(localStorage.getItem("recoverai.rto_cost_inr")).toBe("150");
  });
});
