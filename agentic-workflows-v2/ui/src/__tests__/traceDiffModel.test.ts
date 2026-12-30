import { describe, expect, it } from "vitest";
import type { RunDetail, StepResult } from "../api/types";
import {
  computeRunTraceDiff,
  detectForkRelation,
  formatDurationDelta,
  formatDurationMs,
  formatTier,
  formatTokens,
  formatTokensDelta,
} from "../components/runs/traceDiffModel";

function makeStep(overrides: Partial<StepResult> = {}): StepResult {
  return {
    step_name: "fetch_context",
    status: "success",
    duration_ms: 400,
    model_used: "gpt-4o-mini",
    tier: 1,
    tokens_used: 500,
    input: { query: "hello" },
    output: { ok: true },
    error: null,
    ...overrides,
  };
}

function makeRun(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    run_id: "run_parent",
    workflow_name: "code_review_pipeline",
    status: "success",
    success_rate: 1,
    total_duration_ms: 3800,
    step_count: 2,
    failed_step_count: 0,
    start_time: "2026-01-01T00:00:00Z",
    end_time: "2026-01-01T00:00:03Z",
    steps: [
      makeStep({ step_name: "fetch_context", duration_ms: 420, tokens_used: 600 }),
      makeStep({
        step_name: "analyze_diff",
        duration_ms: 1900,
        tokens_used: 2400,
        output: { severity: "low" },
      }),
    ],
    extra: {},
    ...overrides,
  };
}

describe("traceDiffModel", () => {
  it("computes run-level deltas, aligns steps by step_name, and detects fork points", () => {
    const parent = makeRun({
      run_id: "run_8a4f2c",
      total_duration_ms: 3800,
      step_count: 2,
      failed_step_count: 0,
    });
    const forked = makeRun({
      run_id: "run_9b1e7d",
      total_duration_ms: 5100,
      step_count: 3,
      failed_step_count: 1,
      extra: {
        forked_from_run: "run_8a4f2c",
        forked_from_step: "analyze_diff",
      },
      steps: [
        makeStep({ step_name: "fetch_context", duration_ms: 415, tokens_used: 600 }),
        makeStep({
          step_name: "analyze_diff",
          model_used: "claude-3-5-sonnet",
          tier: 2,
          duration_ms: 3200,
          tokens_used: 4150,
          output: { severity: "medium" },
        }),
        makeStep({
          step_name: "extra_verify",
          status: "failed",
          duration_ms: 500,
          tokens_used: 250,
          error: "timeout",
        }),
      ],
    });

    const diff = computeRunTraceDiff(parent, forked);

    expect(diff.forkRelation).toEqual({
      roleA: "parent",
      roleB: "fork at analyze_diff",
      forkStep: "analyze_diff",
    });

    expect(diff.summary).toMatchObject({
      statusA: "success",
      statusB: "success",
      durationMsA: 3800,
      durationMsB: 5100,
      durationDeltaMs: 1300,
      tokensA: 3000,
      tokensB: 5000,
      tokensDelta: 2000,
      stepCountA: 2,
      stepCountB: 3,
      failedStepCountA: 0,
      failedStepCountB: 1,
      changedStepCount: 2,
    });

    expect(diff.steps).toHaveLength(3);
    // fetch_context: unchanged payload/model/status (duration alone doesn't mark changed)
    expect(diff.steps[0]).toMatchObject({
      stepName: "fetch_context",
      presence: "both",
      hasChanges: false,
      durationDeltaMs: -5,
      tokensDelta: 0,
      isForkPoint: false,
    });
    // analyze_diff: changed model, tier, output, and marked as fork point
    expect(diff.steps[1]).toMatchObject({
      stepName: "analyze_diff",
      presence: "both",
      modelChanged: true,
      tierChanged: true,
      outputChanged: true,
      hasChanges: true,
      durationDeltaMs: 1300,
      tokensDelta: 1750,
      isForkPoint: true,
    });
    // extra_verify: only in B
    expect(diff.steps[2]).toMatchObject({
      stepName: "extra_verify",
      presence: "only_b",
      stepA: null,
      hasChanges: true,
      errorChanged: true,
    });
  });

  it("handles steps present only in Run A and reverses fork relation when swapped", () => {
    const parent = makeRun({
      run_id: "run_parent.json",
      steps: [
        makeStep({ step_name: "step_only_in_parent" }),
      ],
    });
    const child = makeRun({
      run_id: "run_child",
      extra: { parent_run_id: "run_parent", forked_from_step: "step_only_in_parent" },
      steps: [],
    });

    const swappedRelation = detectForkRelation(child, parent);
    expect(swappedRelation).toEqual({
      roleA: "fork at step_only_in_parent",
      roleB: "parent",
      forkStep: "step_only_in_parent",
    });

    const diff = computeRunTraceDiff(parent, child);
    expect(diff.steps[0]).toMatchObject({
      stepName: "step_only_in_parent",
      presence: "only_a",
      stepB: null,
      hasChanges: true,
    });
  });

  it("formats durations, deltas, tokens, and tiers cleanly", () => {
    expect(formatDurationMs(null)).toBe("—");
    expect(formatDurationMs(420)).toBe("420ms");
    expect(formatDurationMs(3800)).toBe("3.8s");
    expect(formatDurationMs(125_000)).toBe("2m 5s");

    expect(formatDurationDelta(null)).toBeNull();
    expect(formatDurationDelta(0)).toBe("0ms");
    expect(formatDurationDelta(1300)).toBe("+1.3s");
    expect(formatDurationDelta(-240)).toBe("-240ms");

    expect(formatTokens(null)).toBe("—");
    expect(formatTokens(4120)).toBe("4,120");
    expect(formatTokensDelta(null)).toBeNull();
    expect(formatTokensDelta(0)).toBe("0");
    expect(formatTokensDelta(1770)).toBe("+1,770");
    expect(formatTokensDelta(-50)).toBe("-50");

    expect(formatTier(null)).toBeNull();
    expect(formatTier(2)).toBe("T2");
  });
});
