// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import AboutPage, { hookCommands } from "./Guide";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Reviewer pages", () => {
  it("public page is static: renders the coverage table without calling any API", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    render(<AboutPage />);
    const rows = screen.getByTestId("coverage").querySelectorAll("tbody tr");
    expect([...rows].map((r) => r.querySelector("td")?.textContent)).toEqual(
      ["Discovery", "Integration", "Agent", "Write-back", "Ops", "Safety", "Engineering", "Bonus"]);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("does not grade itself, and states limitations instead of hiding them", () => {
    render(<AboutPage />);
    const table = screen.getByTestId("coverage").textContent ?? "";
    expect(table).toContain("no live call");
    expect(table).not.toMatch(/Partly done|\bDone\b|\bpoints\b|\bpts\b/);
    expect(screen.getByText(/Booked is not delivered/)).toBeTruthy();
  });

  it("hook commands use the exact evaluator contract against this deployment", () => {
    const cmd = hookCommands("https://example.test");
    expect(cmd).toContain("BASE=https://example.test");
    expect(cmd).toContain("$BASE/api/eval/conversations");
    expect(cmd).toContain("$BASE/api/eval/conversations/$CID/messages");
    expect(cmd).toContain('\\"tms_api_key\\"');
  });
});
