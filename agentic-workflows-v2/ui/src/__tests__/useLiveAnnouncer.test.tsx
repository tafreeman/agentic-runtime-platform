import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  LiveAnnouncerProvider,
  useLiveAnnouncer,
} from "../hooks/useLiveAnnouncer";

function Harness() {
  const { announce } = useLiveAnnouncer();
  return (
    <div>
      <button
        type="button"
        onClick={() => announce("Saved draft", { politeness: "polite" })}
      >
        announce-polite
      </button>
      <button
        type="button"
        onClick={() => announce("Validation failed", { politeness: "assertive" })}
      >
        announce-assertive
      </button>
      <button
        type="button"
        onClick={() =>
          announce("10 matches", { politeness: "polite", debounceMs: 300 })
        }
      >
        debounce-10
      </button>
      <button
        type="button"
        onClick={() =>
          announce("2 matches", { politeness: "polite", debounceMs: 300 })
        }
      >
        debounce-2
      </button>
    </div>
  );
}

describe("LiveAnnouncerProvider", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps polite status and assertive alert regions permanently mounted", () => {
    render(
      <LiveAnnouncerProvider>
        <Harness />
      </LiveAnnouncerProvider>
    );

    const polite = screen.getByTestId("live-announcer-polite");
    const assertive = screen.getByTestId("live-announcer-assertive");

    expect(polite).toHaveAttribute("role", "status");
    expect(polite).toHaveAttribute("aria-live", "polite");
    expect(polite).toHaveAttribute("aria-atomic", "true");
    expect(polite.className).toContain("sr-only");

    expect(assertive).toHaveAttribute("role", "alert");
    expect(assertive).toHaveAttribute("aria-live", "assertive");
    expect(assertive).toHaveAttribute("aria-atomic", "true");
    expect(assertive.className).toContain("sr-only");
  });

  it("routes polite and assertive messages to separate channels", () => {
    render(
      <LiveAnnouncerProvider>
        <Harness />
      </LiveAnnouncerProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "announce-polite" }));
    expect(screen.getByTestId("live-announcer-polite")).toHaveTextContent(
      "Saved draft"
    );
    expect(screen.getByTestId("live-announcer-assertive")).toHaveTextContent("");

    fireEvent.click(screen.getByRole("button", { name: "announce-assertive" }));
    expect(screen.getByTestId("live-announcer-assertive")).toHaveTextContent(
      "Validation failed"
    );
    expect(screen.getByTestId("live-announcer-polite")).toHaveTextContent(
      "Saved draft"
    );
  });

  it("debounces rapid polite announcements without blocking assertive alerts", () => {
    render(
      <LiveAnnouncerProvider>
        <Harness />
      </LiveAnnouncerProvider>
    );

    const polite = screen.getByTestId("live-announcer-polite");
    const assertive = screen.getByTestId("live-announcer-assertive");

    fireEvent.click(screen.getByRole("button", { name: "debounce-10" }));
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(polite).toHaveTextContent("");

    // Assertive error announces immediately while polite debounce is pending
    fireEvent.click(screen.getByRole("button", { name: "announce-assertive" }));
    expect(assertive).toHaveTextContent("Validation failed");

    // Second polite update replaces the pending debounced polite message
    fireEvent.click(screen.getByRole("button", { name: "debounce-2" }));
    act(() => {
      vi.advanceTimersByTime(299);
    });
    expect(polite).toHaveTextContent("");

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(polite).toHaveTextContent("2 matches");
  });

  it("clears and re-sets text on consecutive identical announcements", () => {
    render(
      <LiveAnnouncerProvider>
        <Harness />
      </LiveAnnouncerProvider>
    );

    const polite = screen.getByTestId("live-announcer-polite");

    fireEvent.click(screen.getByRole("button", { name: "announce-polite" }));
    expect(polite).toHaveTextContent("Saved draft");

    // Second identical announcement clears synchronously, then restores on next tick
    fireEvent.click(screen.getByRole("button", { name: "announce-polite" }));
    expect(polite).toHaveTextContent("");

    act(() => {
      vi.advanceTimersByTime(0);
    });
    expect(polite).toHaveTextContent("Saved draft");
  });
});
