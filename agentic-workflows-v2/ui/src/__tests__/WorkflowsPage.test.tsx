import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowsPage from "../pages/WorkflowsPage";
import { setShortcutMode } from "../hooks/useShortcutMode";

const mockUseWorkflows = vi.fn();
const mockUseWorkflowTemplates = vi.fn();
const mockUseCreateWorkflow = vi.fn();
const mockUseDuplicateWorkflow = vi.fn();
const mockUseDeleteWorkflow = vi.fn();
const mockUseRuns = vi.fn();
const mockBuilderFlag = vi.fn();
const mockExportWorkflow = vi.fn();
const mockTriggerBlobDownload = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    exportWorkflow: (...args: unknown[]) => mockExportWorkflow(...args),
    triggerBlobDownload: (...args: unknown[]) => mockTriggerBlobDownload(...args),
  };
});

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflows: () => mockUseWorkflows(),
  useWorkflowTemplates: (enabled?: boolean) => mockUseWorkflowTemplates(enabled),
  useCreateWorkflow: () => mockUseCreateWorkflow(),
  useDuplicateWorkflow: () => mockUseDuplicateWorkflow(),
  useDeleteWorkflow: () => mockUseDeleteWorkflow(),
}));

vi.mock("../hooks/useRuns", () => ({
  useRuns: () => mockUseRuns(),
}));

vi.mock("../config/featureFlags", () => ({
  isWorkflowBuilderEnabled: () => mockBuilderFlag(),
}));

describe("WorkflowsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflowTemplates.mockReturnValue({
      data: [
        {
          id: "deterministic-starter",
          name: "Deterministic Starter",
          category: "No-LLM",
          description: "Process text and count characters with zero LLM calls.",
          step_count: 2,
          requires_llm: false,
          document: {
            name: "deterministic_starter",
            steps: [{ name: "step1", agent: "tier0_process" }],
          },
          yaml_text: "name: deterministic_starter\nsteps:\n  - name: step1\n",
        },
      ],
      isLoading: false,
      isError: false,
    });
    mockUseCreateWorkflow.mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    });
    mockUseDuplicateWorkflow.mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    });
    mockUseDeleteWorkflow.mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    });
    mockBuilderFlag.mockReturnValue(true);
  });

  it("renders loading placeholders", () => {
    mockUseWorkflows.mockReturnValue({ data: undefined, isLoading: true });

    const { container } = render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(3);
  });

  it("shows an API error state with a Retry button when workflows fail to load", () => {
    const refetch = vi.fn();
    mockUseWorkflows.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("catalog unavailable"),
      refetch,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/catalog unavailable/i);
    expect(alert).not.toHaveTextContent("[!]");
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("collapses an unreachable API error to a quiet status note with Retry", () => {
    const refetch = vi.fn();
    mockUseWorkflows.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new TypeError("Failed to fetch"),
      refetch,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Couldn't load workflows. The API server is unreachable.",
    );
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("shows an empty catalog state with a single Create workflow action", () => {
    mockUseWorkflows.mockReturnValue({
      data: [],
      isLoading: false,
      isError: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.getByText(/no workflow definitions found/i)).toBeInTheDocument();
    const emptyButton = screen.getByTestId("empty-create-workflow-button");
    expect(emptyButton).toHaveTextContent("Create workflow");
    expect(
      screen.queryByTestId("empty-browse-templates-button"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /browse templates/i }),
    ).not.toBeInTheDocument();

    fireEvent.click(emptyButton);
    expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();
  });

  it("navigates once to the created workflow from /workflows/new without redirecting to /workflows", async () => {
    const visitedPaths: string[] = [];
    function LocationTracker() {
      const location = useLocation();
      visitedPaths.push(location.pathname);
      return null;
    }
    function EditorStub() {
      const navigate = useNavigate();
      return (
        <div data-testid="workflow-editor-route">
          <button type="button" onClick={() => navigate(-1)}>
            Back
          </button>
        </div>
      );
    }

    const mutateAsync = vi.fn().mockResolvedValue({
      name: "my_first_workflow_2",
      path: "/tmp/my_first_workflow_2.yaml",
      yaml_text: "name: my_first_workflow_2\n",
      document: { name: "deterministic_starter", steps: [] },
      step_count: 1,
    });
    mockUseWorkflows.mockReturnValue({
      data: ["my_first_workflow"],
      isLoading: false,
    });
    mockUseCreateWorkflow.mockReturnValue({
      mutateAsync,
      isPending: false,
    });

    render(
      <MemoryRouter initialEntries={["/", "/workflows/new"]}>
        <LocationTracker />
        <Routes>
          <Route path="/" element={<div data-testid="dashboard-route" />} />
          <Route path="/workflows" element={<WorkflowsPage />} />
          <Route
            path="/workflows/new"
            element={<WorkflowsPage defaultCreateOpen />}
          />
          <Route path="/workflows/:name/edit" element={<EditorStub />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByLabelText("Workflow name")).toHaveValue(
      "my_first_workflow_2",
    );

    fireEvent.click(screen.getByRole("button", { name: /create workflow/i }));

    await waitFor(() => {
      expect(screen.getByTestId("workflow-editor-route")).toBeInTheDocument();
    });
    expect(visitedPaths).not.toContain("/workflows");

    // Back returns to dashboard rather than reopening /workflows/new
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByTestId("dashboard-route")).toBeInTheDocument();
  });

  it("navigates to /workflows when dismissing CreateWorkflowDialog on /workflows/new", async () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    function LocationDisplay() {
      const location = useLocation();
      return <div data-testid="current-path">{location.pathname}</div>;
    }

    for (const dismissAction of [
      () => fireEvent.click(screen.getByRole("button", { name: "Cancel" })),
      () => fireEvent.click(screen.getByRole("button", { name: "Close modal" })),
      () => fireEvent.keyDown(document, { key: "Escape" }),
    ]) {
      const { unmount } = render(
        <MemoryRouter initialEntries={["/workflows/new"]}>
          <LocationDisplay />
          <Routes>
            <Route path="/workflows" element={<WorkflowsPage />} />
            <Route
              path="/workflows/new"
              element={<WorkflowsPage defaultCreateOpen />}
            />
          </Routes>
        </MemoryRouter>,
      );

      expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();
      dismissAction();

      await waitFor(() => {
        expect(screen.getByTestId("current-path")).toHaveTextContent(
          "/workflows",
        );
      });
      expect(
        screen.queryByTestId("create-workflow-dialog"),
      ).not.toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getByTestId("new-workflow-button")).toHaveFocus();
      });
      unmount();
    }
  });

  it("shows a New workflow button in the header and opens the template gallery", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByTestId("new-workflow-button"));
    expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();
    expect(screen.getByText("Create a workflow")).toBeInTheDocument();
  });

  it("restores focus to the triggering New workflow button when CreateWorkflowDialog is dismissed", async () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>,
    );

    const newWorkflowButton = screen.getByTestId("new-workflow-button");

    for (const dismissAction of [
      () => fireEvent.keyDown(document, { key: "Escape" }),
      () => fireEvent.click(screen.getByRole("button", { name: "Cancel" })),
      () => fireEvent.click(screen.getByRole("button", { name: "Close modal" })),
    ]) {
      newWorkflowButton.focus();
      fireEvent.click(newWorkflowButton);
      expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();

      dismissAction();

      await waitFor(() => {
        expect(
          screen.queryByTestId("create-workflow-dialog"),
        ).not.toBeInTheDocument();
        expect(newWorkflowButton).toHaveFocus();
      });
    }
  });

  it("restores focus to the empty-state Create workflow button when CreateWorkflowDialog is dismissed", async () => {
    mockUseWorkflows.mockReturnValue({
      data: [],
      isLoading: false,
      isError: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>,
    );

    const emptyCreateButton = screen.getByTestId("empty-create-workflow-button");

    for (const dismissAction of [
      () => fireEvent.keyDown(document, { key: "Escape" }),
      () => fireEvent.click(screen.getByRole("button", { name: "Cancel" })),
      () => fireEvent.click(screen.getByRole("button", { name: "Close modal" })),
    ]) {
      emptyCreateButton.focus();
      fireEvent.click(emptyCreateButton);
      expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();

      dismissAction();

      await waitFor(() => {
        expect(
          screen.queryByTestId("create-workflow-dialog"),
        ).not.toBeInTheDocument();
        expect(emptyCreateButton).toHaveFocus();
      });
    }
  });

  it("resets transient CreateWorkflowDialog state on reopen and gates template fetching while closed", async () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });
    mockUseWorkflowTemplates.mockReturnValue({
      data: [
        {
          id: "deterministic-starter",
          name: "Deterministic Starter",
          category: "No-LLM",
          description: "Process text and count characters with zero LLM calls.",
          step_count: 2,
          requires_llm: false,
          document: {
            name: "deterministic_starter",
            steps: [{ name: "step1", agent: "tier0_process" }],
          },
          yaml_text: "name: deterministic_starter\nsteps:\n  - name: step1\n",
        },
        {
          id: "tiered-code-review",
          name: "Tiered Code Review",
          category: "Review",
          description: "Parse code, review findings, and score against a rubric.",
          step_count: 4,
          requires_llm: true,
          document: {
            name: "tiered_code_review",
            steps: [{ name: "parse_code", agent: "tier0_parser" }],
          },
          yaml_text: "name: tiered_code_review\nsteps:\n  - name: parse_code\n",
        },
      ],
      isLoading: false,
      isError: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>,
    );

    // Templates query stays gated off while the dialog is closed.
    expect(mockUseWorkflowTemplates).toHaveBeenCalledWith(false);
    expect(mockUseWorkflowTemplates).not.toHaveBeenCalledWith(true);

    const newWorkflowButton = screen.getByTestId("new-workflow-button");
    fireEvent.click(newWorkflowButton);
    expect(mockUseWorkflowTemplates).toHaveBeenLastCalledWith(true);

    // Mutate category filter, selected template, workflow name, and description.
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(screen.getByRole("button", { name: "Review" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByTestId("template-card-tiered-code-review")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.change(screen.getByLabelText("Workflow name"), {
      target: { value: "edited_workflow_name" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Temporary description" },
    });

    // Dismiss and verify template query returns to disabled.
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(
        screen.queryByTestId("create-workflow-dialog"),
      ).not.toBeInTheDocument();
    });
    expect(mockUseWorkflowTemplates).toHaveBeenLastCalledWith(false);

    // Reopen and verify all transient state reset to fresh defaults.
    fireEvent.click(newWorkflowButton);
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Review" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    expect(
      screen.getByTestId("template-card-deterministic-starter"),
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Workflow name")).toHaveValue("my_first_workflow");
    expect(screen.getByLabelText("Description")).toHaveValue("");
  });

  it("filters workflows by search query", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review", "triage_workflow"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("code_review")).toBeInTheDocument();
    expect(screen.getByText("triage_workflow")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Filter by name…"), {
      target: { value: "triage" },
    });

    expect(screen.queryByText("code_review")).not.toBeInTheDocument();
    expect(screen.getByText("triage_workflow")).toBeInTheDocument();
  });

  it("shows the empty search state with capitalized copy and a Clear filter button", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    const filterInput = screen.getByPlaceholderText("Filter by name…");
    fireEvent.change(filterInput, {
      target: { value: "missing" },
    });

    expect(screen.getByText("0 matches")).toBeInTheDocument();
    expect(screen.getByText(/No workflows match/)).toBeInTheDocument();
    expect(screen.getByText("missing")).toBeInTheDocument();

    const clearButton = screen.getByRole("button", { name: "Clear filter" });
    fireEvent.click(clearButton);

    expect(filterInput).toHaveValue("");
    expect(filterInput).toHaveFocus();
    expect(screen.getByText("code_review")).toBeInTheDocument();
  });

  it("pluralizes definition and search match counts and aligns column header spacers", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    const { rerender } = render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.getByText(/definition ·/)).toHaveTextContent(/^1 definition ·/);

    const filterInput = screen.getByPlaceholderText("Filter by name…");
    fireEvent.change(filterInput, { target: { value: "code" } });
    expect(screen.getByText("1 match")).toBeInTheDocument();

    const header = screen.getByTestId("workflows-column-header");
    expect(header.querySelector(".w-4")).toBeInTheDocument();
    expect(header.querySelector(".w-\\[74px\\]")).toBeInTheDocument();
    expect(header.querySelector(".w-11")).toBeInTheDocument();

    // Multiple workflows: plural definition count and plural match count.
    mockUseWorkflows.mockReturnValue({
      data: ["code_review", "code_audit"],
      isLoading: false,
    });
    rerender(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.getByText(/definitions ·/)).toHaveTextContent(/^2 definitions ·/);
    expect(screen.getByText("2 matches")).toBeInTheDocument();
  });

  it("links each workflow to its detail and editor routes", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review", "triage_workflow"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    // Behavioral: the testid-tagged link must point at the detail route.
    const link = screen.getByTestId("workflow-link-code_review");
    expect(link).toHaveAttribute("href", "/workflows/code_review");
    const editLink = screen.getByTestId("workflow-edit-code_review");
    expect(editLink).toHaveAttribute("href", "/workflows/code_review/edit");
    expect(editLink).toHaveAccessibleName("Edit code_review workflow");
    // The definitions count lives once, in the scope line (no hero numeral).
    expect(screen.getByText(/definitions ·/)).toHaveTextContent(/^2 definitions/);
    expect(screen.queryByText("Definitions")).not.toBeInTheDocument();
  });

  it("hides edit actions when the workflow builder is disabled", () => {
    mockBuilderFlag.mockReturnValue(false);
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    expect(screen.getByTestId("workflow-link-code_review")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-edit-code_review")).not.toBeInTheDocument();
  });

  describe("filter shortcut guards and modes", () => {
    afterEach(() => {
      act(() => setShortcutMode("single"));
      localStorage.clear();
    });

    it("focuses the filter input on / in single mode and suppresses in typing targets and overlays", () => {
      mockUseWorkflows.mockReturnValue({
        data: ["code_review"],
        isLoading: false,
      });

      render(
        <MemoryRouter>
          <textarea aria-label="Notes" />
          <select aria-label="Chooser">
            <option value="a">A</option>
          </select>
          <div contentEditable="true" tabIndex={0} data-testid="editable" />
          <div role="dialog" tabIndex={-1} data-testid="modal" />
          <WorkflowsPage />
        </MemoryRouter>
      );

      const search = screen.getByLabelText("Filter workflows by name");
      expect(search).toHaveAttribute("aria-keyshortcuts", "/");

      // Suppressed in textarea, select, contenteditable, and open modal overlay.
      for (const el of [
        screen.getByLabelText("Notes"),
        screen.getByLabelText("Chooser"),
        screen.getByTestId("editable"),
        screen.getByTestId("modal"),
      ]) {
        el.focus();
        fireEvent.keyDown(el, { key: "/" });
        expect(search).not.toHaveFocus();
      }

      // Fires at page level.
      (document.activeElement as HTMLElement | null)?.blur?.();
      fireEvent.keyDown(window, { key: "/" });
      expect(search).toHaveFocus();
    });

    it("blocks / and removes aria-keyshortcuts when shortcuts are off", () => {
      setShortcutMode("off");
      mockUseWorkflows.mockReturnValue({
        data: ["code_review"],
        isLoading: false,
      });

      render(
        <MemoryRouter>
          <WorkflowsPage />
        </MemoryRouter>
      );

      const search = screen.getByLabelText("Filter workflows by name");
      expect(search).not.toHaveAttribute("aria-keyshortcuts");
      fireEvent.keyDown(window, { key: "/" });
      expect(search).not.toHaveFocus();
    });

    it("requires Alt+Shift+/ and updates aria-keyshortcuts in modifier mode", () => {
      setShortcutMode("modifier");
      mockUseWorkflows.mockReturnValue({
        data: ["code_review"],
        isLoading: false,
      });

      render(
        <MemoryRouter>
          <WorkflowsPage />
        </MemoryRouter>
      );

      const search = screen.getByLabelText("Filter workflows by name");
      expect(search).toHaveAttribute("aria-keyshortcuts", "Alt+Shift+/");

      fireEvent.keyDown(window, { key: "/" });
      expect(search).not.toHaveFocus();

      fireEvent.keyDown(window, {
        key: "?",
        code: "Slash",
        altKey: true,
        shiftKey: true,
      });
      expect(search).toHaveFocus();
    });
  });

  describe("workflow row lifecycle actions", () => {
    it("renders row overflow menu with Export YAML, Duplicate, and Delete actions", async () => {
      const exportBlob = new Blob(["name: code_review\n"], {
        type: "application/x-yaml",
      });
      mockExportWorkflow.mockResolvedValue({
        blob: exportBlob,
        filename: "code_review.yaml",
      });
      const duplicateMutateAsync = vi.fn().mockResolvedValue({
        name: "code_review_copy",
        path: "/tmp/code_review_copy.yaml",
        yaml_text: "name: code_review_copy\n",
        document: { name: "code_review_copy", steps: [] },
        step_count: 1,
      });
      const deleteMutateAsync = vi.fn().mockResolvedValue({
        name: "code_review",
        deleted: true,
      });
      mockUseDuplicateWorkflow.mockReturnValue({
        mutateAsync: duplicateMutateAsync,
        isPending: false,
      });
      mockUseDeleteWorkflow.mockReturnValue({
        mutateAsync: deleteMutateAsync,
        isPending: false,
      });
      mockUseWorkflows.mockReturnValue({
        data: ["code_review"],
        isLoading: false,
      });

      render(
        <MemoryRouter initialEntries={["/workflows"]}>
          <Routes>
            <Route path="/workflows" element={<WorkflowsPage />} />
            <Route
              path="/workflows/:name/edit"
              element={<div data-testid="editor-route" />}
            />
          </Routes>
        </MemoryRouter>,
      );

      // Open overflow menu and click Export YAML.
      const trigger = screen.getByTestId("workflow-actions-code_review");
      fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
      fireEvent.click(await screen.findByRole("menuitem", { name: /export yaml/i }));

      await waitFor(() => {
        expect(mockExportWorkflow).toHaveBeenCalledWith("code_review");
        expect(mockTriggerBlobDownload).toHaveBeenCalledWith(
          exportBlob,
          "code_review.yaml",
        );
      });

      // Open overflow menu and click Delete -> requires typing workflow name.
      fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
      fireEvent.click(await screen.findByRole("menuitem", { name: /delete/i }));

      expect(screen.getByTestId("delete-workflow-dialog")).toBeInTheDocument();
      const confirmDeleteBtn = screen.getByRole("button", {
        name: /delete workflow/i,
      });
      expect(confirmDeleteBtn).toBeDisabled();

      fireEvent.change(screen.getByLabelText(/type code_review to confirm/i), {
        target: { value: "code_review" },
      });
      expect(confirmDeleteBtn).not.toBeDisabled();
      fireEvent.click(confirmDeleteBtn);

      await waitFor(() => {
        expect(deleteMutateAsync).toHaveBeenCalledWith("code_review");
      });

      // Open overflow menu and click Duplicate -> navigates to duplicated workflow editor.
      fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
      fireEvent.click(await screen.findByRole("menuitem", { name: /duplicate/i }));

      expect(screen.getByTestId("duplicate-workflow-dialog")).toBeInTheDocument();
      expect(screen.getByLabelText("New workflow name")).toHaveValue(
        "code_review_copy",
      );
      fireEvent.click(
        screen.getByRole("button", { name: /duplicate workflow/i }),
      );

      await waitFor(() => {
        expect(duplicateMutateAsync).toHaveBeenCalledWith({
          sourceName: "code_review",
          request: { name: "code_review_copy" },
        });
        expect(screen.getByTestId("editor-route")).toBeInTheDocument();
      });
    });

    it.each([/duplicate/i, /delete/i])(
      "puts focus back on the row's menu button after %s is cancelled",
      async (action) => {
        mockUseWorkflows.mockReturnValue({
          data: ["code_review"],
          isLoading: false,
        });
        mockUseDuplicateWorkflow.mockReturnValue({
          mutateAsync: vi.fn(),
          isPending: false,
        });
        mockUseDeleteWorkflow.mockReturnValue({
          mutateAsync: vi.fn(),
          isPending: false,
        });
        render(
          <MemoryRouter initialEntries={["/workflows"]}>
            <WorkflowsPage />
          </MemoryRouter>,
        );
        const trigger = screen.getByTestId("workflow-actions-code_review");
        trigger.focus();
        fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
        fireEvent.click(await screen.findByRole("menuitem", { name: action }));

        fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));

        await waitFor(() => expect(trigger).toHaveFocus());
      },
    );
  });
});
