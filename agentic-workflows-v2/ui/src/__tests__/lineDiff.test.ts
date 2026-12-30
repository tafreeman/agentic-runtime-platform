import { describe, expect, it } from "vitest";
import { computeLineDiff, formatJsonForDiff, MAX_LCS_CELLS } from "../lib/lineDiff";

describe("lineDiff", () => {
  it("formats JSON values with 2-space indentation and defaults nullish to empty object", () => {
    expect(formatJsonForDiff({ a: 1, b: [2] })).toBe('{\n  "a": 1,\n  "b": [\n    2\n  ]\n}');
    expect(formatJsonForDiff(null)).toBe("{}");
    expect(formatJsonForDiff(undefined)).toBe("{}");
  });

  it("computes an LCS line diff with same, removed, and added lines", () => {
    const baseline = '{\n  "severity": "low",\n  "score": 0.72\n}';
    const candidate = '{\n  "severity": "medium",\n  "score": 0.94\n}';
    const diff = computeLineDiff(baseline, candidate);

    expect(diff[0]).toEqual({ kind: "same", text: "{" });
    expect(diff).toContainEqual({ kind: "removed", text: '  "severity": "low",' });
    expect(diff).toContainEqual({ kind: "added", text: '  "severity": "medium",' });
    expect(diff).toContainEqual({ kind: "removed", text: '  "score": 0.72' });
    expect(diff).toContainEqual({ kind: "added", text: '  "score": 0.94' });
    expect(diff.at(-1)).toEqual({ kind: "same", text: "}" });
  });

  it("falls back to simple replace diff when m * n exceeds the 250,000-cell guard", () => {
    expect(MAX_LCS_CELLS).toBe(250_000);
    // 501 * 501 = 251,001 > 250,000
    const a = Array.from({ length: 501 }, (_, i) => `line-${i}`).join("\n");
    const b = Array.from({ length: 501 }, (_, i) => `line-${i}`).join("\n");

    const diff = computeLineDiff(a, b);
    expect(diff).toHaveLength(1002);
    expect(diff.slice(0, 501).every((line) => line.kind === "removed")).toBe(true);
    expect(diff.slice(501).every((line) => line.kind === "added")).toBe(true);
  });
});
