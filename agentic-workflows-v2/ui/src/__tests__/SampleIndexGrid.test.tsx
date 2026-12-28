import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DatasetSampleSummary } from "../api/types";

const mockUseDatasetSamples = vi.fn();

vi.mock("../hooks/useDatasets", () => ({
  useDatasetSamples: (...args: unknown[]) => mockUseDatasetSamples(...args),
}));

import SampleIndexGrid from "../components/datasets/SampleIndexGrid";
import { expectLabelInName } from "./a11yLabelInName";

/** Minimal sample summary with the server's generic "Sample N" title. */
function makeSample(
  overrides: Partial<DatasetSampleSummary> & { sample_index: number }
): DatasetSampleSummary {
  return {
    sample_id: null,
    task_id: null,
    title: `Sample ${overrides.sample_index}`,
    summary: "",
    field_names: [],
    ...overrides,
  };
}

function withSamples(samples: DatasetSampleSummary[]) {
  return {
    data: {
      dataset_source: "repository",
      dataset_id: "swe/bench",
      sample_count: samples.length,
      offset: 0,
      limit: 20,
      samples,
    },
    isLoading: false,
    error: null,
  };
}

function renderGrid(onSelect = vi.fn()) {
  const result = render(
    <SampleIndexGrid
      datasetSource="repository"
      datasetId="swe/bench"
      selectedIndex={null}
      onSelect={onSelect}
    />
  );
  return { onSelect, container: result.container };
}

describe("SampleIndexGrid", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("falls back from a generic title to task_id, sample_id, then summary", () => {
    mockUseDatasetSamples.mockReturnValue(
      withSamples([
        makeSample({
          sample_index: 0,
          task_id: "swe-001",
          summary: "Fix the tokenizer crash",
        }),
        makeSample({
          sample_index: 1,
          sample_id: "s-9",
          summary: "Second row summary",
        }),
        makeSample({ sample_index: 2, summary: "Only a summary here" }),
      ])
    );

    renderGrid();

    // task_id wins; the summary renders as a second dim line.
    expect(screen.getByText("swe-001")).toBeInTheDocument();
    expect(screen.getByText("Fix the tokenizer crash")).toBeInTheDocument();
    // No task_id → sample_id.
    expect(screen.getByText("s-9")).toBeInTheDocument();
    // Neither id → summary becomes the title (no duplicate subtitle).
    expect(screen.getByText("Only a summary here")).toBeInTheDocument();
    expect(screen.queryByText("Sample 2")).not.toBeInTheDocument();
  });

  it("keeps a curated non-generic title as-is", () => {
    mockUseDatasetSamples.mockReturnValue(
      withSamples([
        makeSample({
          sample_index: 0,
          title: "Curated title",
          task_id: "ignored-id",
          summary: "sub text",
        }),
      ])
    );

    renderGrid();

    expect(screen.getByText("Curated title")).toBeInTheDocument();
    expect(screen.getByText("sub text")).toBeInTheDocument();
    expect(screen.queryByText("ignored-id")).not.toBeInTheDocument();
  });

  it("exposes accessible type=button rows that select on click", () => {
    mockUseDatasetSamples.mockReturnValue(
      withSamples([makeSample({ sample_index: 0, task_id: "swe-001" })])
    );

    const { onSelect, container } = renderGrid();
    expectLabelInName(container);

    const row = screen.getByRole("button", { name: /0.*swe-001/i });
    expect(row).toHaveAttribute("type", "button");
    fireEvent.click(row);
    expect(onSelect).toHaveBeenCalledWith(0, row);
  });

  it("surfaces the server detail with a remedy and Retry when samples fail to load", () => {
    const refetch = vi.fn();
    mockUseDatasetSamples.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("API 422: dataset 'swe/bench' has no samples"),
      refetch,
    });

    renderGrid();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(
      /Couldn't load samples\. dataset 'swe\/bench' has no samples/
    );
    expect(alert).toHaveTextContent(/fix the input and try again/i);
    // The raw transport prefix is replaced by human-readable copy.
    expect(alert).not.toHaveTextContent(/API 422/);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("keeps an unreachable API to a quiet note with Retry (the shell banner owns it)", () => {
    const refetch = vi.fn();
    mockUseDatasetSamples.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("API 502: "),
      refetch,
    });

    renderGrid();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Couldn't load samples. The API server is unreachable."
    );
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("pages forward and back with 36px pager controls", () => {
    const samples = Array.from({ length: 20 }, (_, i) =>
      makeSample({ sample_index: i, task_id: `t-${i}` })
    );
    mockUseDatasetSamples.mockReturnValue({
      ...withSamples(samples),
      data: { ...withSamples(samples).data, sample_count: 45 },
    });

    renderGrid();

    const prev = screen.getByRole("button", { name: "Previous page" });
    const next = screen.getByRole("button", { name: "Next page" });
    expect(prev).toBeDisabled();
    expect(next.className).toContain("min-h-9");
    fireEvent.click(next);
    expect(mockUseDatasetSamples).toHaveBeenLastCalledWith(
      "repository",
      "swe/bench",
      20,
      20
    );
  });

  it("falls back to a generic error line for non-Error failures", () => {
    mockUseDatasetSamples.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: "boom",
      refetch: vi.fn(),
    });

    renderGrid();

    expect(screen.getByText(/Couldn't load samples\./)).toBeInTheDocument();
  });
});
