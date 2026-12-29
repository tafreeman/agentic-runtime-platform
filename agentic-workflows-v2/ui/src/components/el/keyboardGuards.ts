import {
  getShortcutMode,
  type ShortcutMode,
} from "../../hooks/useShortcutMode";

/**
 * Pure DOM and shortcut-mode checks that decide whether a global keydown
 * belongs to the page or to whatever currently has focus. Shared by all
 * character shortcut hooks and components.
 */

const TYPING_TAGS = new Set(["input", "textarea", "select"]);

/** Shifted US-layout symbols back to their unshifted base character. */
const SHIFTED_SYMBOL_TO_KEY: Readonly<Record<string, string>> = {
  "!": "1",
  "@": "2",
  "#": "3",
  $: "4",
  "%": "5",
  "^": "6",
  "&": "7",
  "*": "8",
  "(": "9",
  ")": "0",
  "?": "/",
};

/** Elements that handle Enter (or a click) themselves. */
const CONTROL_SELECTOR = [
  "a",
  "button",
  "input",
  "select",
  "textarea",
  "summary",
  '[role="button"]',
  '[role="link"]',
  '[role="tab"]',
  '[role="switch"]',
  '[role="checkbox"]',
  '[role="menuitem"]',
  '[role="option"]',
  '[contenteditable=""]',
  '[contenteditable="true"]',
].join(",");

/** Surfaces that own the keyboard while open; the page behind must stay quiet. */
const OVERLAY_SELECTOR = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="listbox"]',
].join(",");

/** Active modal/menu surfaces mounted in the document that own Escape. */
const OPEN_OVERLAY_SELECTOR = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"][data-state="open"]',
  '[role="listbox"][data-state="open"]',
].join(",");

/** Focus is "nowhere in particular": nothing, <body> or <html>. */
function isPageLevel(el: Element | null): boolean {
  return !el || el === document.body || el === document.documentElement;
}

/** True while the user is typing: input, textarea, select or contenteditable. */
export function isTypingTarget(el: Element | null): boolean {
  if (!el || isPageLevel(el)) return false;
  if (TYPING_TAGS.has(el.tagName.toLowerCase())) return true;
  // jsdom does not implement `isContentEditable`, so read the attribute too.
  const attr = el.getAttribute("contenteditable");
  return (
    (el instanceof HTMLElement && el.isContentEditable === true) ||
    attr === "" ||
    attr === "true" ||
    attr === "plaintext-only"
  );
}

/** True when the element (or an ancestor) is a control that acts on Enter or click. */
export function isControlTarget(el: Element | null): boolean {
  if (!el || isPageLevel(el)) return false;
  return el.closest(CONTROL_SELECTOR) !== null;
}

/** True when the element sits inside an open dialog, menu or listbox. */
export function isInOverlay(el: Element | null): boolean {
  if (!el || isPageLevel(el)) return false;
  return el.closest(OVERLAY_SELECTOR) !== null;
}

/** True when an open modal dialog, alertdialog, menu, or listbox exists in the document. */
export function hasOpenOverlay(root: ParentNode = document): boolean {
  return root.querySelector(OPEN_OVERLAY_SELECTOR) !== null;
}

/**
 * True when an Escape keydown should be handled by an active overlay (or was
 * already prevented) rather than a page-level shortcut.
 */
export function isEscapeBlockedByOverlay(event: KeyboardEvent): boolean {
  if (event.defaultPrevented) return true;
  const focused = document.activeElement;
  const target = event.target instanceof Element ? event.target : null;
  return isInOverlay(focused) || isInOverlay(target) || hasOpenOverlay();
}

/** A key press with Ctrl, Alt or Meta held is a browser or app shortcut, not ours. */
export function hasCommandModifier(event: KeyboardEvent): boolean {
  return event.ctrlKey || event.altKey || event.metaKey;
}

/** True when Alt+Shift is held without Ctrl or Meta (macOS-safe modifier remap). */
function hasRemapModifier(event: KeyboardEvent): boolean {
  return event.altKey && event.shiftKey && !event.ctrlKey && !event.metaKey;
}

/**
 * Resolves the intended base character when Alt+Shift is held.
 * Checks `KeyboardEvent.code` first so macOS Option+Shift dead keys and
 * accented characters still map cleanly to their underlying letter/digit/slash.
 */
function resolveModifiedCharacter(event: KeyboardEvent): string | null {
  const { code } = event;
  if (code) {
    const letterMatch = /^Key([A-Z])$/.exec(code);
    if (letterMatch?.[1]) return letterMatch[1].toLowerCase();
    const digitMatch = /^Digit([0-9])$/.exec(code);
    if (digitMatch?.[1]) return digitMatch[1];
    if (code === "Slash") return "/";
  }

  const shifted = SHIFTED_SYMBOL_TO_KEY[event.key];
  if (shifted) return shifted;
  if (event.key.length === 1) return event.key.toLowerCase();
  return null;
}

/**
 * Shared guard for all global character-key shortcuts (WCAG 2.2 SC 2.1.4).
 *
 * Returns the normalized character key when `event` is eligible to trigger a
 * character shortcut under the active shortcut mode (`single`, `modifier`, or
 * `off`), or `null` when suppressed by mode, typing target, or open overlay.
 */
export function getCharacterShortcutKey(
  event: KeyboardEvent,
  mode: ShortcutMode = getShortcutMode(),
): string | null {
  if (event.defaultPrevented || mode === "off") return null;

  const focused = document.activeElement;
  const target = event.target instanceof Element ? event.target : null;
  if (
    isTypingTarget(focused) ||
    isTypingTarget(target) ||
    isInOverlay(focused) ||
    isInOverlay(target)
  ) {
    return null;
  }

  if (mode === "modifier") {
    if (!hasRemapModifier(event)) return null;
    return resolveModifiedCharacter(event);
  }

  if (hasCommandModifier(event)) return null;
  return event.key.length === 1 ? event.key : null;
}

/**
 * Returns true when `event` matches `expectedKey` under the shared character
 * shortcut guard and active shortcut mode.
 */
export function matchesCharacterShortcut(
  event: KeyboardEvent,
  expectedKey: string,
  options?: { caseInsensitive?: boolean; mode?: ShortcutMode },
): boolean {
  const key = getCharacterShortcutKey(event, options?.mode);
  if (key === null) return false;
  if (options?.caseInsensitive) {
    return key.toLowerCase() === expectedKey.toLowerCase();
  }
  return key === expectedKey;
}
