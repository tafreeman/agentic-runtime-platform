import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WorkflowEditorDocument } from "../api/types";
import { initialEditorState, type EditorState } from "../pages/workflowEditor/editorState";
import { useWorkflowEditorMutations } from "../pages/workflowEditor/useWorkflowEditorMutations";

const mockSaveWorkflowEditor = vi.fn();
const mockSaveWorkflowEditorDocument = vi.fn();
const mockValidateWorkflowEditor = vi.fn();
const mockValidateWorkflowEditorDocument = vi.fn();
const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();
const mockToastWarning = vi.fn();

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
    warning: (...args: unknown[]) => mockToastWarning(...args),
  },
}));

vi.mock("../api/client", () => ({
  saveWorkflowEditor: (...args: unknown[]) => mockSaveWorkflowEditor(...args),
  saveWorkflowEditorDocument: (...args: unknown[]) =>
    mockSaveWorkflowEditorDocument(...args),
  validateWorkflowEditor: (...args: unknown[]) =>
    mockValidateWorkflowEditor(...args),
  validateWorkflowEditorDocument: (...args: unknown[]) =>
    mockValidateWorkflowEditorDocument(...args),
}));

function makeWorkflow(): WorkflowEditorDocument {
  return {
    name: "review",
    description: "Updated workflow",
    source: "name: review\nsteps:\n  - name: step_1\n",
    nodes: [{ id: "step_1", agent: "tier1", description: "", depends_on: [], tier: null }],
    edges: [],
    steps: [],
    document: { name: "review", steps: [{ name: "step_1" }] },
    updated_at: "2026-12-28T12:00:00Z",
  };
}

describe("useWorkflowEditorMutations", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("updates workflow-editor cache, invalidates queries, and emits success toast on save", async () => {
    const savedWorkflow = makeWorkflow();
    mockSaveWorkflowEditorDocument.mockResolvedValue({
      saved: true,
      workflow: savedWorkflow,
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const dispatch = vi.fn();

    const state: EditorState = {
      ...initialEditorState,
      mode: "visual",
      draftDocument: { name: "review", steps: [{ name: "step_1" }] },
      savedDocument: { name: "review", steps: [] },
    };

    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () => useWorkflowEditorMutations("review", state, dispatch),
      { wrapper },
    );

    act(() => {
      result.current.saveMutation.mutate();
    });

    await waitFor(() => {
      expect(result.current.saveMutation.isSuccess).toBe(true);
    });

    expect(dispatch).toHaveBeenCalledWith(
      expect.objectContaining({ type: "saved", workflow: savedWorkflow }),
    );
    expect(queryClient.getQueryData(["workflow-editor", "review"])).toEqual(
      savedWorkflow,
    );
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: ["workflow-dag", "review"],
    });
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: ["workflows"],
    });
    expect(mockToastSuccess).toHaveBeenCalledWith('Saved workflow "review"');
  });

  it("emits failure toast via toastFailure when save fails", async () => {
    mockSaveWorkflowEditorDocument.mockRejectedValue(
      new Error('API 400: {"detail":"step summarize_review references unknown output"}')
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const dispatch = vi.fn();
    const state: EditorState = {
      ...initialEditorState,
      mode: "visual",
      draftDocument: { name: "review", steps: [{ name: "step_1" }] },
    };
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () => useWorkflowEditorMutations("review", state, dispatch),
      { wrapper }
    );

    act(() => {
      result.current.saveMutation.mutate();
    });

    await waitFor(() => {
      expect(result.current.saveMutation.isError).toBe(true);
    });
    expect(mockToastError).toHaveBeenCalledWith(
      "step summarize_review references unknown output.",
      expect.objectContaining({ description: "Fix the input and try again." })
    );
  });

  it("emits success, warning, and error toasts with View issues action on validate", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const dispatch = vi.fn();
    const onViewIssues = vi.fn();
    const state: EditorState = {
      ...initialEditorState,
      mode: "visual",
      draftDocument: { name: "review", steps: [{ name: "step_1" }] },
    };
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () =>
        useWorkflowEditorMutations("review", state, dispatch, {
          onViewIssues,
        }),
      { wrapper }
    );

    // 1. Clean validation pass -> toast.success
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: true,
      issues: [],
    });
    act(() => {
      result.current.validateMutation.mutate();
    });
    await waitFor(() => {
      expect(mockToastSuccess).toHaveBeenCalledWith(
        "Workflow is valid",
        expect.objectContaining({ description: "No schema or graph issues found." })
      );
    });

    // 2. Warnings only -> toast.warning with View issues action
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: true,
      issues: [{ level: "warning", message: "unused output" }],
    });
    act(() => {
      result.current.validateMutation.mutate();
    });
    await waitFor(() => {
      expect(mockToastWarning).toHaveBeenCalledWith(
        "Workflow is valid with 1 warning",
        expect.objectContaining({
          action: expect.objectContaining({ label: "View issues" }),
        })
      );
    });

    // 3. Blocking errors -> toast.error with View issues action
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: false,
      issues: [{ level: "error", message: "missing output" }],
    });
    act(() => {
      result.current.validateMutation.mutate();
    });
    await waitFor(() => {
      expect(mockToastError).toHaveBeenCalledWith(
        "Validation found 1 blocking error",
        expect.objectContaining({
          action: expect.objectContaining({ label: "View issues" }),
        })
      );
    });

    const errorCallOptions = mockToastError.mock.calls[0]?.[1] as {
      action?: { onClick: () => void };
    };
    errorCallOptions.action?.onClick();
    expect(onViewIssues).toHaveBeenCalledTimes(1);
  });
});
