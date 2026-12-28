import { useEffect } from "react";
import { getCharacterShortcutKey } from "../components/el/keyboardGuards";

export type HotkeyAction =
  | "new"       // n — trigger "new" action on current page
  | "filter"    // f or / — focus filter input
  | "next"      // j — move selection down
  | "prev"      // k — move selection up
  | "escape";   // Esc — close panel/modal, clear filter

export type HotkeyMap = Partial<Record<HotkeyAction, () => void>>;

/**
 * Binds global keyboard shortcuts and unbinds them on unmount.
 *
 * Character shortcuts (`n`, `f`, `/`, `j`, `k`) respect the shared shortcut
 * preference mode (`single`, `modifier`, or `off`) and are suppressed when a
 * text input or overlay has focus. `Escape` always fires so users can dismiss
 * overlays regardless of input state or shortcut mode.
 *
 * @param handlers - Map of action name to callback.
 */
export function useHotkeys(handlers: HotkeyMap): void {
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent): void {
      // Esc always fires — used to dismiss/clear regardless of input state or shortcut mode.
      if (e.key === "Escape") {
        handlers.escape?.();
        return;
      }

      const key = getCharacterShortcutKey(e);
      if (!key) return;

      switch (key) {
        case "n":
          if (e.altKey && e.shiftKey) e.preventDefault();
          handlers.new?.();
          break;
        case "f":
        case "/":
          e.preventDefault(); // prevent browser find-bar on "/"
          handlers.filter?.();
          break;
        case "j":
          if (e.altKey && e.shiftKey) e.preventDefault();
          handlers.next?.();
          break;
        case "k":
          if (e.altKey && e.shiftKey) e.preventDefault();
          handlers.prev?.();
          break;
      }
    }

    globalThis.addEventListener("keydown", onKeyDown);
    return () => globalThis.removeEventListener("keydown", onKeyDown);
  }, [handlers]);
}
