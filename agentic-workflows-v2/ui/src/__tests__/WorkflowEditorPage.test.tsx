import { createContext, useContext } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowEditorPage from "../pages/WorkflowEditorPage";
import type {
  RunDetail,
  RunSummary,
  StepReplayStreamEvent,
  WorkflowEditorDocument,
} from "../api/types";
import { expectLabelInName } from "./a11yLabelInName";

const mockUseWorkflowEditor = vi.fn();
const mockUseWorkflows = vi.fn(() => ({ data: ["code_review"], isLoading: false }));
const mockCreateMutateAsync = vi.fn();
const mockDuplicateMutateAsync = vi.fn();
const mockExportWorkflow = vi.fn();
const mockTriggerBlobDownload = vi.fn();
const mockSaveWorkflowEditor = vi.fn();
const mockSaveWorkflowEditorDocument = vi.fn();
const mockValidateWorkflowEditor = vi.fn();
const mockValidateWorkflowEditorDocument = vi.fn();
const mockHealthCheck = vi.fn();
const mockListRuns = vi.fn();
const mockGetRunDetail = vi.fn();
const mockReplayWorkflowStep = vi.fn();
const mockStreamRunEvents = vi.fn();
const mockListPersonas = vi.fn();
const mockListTools = vi.fn();
const mockListObservers = vi.fn();
const mockProbeModels = vi.fn();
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

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowEditor: (...args: unknown[]) => mockUseWorkflowEditor(...args),
  useWorkflows: () => mockUseWorkflows(),
  useCreateWorkflow: () => ({
    mutateAsync: (...args: unknown[]) => mockCreateMutateAsync(...args),
    isPending: false,
  }),
  useDuplicateWorkflow: () => ({
    mutateAsync: (...args: unknown[]) => mockDuplicateMutateAsync(...args),
    isPending: false,
  }),
}));

vi.mock("../api/client", () => ({
  healthCheck: () => mockHealthCheck(),
  exportWorkflow: (...args: unknown[]) => mockExportWorkflow(...args),
  triggerBlobDownload: (...args: unknown[]) => mockTriggerBlobDownload(...args),
  saveWorkflowEditor: (...args: unknown[]) => mockSaveWorkflowEditor(...args),
  saveWorkflowEditorDocument: (...args: unknown[]) =>
    mockSaveWorkflowEditorDocument(...args),
  validateWorkflowEditor: (...args: unknown[]) =>
    mockValidateWorkflowEditor(...args),
  validateWorkflowEditorDocument: (...args: unknown[]) =>
    mockValidateWorkflowEditorDocument(...args),
  listPersonas: (...args: unknown[]) => mockListPersonas(...args),
  listTools: (...args: unknown[]) => mockListTools(...args),
  listObservers: (...args: unknown[]) => mockListObservers(...args),
  probeModels: (...args: unknown[]) => mockProbeModels(...args),
  listRuns: (...args: unknown[]) => mockListRuns(...args),
  getRunDetail: (...args: unknown[]) => mockGetRunDetail(...args),
  replayWorkflowStep: (...args: unknown[]) => mockReplayWorkflowStep(...args),
  streamRunEvents: (...args: unknown[]) => mockStreamRunEvents(...args),
}));

vi.mock("../components/dag/WorkflowDAG", () => ({
  default: ({
    dagNodes,
    dagEdges,
    onNodeClick,
    onEdgeClick,
  }: {
    dagNodes: Array<{ id: string }>;
    dagEdges: Array<{ id?: string; source: string; target: string; label?: string | null }>;
    onNodeClick?: (stepName: string) => void;
    onEdgeClick?: (edgeId: string) => void;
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

const RerenderTickContext = createContext(0);

function EditorRouteHost() {
  useContext(RerenderTickContext);
  return <WorkflowEditorPage />;
}

function renderPage(initialEntries: string[] = ["/workflows/review/edit"]) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const router = createMemoryRouter(
    [
      { path: "/workflows/:name/edit", element: <EditorRouteHost /> },
      { path: "/workflows/:name", element: <div>Workflow detail route</div> },
      { path: "/settings", element: <div>Settings route</div> },
    ],
    { initialEntries },
  );

  let tick = 0;
  const renderTree = () => {
    tick += 1;
    return (
      <QueryClientProvider client={queryClient}>
        <RerenderTickContext.Provider value={tick}>
          <RouterProvider router={router} />
        </RerenderTickContext.Provider>
      </QueryClientProvider>
    );
  };

  return { ...render(renderTree()), queryClient, router, renderTree };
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

describe("WorkflowEditorPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListRuns.mockResolvedValue([]);
    mockGetRunDetail.mockResolvedValue(undefined);
    mockHealthCheck.mockResolvedValue({
      status: "ok",
      version: "0.1.0",
      no_llm_mode: true,
    });
    mockListPersonas.mockResolvedValue({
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
    });
    mockListTools.mockResolvedValue({
      tools: [
        { name: "file_read", description: "Read a file", tiers: [0, 1, 2] },
        { name: "web_search", description: "Search the web", tiers: [2, 3] },
      ],
    });
    mockListObservers.mockResolvedValue({
      observers: [
        { id: "trace", description: "Engine trace adapter." },
        { id: "websocket", description: "Live UI streaming." },
        { id: "scoring", description: "Per-step scoring." },
      ],
    });
    mockProbeModels.mockResolvedValue({
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      models: [
        { id: "gh:openai/gpt-4o-mini", provider: "gh", tier: 2, available: true },
      ],
      no_llm_mode: true,
    });
    mockUseWorkflowEditor.mockReturnValue({
      data: makeEditorData(),
      isLoading: false,
      isError: false,
      error: null,
    });
  });

  it("gives the graph pane an explicit height so React Flow can measure it", () => {
    const { container } = renderPage();

    // React Flow (#004) needs a parent with resolved width AND height. The
    // pane must carry a real height class — min-h/flex-1 chains resolve the
    // h-full canvas root to 0px and the builder canvas renders invisible.
    const pane = container.querySelector('[data-testid="editor-graph-pane"]');
    expect(pane).not.toBeNull();
    expect(pane!.className).toContain("h-[420px]");
    expect(pane!.className).not.toContain("min-h-[380px]");
    expect(pane!.className).not.toContain("flex-1");
  });

  it("renders the graph and selects a node into the inspector", async () => {
    renderPage();

    expect(screen.getByRole("heading", { name: "review" })).toBeInTheDocument();

    // First step selected by default → its agent field is shown.
    expect(screen.getByLabelText("Agent (tierN_role)")).toHaveValue(
      "tier1_collector"
    );

    fireEvent.click(screen.getByRole("button", { name: "review" }));
    expect(screen.getByLabelText("Agent (tierN_role)")).toHaveValue(
      "tier2_reviewer"
    );
    await waitFor(() => {
      expect(screen.getByLabelText("Persona")).toBeInTheDocument();
    });
  });

  it("edits node config fields and saves the structured document", async () => {
    mockSaveWorkflowEditorDocument.mockResolvedValue({
      saved: true,
      workflow: {
        ...makeEditorData(),
        updated_at: "2026-07-07T12:00:00Z",
      },
    });

    renderPage();

    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.7" },
    });
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));

    await waitFor(() => {
      expect(mockSaveWorkflowEditorDocument).toHaveBeenCalledTimes(1);
    });
    const [savedName, savedDocument] = mockSaveWorkflowEditorDocument.mock
      .calls[0] as [string, Record<string, unknown>];
    expect(savedName).toBe("review");
    const steps = savedDocument.steps as Array<Record<string, unknown>>;
    expect(steps[0]!.model_params).toEqual({ temperature: 0.7 });
  });

  it("selects a persona and threads it into the saved document", async () => {
    mockSaveWorkflowEditorDocument.mockResolvedValue({
      saved: true,
      workflow: { ...makeEditorData(), updated_at: "2026-07-07T12:00:00Z" },
    });
    renderPage();

    await waitFor(() => {
      expect(
        screen.getByRole("option", { name: /Winston — architect/ })
      ).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText("Persona"), {
      target: { value: "winston_architect" },
    });
    expect(
      screen.getByText("BMAD-style holistic system architect.")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => {
      expect(mockSaveWorkflowEditorDocument).toHaveBeenCalled();
    });
    const savedDocument = mockSaveWorkflowEditorDocument.mock
      .calls[0]![1] as Record<string, unknown>;
    const steps = savedDocument.steps as Array<Record<string, unknown>>;
    expect(steps[0]!.persona).toBe("winston_architect");
  });

  it("opens the edge inspector with mappings and removes the edge", () => {
    renderPage();

    fireEvent.click(screen.getByTestId("edge-ingest->review"));

    // Edge inspector shows the data mapping flowing along the edge.
    expect(screen.getByText("Data flowing along this edge")).toBeInTheDocument();
    expect(screen.getByLabelText("report")).toHaveValue(
      "${steps.ingest.outputs.report}"
    );
    expect(screen.getByLabelText("Target condition (when)")).toHaveValue(
      "inputs.ready"
    );

    fireEvent.click(screen.getByRole("button", { name: /remove edge/i }));

    // Edge gone from the canvas; the target node is selected instead.
    expect(screen.queryByTestId("edge-ingest->review")).not.toBeInTheDocument();
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
  });

  it("adds a step and deletes a step through the inspector after confirming", async () => {
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    expect(screen.getByRole("button", { name: "step_3" })).toBeInTheDocument();

    // The new step is selected; clicking delete opens confirmation dialog.
    fireEvent.click(screen.getByLabelText("Delete step step_3"));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^delete step$/i }));

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: "step_3" })
    ).not.toBeInTheDocument();
    expect(mockToastSuccess).toHaveBeenCalledWith('Deleted step "step_3"');
  });

  it("validates and saves raw YAML in yaml mode", async () => {
    mockValidateWorkflowEditor.mockResolvedValue({
      valid: true,
      issues: [],
      workflow: undefined,
    });
    mockSaveWorkflowEditor.mockResolvedValue({
      saved: true,
      workflow: {
        ...makeEditorData(),
        source: "name: review\nsteps: []\n",
        updated_at: "2026-07-07T12:00:00Z",
      },
    });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    fireEvent.change(screen.getByLabelText("Workflow source"), {
      target: { value: "name: review\nsteps: []\n" },
    });

    fireEvent.click(screen.getByRole("button", { name: /validate/i }));
    await waitFor(() => {
      expect(mockValidateWorkflowEditor).toHaveBeenCalledWith("review", {
        source: "name: review\nsteps: []\n",
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => {
      expect(mockSaveWorkflowEditor).toHaveBeenCalledWith("review", {
        source: "name: review\nsteps: []\n",
      });
    });
    expect(screen.getByText(/Last saved/)).toBeInTheDocument();
  });

  it("syncs unsaved edits losslessly between Visual and YAML modes without prompting or saving", () => {
    renderPage();

    // Dirty the visual draft.
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.9" },
    });
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();

    // Visual -> YAML transfers edits into the YAML editor, keeps Unsaved changes, and never saves.
    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    const yamlInput = screen.getByLabelText("Workflow source") as HTMLTextAreaElement;
    expect(yamlInput.value).toContain("temperature: 0.9");
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    expect(mockSaveWorkflowEditor).not.toHaveBeenCalled();
    expect(mockSaveWorkflowEditorDocument).not.toHaveBeenCalled();

    // Invalid YAML blocks switching back to Visual and shows an inline error.
    fireEvent.change(yamlInput, {
      target: { value: "name: review\nsteps:\n  - [broken" },
    });
    fireEvent.click(screen.getByRole("button", { name: "visual" }));
    expect(screen.getByLabelText("Workflow source")).toBeInTheDocument();
    expect(screen.getByText(/Invalid YAML/i)).toBeInTheDocument();

    // Valid YAML edit transfers back to Visual without prompting and updates the inspector.
    fireEvent.change(screen.getByLabelText("Workflow source"), {
      target: {
        value:
          "name: review\nsteps:\n  - name: ingest\n    agent: tier3_architect\n    depends_on: []\n    inputs: {}\n    outputs: {}\n",
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "visual" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Agent (tierN_role)")).toHaveValue(
      "tier3_architect"
    );
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    expect(mockSaveWorkflowEditor).not.toHaveBeenCalled();
    expect(mockSaveWorkflowEditorDocument).not.toHaveBeenCalled();
  });

  it("renames a step inline, validates blank/duplicate names, and cascades references", () => {
    renderPage();

    const stepNameInput = screen.getByLabelText("Step name");
    expect(stepNameInput).toHaveValue("ingest");

    // Blank name shows inline validation error and keeps existing step name.
    expect(stepNameInput).not.toHaveAttribute("aria-invalid");
    fireEvent.change(stepNameInput, { target: { value: "" } });
    expect(stepNameInput).toHaveAttribute("aria-invalid", "true");
    const blankNameErrorId = stepNameInput.getAttribute("aria-describedby");
    expect(blankNameErrorId).toBeTruthy();
    const blankNameAlert = document.getElementById(blankNameErrorId!);
    expect(blankNameAlert).toHaveAttribute("role", "alert");
    expect(blankNameAlert).toHaveTextContent(/Step name cannot be blank/i);
    expect(screen.getByRole("button", { name: "ingest" })).toBeInTheDocument();

    // Duplicate name shows inline validation error.
    fireEvent.change(stepNameInput, { target: { value: "review" } });
    expect(stepNameInput).toHaveAttribute("aria-invalid", "true");
    const dupNameErrorId = stepNameInput.getAttribute("aria-describedby");
    expect(dupNameErrorId).toBeTruthy();
    const dupNameAlert = document.getElementById(dupNameErrorId!);
    expect(dupNameAlert).toHaveAttribute("role", "alert");
    expect(dupNameAlert).toHaveTextContent(
      /A step named "review" already exists/i
    );

    // Valid rename commits on blur, updates canvas node, stays selected, and cascades edge/input references.
    fireEvent.change(stepNameInput, { target: { value: "parse_diff" } });
    expect(stepNameInput).not.toHaveAttribute("aria-invalid");
    expect(stepNameInput).not.toHaveAttribute("aria-describedby");
    expect(
      screen.queryByText(/Step name cannot be blank|already exists/i)
    ).not.toBeInTheDocument();
    // Before blur/Enter, the graph still shows the original name.
    expect(screen.getByRole("button", { name: "ingest" })).toBeInTheDocument();
    fireEvent.blur(stepNameInput);
    expect(screen.getByRole("button", { name: "parse_diff" })).toBeInTheDocument();
    expect(screen.getByTestId("edge-parse_diff->review")).toBeInTheDocument();

    // Check downstream input mapping was cascaded.
    fireEvent.click(screen.getByTestId("edge-parse_diff->review"));
    expect(screen.getByLabelText("report")).toHaveValue(
      "${steps.parse_diff.outputs.report}"
    );
  });

  it("adds, edits, and removes step inputs and outputs in NodeInspector and reflects them in YAML", () => {
    renderPage();

    // Add an input row on "ingest".
    fireEvent.click(screen.getByRole("button", { name: "+ add input" }));
    fireEvent.change(screen.getByLabelText("Input key 1"), {
      target: { value: "diff_text" },
    });
    fireEvent.change(screen.getByLabelText("Input value 1"), {
      target: { value: "${inputs.raw_diff}" },
    });

    // Add an output row on "ingest" (it already has "report: report_ctx").
    fireEvent.click(screen.getByRole("button", { name: "+ add output" }));
    fireEvent.change(screen.getByLabelText("Output key 2"), {
      target: { value: "findings" },
    });
    fireEvent.change(screen.getByLabelText("Output value 2"), {
      target: { value: "string" },
    });

    // Remove the original "report" output row.
    fireEvent.click(screen.getByLabelText("Remove output report"));

    // Switch to YAML and verify serialized output immediately reflects all I/O edits.
    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    const yamlText = (
      screen.getByLabelText("Workflow source") as HTMLTextAreaElement
    ).value;
    expect(yamlText).toContain("diff_text: ${inputs.raw_diff}");
    expect(yamlText).toContain("findings: string");
    expect(yamlText).not.toContain("report_ctx");
  });

  it("links NodeInspector KeyValueSection key inputs to row FieldError alerts on blank and duplicate keys", () => {
    renderPage();

    // Add two input rows on "ingest"
    fireEvent.click(screen.getByRole("button", { name: "+ add input" }));
    const keyInput1 = screen.getByLabelText("Input key 1");
    expect(keyInput1).not.toHaveAttribute("aria-invalid");
    expect(keyInput1).not.toHaveAttribute("aria-describedby");

    // Enter a valid key then clear it -> blank key error linked via aria-describedby
    fireEvent.change(keyInput1, { target: { value: "diff_text" } });
    fireEvent.change(keyInput1, { target: { value: "   " } });

    expect(keyInput1).toHaveAttribute("aria-invalid", "true");
    const blankKeyErrorId = keyInput1.getAttribute("aria-describedby");
    expect(blankKeyErrorId).toBeTruthy();
    const blankKeyAlert = document.getElementById(blankKeyErrorId!);
    expect(blankKeyAlert).toHaveAttribute("role", "alert");
    expect(blankKeyAlert).toHaveTextContent(/Input key cannot be blank/i);

    // Fix row 1 key -> clears aria-invalid and removes alert
    fireEvent.change(keyInput1, { target: { value: "diff_text" } });
    expect(keyInput1).not.toHaveAttribute("aria-invalid");
    expect(keyInput1).not.toHaveAttribute("aria-describedby");
    expect(document.getElementById(blankKeyErrorId!)).toBeNull();

    // Add second row and duplicate "diff_text" -> duplicate key error linked to row 2's own FieldError
    fireEvent.click(screen.getByRole("button", { name: "+ add input" }));
    const keyInput2 = screen.getByLabelText("Input key 2");
    fireEvent.change(keyInput2, { target: { value: "diff_text" } });

    expect(keyInput2).toHaveAttribute("aria-invalid", "true");
    const dupKeyErrorId = keyInput2.getAttribute("aria-describedby");
    expect(dupKeyErrorId).toBeTruthy();
    expect(dupKeyErrorId).not.toBe(blankKeyErrorId);
    const dupKeyAlert = document.getElementById(dupKeyErrorId!);
    expect(dupKeyAlert).toHaveAttribute("role", "alert");
    expect(dupKeyAlert).toHaveTextContent(/Duplicate input key "diff_text"/i);
  });

  it("adds and removes data mappings on an ordering-only edge in EdgeInspector", () => {
    renderPage();

    // Add a new step after "ingest", creating an ordering-only edge ingest->step_3.
    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    fireEvent.click(screen.getByTestId("edge-ingest->step_3"));
    expect(screen.getByText(/ordering-only dependency/i)).toBeInTheDocument();

    // Add a new data mapping on the edge.
    fireEvent.click(screen.getByRole("button", { name: "+ add mapping" }));
    fireEvent.change(screen.getByLabelText("Mapping input key"), {
      target: { value: "summary" },
    });
    expect(screen.getByLabelText("Mapping expression")).toHaveValue(
      "${steps.ingest.outputs.summary}"
    );
    fireEvent.click(screen.getByRole("button", { name: /^Add$/ }));

    // Edge label updates immediately in deriveGraph.
    expect(screen.getByTestId("edge-ingest->step_3")).toHaveTextContent(
      "edge ingest->step_3 summary"
    );

    // Removing the mapping returns the edge to ordering-only.
    fireEvent.click(screen.getByLabelText("Remove mapping summary"));
    expect(screen.getByText(/ordering-only dependency/i)).toBeInTheDocument();
  });

  it("switches modes without prompting when there are no unsaved changes", () => {
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    expect(screen.getByLabelText("Workflow source")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("guards Back and run config links with AlertDialog when dirty", async () => {
    renderPage();

    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.8" },
    });

    // Clicking Back opens dialog; canceling keeps edits.
    fireEvent.click(screen.getByRole("link", { name: "Back to workflow detail" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Temperature")).toHaveValue(0.8);
    expect(screen.queryByText("Workflow detail route")).not.toBeInTheDocument();

    // Clicking run config opens dialog; confirming navigates to workflow detail without double-prompting.
    fireEvent.click(screen.getByRole("link", { name: /run config/i }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(await screen.findByText("Workflow detail route")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("blocks SPA navigation and browser Back via router blocker when dirty", async () => {
    const { router } = renderPage(["/settings", "/workflows/review/edit"]);

    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.9" },
    });

    // External SPA navigation is blocked by UnsavedChangesDialog.
    await act(async () => {
      await router.navigate("/workflows/review");
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    // Canceling keeps edits intact.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText("Temperature")).toHaveValue(0.9);
    expect(router.state.location.pathname).toBe("/workflows/review/edit");

    // Browser Back is also blocked; confirming completes navigation to /settings.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(await screen.findByText("Settings route")).toBeInTheDocument();
  });

  it("registers a beforeunload prompt only while dirty", () => {
    renderPage();

    const cleanEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(cleanEvent);
    expect(cleanEvent.defaultPrevented).toBe(false);

    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.6" },
    });

    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirtyEvent);
    expect(dirtyEvent.defaultPrevented).toBe(true);
  });

  it("preserves dirty edits on background refetch and offers loading the latest server version", () => {
    const initial = makeEditorData();
    mockUseWorkflowEditor.mockReturnValue({
      data: initial,
      isLoading: false,
      isError: false,
      error: null,
    });
    const { rerender, renderTree } = renderPage();

    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    expect(screen.getByText("3 steps · 2 edges")).toBeInTheDocument();

    const remoteDoc = makeDocument();
    (remoteDoc.steps as Array<Record<string, unknown>>).push({
      name: "remote_step",
      agent: "tier2_reviewer",
      description: "Added on server",
      depends_on: [],
      inputs: {},
      outputs: {},
    });
    mockUseWorkflowEditor.mockReturnValue({
      data: {
        ...makeEditorData(),
        source: "name: review\n# remote update\n",
        document: remoteDoc,
        updated_at: "2026-12-28T12:00:00Z",
      },
      isLoading: false,
      isError: false,
      error: null,
    });
    rerender(renderTree());

    // Local draft is preserved and banner appears.
    expect(screen.getByRole("button", { name: "step_3" })).toBeInTheDocument();
    expect(
      screen.getByText(/A newer version of this workflow is available on the server/i)
    ).toBeInTheDocument();

    // Adopting the remote version loads server steps and clears the banner.
    fireEvent.click(screen.getByRole("button", { name: /Load latest version/i }));
    expect(screen.getByRole("button", { name: "remote_step" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "step_3" })).not.toBeInTheDocument();
    expect(
      screen.queryByText(/A newer version of this workflow is available on the server/i)
    ).not.toBeInTheDocument();
  });

  it("locks editing actions when the workflow is read-only", () => {
    mockUseWorkflowEditor.mockReturnValue({
      data: { ...makeEditorData(), read_only: true },
      isLoading: false,
      isError: false,
      error: null,
    });

    renderPage();

    expect(screen.getByRole("button", { name: /^save$/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /validate/i })).toBeDisabled();
    expect(screen.getByLabelText("Step name")).toBeDisabled();
    expect(screen.getByLabelText("Agent (tierN_role)")).toBeDisabled();
    expect(screen.getByRole("button", { name: "+ add input" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "+ add output" })).toBeDisabled();

    fireEvent.click(screen.getByTestId("edge-ingest->review"));
    expect(screen.getByRole("button", { name: "+ add mapping" })).toBeDisabled();
    expect(screen.getByLabelText("Remove mapping report")).toBeDisabled();
  });

  it("customizes tools and observers via the toggle chips", async () => {
    mockSaveWorkflowEditorDocument.mockResolvedValue({
      saved: true,
      workflow: { ...makeEditorData(), updated_at: "2026-07-07T12:00:00Z" },
    });
    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "file_read" })).toBeInTheDocument();
    });

    // Step "ingest" already customizes tools (["file_read"]) — toggle web_search on.
    fireEvent.click(screen.getByRole("button", { name: "web_search" }));

    // Observers default to all channels; opt into explicit list then drop trace.
    fireEvent.click(
      screen.getByLabelText("customize (off = all channels) for observers"),
    );
    fireEvent.click(screen.getByRole("button", { name: "trace" }));

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => {
      expect(mockSaveWorkflowEditorDocument).toHaveBeenCalled();
    });
    const savedDocument = mockSaveWorkflowEditorDocument.mock
      .calls[0]![1] as Record<string, unknown>;
    const steps = savedDocument.steps as Array<Record<string, unknown>>;
    expect(steps[0]!.tools).toEqual(["file_read", "web_search"]);
    expect(steps[0]!.observers).toEqual(["websocket", "scoring"]);
  });

  it("disables Save and Validate with a visible reason while the API is down", async () => {
    mockHealthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
    renderPage();

    // Dirty the draft so Save would otherwise be enabled.
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.4" },
    });

    const reason = await screen.findByText(/The API server is unreachable\./);
    expect(reason.id).toBeTruthy();
    const save = screen.getByRole("button", { name: /^save$/i });
    const validate = screen.getByRole("button", { name: /validate/i });
    expect(save).toBeDisabled();
    expect(validate).toBeDisabled();
    expect(save).toHaveAttribute("aria-describedby", reason.id);
    expect(validate).toHaveAttribute("aria-describedby", reason.id);
  });

  it("keeps Save available with no API reason while the API is healthy", async () => {
    renderPage();
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.4" },
    });
    await waitFor(() => {
      expect(mockHealthCheck).toHaveBeenCalled();
    });
    const save = screen.getByRole("button", { name: /^save$/i });
    expect(save).toBeEnabled();
    expect(save).not.toHaveAttribute("aria-describedby");
    expect(
      screen.queryByText(/The API server is unreachable\./)
    ).not.toBeInTheDocument();
  });

  it("shows actionable copy instead of the raw error when a save fails", async () => {
    mockSaveWorkflowEditorDocument.mockRejectedValue(new Error("API 502: "));
    renderPage();

    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.2" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));

    expect(
      await screen.findByText(/The API server isn't responding \(HTTP 502\)\./)
    ).toBeInTheDocument();
    expect(screen.queryByText("API 502:")).not.toBeInTheDocument();
  });

  it("keeps the 'not validated' status neutral rather than success-green", () => {
    renderPage();
    const statuses = screen.getAllByText("not validated");
    expect(statuses.length).toBeGreaterThan(0);
    for (const status of statuses) {
      expect(status.className).toContain("text-el-muted");
      expect(status.className).not.toContain("text-el-success");
    }
  });

  it("marks step tiers with the low/mid/high tier tokens", () => {
    // The step strip derives tiers from the raw document's steps.
    const data = makeEditorData();
    const doc = makeDocument();
    const steps = doc.steps as Array<Record<string, unknown>>;
    steps[0]!.tier = "fast";
    steps[1]!.tier = "smart";
    data.document = doc;
    mockUseWorkflowEditor.mockReturnValue({
      data,
      isLoading: false,
      isError: false,
      error: null,
    });
    renderPage();

    // Named aliases keep their text; the mark explains itself (title + sr-only).
    expect(screen.getByText("fast")).toBeInTheDocument();
    expect(screen.getByTitle("fast — capability tier").className).toContain(
      "text-el-tier-low",
    );
    expect(screen.getByTitle("smart — capability tier").className).toContain(
      "text-el-tier-high",
    );
  });

  it("uses the DAG's numbered tier scale (T0–T2 low, T3 mid, T4–T5 high)", () => {
    const data = makeEditorData();
    const doc = makeDocument();
    const steps = doc.steps as Array<Record<string, unknown>>;
    steps[0]!.tier = "t2";
    steps[1]!.tier = "t3";
    data.document = doc;
    mockUseWorkflowEditor.mockReturnValue({
      data,
      isLoading: false,
      isError: false,
      error: null,
    });
    renderPage();

    // T2 is low on the graph nodes, so it must not read as "high" here. The
    // marks use the same short "T2" form as the DAG nodes.
    expect(screen.getByText("T2")).toBeInTheDocument();
    expect(screen.getByTitle("Tier 2 — capability tier").className).toContain(
      "text-el-tier-low",
    );
    expect(screen.getByTitle("Tier 3 — capability tier").className).toContain(
      "text-el-tier-mid",
    );
  });

  it("satisfies WCAG 2.2 SC 2.5.3 Label in Name across inspector controls", async () => {
    const { container } = renderPage();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "file_read" })).toBeInTheDocument();
    });
    expectLabelInName(container);
  });

  it("toggles StepTestDrawer as a non-modal docked panel without a blocking dialog overlay", () => {
    renderPage();

    // Docked panel is mounted on load in collapsed state with no modal dialog.
    const drawer = screen.getByTestId("step-test-drawer");
    expect(drawer).toBeInTheDocument();
    expect(drawer.className).toContain("col-span-full");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByTestId("step-test-drawer-body")).not.toBeInTheDocument();

    const testStepButton = screen.getByRole("button", { name: /test step/i });
    expect(testStepButton).toHaveAttribute("aria-pressed", "false");

    // Expand via header Test step button.
    fireEvent.click(testStepButton);
    expect(testStepButton).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("step-test-drawer-body")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Switch step directly from the docked header selector.
    const stepSelector = screen.getByLabelText("Select step to test");
    expect(stepSelector).toHaveValue("ingest");
    fireEvent.change(stepSelector, { target: { value: "review" } });
    expect(stepSelector).toHaveValue("review");

    // Collapse via the docked header chevron button while staying mounted.
    fireEvent.click(
      screen.getByRole("button", { name: /collapse step test drawer/i })
    );
    expect(screen.getByTestId("step-test-drawer")).toBeInTheDocument();
    expect(screen.queryByTestId("step-test-drawer-body")).not.toBeInTheDocument();
    expect(testStepButton).toHaveAttribute("aria-pressed", "false");
  });

  it("preserves active SSE stream, manual seed edits, and controls across collapse/reopen while allowing live inspector edits", async () => {
    const sampleRuns: RunSummary[] = [
      {
        filename: "20261229_review_run1.json",
        run_id: "review-run1",
        workflow_name: "review",
        status: "success",
        success_rate: 1,
        total_duration_ms: 900,
        step_count: 2,
        failed_step_count: 0,
        start_time: new Date(Date.now() - 60_000).toISOString(),
        end_time: new Date(Date.now() - 59_000).toISOString(),
      },
    ];
    const sampleDetail: RunDetail = {
      run_id: "review-run1",
      workflow_name: "review",
      status: "success",
      success_rate: 1,
      total_duration_ms: 900,
      step_count: 2,
      failed_step_count: 0,
      start_time: new Date(Date.now() - 60_000).toISOString(),
      end_time: new Date(Date.now() - 59_000).toISOString(),
      steps: [
        {
          step_name: "ingest",
          status: "success",
          input: {},
          output: { report: "baseline report" },
        },
      ],
    };
    mockListRuns.mockResolvedValue(sampleRuns);
    mockGetRunDetail.mockResolvedValue(sampleDetail);

    let emitEvent: ((ev: StepReplayStreamEvent) => void) | null = null;
    let capturedSignal: AbortSignal | undefined;
    mockReplayWorkflowStep.mockResolvedValue({
      run_id: "steptest-review-ingest-1",
      status: "pending",
    });
    mockStreamRunEvents.mockImplementation(
      async (
        _runId: string,
        onEvent: (ev: StepReplayStreamEvent) => void,
        signal?: AbortSignal
      ) => {
        emitEvent = onEvent;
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

    renderPage();

    // Expand the docked panel.
    const testStepButton = screen.getByRole("button", { name: /test step/i });
    fireEvent.click(testStepButton);

    await waitFor(() => {
      expect(screen.getByLabelText("Select baseline run")).toHaveValue(
        "20261229_review_run1.json"
      );
    });

    // Customize seed mode, evaluate_when, and manual seed JSON.
    const evaluateWhenCheckbox = screen.getByRole("checkbox", {
      name: /evaluate when condition/i,
    });
    fireEvent.click(evaluateWhenCheckbox);
    expect(evaluateWhenCheckbox).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Manual JSON" }));
    const customSeed = '{\n  "ingest": {\n    "report": "custom"\n  }\n}';
    fireEvent.change(screen.getByLabelText("Seed JSON payload"), {
      target: { value: customSeed },
    });

    // Start streaming replay.
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));
    await waitFor(() => {
      expect(emitEvent).not.toBeNull();
    });

    act(() => {
      emitEvent!({ type: "step_start", step: "ingest", input: { report: "custom" } });
    });

    expect(screen.getByText(/Started ingest/i)).toBeInTheDocument();
    expect(screen.getByTestId("header-step-test-running-badge")).toHaveTextContent(
      /Running/i
    );
    expect(screen.getByTestId("step-test-running-badge")).toHaveTextContent(
      /Running ingest/i
    );

    // Edit inspector fields directly while the replay is streaming (no blocking overlay).
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.5" },
    });
    expect(screen.getByLabelText("Temperature")).toHaveValue(0.5);

    // Collapse the docked panel: stream stays active and running badges stay visible.
    fireEvent.click(testStepButton);
    expect(screen.queryByTestId("step-test-drawer-body")).not.toBeInTheDocument();
    expect(capturedSignal?.aborted).toBe(false);
    expect(screen.getByTestId("header-step-test-running-badge")).toBeInTheDocument();
    expect(screen.getByTestId("step-test-running-badge")).toHaveTextContent(
      /Running ingest/i
    );

    // Reopen the docked panel: stream log and manual seed config are intact.
    fireEvent.click(testStepButton);
    expect(screen.getByText(/Started ingest/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Manual JSON" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    expect(
      screen.getByRole("checkbox", { name: /evaluate when condition/i })
    ).not.toBeChecked();
    expect(
      (screen.getByLabelText("Seed JSON payload") as HTMLTextAreaElement).value
    ).toBe(customSeed);

    // Clicking Stop aborts only the active step replay and logs cancellation.
    fireEvent.click(screen.getByRole("button", { name: /^stop$/i }));
    expect(capturedSignal?.aborted).toBe(true);
    await waitFor(() => {
      expect(screen.getByText(/Cancelled ingest by user/i)).toBeInTheDocument();
    });
    expect(
      screen.queryByTestId("header-step-test-running-badge")
    ).not.toBeInTheDocument();
  });

  it("guards leaving the editor page with UnsavedChangesDialog while a step replay is running", async () => {
    let capturedSignal: AbortSignal | undefined;
    mockReplayWorkflowStep.mockResolvedValue({
      run_id: "steptest-review-ingest-leave",
      status: "pending",
    });
    mockStreamRunEvents.mockImplementation(
      async (
        _runId: string,
        _onEvent: (ev: StepReplayStreamEvent) => void,
        signal?: AbortSignal
      ) => {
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

    renderPage();

    // Open docked panel and start a replay without dirtying the workflow document.
    fireEvent.click(screen.getByRole("button", { name: /test step/i }));
    fireEvent.click(screen.getByRole("button", { name: /run step/i }));

    await waitFor(() => {
      expect(screen.getByTestId("step-test-running-badge")).toBeInTheDocument();
    });

    // Browser beforeunload is active while a replay is running.
    const unloadEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(unloadEvent);
    expect(unloadEvent.defaultPrevented).toBe(true);

    // Clicking Back opens confirmation dialog; staying keeps the stream alive.
    fireEvent.click(screen.getByRole("link", { name: "Back to workflow detail" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("Cancel running step test?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stay on page" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(capturedSignal?.aborted).toBe(false);
    expect(screen.queryByText("Workflow detail route")).not.toBeInTheDocument();

    // Confirming navigation aborts the active stream and navigates away.
    fireEvent.click(screen.getByRole("link", { name: "Back to workflow detail" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Cancel replay and leave" })
    );
    expect(capturedSignal?.aborted).toBe(true);
    expect(await screen.findByText("Workflow detail route")).toBeInTheDocument();
  });

  it("links StepTestDrawer Seed JSON payload textarea to a FieldError alert on invalid JSON", async () => {
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /test step/i }));
    await screen.findByTestId("step-test-drawer");

    const seedTextarea = screen.getByLabelText("Seed JSON payload");
    expect(seedTextarea).not.toHaveAttribute("aria-invalid");

    fireEvent.change(seedTextarea, { target: { value: "{not valid json" } });

    expect(seedTextarea).toHaveAttribute("aria-invalid", "true");
    const errorId = seedTextarea.getAttribute("aria-describedby");
    expect(errorId).toBeTruthy();
    const alert = document.getElementById(errorId!);
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(/Invalid JSON in Seed JSON payload/i);

    fireEvent.change(seedTextarea, { target: { value: "{}" } });
    expect(seedTextarea).not.toHaveAttribute("aria-invalid");
    expect(document.getElementById(errorId!)).toBeNull();
  });

  it("shows downstream impact in the delete confirmation dialog, preserves draft on cancel, and scrubs references on confirm", async () => {
    renderPage();

    // "ingest" feeds "review" via depends_on + ${steps.ingest.outputs.report}.
    fireEvent.click(screen.getByLabelText("Delete step ingest"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(/Delete step\s+ingest\?/);
    expect(dialog).toHaveTextContent(/review/);
    expect(dialog).toHaveTextContent(/removes dependency and 1 input mapping/);
    expect(dialog).toHaveTextContent("${steps.ingest.outputs.report}");

    // Canceling closes dialog and leaves draftDocument unchanged.
    fireEvent.click(screen.getByRole("button", { name: /^cancel$/i }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(screen.getByText("2 steps · 1 edges")).toBeInTheDocument();
    expect(screen.queryByText(/unsaved changes/i)).not.toBeInTheDocument();

    // Confirming removes the step, scrubs downstream references, and shows a toast.
    fireEvent.click(screen.getByLabelText("Delete step ingest"));
    await screen.findByRole("alertdialog");
    fireEvent.click(screen.getByRole("button", { name: /^delete step$/i }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(screen.getByText("1 steps · 0 edges")).toBeInTheDocument();
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Deleted step "ingest"',
      expect.objectContaining({
        description: "Updated 1 downstream step and removed 1 input mapping.",
      })
    );
  });

  it("emits toasts and renders an above-the-fold error banner with jump-to-validation on Save/Validate errors", async () => {
    const scrollIntoViewMock = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    mockValidateWorkflowEditorDocument.mockResolvedValue({
      valid: false,
      issues: [
        {
          level: "error",
          message: "step review references unknown output",
          path: "steps[1].inputs.report",
        },
      ],
    });

    renderPage();
    fireEvent.click(screen.getByRole("button", { name: /validate/i }));

    const banner = await screen.findByTestId("editor-top-error-banner");
    expect(banner).toHaveTextContent("Validation found 1 blocking error.");
    expect(mockToastError).toHaveBeenCalledWith(
      "Validation found 1 blocking error",
      expect.objectContaining({
        action: expect.objectContaining({ label: "View issues" }),
      })
    );

    const validationPanel = document.getElementById("workflow-editor-validation");
    expect(validationPanel).not.toBeNull();

    // Clicking "View issues" in the top banner smooth-scrolls to and focuses the validation panel.
    fireEvent.click(screen.getByRole("button", { name: /view issues/i }));
    expect(scrollIntoViewMock).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "start",
    });
    expect(document.activeElement).toBe(validationPanel);

    // Clicking the header validation badge also jumps to the validation panel.
    scrollIntoViewMock.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /1 blocking/i }));
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(validationPanel);
  });

  it("updates inspector header to Workflow YAML, shows paused-preview banner, and blocks canvas selection clicks in YAML mode", () => {
    renderPage();
    expect(screen.getByRole("heading", { name: "Configure step" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "yaml" }));

    expect(screen.getByRole("heading", { name: "Workflow YAML" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: /Configure (step|edge)/ })
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("yaml-graph-paused-banner")).toHaveTextContent(
      /Graph preview is paused while editing YAML/i
    );

    // Clicking a node or edge in the paused canvas does not change the inspector header.
    fireEvent.click(screen.getByRole("button", { name: "review" }));
    fireEvent.click(screen.getByTestId("edge-ingest->review"));
    expect(screen.getByRole("heading", { name: "Workflow YAML" })).toBeInTheDocument();
    expect(screen.getByLabelText("Workflow source")).toBeInTheDocument();
  });

  it("preserves uncommitted draft input and output rows across step rename without React state-updater warnings", () => {
    const consoleErrorSpy = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});

    try {
      renderPage();

      // Add uncommitted blank draft input & output rows on "ingest".
      fireEvent.click(screen.getByRole("button", { name: "+ add input" }));
      fireEvent.change(screen.getByLabelText("Input value 1"), {
        target: { value: "${inputs.draft_val}" },
      });

      fireEvent.click(screen.getByRole("button", { name: "+ add output" }));
      fireEvent.change(screen.getByLabelText("Output value 2"), {
        target: { value: "draft_out_ctx" },
      });

      // Rename the step via Enter.
      const stepNameInput = screen.getByLabelText("Step name");
      fireEvent.change(stepNameInput, { target: { value: "collect_diff" } });
      fireEvent.keyDown(stepNameInput, { key: "Enter" });

      expect(screen.getByRole("button", { name: "collect_diff" })).toBeInTheDocument();

      // Draft input & output rows remain intact!
      expect(screen.getByLabelText("Input key 1")).toHaveValue("");
      expect(screen.getByLabelText("Input value 1")).toHaveValue(
        "${inputs.draft_val}"
      );
      expect(screen.getByLabelText("Output key 2")).toHaveValue("");
      expect(screen.getByLabelText("Output value 2")).toHaveValue(
        "draft_out_ctx"
      );

      // Committing the draft key should not trigger React state-updater warnings.
      fireEvent.change(screen.getByLabelText("Input key 1"), {
        target: { value: "raw_diff" },
      });
      expect(consoleErrorSpy).not.toHaveBeenCalled();

      // Switching to a different step still resets uncommitted draft rows.
      fireEvent.click(screen.getByRole("button", { name: "review" }));
      expect(screen.queryByLabelText("Output value 2")).not.toBeInTheDocument();
    } finally {
      consoleErrorSpy.mockRestore();
    }
  });

  it("exports YAML and duplicates a clean workflow from the header overflow menu", async () => {
    const yamlBlob = new Blob(["name: review\n"], {
      type: "application/x-yaml",
    });
    mockExportWorkflow.mockResolvedValue({
      blob: yamlBlob,
      filename: "review.yaml",
    });
    mockDuplicateMutateAsync.mockResolvedValue({
      name: "review_copy",
      path: "/tmp/review_copy.yaml",
      yaml_text: "name: review_copy\n",
      document: { name: "review_copy", steps: [] },
      step_count: 2,
    });

    const { router } = renderPage();

    // Primary header buttons remain top-level; Export YAML & Duplicate live in the overflow menu.
    expect(screen.getByRole("button", { name: /^validate$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^save$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /test step/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /run config/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /export yaml/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^duplicate$/i })).not.toBeInTheDocument();

    const moreActions = screen.getByTestId("workflow-editor-more-actions");
    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /export yaml/i }));

    await waitFor(() => {
      expect(mockExportWorkflow).toHaveBeenCalledWith("review");
      expect(mockTriggerBlobDownload).toHaveBeenCalledWith(
        yamlBlob,
        "review.yaml",
      );
      expect(mockToastSuccess).toHaveBeenCalledWith("Exported review.yaml");
    });

    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));
    expect(screen.getByTestId("duplicate-workflow-dialog")).toBeInTheDocument();
    expect(
      screen.queryByText(/version to copy/i),
    ).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /duplicate workflow/i }),
    );

    await waitFor(() => {
      expect(mockDuplicateMutateAsync).toHaveBeenCalledWith({
        sourceName: "review",
        request: { name: "review_copy" },
      });
      expect(router.state.location.pathname).toBe("/workflows/review_copy/edit");
    });
  });

  it("exports current draft YAML client-side in visual and YAML modes when dirty", async () => {
    renderPage();

    // Make a visual edit so editor becomes dirty.
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.9" },
    });

    const moreActions = screen.getByTestId("workflow-editor-more-actions");
    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    const exportItem = await screen.findByRole("menuitem", {
      name: /export yaml/i,
    });
    expect(exportItem).toHaveTextContent(/includes unsaved edits/i);
    expect(
      screen.getByRole("menuitem", { name: /duplicate/i }),
    ).toHaveTextContent(/copy draft or saved version/i);

    fireEvent.click(exportItem);

    await waitFor(() => {
      expect(mockExportWorkflow).not.toHaveBeenCalled();
      expect(mockTriggerBlobDownload).toHaveBeenCalledTimes(1);
    });
    const [visualBlob, visualFilename] = mockTriggerBlobDownload.mock.calls[0] as [
      Blob,
      string,
    ];
    expect(visualFilename).toBe("review.yaml");
    const visualText = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(visualBlob);
    });
    expect(visualText).toContain("temperature: 0.9");
    expect(mockToastSuccess).toHaveBeenCalledWith(
      expect.stringMatching(/includes unsaved edits/i),
    );

    // Switch to YAML mode, make a YAML edit, and export draftSource directly.
    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    const yamlEditor = screen.getByLabelText("Workflow source");
    const editedYaml = "name: review\ndescription: Edited in YAML mode\nsteps: []\n";
    fireEvent.change(yamlEditor, { target: { value: editedYaml } });

    mockTriggerBlobDownload.mockClear();
    mockToastSuccess.mockClear();

    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /export yaml/i }));

    await waitFor(() => {
      expect(mockExportWorkflow).not.toHaveBeenCalled();
      expect(mockTriggerBlobDownload).toHaveBeenCalledTimes(1);
    });
    const [yamlBlob, yamlFilename] = mockTriggerBlobDownload.mock.calls[0] as [
      Blob,
      string,
    ];
    expect(yamlFilename).toBe("review.yaml");
    const yamlText = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(yamlBlob);
    });
    expect(yamlText).toBe(editedYaml);
    expect(mockToastSuccess).toHaveBeenCalledWith(
      expect.stringMatching(/includes unsaved edits/i),
    );
  });

  it("duplicates the current draft via createWorkflow and navigates without RouteLeaveGuard", async () => {
    mockCreateMutateAsync.mockResolvedValue({
      name: "review_copy",
      path: "/tmp/review_copy.yaml",
      yaml_text: "name: review_copy\n",
      document: { name: "review_copy", steps: [] },
      step_count: 2,
    });

    const { router } = renderPage();
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.9" },
    });

    const moreActions = screen.getByTestId("workflow-editor-more-actions");
    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));

    expect(
      screen.getByLabelText(/current draft \(includes unsaved edits\)/i),
    ).toBeChecked();
    expect(
      screen.getByLabelText(/last saved version on disk/i),
    ).not.toBeChecked();

    fireEvent.click(
      screen.getByRole("button", { name: /create copy from draft/i }),
    );

    await waitFor(() => {
      expect(mockCreateMutateAsync).toHaveBeenCalledTimes(1);
      expect(mockDuplicateMutateAsync).not.toHaveBeenCalled();
      expect(router.state.location.pathname).toBe("/workflows/review_copy/edit");
    });
    const [createReq] = mockCreateMutateAsync.mock.calls[0] as [
      { name: string; document?: Record<string, unknown> },
    ];
    expect(createReq.name).toBe("review_copy");
    expect(JSON.stringify(createReq.document)).toContain('"temperature":0.9');
    expect(
      screen.queryByRole("button", { name: "Keep editing" }),
    ).not.toBeInTheDocument();
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Created "review_copy" from current draft',
      expect.objectContaining({
        description: expect.stringMatching(/review.*unchanged/i),
      }),
    );
  });

  it("duplicates the last saved version while dirty and stays on the current editor with an Open copy toast action", async () => {
    mockDuplicateMutateAsync.mockResolvedValue({
      name: "review_copy",
      path: "/tmp/review_copy.yaml",
      yaml_text: "name: review_copy\n",
      document: { name: "review_copy", steps: [] },
      step_count: 2,
    });

    const { router } = renderPage();
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.9" },
    });

    const moreActions = screen.getByTestId("workflow-editor-more-actions");
    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));

    fireEvent.click(screen.getByLabelText(/last saved version on disk/i));
    fireEvent.click(
      screen.getByRole("button", { name: /create copy from saved/i }),
    );

    await waitFor(() => {
      expect(mockDuplicateMutateAsync).toHaveBeenCalledWith({
        sourceName: "review",
        request: { name: "review_copy" },
      });
      expect(mockCreateMutateAsync).not.toHaveBeenCalled();
    });

    // User stays on the current editor with unsaved edits intact.
    expect(router.state.location.pathname).toBe("/workflows/review/edit");
    expect(screen.getByLabelText("Temperature")).toHaveValue(0.9);
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Created "review_copy" from last saved version',
      expect.objectContaining({
        action: expect.objectContaining({
          label: "Open copy",
          onClick: expect.any(Function),
        }),
      }),
    );

    // Clicking the toast action navigates and respects RouteLeaveGuard if still dirty.
    const toastOptions = mockToastSuccess.mock.calls.at(-1)?.[1] as {
      action: { onClick: () => void };
    };
    act(() => {
      toastOptions.action.onClick();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Temperature")).toHaveValue(0.9);
    expect(router.state.location.pathname).toBe("/workflows/review/edit");
  });

  it("surfaces YAML parse and server validation errors inline in DuplicateWorkflowDialog without closing", async () => {
    renderPage();

    // Switch to YAML mode and enter invalid YAML syntax.
    fireEvent.click(screen.getByRole("button", { name: "yaml" }));
    const yamlEditor = screen.getByLabelText("Workflow source");
    fireEvent.change(yamlEditor, {
      target: { value: "name: review\nsteps: [unclosed\n" },
    });

    const moreActions = screen.getByTestId("workflow-editor-more-actions");
    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));

    fireEvent.click(
      screen.getByRole("button", { name: /create copy from draft/i }),
    );

    expect(await screen.findByText(/invalid yaml syntax/i)).toBeInTheDocument();
    expect(screen.getByTestId("duplicate-workflow-dialog")).toBeInTheDocument();
    expect(mockCreateMutateAsync).not.toHaveBeenCalled();

    // Close dialog, fix YAML syntax, and verify server validation errors also stay inline.
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.change(yamlEditor, {
      target: { value: "name: review\nsteps: []\n" },
    });
    mockCreateMutateAsync.mockRejectedValueOnce(
      new Error('API 422: {"detail":"Workflow must define at least one step."}'),
    );

    fireEvent.pointerDown(moreActions, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /create copy from draft/i }),
    );

    expect(
      await screen.findByText(/workflow must define at least one step/i),
    ).toBeInTheDocument();
    expect(screen.getByTestId("duplicate-workflow-dialog")).toBeInTheDocument();
  });

  it("tracks clean pass, consistent error/warning counts, stale-on-edit, and revalidation", async () => {
    // 1. Clean validation pass updates header badge and validation panel to valid.
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: true,
      issues: [],
    });

    renderPage();
    expect(
      screen.getByText(/No validation messages yet\./i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^validate$/i }));

    await waitFor(() => {
      expect(screen.getByTestId("validation-clean-pass")).toBeInTheDocument();
    });
    expect(
      screen.queryByText(/No validation messages yet\./i)
    ).not.toBeInTheDocument();
    const validBadges = screen.getAllByText("valid");
    expect(validBadges.length).toBeGreaterThanOrEqual(2);
    expect(validBadges[0]!.className).toContain("text-el-success");

    // 2. Mixed 1 error + 2 warnings displays consistently across header, banner, toast, and panel.
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: false,
      issues: [
        {
          level: "error",
          message: "Missing required input mapping for prompt",
          path: "steps.review.inputs.prompt",
        },
        {
          level: "warning",
          message: "Model override falls back to workspace default",
          path: "steps.review.model",
        },
        {
          level: "warning",
          message: "Unused output report",
          path: "steps.ingest.outputs.report",
        },
      ],
    });

    fireEvent.click(screen.getByRole("button", { name: /^validate$/i }));

    const banner = await screen.findByTestId("editor-top-error-banner");
    expect(banner).toHaveTextContent(
      "Validation found 1 blocking error and 2 warnings."
    );
    expect(screen.getAllByText("1 blocking · 2 warnings")).toHaveLength(2);
    expect(mockToastError).toHaveBeenCalledWith(
      "Validation found 1 blocking error",
      expect.objectContaining({
        description: "2 warnings also reported.",
      })
    );

    // 3. Editing marks results stale, clears the top blocking banner, and retains dimmed issues under Revalidate notice.
    fireEvent.change(screen.getByLabelText("Temperature"), {
      target: { value: "0.3" },
    });

    expect(screen.queryByTestId("editor-top-error-banner")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /outdated/i })).toBeInTheDocument();
    expect(screen.getByTestId("validation-stale-notice")).toHaveTextContent(
      /Workflow edited since last validation/i
    );
    expect(screen.getByTestId("validation-issues-list").className).toContain(
      "opacity-80"
    );
    expect(
      screen.getByText("Missing required input mapping for prompt")
    ).toBeInTheDocument();

    // 4. Clicking Revalidate runs validation again and transitions back to clean valid pass.
    mockValidateWorkflowEditorDocument.mockResolvedValueOnce({
      valid: true,
      issues: [],
    });
    fireEvent.click(screen.getByRole("button", { name: /^revalidate$/i }));
    await waitFor(() => {
      expect(screen.getByTestId("validation-clean-pass")).toBeInTheDocument();
    });
    expect(
      screen.queryByTestId("validation-stale-notice")
    ).not.toBeInTheDocument();
  });

  it("shows pending catalog states, preserves saved personas, and disables customize toggles while catalogs load", () => {
    const neverResolving = new Promise(() => {});
    mockListPersonas.mockReturnValue(neverResolving);
    mockListTools.mockReturnValue(neverResolving);
    mockListObservers.mockReturnValue(neverResolving);
    mockProbeModels.mockReturnValue(neverResolving);

    const doc = makeDocument();
    const steps = doc.steps as Array<Record<string, unknown>>;
    steps[0] = {
      ...steps[0]!,
      persona: "winston_architect",
      tools: undefined,
      observers: undefined,
    };
    mockUseWorkflowEditor.mockReturnValue({
      data: { ...makeEditorData(), document: doc },
      isLoading: false,
      isError: false,
      error: null,
    });

    renderPage();

    // No error strip while pending.
    expect(screen.queryByTestId("catalog-load-error")).not.toBeInTheDocument();

    // Inline loading notes appear near affected controls.
    expect(screen.getByText("Loading model suggestions…")).toBeInTheDocument();
    expect(
      screen.getByText("Loading personas catalog… Saved selection preserved.")
    ).toBeInTheDocument();
    expect(screen.getByText("Loading tools…")).toBeInTheDocument();
    expect(screen.getByText("Loading observers…")).toBeInTheDocument();

    // Saved persona stays selected via fallback option.
    const personaSelect = screen.getByLabelText("Persona") as HTMLSelectElement;
    expect(personaSelect.value).toBe("winston_architect");
    expect(
      screen.getByRole("option", {
        name: "winston_architect (saved, loading catalog…)",
      })
    ).toBeInTheDocument();

    // Model override stays editable even while suggestions load.
    const modelInput = screen.getByLabelText("Model override");
    expect(modelInput).not.toBeDisabled();
    fireEvent.change(modelInput, { target: { value: "custom/model-1" } });
    expect(modelInput).toHaveValue("custom/model-1");

    // Enabling customize for tools and observers is disabled while loading.
    expect(
      screen.getByLabelText("customize (off = tier defaults) for tools")
    ).toBeDisabled();
    expect(
      screen.getByLabelText("customize (off = all channels) for observers")
    ).toBeDisabled();
  });

  it("surfaces failed catalog errors with retry recovery, preserves saved persona, and guards observers customization", async () => {
    mockListPersonas.mockRejectedValueOnce(new Error("API 500: personas down"));
    mockListObservers.mockRejectedValueOnce(new Error("API 500: observers down"));
    mockProbeModels.mockRejectedValueOnce(new Error("API 500: probe failed"));

    const doc = makeDocument();
    const steps = doc.steps as Array<Record<string, unknown>>;
    steps[0] = {
      ...steps[0]!,
      persona: "winston_architect",
    };
    mockUseWorkflowEditor.mockReturnValue({
      data: { ...makeEditorData(), document: doc },
      isLoading: false,
      isError: false,
      error: null,
    });

    renderPage();

    const errorStrip = await screen.findByTestId("catalog-load-error");
    expect(errorStrip).toHaveAttribute("role", "alert");
    expect(errorStrip).toHaveTextContent(
      /Couldn't load personas, observers, and models catalogs\./i
    );

    // Saved persona is preserved instead of falling back to role default.
    const personaSelect = screen.getByLabelText("Persona") as HTMLSelectElement;
    expect(personaSelect.value).toBe("winston_architect");
    expect(
      screen.getByRole("option", {
        name: "winston_architect (saved, catalog unavailable)",
      })
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Saved selection preserved while persona catalog is unavailable."
      )
    ).toBeInTheDocument();

    // Model override stays editable with an unavailable note.
    const modelInput = screen.getByLabelText("Model override");
    expect(modelInput).not.toBeDisabled();
    expect(
      screen.getByText("Model suggestions unavailable")
    ).toBeInTheDocument();

    // Observers customize toggle is disabled so it cannot write observers: [].
    const observersCheckbox = screen.getByLabelText(
      "customize (off = all channels) for observers"
    );
    expect(observersCheckbox).toBeDisabled();
    expect(
      screen.getByText("Unavailable until observers catalog loads.")
    ).toBeInTheDocument();

    // Tools catalog succeeded, so tools chips are available.
    expect(screen.getByRole("button", { name: "file_read" })).toBeInTheDocument();
    expect(mockListTools).toHaveBeenCalledTimes(1);

    // Clicking Retry refetches only the failed catalogs and recovers.
    fireEvent.click(screen.getByRole("button", { name: /^retry$/i }));

    await waitFor(() => {
      expect(screen.queryByTestId("catalog-load-error")).not.toBeInTheDocument();
    });
    expect(mockListPersonas).toHaveBeenCalledTimes(2);
    expect(mockListObservers).toHaveBeenCalledTimes(2);
    expect(mockProbeModels).toHaveBeenCalledTimes(2);
    expect(mockListTools).toHaveBeenCalledTimes(1);

    // Loaded persona replaces fallback option, and observers customize unlocks.
    expect(
      screen.getByRole("option", { name: /Winston — architect/ })
    ).toBeInTheDocument();
    expect(personaSelect.value).toBe("winston_architect");
    expect(observersCheckbox).not.toBeDisabled();

    fireEvent.click(observersCheckbox);
    expect(screen.getByRole("button", { name: "trace" })).toBeInTheDocument();
  });

  it("preserves saved tools and observers chips when catalogs fail and still allows restoring defaults", async () => {
    mockListTools.mockRejectedValue(new Error("API 500: tools down"));
    mockListObservers.mockRejectedValue(new Error("API 500: observers down"));

    const doc = makeDocument();
    const steps = doc.steps as Array<Record<string, unknown>>;
    steps[0] = {
      ...steps[0]!,
      tools: ["file_read"],
      observers: ["trace"],
    };
    mockUseWorkflowEditor.mockReturnValue({
      data: { ...makeEditorData(), document: doc },
      isLoading: false,
      isError: false,
      error: null,
    });

    renderPage();

    await screen.findByTestId("catalog-load-error");

    // Saved tools and observers remain visible as pressed chips.
    const savedToolChip = screen.getByRole("button", { name: "file_read" });
    const savedObserverChip = screen.getByRole("button", { name: "trace" });
    expect(savedToolChip).toHaveAttribute("aria-pressed", "true");
    expect(savedObserverChip).toHaveAttribute("aria-pressed", "true");

    // Unchecking customize is still enabled to restore defaults.
    const toolsCheckbox = screen.getByLabelText(
      "customize (off = tier defaults) for tools"
    );
    const observersCheckbox = screen.getByLabelText(
      "customize (off = all channels) for observers"
    );
    expect(toolsCheckbox).not.toBeDisabled();
    expect(observersCheckbox).not.toBeDisabled();

    fireEvent.click(toolsCheckbox);
    fireEvent.click(observersCheckbox);

    // Once unchecked while catalogs are failed, re-enabling customize is disabled.
    expect(toolsCheckbox).not.toBeChecked();
    expect(toolsCheckbox).toBeDisabled();
    expect(observersCheckbox).not.toBeChecked();
    expect(observersCheckbox).toBeDisabled();
  });

  it("collapses catalog InlineError to a quiet offline status row when the API server is unreachable", async () => {
    mockListPersonas.mockRejectedValue(new TypeError("Failed to fetch"));
    mockListObservers.mockRejectedValue(new TypeError("Failed to fetch"));

    renderPage();

    const errorStrip = await screen.findByTestId("catalog-load-error");
    expect(errorStrip).toHaveAttribute("role", "status");
    expect(errorStrip).toHaveTextContent(
      /Couldn't load personas and observers catalogs\. The API server is unreachable\./i
    );
  });
});
