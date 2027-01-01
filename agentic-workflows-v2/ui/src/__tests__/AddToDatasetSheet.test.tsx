import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AddToDatasetSheet, {
  extractDefaultExpectedOutput,
} from "../components/runs/AddToDatasetSheet";
import type { EvaluationDatasetsResponse, RunDetail } from "../api/types";

const mockListEvaluationDatasets = vi.fn();
const mockCreateLocalDataset = vi.fn();
const mockAppendLocalDatasetSample = vi.fn();
const mockToastSuccess = vi.fn();

vi.mock("../api/client", () => ({
  listEvaluationDatasets: (...args: unknown[]) =>
    mockListEvaluationDatasets(...args),
  createLocalDataset: (...args: unknown[]) => mockCreateLocalDataset(...args),
  appendLocalDatasetSample: (...args: unknown[]) =>
    mockAppendLocalDatasetSample(...args),
}));

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: vi.fn(),
  },
}));

const SAMPLE_RUN: RunDetail = {
  run_id: "run_8f3a2c",
  workflow_name: "code_review_pipeline",
  status: "failed",
  success_rate: 0.5,
  total_duration_ms: 6800,
  step_count: 2,
  failed_step_count: 1,
  start_time: "2026-06-01T10:00:00Z",
  end_time: "2026-06-01T10:00:06.8Z",
  inputs: {
    task: "Review auth middleware diff for token validation",
    diff_path: "src/auth/middleware.ts",
  },
  steps: [
    {
      step_name: "fetch_diff",
      status: "success",
      input: {},
      output: { lines: 42 },
    },
    {
      step_name: "review_patch",
      status: "failed",
      input: {},
      output: {
        review:
          "Flag missing JWT exp claim validation in verifyToken() before calling next().",
      },
    },
  ],
};

const SAMPLE_DATASETS: EvaluationDatasetsResponse = {
  repository: [
    {
      id: "humaneval",
      name: "HumanEval",
      source: "repository",
      description: "Repo benchmark",
      sample_count: 164,
      writable: false,
    },
  ],
  local: [
    {
      id: "datasets/default/code_review_regressions.json",
      name: "code_review_regressions",
      source: "local",
      description: "Auth & review regressions",
      sample_count: 12,
      writable: true,
    },
    {
      id: "datasets/default/auth_middleware_evals.json",
      name: "auth_middleware_evals",
      source: "local",
      description: "Middleware evals",
      sample_count: 28,
      writable: true,
    },
    {
      id: "agentic-workflows-v2/tests/fixtures/datasets/code_review_instruct.json",
      name: "code review instruct",
      source: "local",
      description: "Read-only fixture",
      sample_count: 5,
      writable: false,
    },
  ],
  eval_sets: [],
};

function renderSheet(
  run: RunDetail = SAMPLE_RUN,
  onOpenChange = vi.fn()
): { queryClient: QueryClient; onOpenChange: ReturnType<typeof vi.fn> } {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/runs"]}>
        <Routes>
          <Route
            path="/runs"
            element={
              <AddToDatasetSheet
                open={true}
                onOpenChange={onOpenChange}
                run={run}
              />
            }
          />
          <Route path="/datasets" element={<div>Datasets destination</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
  return { queryClient, onOpenChange };
}

describe("AddToDatasetSheet", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListEvaluationDatasets.mockResolvedValue(SAMPLE_DATASETS);
  });

  it("extracts default expected output from the final non-empty step", () => {
    expect(extractDefaultExpectedOutput(SAMPLE_RUN).value).toBe(
      "Flag missing JWT exp claim validation in verifyToken() before calling next()."
    );
  });

  it("pre-populates inputs and expected output and appends to an existing writable local dataset", async () => {
    mockAppendLocalDatasetSample.mockResolvedValue({
      dataset: {
        id: "datasets/default/code_review_regressions.json",
        name: "code_review_regressions",
        source: "local",
        description: "Auth & review regressions",
        sample_count: 13,
        writable: true,
      },
      sample_index: 12,
      sample: { id: "run-run_8f3a2c-1" },
    });

    const { queryClient, onOpenChange } = renderSheet();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    // Dropdown only shows writable local datasets (read-only fixture excluded).
    const select = await screen.findByLabelText(/Target dataset/i);
    expect(select).toHaveValue("datasets/default/code_review_regressions.json");
    expect(
      screen.getByRole("option", { name: "code_review_regressions (12 samples)" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("option", { name: /code review instruct/i })
    ).not.toBeInTheDocument();

    // Inputs and expected output are pre-populated.
    const inputsField = screen.getByLabelText(/Run inputs/i) as HTMLTextAreaElement;
    expect(inputsField.value).toContain("src/auth/middleware.ts");
    const outputField = screen.getByLabelText(
      /Expected output/i
    ) as HTMLTextAreaElement;
    expect(outputField.value).toContain("verifyToken()");

    // Submit form.
    fireEvent.click(screen.getByRole("button", { name: "Save example" }));

    await waitFor(() => {
      expect(mockAppendLocalDatasetSample).toHaveBeenCalledWith(
        "datasets/default/code_review_regressions.json",
        {
          inputs: {
            task: "Review auth middleware diff for token validation",
            diff_path: "src/auth/middleware.ts",
          },
          expected_output:
            "Flag missing JWT exp claim validation in verifyToken() before calling next().",
          source_run_id: "run_8f3a2c",
          workflow_name: "code_review_pipeline",
        }
      );
    });

    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: ["evaluation-datasets"],
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Added example to "code_review_regressions"',
      expect.objectContaining({
        action: expect.objectContaining({ label: "Open in Datasets" }),
      })
    );
  });

  it("creates a new local dataset with initial sample when Create new dataset is toggled", async () => {
    mockCreateLocalDataset.mockResolvedValue({
      dataset: {
        id: "datasets/default/jwt_regressions.json",
        name: "JWT Regressions",
        source: "local",
        description: "Missing exp checks",
        sample_count: 1,
        writable: true,
      },
      sample_index: 0,
      sample: { id: "run-run_8f3a2c-1" },
    });

    const { queryClient, onOpenChange } = renderSheet();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    fireEvent.click(screen.getByRole("button", { name: "Create new dataset" }));

    fireEvent.change(screen.getByLabelText(/Dataset name/i), {
      target: { value: "JWT Regressions" },
    });
    fireEvent.change(screen.getByLabelText(/Description/i), {
      target: { value: "Missing exp checks" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Save example" }));

    await waitFor(() => {
      expect(mockCreateLocalDataset).toHaveBeenCalledWith({
        name: "JWT Regressions",
        description: "Missing exp checks",
        sample: {
          inputs: {
            task: "Review auth middleware diff for token validation",
            diff_path: "src/auth/middleware.ts",
          },
          expected_output:
            "Flag missing JWT exp claim validation in verifyToken() before calling next().",
          source_run_id: "run_8f3a2c",
          workflow_name: "code_review_pipeline",
        },
      });
    });

    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: ["evaluation-datasets"],
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Created "JWT Regressions" with 1 example',
      expect.objectContaining({
        action: expect.objectContaining({ label: "Open in Datasets" }),
      })
    );
  });

  it("blocks submission with inline validation error and makes no network request on invalid JSON", async () => {
    renderSheet();
    await screen.findByLabelText(/Target dataset/i);

    const inputsField = screen.getByLabelText(/Run inputs/i);
    fireEvent.change(inputsField, { target: { value: "{invalid json" } });

    expect(screen.getByText(/Invalid JSON in run inputs/i)).toBeInTheDocument();
    const saveButton = screen.getByRole("button", { name: "Save example" });
    expect(saveButton).toBeDisabled();
    fireEvent.submit(saveButton.closest("form")!);

    expect(mockAppendLocalDatasetSample).not.toHaveBeenCalled();
    expect(mockCreateLocalDataset).not.toHaveBeenCalled();

    // Fix inputs, break expected output JSON.
    fireEvent.change(inputsField, { target: { value: '{"task": "ok"}' } });
    const outputField = screen.getByLabelText(/Expected output/i);
    fireEvent.change(outputField, { target: { value: '{"broken": ' } });

    expect(
      screen.getByText(/Invalid JSON in expected output/i)
    ).toBeInTheDocument();
    expect(saveButton).toBeDisabled();
    fireEvent.submit(saveButton.closest("form")!);

    expect(mockAppendLocalDatasetSample).not.toHaveBeenCalled();
  });

  it("saves text output that only looks like JSON exactly as the run recorded it", async () => {
    mockAppendLocalDatasetSample.mockResolvedValue({
      dataset: SAMPLE_DATASETS.local[0],
      sample_index: 0,
      sample: null,
    });
    const review = "[high] verifyToken() skips the exp claim";
    renderSheet({
      ...SAMPLE_RUN,
      steps: [{ ...SAMPLE_RUN.steps[1]!, output: { review } }],
    });
    await screen.findByLabelText(/Target dataset/i);

    fireEvent.click(screen.getByRole("button", { name: "Save example" }));

    await waitFor(() => {
      expect(mockAppendLocalDatasetSample).toHaveBeenCalledWith(
        expect.any(String),
        expect.objectContaining({ expected_output: review })
      );
    });
  });

  it("stays in Existing local dataset mode with InlineError and Retry on catalog load failure, and preserves edits across retry", async () => {
    mockListEvaluationDatasets
      .mockRejectedValueOnce(new Error("API 500: dataset store unavailable"))
      .mockResolvedValueOnce(SAMPLE_DATASETS);
    mockAppendLocalDatasetSample.mockResolvedValue({
      dataset: SAMPLE_DATASETS.local[0],
      sample_index: 12,
      sample: { id: "run-run_8f3a2c-1" },
    });

    renderSheet();

    // Remains in Existing local dataset mode instead of auto-switching to create.
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Could not load local datasets\./i);
    expect(alert).toHaveTextContent(/dataset store unavailable/i);
    expect(
      screen.getByRole("button", { name: "Existing local dataset" })
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("button", { name: "Create new dataset" })
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.queryByText(/No writable local datasets yet/i)
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Save example" })
    ).toBeDisabled();

    // Run inputs and expected output remain editable during catalog error.
    const inputsField = screen.getByLabelText(
      /Run inputs/i
    ) as HTMLTextAreaElement;
    const outputField = screen.getByLabelText(
      /Expected output/i
    ) as HTMLTextAreaElement;
    fireEvent.change(inputsField, {
      target: { value: '{"task": "Edited task"}' },
    });
    fireEvent.change(outputField, {
      target: { value: "Edited expected output" },
    });

    // Clicking Retry refetches the catalog without losing edited values.
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    const select = await screen.findByLabelText(/Target dataset/i);
    expect(select).toHaveValue("datasets/default/code_review_regressions.json");
    expect(mockListEvaluationDatasets).toHaveBeenCalledTimes(2);
    expect(inputsField.value).toBe('{"task": "Edited task"}');
    expect(outputField.value).toBe("Edited expected output");

    // Save sends the preserved edits.
    fireEvent.click(screen.getByRole("button", { name: "Save example" }));
    await waitFor(() => {
      expect(mockAppendLocalDatasetSample).toHaveBeenCalledWith(
        "datasets/default/code_review_regressions.json",
        expect.objectContaining({
          inputs: { task: "Edited task" },
          expected_output: "Edited expected output",
        })
      );
    });
  });

  it("still defaults to Create new dataset when catalog succeeds with zero writable datasets", async () => {
    mockListEvaluationDatasets.mockResolvedValue({
      repository: SAMPLE_DATASETS.repository,
      local: [SAMPLE_DATASETS.local[2]!], // writable: false only
      eval_sets: [],
    });

    renderSheet();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Create new dataset" })
      ).toHaveAttribute("aria-pressed", "true");
    });
    expect(screen.getByLabelText(/Dataset name/i)).toBeInTheDocument();
  });

  it("shows a non-blocking warning when manually switching to Create new dataset during a catalog error", async () => {
    mockListEvaluationDatasets.mockRejectedValue(
      new Error("API 500: catalog offline")
    );
    mockCreateLocalDataset.mockResolvedValue({
      dataset: {
        id: "datasets/default/outage_dataset.json",
        name: "outage_dataset",
        source: "local",
        description: "",
        sample_count: 1,
        writable: true,
      },
      sample_index: 0,
      sample: { id: "run-run_8f3a2c-1" },
    });

    const { onOpenChange } = renderSheet();

    await screen.findByRole("alert");

    fireEvent.click(
      screen.getByRole("button", { name: "Create new dataset" })
    );

    const notice = screen.getByRole("status");
    expect(notice).toHaveTextContent(
      /existing dataset names could not be verified/i
    );

    fireEvent.change(screen.getByLabelText(/Dataset name/i), {
      target: { value: "outage_dataset" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save example" }));

    await waitFor(() => {
      expect(mockCreateLocalDataset).toHaveBeenCalledWith(
        expect.objectContaining({ name: "outage_dataset" })
      );
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("blocks dismissal and disables close, cancel, and mode toggle buttons while saving", async () => {
    let resolveSave!: (value: unknown) => void;
    mockAppendLocalDatasetSample.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        })
    );

    const { onOpenChange } = renderSheet();
    await screen.findByLabelText(/Target dataset/i);

    fireEvent.click(screen.getByRole("button", { name: "Save example" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Saving/i })).toBeDisabled();
    });

    const closeButton = screen.getByRole("button", { name: "Close" });
    const cancelButton = screen.getByRole("button", { name: "Cancel" });
    const existingModeButton = screen.getByRole("button", {
      name: "Existing local dataset",
    });
    const createModeButton = screen.getByRole("button", {
      name: "Create new dataset",
    });

    expect(closeButton).toBeDisabled();
    expect(cancelButton).toBeDisabled();
    expect(existingModeButton).toBeDisabled();
    expect(createModeButton).toBeDisabled();

    // Attempt dismissal via header close button, Escape key, and backdrop click.
    fireEvent.click(closeButton);
    fireEvent.keyDown(document, { key: "Escape", code: "Escape" });
    const overlay = document.querySelector('[data-slot="sheet-overlay"]');
    expect(overlay).not.toBeNull();
    fireEvent.pointerDown(overlay!);
    fireEvent.click(overlay!);

    expect(onOpenChange).not.toHaveBeenCalled();

    // Resolving the save closes the sheet cleanly.
    resolveSave({
      dataset: SAMPLE_DATASETS.local[0],
      sample_index: 12,
      sample: { id: "run-run_8f3a2c-1" },
    });

    await waitFor(() => {
      expect(onOpenChange).toHaveBeenCalledWith(false);
    });
  });

  it("keeps the loaded datasets selectable when a later refresh fails", async () => {
    const { queryClient } = renderSheet();
    const select = await screen.findByLabelText(/Target dataset/i);

    mockListEvaluationDatasets.mockRejectedValue(new Error("API 500: offline"));
    await act(() =>
      queryClient.refetchQueries({ queryKey: ["evaluation-datasets"] })
    );

    expect(mockListEvaluationDatasets).toHaveBeenCalledTimes(2);
    expect(select).toBeInTheDocument();
    expect(
      screen.queryByText(/Could not load local datasets/i)
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save example" })).toBeEnabled();
  });
});
