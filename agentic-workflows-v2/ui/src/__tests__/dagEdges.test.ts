import { kickbackEdgeIds } from "../lib/dagEdges";
import { describe, expect, it } from "vitest";

describe("kickbackEdgeIds", () => {
  it("matches review/test sources into rework targets only", () => {
    const ids = kickbackEdgeIds([
      { source: "code_review", target: "fix_issues" },
      { source: "write", target: "fix_issues" },
      { source: "run_tests", target: "Developer" },
      { source: "review", target: "summarize" },
    ]);
    expect([...ids]).toEqual([
      "code_review->fix_issues",
      "run_tests->Developer",
    ]);
  });
});
