// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import AboutPage from "./Guide";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Project guide", () => {
  it("is static: renders the coverage table without calling any API", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    render(<AboutPage />);
    const rows = screen.getByTestId("coverage").querySelectorAll("tbody tr");
    expect([...rows].map((r) => r.querySelector("td")?.textContent)).toEqual(
      ["Discovery", "Integration", "Agent", "Write-back", "Ops", "Safety", "Engineering", "Bonus"]);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("states pending work and limitations instead of hiding them", () => {
    render(<AboutPage />);
    const table = screen.getByTestId("coverage").textContent ?? "";
    expect(table).toContain("Public deployment of the evaluator hooks is still to do");
    expect(table).toContain("live call not run");
    expect(screen.getByText(/Booked is not delivered/)).toBeTruthy();
  });
});
