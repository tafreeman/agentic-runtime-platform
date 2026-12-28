import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useGoNav } from "../hooks/useGoNav";
import { setShortcutMode } from "../hooks/useShortcutMode";

function GoNavHarness() {
  useGoNav();
  const location = useLocation();
  return <div data-testid="path">{location.pathname + location.search}</div>;
}

function fireKey(key: string, options: Partial<KeyboardEventInit> = {}) {
  act(() => {
    globalThis.dispatchEvent(
      new KeyboardEvent("keydown", { key, bubbles: true, ...options }),
    );
  });
}

describe("useGoNav", () => {
  beforeEach(() => {
    setShortcutMode("single");
    (document.activeElement as HTMLElement | null)?.blur?.();
  });

  afterEach(() => {
    setShortcutMode("single");
    localStorage.clear();
  });

  it("navigates on g-chords in single mode", () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <GoNavHarness />
      </MemoryRouter>,
    );
    expect(screen.getByTestId("path")).toHaveTextContent("/");

    fireKey("g");
    fireKey("r");
    expect(screen.getByTestId("path")).toHaveTextContent("/runs");

    fireKey("g");
    fireKey("w");
    expect(screen.getByTestId("path")).toHaveTextContent("/workflows");
  });

  it("blocks g-chords when shortcuts are off", () => {
    setShortcutMode("off");
    render(
      <MemoryRouter initialEntries={["/"]}>
        <GoNavHarness />
      </MemoryRouter>,
    );

    fireKey("g");
    fireKey("r");
    fireKey("G", { code: "KeyG", altKey: true, shiftKey: true });
    fireKey("R", { code: "KeyR", altKey: true, shiftKey: true });
    expect(screen.getByTestId("path")).toHaveTextContent("/");
  });

  it("requires Alt+Shift for g-chords in modifier mode and ignores bare keys", () => {
    setShortcutMode("modifier");
    render(
      <MemoryRouter initialEntries={["/"]}>
        <GoNavHarness />
      </MemoryRouter>,
    );

    // Bare keys are ignored.
    fireKey("g");
    fireKey("r");
    expect(screen.getByTestId("path")).toHaveTextContent("/");

    // Arming with Alt+Shift+g followed by bare r does not navigate.
    fireKey("G", { code: "KeyG", altKey: true, shiftKey: true });
    fireKey("r");
    expect(screen.getByTestId("path")).toHaveTextContent("/");

    // Alt+Shift+g followed by Alt+Shift+r navigates.
    fireKey("G", { code: "KeyG", altKey: true, shiftKey: true });
    fireKey("R", { code: "KeyR", altKey: true, shiftKey: true });
    expect(screen.getByTestId("path")).toHaveTextContent("/runs");
  });

  it("suppresses g-chords inside typing targets and open overlays", () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <textarea aria-label="Notes" />
        <div role="dialog" tabIndex={-1} data-testid="dlg" />
        <GoNavHarness />
      </MemoryRouter>,
    );

    screen.getByLabelText("Notes").focus();
    fireKey("g");
    fireKey("r");
    expect(screen.getByTestId("path")).toHaveTextContent("/");

    screen.getByTestId("dlg").focus();
    fireKey("g");
    fireKey("r");
    expect(screen.getByTestId("path")).toHaveTextContent("/");
  });
});
