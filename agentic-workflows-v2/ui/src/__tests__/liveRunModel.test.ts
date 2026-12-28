import { describe, expect, it } from "vitest";
import {
  countFinishedSteps,
  earliestStartMs,
  findRunningStep,
  formatElapsed,
  inferWorkflowName,
  isActiveStatus,
  runMetaParts,
  terminalRecordStatus,
} from "../pages/live/liveRunModel";
import type { DAGResponse } from "../api/types";
import type { StepState } from "../hooks/useWorkflowStream";

const steps = (entries: Array<[string, Partial<StepState>]>) =>
  new Map(entries.map(([k, v]) => [k, { status: "pending", ...v } as StepState]));

describe("liveRunModel", () => {
  it("formats elapsed time and clamps negatives to zero", () => {
    expect(formatElapsed(65_000)).toBe("1:05");
    expect(formatElapsed(-5_000)).toBe("0:00");
  });

  it("maps record statuses to terminal stream statuses", () => {
    expect(terminalRecordStatus(" Success ")).toBe("completed");
    expect(terminalRecordStatus("ok")).toBe("completed");
    expect(terminalRecordStatus("completed")).toBe("completed");
    expect(terminalRecordStatus("ERROR")).toBe("failed");
    expect(terminalRecordStatus("cancelled")).toBe("cancelled");
    expect(terminalRecordStatus("CANCELED")).toBe("cancelled");
    expect(terminalRecordStatus("running")).toBeNull();
    expect(terminalRecordStatus(undefined)).toBeNull();
  });

  it("infers the workflow name by stripping the id suffix", () => {
    expect(inferWorkflowName("code_review-ab12cd34")).toBe("code_review");
    expect(inferWorkflowName("a-b-c")).toBe("a-b");
    expect(inferWorkflowName("nodash")).toBeUndefined();
    expect(inferWorkflowName("-lead")).toBeUndefined();
    expect(inferWorkflowName(undefined)).toBeUndefined();
  });

  it("knows which stream statuses are active", () => {
    expect(isActiveStatus("connecting")).toBe(true);
    expect(isActiveStatus("evaluating")).toBe(true);
    expect(isActiveStatus("completed")).toBe(false);
    expect(isActiveStatus("cancelled")).toBe(false);
    expect(isActiveStatus("error")).toBe(false);
  });

  it("derives step counters from the step states", () => {
    const s = steps([
      ["a", { status: "success" }],
      ["b", { status: "running" }],
      ["c", { status: "skipped" }],
    ]);
    expect(countFinishedSteps(s)).toBe(2);
    expect(findRunningStep(s)).toBe("b");
    expect(findRunningStep(new Map())).toBeNull();
  });

  it("finds the earliest valid start time", () => {
    const s = steps([
      ["a", { startTime: "2026-01-01T00:00:10Z" }],
      ["b", { startTime: "garbage" }],
      ["c", { startTime: "2026-01-01T00:00:05Z" }],
      ["d", {}],
    ]);
    expect(earliestStartMs(s)).toBe(Date.parse("2026-01-01T00:00:05Z"));
    expect(earliestStartMs(new Map())).toBeNull();
  });

  it("builds subtitle parts only from non-blank pattern and engine", () => {
    expect(runMetaParts(undefined)).toEqual([]);
    expect(
      runMetaParts({ pattern: " ", engine: "native" } as unknown as DAGResponse)
    ).toEqual(["native engine"]);
  });
});
