import { renderHook, waitFor } from "@testing-library/react";
import {
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  useDeleteWorkflow,
  useDuplicateWorkflow,
  useEvaluationDatasets,
  useWorkflowDAG,
  useWorkflowEditor,
  useWorkflows,
} from "../hooks/useWorkflows";
import { useRunDetail, useRuns, useRunsSummary } from "../hooks/useRuns";

const clientMocks = vi.hoisted(() => ({
  listWorkflows: vi.fn(),
  duplicateWorkflow: vi.fn(),
  deleteWorkflow: vi.fn(),
  getWorkflowDAG: vi.fn(),
  getWorkflowEditor: vi.fn(),
  listEvaluationDatasets: vi.fn(),
  listRuns: vi.fn(),
  listRunsPage: vi.fn(),
  getRunDetail: vi.fn(),
  getRunsSummary: vi.fn(),
}));

vi.mock("../api/client", () => clientMocks);

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });

  return function Wrapper({ children }: Readonly<{ children: React.ReactNode }>) {
    return (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
  };
}

describe("workflow hooks", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clientMocks.listWorkflows.mockResolvedValue({ workflows: ["review_flow"] });
    clientMocks.getWorkflowDAG.mockResolvedValue({
      name: "review_flow",
      description: "",
      nodes: [],
      edges: [],
    });
    clientMocks.getWorkflowEditor.mockResolvedValue({
      name: "review_flow",
      description: "",
      source: "name: review_flow",
      nodes: [],
      edges: [],
      steps: [],
      metadata: null,
      read_only: false,
      updated_at: null,
    });
    clientMocks.listEvaluationDatasets.mockResolvedValue({
      repository: [],
      local: [],
      eval_sets: [],
    });
    clientMocks.listRuns.mockResolvedValue([]);
    clientMocks.listRunsPage.mockResolvedValue({
      items: [],
      nextCursor: null,
      totalMatched: 0,
    });
    clientMocks.getRunDetail.mockResolvedValue({ run_id: "run-1" });
    clientMocks.getRunsSummary.mockResolvedValue({
      total_runs: 1,
      success: 1,
      failed: 0,
      avg_duration_ms: 1000,
      workflows: ["review_flow"],
    });
  });

  it("queries workflows, dag/editor, datasets, and run APIs", async () => {
    const wrapper = createWrapper();

    const workflows = renderHook(() => useWorkflows(), { wrapper });
    const dag = renderHook(() => useWorkflowDAG("review_flow"), { wrapper });
    const editor = renderHook(() => useWorkflowEditor("review_flow"), { wrapper });
    const datasets = renderHook(() => useEvaluationDatasets(), { wrapper });
    const runs = renderHook(() => useRuns("review_flow"), { wrapper });
    const runDetail = renderHook(() => useRunDetail("run-1.json"), { wrapper });
    const summary = renderHook(() => useRunsSummary("review_flow"), { wrapper });

    await waitFor(() => expect(workflows.result.current.data).toEqual(["review_flow"]));
    await waitFor(() => expect(dag.result.current.data?.name).toBe("review_flow"));
    await waitFor(() => expect(editor.result.current.data?.name).toBe("review_flow"));
    await waitFor(() => expect(datasets.result.current.data?.repository).toEqual([]));
    await waitFor(() => expect(runs.result.current.data).toEqual([]));
    await waitFor(() => expect(runDetail.result.current.data?.run_id).toBe("run-1"));
    await waitFor(() => expect(summary.result.current.data?.total_runs).toBe(1));
  });

  it("disables workflow queries when required ids are missing", () => {
    const wrapper = createWrapper();

    const dag = renderHook(() => useWorkflowDAG(undefined), { wrapper });
    const editor = renderHook(() => useWorkflowEditor(undefined), { wrapper });
    const runDetail = renderHook(() => useRunDetail(undefined), { wrapper });

    expect(dag.result.current.fetchStatus).toBe("idle");
    expect(editor.result.current.fetchStatus).toBe("idle");
    expect(runDetail.result.current.fetchStatus).toBe("idle");
    expect(clientMocks.getWorkflowDAG).not.toHaveBeenCalled();
    expect(clientMocks.getWorkflowEditor).not.toHaveBeenCalled();
    expect(clientMocks.getRunDetail).not.toHaveBeenCalled();
  });

  it("paginates runs with cursor and pauses live tail past page 1 or with date filters", async () => {
    clientMocks.listRunsPage
      .mockResolvedValueOnce({
        items: [{ filename: "r2.json", run_id: "r2", status: "success" }],
        nextCursor: "cursor-1",
        totalMatched: 2,
      })
      .mockResolvedValueOnce({
        items: [{ filename: "r1.json", run_id: "r1", status: "cancelled" }],
        nextCursor: null,
        totalMatched: 2,
      });

    const wrapper = createWrapper();
    const hook = renderHook(
      () => useRuns("review_flow", { live: true, status: "cancelled" }),
      { wrapper },
    );

    await waitFor(() => expect(hook.result.current.data).toHaveLength(1));
    expect(hook.result.current.totalMatched).toBe(2);
    expect(hook.result.current.hasNextPage).toBe(true);
    expect(hook.result.current.livePaused).toBe(false);

    await hook.result.current.fetchNextPage();

    await waitFor(() => expect(hook.result.current.data).toHaveLength(2));
    expect(hook.result.current.hasNextPage).toBe(false);
    expect(hook.result.current.livePaused).toBe(true);
    expect(clientMocks.listRunsPage).toHaveBeenLastCalledWith(
      expect.objectContaining({
        workflow: "review_flow",
        status: "cancelled",
        cursor: "cursor-1",
        includeTotal: false,
      }),
    );

    // Date-range filter pauses live tail even on page 1.
    const datedHook = renderHook(
      () => useRuns(undefined, { live: true, since: "2026-05-01T00:00:00Z" }),
      { wrapper },
    );
    expect(datedHook.result.current.livePaused).toBe(true);
  });

  it("passes includeTotal: false on recurring page-1 polls while preserving last known totalMatched", async () => {
    clientMocks.listRunsPage
      .mockResolvedValueOnce({
        items: [{ filename: "r2.json", run_id: "r2", status: "success" }],
        nextCursor: "cursor-1",
        totalMatched: 184,
      })
      .mockResolvedValueOnce({
        items: [{ filename: "r3.json", run_id: "r3", status: "success" }],
        nextCursor: "cursor-2",
        totalMatched: null,
      });

    const wrapper = createWrapper();
    const hook = renderHook(() => useRuns("review_flow", { live: true }), { wrapper });

    await waitFor(() => expect(hook.result.current.data).toHaveLength(1));
    expect(hook.result.current.totalMatched).toBe(184);
    expect(clientMocks.listRunsPage).toHaveBeenNthCalledWith(
      1,
      expect.not.objectContaining({ includeTotal: false }),
    );

    await hook.result.current.refetch();

    await waitFor(() => expect(hook.result.current.data?.[0]?.run_id).toBe("r3"));
    expect(clientMocks.listRunsPage).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({
        workflow: "review_flow",
        includeTotal: false,
      }),
    );
    expect(hook.result.current.totalMatched).toBe(184);
    expect(hook.result.current.nextCursor).toBe("cursor-2");
  });

  it("passes scoped workflow, q, and since options through useRunsSummary", async () => {
    clientMocks.getRunsSummary.mockResolvedValue({
      total_runs: 142,
      success: 94,
      failed: 38,
      running: 6,
      cancelled: 4,
      avg_duration_ms: 4200,
      workflows: ["code_review"],
    });

    const wrapper = createWrapper();
    const scoped = renderHook(
      () =>
        useRunsSummary({
          workflow: "code_review",
          q: "timeout",
          since: "2026-05-01T00:00:00Z",
        }),
      { wrapper },
    );

    await waitFor(() => expect(scoped.result.current.data?.total_runs).toBe(142));
    expect(scoped.result.current.data?.running).toBe(6);
    expect(scoped.result.current.data?.cancelled).toBe(4);
    expect(clientMocks.getRunsSummary).toHaveBeenCalledWith({
      workflow: "code_review",
      q: "timeout",
      since: "2026-05-01T00:00:00Z",
      until: undefined,
    });
  });

  it("useDuplicateWorkflow and useDeleteWorkflow invalidate workflows cache on success", async () => {
    clientMocks.duplicateWorkflow.mockResolvedValue({
      name: "review_flow_copy",
      path: "/tmp/review_flow_copy.yaml",
      yaml_text: "name: review_flow_copy\n",
      document: { name: "review_flow_copy", steps: [] },
      step_count: 1,
    });
    clientMocks.deleteWorkflow.mockResolvedValue({
      name: "review_flow_copy",
      deleted: true,
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const wrapper = ({ children }: Readonly<{ children: React.ReactNode }>) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const dupHook = renderHook(() => useDuplicateWorkflow(), { wrapper });
    await dupHook.result.current.mutateAsync({
      sourceName: "review_flow",
      request: { name: "review_flow_copy" },
    });
    expect(clientMocks.duplicateWorkflow).toHaveBeenCalledWith("review_flow", {
      name: "review_flow_copy",
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["workflows"] });

    invalidateSpy.mockClear();

    const delHook = renderHook(() => useDeleteWorkflow(), { wrapper });
    await delHook.result.current.mutateAsync("review_flow_copy");
    expect(clientMocks.deleteWorkflow).toHaveBeenCalledWith("review_flow_copy");
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["workflows"] });
  });
});
