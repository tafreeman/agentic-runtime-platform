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

  it("updates workflow-editor cache and invalidates workflow-dag and workflows on save", async () => {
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
  });
});
