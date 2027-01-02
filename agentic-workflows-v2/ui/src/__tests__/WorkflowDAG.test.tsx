import { describe, expect, it } from "vitest";
import { computeEffectiveStepStates } from "../components/dag/WorkflowDAG";
import type { DAGNodeModel, StepStatus } from "../api/types";

const NODES: DAGNodeModel[] = [
  { id: "plan", agent: "planner", description: "", depends_on: [], tier: null },
  {
    id: "review",
    agent: "reviewer",
    description: "",
    depends_on: ["plan"],
    tier: null,
  },
  {
    id: "summarize",
    agent: "writer",
    description: "",
    depends_on: ["plan"],
    tier: null,
  },
];

describe("computeEffectiveStepStates", () => {
  it("optimistically marks downstream pending nodes as running while workflow is active", () => {
    const stepStates = new Map<string, { status: StepStatus }>([
      ["plan", { status: "success" }],
      ["review", { status: "running" }],
    ]);

    const eff = computeEffectiveStepStates(stepStates, NODES, false);
    expect(eff.get("plan")?.status).toBe("success");
    expect(eff.get("review")?.status).toBe("running");
    expect(eff.get("summarize")?.status).toBe("running");
  });

  it("does not optimistically mark downstream pending nodes as running when workflowTerminal is true", () => {
    const stepStates = new Map<string, { status: StepStatus }>([
      ["plan", { status: "success" }],
      // Even if a running step were still present before reconciliation,
      // terminal workflow state must halt optimistic promotion.
      ["review", { status: "running" }],
    ]);

    const eff = computeEffectiveStepStates(stepStates, NODES, true);
    expect(eff.get("plan")?.status).toBe("success");
    expect(eff.get("review")?.status).toBe("running");
    expect(eff.get("summarize")).toBeUndefined();
  });

  it("keeps downstream pending nodes untouched on cancelled runs", () => {
    const stepStates = new Map<string, { status: StepStatus }>([
      ["plan", { status: "success" }],
      ["review", { status: "cancelled" }],
      ["summarize", { status: "pending" }],
    ]);

    const eff = computeEffectiveStepStates(stepStates, NODES, true);
    expect(eff.get("review")?.status).toBe("cancelled");
    expect(eff.get("summarize")?.status).toBe("pending");
  });
});
