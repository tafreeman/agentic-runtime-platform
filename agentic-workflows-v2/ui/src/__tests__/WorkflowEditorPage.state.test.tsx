import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowEditorPage from "../pages/WorkflowEditorPage";
import type { WorkflowEditorDocument } from "../api/types";

const mockUseWorkflowEditor = vi.fn();
const mockSaveWorkflowEditor = vi.fn();
const mockSaveWorkflowEditorDocument = vi.fn();
const mockValidateWorkflowEditor = vi.fn();
const mockValidateWorkflowEditorDocument = vi.fn();
const mockHealthCheck = vi.fn();

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowEditor: (...args: unknown[]) => mockUseWorkflowEditor(...args),
  useWorkflows: () => ({ data: ["code_review"], isLoading: false }),
  useCreateWorkflow: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useDuplicateWorkflow: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

vi.mock("../api/client", () => ({
  healthCheck: () => mockHealthCheck(),
  exportWorkflow: vi.fn(),
  triggerBlobDownload: vi.fn(),
  saveWorkflowEditor: (...args: unknown[]) => mockSaveWorkflowEditor(...args),
  saveWorkflowEditorDocument: (...args: unknown[]) =>
    mockSaveWorkflowEditorDocument(...args),
  validateWorkflowEditor: (...args: unknown[]) =>
    mockValidateWorkflowEditor(...args),
  validateWorkflowEditorDocument: (...args: unknown[]) =>
    mockValidateWorkflowEditorDocument(...args),
  listPersonas: vi.fn().mockResolvedValue({
    personas: [
      {
        id: "winston_architect",
        name: "Winston",
        role: "architect",
        description: "BMAD-style holistic system architect.",
        tags: ["bmad"],
        prompt_preview: "You are Winston...",
      },
    ],
  }),
  listTools: vi.fn().mockResolvedValue({
    tools: [
      { name: "file_read", description: "Read a file", tiers: [0, 1, 2] },
      { name: "web_search", description: "Search the web", tiers: [2, 3] },
    ],
  }),
  listObservers: vi.fn().mockResolvedValue({
    observers: [
      { id: "trace", description: "Engine trace adapter." },
      { id: "websocket", description: "Live UI streaming." },
      { id: "scoring", description: "Per-step scoring." },
    ],
  }),
  probeModels: vi.fn().mockResolvedValue({
    available_providers: [],
    unavailable_providers: [],
    tier_defaults: {},
    models: [
      { id: "gh:openai/gpt-4o-mini", provider: "gh", tier: 2, available: true },
    ],
    no_llm_mode: true,
  }),
}));

vi.mock("../components/dag/WorkflowDAG", () => ({
  default: ({
    dagNodes,
    dagEdges,
    onNodeClick,
    onEdgeClick,
    onConnect,
  }: {
    dagNodes: Array<{ id: string }>;
    dagEdges: Array<{ id?: string; source: string; target: string; label?: string | null }>;
    onNodeClick?: (stepName: string) => void;
    onEdgeClick?: (edgeId: string) => void;
    onConnect?: (source: string, target: string) => void;
  }) => (
    <div>
      {dagNodes.map((node) => (
        <button
          key={node.id}
          type="button"
          onClick={() => onNodeClick?.(node.id)}
        >
          {node.id}
        </button>
      ))}
      {dagNodes.length > 2 && (
        <button
          type="button"
          data-testid="connect-ingest-step_3"
          onClick={() => onConnect?.("ingest", "step_3")}
        >
          connect
        </button>
      )}
      {dagEdges.map((edge) => {
        const id = edge.id ?? `${edge.source}->${edge.target}`;
        return (
          <button
            key={id}
            type="button"
            data-testid={`edge-${id}`}
            onClick={() => onEdgeClick?.(id)}
          >
            edge {id} {edge.label ?? ""}
          </button>
        );
      })}
    </div>
  ),
}));

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  const renderTree = () => (
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/workflows/review/edit"]}>
        <Routes>
          <Route path="/workflows/:name/edit" element={<WorkflowEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );

  return { ...render(renderTree()), renderTree };
}

function makeDocument(): Record<string, unknown> {
  return {
    name: "review",
    description: "Workflow editor test fixture",
    steps: [
      {
        name: "ingest",
        agent: "tier1_collector",
        description: "Collect source inputs",
        depends_on: [],
        inputs: {},
        outputs: { report: "report_ctx" },
        prompt_file: "ingest.md",
        tools: ["file_read"],
      },
      {
        name: "review",
        agent: "tier2_reviewer",
        description: "Review collected inputs",
        depends_on: ["ingest"],
        inputs: { report: "${steps.ingest.outputs.report}" },
        outputs: {},
        when: "inputs.ready",
      },
    ],
  };
}

function makeEditorData(): WorkflowEditorDocument {
  return {
    name: "review",
    description: "Workflow editor test fixture",
    source: "name: review\n",
    nodes: [
      {
        id: "ingest",
        agent: "tier1_collector",
        description: "Collect source inputs",
        depends_on: [],
        tier: null,
      },
      {
        id: "review",
        agent: "tier2_reviewer",
        description: "Review collected inputs",
        depends_on: ["ingest"],
        tier: null,
      },
    ],
    edges: [{ source: "ingest", target: "review" }],
    steps: [],
    document: makeDocument(),
  };
}
describe("WorkflowEditorPage state characterization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "0.1.0", no_llm_mode: true });
    mockUseWorkflowEditor.mockReturnValue({
      data: makeEditorData(),
      isLoading: false,
      isError: false,
      error: null,
    });
  });

  it("selects the first node on load and shows its id in the inspector", () => {
    renderPage();
    expect(screen.getByText("Configure step")).toBeInTheDocument();
    expect(screen.getByText("2 steps · 1 edges")).toBeInTheDocument();
    expect(screen.getAllByText("not validated")).toHaveLength(2);
  });

  it("renders blocking validation issues with separate blocking and warning counts", async () => {
    mockValidateWorkflowEditorDocument.mockResolvedValue({
      valid: false,
      issues: [
        { level: "error", message: "bad step", path: "steps[0]" },
        { level: "warning", message: "meh", path: null },
      ],
    });
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: /validate/i }));
    await waitFor(() => expect(screen.getByText("bad step")).toBeInTheDocument());
    expect(screen.getByText("steps[0]")).toBeInTheDocument();
    expect(screen.getByText("meh")).toBeInTheDocument();
    expect(screen.getAllByText("1 blocking · 1 warning").length).toBeGreaterThan(0);
    expect(mockValidateWorkflowEditorDocument).toHaveBeenCalledWith(
      "review",
      expect.objectContaining({ name: "review" })
    );
  });

  it("shows an amber warning badge when only warnings are reported", async () => {
    mockValidateWorkflowEditorDocument.mockResolvedValue({
      valid: true,
      issues: [{ level: "warning", message: "just a warning" }],
    });
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: /validate/i }));
    await waitFor(() => expect(screen.getByText("just a warning")).toBeInTheDocument());
    const warningBadges = screen.getAllByText("1 warning");
    expect(warningBadges.length).toBeGreaterThan(0);
    for (const badgeEl of warningBadges) {
      expect(badgeEl.className).toContain("text-el-warning");
      expect(badgeEl.className).not.toContain("text-el-success");
    }
    expect(screen.queryByTestId("editor-top-error-banner")).not.toBeInTheDocument();
  });

  it("patches an edge mapping and the target condition", () => {
    renderPage();
    fireEvent.click(screen.getByTestId("edge-ingest->review"));
    fireEvent.change(screen.getByLabelText("report"), {
      target: { value: "${steps.ingest.outputs.other}" },
    });
    expect(screen.getByLabelText("report")).toHaveValue("${steps.ingest.outputs.other}");
    fireEvent.change(screen.getByLabelText("Target condition (when)"), {
      target: { value: "" },
    });
    expect(screen.getByLabelText("Target condition (when)")).toHaveValue("");
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
  });

  it("selects the new edge after connecting two steps", () => {
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    fireEvent.click(screen.getByTestId("connect-ingest-step_3"));
    expect(screen.getByText("Configure edge")).toBeInTheDocument();
    expect(screen.getByText("ingest->step_3")).toBeInTheDocument();
  });

  it("clears the selection after deleting the selected step", async () => {
    renderPage();
    fireEvent.click(screen.getByLabelText("Delete step ingest"));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^delete step$/i }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(
      screen.getByText("Select a step or edge in the graph to configure it.")
    ).toBeInTheDocument();
    expect(screen.getByText("1 steps · 0 edges")).toBeInTheDocument();
  });

  it("preserves unsaved visual edits across a Visual -> YAML -> Visual round-trip", () => {
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    expect(screen.getByText(/^3 steps · \d+ edges$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(
      (screen.getByLabelText("Workflow source") as HTMLTextAreaElement).value
    ).toContain("step_3");
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "visual" }));
    expect(screen.getByText(/^3 steps · \d+ edges$/)).toBeInTheDocument();
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
  });

  it("keeps the current selection and preserves dirty drafts when fresh data arrives", () => {
    const first = makeEditorData();
    mockUseWorkflowEditor.mockReturnValue({ data: first, isLoading: false, isError: false, error: null });
    const { rerender, renderTree } = renderPage();
    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    mockUseWorkflowEditor.mockReturnValue({
      data: { ...makeEditorData(), updated_at: "2026-07-07T12:00:00Z" },
      isLoading: false,
      isError: false,
      error: null,
    });
    rerender(renderTree());
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "step_3" })).toBeInTheDocument();
  });

  it("shows loading, error with retry, unreachable status, and empty states", () => {
    mockUseWorkflowEditor.mockReturnValue({ data: undefined, isLoading: true, isError: false, error: null, refetch: vi.fn() });
    const a = renderPage();
    expect(screen.getByText("Loading workflow editor...")).toBeInTheDocument();
    a.unmount();
    const refetch = vi.fn();
    mockUseWorkflowEditor.mockReturnValue({ data: undefined, isLoading: false, isError: true, error: new Error("boom"), refetch });
    const b = renderPage();
    expect(screen.getByText("Unable to load workflow editor.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
    b.unmount();
    const unreachableRefetch = vi.fn();
    mockUseWorkflowEditor.mockReturnValue({ data: undefined, isLoading: false, isError: true, error: new TypeError("Failed to fetch"), refetch: unreachableRefetch });
    const c = renderPage();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Unable to load workflow editor. The API server is unreachable.",
    );
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(unreachableRefetch).toHaveBeenCalledTimes(1);
    c.unmount();
    mockUseWorkflowEditor.mockReturnValue({ data: undefined, isLoading: false, isError: false, error: null, refetch: vi.fn() });
    renderPage();
    expect(screen.getByText("No workflow editor data available.")).toBeInTheDocument();
  });
});
