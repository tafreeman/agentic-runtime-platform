import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CreateWorkflowDialog, {
  syncImportYamlMetadata,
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

  it("imports valid YAML via paste, renders live step flow, and submits yaml_text", async () => {
    mockCreateWorkflow.mockResolvedValue({
      name: "team_review_v2",
      path: "/tmp/team_review_v2.yaml",
      yaml_text: "name: team_review_v2\n",
      document: { name: "team_review_v2", steps: [] },
      step_count: 2,
    });

    const { onClose, invalidateSpy } = renderDialog({
      existingNames: ["code_review"],
    });
    await screen.findByText("Deterministic Starter");

    fireEvent.click(screen.getByTestId("create-mode-import"));
    expect(screen.getByRole("button", { name: /import workflow/i })).toBeDisabled();

    const yamlInput = screen.getByTestId("import-yaml-textarea");
    const sampleYaml = [
      "name: team_review_v2",
      "description: Automated PR review pipeline",
      "steps:",
      "  - name: plan",
      "    agent: tier2_planner",
      "  - name: review",
      "    agent: tier2_reviewer",
    ].join("\n");

    fireEvent.change(yamlInput, { target: { value: sampleYaml } });

    expect(screen.getByTestId("template-step-flow")).toHaveTextContent(
      "1. plan · tier2_planner",
    );
    expect(screen.getByTestId("template-step-flow")).toHaveTextContent(
      "2. review · tier2_reviewer",
    );
    expect(screen.getByLabelText("Workflow name")).toHaveValue("team_review_v2");
    expect(screen.getByLabelText("Description")).toHaveValue(
      "Automated PR review pipeline",
    );
    expect(screen.getByTestId("import-yaml-valid-status")).toHaveTextContent(
      "Valid YAML · 2 steps · name available",
    );

    const importBtn = screen.getByRole("button", { name: /import workflow/i });
    expect(importBtn).not.toBeDisabled();
    fireEvent.click(importBtn);

    await waitFor(() => {
      expect(screen.getByTestId("editor-route")).toBeInTheDocument();
    });
    expect(mockCreateWorkflow).toHaveBeenCalledWith({
      name: "team_review_v2",
      description: "Automated PR review pipeline",
      yaml_text: sampleYaml,
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["workflows"] });
    expect(onClose).toHaveBeenCalledWith("created");
  });

  it("shows inline error for invalid YAML and server 409 conflict without closing dialog", async () => {
    mockCreateWorkflow.mockRejectedValue(
      new ApiRequestError(
        409,
        'API 409: {"detail":"Workflow \'conflict_flow\' already exists."}',
        "Workflow 'conflict_flow' already exists.",
      ),
    );

    const { onClose } = renderDialog();
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const yamlInput = screen.getByTestId("import-yaml-textarea");
    fireEvent.change(yamlInput, {
      target: { value: "name: broken\nsteps: [unclosed" },
    });
    expect(screen.getByTestId("import-yaml-parse-error")).toHaveTextContent(
      /invalid yaml syntax/i,
    );
    expect(yamlInput).toHaveAccessibleDescription(/invalid yaml syntax/i);
    expect(screen.getByRole("button", { name: /import workflow/i })).toBeDisabled();

    // Now provide valid YAML and trigger a server-side 409 conflict.
    fireEvent.change(yamlInput, {
      target: {
        value: "name: conflict_flow\nsteps:\n  - name: step1\n    agent: tier0_process\n",
      },
    });
    fireEvent.click(screen.getByRole("button", { name: /import workflow/i }));

    expect(
      await screen.findByText(/already exists/i),
    ).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("loads a .yaml file from the file input and displays the uploaded file pill", async () => {
    renderDialog();
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const fileContent =
      "name: uploaded_flow\ndescription: From disk\nsteps:\n  - name: step1\n    agent: tier0_process\n";
    const file = new File([fileContent], "uploaded_flow.yaml", {
      type: "application/x-yaml",
    });
    Object.defineProperty(file, "text", {
      value: () => Promise.resolve(fileContent),
    });

    const input = screen.getByTestId("yaml-file-input");
    fireEvent.change(input, { target: { files: [file] } });

    expect(await screen.findByTestId("uploaded-yaml-pill")).toHaveTextContent(
      "uploaded_flow.yaml",
    );
    expect(screen.getByLabelText("Workflow name")).toHaveValue("uploaded_flow");
    expect(screen.getByLabelText("Description")).toHaveValue("From disk");
  });

  it("deduplicates colliding imported names on paste and file upload and keeps YAML synced", async () => {
    renderDialog({
      existingNames: ["code_review"],
    });
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const yamlInput = screen.getByTestId("import-yaml-textarea");
    const collidingYaml = [
      "name: code_review",
      "description: Automated PR review pipeline",
      "steps:",
      "  - name: plan",
      "    agent: tier2_planner",
    ].join("\n");

    fireEvent.change(yamlInput, { target: { value: collidingYaml } });

    expect(screen.getByLabelText("Workflow name")).toHaveValue("code_review_2");
    expect(yamlInput).toHaveValue(
      [
        "name: code_review_2",
        "description: Automated PR review pipeline",
        "steps:",
        "  - name: plan",
        "    agent: tier2_planner",
      ].join("\n"),
    );
    expect(screen.getByTestId("import-yaml-valid-status")).toHaveTextContent(
      "Valid YAML · 1 step · name available",
    );

    // Uploading a file whose derived filename collides should also deduplicate.
    const noNameContent = "steps:\n  - name: lint\n    agent: tier0_process\n";
    const file = new File([noNameContent], "code_review.yaml", {
      type: "application/x-yaml",
    });
    Object.defineProperty(file, "text", {
      value: () => Promise.resolve(noNameContent),
    });

    fireEvent.change(screen.getByTestId("yaml-file-input"), {
      target: { files: [file] },
    });

    expect(await screen.findByTestId("uploaded-yaml-pill")).toHaveTextContent(
      "code_review.yaml",
    );
    expect(screen.getByLabelText("Workflow name")).toHaveValue("code_review_2");
    expect(yamlInput).toHaveValue(
      "name: code_review_2\nsteps:\n  - name: lint\n    agent: tier0_process\n",
    );
  });

  it("syncs name and description edits into yamlSource, removes multiline descriptions when cleared, and clears uploaded file pill", async () => {
    mockCreateWorkflow.mockResolvedValue({
      name: "renamed_flow",
      path: "/tmp/renamed_flow.yaml",
      yaml_text: "name: renamed_flow\n",
      document: { name: "renamed_flow", steps: [] },
      step_count: 1,
    });

    renderDialog();
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const fileContent = [
      "name: uploaded_flow",
      "description: |",
      "  First line of summary",
      "  Second line of summary",
      "steps:",
      "  - name: step1",
      "    agent: tier0_process",
    ].join("\n");
    const file = new File([fileContent], "uploaded_flow.yaml", {
      type: "application/x-yaml",
    });
    Object.defineProperty(file, "text", {
      value: () => Promise.resolve(fileContent),
    });

    fireEvent.change(screen.getByTestId("yaml-file-input"), {
      target: { files: [file] },
    });
    expect(await screen.findByTestId("uploaded-yaml-pill")).toBeInTheDocument();

    // Editing Workflow name updates yamlSource and clears the file pill.
    fireEvent.change(screen.getByLabelText("Workflow name"), {
      target: { value: "renamed_flow" },
    });
    expect(screen.queryByTestId("uploaded-yaml-pill")).not.toBeInTheDocument();
    expect(screen.getByTestId("import-yaml-textarea")).toHaveValue(
      [
        "name: renamed_flow",
        "description: |",
        "  First line of summary",
        "  Second line of summary",
        "steps:",
        "  - name: step1",
        "    agent: tier0_process",
      ].join("\n"),
    );

    // Clearing Description removes the entire multiline description block.
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "" },
    });
    const expectedYaml = [
      "name: renamed_flow",
      "steps:",
      "  - name: step1",
      "    agent: tier0_process",
    ].join("\n");
    expect(screen.getByTestId("import-yaml-textarea")).toHaveValue(expectedYaml);

    fireEvent.click(screen.getByRole("button", { name: /import workflow/i }));

    await waitFor(() => {
      expect(mockCreateWorkflow).toHaveBeenCalledWith({
        name: "renamed_flow",
        description: "",
        yaml_text: expectedYaml,
      });
    });
  });

  it("clears uploaded file pill on manual textarea edits and leaves invalid YAML intact during form edits", async () => {
    renderDialog();
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const fileContent =
      "name: uploaded_flow\ndescription: Original\nsteps:\n  - name: step1\n    agent: tier0_process\n";
    const file = new File([fileContent], "uploaded_flow.yaml", {
      type: "application/x-yaml",
    });
    Object.defineProperty(file, "text", {
      value: () => Promise.resolve(fileContent),
    });

    fireEvent.change(screen.getByTestId("yaml-file-input"), {
      target: { files: [file] },
    });
    expect(await screen.findByTestId("uploaded-yaml-pill")).toBeInTheDocument();

    // Manually editing textarea clears the uploaded file pill and resyncs metadata.
    const yamlInput = screen.getByTestId("import-yaml-textarea");
    const pastedYaml =
      "name: pasted_flow\ndescription: Pasted desc\nsteps:\n  - name: s1\n    agent: tier0_process\n";
    fireEvent.change(yamlInput, { target: { value: pastedYaml } });
    expect(screen.queryByTestId("uploaded-yaml-pill")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Workflow name")).toHaveValue("pasted_flow");
    expect(screen.getByLabelText("Description")).toHaveValue("Pasted desc");

    // Invalid YAML syntax is left untouched when form inputs are edited.
    const brokenYaml = "name: broken\nsteps: [unclosed";
    fireEvent.change(yamlInput, { target: { value: brokenYaml } });
    expect(screen.getByTestId("import-yaml-parse-error")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Workflow name"), {
      target: { value: "still_broken" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "New summary" },
    });
    expect(yamlInput).toHaveValue(brokenYaml);
  });

  it("leaves the YAML as typed when a half-typed name collides", async () => {
    renderDialog({ existingNames: ["code_review"] });
    await screen.findByText("Deterministic Starter");
    fireEvent.click(screen.getByTestId("create-mode-import"));

    const yamlInput = screen.getByTestId("import-yaml-textarea");
    fireEvent.input(yamlInput, {
      target: { value: "name: code_review" },
      inputType: "insertText",
    });

    expect(yamlInput).toHaveValue("name: code_review");
    expect(screen.getByLabelText("Workflow name")).toHaveValue("code_review_2");
  });

  it("syncs only YAML it can edit safely", () => {
    const quotedKey = '"name": old\nsteps: []\n';
    const flow = "{name: old, steps: []}\n";
    expect(syncImportYamlMetadata(quotedKey, { name: "new" })).toBe(quotedKey);
    expect(syncImportYamlMetadata(flow, { description: "" })).toBe(flow);
    expect(syncImportYamlMetadata(flow, { name: "new" })).toBe(flow);
    expect(
      syncImportYamlMetadata("# header\nname: old\nsteps: []\n", {
        name: "new",
        description: "What: it does",
      }),
    ).toBe('# header\nname: new\ndescription: "What: it does"\nsteps: []\n');
  });
});
