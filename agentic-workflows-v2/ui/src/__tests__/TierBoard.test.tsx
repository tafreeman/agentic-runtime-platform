import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TierBoard from "../components/settings/TierBoard";
import type { TierSettingsResponse } from "../api/types";
import { expectLabelInName } from "./a11yLabelInName";

const mockGetTierSettings = vi.fn();
const mockPutTierSettings = vi.fn();
const mockHealthCheck = vi.fn();

const toastSpy = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: toastSpy }));

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    getTierSettings: (...args: unknown[]) => mockGetTierSettings(...args),
    putTierSettings: (...args: unknown[]) => mockPutTierSettings(...args),
    healthCheck: () => mockHealthCheck(),
  };
});

function makeTierResponse(
  overrides: Partial<TierSettingsResponse> = {},
): TierSettingsResponse {
  return {
    tiers: [
      { tier: 0, default_chain: [], override: [], effective: [] },
      {
        tier: 1,
        default_chain: ["anthropic:haiku", "ollama:qwen"],
        override: [],
        effective: ["anthropic:haiku", "ollama:qwen"],
      },
      {
        tier: 2,
        default_chain: ["anthropic:sonnet"],
        override: ["ollama:qwen", "anthropic:sonnet"],
        effective: ["ollama:qwen", "anthropic:sonnet"],
      },
      { tier: 3, default_chain: ["anthropic:sonnet"], override: [], effective: ["anthropic:sonnet"] },
      { tier: 4, default_chain: ["anthropic:opus"], override: [], effective: ["anthropic:opus"] },
      { tier: 5, default_chain: ["anthropic:opus"], override: [], effective: ["anthropic:opus"] },
    ],
    models: [
      {
        id: "anthropic:haiku",
        provider: "anthropic",
        capabilities: ["tools"],
        capability_overridden: false,
      },
      {
        id: "ollama:qwen",
        provider: "ollama",
        capabilities: ["tools", "thinking"],
        capability_overridden: true,
      },
      {
        id: "anthropic:sonnet",
        provider: "anthropic",
        capabilities: ["tools", "vision"],
        capability_overridden: false,
      },
      {
        id: "anthropic:opus",
        provider: "anthropic",
        capabilities: ["tools", "vision", "thinking"],
        capability_overridden: false,
      },
    ],
    known_capabilities: ["tools", "thinking", "vision"],
    ...overrides,
  };
}

function renderBoard() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <TierBoard />
    </QueryClientProvider>,
  );
}

describe("TierBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "test" });
    mockGetTierSettings.mockResolvedValue(makeTierResponse());
    mockPutTierSettings.mockResolvedValue(makeTierResponse());
  });

  it("renders tier sections T0–T5 with effective chains and the routing winner", async () => {
    renderBoard();

    for (const label of ["T0", "T1", "T2", "T3", "T4", "T5"]) {
      expect(await screen.findByText(label)).toBeInTheDocument();
    }
    expect(
      screen.getByText(/no model chain — tier 0 runs deterministic/),
    ).toBeInTheDocument();
    expect(screen.getByText("anthropic:haiku")).toBeInTheDocument();
    expect(screen.getAllByText("ollama:qwen").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Routes here").length).toBeGreaterThan(0);
    expect(screen.getByText("reranked")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "reset to default for tier 2" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("overridden").length).toBeGreaterThan(0);
  });

  it("moving the first chip down sends the swapped tier order", async () => {
    renderBoard();
    await screen.findByText("T1");

    fireEvent.click(
      screen.getByRole("button", { name: "Move anthropic:haiku down in tier 1" }),
    );

    await waitFor(() => expect(mockPutTierSettings).toHaveBeenCalledTimes(1));
    expect(mockPutTierSettings).toHaveBeenCalledWith({
      tier_overrides: { "1": ["ollama:qwen", "anthropic:haiku"] },
    });
  });

  it("moving the last chip up sends the swapped tier order", async () => {
    renderBoard();
    await screen.findByText("T1");

    fireEvent.click(
      screen.getByRole("button", { name: "Move ollama:qwen up in tier 1" }),
    );

    await waitFor(() => expect(mockPutTierSettings).toHaveBeenCalledTimes(1));
    expect(mockPutTierSettings).toHaveBeenCalledWith({
      tier_overrides: { "1": ["ollama:qwen", "anthropic:haiku"] },
    });
  });

  it("disables move-up on the winner and move-down on the last entry", async () => {
    renderBoard();
    await screen.findByText("T1");

    expect(
      screen.getByRole("button", { name: "Move anthropic:haiku up in tier 1" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Move ollama:qwen down in tier 1" }),
    ).toBeDisabled();
  });

  it("reset-to-default sends an empty override list for the tier", async () => {
    renderBoard();
    await screen.findByText("T2");

    fireEvent.click(
      screen.getByRole("button", { name: "reset to default for tier 2" }),
    );

    await waitFor(() => expect(mockPutTierSettings).toHaveBeenCalledTimes(1));
    expect(mockPutTierSettings).toHaveBeenCalledWith({
      tier_overrides: { "2": [] },
    });
  });

  it("capability editor toggles a tag and saves model_capabilities", async () => {
    renderBoard();
    await screen.findByText("T1");

    fireEvent.click(
      screen.getByRole("button", {
        name: "anthropic:haiku Routes here tools, tier 1, edit capabilities",
      }),
    );
    const thinking = screen.getByRole("button", { name: "thinking" });
    expect(thinking).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: "tools" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    fireEvent.click(thinking);
    expect(thinking).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "save capabilities" }));

    await waitFor(() => expect(mockPutTierSettings).toHaveBeenCalledTimes(1));
    expect(mockPutTierSettings).toHaveBeenCalledWith({
      model_capabilities: { "anthropic:haiku": ["tools", "thinking"] },
    });
  });

  it("clear override sends an empty capability list for the model", async () => {
    renderBoard();
    await screen.findByText("T1");

    fireEvent.click(
      screen.getByRole("button", {
        name: "ollama:qwen tools thinking overridden, tier 1, edit capabilities",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "clear override" }));

    await waitFor(() => expect(mockPutTierSettings).toHaveBeenCalledTimes(1));
    expect(mockPutTierSettings).toHaveBeenCalledWith({
      model_capabilities: { "ollama:qwen": [] },
    });
  });

  it("renders a tier save failure as readable copy with the server detail", async () => {
    mockPutTierSettings.mockRejectedValue(
      new Error('API 500: {"detail":"settings file is read-only"}'),
    );
    renderBoard();
    await screen.findByText("T2");

    fireEvent.click(
      screen.getByRole("button", { name: "reset to default for tier 2" }),
    );

    expect(
      await screen.findByText(
        "save failed: The API failed (HTTP 500): settings file is read-only. Check the API server log, then retry.",
      ),
    ).toHaveAttribute("role", "alert");
  });

  it("disables tier mutations while the API is down and says why", async () => {
    mockHealthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
    renderBoard();
    await screen.findByText("T1");

    const tierHint = screen.getByText(/Reordering and saving are unavailable/);
    const moveDown = screen.getByRole("button", {
      name: "Move anthropic:haiku down in tier 1",
    });
    expect(moveDown).toBeDisabled();
    expect(moveDown).toHaveAttribute("aria-describedby", tierHint.id);
    expect(
      screen.getByRole("button", { name: "reset to default for tier 2" }),
    ).toBeDisabled();
    expect(mockPutTierSettings).not.toHaveBeenCalled();
  });

  it("shows pending button states and Sonner toasts for tier mutations", async () => {
    let resolvePut!: (value: TierSettingsResponse) => void;
    mockPutTierSettings.mockImplementation(
      () =>
        new Promise<TierSettingsResponse>((resolve) => {
          resolvePut = resolve;
        }),
    );

    const { container } = renderBoard();
    await screen.findByText("T2");

    // 1. Reset tier to default -> pending "Resetting..." + aria-busy + success toast
    const resetBtn = screen.getByRole("button", { name: "reset to default for tier 2" });
    fireEvent.click(resetBtn);
    await waitFor(() => {
      expect(resetBtn).toHaveTextContent("Resetting...");
      expect(resetBtn).toHaveAccessibleName("Resetting... for tier 2");
      expect(resetBtn).toHaveAttribute("aria-busy", "true");
    });
    expectLabelInName(container);
    resolvePut(makeTierResponse());
    await waitFor(() =>
      expect(toastSpy.success).toHaveBeenCalledWith("Reset tier 2 to default."),
    );

    // 2. Save capabilities -> pending "Saving..." + aria-busy + success toast
    fireEvent.click(
      screen.getByRole("button", {
        name: "anthropic:haiku Routes here tools, tier 1, edit capabilities",
      }),
    );
    const saveCapBtn = screen.getByRole("button", { name: "save capabilities" });
    fireEvent.click(saveCapBtn);
    await waitFor(() => {
      expect(saveCapBtn).toHaveTextContent("Saving...");
      expect(saveCapBtn).toHaveAttribute("aria-busy", "true");
    });
    resolvePut(makeTierResponse());
    await waitFor(() =>
      expect(toastSpy.success).toHaveBeenCalledWith(
        "Saved capabilities for anthropic:haiku.",
      ),
    );

    // 3. Clear capability override -> pending "Clearing..." + aria-busy + success toast
    fireEvent.click(
      screen.getByRole("button", {
        name: "ollama:qwen tools thinking overridden, tier 1, edit capabilities",
      }),
    );
    const clearCapBtn = screen.getByRole("button", { name: "clear override" });
    fireEvent.click(clearCapBtn);
    await waitFor(() => {
      expect(clearCapBtn).toHaveTextContent("Clearing...");
      expect(clearCapBtn).toHaveAttribute("aria-busy", "true");
    });
    resolvePut(makeTierResponse());
    await waitFor(() =>
      expect(toastSpy.success).toHaveBeenCalledWith(
        "Cleared capability override for ollama:qwen.",
      ),
    );

    // 4. Reorder tier -> aria-busy on active move button + success toast
    const moveDownBtn = screen.getByRole("button", {
      name: "Move anthropic:haiku down in tier 1",
    });
    fireEvent.click(moveDownBtn);
    await waitFor(() =>
      expect(moveDownBtn).toHaveAttribute("aria-busy", "true"),
    );
    resolvePut(makeTierResponse());
    await waitFor(() =>
      expect(toastSpy.success).toHaveBeenCalledWith("Saved tier 1 order."),
    );

    // 5. Failed tier mutation -> error toast
    mockPutTierSettings.mockRejectedValueOnce(new Error("API 500: disk full"));
    fireEvent.click(
      screen.getByRole("button", { name: "reset to default for tier 2" }),
    );
    await waitFor(() => expect(toastSpy.error).toHaveBeenCalledTimes(1));
  });

  it("renders complete dry-run guidance for empty tiers with or without a capability", async () => {
    renderBoard();
    await screen.findByTestId("routing-dry-run");

    const tierSelect = screen.getByLabelText("Tier (dry run)");
    const capSelect = screen.getByLabelText("Required capability (dry run)");

    // Tier 0 with "Any capability" (empty string)
    fireEvent.change(tierSelect, { target: { value: "0" } });
    fireEvent.change(capSelect, { target: { value: "" } });
    expect(
      screen.getByText("No models are configured for tier 0."),
    ).toBeInTheDocument();

    // Tier 0 with a specific capability
    fireEvent.change(capSelect, { target: { value: "vision" } });
    expect(
      screen.getByText("No tier 0 candidate advertises vision."),
    ).toBeInTheDocument();
  });

  it("satisfies WCAG 2.2 SC 2.5.3 Label in Name across tier board controls", async () => {
    const { container } = renderBoard();
    await screen.findByText("T1");
    expectLabelInName(container);

    fireEvent.click(
      screen.getByRole("button", {
        name: "anthropic:haiku Routes here tools, tier 1, edit capabilities",
      }),
    );
    expectLabelInName(container);
  });

  it("shows Unsaved changes when capability tags are edited and guards switching or closing dirty rows", async () => {
    const onDirtyChange = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <TierBoard onDirtyChange={onDirtyChange} />
      </QueryClientProvider>,
    );
    await screen.findByText("T1");

    const haikuBtn = screen.getByRole("button", {
      name: "anthropic:haiku Routes here tools, tier 1, edit capabilities",
    });
    const qwenBtn = screen.getByRole("button", {
      name: "ollama:qwen tools thinking overridden, tier 1, edit capabilities",
    });

    // Opening without edits is clean; switching to another row does not prompt.
    fireEvent.click(haikuBtn);
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    fireEvent.click(qwenBtn);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByText(/CAPABILITIES · ollama:qwen/)).toBeInTheDocument();

    // Toggling a tag marks the editor dirty and shows Unsaved changes.
    fireEvent.click(screen.getByRole("button", { name: "vision" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    // Switching to another row opens UnsavedChangesDialog; Keep editing preserves edits.
    fireEvent.click(haikuBtn);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(/ollama:qwen/);
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "vision" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    // Closing the same dirty row also prompts; confirming discards and closes.
    fireEvent.click(qwenBtn);
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.queryByText(/CAPABILITIES · ollama:qwen/)).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    // Toggling a tag on and back off returns to clean state (no prompt on close).
    fireEvent.click(haikuBtn);
    fireEvent.click(screen.getByRole("button", { name: "thinking" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "thinking" }));
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    fireEvent.click(haikuBtn);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
});
