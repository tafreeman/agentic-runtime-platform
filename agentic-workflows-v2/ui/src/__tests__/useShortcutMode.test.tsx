import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  formatAriaKeyShortcuts,
  formatShortcutHint,
  getShortcutMode,
  setShortcutMode,
  useShortcutMode,
  type ShortcutMode,
} from "../hooks/useShortcutMode";
import {
  getCharacterShortcutKey,
  matchesCharacterShortcut,
} from "../components/el/keyboardGuards";

function Probe({ id }: Readonly<{ id: string }>) {
  const [mode, setMode] = useShortcutMode();
  return (
    <div>
      <span data-testid={`mode-${id}`}>{mode}</span>
      <button type="button" onClick={() => setMode("modifier")}>
        {id}:modifier
      </button>
      <button type="button" onClick={() => setMode("off")}>
        {id}:off
      </button>
      <button type="button" onClick={() => setMode("single")}>
        {id}:single
      </button>
    </div>
  );
}

afterEach(() => {
  act(() => setShortcutMode("single"));
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("useShortcutMode", () => {
  it("defaults to single mode, persists to localStorage, and syncs across consumers", () => {
    const { unmount } = render(
      <>
        <Probe id="sidebar" />
        <Probe id="mobile" />
      </>,
    );

    expect(screen.getByTestId("mode-sidebar")).toHaveTextContent("single");
    expect(screen.getByTestId("mode-mobile")).toHaveTextContent("single");

    act(() => screen.getByRole("button", { name: "mobile:modifier" }).click());
    expect(screen.getByTestId("mode-sidebar")).toHaveTextContent("modifier");
    expect(screen.getByTestId("mode-mobile")).toHaveTextContent("modifier");
    expect(localStorage.getItem("ui_shortcut_mode")).toBe("modifier");

    // Simulate reload by unmounting all consumers and re-mounting.
    unmount();
    render(<Probe id="reloaded" />);
    expect(screen.getByTestId("mode-reloaded")).toHaveTextContent("modifier");
  });

  it("falls back cleanly to in-memory state when localStorage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("QuotaExceededError");
    });

    const { unmount } = render(<Probe id="restricted" />);
    expect(screen.getByTestId("mode-restricted")).toHaveTextContent("single");

    act(() => screen.getByRole("button", { name: "restricted:off" }).click());
    expect(screen.getByTestId("mode-restricted")).toHaveTextContent("off");
    expect(getShortcutMode()).toBe("off");

    // Unmounting and remounting keeps the in-memory preference when storage is unavailable.
    unmount();
    render(<Probe id="restricted-again" />);
    expect(screen.getByTestId("mode-restricted-again")).toHaveTextContent("off");
  });

  it("syncs when a storage event updates ui_shortcut_mode from another tab", () => {
    render(<Probe id="tab" />);
    expect(screen.getByTestId("mode-tab")).toHaveTextContent("single");

    act(() => {
      globalThis.dispatchEvent(
        new StorageEvent("storage", {
          key: "ui_shortcut_mode",
          newValue: "off",
        }),
      );
    });
    expect(screen.getByTestId("mode-tab")).toHaveTextContent("off");
  });
});

describe("character shortcut guards", () => {
  it("resolves bare keys in single mode and ignores command modifiers", () => {
    const bare = new KeyboardEvent("keydown", { key: "j" });
    expect(getCharacterShortcutKey(bare, "single")).toBe("j");
    expect(matchesCharacterShortcut(bare, "j", { mode: "single" })).toBe(true);

    const withAlt = new KeyboardEvent("keydown", { key: "j", altKey: true });
    const withCtrl = new KeyboardEvent("keydown", { key: "j", ctrlKey: true });
    const withMeta = new KeyboardEvent("keydown", { key: "j", metaKey: true });
    expect(getCharacterShortcutKey(withAlt, "single")).toBeNull();
    expect(getCharacterShortcutKey(withCtrl, "single")).toBeNull();
    expect(getCharacterShortcutKey(withMeta, "single")).toBeNull();
  });

  it("suppresses all character shortcuts in off mode", () => {
    const bare = new KeyboardEvent("keydown", { key: "j" });
    const mod = new KeyboardEvent("keydown", {
      key: "J",
      code: "KeyJ",
      altKey: true,
      shiftKey: true,
    });
    expect(getCharacterShortcutKey(bare, "off")).toBeNull();
    expect(getCharacterShortcutKey(mod, "off")).toBeNull();
  });

  it("requires Alt+Shift in modifier mode and resolves macOS dead/accented keys via code", () => {
    const bare = new KeyboardEvent("keydown", { key: "j", code: "KeyJ" });
    const altOnly = new KeyboardEvent("keydown", {
      key: "∆",
      code: "KeyJ",
      altKey: true,
    });
    const macOptionShiftLetter = new KeyboardEvent("keydown", {
      key: "Ô",
      code: "KeyJ",
      altKey: true,
      shiftKey: true,
    });
    const macOptionShiftDigit = new KeyboardEvent("keydown", {
      key: "€",
      code: "Digit2",
      altKey: true,
      shiftKey: true,
    });
    const macOptionShiftSlash = new KeyboardEvent("keydown", {
      key: "÷",
      code: "Slash",
      altKey: true,
      shiftKey: true,
    });
    const syntheticShiftedSlash = new KeyboardEvent("keydown", {
      key: "?",
      altKey: true,
      shiftKey: true,
    });

    expect(getCharacterShortcutKey(bare, "modifier")).toBeNull();
    expect(getCharacterShortcutKey(altOnly, "modifier")).toBeNull();
    expect(getCharacterShortcutKey(macOptionShiftLetter, "modifier")).toBe("j");
    expect(getCharacterShortcutKey(macOptionShiftDigit, "modifier")).toBe("2");
    expect(getCharacterShortcutKey(macOptionShiftSlash, "modifier")).toBe("/");
    expect(getCharacterShortcutKey(syntheticShiftedSlash, "modifier")).toBe("/");
  });

  it("formats aria-keyshortcuts and visual hints for every mode", () => {
    const modes: readonly ShortcutMode[] = ["single", "modifier", "off"];
    expect(modes.map((m) => formatAriaKeyShortcuts("/", m))).toEqual([
      "/",
      "Alt+Shift+/",
      undefined,
    ]);
    expect(modes.map((m) => formatAriaKeyShortcuts(["f", "/"], m))).toEqual([
      "f /",
      "Alt+Shift+f Alt+Shift+/",
      undefined,
    ]);
    expect(modes.map((m) => formatShortcutHint("N", m))).toEqual([
      "N",
      "Alt+Shift+N",
      null,
    ]);
  });
});
