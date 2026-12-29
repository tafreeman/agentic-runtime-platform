import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowsPage from "../pages/WorkflowsPage";
import { setShortcutMode } from "../hooks/useShortcutMode";

const mockUseWorkflows = vi.fn();
const mockUseWorkflowTemplates = vi.fn();
const mockUseCreateWorkflow = vi.fn();
const mockUseRuns = vi.fn();
const mockBuilderFlag = vi.fn();

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflows: () => mockUseWorkflows(),
  useWorkflowTemplates: () => mockUseWorkflowTemplates(),
  useCreateWorkflow: () => mockUseCreateWorkflow(),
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

  it("shows an empty catalog state with New workflow and Browse templates actions", () => {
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
    expect(screen.getByTestId("empty-new-workflow-button")).toBeInTheDocument();
    expect(screen.getByTestId("empty-browse-templates-button")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("empty-browse-templates-button"));
    expect(screen.getByTestId("create-workflow-dialog")).toBeInTheDocument();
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

  it("shows the empty search state", () => {
    mockUseWorkflows.mockReturnValue({
      data: ["code_review"],
      isLoading: false,
    });

    render(
      <MemoryRouter>
        <WorkflowsPage />
      </MemoryRouter>
    );

    fireEvent.change(screen.getByPlaceholderText("Filter by name…"), {
      target: { value: "missing" },
    });

    // The empty state renders: no workflows match "<span>missing</span>"
    expect(screen.getByText(/no workflows match/i)).toBeInTheDocument();
    expect(screen.getByText("missing")).toBeInTheDocument();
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
});
