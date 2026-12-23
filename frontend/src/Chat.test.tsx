// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import Chat from "./Chat";
import type { ChatView } from "./chatApi";

afterEach(cleanup);

const TOKEN = "t".repeat(43);

const base: ChatView = {
  brand: "SyntheticBrand",
  awb: "…0001",
  language: "hinglish",
  state: "COLLECTING",
  human_owner: false,
  opted_out: false,
  messages: [{ direction: "out", text: "Namaste, kaunsa din theek rahega?", at: "" }],
  quick: {
    languages: [{ value: "English", label: "English" }],
    days: [{ value: "2026-12-23", label: "23 December, Wednesday" }],
    slots: [{ value: "afternoon", label: "afternoon" }],
  },
};

describe("Chat", () => {
  it("shows brand, masked AWB and history", async () => {
    render(<Chat token={TOKEN} api={{ get: async () => base, send: vi.fn() }} />);
    expect(await screen.findByText("SyntheticBrand")).toBeTruthy();
    expect(screen.getByTestId("awb").textContent).toContain("…0001");
    expect(screen.getByText("Namaste, kaunsa din theek rahega?")).toBeTruthy();
  });

  it("sends typed text and renders the server's replies, not a local guess", async () => {
    const send = vi.fn(async (_t: string, text: string, _id: string) => ({
      messages: [{ text: "23 December, Wednesday, morning slot confirm kar doon?" }],
      view: {
        ...base,
        state: "AWAITING_CONFIRMATION",
        messages: [
          ...base.messages,
          { direction: "in" as const, text, at: "" },
          { direction: "out" as const, text: "23 December, Wednesday, morning slot confirm kar doon?", at: "" },
        ],
      },
    }));
    render(<Chat token={TOKEN} api={{ get: async () => base, send }} />);
    fireEvent.change(await screen.findByLabelText("Message"), { target: { value: "Parso subah bhej do." } });
    fireEvent.click(screen.getByText("Send"));
    expect(await screen.findByText("23 December, Wednesday, morning slot confirm kar doon?")).toBeTruthy();
    expect(send.mock.calls[0][1]).toBe("Parso subah bhej do.");
    expect(typeof send.mock.calls[0][2]).toBe("string"); // client message id for dedup
  });

  it("quick buttons send their value", async () => {
    const send = vi.fn(async () => ({ messages: [], view: base }));
    render(<Chat token={TOKEN} api={{ get: async () => base, send }} />);
    fireEvent.click(await screen.findByText("23 December, Wednesday"));
    await waitFor(() => expect(send).toHaveBeenCalled());
    expect((send.mock.calls[0] as unknown[])[1]).toBe("2026-12-23");
  });

  it("disables input after opt-out", async () => {
    render(<Chat token={TOKEN} api={{ get: async () => ({ ...base, opted_out: true }), send: vi.fn() }} />);
    expect(((await screen.findByLabelText("Message")) as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByRole("group", { name: "Day" })).toBeNull();
  });

  it("delivery rider follows the server state and only arrives when VERIFIED", async () => {
    render(<Chat token={TOKEN} api={{ get: async () => base, send: vi.fn() }} />);
    expect((await screen.findByTestId("rider")).dataset.mode).toBe("riding");
    expect(screen.queryByText("Confirmed with the courier")).toBeNull();
    cleanup();
    render(<Chat token={TOKEN} api={{ get: async () => ({ ...base, state: "VERIFIED" }), send: vi.fn() }} />);
    expect((await screen.findByTestId("rider")).dataset.mode).toBe("arrived");
    expect(screen.getByText("Confirmed with the courier")).toBeTruthy();
    cleanup();
    render(<Chat token={TOKEN} api={{ get: async () => ({ ...base, opted_out: true }), send: vi.fn() }} />);
    await screen.findByLabelText("Message");
    expect(screen.queryByTestId("rider")).toBeNull();
  });

  it("explains an expired link", async () => {
    render(
      <Chat token={TOKEN} api={{ get: async () => Promise.reject(new Error("expired")), send: vi.fn() }} />,
    );
    expect(await screen.findByText("Chat link expired")).toBeTruthy();
  });
});
