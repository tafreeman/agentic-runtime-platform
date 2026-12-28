import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import * as apiClient from "../../api/client";
import type { RunDetail, RunSummary, StepTestResult } from "../../api/types";
import {
  editorReducer,
  initialEditorState,
} from "../workflowEditor/editorState";
import StepTestDrawer from "./StepTestDrawer";
import {
  buildSeedPayload,
  computeLineDiff,
  extractStepInputReferences,
  findMissingReferences,
  parseSeedJson,
} from "./stepTestUtils";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>(
    "../../api/client"
  );
  return {
    ...actual,
    listRuns: vi.fn(),
    getRunDetail: vi.fn(),
    replayWorkflowStep: vi.fn(),
    streamRunEvents: vi.fn(),
  };
});

const SAMPLE_RUNS: RunSummary[] = [
  {
    filename: "20261228_code_review_9a4f12.json",
    run_id: "code_review-9a4f12",
    workflow_name: "code_review",
    status: "success",
    success_rate: 1,
    total_duration_ms: 1400,
    step_count: 2,
    failed_step_count: 0,
    start_time: new Date(Date.now() - 120_000).toISOString(),
    end_time: new Date(Date.now() - 118_000).toISOString(),
  },
];

const SAMPLE_RUN_DETAIL: RunDetail = {
  run_id: "code_review-9a4f12",
  workflow_name: "code_review",
  status: "success",
  success_rate: 1,
  total_duration_ms: 1400,
  step_count: 2,
  failed_step_count: 0,
  start_time: new Date(Date.now() - 120_000).toISOString(),
  end_time: new Date(Date.now() - 118_000).toISOString(),
  steps: [
    {
      step_name: "parse_code",
      status: "success",
      input: {},
      output: {
        ast: { nodes: 142, depth: 6 },
        code: "def process_batch(items):\n  return [x.strip() for x in items]",
      },
    },
    {
      step_name: "style_check",
      status: "success",
      input: {},
      output: {
        style_issues: [{ line: 2, rule: "E501", severity: "warn" }],
      },
    },
  ],
};

const STYLE_CHECK_STEP = {
  name: "style_check",
  agent: "tier1_linter",
  depends_on: ["parse_code"],
  inputs: {
    ast: "${steps.parse_code.outputs.ast}",
    code: "${steps.parse_code.outputs.code}",
  },
  outputs: { style_issues: "style_issues" },
};

const DRAFT_DOC = {
  name: "code_review",
  steps: [
    { name: "parse_code", agent: "ast_parser", inputs: {}, outputs: { ast: "ast", code: "code" } },
    STYLE_CHECK_STEP,
  ],
};

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

describe("stepTestUtils", () => {
  it("extracts referenced upstream step outputs and detects missing keys", () => {
    const refs = extractStepInputReferences(STYLE_CHECK_STEP);
    expect(refs.stepOutputs).toHaveLength(2);
    expect(refs.stepOutputs.map((r) => `${r.stepName}.${r.outputKey}`)).toEqual([
      "parse_code.ast",
      "parse_code.code",
    ]);

    const missing = findMissingReferences(STYLE_CHECK_STEP, {
      workflow_inputs: {},
      steps: { parse_code: { ast: { nodes: 1 } } },
    });
    expect(missing).toEqual(["steps.parse_code.outputs.code"]);
  });

  it("merges pinned outputs over historical run outputs", () => {
    const seed = buildSeedPayload({
      runDetail: SAMPLE_RUN_DETAIL,
      pinnedOutputs: { parse_code: { ast: { nodes: 999 }, code: "pinned()" } },
      selectedStepName: "style_check",
      referencedSteps: ["parse_code"],
    });
    expect(seed.steps.parse_code).toEqual({
      ast: { nodes: 999 },
      code: "pinned()",
    });
  });

  it("parses shorthand and envelope seed JSON and computes line diffs", () => {
    const shorthand = parseSeedJson('{"parse_code": {"code": "x=1"}}');
    expect(shorthand.ok).toBe(true);
    if (shorthand.ok) {
      expect(shorthand.payload.steps.parse_code).toEqual({ code: "x=1" });
    }
    expect(parseSeedJson("{invalid").ok).toBe(false);

    const diff = computeLineDiff('{\n  "a": 1\n}', '{\n  "a": 2\n}');
    expect(diff.some((l) => l.kind === "removed" && l.text.includes('"a": 1'))).toBe(true);
    expect(diff.some((l) => l.kind === "added" && l.text.includes('"a": 2'))).toBe(true);
  });
});

describe("editorReducer pin & test result actions", () => {
  it("pins, unpins, clears all pins, and records step test results", () => {
    let state = editorReducer(initialEditorState, {
      type: "pinStepOutput",
      stepName: "parse_code",
      outputs: { code: "print(1)" },
    });
    expect(state.pinnedOutputs.parse_code).toEqual({ code: "print(1)" });

    const testResult: StepTestResult = {
      step_name: "parse_code",
      status: "success",
      outputs: { code: "print(1)" },
      resolved_inputs: {},
      contract_diagnostics: [],
      duration_ms: 42,
    };
    state = editorReducer(state, {
      type: "recordStepTestResult",
      stepName: "parse_code",
      result: testResult,
    });
    expect(state.lastStepTestResults.parse_code?.duration_ms).toBe(42);

    state = editorReducer(state, {
      type: "unpinStepOutput",
      stepName: "parse_code",
    });
    expect(state.pinnedOutputs).toEqual({});

    state = editorReducer(state, {
      type: "pinStepOutput",
      stepName: "a",
      outputs: { x: 1 },
    });
    state = editorReducer(state, { type: "clearPinnedOutputs" });
    expect(state.pinnedOutputs).toEqual({});
  });
});

describe("StepTestDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.listRuns).mockResolvedValue(SAMPLE_RUNS);
    vi.mocked(apiClient.getRunDetail).mockResolvedValue(SAMPLE_RUN_DETAIL);
  });

  it("hydrates from a recent run, streams step execution, shows output diff, and pins output", async () => {
    const onPinOutput = vi.fn();
    const onRecordResult = vi.fn();

    vi.mocked(apiClient.replayWorkflowStep).mockResolvedValue({
      run_id: "steptest-code_review-style_check-1234",
      status: "pending",
    });

    const newResult: StepTestResult = {
      step_name: "style_check",
      status: "success",
      outputs: {
        style_issues: [
          { line: 2, rule: "E501", severity: "info" },
          { line: 2, rule: "ANN001", msg: "missing type" },
        ],
      },
      resolved_inputs: { code: "def process_batch(items): ..." },
      model_used: "claude-3-5-sonnet-20241022",
      contract_diagnostics: [],
      duration_ms: 1380,
    };

    vi.mocked(apiClient.streamRunEvents).mockImplementation(
      async (_runId, onEvent) => {
        onEvent({ type: "step_start", step: "style_check", input: { ast: {}, code: "..." } });
        onEvent({
          type: "step_end",
          step: "style_check",
          status: "success",
          duration_ms: 1380,
          model_used: "claude-3-5-sonnet-20241022",
          contract_diagnostics: [],
        });
        onEvent({
          type: "workflow_end",
          status: "success",
          ephemeral: true,
          step_result: newResult,
        });
      }
    );

    const { rerender } = renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={onPinOutput}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={onRecordResult}
      />
    );

    // Wait for run detail hydration to populate seed JSON
    const seedTextarea = await screen.findByLabelText("Seed JSON payload");
    await waitFor(() => {
      expect((seedTextarea as HTMLTextAreaElement).value).toContain("process_batch");
    });

    // Run step
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));

    await waitFor(() => {
      expect(apiClient.replayWorkflowStep).toHaveBeenCalledWith(
        "code_review",
        "style_check",
        expect.objectContaining({
          source_run_id: "code_review-9a4f12",
          evaluate_when: true,
        })
      );
    });

    await waitFor(() => {
      expect(onRecordResult).toHaveBeenCalledWith("style_check", newResult);
    });

    // Rerender with recorded result to verify diff view and Pin output button
    rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <StepTestDrawer
          workflowName="code_review"
          draftDocument={DRAFT_DOC}
          draftSource=""
          mode="visual"
          selectedStep={STYLE_CHECK_STEP}
          apiDown={false}
          pinnedOutputs={{}}
          lastStepTestResults={{ style_check: newResult }}
          onPinOutput={onPinOutput}
          onUnpinOutput={vi.fn()}
          onClearAllPins={vi.fn()}
          onRecordResult={onRecordResult}
        />
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("step-test-diff-view")).toBeInTheDocument();
    });
    expect(screen.getByTestId("step-test-diff-view").textContent).toContain("ANN001");

    fireEvent.click(screen.getByRole("button", { name: /pin output/i }));
    expect(onPinOutput).toHaveBeenCalledWith("style_check", newResult.outputs);
  });

  it("renders skipped notice, contract diagnostics, missing key warning, and collapses", async () => {
    const failedResult: StepTestResult = {
      step_name: "style_check",
      status: "failed",
      outputs: {},
      resolved_inputs: {},
      contract_diagnostics: [
        { artifact: "style_issues", message: "Missing required artifact" },
      ],
      duration_ms: 210,
      error: "Contract violation",
    };

    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{ style_check: failedResult }}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    // Contract diagnostics visible
    expect(
      screen.getByTestId("step-test-contract-diagnostics")
    ).toHaveTextContent("style_issues: Missing required artifact");

    // Clear seed JSON to trigger missing referenced keys warning
    const seedTextarea = screen.getByLabelText("Seed JSON payload");
    fireEvent.change(seedTextarea, { target: { value: "{}" } });
    expect(
      screen.getByTestId("seed-missing-keys-warning")
    ).toHaveTextContent("steps.parse_code.outputs.ast");

    // Collapse drawer body
    fireEvent.click(
      screen.getByRole("button", { name: /collapse step test drawer/i })
    );
    expect(screen.queryByTestId("step-test-drawer-body")).not.toBeInTheDocument();
  });
});
