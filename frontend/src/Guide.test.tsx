// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import AboutPage, { hookCommands } from "./Guide";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Reviewer pages", () => {
  it("public page shows no customer data: only the demo-status route is ever called", async () => {
    const fetchSpy = vi.fn(async (_url: string) => new Response(JSON.stringify({ enabled: false }), { status: 200 }));
    vi.stubGlobal("fetch", fetchSpy);
    render(<AboutPage />);
    const rows = screen.getByTestId("coverage").querySelectorAll("tbody tr");
    expect([...rows].map((r) => r.querySelector("td")?.textContent)).toEqual(
      ["Discovery", "Integration", "Agent", "Write-back", "Ops", "Safety", "Engineering", "Bonus"]);
    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    expect(fetchSpy.mock.calls.map((c) => String(c[0]))).toEqual(["/api/demo/status"]);
    expect(screen.queryByTestId("demo-chat")).toBeNull();  // hidden when the deployment has it off
  });

  it("demo chat starts the chosen scenario and links to the real chat", async () => {
    const calls: { url: string; body?: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body as string | undefined });
      return new Response(JSON.stringify(url.endsWith("/status") ? { enabled: true } : { url: "/c/abc" }), { status: 200 });
    }));
    vi.stubGlobal("open", vi.fn(() => null));
    render(<AboutPage />);
    await screen.findByTestId("demo-chat");
    fireEvent.click(screen.getByText("Wrong address"));
    fireEvent.click(screen.getByText("हिंदी"));
    fireEvent.click(screen.getByText("Start chat"));
    const link = await screen.findByTestId("demo-link");
    expect(link.getAttribute("href")).toBe("/c/abc");
    expect(JSON.parse(calls.find((c) => c.url === "/api/demo/chat")!.body!)).toEqual({ scenario: "address", language: "hi" });
  });

  it("demo chat shows the limit message instead of failing silently", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/status")
      ? new Response(JSON.stringify({ enabled: true }), { status: 200 })
      : new Response(JSON.stringify({ error: { code: "too_many", message: "Please try again in an hour." } }), { status: 429 })));
    render(<AboutPage />);
    await screen.findByTestId("demo-chat");
    fireEvent.click(screen.getByText("Start chat"));
    expect((await screen.findByRole("alert")).textContent).toContain("try again in an hour");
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
