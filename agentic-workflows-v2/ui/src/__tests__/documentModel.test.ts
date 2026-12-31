import { describe, expect, it } from "vitest";
import {
  addDependency,
  addStep,
  cloneDocument,
  computeStepDeletionImpact,
  deriveGraph,
  documentsEqual,
  edgeInfo,
  getStep,
  getSteps,
  nextStepName,
  patchStep,
  patchStepInput,
  patchStepOutput,
  removeDependency,
  removeStep,
  removeStepInput,
  removeStepOutput,
  renameStep,
  renameStepInputKey,
  renameStepOutputKey,
  validateStepName,
} from "../components/editor/documentModel";

function doc(): Record<string, unknown> {
  return {
    name: "wf",
    steps: [
      {
        name: "analyze",
        agent: "tier1_analyzer",
        depends_on: [],
        inputs: {},
        outputs: { report: "report_ctx" },
      },
      {
        name: "review",
        agent: "tier2_reviewer",
        depends_on: ["analyze"],
        inputs: { report: "${steps.analyze.outputs.report}" },
        when: "inputs.ready",
      },
    ],
  };
}

describe("documentModel", () => {
  it("getSteps filters non-mapping entries", () => {
    const document = { steps: [{ name: "a" }, "junk", null] };
    expect(getSteps(document)).toEqual([{ name: "a" }]);
    expect(getSteps({})).toEqual([]);
  });

  it("patchStep merges values and deletes undefined keys without mutating", () => {
    const original = doc();
    const next = patchStep(original, "review", {
      persona: "winston_architect",
      when: undefined,
    });

    const patched = getStep(next, "review");
    expect(patched?.persona).toBe("winston_architect");
    expect(patched).not.toHaveProperty("when");
    // Original untouched (immutability contract).
    expect(getStep(original, "review")?.when).toBe("inputs.ready");
  });

  it("addStep appends a uniquely-named step depending on the anchor", () => {
    const { document, name } = addStep(doc(), "review");
    expect(name).toBe("step_3");
    const added = getStep(document, name);
    expect(added?.depends_on).toEqual(["review"]);
    expect(nextStepName(document)).toBe("step_4");
  });

  it("removeStep scrubs depends_on lists and dangling input references", () => {
    const next = removeStep(doc(), "analyze");
    expect(getStep(next, "analyze")).toBeNull();
    const review = getStep(next, "review");
    expect(review?.depends_on).toEqual([]);
    // The input mapping that read ${steps.analyze...} must not dangle.
    expect(review?.inputs).toEqual({});
  });

  it("removeStep keeps input entries that do not reference the removed step", () => {
    const document = patchStepInput(doc(), "review", "note", "static text");
    const review = getStep(removeStep(document, "analyze"), "review");
    expect(review?.inputs).toEqual({ note: "static text" });
  });

  it("computeStepDeletionImpact lists downstream dependencies and scrubbed input mappings", () => {
    const document: Record<string, unknown> = {
      name: "wf",
      steps: [
        { name: "fetch_diff", depends_on: [], inputs: {}, outputs: { patch: "p" } },
        {
          name: "analyze_code",
          depends_on: ["fetch_diff"],
          inputs: { diff: "${steps.fetch_diff.outputs.patch}" },
          outputs: { summary: "s", score: "sc" },
        },
        {
          name: "summarize_review",
          depends_on: ["analyze_code"],
          inputs: {
            summary: "${steps.analyze_code.outputs.summary}",
            score: "${steps.analyze_code.outputs.score}",
            note: "static",
          },
        },
        {
          name: "notify",
          depends_on: ["analyze_code"],
          inputs: {},
        },
      ],
    };

    const impact = computeStepDeletionImpact(document, "analyze_code");
    expect(impact.stepName).toBe("analyze_code");
    expect(impact.totalScrubbedInputs).toBe(2);
    expect(impact.affectedSteps).toEqual([
      {
        stepName: "summarize_review",
        removesDependency: true,
        scrubbedInputs: [
          { key: "summary", expression: "${steps.analyze_code.outputs.summary}" },
          { key: "score", expression: "${steps.analyze_code.outputs.score}" },
        ],
      },
      {
        stepName: "notify",
        removesDependency: true,
        scrubbedInputs: [],
      },
    ]);

    const leafImpact = computeStepDeletionImpact(document, "notify");
    expect(leafImpact.affectedSteps).toEqual([]);
    expect(leafImpact.totalScrubbedInputs).toBe(0);
  });

  it("addDependency ignores self-references and duplicates", () => {
    const withDep = addDependency(doc(), "review", "analyze");
    expect(getStep(withDep, "analyze")?.depends_on).toEqual(["review"]);

    const selfRef = addDependency(doc(), "review", "review");
    expect(getStep(selfRef, "review")?.depends_on).toEqual(["analyze"]);

    const duplicate = addDependency(doc(), "analyze", "review");
    expect(getStep(duplicate, "review")?.depends_on).toEqual(["analyze"]);
  });

  it("removeDependency severs the edge and its data mappings", () => {
    const next = removeDependency(doc(), "analyze", "review");
    const review = getStep(next, "review");
    expect(review?.depends_on).toEqual([]);
    expect(review?.inputs).toEqual({});
  });

  it("edgeInfo reports mappings and the target condition", () => {
    const info = edgeInfo(doc(), "analyze", "review");
    expect(info.mappings).toEqual([
      { key: "report", expression: "${steps.analyze.outputs.report}" },
    ]);
    expect(info.when).toBe("inputs.ready");
  });

  it("edgeInfo returns no mappings for ordering-only edges", () => {
    const document = patchStepInput(doc(), "review", "report", "static value");
    const info = edgeInfo(document, "analyze", "review");
    expect(info.mappings).toEqual([]);
  });

  it("patchStepInput updates a single expression", () => {
    const next = patchStepInput(
      doc(),
      "review",
      "report",
      "${steps.analyze.outputs.summary}"
    );
    const inputs = getStep(next, "review")?.inputs as Record<string, unknown>;
    expect(inputs.report).toBe("${steps.analyze.outputs.summary}");
  });

  it("deriveGraph builds labeled edges and config-aware nodes", () => {
    const document = patchStep(doc(), "review", {
      persona: "quinn_qa",
      model: "gh:openai/gpt-4o-mini",
    });
    const graph = deriveGraph(document);

    expect(graph.nodes.map((n) => n.id)).toEqual(["analyze", "review"]);
    const reviewNode = graph.nodes[1]!;
    expect(reviewNode.persona).toBe("quinn_qa");
    expect(reviewNode.model).toBe("gh:openai/gpt-4o-mini");

    expect(graph.edges).toHaveLength(1);
    const edge = graph.edges[0]!;
    expect(edge.id).toBe("analyze->review");
    expect(edge.label).toBe("report");
    expect(edge.mappings).toEqual([
      "report = ${steps.analyze.outputs.report}",
    ]);
    expect(edge.when).toBe("inputs.ready");
  });

  it("documentsEqual and cloneDocument respect structural identity", () => {
    const a = doc();
    const clone = cloneDocument(a);
    expect(documentsEqual(a, clone)).toBe(true);
    const changed = patchStep(a, "review", { persona: "x" });
    expect(documentsEqual(a, changed)).toBe(false);
  });

  it("validateStepName rejects blank and duplicate names", () => {
    const d = doc();
    expect(validateStepName(d, "analyze", "")).toMatch(/blank/i);
    expect(validateStepName(d, "analyze", "   ")).toMatch(/blank/i);
    expect(validateStepName(d, "analyze", "review")).toMatch(/already exists/i);
    expect(validateStepName(d, "analyze", "analyze")).toBeNull();
    expect(validateStepName(d, "analyze", "parse_diff")).toBeNull();
  });

  it("renameStep cascades step.name, depends_on, inputs, when, and workflow outputs without prefix collisions", () => {
    const original: Record<string, unknown> = {
      name: "wf",
      steps: [
        {
          name: "step_1",
          agent: "tier1_analyzer",
          depends_on: [],
          inputs: {},
          outputs: { diff: "diff_ctx" },
        },
        {
          name: "step_10",
          agent: "tier1_other",
          depends_on: [],
          inputs: {},
          outputs: { meta: "meta_ctx" },
        },
        {
          name: "review",
          agent: "tier2_reviewer",
          depends_on: ["step_1", "step_10"],
          inputs: {
            diff: "${steps.step_1.outputs.diff}",
            meta: "${steps.step_10.outputs.meta}",
            untouched: "${my_steps.step_1.outputs.diff}",
          },
          when: "steps.step_1.outputs.diff != '' && steps.step_10.outputs.meta != ''",
        },
      ],
      outputs: {
        final_diff: "${steps.step_1.outputs.diff}",
        other_meta: "${steps.step_10.outputs.meta}",
      },
    };

    const renamed = renameStep(original, "step_1", "parse_diff");
    expect(getStep(renamed, "step_1")).toBeNull();
    expect(getStep(renamed, "parse_diff")?.name).toBe("parse_diff");

    const review = getStep(renamed, "review");
    expect(review?.depends_on).toEqual(["parse_diff", "step_10"]);
    expect(review?.inputs).toEqual({
      diff: "${steps.parse_diff.outputs.diff}",
      meta: "${steps.step_10.outputs.meta}",
      untouched: "${my_steps.step_1.outputs.diff}",
    });
    expect(review?.when).toBe(
      "steps.parse_diff.outputs.diff != '' && steps.step_10.outputs.meta != ''"
    );
    expect(renamed.outputs).toEqual({
      final_diff: "${steps.parse_diff.outputs.diff}",
      other_meta: "${steps.step_10.outputs.meta}",
    });
    // Original untouched.
    expect(getStep(original, "step_1")?.name).toBe("step_1");
  });

  it("renameStep is a no-op for blank, duplicate, unchanged, or missing steps", () => {
    const original = doc();
    expect(renameStep(original, "analyze", "")).toBe(original);
    expect(renameStep(original, "analyze", "review")).toBe(original);
    expect(renameStep(original, "analyze", "analyze")).toBe(original);
    expect(renameStep(original, "missing", "new_name")).toBe(original);
  });

  it("manages step inputs and outputs with remove and order-preserving key rename", () => {
    let d = doc();
    d = patchStepInput(d, "review", "severity", "${inputs.min_severity}");
    expect(Object.keys(getStep(d, "review")?.inputs as Record<string, unknown>)).toEqual([
      "report",
      "severity",
    ]);

    d = renameStepInputKey(d, "review", "report", "diff_text", "${steps.analyze.outputs.report}");
    expect(Object.keys(getStep(d, "review")?.inputs as Record<string, unknown>)).toEqual([
      "diff_text",
      "severity",
    ]);

    d = removeStepInput(d, "review", "severity");
    expect(getStep(d, "review")?.inputs).toEqual({
      diff_text: "${steps.analyze.outputs.report}",
    });

    d = patchStepOutput(d, "analyze", "summary", "string");
    expect(Object.keys(getStep(d, "analyze")?.outputs as Record<string, unknown>)).toEqual([
      "report",
      "summary",
    ]);

    d = renameStepOutputKey(d, "analyze", "report", "findings", "report_ctx");
    expect(Object.keys(getStep(d, "analyze")?.outputs as Record<string, unknown>)).toEqual([
      "findings",
      "summary",
    ]);

    d = removeStepOutput(d, "analyze", "summary");
    expect(getStep(d, "analyze")?.outputs).toEqual({ findings: "report_ctx" });
  });
});
