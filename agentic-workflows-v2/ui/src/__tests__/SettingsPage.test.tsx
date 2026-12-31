import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryRouter,
  MemoryRouter,
  Route,
  RouterProvider,
  Routes,
  useLocation,
} from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SettingsPage from "../pages/SettingsPage";
import { recordVerification } from "../lib/modelVerification";
import type {
  ModelProbeResponse,
  ModelRecommendationResponse,
  ProviderEndpointConfig,
  ProviderSettingsResponse,
} from "../api/types";

const mockGetProviderSettings = vi.fn();
const mockPutProviderSettings = vi.fn();
const mockProbeProvider = vi.fn();
const mockProbeModels = vi.fn();
const mockLoadLmStudioModel = vi.fn();
const mockGetModelRecommendations = vi.fn();
const mockGetHardwareOverride = vi.fn();
const mockPutHardwareOverride = vi.fn();
const mockDeleteHardwareOverride = vi.fn();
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
    getProviderSettings: (...args: unknown[]) => mockGetProviderSettings(...args),
    putProviderSettings: (...args: unknown[]) => mockPutProviderSettings(...args),
    probeProvider: (...args: unknown[]) => mockProbeProvider(...args),
    probeModels: (...args: unknown[]) => mockProbeModels(...args),
    loadLmStudioModel: (...args: unknown[]) => mockLoadLmStudioModel(...args),
    getModelRecommendations: (...args: unknown[]) =>
      mockGetModelRecommendations(...args),
    getHardwareOverride: (...args: unknown[]) => mockGetHardwareOverride(...args),
    putHardwareOverride: (...args: unknown[]) => mockPutHardwareOverride(...args),
    deleteHardwareOverride: (...args: unknown[]) =>
      mockDeleteHardwareOverride(...args),
    healthCheck: () => mockHealthCheck(),
  };
});

function makeProvider(
  overrides: Partial<ProviderEndpointConfig> = {},
): ProviderEndpointConfig {
  return {
    id: "anthropic-main",
    type: "anthropic",
    label: "Anthropic",
    base_url: null,
    api_key_env: "ANTHROPIC_API_KEY",
    default_model: "claude-sonnet-4-6",
    enabled: true,
    options: {},
    ...overrides,
  };
}

function makeProviderResponse(
  overrides: Partial<ProviderSettingsResponse> = {},
): ProviderSettingsResponse {
  return {
    providers: [makeProvider()],
    provider_types: ["openai", "anthropic", "gh", "ollama", "foundry_local", "custom"],
    env_configured_providers: ["openai"],
    ...overrides,
  };
}

function makeProbe(
  overrides: Partial<ModelProbeResponse> = {},
): ModelProbeResponse {
  return {
    available_providers: ["anthropic", "ollama"],
    unavailable_providers: ["openai"],
    tier_defaults: {
      "1": "anthropic:claude-haiku-4-5",
      "2": "anthropic:claude-sonnet-4-6",
    },
    no_llm_mode: false,
    models: [
      { id: "anthropic:claude-haiku-4-5", provider: "anthropic", tier: 1, available: true },
      { id: "anthropic:claude-sonnet-4-6", provider: "anthropic", tier: 2, available: true },
      { id: "openai:gpt-4o", provider: "openai", tier: 2, available: false },
      { id: "ollama:qwen3:8b", provider: "ollama", tier: 2, available: true },
    ],
    ...overrides,
  };
}

function makeRecommendations(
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
      notes: [],
    },
    models: [],
    ...overrides,
  };
}

function DestinationEcho({ label }: { label: string }) {
  const { pathname, search } = useLocation();
  return (
    <div data-testid="nav-destination">
      {label}:{pathname + search}
    </div>
  );
}

function renderPage(initialEntry = "/settings") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/settings" element={<SettingsPage />} />
          <Route
            path="/playground"
            element={<DestinationEcho label="playground" />}
          />
          <Route path="/models" element={<DestinationEcho label="models" />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

function renderPageWithDataRouter(initialEntries: string | string[] = "/settings") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const entries = Array.isArray(initialEntries) ? initialEntries : [initialEntries];
  const router = createMemoryRouter(
    [
      { path: "/settings", element: <SettingsPage /> },
      { path: "/playground", element: <DestinationEcho label="playground" /> },
      { path: "/models", element: <DestinationEcho label="models" /> },
    ],
    { initialEntries: entries },
  );
  const result = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...result, queryClient, router };
}

describe("SettingsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "test" });
    mockGetProviderSettings.mockResolvedValue(makeProviderResponse());
    mockPutProviderSettings.mockResolvedValue(makeProviderResponse());
    mockProbeModels.mockResolvedValue(makeProbe());
    mockGetModelRecommendations.mockResolvedValue(makeRecommendations());
    mockGetHardwareOverride.mockResolvedValue({ override: null });
    mockPutHardwareOverride.mockResolvedValue({
      profile: makeRecommendations().profile,
      override: {},
    });
    mockDeleteHardwareOverride.mockResolvedValue({
      profile: makeRecommendations().profile,
      override: null,
    });
    mockLoadLmStudioModel.mockResolvedValue({
      model: "lmstudio:qwen/qwen3.5-9b",
      status: "loaded",
      instance_id: "qwen-instance",
      load_time_seconds: 1.5,
      running: true,
    });
  });

  it("renders the Providers and Hardware tabs", () => {
    renderPage();

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Providers", "Hardware"]);
  });

  it("renders configured providers alongside ProviderProbeList in Providers tab", async () => {
    renderPage();

    expect(await screen.findByText("$ANTHROPIC_API_KEY")).toBeInTheDocument();
    expect(screen.getByText("claude-sonnet-4-6")).toBeInTheDocument();
    expect(screen.getByText(/configured via environment:/)).toBeInTheDocument();

    expect(await screen.findByTestId("probe-mode")).toHaveTextContent("LLM mode");
    expect(screen.getByText("PROVIDER BACKENDS · PROBE")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /anthropic.*ready/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /openai.*no keys/ })).toBeInTheDocument();
  });

  it("navigates to /playground?model=<id> when clicking a model's chat action in ProviderProbeList", async () => {
    renderPage();

    const anthropicRow = await screen.findByRole("button", {
      name: /anthropic.*ready/,
    });
    fireEvent.click(anthropicRow);

    fireEvent.click(
      screen.getByRole("button", {
        name: "Chat with anthropic:claude-sonnet-4-6 in playground",
      }),
    );

    expect(await screen.findByTestId("nav-destination")).toHaveTextContent(
      "playground:/playground?model=anthropic%3Aclaude-sonnet-4-6",
    );
  });

  it("shows playground-verified badges on catalog rows in Providers tab", async () => {
    recordVerification("anthropic:claude-haiku-4-5", "ok");
    recordVerification("anthropic:claude-sonnet-4-6", "error", "quota hit");
    renderPage();

    const anthropicRow = await screen.findByRole("button", {
      name: /anthropic.*ready/,
    });
    fireEvent.click(anthropicRow);

    expect(screen.getByText("✓ ok")).toBeInTheDocument();
    expect(screen.getByText("✗ failed")).toBeInTheDocument();
  });

  it("masks an api_key_env value that looks like a raw key and warns", async () => {
    const rawKey =
      "sk-ant-api03-0123456789abcdefghijklmnopqrstuvwxyz0123456789"; // pragma: allowlist secret
    mockGetProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [makeProvider({ api_key_env: rawKey })],
      }),
    );

    renderPage();

    expect(await screen.findByText("sk-a…")).toBeInTheDocument();
    expect(screen.queryByText(rawKey)).not.toBeInTheDocument();
    expect(
      screen.getByText(/looks like a raw key — use an env var name/),
    ).toBeInTheDocument();
  });

  it("prefills the add-provider form for ollama and appends the new entry on save", async () => {
    renderPage();
    await screen.findByRole("switch", {
      name: "Toggle provider anthropic-main",
    });

    fireEvent.click(screen.getByRole("button", { name: "Add Ollama provider" }));

    expect(screen.getByLabelText(/id \(slug\)/i)).toHaveValue("ollama");
    expect(screen.getByLabelText(/base url/i)).toHaveValue(
      "http://localhost:11434",
    );

    fireEvent.change(screen.getByLabelText(/default model/i), {
      target: { value: "qwen3:8b" },
    });
    fireEvent.click(screen.getByRole("button", { name: "save provider" }));

    await waitFor(() => expect(mockPutProviderSettings).toHaveBeenCalledTimes(1));
    expect(mockPutProviderSettings).toHaveBeenCalledWith([
      makeProvider(),
      {
        id: "ollama",
        type: "ollama",
        label: "Ollama",
        base_url: "http://localhost:11434",
        api_key_env: null,
        default_model: "qwen3:8b",
        enabled: true,
        options: {},
      },
    ]);
  });

  it("probes a provider and shows the result", async () => {
    mockProbeProvider.mockResolvedValue({
      provider_id: "anthropic-main",
      status: "available",
      latency_ms: 42,
      discovered_model_count: 3,
      detail: "ok",
    });
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Probe provider anthropic-main" }),
    );

    await waitFor(() =>
      expect(mockProbeProvider.mock.calls[0]?.[0]).toBe("anthropic-main"),
    );
    expect(await screen.findByText(/42 ms · 3 models/)).toBeInTheDocument();
  });

  it("rescan refreshes probe, recommendations, and provider settings while showing busy state", async () => {
    renderPage();

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan providers",
    });
    await waitFor(() => {
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
      expect(mockGetProviderSettings).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });
    mockProbeModels.mockClear();
    mockGetModelRecommendations.mockClear();
    mockGetProviderSettings.mockClear();

    let resolveProviders!: (value: ProviderSettingsResponse) => void;
    mockGetProviderSettings.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveProviders = resolve;
        }),
    );

    fireEvent.click(rescanButton);

    await waitFor(() => {
      expect(rescanButton).toBeDisabled();
      expect(rescanButton).toHaveAttribute("aria-busy", "true");
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
      expect(mockGetModelRecommendations).toHaveBeenCalledTimes(1);
      expect(mockGetProviderSettings).toHaveBeenCalledTimes(1);
    });

    resolveProviders(makeProviderResponse());

    await waitFor(() => {
      expect(rescanButton).not.toBeDisabled();
      expect(rescanButton).toHaveAttribute("aria-busy", "false");
    });
  });

  it("rescan on the Hardware tab also refreshes hardware overrides", async () => {
    renderPage("/settings?tab=hardware");

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan providers",
    });
    await waitFor(() => {
      expect(mockGetHardwareOverride).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });
    mockGetHardwareOverride.mockClear();

    fireEvent.click(rescanButton);

    await waitFor(() => {
      expect(mockGetHardwareOverride).toHaveBeenCalledTimes(1);
    });
  });

  it("invalidates all dependent model-context caches when toggling or saving a provider", async () => {
    const { queryClient } = renderPage();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const toggle = await screen.findByRole("switch", {
      name: "Toggle provider anthropic-main",
    });
    await waitFor(() => expect(mockProbeModels).toHaveBeenCalledTimes(1));
    mockProbeModels.mockClear();
    invalidateSpy.mockClear();

    fireEvent.click(toggle);

    await waitFor(() => expect(mockPutProviderSettings).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(mockProbeModels).toHaveBeenCalledTimes(1));

    for (const queryKey of [
      ["model-probe"],
      ["tier-settings"],
      ["model-packs"],
      ["provider-settings"],
      ["hardware-override"],
      ["model-recommendations"],
    ]) {
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey });
    }
  });

  it("scopes probing state to the active provider card only", async () => {
    let resolveProbe!: (value: {
      provider_id: string;
      status: string;
      latency_ms: number;
      discovered_model_count: number;
      detail: string;
    }) => void;
    mockProbeProvider.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveProbe = resolve;
        }),
    );
    mockGetProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [
          makeProvider({ id: "anthropic-main", label: "Anthropic" }),
          makeProvider({
            id: "ollama-local",
            type: "ollama",
            label: "Ollama Local",
            base_url: "http://localhost:11434",
            api_key_env: null,
            default_model: "qwen3:8b",
          }),
        ],
      }),
    );

    renderPage();
    const anthropicProbe = await screen.findByRole("button", {
      name: "Probe provider anthropic-main",
    });
    const ollamaProbe = screen.getByRole("button", {
      name: "Probe provider ollama-local",
    });

    fireEvent.click(anthropicProbe);

    await waitFor(() => {
      expect(anthropicProbe).toHaveTextContent("Probing...");
      expect(anthropicProbe).toHaveAttribute("aria-busy", "true");
      expect(anthropicProbe).toBeDisabled();
    });
    expect(ollamaProbe).toHaveTextContent("probe");
    expect(ollamaProbe).not.toHaveAttribute("aria-busy", "true");
    expect(ollamaProbe).not.toBeDisabled();

    resolveProbe({
      provider_id: "anthropic-main",
      status: "available",
      latency_ms: 19,
      discovered_model_count: 2,
      detail: "ok",
    });

    await waitFor(() => {
      expect(anthropicProbe).toHaveTextContent("probe");
      expect(anthropicProbe).not.toHaveAttribute("aria-busy", "true");
      expect(anthropicProbe).not.toBeDisabled();
    });
  });

  it("shows an inline card alert, error toast, and Retry action when a probe rejects", async () => {
    mockProbeProvider
      .mockRejectedValueOnce(new Error('API 502: {"detail":"upstream timeout"}'))
      .mockResolvedValueOnce({
        provider_id: "anthropic-main",
        status: "available",
        latency_ms: 31,
        discovered_model_count: 4,
        detail: "recovered",
      });
    mockGetProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [
          makeProvider({ id: "anthropic-main", label: "Anthropic" }),
          makeProvider({
            id: "ollama-local",
            type: "ollama",
            label: "Ollama Local",
            base_url: "http://localhost:11434",
            api_key_env: null,
            default_model: "qwen3:8b",
          }),
        ],
      }),
    );

    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Probe provider anthropic-main" }),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Probe failed:/);
    expect(alert).toHaveTextContent(/upstream timeout/);
    expect(toastSpy.error).toHaveBeenCalledTimes(1);

    // Only the failed card contains the alert.
    const ollamaCard = screen
      .getByRole("button", { name: "Probe provider ollama-local" })
      .closest(".rounded-lg") as HTMLElement;
    expect(within(ollamaCard).queryByRole("alert")).not.toBeInTheDocument();

    // Retrying clears the alert and shows the probe result.
    fireEvent.click(
      within(alert).getByRole("button", { name: "Retry probe for anthropic-main" }),
    );
    expect(await screen.findByText(/31 ms · 4 models/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("renders the canonical hardware Scoreline and HardwareOverrideForm in Hardware tab", async () => {
    renderPage("/settings?tab=hardware");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Hardware" }),
    ).toBeInTheDocument();

    expect(await screen.findByText("Usable memory")).toBeInTheDocument();
    expect(screen.getByText("Estimated CPU score")).toBeInTheDocument();
    expect(screen.getByText("32 GB")).toBeInTheDocument();
    expect(screen.getByText("16 threads")).toBeInTheDocument();
    expect(screen.getByText("GPU Test GPU · 12GB")).toBeInTheDocument();
    expect(screen.queryByText("Usable memory budget")).not.toBeInTheDocument();
    expect(screen.queryByText("Est. Cinebench R23 multi")).not.toBeInTheDocument();

    expect(
      screen.getByRole("region", { name: "detected hardware" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("hardware-profile-source")).toHaveTextContent(
      /Detected hardware/,
    );

    expect(await screen.findByTestId("hardware-override-form")).toBeInTheDocument();
  });

  it("saves the hardware override in place on /settings?tab=hardware, marks override active, and offers a toast link to /models?tab=tiers", async () => {
    const overriddenProfile = {
      ...makeRecommendations().profile,
      ram_gb: 64,
    };
    mockPutHardwareOverride.mockResolvedValue({
      profile: overriddenProfile,
      override: { ram_gb: 64 },
    });
    mockGetHardwareOverride
      .mockResolvedValueOnce({ override: null })
      .mockResolvedValue({ override: { ram_gb: 64 } });
    mockGetModelRecommendations
      .mockResolvedValueOnce(makeRecommendations())
      .mockResolvedValue(makeRecommendations({ profile: overriddenProfile }));

    renderPage("/settings?tab=hardware");

    fireEvent.change(await screen.findByTestId("spec-ram-gb"), {
      target: { value: "64" },
    });
    fireEvent.click(screen.getByTestId("save-specs"));

    await waitFor(() => expect(mockPutHardwareOverride).toHaveBeenCalledTimes(1));
    expect(mockPutHardwareOverride).toHaveBeenCalledWith({
      ram_gb: 64,
    });

    // Stays on /settings?tab=hardware instead of redirecting to /models.
    expect(screen.queryByTestId("nav-destination")).not.toBeInTheDocument();
    expect(screen.getByTestId("hardware-override-form")).toBeInTheDocument();
    expect(screen.getByTestId("spec-ram-gb")).toHaveValue(64);

    // Hardware summary updates to reflect active override.
    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "hardware override active" }),
      ).toBeInTheDocument();
      expect(screen.getByTestId("hardware-profile-source")).toHaveTextContent(
        /Override active/,
      );
      expect(screen.getByText("64 GB")).toBeInTheDocument();
    });

    // Toast includes an action link to Model Router tiers.
    expect(toastSpy.success).toHaveBeenCalledWith(
      "Hardware override saved.",
      expect.objectContaining({
        action: expect.objectContaining({
          label: "View tiers in Model Router",
          onClick: expect.any(Function),
        }),
      }),
    );

    const toastOptions = toastSpy.success.mock.calls[0]?.[1] as {
      action: { onClick: () => void };
    };
    act(() => {
      toastOptions.action.onClick();
    });
    expect(await screen.findByTestId("nav-destination")).toHaveTextContent(
      "models:/models?tab=tiers",
    );
  });

  it("clears the hardware override in place and returns the summary to detected hardware", async () => {
    mockGetHardwareOverride
      .mockResolvedValueOnce({ override: { ram_gb: 64 } })
      .mockResolvedValue({ override: null });

    renderPage("/settings?tab=hardware");

    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "hardware override active" }),
      ).toBeInTheDocument();
      expect(screen.getByTestId("hardware-profile-source")).toHaveTextContent(
        /Override active/,
      );
    });
    expect(screen.getByTestId("spec-ram-gb")).toHaveValue(64);

    fireEvent.click(screen.getByTestId("clear-specs"));
    expect(screen.getByTestId("clear-specs-confirm")).toBeInTheDocument();
    expect(mockDeleteHardwareOverride).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("confirm-clear-specs"));

    await waitFor(() => expect(mockDeleteHardwareOverride).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("nav-destination")).not.toBeInTheDocument();
    expect(screen.getByTestId("spec-ram-gb")).toHaveValue(null);

    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "detected hardware" }),
      ).toBeInTheDocument();
      expect(screen.getByTestId("hardware-profile-source")).toHaveTextContent(
        /Detected hardware/,
      );
    });
  });

  it("resets local form edits in place on Cancel without leaving /settings?tab=hardware", async () => {
    mockGetHardwareOverride.mockResolvedValue({ override: { ram_gb: 48 } });

    renderPage("/settings?tab=hardware");

    const ramInput = await screen.findByTestId("spec-ram-gb");
    expect(ramInput).toHaveValue(48);

    fireEvent.change(ramInput, { target: { value: "128" } });
    expect(ramInput).toHaveValue(128);

    fireEvent.click(
      screen.getByRole("button", { name: "Cancel editing hardware specs" }),
    );

    expect(screen.queryByTestId("nav-destination")).not.toBeInTheDocument();
    expect(ramInput).toHaveValue(48);
  });

  it("supports keyboard navigation between Providers and Hardware tabs", async () => {
    renderPage();

    const providersTab = screen.getByRole("tab", { name: "Providers" });
    const hardwareTab = screen.getByRole("tab", { name: "Hardware" });

    act(() => {
      providersTab.focus();
    });
    fireEvent.keyDown(providersTab, { key: "ArrowRight" });

    await waitFor(() => {
      expect(hardwareTab).toHaveFocus();
      expect(hardwareTab).toHaveAttribute("aria-selected", "true");
    });
  });

  it("keeps unreachable-API probe and provider load failures to quiet notes", async () => {
    mockGetProviderSettings.mockRejectedValue(new TypeError("Failed to fetch"));
    mockProbeModels.mockRejectedValue(new TypeError("Failed to fetch"));
    renderPage();

    expect(
      await screen.findByText(
        /Couldn't load provider settings\. The API server is unreachable\./,
      ),
    ).toBeInTheDocument();
    expect(await screen.findByTestId("probe-error-note")).toHaveTextContent(
      "probe unavailable — Can't reach the API server.",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("edits a provider inline inside its card, focuses label, keeps ADD PROVIDER presets unselected, and emits a success toast", async () => {
    const updatedProvider = makeProvider({
      label: "Anthropic Primary",
      default_model: "claude-opus-4-6",
    });
    mockPutProviderSettings.mockResolvedValue(
      makeProviderResponse({ providers: [updatedProvider] }),
    );
    renderPage();

    const editButton = await screen.findByRole("button", {
      name: "Edit provider anthropic-main",
    });
    const card = editButton.closest(".rounded-lg") as HTMLElement;

    fireEvent.click(editButton);

    // Inline form renders inside the card and focuses the label input.
    const labelInput = within(card).getByLabelText(/^label$/i);
    expect(labelInput).toHaveFocus();
    expect(within(card).getByText("Edit Anthropic")).toBeInTheDocument();
    expect(within(card).queryByText("$ANTHROPIC_API_KEY")).not.toBeInTheDocument();

    // All ADD PROVIDER preset buttons remain unpressed.
    for (const preset of [
      "Add OpenAI provider",
      "Add Anthropic provider",
      "Add GitHub Models provider",
      "Add Ollama provider",
      "Add Foundry Local provider",
      "Add Custom endpoint provider",
    ]) {
      expect(screen.getByRole("button", { name: preset })).toHaveAttribute(
        "aria-pressed",
        "false",
      );
    }

    fireEvent.change(labelInput, { target: { value: "Anthropic Primary" } });
    fireEvent.change(within(card).getByLabelText(/default model/i), {
      target: { value: "claude-opus-4-6" },
    });
    fireEvent.click(within(card).getByRole("button", { name: "save changes" }));

    await waitFor(() => expect(mockPutProviderSettings).toHaveBeenCalledTimes(1));
    expect(mockPutProviderSettings).toHaveBeenCalledWith([updatedProvider]);
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith(
        "Saved provider Anthropic Primary.",
      );
    });
    expect(screen.queryByRole("button", { name: "save changes" })).not.toBeInTheDocument();
  });

  it("switches cleanly between inline edit and add-provider forms", async () => {
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Edit provider anthropic-main" }),
    );
    expect(screen.getByRole("button", { name: "save changes" })).toBeInTheDocument();

    // Clicking an ADD PROVIDER preset closes the inline edit form.
    const ollamaPreset = screen.getByRole("button", { name: "Add Ollama provider" });
    fireEvent.click(ollamaPreset);
    expect(ollamaPreset).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("button", { name: "save changes" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "save provider" })).toBeInTheDocument();

    // Clicking edit on a card closes the add form and resets preset aria-pressed.
    fireEvent.click(
      screen.getByRole("button", { name: "Edit provider anthropic-main" }),
    );
    expect(ollamaPreset).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("button", { name: "save provider" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "save changes" })).toBeInTheDocument();
  });

  it("restores focus to the matching Edit provider button when cancelling or saving an inline edit", async () => {
    const ollamaProvider = makeProvider({
      id: "ollama-local",
      type: "ollama",
      label: "Ollama Local",
      base_url: "http://localhost:11434",
      api_key_env: null,
      default_model: "qwen3:8b",
    });
    const updatedAnthropic = makeProvider({ label: "Anthropic Primary" });
    mockGetProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [makeProvider(), ollamaProvider],
      }),
    );
    mockPutProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [updatedAnthropic, ollamaProvider],
      }),
    );

    renderPage();

    // Cancel returns focus to the matching provider's Edit button.
    const ollamaEditButton = await screen.findByRole("button", {
      name: "Edit provider ollama-local",
    });
    fireEvent.click(ollamaEditButton);
    expect(screen.getByLabelText(/^label$/i)).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "cancel" }));
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Edit provider ollama-local" }),
      ).toHaveFocus();
    });

    // Save returns focus to the edited provider's Edit button.
    fireEvent.click(
      screen.getByRole("button", { name: "Edit provider anthropic-main" }),
    );
    const labelInput = screen.getByLabelText(/^label$/i);
    expect(labelInput).toHaveFocus();
    fireEvent.change(labelInput, { target: { value: "Anthropic Primary" } });
    fireEvent.click(screen.getByRole("button", { name: "save changes" }));

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Edit provider anthropic-main" }),
      ).toHaveFocus();
    });
  });

  it("does not steal focus back to Edit provider when switching directly to the add-provider form", async () => {
    renderPage();

    fireEvent.click(
      await screen.findByRole("button", { name: "Edit provider anthropic-main" }),
    );
    expect(screen.getByLabelText(/^label$/i)).toHaveFocus();

    const ollamaPreset = screen.getByRole("button", { name: "Add Ollama provider" });
    ollamaPreset.focus();
    fireEvent.click(ollamaPreset);

    expect(screen.getByRole("button", { name: "save provider" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Edit provider anthropic-main" }),
    ).not.toHaveFocus();
  });

  it("emits success toasts on toggle and delete", async () => {
    mockPutProviderSettings
      .mockResolvedValueOnce(
        makeProviderResponse({ providers: [makeProvider({ enabled: false })] }),
      )
      .mockResolvedValueOnce(makeProviderResponse({ providers: [] }));
    renderPage();

    fireEvent.click(
      await screen.findByRole("switch", { name: "Toggle provider anthropic-main" }),
    );
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Disabled provider Anthropic.");
    });

    fireEvent.click(
      screen.getByRole("button", { name: "Delete provider anthropic-main" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove provider" }));
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Removed provider Anthropic.");
    });
  });

  it("renders InlineError inside the active card on edit failure and retries the exact payload", async () => {
    const updatedProvider = makeProvider({ default_model: "claude-opus-4-6" });
    mockPutProviderSettings
      .mockRejectedValueOnce(new Error('API 500: {"detail":"disk full"}'))
      .mockResolvedValueOnce(makeProviderResponse({ providers: [updatedProvider] }));
    renderPage();

    const editButton = await screen.findByRole("button", {
      name: "Edit provider anthropic-main",
    });
    const card = editButton.closest(".rounded-lg") as HTMLElement;
    fireEvent.click(editButton);

    fireEvent.change(within(card).getByLabelText(/default model/i), {
      target: { value: "claude-opus-4-6" },
    });
    fireEvent.click(within(card).getByRole("button", { name: "save changes" }));

    const alert = await within(card).findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't save provider Anthropic\./);
    expect(alert).toHaveTextContent(/disk full/);
    expect(toastSpy.error).toHaveBeenCalledTimes(1);

    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(mockPutProviderSettings).toHaveBeenCalledTimes(2));
    expect(mockPutProviderSettings).toHaveBeenNthCalledWith(1, [updatedProvider]);
    expect(mockPutProviderSettings).toHaveBeenNthCalledWith(2, [updatedProvider]);
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Saved provider Anthropic.");
    });
  });

  it("renders InlineError above the provider grid on toggle failure and retries", async () => {
    mockPutProviderSettings
      .mockRejectedValueOnce(new Error('API 500: {"detail":"write timeout"}'))
      .mockResolvedValueOnce(
        makeProviderResponse({ providers: [makeProvider({ enabled: false })] }),
      );
    renderPage();

    fireEvent.click(
      await screen.findByRole("switch", { name: "Toggle provider anthropic-main" }),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't disable provider Anthropic\./);
    expect(alert).toHaveTextContent(/write timeout/);
    expect(toastSpy.error).toHaveBeenCalledTimes(1);

    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(mockPutProviderSettings).toHaveBeenCalledTimes(2));
    expect(mockPutProviderSettings).toHaveBeenNthCalledWith(2, [
      makeProvider({ enabled: false }),
    ]);
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Disabled provider Anthropic.");
    });
  });

  it("renders InlineError with Retry for non-unreachable probe failures and invalidates model context", async () => {
    mockProbeModels
      .mockRejectedValueOnce(new Error('API 503: {"detail":"Request timed out"}'))
      .mockResolvedValueOnce(makeProbe());
    const { queryClient } = renderPage();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't probe provider models\./);
    expect(alert).toHaveTextContent(/Request timed out/);

    invalidateSpy.mockClear();
    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      for (const queryKey of [
        ["model-probe"],
        ["tier-settings"],
        ["model-packs"],
        ["provider-settings"],
        ["hardware-override"],
        ["model-recommendations"],
      ]) {
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey });
      }
    });
    expect(await screen.findByTestId("probe-mode")).toHaveTextContent("LLM mode");
  });

  it("prompts before switching tabs when Hardware override has unsaved edits and preserves edits on Keep editing", async () => {
    renderPageWithDataRouter("/settings?tab=hardware");

    const ramInput = await screen.findByTestId("spec-ram-gb");
    fireEvent.change(ramInput, { target: { value: "128" } });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    const providersTab = screen.getByRole("tab", { name: "Providers" });
    fireEvent.mouseDown(providersTab, { button: 0 });
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(
      /You have unsaved changes in Hardware override\. Switching to Providers will discard them\./,
    );

    // Keep editing preserves edits and keeps Hardware tab active.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByTestId("spec-ram-gb")).toHaveValue(128);
    expect(screen.getByRole("tab", { name: "Hardware" })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    // Discard and leave switches to Providers without double-prompting.
    fireEvent.mouseDown(providersTab, { button: 0 });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(await screen.findByText("$ANTHROPIC_API_KEY")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(providersTab).toHaveAttribute("aria-selected", "true");
  });

  it("guards switching between provider forms when an active provider draft is dirty", async () => {
    mockGetProviderSettings.mockResolvedValue(
      makeProviderResponse({
        providers: [
          makeProvider({ id: "anthropic-main", label: "Anthropic" }),
          makeProvider({
            id: "ollama-local",
            type: "ollama",
            label: "Ollama Local",
            base_url: "http://localhost:11434",
            api_key_env: null,
            default_model: "qwen3:8b",
          }),
        ],
      }),
    );

    renderPage();

    fireEvent.click(
      await screen.findByRole("button", { name: "Edit provider anthropic-main" }),
    );
    const labelInput = screen.getByLabelText(/^label$/i);
    fireEvent.change(labelInput, { target: { value: "Anthropic Edited" } });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Clicking Edit on another provider prompts before discarding edits.
    fireEvent.click(
      screen.getByRole("button", { name: "Edit provider ollama-local" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(/Anthropic/);

    // Keep editing preserves the active draft.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText(/^label$/i)).toHaveValue("Anthropic Edited");

    // Clicking an Add provider preset also prompts; confirming switches to the add form.
    fireEvent.click(screen.getByRole("button", { name: "Add OpenAI provider" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    expect(screen.getByRole("button", { name: "save provider" })).toBeInTheDocument();
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  });

  it("blocks SPA navigation and browser Back when SettingsPage has unsaved edits", async () => {
    const { router } = renderPageWithDataRouter([
      "/models",
      "/settings?tab=hardware",
    ]);

    const ramInput = await screen.findByTestId("spec-ram-gb");
    fireEvent.change(ramInput, { target: { value: "96" } });

    // SPA navigation to /playground is blocked.
    await act(async () => {
      await router.navigate("/playground");
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("spec-ram-gb")).toHaveValue(96);
    expect(router.state.location.pathname).toBe("/settings");

    // Browser Back is also blocked; confirming navigates to /models.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(await screen.findByTestId("nav-destination")).toHaveTextContent(
      "models:/models",
    );
  });

  it("links #add-provider-id to FieldError via aria-invalid and aria-describedby on invalid and duplicate slugs", async () => {
    renderPage();
    await screen.findByRole("switch", {
      name: "Toggle provider anthropic-main",
    });

    fireEvent.click(screen.getByRole("button", { name: "Add OpenAI provider" }));

    const idInput = screen.getByLabelText(/id \(slug\)/i);
    expect(idInput).not.toHaveAttribute("aria-invalid");
    expect(idInput).not.toHaveAttribute("aria-describedby");

    // Invalid slug (uppercase / spaces)
    fireEvent.change(idInput, { target: { value: "Bad Slug!" } });
    fireEvent.click(screen.getByRole("button", { name: "save provider" }));

    expect(idInput).toHaveAttribute("aria-invalid", "true");
    const invalidErrorId = idInput.getAttribute("aria-describedby");
    expect(invalidErrorId).toBeTruthy();
    const invalidAlert = document.getElementById(invalidErrorId!);
    expect(invalidAlert).toHaveAttribute("role", "alert");
    expect(invalidAlert).toHaveTextContent(/lowercase slug/i);

    // Duplicate slug matching existing "anthropic-main"
    fireEvent.change(idInput, { target: { value: "anthropic-main" } });
    fireEvent.click(screen.getByRole("button", { name: "save provider" }));

    expect(idInput).toHaveAttribute("aria-invalid", "true");
    const dupErrorId = idInput.getAttribute("aria-describedby");
    expect(dupErrorId).toBeTruthy();
    const dupAlert = document.getElementById(dupErrorId!);
    expect(dupAlert).toHaveAttribute("role", "alert");
    expect(dupAlert).toHaveTextContent(/already exists/i);
  });

  it("links API key env var input to both helper text and raw-key warning in Add and Edit modes", async () => {
    renderPage();
    await screen.findByRole("button", {
      name: "Edit provider anthropic-main",
    });

    // Add mode
    fireEvent.click(screen.getByRole("button", { name: "Add OpenAI provider" }));
    const addKeyInput = screen.getByLabelText(/api key env var/i);
    expect(addKeyInput).not.toHaveAttribute("aria-invalid");
    const addHintId = addKeyInput.getAttribute("aria-describedby");
    expect(addHintId).toBeTruthy();
    expect(document.getElementById(addHintId!)).toHaveTextContent(
      /name of the environment variable/i,
    );

    fireEvent.change(addKeyInput, {
      target: { value: "sk-live-raw-secret-token" }, // pragma: allowlist secret
    });
    expect(addKeyInput).toHaveAttribute("aria-invalid", "true");
    const addTokens = (addKeyInput.getAttribute("aria-describedby") ?? "")
      .trim()
      .split(/\s+/);
    expect(addTokens).toHaveLength(2);
    expect(addTokens[0]).toBe(addHintId);
    const addWarningAlert = document.getElementById(addTokens[1]!);
    expect(addWarningAlert).toHaveAttribute("role", "alert");
    expect(addWarningAlert).toHaveTextContent(/looks like a raw key/i);

    // Reverting to a valid env var name clears aria-invalid and preserves the helper token
    fireEvent.change(addKeyInput, { target: { value: "OPENAI_API_KEY" } });
    expect(addKeyInput).not.toHaveAttribute("aria-invalid");
    expect(addKeyInput).toHaveAttribute("aria-describedby", addHintId!);
    expect(document.getElementById(addTokens[1]!)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^cancel$/i }));

    // Edit mode
    fireEvent.click(
      screen.getByRole("button", { name: "Edit provider anthropic-main" }),
    );
    const editKeyInput = screen.getByLabelText(/api key env var/i);
    expect(editKeyInput).not.toHaveAttribute("aria-invalid");
    const editHintId = editKeyInput.getAttribute("aria-describedby");
    expect(editHintId).toBeTruthy();
    expect(document.getElementById(editHintId!)).toHaveTextContent(
      /name of the environment variable/i,
    );

    fireEvent.change(editKeyInput, {
      target: { value: "sk-ant-raw-secret-token" }, // pragma: allowlist secret
    });
    expect(editKeyInput).toHaveAttribute("aria-invalid", "true");
    const editTokens = (editKeyInput.getAttribute("aria-describedby") ?? "")
      .trim()
      .split(/\s+/);
    expect(editTokens).toHaveLength(2);
    expect(editTokens[0]).toBe(editHintId);
    const editWarningAlert = document.getElementById(editTokens[1]!);
    expect(editWarningAlert).toHaveAttribute("role", "alert");
    expect(editWarningAlert).toHaveTextContent(/looks like a raw key/i);
  });
});
