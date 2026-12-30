/**
 * Shared line-by-line JSON diff helpers used by both the Workflow Editor's
 * Step Test Drawer and the Runs page Trace Diff Drawer.
 */

export interface DiffLine {
  kind: "same" | "added" | "removed";
  text: string;
}

/**
 * Maximum cell budget (`baselineLines * candidateLines`) for the exact LCS
 * matrix. Payloads above this threshold fall back to a simple remove-then-add
 * diff so large step outputs never freeze the browser tab.
 */
export const MAX_LCS_CELLS = 250_000;

/** Format a JSON value stably with 2-space indentation for diffing. */
export function formatJsonForDiff(value: unknown): string {
  return JSON.stringify(value ?? {}, null, 2);
}

/** Compute a simple LCS line-by-line diff between baseline and candidate text. */
export function computeLineDiff(baseline: string, candidate: string): DiffLine[] {
  const a = baseline.split("\n");
  const b = candidate.split("\n");
  const m = a.length;
  const n = b.length;

  // Guard against huge payloads (fallback to simple replace diff)
  if (m * n > MAX_LCS_CELLS) {
    return [
      ...a.map((text): DiffLine => ({ kind: "removed", text })),
      ...b.map((text): DiffLine => ({ kind: "added", text })),
    ];
  }

  const dp: number[][] = Array.from({ length: m + 1 }, () =>
    new Array<number>(n + 1).fill(0)
  );
  const cell = (r: number, c: number): number => dp[r]?.[c] ?? 0;

  for (let i = m - 1; i >= 0; i -= 1) {
    const row = dp[i];
    if (!row) continue;
    for (let j = n - 1; j >= 0; j -= 1) {
      row[j] =
        a[i] === b[j]
          ? cell(i + 1, j + 1) + 1
          : Math.max(cell(i + 1, j), cell(i, j + 1));
    }
  }

  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    const lineA = a[i] ?? "";
    const lineB = b[j] ?? "";
    if (lineA === lineB) {
      lines.push({ kind: "same", text: lineA });
      i += 1;
      j += 1;
    } else if (cell(i + 1, j) >= cell(i, j + 1)) {
      lines.push({ kind: "removed", text: lineA });
      i += 1;
    } else {
      lines.push({ kind: "added", text: lineB });
      j += 1;
    }
  }
  while (i < m) {
    lines.push({ kind: "removed", text: a[i] ?? "" });
    i += 1;
  }
  while (j < n) {
    lines.push({ kind: "added", text: b[j] ?? "" });
    j += 1;
  }
  return lines;
}
