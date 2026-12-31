import { describe, expect, it } from "vitest";
import {
  annotateLineNumbers,
  computeLineDiff,
  foldUnchangedLines,
  formatJsonForDiff,
  MAX_LCS_CELLS,
} from "../lib/lineDiff";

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

  it("annotates 1-based baseline and candidate line numbers", () => {
    const diff = computeLineDiff("a\nb\nc", "a\nB\nc\nd");
    const numbered = annotateLineNumbers(diff);
    expect(numbered).toEqual([
      { kind: "same", text: "a", lineA: 1, lineB: 1 },
      { kind: "removed", text: "b", lineA: 2, lineB: null },
      { kind: "added", text: "B", lineA: null, lineB: 2 },
      { kind: "same", text: "c", lineA: 3, lineB: 3 },
      { kind: "added", text: "d", lineA: null, lineB: 4 },
    ]);
  });

  it("folds unchanged regions outside 3 context lines around changes", () => {
    // 6 unchanged lines between two changes -> no fold (3 after first + 3 before second).
    const sixBetweenA = ["c1-old", "u1", "u2", "u3", "u4", "u5", "u6", "c2-old"].join("\n");
    const sixBetweenB = ["c1-new", "u1", "u2", "u3", "u4", "u5", "u6", "c2-new"].join("\n");
    const sixSegments = foldUnchangedLines(
      annotateLineNumbers(computeLineDiff(sixBetweenA, sixBetweenB)),
    );
    expect(sixSegments.every((s) => s.kind === "lines")).toBe(true);

    // 7 unchanged lines between two changes -> middle 1 line is folded.
    const sevenBetweenA = ["c1-old", "u1", "u2", "u3", "u4", "u5", "u6", "u7", "c2-old"].join("\n");
    const sevenBetweenB = ["c1-new", "u1", "u2", "u3", "u4", "u5", "u6", "u7", "c2-new"].join("\n");
    const sevenSegments = foldUnchangedLines(
      annotateLineNumbers(computeLineDiff(sevenBetweenA, sevenBetweenB)),
    );
    expect(sevenSegments.map((s) => s.kind)).toEqual(["lines", "fold", "lines"]);
    expect(sevenSegments[1]!.lines.map((l) => l.text)).toEqual(["u4"]);

    // Identical input returns a single lines segment with no folds.
    const sameSegments = foldUnchangedLines(annotateLineNumbers(computeLineDiff("x\ny\nz", "x\ny\nz")));
    expect(sameSegments).toHaveLength(1);
    expect(sameSegments[0]!.kind).toBe("lines");
  });
});
