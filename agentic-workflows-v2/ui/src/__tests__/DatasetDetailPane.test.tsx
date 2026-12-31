import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mockUseDatasetSampleDetail = vi.fn();
const mockUseWorkflows = vi.fn();

vi.mock("../hooks/useDatasets", () => ({
  useDatasetSampleDetail: (...args: unknown[]) =>
    mockUseDatasetSampleDetail(...args),
}));

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflows: () => mockUseWorkflows(),
}));

import DatasetDetailPane from "../components/datasets/DatasetDetailPane";
import { expectLabelInName } from "./a11yLabelInName";

function renderPane() {
  return render(
    <MemoryRouter>
      <DatasetDetailPane
        datasetSource="repository"
        datasetId="swe/bench"
        sampleIndex={2}
      />
    </MemoryRouter>
  );
}

describe("DatasetDetailPane", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseDatasetSampleDetail.mockReturnValue({
      data: {
        dataset_source: "repository",
        dataset_id: "swe/bench",
        sample_index: 2,
        sample_id: "s-2",
        task_id: "swe-002",
        field_names: ["prompt"],
        summary: "A sample summary",
        sample: { prompt: "do the thing" },
        dataset_meta: { source: "repo" },
        workflow_preview: null,
      },
      isLoading: false,
      error: null,
    });
    mockUseWorkflows.mockReturnValue({
      data: ["review_flow", "other_flow"],
      isLoading: false,
    });
  });

  it("links 'configure run' to the exact run-prefill deep link", () => {
    renderPane();

    expect(screen.getByTestId("run-with-sample")).toBeInTheDocument();
    // First workflow is preselected; dataset id is URL-encoded.
    expect(screen.getByTestId("run-with-sample-link")).toHaveAttribute(
      "href",
      "/workflows/review_flow?eval_source=repository&eval_dataset=swe%2Fbench&samples=2"
    );
  });

  it("updates the deep link when another workflow is selected", () => {
    renderPane();

    fireEvent.change(screen.getByTestId("run-with-sample-workflow"), {
      target: { value: "other_flow" },
    });

    expect(screen.getByTestId("run-with-sample-link")).toHaveAttribute(
      "href",
      "/workflows/other_flow?eval_source=repository&eval_dataset=swe%2Fbench&samples=2"
    );
  });

  it("hides the configure-run link when no workflows exist", () => {
    mockUseWorkflows.mockReturnValue({ data: [], isLoading: false });

    renderPane();

    expect(
      screen.queryByTestId("run-with-sample-link")
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("run-with-sample-workflow")).toBeDisabled();
  });

  it("labels the metadata toggle for assistive tech", () => {
    const { container } = renderPane();
    expectLabelInName(container);

    const toggle = screen.getByRole("button", {
      name: "Show dataset metadata",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const closedControlsId = toggle.getAttribute("aria-controls");
    if (closedControlsId) {
      expect(document.getElementById(closedControlsId)).not.toBeNull();
    }
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("button", { name: "Hide dataset metadata" })
    ).toBe(toggle);
    const openControlsId = toggle.getAttribute("aria-controls");
    expect(openControlsId).toBeTruthy();
    expect(document.getElementById(openControlsId!)).toBeVisible();
    expectLabelInName(container);
  });

  it("explains a failed sample load with the server detail, remedy, and Retry button", () => {
    const refetch = vi.fn();
    mockUseDatasetSampleDetail.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('API 404: {"detail": "sample 2 out of range"}'),
      refetch,
    });

    renderPane();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't load sample\. Not found: sample 2 out of range/);
    expect(alert).toHaveTextContent(/check the name or link/i);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("keeps an unreachable API to a quiet note with Retry", () => {
    const refetch = vi.fn();
    mockUseDatasetSampleDetail.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new TypeError("Failed to fetch"),
      refetch,
    });

    renderPane();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Couldn't load sample. The API server is unreachable.",
    );
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  describe("string field expand and copy controls", () => {
    const originalClipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );

    afterEach(() => {
      vi.useRealTimers();
      if (originalClipboardDescriptor) {
        Object.defineProperty(navigator, "clipboard", originalClipboardDescriptor);
      } else {
        delete (navigator as { clipboard?: unknown }).clipboard;
      }
    });

    it("renders short strings (<= 200 chars) in full without an expand toggle", () => {
      const exact200 = "a".repeat(200);
      mockUseDatasetSampleDetail.mockReturnValue({
        data: {
          dataset_source: "repository",
          dataset_id: "swe/bench",
          sample_index: 2,
          sample_id: "s-2",
          task_id: "swe-002",
          field_names: ["prompt", "count", "meta"],
          summary: null,
          sample: { prompt: exact200, count: 42, meta: { nested: "value" } },
          dataset_meta: { source: "repo" },
          workflow_preview: null,
        },
        isLoading: false,
        error: null,
      });

      const { container } = renderPane();

      expect(screen.getByText(exact200)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /show more/i })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /show less/i })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Copy prompt" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Copy count" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Copy meta" })).not.toBeInTheDocument();
      expectLabelInName(container);
    });

    it("expands and collapses long string fields (> 200 chars) in a scrollable region", () => {
      const prefix = "P".repeat(200);
      const suffix = "TAIL_SENTINEL_12345" + "x".repeat(31);
      const longPrompt = prefix + suffix;
      mockUseDatasetSampleDetail.mockReturnValue({
        data: {
          dataset_source: "repository",
          dataset_id: "swe/bench",
          sample_index: 2,
          sample_id: "s-2",
          task_id: "swe-002",
          field_names: ["prompt"],
          summary: null,
          sample: { prompt: longPrompt },
          dataset_meta: { source: "repo" },
          workflow_preview: null,
        },
        isLoading: false,
        error: null,
      });

      const { container } = renderPane();

      expect(screen.getByText(`${prefix}…`)).toBeInTheDocument();
      expect(screen.queryByText(longPrompt)).not.toBeInTheDocument();

      const expandBtn = screen.getByRole("button", {
        name: `Show more (${suffix.length} more chars)`,
      });
      expect(expandBtn).toHaveAttribute("aria-expanded", "false");
      expectLabelInName(container);

      fireEvent.click(expandBtn);

      const region = screen.getByRole("region", { name: "prompt value" });
      expect(region).toHaveTextContent(longPrompt);
      expect(region).toHaveAttribute("tabindex", "0");
      expect(region).toHaveClass("max-h-96", "overflow-y-auto", "whitespace-pre-wrap", "break-words");

      const collapseBtn = screen.getByRole("button", { name: "Show less" });
      expect(collapseBtn).toHaveAttribute("aria-expanded", "true");
      expectLabelInName(container);

      fireEvent.click(collapseBtn);

      expect(screen.getByText(`${prefix}…`)).toBeInTheDocument();
      expect(screen.queryByRole("region", { name: "prompt value" })).not.toBeInTheDocument();
      expect(
        screen.getByRole("button", {
          name: `Show more (${suffix.length} more chars)`,
        }),
      ).toHaveAttribute("aria-expanded", "false");
    });

    it("copies the full untruncated string while collapsed and shows 1200ms Copied confirmation", async () => {
      vi.useFakeTimers();
      const writeText = vi.fn().mockResolvedValue(undefined);
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText },
      });

      const longPatch = "--- a/query.py\n" + "z".repeat(250);
      mockUseDatasetSampleDetail.mockReturnValue({
        data: {
          dataset_source: "repository",
          dataset_id: "swe/bench",
          sample_index: 2,
          sample_id: "s-2",
          task_id: "swe-002",
          field_names: ["patch"],
          summary: null,
          sample: { patch: longPatch },
          dataset_meta: { source: "repo" },
          workflow_preview: null,
        },
        isLoading: false,
        error: null,
      });

      const { container } = renderPane();

      const copyBtn = screen.getByRole("button", { name: "Copy patch" });
      expectLabelInName(container);

      await act(async () => {
        fireEvent.click(copyBtn);
      });

      expect(writeText).toHaveBeenCalledTimes(1);
      expect(writeText).toHaveBeenCalledWith(longPatch);
      expect(screen.getByRole("button", { name: "Copied patch" })).toHaveTextContent("Copied");
      expect(screen.getByRole("status")).toHaveTextContent("Copied patch");
      expectLabelInName(container);

      act(() => {
        vi.advanceTimersByTime(1200);
      });

      expect(screen.getByRole("button", { name: "Copy patch" })).toHaveTextContent("Copy");
      expect(screen.getByRole("status")).toHaveTextContent("");
    });

    it.each([
      ["is unavailable", undefined],
      ["refuses the write", { writeText: vi.fn().mockRejectedValue(new Error("denied")) }],
    ])("keeps the Copy label when the clipboard %s", async (_case, clipboard) => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: clipboard,
      });

      renderPane();

      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Copy prompt" }));
      });

      expect(screen.getByRole("button", { name: "Copy prompt" })).toHaveTextContent("Copy");
      expect(screen.queryByRole("button", { name: "Copied prompt" })).not.toBeInTheDocument();
      expect(screen.getByRole("status")).toHaveTextContent("");
    });

    it("resets expanded string fields back to collapsed when switching samples", () => {
      const sampleTwoPrompt = "A".repeat(240);
      const sampleThreePrompt = "B".repeat(260);
      mockUseDatasetSampleDetail.mockImplementation(
        (_source: string, _id: string, index: number) => ({
          data: {
            dataset_source: "repository",
            dataset_id: "swe/bench",
            sample_index: index,
            sample_id: `s-${index}`,
            task_id: `swe-00${index}`,
            field_names: ["prompt"],
            summary: null,
            sample: { prompt: index === 2 ? sampleTwoPrompt : sampleThreePrompt },
            dataset_meta: { source: "repo" },
            workflow_preview: null,
          },
          isLoading: false,
          error: null,
        }),
      );

      const { rerender } = render(
        <MemoryRouter>
          <DatasetDetailPane
            datasetSource="repository"
            datasetId="swe/bench"
            sampleIndex={2}
          />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByRole("button", { name: "Show more (40 more chars)" }));
      expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute(
        "aria-expanded",
        "true",
      );

      rerender(
        <MemoryRouter>
          <DatasetDetailPane
            datasetSource="repository"
            datasetId="swe/bench"
            sampleIndex={3}
          />
        </MemoryRouter>,
      );

      expect(screen.queryByRole("button", { name: "Show less" })).not.toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "Show more (60 more chars)" }),
      ).toHaveAttribute("aria-expanded", "false");
    });
  });
});
