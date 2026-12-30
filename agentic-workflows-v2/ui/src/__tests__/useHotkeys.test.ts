import { renderHook } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { useHotkeys } from "../hooks/useHotkeys";
import { setShortcutMode } from "../hooks/useShortcutMode";

function fireKey(key: string, options: Partial<KeyboardEventInit> = {}) {
  globalThis.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, ...options }));
}

describe("useHotkeys", () => {
  beforeEach(() => {
    setShortcutMode("single");
    // Ensure no active input between tests
    (document.activeElement as HTMLElement | null)?.blur?.();
  });

  afterEach(() => {
    setShortcutMode("single");
    localStorage.clear();
  });

  it("calls filter handler on 'f'", () => {
    const filter = vi.fn();
    renderHook(() => useHotkeys({ filter }));
    fireKey("f");
    expect(filter).toHaveBeenCalledOnce();
  });

  it("calls filter handler on '/'", () => {
    const filter = vi.fn();
    renderHook(() => useHotkeys({ filter }));
    fireKey("/");
    expect(filter).toHaveBeenCalledOnce();
  });

  it("calls new handler on 'n'", () => {
    const newFn = vi.fn();
    renderHook(() => useHotkeys({ new: newFn }));
    fireKey("n");
    expect(newFn).toHaveBeenCalledOnce();
  });

  it("calls next handler on 'j'", () => {
    const next = vi.fn();
    renderHook(() => useHotkeys({ next }));
    fireKey("j");
    expect(next).toHaveBeenCalledOnce();
  });

  it("calls prev handler on 'k'", () => {
    const prev = vi.fn();
    renderHook(() => useHotkeys({ prev }));
    fireKey("k");
    expect(prev).toHaveBeenCalledOnce();
  });

  it("calls escape handler on Escape", () => {
    const escape = vi.fn();
    renderHook(() => useHotkeys({ escape }));
    fireKey("Escape");
    expect(escape).toHaveBeenCalledOnce();
  });

  it("does NOT fire hotkeys when input has focus", () => {
    const filter = vi.fn();
    const input = document.createElement("input");
    document.body.appendChild(input);
    input.focus();

    renderHook(() => useHotkeys({ filter }));
    fireKey("f");
    expect(filter).not.toHaveBeenCalled();

    input.remove();
  });

  it("DOES fire Escape even when input has focus", () => {
    const escape = vi.fn();
    const input = document.createElement("input");
    document.body.appendChild(input);
    input.focus();

    renderHook(() => useHotkeys({ escape }));
    fireKey("Escape");
    expect(escape).toHaveBeenCalledOnce();

    input.remove();
  });

  it("does NOT fire hotkeys when modifier keys are held", () => {
    const filter = vi.fn();
    renderHook(() => useHotkeys({ filter }));
    fireKey("f", { ctrlKey: true });
    fireKey("f", { metaKey: true });
    expect(filter).not.toHaveBeenCalled();
  });

  it("unbinds listener on unmount", () => {
    const filter = vi.fn();
    const { unmount } = renderHook(() => useHotkeys({ filter }));
    unmount();
    fireKey("f");
    expect(filter).not.toHaveBeenCalled();
  });

  it("blocks n, f, /, j, k when shortcuts are off while keeping Escape active", () => {
    setShortcutMode("off");
    const newFn = vi.fn();
    const filter = vi.fn();
    const next = vi.fn();
    const prev = vi.fn();
    const escape = vi.fn();
    renderHook(() => useHotkeys({ new: newFn, filter, next, prev, escape }));

    for (const key of ["n", "f", "/", "j", "k"]) {
      fireKey(key);
    }
    expect(newFn).not.toHaveBeenCalled();
    expect(filter).not.toHaveBeenCalled();
    expect(next).not.toHaveBeenCalled();
    expect(prev).not.toHaveBeenCalled();

    fireKey("Escape");
    expect(escape).toHaveBeenCalledOnce();
  });

  it("requires Alt+Shift in modifier mode and ignores bare character keys", () => {
    setShortcutMode("modifier");
    const newFn = vi.fn();
    const filter = vi.fn();
    const next = vi.fn();
    const prev = vi.fn();
    const escape = vi.fn();
    renderHook(() => useHotkeys({ new: newFn, filter, next, prev, escape }));

    for (const key of ["n", "f", "/", "j", "k"]) {
      fireKey(key);
    }
    expect(newFn).not.toHaveBeenCalled();
    expect(filter).not.toHaveBeenCalled();
    expect(next).not.toHaveBeenCalled();
    expect(prev).not.toHaveBeenCalled();

    fireKey("N", { code: "KeyN", altKey: true, shiftKey: true });
    fireKey("F", { code: "KeyF", altKey: true, shiftKey: true });
    fireKey("?", { code: "Slash", altKey: true, shiftKey: true });
    fireKey("J", { code: "KeyJ", altKey: true, shiftKey: true });
    fireKey("K", { code: "KeyK", altKey: true, shiftKey: true });
    fireKey("Escape");

    expect(newFn).toHaveBeenCalledOnce();
    expect(filter).toHaveBeenCalledTimes(2);
    expect(next).toHaveBeenCalledOnce();
    expect(prev).toHaveBeenCalledOnce();
    expect(escape).toHaveBeenCalledOnce();
  });

  it("ignores Escape when event.defaultPrevented is true", () => {
    const escape = vi.fn();
    renderHook(() => useHotkeys({ escape }));

    const ev = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    });
    ev.preventDefault();
    globalThis.dispatchEvent(ev);

    expect(escape).not.toHaveBeenCalled();
  });

  it.each(["dialog", "alertdialog", "menu", "listbox"] as const)(
    "ignores Escape when focus sits inside a %s overlay",
    (role) => {
      const escape = vi.fn();
      const overlay = document.createElement("div");
      overlay.setAttribute("role", role);
      const btn = document.createElement("button");
      overlay.appendChild(btn);
      document.body.appendChild(overlay);
      btn.focus();

      renderHook(() => useHotkeys({ escape }));
      btn.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      );

      expect(escape).not.toHaveBeenCalled();
      overlay.remove();
    },
  );

  it.each(["dialog", "alertdialog"] as const)(
    "ignores Escape when an open %s exists in the document even if focus is on body",
    (role) => {
      const escape = vi.fn();
      const overlay = document.createElement("div");
      overlay.setAttribute("role", role);
      document.body.appendChild(overlay);
      (document.activeElement as HTMLElement | null)?.blur?.();

      renderHook(() => useHotkeys({ escape }));
      fireKey("Escape");

      expect(escape).not.toHaveBeenCalled();
      overlay.remove();
    },
  );
});
