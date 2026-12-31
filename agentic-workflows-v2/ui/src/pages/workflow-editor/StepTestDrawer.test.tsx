import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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

  it("isolates live stream state per step and prevents late SSE events from leaking across step switches", async () => {
    const parseCodeStep = DRAFT_DOC.steps[0]!;
    let emitEvent: ((ev: import("../../api/types").StepReplayStreamEvent) => void) | null =
      null;
    let resolveStream: (() => void) | null = null;

    vi.mocked(apiClient.replayWorkflowStep).mockResolvedValue({
      run_id: "steptest-code_review-style_check-iso",
      status: "pending",
    });
    vi.mocked(apiClient.streamRunEvents).mockImplementation(
      async (_runId, onEvent) => {
        emitEvent = onEvent;
        await new Promise<void>((resolve) => {
          resolveStream = resolve;
        });
      }
    );

    const onSelectStep = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const makeDrawer = (selectedStep: typeof STYLE_CHECK_STEP | typeof parseCodeStep) => (
      <QueryClientProvider client={queryClient}>
        <StepTestDrawer
          workflowName="code_review"
          draftDocument={DRAFT_DOC}
          draftSource=""
          mode="visual"
          selectedStep={selectedStep}
          stepNames={["parse_code", "style_check"]}
          onSelectStep={onSelectStep}
          apiDown={false}
          pinnedOutputs={{}}
          lastStepTestResults={{}}
          onPinOutput={vi.fn()}
          onUnpinOutput={vi.fn()}
          onClearAllPins={vi.fn()}
          onRecordResult={vi.fn()}
        />
      </QueryClientProvider>
    );

    const { rerender } = render(makeDrawer(STYLE_CHECK_STEP));

    await waitFor(() => {
      expect(
        (screen.getByLabelText("Seed JSON payload") as HTMLTextAreaElement).value
      ).toContain("process_batch");
    });

    // Header step selector switches steps via callback
    const stepSelect = screen.getByLabelText("Select step to test");
    expect(stepSelect).toHaveValue("style_check");
    fireEvent.change(stepSelect, { target: { value: "parse_code" } });
    expect(onSelectStep).toHaveBeenCalledWith("parse_code");

    // Start running style_check and emit live events
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));
    await waitFor(() => {
      expect(emitEvent).not.toBeNull();
    });

    act(() => {
      emitEvent!({
        type: "step_start",
        step: "style_check",
        input: { code: "..." },
      });
      emitEvent!({
        type: "step_end",
        step: "style_check",
        status: "success",
        duration_ms: 1380,
        model_used: "claude-3-5-sonnet-20241022",
        contract_diagnostics: [],
      });
    });

    await waitFor(() => {
      expect(screen.getByTestId("step-test-status")).toHaveTextContent("success");
    });
    expect(screen.getByText("claude-3-5-sonnet-20241022")).toBeInTheDocument();
    expect(screen.getByText("1.38s total")).toBeInTheDocument();

    // Switch to untested step parse_code
    rerender(makeDrawer(parseCodeStep));

    expect(
      screen.getByText(/Click Run step to execute parse_code/i)
    ).toBeInTheDocument();
    expect(screen.queryByTestId("step-test-status")).not.toBeInTheDocument();
    expect(
      screen.queryByText("claude-3-5-sonnet-20241022")
    ).not.toBeInTheDocument();
    expect(screen.queryByText("1.38s total")).not.toBeInTheDocument();

    // Late SSE event for style_check must not leak into parse_code
    act(() => {
      emitEvent!({
        type: "error",
        error: "late style_check error",
      });
    });

    expect(
      screen.getByText(/Click Run step to execute parse_code/i)
    ).toBeInTheDocument();
    expect(screen.queryByText("late style_check error")).not.toBeInTheDocument();
    expect(screen.queryByTestId("step-test-status")).not.toBeInTheDocument();

    // Switching back to style_check shows its own scoped stream & error
    rerender(makeDrawer(STYLE_CHECK_STEP));
    expect(screen.getAllByText("late style_check error").length).toBeGreaterThan(0);

    await act(async () => {
      resolveStream!();
    });
  });

  it("aborts an in-flight step replay when clicking Stop while preserving local settings", async () => {
    let capturedSignal: AbortSignal | undefined;

    vi.mocked(apiClient.replayWorkflowStep).mockResolvedValue({
      run_id: "steptest-code_review-style_check-stop",
      status: "pending",
    });
    vi.mocked(apiClient.streamRunEvents).mockImplementation(
      async (_runId, _onEvent, signal) => {
        capturedSignal = signal;
        await new Promise<void>((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        });
      }
    );

    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    const seedTextarea = (await screen.findByLabelText(
      "Seed JSON payload"
    )) as HTMLTextAreaElement;
    await waitFor(() => {
      expect(seedTextarea.value).toContain("process_batch");
    });

    // Customize local settings before running
    const evaluateWhenCheckbox = screen.getByRole("checkbox");
    fireEvent.click(evaluateWhenCheckbox);
    expect(evaluateWhenCheckbox).not.toBeChecked();

    const editedJson = '{\n  "parse_code": {\n    "code": "custom_edit()"\n  }\n}';
    fireEvent.change(seedTextarea, { target: { value: editedJson } });

    // Start replay
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));

    const stopButton = await screen.findByRole("button", { name: /^stop$/i });
    expect(screen.getByRole("button", { name: /running/i })).toBeDisabled();

    // Stop replay
    fireEvent.click(stopButton);

    expect(capturedSignal?.aborted).toBe(true);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /run step/i })).toBeEnabled();
    });
    expect(screen.queryByRole("button", { name: /^stop$/i })).not.toBeInTheDocument();
    expect(
      screen.getByText(/Cancelled style_check by user/i)
    ).toBeInTheDocument();

    // Local settings remain intact
    expect(screen.getByRole("button", { name: "From run" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    expect(screen.getByLabelText("Select baseline run")).toHaveValue(
      SAMPLE_RUNS[0]!.filename
    );
    expect(evaluateWhenCheckbox).not.toBeChecked();
    expect(seedTextarea.value).toBe(editedJson);
  });

  it("renders InlineError with Retry when listRuns fails and recovers on retry", async () => {
    vi.mocked(apiClient.listRuns)
      .mockRejectedValueOnce(new Error("API 502: Bad Gateway"))
      .mockResolvedValueOnce(SAMPLE_RUNS);

    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    const errorBanner = await screen.findByTestId("step-test-runs-error");
    expect(errorBanner).toHaveTextContent(
      /Couldn't load recent runs for code_review/i
    );
    expect(
      screen.queryByLabelText("Select baseline run")
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^retry$/i }));

    await waitFor(() => {
      expect(screen.getByLabelText("Select baseline run")).toBeEnabled();
    });
    expect(apiClient.listRuns).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("step-test-runs-error")).not.toBeInTheDocument();
  });

  it("renders InlineError with Retry when getRunDetail fails and hydrates on retry", async () => {
    vi.mocked(apiClient.getRunDetail)
      .mockRejectedValueOnce(new Error("API 500: Internal Server Error"))
      .mockResolvedValueOnce(SAMPLE_RUN_DETAIL);

    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    const detailError = await screen.findByTestId("step-test-run-detail-error");
    expect(detailError).toHaveTextContent(/Couldn't load baseline run details/i);

    fireEvent.click(screen.getByRole("button", { name: /^retry$/i }));

    const seedTextarea = screen.getByLabelText(
      "Seed JSON payload"
    ) as HTMLTextAreaElement;
    await waitFor(() => {
      expect(seedTextarea.value).toContain("process_batch");
    });
    expect(apiClient.getRunDetail).toHaveBeenCalledTimes(2);
    expect(
      screen.queryByTestId("step-test-run-detail-error")
    ).not.toBeInTheDocument();
  });

  it("exposes the live stream log and output diff viewer as keyboard-focusable ScrollableRegions", () => {
    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    const streamLog = screen.getByRole("log", {
      name: "Step replay stream log",
    });
    expect(streamLog).toHaveAttribute("data-slot", "scrollable-region");
    expect(streamLog).toHaveAttribute("tabindex", "0");
    expect(streamLog).toHaveClass("focus-ring-inset");
    expect(streamLog).toHaveAttribute("aria-live", "polite");
    expect(streamLog).toHaveAttribute("aria-relevant", "additions");

    const outputRegion = screen.getByRole("region", {
      name: "Output diff vs baseline",
    });
    expect(outputRegion).toHaveAttribute("data-slot", "scrollable-region");
    expect(outputRegion).toHaveAttribute("tabindex", "0");
    expect(outputRegion).toHaveClass("focus-ring-inset");
  });

  it("mounts status, alert, and log live regions before events fire and announces transitions without nesting", async () => {
    const parseCodeStep = DRAFT_DOC.steps[0]!;
    let emitEvent:
      | ((ev: import("../../api/types").StepReplayStreamEvent) => void)
      | null = null;
    let resolveStream: (() => void) | null = null;

    vi.mocked(apiClient.replayWorkflowStep).mockResolvedValue({
      run_id: "steptest-code_review-style_check-a11y",
      status: "pending",
    });
    vi.mocked(apiClient.streamRunEvents).mockImplementation(
      async (_runId, onEvent) => {
        emitEvent = onEvent;
        await new Promise<void>((resolve) => {
          resolveStream = resolve;
        });
      }
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const makeDrawer = (
      selectedStep: typeof STYLE_CHECK_STEP | typeof parseCodeStep,
      lastStepTestResults: Record<string, StepTestResult> = {}
    ) => (
      <QueryClientProvider client={queryClient}>
        <StepTestDrawer
          workflowName="code_review"
          draftDocument={DRAFT_DOC}
          draftSource=""
          mode="visual"
          selectedStep={selectedStep}
          stepNames={["parse_code", "style_check"]}
          apiDown={false}
          pinnedOutputs={{}}
          lastStepTestResults={lastStepTestResults}
          onPinOutput={vi.fn()}
          onUnpinOutput={vi.fn()}
          onClearAllPins={vi.fn()}
          onRecordResult={vi.fn()}
        />
      </QueryClientProvider>
    );

    const { rerender } = render(makeDrawer(STYLE_CHECK_STEP));

    await waitFor(() => {
      expect(
        (screen.getByLabelText("Seed JSON payload") as HTMLTextAreaElement).value
      ).toContain("process_batch");
    });

    // All three role="status" containers (status badge, skipped notice, contract diagnostics)
    // and the role="alert" container (runError) are mounted before any events fire.
    const statusRegions = screen.getAllByRole("status");
    expect(statusRegions).toHaveLength(3);
    for (const region of statusRegions) {
      expect(region).toHaveAttribute("aria-live", "polite");
      expect(region).toHaveAttribute("aria-atomic", "true");
      expect(region).toHaveTextContent("");
      expect(region.className).toContain("sr-only");
    }

    const alertRegion = screen.getByRole("alert");
    expect(alertRegion).toHaveAttribute("aria-live", "assertive");
    expect(alertRegion).toHaveTextContent("");
    expect(alertRegion.className).toContain("sr-only");

    // Stream log container exposes role="log" with polite additions and does not nest runError alert.
    const logRegion = screen.getByRole("log", {
      name: "Step replay stream log",
    });
    expect(logRegion).toHaveAttribute("aria-live", "polite");
    expect(logRegion).toHaveAttribute("aria-relevant", "additions");
    expect(logRegion.contains(alertRegion)).toBe(false);

    // Running transition updates the mounted status live region and appends to the log.
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));
    await waitFor(() => {
      expect(emitEvent).not.toBeNull();
    });

    act(() => {
      emitEvent!({
        type: "step_start",
        step: "style_check",
        input: { code: "..." },
      });
    });

    await waitFor(() => {
      expect(statusRegions[0]).toHaveTextContent(/Status:\s*running/);
    });
    expect(statusRegions[0]!.className).not.toContain("sr-only");
    expect(logRegion).toHaveTextContent(/Started style_check/);

    // Error event populates the mounted alert region outside role="log".
    act(() => {
      emitEvent!({
        type: "error",
        error: "Replay transport disconnected",
      });
    });

    await waitFor(() => {
      expect(alertRegion).toHaveTextContent("Replay transport disconnected");
    });
    expect(alertRegion.className).not.toContain("sr-only");
    expect(logRegion.contains(alertRegion)).toBe(false);

    // Skipped result updates the mounted status and skipped-notice live regions.
    const skippedResult: StepTestResult = {
      step_name: "style_check",
      status: "skipped",
      outputs: {},
      resolved_inputs: {},
      contract_diagnostics: [],
      duration_ms: 12,
    };
    act(() => {
      emitEvent!({
        type: "step_end",
        step: "style_check",
        status: "skipped",
        duration_ms: 12,
        contract_diagnostics: [],
      });
    });
    rerender(makeDrawer(STYLE_CHECK_STEP, { style_check: skippedResult }));

    expect(statusRegions[0]).toHaveTextContent(/Status:\s*skipped/);
    expect(statusRegions[1]).toHaveTextContent(/Step was skipped/);
    expect(statusRegions[1]!.className).not.toContain("sr-only");
    expect(statusRegions[2]).toHaveTextContent("");
    expect(statusRegions[2]!.className).toContain("sr-only");

    // Failed result with contract diagnostics updates the mounted diagnostics live region.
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
    act(() => {
      emitEvent!({
        type: "step_end",
        step: "style_check",
        status: "failed",
        duration_ms: 210,
        contract_diagnostics: failedResult.contract_diagnostics,
      });
    });
    rerender(makeDrawer(STYLE_CHECK_STEP, { style_check: failedResult }));

    expect(statusRegions[0]).toHaveTextContent(/Status:\s*failed/);
    expect(statusRegions[1]).toHaveTextContent("");
    expect(statusRegions[1]!.className).toContain("sr-only");
    expect(statusRegions[2]).toHaveTextContent(
      /style_issues: Missing required artifact/
    );
    expect(statusRegions[2]!.className).not.toContain("sr-only");

    // Switching to an untested step clears announcements while keeping all live regions mounted.
    rerender(makeDrawer(parseCodeStep, { style_check: failedResult }));

    expect(screen.getAllByRole("status")).toEqual(statusRegions);
    for (const region of statusRegions) {
      expect(region).toHaveTextContent("");
      expect(region.className).toContain("sr-only");
    }
    expect(screen.getByRole("alert")).toBe(alertRegion);
    expect(alertRegion).toHaveTextContent("");
    expect(alertRegion.className).toContain("sr-only");

    // Switching back restores style_check's status, diagnostics, and error in the same regions.
    rerender(makeDrawer(STYLE_CHECK_STEP, { style_check: failedResult }));

    expect(statusRegions[0]).toHaveTextContent(/Status:\s*failed/);
    expect(statusRegions[2]).toHaveTextContent(
      /style_issues: Missing required artifact/
    );
    expect(alertRegion).toHaveTextContent("Replay transport disconnected");

    await act(async () => {
      resolveStream!();
    });
  });

  it("clamps clock skew to 'just now' and omits parenthesized age for missing or invalid start_time", async () => {
    vi.mocked(apiClient.listRuns).mockResolvedValue([
      {
        ...SAMPLE_RUNS[0]!,
        filename: "skewed.json",
        run_id: "skew-1",
        status: "success",
        start_time: new Date(Date.now() + 15_000).toISOString(),
      },
      {
        ...SAMPLE_RUNS[0]!,
        filename: "missing.json",
        run_id: "missing-2",
        status: "failed",
        start_time: null,
      },
      {
        ...SAMPLE_RUNS[0]!,
        filename: "invalid.json",
        run_id: "invalid-3",
        status: "success",
        start_time: "not-a-timestamp",
      },
    ]);

    renderWithQuery(
      <StepTestDrawer
        workflowName="code_review"
        draftDocument={DRAFT_DOC}
        draftSource=""
        mode="visual"
        selectedStep={STYLE_CHECK_STEP}
        apiDown={false}
        pinnedOutputs={{}}
        lastStepTestResults={{}}
        onPinOutput={vi.fn()}
        onUnpinOutput={vi.fn()}
        onClearAllPins={vi.fn()}
        onRecordResult={vi.fn()}
      />
    );

    const select = screen.getByRole("combobox", { name: /select baseline run/i });
    await waitFor(() => {
      expect(select.querySelectorAll("option")).toHaveLength(3);
    });

    const optionTexts = Array.from(select.querySelectorAll("option")).map(
      (opt) => opt.textContent
    );
    expect(optionTexts).toEqual([
      "Run skew-1 (just now) · success",
      "Run missing-2 · failed",
      "Run invalid-3 · success",
    ]);
  });
});
