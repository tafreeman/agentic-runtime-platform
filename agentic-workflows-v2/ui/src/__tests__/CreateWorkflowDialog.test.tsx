import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CreateWorkflowDialog, {
  computeAvailableWorkflowName,
  validateWorkflowName,
  type CreateWorkflowDialogCloseReason,
} from "../components/workflows/CreateWorkflowDialog";
import { ApiRequestError } from "../api/client";
import type { WorkflowTemplate } from "../api/types";

const mockListWorkflowTemplates = vi.fn();
const mockCreateWorkflow = vi.fn();
const mockBuilderFlag = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    listWorkflowTemplates: () => mockListWorkflowTemplates(),
    createWorkflow: (req: unknown) => mockCreateWorkflow(req),
  };
});

vi.mock("../config/featureFlags", () => ({
  isWorkflowBuilderEnabled: () => mockBuilderFlag(),
}));

const DETERMINISTIC_TEMPLATE: WorkflowTemplate = {
  id: "deterministic-starter",
  name: "Deterministic Starter",
  category: "No-LLM",
  description: "Process text and count characters with zero LLM calls.",
  step_count: 2,
  requires_llm: false,
  document: {
    name: "deterministic_starter",
    steps: [
      { name: "step1", agent: "tier0_process" },
      { name: "step2", agent: "tier0_counter", depends_on: ["step1"] },
    ],
  },
  yaml_text:
    "name: deterministic_starter\nsteps:\n  - name: step1\n    agent: tier0_process\n  - name: step2\n    agent: tier0_counter\n",
};

const SAMPLE_TEMPLATES: WorkflowTemplate[] = [
  DETERMINISTIC_TEMPLATE,
  {
    id: "tiered-code-review",
    name: "Tiered Code Review",
    category: "Review",
    description: "Parse code, review findings, and score against a rubric.",
    step_count: 4,
    requires_llm: true,
    document: {
      name: "tiered_code_review",
      steps: [
        { name: "parse_code", agent: "tier0_parser" },
        { name: "style_check", agent: "tier1_linter" },
        { name: "review_findings", agent: "tier2_reviewer" },
        { name: "summarize_review", agent: "tier1_summarizer" },
      ],
    },
    yaml_text: "name: tiered_code_review\nsteps:\n  - name: parse_code\n    agent: tier0_parser\n",
  },
  {
    id: "bug-resolution",
    name: "Bug Resolution",
    category: "Code",
    description: "Reproduce, diagnose, patch, and verify bug fixes.",
    step_count: 5,
    requires_llm: true,
    document: {
      name: "bug_resolution_starter",
      steps: [
        { name: "triage", agent: "tier0_parser" },
        { name: "reproduce", agent: "tier1_analyzer" },
        { name: "diagnose", agent: "tier2_reviewer" },
        { name: "patch_fix", agent: "tier2_coder" },
        { name: "verify_fix", agent: "tier1_tester" },
      ],
    },
    yaml_text: "name: bug_resolution_starter\nsteps:\n  - name: triage\n    agent: tier0_parser\n",
  },
  {
    id: "blank-skeleton",
    name: "Blank Skeleton",
    category: "Blank",
    description: "Minimal single-step YAML starter ready to customize.",
    step_count: 1,
    requires_llm: false,
    document: {
      name: "blank_workflow",
      steps: [{ name: "step1", agent: "tier0_process" }],
    },
    yaml_text: "name: blank_workflow\nsteps:\n  - name: step1\n    agent: tier0_process\n",
  },
];

function EditorRouteWithBack() {
  const navigate = useNavigate();
  return (
    <div data-testid="editor-route">
      Editor Route
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
    </div>
  );
}

interface RenderDialogOptions {
  onClose?: (reason?: CreateWorkflowDialogCloseReason) => void;
  existingNames?: readonly string[];
  initialEntries?: string[];
}

function renderDialog(
  onCloseOrOptions:
    | ((reason?: CreateWorkflowDialogCloseReason) => void)
    | RenderDialogOptions = vi.fn<(reason?: CreateWorkflowDialogCloseReason) => void>(),
) {
  const options: RenderDialogOptions =
    typeof onCloseOrOptions === "function"
      ? { onClose: onCloseOrOptions }
      : onCloseOrOptions;
  const onClose =
    options.onClose ?? vi.fn<(reason?: CreateWorkflowDialogCloseReason) => void>();
  const initialEntries = options.initialEntries ?? ["/workflows/new"];

  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={initialEntries}>
        <Routes>
          <Route
            path="/"
            element={<div data-testid="dashboard-route">Dashboard Route</div>}
          />
          <Route
            path="/workflows/new"
            element={
              <CreateWorkflowDialog
                open
                onClose={onClose}
                existingNames={options.existingNames}
              />
            }
          />
          <Route
            path="/workflows/:name/edit"
            element={<EditorRouteWithBack />}
          />
          <Route
            path="/workflows/:name"
            element={<div data-testid="detail-route">Detail Route</div>}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  return { ...view, onClose, invalidateSpy };
}

describe("CreateWorkflowDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockBuilderFlag.mockReturnValue(true);
    mockListWorkflowTemplates.mockResolvedValue({ templates: SAMPLE_TEMPLATES });
  });

  it("filters templates by category and updates step flow and YAML preview", async () => {
    renderDialog();

    expect(await screen.findByText("Deterministic Starter")).toBeInTheDocument();
    expect(screen.getByTestId("template-step-flow")).toHaveTextContent(
      "1. step1 · tier0_process",
    );
    expect(screen.getByTestId("template-yaml-preview")).toHaveTextContent(
      "name: my_first_workflow",
    );

    // Filter to Review category
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(screen.getByText("Tiered Code Review")).toBeInTheDocument();
    expect(screen.queryByText("Deterministic Starter")).not.toBeInTheDocument();
    expect(screen.getByTestId("template-step-flow")).toHaveTextContent(
      "1. parse_code · tier0_parser",
    );

    // Update name and description and check live YAML preview
    fireEvent.change(screen.getByLabelText("Workflow name"), {
      target: { value: "custom_review_flow" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Checks PR diffs" },
    });

    const preview = screen.getByTestId("template-yaml-preview");
    expect(preview).toHaveTextContent("name: custom_review_flow");
    expect(preview).toHaveTextContent("description: Checks PR diffs");
  });

  it("creates a workflow, invalidates workflows cache, and navigates to editor when builder is enabled", async () => {
    mockCreateWorkflow.mockResolvedValue({
      name: "my_first_workflow",
      path: "/tmp/my_first_workflow.yaml",
      yaml_text: "name: my_first_workflow\n",
      document: DETERMINISTIC_TEMPLATE.document,
      step_count: 2,
    });

    const { onClose, invalidateSpy } = renderDialog();
    await screen.findByText("Deterministic Starter");

    fireEvent.click(screen.getByRole("button", { name: /create workflow/i }));

    await waitFor(() => {
      expect(screen.getByTestId("editor-route")).toBeInTheDocument();
    });
    expect(mockCreateWorkflow).toHaveBeenCalledWith({
      name: "my_first_workflow",
      description: undefined,
      document: DETERMINISTIC_TEMPLATE.document,
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["workflows"] });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("falls back to workflow detail view when builder flag is disabled", async () => {
    mockBuilderFlag.mockReturnValue(false);
    mockCreateWorkflow.mockResolvedValue({
      name: "prod_workflow",
      path: "/tmp/prod_workflow.yaml",
      yaml_text: "name: prod_workflow\n",
      document: DETERMINISTIC_TEMPLATE.document,
      step_count: 2,
    });

    renderDialog();
    await screen.findByText("Deterministic Starter");

    fireEvent.change(screen.getByLabelText("Workflow name"), {
      target: { value: "prod_workflow" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create workflow/i }));

    await waitFor(() => {
      expect(screen.getByTestId("detail-route")).toBeInTheDocument();
    });
  });

  it("shows inline error on duplicate name (409) and preserves form inputs", async () => {
    mockCreateWorkflow.mockRejectedValue(
      new ApiRequestError(
        409,
        'API 409: {"detail":"Workflow \'existing_flow\' already exists."}',
        "Workflow 'existing_flow' already exists.",
      ),
    );

    const { onClose } = renderDialog();
    await screen.findByText("Deterministic Starter");

    const nameInput = screen.getByLabelText("Workflow name");
    const descInput = screen.getByLabelText("Description");
    fireEvent.change(nameInput, { target: { value: "existing_flow" } });
    fireEvent.change(descInput, { target: { value: "Keep my notes" } });

    fireEvent.click(screen.getByRole("button", { name: /create workflow/i }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/already exists/i);
    expect(alert.id).not.toBe("");
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(nameInput.getAttribute("aria-describedby")?.split(/\s+/)).toEqual(
      expect.arrayContaining(["workflow-name-help", alert.id]),
    );
    expect(nameInput).toHaveValue("existing_flow");
    expect(descInput).toHaveValue("Keep my notes");
    expect(onClose).not.toHaveBeenCalled();

    // Editing the workflow name clears the error and removes aria-invalid.
    fireEvent.change(nameInput, { target: { value: "unique_flow" } });
    expect(nameInput).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("closes on Escape and Cancel", async () => {
    const onClose = vi.fn();
    renderDialog(onClose);
    await screen.findByText("Deterministic Starter");

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenLastCalledWith("dismiss");

    fireEvent.click(screen.getByRole("button", { name: "Close modal" }));
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(onClose).toHaveBeenLastCalledWith("dismiss");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(3);
    expect(onClose).toHaveBeenLastCalledWith("dismiss");
  });

  it("pre-fills an incremented collision-free default name when my_first_workflow exists", async () => {
    renderDialog({ existingNames: ["MY_FIRST_WORKFLOW"] });
    await screen.findByText("Deterministic Starter");

    const nameInput = screen.getByLabelText("Workflow name");
    expect(nameInput).toHaveValue("my_first_workflow_2");
    expect(screen.getByTestId("template-yaml-preview")).toHaveTextContent(
      "name: my_first_workflow_2",
    );
    expect(
      screen.getByText("Letters, numbers, underscores, hyphens, and dots only."),
    ).toBeInTheDocument();
  });

  it("validates spaces, non-ASCII characters, and empty names inline before submission", async () => {
    renderDialog();
    await screen.findByText("Deterministic Starter");

    const nameInput = screen.getByLabelText("Workflow name");
    const submitBtn = screen.getByRole("button", { name: /create workflow/i });

    // Spaces are rejected inline
    fireEvent.change(nameInput, { target: { value: "my invalid flow" } });
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(nameInput).toHaveAttribute(
      "aria-describedby",
      "workflow-name-error workflow-name-help",
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      /letters, numbers, underscores, hyphens, and dots/i,
    );
    expect(submitBtn).toBeDisabled();

    // Non-ASCII characters are rejected inline
    fireEvent.change(nameInput, { target: { value: "café_workflow" } });
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(submitBtn).toBeDisabled();

    // Empty name is rejected inline
    fireEvent.change(nameInput, { target: { value: "" } });
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent(/required/i);
    expect(submitBtn).toBeDisabled();

    expect(mockCreateWorkflow).not.toHaveBeenCalled();
  });

  it("shows an inline duplicate error and disables Create workflow for existing names", async () => {
    renderDialog({ existingNames: ["code_review"] });
    await screen.findByText("Deterministic Starter");

    const nameInput = screen.getByLabelText("Workflow name");
    const submitBtn = screen.getByRole("button", { name: /create workflow/i });

    fireEvent.change(nameInput, { target: { value: "CODE_REVIEW" } });
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent(/already exists/i);
    expect(submitBtn).toBeDisabled();
    expect(mockCreateWorkflow).not.toHaveBeenCalled();
  });

  it("replaces /workflows/new history entry on create and reports 'created' reason", async () => {
    mockCreateWorkflow.mockResolvedValue({
      name: "my_first_workflow_2",
      path: "/tmp/my_first_workflow_2.yaml",
      yaml_text: "name: my_first_workflow_2\n",
      document: DETERMINISTIC_TEMPLATE.document,
      step_count: 2,
    });

    const { onClose } = renderDialog({
      existingNames: ["my_first_workflow"],
      initialEntries: ["/", "/workflows/new"],
    });
    await screen.findByText("Deterministic Starter");

    fireEvent.click(screen.getByRole("button", { name: /create workflow/i }));

    await waitFor(() => {
      expect(screen.getByTestId("editor-route")).toBeInTheDocument();
    });
    expect(onClose).toHaveBeenCalledWith("created");

    // Pressing Back from the created workflow returns to the dashboard, not /workflows/new
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByTestId("dashboard-route")).toBeInTheDocument();
  });

  it("computes sequential available names and validates edge cases", () => {
    expect(computeAvailableWorkflowName([])).toBe("my_first_workflow");
    expect(computeAvailableWorkflowName(["my_first_workflow"])).toBe(
      "my_first_workflow_2",
    );
    expect(
      computeAvailableWorkflowName([
        "MY_FIRST_WORKFLOW",
        "my_first_workflow_2",
        "my_first_workflow_3",
      ]),
    ).toBe("my_first_workflow_4");
    expect(validateWorkflowName("valid_name-1.0", [])).toBeNull();
    expect(validateWorkflowName("has space", [])).not.toBeNull();
    expect(validateWorkflowName("naïve", [])).not.toBeNull();
    expect(validateWorkflowName("dup", ["DUP"])).toMatch(/already exists/i);
  });

  it("renders the template YAML preview as a keyboard-focusable ScrollableRegion", async () => {
    renderDialog();
    await screen.findByText("Deterministic Starter");

    const preview = screen.getByTestId("template-yaml-preview");
    expect(preview.tagName).toBe("PRE");
    expect(preview).toHaveAttribute("data-slot", "scrollable-region");
    expect(preview).toHaveAttribute("role", "region");
    expect(preview).toHaveAttribute("aria-label", "Template YAML preview");
    expect(preview).toHaveAttribute("tabindex", "0");
    expect(preview).toHaveClass("focus-ring-inset");
  });
});
