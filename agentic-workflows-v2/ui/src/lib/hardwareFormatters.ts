import type { LocalAccelerator } from "../api/types";

/**
 * Formats detected hardware accelerators into a compact display summary
 * (e.g. `"GPU RTX 4090 · 24GB / NPU Apple Neural Engine"`).
 * Returns `null` when no accelerators are present so callers can supply
 * their own empty or loading fallback.
 */
export function formatAccelerators(
  accelerators: readonly LocalAccelerator[],
): string | null {
  if (accelerators.length === 0) return null;
  return accelerators
    .map(
      (item) =>
        `${item.kind.toUpperCase()} ${item.name}${
          item.memory_gb ? ` · ${item.memory_gb}GB` : ""
        }`,
    )
    .join(" / ");
}
