import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryRouter,
  RouterProvider,
  useLocation,
} from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ModelFinderPage from "../pages/ModelFinderPage";
import type {
  ModelCandidate,
  ModelRecommendationResponse,
} from "../api/types";

const mockGetModelRecommendations = vi.fn();
const mockGetHardwareOverride = vi.fn();
const mockHealthCheck = vi.fn();
const mockListModelPacks = vi.fn();
const mockGetTierSettings = vi.fn();
const mockProbeModels = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    getModelRecommendations: (...args: unknown[]) =>
      mockGetModelRecommendations(...args),
    getHardwareOverride: (...args: unknown[]) =>
      mockGetHardwareOverride(...args),
    listModelPacks: (...args: unknown[]) => mockListModelPacks(...args),
    getTierSettings: (...args: unknown[]) => mockGetTierSettings(...args),
    probeModels: (...args: unknown[]) => mockProbeModels(...args),
    // Mutating actions are gated on the shared backend-health cache.
    healthCheck: () => mockHealthCheck(),
  };
});

function makeModel(overrides: Partial<ModelCandidate> = {}): ModelCandidate {
  return {
    id: "m-1",
    name: "acme/tiny-llm-7b",
    provider: "acme",
    categories: ["general"],
    downloads: 12000,
    likes: 340,
    forks: 12,
    release_date: "2025-01-01",
    parameters_b: 7,
    quantization: "Q4",
    min_ram_gb: 8,
    recommended_ram_gb: 16,
    min_vram_gb: 0,
    context_tokens: 8192,
    license: "apache-2.0",
    url: "https://example.com/acme/tiny-llm-7b",
    fit_score: 92,
    fit_reason: "comfortable on detected RAM",
    runnable: true,
    ...overrides,
  };
}

function makeResponse(
  overrides: Partial<ModelRecommendationResponse> = {},
): ModelRecommendationResponse {
  return {
    category: "all",
    sort_order: ["downloads", "fit"],
    profile: {
      os: "linux",
      architecture: "x86_64",
      cpu_name: "Test CPU 16C",
      cpu_cores_logical: 16,
      cpu_cores_physical: 8,
      cpu_max_mhz: 4200,
      ram_gb: 32,
      accelerators: [
        { kind: "gpu", name: "Test GPU", memory_gb: 12, vendor: "acme" },
      ],
      estimated_cinebench_r23_multi: 18500,
      estimated_tokens_per_second_7b_q4: 42,
      performance_tier: "workstation",
      notes: ["estimated throughput is heuristic"],
    },
    models: [
      makeModel({ id: "s-1", name: "acme/headroom-7b", fit_score: 92, runnable: true }),
      makeModel({
        id: "a-1",
        name: "acme/comfortable-13b",
        fit_score: 70,
        runnable: true,
      }),
      makeModel({
        id: "c-1",
        name: "beta/tight-70b",
        provider: "beta",
        fit_score: 20,
        runnable: false,
      }),
    ],
    ...overrides,
  };
}

function RedirectTarget({ label }: { label: string }) {
  const { pathname, search } = useLocation();
  return (
    <div data-testid="redirect-target">
      {label}:{pathname + search}
    </div>
  );
}

function renderPage(initialEntries: string | string[] = "/models") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const entries = Array.isArray(initialEntries)
    ? initialEntries
    : [initialEntries];
  const router = createMemoryRouter(
    [
      { path: "/models", element: <ModelFinderPage /> },
      { path: "/settings", element: <RedirectTarget label="settings" /> },
      { path: "/playground", element: <RedirectTarget label="playground" /> },
    ],
    { initialEntries: entries },
  );
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router, queryClient };
}

describe("ModelFinderPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "test" });
    mockGetModelRecommendations.mockResolvedValue(makeResponse());
    mockGetHardwareOverride.mockResolvedValue({ override: null });
    mockListModelPacks.mockResolvedValue({
      packs: [],
      active: null,
      workflow_bindings: {},
    });
    mockGetTierSettings.mockResolvedValue({
      tiers: [],
      models: [],
      known_capabilities: [],
    });
    mockProbeModels.mockResolvedValue({
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      no_llm_mode: false,
      models: [],
    });
  });

  it("renders only the three focused tabs: Models, Tiers, and Packs", async () => {
    renderPage();

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Models", "Tiers", "Packs"]);

    expect(screen.queryByRole("tab", { name: "Providers" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Playground" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Hardware" })).not.toBeInTheDocument();
  });

  it("supports keyboard navigation across the three tabs", async () => {
    renderPage();

    const modelsTab = screen.getByRole("tab", { name: "Models" });
    const tiersTab = screen.getByRole("tab", { name: "Tiers" });
    const packsTab = screen.getByRole("tab", { name: "Packs" });

    act(() => {
      modelsTab.focus();
    });
    fireEvent.keyDown(modelsTab, { key: "ArrowRight" });
    await waitFor(() => {
      expect(tiersTab).toHaveFocus();
      expect(tiersTab).toHaveAttribute("aria-selected", "true");
    });

    fireEvent.keyDown(tiersTab, { key: "End" });
    await waitFor(() => {
      expect(packsTab).toHaveFocus();
      expect(packsTab).toHaveAttribute("aria-selected", "true");
    });

    fireEvent.keyDown(packsTab, { key: "Home" });
    await waitFor(() => {
      expect(modelsTab).toHaveFocus();
      expect(modelsTab).toHaveAttribute("aria-selected", "true");
    });
  });

  it("exposes the category and sort selects with accessible names", async () => {
    renderPage();

    expect(screen.getByLabelText("Model category")).toBeInTheDocument();
    expect(screen.getByLabelText("Sort models by")).toBeInTheDocument();
    await waitFor(() =>
      expect(mockGetModelRecommendations).toHaveBeenCalledWith("all", "downloads"),
    );
  });

  it("refetches recommendations when category and sort change", async () => {
    renderPage();

    fireEvent.change(screen.getByLabelText("Model category"), {
      target: { value: "swe" },
    });
    fireEvent.change(screen.getByLabelText("Sort models by"), {
      target: { value: "fit" },
    });

    await waitFor(() =>
      expect(mockGetModelRecommendations).toHaveBeenCalledWith("swe", "fit"),
    );
  });

  it("renders a compact hardware summary strip linking to /settings?tab=hardware without duplicate forms", async () => {
    renderPage();

    const strip = await screen.findByTestId("hardware-summary-strip");
    await waitFor(() => {
      expect(strip).toHaveTextContent("32 GB usable memory");
    });
    expect(strip).toHaveTextContent("16 threads");
    expect(strip).toHaveTextContent("Test CPU 16C");
    expect(strip).toHaveTextContent("GPU Test GPU · 12GB");

    const editLink = screen.getByRole("link", {
      name: "Edit hardware in Settings",
    });
    expect(editLink).toHaveAttribute("href", "/settings?tab=hardware");
    expect(strip).toHaveTextContent("Detected hardware");
    expect(strip.className).not.toContain("bg-el-info-soft");

    // No duplicate HardwareOverrideForm, Scoreline, or ProviderProbeList on /models.
    expect(screen.queryByTestId("hardware-override-form")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edit-specs")).not.toBeInTheDocument();
    expect(screen.queryByText("PROVIDER BACKENDS · PROBE")).not.toBeInTheDocument();

    // Fit groups render cleanly.
    expect(
      screen.getByRole("heading", { name: "Fit for this machine" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/CAPABILITY TIERS/)).not.toBeInTheDocument();
    expect(screen.getByText("acme/headroom-7b")).toBeInTheDocument();
    expect(screen.getByText("acme/comfortable-13b")).toBeInTheDocument();
  });

  it("shows Custom hardware override and Manage override in Settings when a hardware override is active", async () => {
    mockGetHardwareOverride.mockResolvedValue({
      override: { ram_gb: 64, cpu_name: "Apple M3 Max" },
    });
    const { queryClient } = renderPage();

    const strip = await screen.findByTestId("hardware-summary-strip");
    await waitFor(() => {
      expect(strip).toHaveTextContent("Custom hardware override");
    });
    expect(strip.className).toContain("bg-el-info-soft");
    expect(strip.className).toContain("border-el-info/40");

    const manageLink = screen.getByRole("link", {
      name: "Manage override in Settings",
    });
    expect(manageLink).toHaveAttribute("href", "/settings?tab=hardware");
    expect(
      screen.queryByRole("link", { name: "Edit hardware in Settings" }),
    ).not.toBeInTheDocument();

    // Clearing the shared ["hardware-override"] cache reverts the strip immediately.
    act(() => {
      queryClient.setQueryData(["hardware-override"], { override: null });
    });

    await waitFor(() => {
      expect(strip).toHaveTextContent("Detected hardware");
    });
    expect(strip.className).not.toContain("bg-el-info-soft");
    expect(
      screen.getByRole("link", { name: "Edit hardware in Settings" }),
    ).toBeInTheDocument();
  });

  it("shows em dashes, not fabricated zeros, when the hardware profile is unavailable", async () => {
    mockGetModelRecommendations.mockRejectedValue(new Error("API 502: "));
    renderPage();

    expect(
      await screen.findByText(/Couldn't load model recommendations\. The API server is unreachable\./),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("0 GB")).not.toBeInTheDocument();
    expect(screen.queryByText("0 threads")).not.toBeInTheDocument();
    expect(screen.queryByText("CPU only")).not.toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(3);
  });

  it("rescan refreshes model recommendations", async () => {
    renderPage();

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan model recommendations",
    });
    await waitFor(() => {
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });
    mockGetModelRecommendations.mockClear();

    fireEvent.click(rescanButton);

    await waitFor(() => {
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
    });
  });

  it("rescan on the Packs tab refreshes packs, tier settings, probe, and recommendations while showing busy state", async () => {
    renderPage("/models?tab=packs");

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan model recommendations",
    });
    await waitFor(() => {
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
      expect(mockListModelPacks).toHaveBeenCalledTimes(1);
      expect(mockGetTierSettings).toHaveBeenCalledTimes(1);
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });

    mockGetModelRecommendations.mockClear();
    mockListModelPacks.mockClear();
    mockGetTierSettings.mockClear();
    mockProbeModels.mockClear();

    let resolveProbe!: (value: {
      available_providers: string[];
      unavailable_providers: string[];
      tier_defaults: Record<string, string>;
      no_llm_mode: boolean;
      models: [];
    }) => void;
    mockProbeModels.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveProbe = resolve;
        }),
    );

    fireEvent.click(rescanButton);

    await waitFor(() => {
      expect(rescanButton).toBeDisabled();
      expect(rescanButton).toHaveAttribute("aria-busy", "true");
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
      expect(mockListModelPacks).toHaveBeenCalledTimes(1);
      expect(mockGetTierSettings).toHaveBeenCalledTimes(1);
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
    });

    resolveProbe({
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      no_llm_mode: false,
      models: [],
    });

    await waitFor(() => {
      expect(rescanButton).not.toBeDisabled();
      expect(rescanButton).toHaveAttribute("aria-busy", "false");
    });
  });

  it("renders an alert with Retry when recommendations fail and recovers on retry", async () => {
    mockGetModelRecommendations.mockRejectedValueOnce(new Error("boom"));
    renderPage();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't load model recommendations\./);
    expect(alert).toHaveTextContent(/boom/);
    expect(alert).toHaveTextContent(/check the API server log/i);

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => {
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("collapses empty fit bands to a compact one-line row", async () => {
    renderPage();

    expect(await screen.findByTestId("fit-band-empty-b")).toHaveTextContent(
      "workable — none",
    );
    expect(screen.queryByText("no models in this band")).not.toBeInTheDocument();
    expect(screen.getByText("acme/headroom-7b")).toBeInTheDocument();
  });

  it("captions the S band when every runnable model fits with headroom", async () => {
    mockGetModelRecommendations.mockResolvedValue(
      makeResponse({
        models: [
          makeModel({ id: "s-1", name: "acme/headroom-7b", fit_score: 95 }),
          makeModel({ id: "s-2", name: "acme/second-7b", fit_score: 90 }),
        ],
      }),
    );
    renderPage();

    expect(await screen.findByTestId("fit-headroom-caption")).toHaveTextContent(
      "all matches fit with headroom on this machine",
    );
    expect(screen.getByTestId("fit-band-empty-a")).toBeInTheDocument();
    expect(screen.getByTestId("fit-band-empty-b")).toBeInTheDocument();
    expect(screen.getByTestId("fit-band-empty-c")).toBeInTheDocument();
  });

  it("redirects legacy /models?tab=providers to /settings?tab=providers", async () => {
    renderPage("/models?tab=providers");
    expect(await screen.findByTestId("redirect-target")).toHaveTextContent(
      "settings:/settings?tab=providers",
    );
  });

  it("redirects legacy /models?tab=hardware to /settings?tab=hardware", async () => {
    renderPage("/models?tab=hardware");
    expect(await screen.findByTestId("redirect-target")).toHaveTextContent(
      "settings:/settings?tab=hardware",
    );
  });

  it("redirects legacy /models?tab=playground preserving the model query parameter", async () => {
    renderPage("/models?tab=playground&model=openai:gpt-4o");
    expect(await screen.findByTestId("redirect-target")).toHaveTextContent(
      "playground:/playground?model=openai%3Agpt-4o",
    );
  });

  it("redirects bare /models?tab=playground to /playground", async () => {
    renderPage("/models?tab=playground");
    expect(await screen.findByTestId("redirect-target")).toHaveTextContent(
      "playground:/playground",
    );
  });

  it("prompts before leaving the Packs tab when pack edits are unsaved", async () => {
    mockListModelPacks.mockResolvedValue({
      packs: [
        {
          id: "review-stable",
          name: "Review stable",
          description: "Pinned review route",
          version: 1,
          created_at: "2026-07-14T00:00:00Z",
          updated_at: "2026-07-14T00:00:00Z",
          archived: false,
          tier_chains: { "1": ["anthropic:claude-haiku-4-5"] },
          allowed_providers: ["anthropic"],
          capability_requirements: {},
          model_capabilities: {},
          judge_model: null,
          source: "explicit",
        },
      ],
      active: { id: "review-stable", version: 1 },
      workflow_bindings: {},
    });
    mockGetTierSettings.mockResolvedValue({
      tiers: [0, 1, 2, 3, 4, 5].map((tier) => ({
        tier,
        default_chain: [],
        override: [],
        effective: [],
      })),
      models: [],
      known_capabilities: [],
    });

    renderPage("/models?tab=packs");

    const descriptionInput = await screen.findByLabelText("Pack description");
    fireEvent.change(descriptionInput, { target: { value: "Modified route" } });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Attempting to switch to Models tab opens the confirmation dialog.
    const modelsTab = screen.getByRole("tab", { name: "Models" });
    fireEvent.mouseDown(modelsTab, { button: 0 });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    // Canceling stays on the Packs tab with edits intact.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Pack description")).toHaveValue("Modified route");
    expect(screen.getByRole("tab", { name: "Packs" })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    // Confirming discards edits and switches to the Models tab without double-prompting.
    fireEvent.mouseDown(modelsTab, { button: 0 });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(
      await screen.findByTestId("hardware-summary-strip"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(modelsTab).toHaveAttribute("aria-selected", "true");
  });

  it("blocks SPA navigation and browser Back when ModelPacksPanel has unsaved edits", async () => {
    mockListModelPacks.mockResolvedValue({
      packs: [
        {
          id: "review-stable",
          name: "Review stable",
          description: "Pinned review route",
          version: 1,
          created_at: "2026-07-14T00:00:00Z",
          updated_at: "2026-07-14T00:00:00Z",
          archived: false,
          tier_chains: { "1": ["anthropic:claude-haiku-4-5"] },
          allowed_providers: ["anthropic"],
          capability_requirements: {},
          model_capabilities: {},
          judge_model: null,
          source: "explicit",
        },
      ],
      active: { id: "review-stable", version: 1 },
      workflow_bindings: {},
    });
    mockGetTierSettings.mockResolvedValue({
      tiers: [0, 1, 2, 3, 4, 5].map((tier) => ({
        tier,
        default_chain: [],
        override: [],
        effective: [],
      })),
      models: [],
      known_capabilities: [],
    });

    const { router } = renderPage(["/settings", "/models?tab=packs"]);

    const descriptionInput = await screen.findByLabelText("Pack description");
    fireEvent.change(descriptionInput, { target: { value: "Unsaved draft" } });

    // SPA navigation to /playground is blocked by UnsavedChangesDialog.
    await act(async () => {
      await router.navigate("/playground");
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    // Canceling keeps the user on /models?tab=packs with unsaved edits intact.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText("Pack description")).toHaveValue("Unsaved draft");
    expect(router.state.location.pathname).toBe("/models");

    // Browser Back is also blocked; confirming completes navigation to /settings.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(await screen.findByTestId("redirect-target")).toHaveTextContent(
      "settings:/settings",
    );
  });

  it("prompts before leaving the Tiers tab or route when TierBoard capability edits are unsaved", async () => {
    mockGetTierSettings.mockResolvedValue({
      tiers: [
        {
          tier: 1,
          default_chain: ["anthropic:haiku"],
          override: [],
          effective: ["anthropic:haiku"],
        },
      ],
      models: [
        {
          id: "anthropic:haiku",
          provider: "anthropic",
          capabilities: ["tools"],
          capability_overridden: false,
        },
      ],
      known_capabilities: ["tools", "thinking"],
    });

    const { router } = renderPage(["/settings", "/models?tab=tiers"]);

    fireEvent.click(
      await screen.findByRole("button", {
        name: "anthropic:haiku Routes here tools, tier 1, edit capabilities",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "thinking" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Switching to Models tab opens UnsavedChangesDialog.
    const modelsTab = screen.getByRole("tab", { name: "Models" });
    fireEvent.mouseDown(modelsTab, { button: 0 });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    // Keep editing preserves the dirty capability tag.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("button", { name: "thinking" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    // Browser Back is also blocked by RouteLeaveGuard.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });

    // Confirming tab switch leaves Tiers without double-prompting.
    fireEvent.mouseDown(modelsTab, { button: 0 });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(
      await screen.findByTestId("hardware-summary-strip"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(modelsTab).toHaveAttribute("aria-selected", "true");
  });
});
