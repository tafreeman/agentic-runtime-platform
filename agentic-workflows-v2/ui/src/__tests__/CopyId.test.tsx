import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CopyId from "../components/common/CopyId";
import { LiveAnnouncerProvider } from "../hooks/useLiveAnnouncer";

describe("CopyId live announcements", () => {
  const writeText = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    writeText.mockReset();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("announces copy confirmation and re-announces on repeated consecutive clicks", () => {
    render(
      <LiveAnnouncerProvider>
        <CopyId text="run-abc-123" />
      </LiveAnnouncerProvider>
    );

    const button = screen.getByRole("button", { name: "run-abc-123" });
    const polite = screen.getByTestId("live-announcer-polite");

    fireEvent.click(button);
    expect(writeText).toHaveBeenCalledWith("run-abc-123");
    expect(polite).toHaveTextContent("Copied run-abc-123");

    // Clicking the same CopyId a second time clears and re-sets the announcement
    fireEvent.click(button);
    expect(polite).toHaveTextContent("");

    act(() => {
      vi.advanceTimersByTime(0);
    });
    expect(polite).toHaveTextContent("Copied run-abc-123");
  });
});
