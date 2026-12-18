import { describe, expect, it } from "vitest";
import {
  evalPctOf,
  evalToneFor,
  replayStateOf,
  successPercentOf,
} from "../components/runs/detail/runDetailModel";
import type { DAGResponse, RunDetail } from "../api/types";

const run = (over: Partial<RunDetail> = {}) =>
  ({
    success_rate: 1,
    step_count: 2,
    inputs: {},
    steps: [],
    ...over,
  }) as unknown as RunDetail;

const dagWith = (inputs: DAGResponse["inputs"]) =>
  ({ name: "w", nodes: [], edges: [], inputs }) as DAGResponse;

describe("successPercentOf", () => {
  it("returns null without recorded steps or a finite rate", () => {
    expect(successPercentOf(run({ step_count: 0 }))).toBeNull();
    expect(successPercentOf(run({ success_rate: Number.NaN }))).toBeNull();
  });
  it("scales a 0..1 rate and passes a >1 rate through", () => {
    expect(successPercentOf(run({ success_rate: 0.25 }))).toBe(25);
    expect(successPercentOf(run({ success_rate: 80 }))).toBe(80);
  });
});

describe("replayStateOf", () => {
  it("is open when the DAG is unknown or inputs are captured", () => {
    expect(replayStateOf(run(), undefined, false, undefined)).toMatchObject({
      blocked: false,
      disabledReason: undefined,
    });
    const dag = dagWith([{ name: "a", required: true }]);
    expect(
      replayStateOf(run({ inputs: { a: 1 } }), dag, false, undefined).blocked
    ).toBe(false);
  });
  it("blocks on missing required inputs and pluralises the reason", () => {
    const dag = dagWith([
      { name: "a", required: true },
      { name: "b", required: true },
      { name: "c", required: true, default: 1 },
    ]);
    const state = replayStateOf(run(), dag, false, undefined);
    expect(state.blocked).toBe(true);
    expect(state.title).toBe(
      "run log has no captured value for required inputs: a, b"
    );
    expect(state.disabledReason).toBe(
      "Replay unavailable: run log has no captured value for required inputs: a, b."
    );
    expect(
      replayStateOf(run(), dagWith([{ name: "a", required: true }]), false, undefined)
        .title
    ).toContain("required input:");
  });
  it("puts the API-down reason ahead of a blocked input", () => {
    const dag = dagWith([{ name: "a", required: true }]);
    expect(replayStateOf(run(), dag, true, "API offline").disabledReason).toBe(
      "API offline"
    );
  });
});

describe("evaluation helpers", () => {
  it("clamps the score and picks a tone at the thresholds", () => {
    expect(evalPctOf(undefined)).toBeNull();
    expect(evalPctOf(150)).toBe(1);
    expect(evalPctOf(-5)).toBe(0);
    expect(evalToneFor(null)).toBe("fail");
    expect(evalToneFor(0.5)).toBe("fail");
    expect(evalToneFor(0.51)).toBe("review");
    expect(evalToneFor(0.75)).toBe("review");
    expect(evalToneFor(0.76)).toBe("pass");
  });
});
