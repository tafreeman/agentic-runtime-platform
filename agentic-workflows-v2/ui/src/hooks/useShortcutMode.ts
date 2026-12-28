import { useCallback, useSyncExternalStore } from "react";

export type ShortcutMode = "single" | "modifier" | "off";

const STORAGE_KEY = "ui_shortcut_mode";
const DEFAULT_MODE: ShortcutMode = "single";

export const SHORTCUT_MODIFIER_PREFIX = "Alt+Shift";

function isShortcutMode(value: unknown): value is ShortcutMode {
  return value === "single" || value === "modifier" || value === "off";
}

function readStoredMode(): { mode: ShortcutMode; storageReadable: boolean } {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (isShortcutMode(saved)) {
      return { mode: saved, storageReadable: true };
    }
    return { mode: DEFAULT_MODE, storageReadable: true };
  } catch {
    return { mode: DEFAULT_MODE, storageReadable: false };
  }
}

function writeStoredMode(mode: ShortcutMode): boolean {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
    return true;
  } catch {
    /* localStorage unavailable (private mode, restricted iframe, quota, etc.) */
    return false;
  }
}

// One shared value so Sidebar, MobileNav, CommandPalette, and every mounted
// page hook stay in lockstep, matching the useTheme store pattern.
let current: ShortcutMode | null = null;
let storageAvailable = true;
const listeners = new Set<() => void>();

function notify(): void {
  listeners.forEach((listener) => listener());
}

function onStorageEvent(event: StorageEvent): void {
  if (event.key !== STORAGE_KEY && event.key !== null) return;
  const next = isShortcutMode(event.newValue) ? event.newValue : DEFAULT_MODE;
  if (next !== current) {
    current = next;
    notify();
  }
}

export function getShortcutMode(): ShortcutMode {
  if (current === null) {
    const { mode, storageReadable } = readStoredMode();
    storageAvailable = storageReadable;
    current = mode;
  }
  return current;
}

export function subscribeShortcutMode(listener: () => void): () => void {
  if (listeners.size === 0 && typeof globalThis.addEventListener === "function") {
    globalThis.addEventListener("storage", onStorageEvent);
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      if (typeof globalThis.removeEventListener === "function") {
        globalThis.removeEventListener("storage", onStorageEvent);
      }
      // When storage is reachable and no consumers are mounted, drop the cache
      // so the next mount re-reads storage (e.g. after a test clears storage).
      // When storage is unavailable, keep the in-memory preference intact.
      if (storageAvailable) {
        current = null;
      }
    }
  };
}

export function setShortcutMode(next: ShortcutMode): void {
  current = next;
  storageAvailable = writeStoredMode(next);
  notify();
}

export function useShortcutMode(): [ShortcutMode, (mode: ShortcutMode) => void] {
  const mode = useSyncExternalStore(
    subscribeShortcutMode,
    getShortcutMode,
    () => DEFAULT_MODE,
  );
  const setMode = useCallback((next: ShortcutMode) => setShortcutMode(next), []);
  return [mode, setMode];
}

/**
 * Formats an `aria-keyshortcuts` attribute value for one or more character keys
 * under the active shortcut mode. Returns `undefined` when character shortcuts
 * are turned off so the attribute is omitted.
 */
export function formatAriaKeyShortcuts(
  keys: string | readonly string[],
  mode: ShortcutMode,
): string | undefined {
  if (mode === "off") return undefined;
  const list = typeof keys === "string" ? [keys] : keys;
  if (list.length === 0) return undefined;
  if (mode === "modifier") {
    return list.map((key) => `${SHORTCUT_MODIFIER_PREFIX}+${key}`).join(" ");
  }
  return list.join(" ");
}

/**
 * Formats a visual key hint for a single character shortcut under the active
 * shortcut mode, or `null` when character shortcuts are turned off.
 */
export function formatShortcutHint(
  key: string,
  mode: ShortcutMode,
): string | null {
  if (mode === "off") return null;
  if (mode === "modifier") {
    return `${SHORTCUT_MODIFIER_PREFIX}+${key}`;
  }
  return key;
}
