import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import ModelPacksPanel, {
  type ModelPacksPanelProps,
} from "../components/models/ModelPacksPanel";
import type {
  ModelPack,
  ModelPackListResponse,
  ModelProbeResponse,
  TierModelInfo,
  TierSettingsResponse,
} from "../api/types";

const api = vi.hoisted(() => ({
  listModelPacks: vi.fn(),
  createModelPack: vi.fn(),
  versionModelPack: vi.fn(),
  validateModelPack: vi.fn(),
  activateModelPack: vi.fn(),
  deactivateModelPack: vi.fn(),
  bindModelPack: vi.fn(),
  clearModelPackBinding: vi.fn(),
  duplicateModelPack: vi.fn(),
  exportModelPack: vi.fn(),
  getModelPackDependencies: vi.fn(),
  archiveModelPack: vi.fn(),
  importModelPack: vi.fn(),
  // The pack builder reads tier settings and probes models via useModelProbeQuery.
  getTierSettings: vi.fn(),
  probeModels: vi.fn(),
  // Pack actions are gated on the shared backend-health cache.
  healthCheck: vi.fn(),
  // PackBindings populates workflow options via useWorkflows().
  listWorkflows: vi.fn(),
}));

vi.mock("../api/client", () => api);

const toastSpy = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: toastSpy }));

const PACK: ModelPack = {
  id: "review-stable",
  name: "Review stable",
  description: "Pinned review route",
  version: 2,
  created_at: "2026-07-14T00:00:00Z",
  updated_at: "2026-07-14T00:00:00Z",
  archived: false,
  tier_chains: { "1": ["anthropic:haiku"], "2": ["openai:gpt-4o"] },
  allowed_providers: ["anthropic", "openai"],
  capability_requirements: { "2": ["vision"] },
  model_capabilities: {},
  judge_model: "openai:gpt-4o",
  source: "explicit",
};

const RESPONSE: ModelPackListResponse = {
  packs: [PACK],
  active: { id: PACK.id, version: PACK.version },
  workflow_bindings: { review: { id: PACK.id, version: PACK.version } },
};

function tierModel(id: string, capabilities: string[] = []): TierModelInfo {
  return {
    id,
    provider: id.split(":")[0] ?? id,
    capabilities,
    capability_overridden: false,
  };
}

const TIER_SETTINGS: TierSettingsResponse = {
  tiers: [0, 1, 2, 3, 4, 5].map((tier) => ({
    tier,
    default_chain: [],
    override: [],
    effective: [],
  })),
  models: [
    tierModel("anthropic:haiku", ["tools"]),
    tierModel("openai:gpt-4o", ["vision", "tools"]),
    tierModel("ollama:llama3"),
  ],
  known_capabilities: ["tools", "vision", "thinking"],
};

const EMPTY_PROBE: ModelProbeResponse = {
  available_providers: [],
  unavailable_providers: [],
  tier_defaults: {},
  no_llm_mode: false,
  models: [],
};

const OTHER_PACK: ModelPack = {
  ...PACK,
  id: "fast-local",
  name: "Fast local",
  description: "Local only",
  version: 1,
  tier_chains: { "1": ["ollama:llama3"] },
  allowed_providers: ["ollama"],
  capability_requirements: {},
  judge_model: null,
};

function renderPanel(props: ModelPacksPanelProps = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <ModelPacksPanel {...props} />
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

const chainList = (tier: string) =>
  screen.getByRole("list", { name: `Tier ${tier} models, tried in order` });

/** Radix menus open on Enter at the trigger; jsdom has no real pointer events. */
async function addToTier(model: string, tier: string) {
  const trigger = await screen.findByRole("button", { name: `Add to tier for ${model}` });
  fireEvent.keyDown(trigger, { key: "Enter" });
  const menu = within(await screen.findByRole("menu"));
  fireEvent.click(menu.getByRole("menuitem", { name: `Tier ${tier}` }));
}

beforeAll(() => {
  class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  Element.prototype.scrollIntoView = vi.fn();
});

describe("ModelPacksPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getTierSettings.mockResolvedValue(TIER_SETTINGS);
    api.probeModels.mockResolvedValue(EMPTY_PROBE);
    api.healthCheck.mockResolvedValue({ status: "ok", version: "test" });
    api.listWorkflows.mockResolvedValue({ workflows: ["review", "code-review"] });
    api.listModelPacks.mockResolvedValue(RESPONSE);
    api.validateModelPack.mockResolvedValue({
      ref: { id: PACK.id, version: PACK.version },
      valid: true,
      issues: [],
      candidate_chains: PACK.tier_chains,
    });
    api.createModelPack.mockResolvedValue({ ...PACK, version: 1 });
    api.versionModelPack.mockResolvedValue({ ...PACK, version: 3 });
    api.clearModelPackBinding.mockResolvedValue({
      ...RESPONSE,
      workflow_bindings: {},
    });
    api.getModelPackDependencies.mockResolvedValue({
      ref: { id: PACK.id, version: PACK.version },
      globally_active: false,
      workflows: [],
      recent_run_ids: [],
    });
    api.archiveModelPack.mockResolvedValue({ ...PACK, archived: true });
  });

  it("shows the active exact version and validates it", async () => {
    renderPanel();

    expect(await screen.findByText("Review stable")).toBeInTheDocument();
    expect(screen.getByText("review-stable@2 · explicit")).toBeInTheDocument();
    expect(screen.getByLabelText("Active")).toBeInTheDocument();

    fireEvent.click(await screen.findByTestId("validate-pack"));

    await waitFor(() =>
      expect(api.validateModelPack).toHaveBeenCalledWith({
        id: "review-stable",
        version: 2,
      }),
    );
    expect(await screen.findByText("Validation passed")).toBeInTheDocument();
  });

  it("creates a pack from the effective route", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.click(screen.getByRole("button", { name: /new pack/i }));
    fireEvent.change(screen.getByLabelText("Stable ID"), {
      target: { value: "fast-local" },
    });
    fireEvent.change(screen.getAllByLabelText("Name")[0]!, {
      target: { value: "Fast local" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create version 1" }));

    await waitFor(() => expect(api.createModelPack).toHaveBeenCalledTimes(1));
    expect(api.createModelPack.mock.calls[0]?.[0]).toEqual({
        id: "fast-local",
        name: "Fast local",
        description: "",
        source: "effective",
    });
  });

  it("surfaces a create failure instead of failing silently", async () => {
    api.createModelPack.mockRejectedValue(
      new Error("API 409: model pack 'review-stable' already exists"),
    );
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.click(screen.getByRole("button", { name: /new pack/i }));
    fireEvent.change(screen.getByLabelText("Stable ID"), {
      target: { value: "review-stable" },
    });
    fireEvent.change(screen.getAllByLabelText("Name")[0]!, {
      target: { value: "Review stable" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create version 1" }));

    // Human-readable copy: the server's detail plus a remedy, not "API 409:".
    await waitFor(() =>
      expect(toastSpy.error).toHaveBeenCalledWith(
        "model pack 'review-stable' already exists.",
        { description: "Fix the input and try again." },
      ),
    );
    // The form stays open so the user can correct the input and retry.
    expect(
      screen.getByRole("button", { name: "Create version 1" }),
    ).toBeInTheDocument();
  });

  it("deactivates the globally active pack", async () => {
    api.deactivateModelPack.mockResolvedValue({ ...RESPONSE, active: null });
    renderPanel();
    await screen.findByText("Review stable");

    const deactivate = screen.getByRole("button", { name: "Deactivate" });
    expect(deactivate).toBeEnabled();
    fireEvent.click(deactivate);

    await waitFor(() => expect(api.deactivateModelPack).toHaveBeenCalledTimes(1));
    expect(toastSpy.success).toHaveBeenCalledWith("Global activation cleared");
  });

  it("disables deactivate when no pack is globally active", async () => {
    api.listModelPacks.mockResolvedValue({ ...RESPONSE, active: null });
    renderPanel();
    await screen.findByText("Review stable");

    expect(screen.getByRole("button", { name: "Deactivate" })).toBeDisabled();
  });

  it("saves edits as a new immutable version", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Revised policy" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));

    await waitFor(() => expect(api.versionModelPack).toHaveBeenCalledTimes(1));
    expect(api.versionModelPack.mock.calls[0]?.[0]).toBe("review-stable");
    expect(api.versionModelPack.mock.calls[0]?.[1]).toMatchObject({
      description: "Revised policy",
      judge_model: "openai:gpt-4o",
    });
  });

  it("removes a workflow binding and confirms archive before mutation", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.click(screen.getByRole("button", { name: "Remove review binding" }));
    await waitFor(() => expect(api.clearModelPackBinding).toHaveBeenCalled());
    expect(api.clearModelPackBinding.mock.calls[0]?.[0]).toBe("review");

    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    expect(api.archiveModelPack).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm archive" }));

    await waitFor(() => expect(api.archiveModelPack).toHaveBeenCalledWith({
      id: "review-stable",
      version: 2,
    }));
  });

  it("keeps a local precondition failure as its own message", async () => {
    api.getModelPackDependencies.mockResolvedValue({
      ref: { id: PACK.id, version: PACK.version },
      globally_active: true,
      workflows: [],
      recent_run_ids: [],
    });
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm archive" }));

    await waitFor(() =>
      expect(toastSpy.error).toHaveBeenCalledWith(
        "Pack is still used by the global default.",
      ),
    );
    expect(api.archiveModelPack).not.toHaveBeenCalled();
  });

  it("shows a save failure as readable copy that keeps the server detail", async () => {
    api.versionModelPack.mockRejectedValue(
      new Error('API 422: {"detail":"tier_chains.1 is empty"}'),
    );
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Edited before failing save" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));

    expect(
      await screen.findByText(
        "tier_chains.1 is empty. Fix the input and try again.",
      ),
    ).toHaveAttribute("role", "alert");
  });

  it("disables every pack action while the API is down and says why", async () => {
    api.healthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
    renderPanel();
    await screen.findByText("Review stable");

    const hint = await screen.findByText(/Pack actions are unavailable/);
    expect(hint).toHaveTextContent("The API server is unreachable.");
    for (const name of [
      "Import",
      "Validate",
      "Active",
      "Deactivate",
      "Duplicate",
      "Export",
      "Archive",
      "Bind",
      "Remove review binding",
    ]) {
      const button = screen.getByRole("button", { name });
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("aria-describedby", hint.id);
    }
    const save = screen.getByRole("button", { name: "Save as version 3" });
    expect(save).toBeDisabled();
    expect(
      document.getElementById(save.getAttribute("aria-describedby") ?? ""),
    ).toHaveTextContent(/Saving is unavailable: The API server is unreachable/);
  });

  it("keeps an unreachable-API list failure to a quiet note with Retry", async () => {
    api.listModelPacks.mockRejectedValue(new TypeError("Failed to fetch"));
    renderPanel();

    expect(
      await screen.findByText(/Couldn't load model packs\. The API server is unreachable\./),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("renders an alert with Retry on HTTP load error and recovers on retry", async () => {
    api.listModelPacks
      .mockRejectedValueOnce(new Error("API 500: pack store error"))
      .mockResolvedValueOnce(RESPONSE);
    renderPanel();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't load model packs\./);
    expect(alert).toHaveTextContent(/pack store error/);

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => {
      expect(api.listModelPacks).toHaveBeenCalledTimes(2);
    });
    expect((await screen.findAllByText("Review stable")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Couldn't load model packs\./)).not.toBeInTheDocument();
  });

  it("replaces the JSON fields with the builder", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    expect(screen.queryByLabelText(/Tier chains \(JSON\)/)).toBeNull();
    expect(screen.queryByLabelText(/Capability requirements \(JSON\)/)).toBeNull();
    expect(chainList("2")).toHaveTextContent("openai:gpt-4o");
    expect(chainList("1")).toHaveTextContent("anthropic:haiku");
    expect(
      within(
        screen.getByRole("list", { name: "Capabilities required in tier 2" }),
      ).getByText("vision"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Judge model")).toHaveValue("openai:gpt-4o");
    expect(
      within(screen.getByRole("group", { name: "Allowed providers" })).getByRole(
        "button",
        { name: "anthropic" },
      ),
    ).toHaveAttribute("aria-pressed", "true");
  });

  it("saves builder edits as the version payload", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    await addToTier("ollama:llama3", "2");
    await waitFor(() => expect(chainList("2")).toHaveTextContent("ollama:llama3"));
    fireEvent.click(screen.getByRole("button", { name: "Move ollama:llama3 up in tier 2" }));
    const providers = within(screen.getByRole("group", { name: "Allowed providers" }));
    fireEvent.click(providers.getByRole("button", { name: "ollama" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit requirements for tier 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Require tools in tier 1" }));
    fireEvent.change(screen.getByLabelText("Judge model"), {
      target: { value: "anthropic:haiku" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));

    await waitFor(() => expect(api.versionModelPack).toHaveBeenCalledTimes(1));
    expect(api.versionModelPack.mock.calls[0]?.[0]).toBe("review-stable");
    expect(api.versionModelPack.mock.calls[0]?.[1]).toEqual({
      name: "Review stable",
      description: "Pinned review route",
      tier_chains: {
        "1": ["anthropic:haiku"],
        "2": ["ollama:llama3", "openai:gpt-4o"],
      },
      allowed_providers: ["anthropic", "ollama", "openai"],
      capability_requirements: { "1": ["tools"], "2": ["vision"] },
      judge_model: "anthropic:haiku",
      model_capabilities: {},
    });
  });

  it("sends the pack back as-is, with the judge cleared when set to None", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.change(screen.getByLabelText("Judge model"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));

    await waitFor(() => expect(api.versionModelPack).toHaveBeenCalledTimes(1));
    expect(api.versionModelPack.mock.calls[0]?.[1]).toEqual({
      name: "Review stable",
      description: "Pinned review route",
      tier_chains: PACK.tier_chains,
      allowed_providers: ["anthropic", "openai"],
      capability_requirements: PACK.capability_requirements,
      judge_model: null,
      model_capabilities: {},
    });
  });

  describe("pack-level model_capabilities", () => {
    // The builder has no editor for these; they must survive a save untouched
    // and decide what the lanes say, ahead of tier settings and the probe.
    const OVERRIDDEN: ModelPack = {
      ...PACK,
      tier_chains: { "1": ["anthropic:haiku"], "2": ["openai:gpt-4o", "ollama:llama3"] },
      capability_requirements: { "2": ["tools", "vision"] },
      model_capabilities: { "ollama:llama3": ["tools", "vision"], "anthropic:haiku": [] },
    };

    it("sends the pack's overrides back on save, so they are kept", async () => {
      api.listModelPacks.mockResolvedValue({ ...RESPONSE, packs: [OVERRIDDEN] });
      renderPanel();
      await screen.findByText("Review stable");

      fireEvent.click(screen.getByRole("button", { name: "Move ollama:llama3 up in tier 2" }));
      fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));

      await waitFor(() => expect(api.versionModelPack).toHaveBeenCalledTimes(1));
      expect(api.versionModelPack.mock.calls[0]?.[1]).toMatchObject({
        tier_chains: { "2": ["ollama:llama3", "openai:gpt-4o"] },
        model_capabilities: { "anthropic:haiku": [], "ollama:llama3": ["tools", "vision"] },
      });
    });

    it("judges a tier by the overrides, not by tier settings or the probe", async () => {
      api.listModelPacks.mockResolvedValue({ ...RESPONSE, packs: [OVERRIDDEN] });
      // The probe gives llama3 only "thinking" and haiku "vision": both lose to the pack.
      api.probeModels.mockResolvedValue({
        available_providers: [],
        unavailable_providers: [],
        tier_defaults: {},
        no_llm_mode: false,
        models: [
          { id: "ollama:llama3", provider: "ollama", tier: 1, available: true, capabilities: ["thinking"] },
          { id: "anthropic:haiku", provider: "anthropic", tier: 1, available: true, capabilities: ["vision"] },
        ],
      } satisfies ModelProbeResponse);
      renderPanel();
      await screen.findByText("Review stable");

      // Tier settings say gpt-4o has vision+tools and llama3 has nothing; the
      // override makes llama3 the one model with both, so tier 2 is satisfied.
      const tier2 = within(screen.getByRole("region", { name: "Tier 2 fallback chain" }));
      expect(tier2.queryByText(/No (single )?model in tier 2/)).toBeNull();
      const llama = within(chainList("2")).getAllByRole("listitem")[1];
      expect(llama).toHaveTextContent("tools");
      expect(llama).toHaveTextContent("vision");
      expect(llama).not.toHaveTextContent("thinking");

      // The empty override strips haiku of the "tools" tag tier settings give it.
      const haiku = within(chainList("1")).getAllByRole("listitem")[0];
      expect(haiku).not.toHaveTextContent("tools");
      expect(haiku).not.toHaveTextContent("vision");
    });

    it("falls back to tier-settings tags when the pack has no overrides", async () => {
      api.listModelPacks.mockResolvedValue({
        ...RESPONSE,
        packs: [{ ...OVERRIDDEN, model_capabilities: {} }],
      });
      renderPanel();
      await screen.findByText("Review stable");

      // Tier settings give gpt-4o both tags, so tier 2 is met by that one model...
      expect(screen.queryByText(/No single model in tier 2/)).toBeNull();
      // ...until it is removed and only llama3, which has no tags, is left.
      fireEvent.click(screen.getByRole("button", { name: "Remove openai:gpt-4o from tier 2" }));
      expect(screen.getByText("No single model in tier 2 has tools and vision")).toBeInTheDocument();
    });
  });

  it("shows Unsaved changes only while the draft or the metadata differs", async () => {
    renderPanel();
    await screen.findByText("Review stable");
    expect(screen.queryByText("Unsaved changes")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove openai:gpt-4o from tier 2" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    await addToTier("openai:gpt-4o", "2");
    await waitFor(() => expect(screen.queryByText("Unsaved changes")).toBeNull());

    fireEvent.change(screen.getByLabelText("Pack name"), { target: { value: "Renamed" } });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Pack name"), {
      target: { value: "Review stable" },
    });
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("prompts before discarding builder edits when another pack is selected", async () => {
    api.listModelPacks.mockResolvedValue({ ...RESPONSE, packs: [PACK, OTHER_PACK] });
    renderPanel();
    await screen.findByLabelText("Active");

    fireEvent.click(screen.getByRole("button", { name: "Remove openai:gpt-4o from tier 2" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Clicking the already-selected pack does not prompt or discard edits.
    fireEvent.click(screen.getByRole("button", { name: /Review stable/ }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Clicking another pack opens confirmation; canceling preserves edits.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Pack name")).toHaveValue("Review stable");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Confirming discards edits and switches to the chosen pack.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    expect(chainList("1")).toHaveTextContent("ollama:llama3");
    expect(screen.getByLabelText("Pack name")).toHaveValue("Fast local");
    expect(screen.getByLabelText("Judge model")).toHaveValue("");
    expect(screen.queryByText("Unsaved changes")).toBeNull();

    // Switching back while clean does not prompt.
    fireEvent.click(screen.getByRole("button", { name: /Review stable/ }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(chainList("2")).toHaveTextContent("openai:gpt-4o");
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("registers a beforeunload prompt while a pack has unsaved edits", async () => {
    renderPanel();
    await screen.findByLabelText("Active");

    const cleanEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(cleanEvent);
    expect(cleanEvent.defaultPrevented).toBe(false);

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Edited description" },
    });

    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirtyEvent);
    expect(dirtyEvent.defaultPrevented).toBe(true);
  });

  it("keeps the pack's own models editable when tier settings fail to load", async () => {
    api.getTierSettings.mockRejectedValue(new Error("API 500: boom"));
    renderPanel();

    expect(await screen.findByText(/Tier settings are unavailable/)).toBeInTheDocument();
    const models = within(screen.getByRole("list", { name: "Models" }));
    expect(models.getAllByRole("listitem")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Remove openai:gpt-4o from tier 2" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save as version 3" }));
    await waitFor(() => expect(api.versionModelPack).toHaveBeenCalledTimes(1));
    expect(api.versionModelPack.mock.calls[0]?.[1]).toMatchObject({
      tier_chains: { "1": ["anthropic:haiku"], "2": [] },
    });
  });

  it("fetches probeModels on mount to populate price labels and the free-only filter", async () => {
    const probe: ModelProbeResponse = {
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      no_llm_mode: false,
      models: [
        {
          id: "ollama:llama3",
          provider: "ollama",
          tier: 1,
          available: true,
          price_label: "local",
          price_reason: "runs on this machine",
        },
        {
          id: "openai:gpt-4o",
          provider: "openai",
          tier: 2,
          available: true,
          price_label: "paid",
        },
      ],
    };
    api.probeModels.mockResolvedValue(probe);
    renderPanel();
    await screen.findByText("Review stable");

    const toggle = await screen.findByLabelText("Free and local only");
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    const models = within(screen.getByRole("list", { name: "Models" }));
    expect(models.getAllByRole("listitem")).toHaveLength(1);
    expect(models.getByText("Local")).toBeInTheDocument();
    expect(api.probeModels).toHaveBeenCalledTimes(1);
  });

  it("offers every probed model beside the tier-settings ones, without duplicates", async () => {
    const probe: ModelProbeResponse = {
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      no_llm_mode: false,
      models: [
        // Also a tier-settings model: listed once, with the tier-settings tags.
        { id: "openai:gpt-4o", provider: "openai", tier: 2, available: true, capabilities: ["thinking"] },
        // Tier settings give it no tags, so the probe's fill in.
        { id: "ollama:llama3", provider: "ollama", tier: 1, available: true, capabilities: ["tools"] },
        // Only the probe knows this one.
        { id: "gemini:flash", provider: "gemini", tier: 1, available: true, capabilities: ["vision"] },
      ],
    };
    api.probeModels.mockResolvedValue(probe);
    renderPanel();
    await screen.findByText("Review stable");

    const palette = within(screen.getByRole("list", { name: "Models" }));
    await waitFor(() => expect(palette.getAllByRole("listitem")).toHaveLength(4));
    const row = (id: string) =>
      palette.getAllByRole("listitem").find((item) => item.querySelector("[title]")?.getAttribute("title") === id);
    expect(row("gemini:flash")).toHaveTextContent("vision");
    expect(row("openai:gpt-4o")).toHaveTextContent("vision");
    expect(row("openai:gpt-4o")).not.toHaveTextContent("thinking");
    expect(row("ollama:llama3")).toHaveTextContent("tools");
    // The probe-only model can be added to a tier like any other.
    await addToTier("gemini:flash", "3");
    await waitFor(() => expect(chainList("3")).toHaveTextContent("gemini:flash"));
    expect(api.probeModels).toHaveBeenCalledTimes(1);
  });

  it("shows a loading line while the probe runs and fills in when it resolves", async () => {
    let resolveProbe: (value: ModelProbeResponse) => void = () => {};
    const pending = new Promise<ModelProbeResponse>((resolve) => {
      resolveProbe = resolve;
    });
    api.probeModels.mockReturnValue(pending);
    renderPanel();
    await screen.findByText("Review stable");

    expect(await screen.findByText("Loading all models and prices…")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Models" })).getAllByRole("listitem")).toHaveLength(3);

    resolveProbe({
      available_providers: [],
      unavailable_providers: [],
      tier_defaults: {},
      no_llm_mode: false,
      models: [
        { id: "gemini:flash", provider: "gemini", tier: 1, available: true, price_label: "free" },
      ],
    });

    await waitFor(() => expect(screen.queryByText("Loading all models and prices…")).toBeNull());
    expect(within(screen.getByRole("list", { name: "Models" })).getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByLabelText("Free and local only")).toBeEnabled();
    expect(api.probeModels).toHaveBeenCalledTimes(1);
  });

  it("disables the free-only filter when the probe returns no price labels", async () => {
    api.probeModels.mockResolvedValue(EMPTY_PROBE);
    renderPanel();
    await screen.findByText("Review stable");

    expect(await screen.findByLabelText("Free and local only")).toBeDisabled();
    expect(api.probeModels).toHaveBeenCalledTimes(1);
  });

  it("locks metadata inputs and builder for an archived pack without entering dirty state", async () => {
    const archivedPack: ModelPack = { ...PACK, archived: true };
    api.listModelPacks.mockResolvedValue({
      ...RESPONSE,
      active: null,
      packs: [archivedPack, OTHER_PACK],
    });
    const onDirtyChange = vi.fn();
    renderPanel({ onDirtyChange });
    await screen.findByText("Review stable");

    const nameInput = screen.getByLabelText("Pack name");
    const descriptionInput = screen.getByLabelText("Pack description");
    expect(nameInput).toBeDisabled();
    expect(descriptionInput).toBeDisabled();

    const archivedNoticeId = nameInput.getAttribute("aria-describedby");
    expect(archivedNoticeId).toBeTruthy();
    expect(descriptionInput).toHaveAttribute("aria-describedby", archivedNoticeId);
    expect(document.getElementById(archivedNoticeId ?? "")).toHaveTextContent(
      "This version is archived, so it is read-only.",
    );

    expect(
      screen.getByRole("button", { name: "Remove openai:gpt-4o from tier 2" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Duplicate" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();

    const saveButton = screen.getByRole("button", { name: "Save as version 3" });
    expect(saveButton).toBeDisabled();
    const saveHintId = saveButton.getAttribute("aria-describedby");
    expect(saveHintId).toBeTruthy();
    expect(document.getElementById(saveHintId ?? "")).toHaveTextContent(
      "This version is archived and cannot be saved. Duplicate it to make changes.",
    );

    // Even if change events are dispatched programmatically, archived packs never become dirty.
    fireEvent.change(nameInput, { target: { value: "Edited archived name" } });
    fireEvent.change(descriptionInput, { target: { value: "Edited archived desc" } });
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    expect(onDirtyChange).not.toHaveBeenCalledWith(true);

    // Switching packs proceeds directly without opening UnsavedChangesDialog.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByLabelText("Pack name")).toHaveValue("Fast local"),
    );
  });

  it("clears dirty state immediately when archiving a pack with unsaved edits", async () => {
    const archivedPack: ModelPack = { ...PACK, archived: true };
    api.listModelPacks
      .mockResolvedValueOnce({ ...RESPONSE, active: null, packs: [PACK, OTHER_PACK] })
      .mockResolvedValue({ ...RESPONSE, active: null, packs: [archivedPack, OTHER_PACK] });
    api.getModelPackDependencies.mockResolvedValue({
      globally_active: false,
      workflows: [],
    });
    api.archiveModelPack.mockResolvedValue(archivedPack);

    const onDirtyChange = vi.fn();
    renderPanel({ onDirtyChange });
    await screen.findByText("Review stable");

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Unsaved edit before archive" },
    });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm archive" }));

    await waitFor(() => expect(screen.getByLabelText("Pack name")).toBeDisabled());
    expect(screen.getByLabelText("Pack description")).toBeDisabled();
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    // Switching packs after archiving does not prompt to discard unsaved changes.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByLabelText("Pack name")).toHaveValue("Fast local"),
    );
  });

  it("loads an imported pack into the editor", async () => {
    const imported: ModelPack = {
      ...OTHER_PACK,
      id: "imported",
      name: "Imported",
      source: "imported",
    };
    api.importModelPack.mockResolvedValue(imported);
    api.listModelPacks
      .mockResolvedValueOnce(RESPONSE)
      .mockResolvedValue({ ...RESPONSE, packs: [PACK, imported] });
    renderPanel();
    await screen.findByLabelText("Active");

    const file = new File(
      [JSON.stringify({ schema_version: 1, pack: { id: "imported", name: "Imported" } })],
      "imported.model-pack.json",
      { type: "application/json" },
    );
    fireEvent.change(screen.getByLabelText("Import model pack"), {
      target: { files: [file] },
    });

    await waitFor(() => expect(screen.getByLabelText("Pack name")).toHaveValue("Imported"));
    expect(chainList("1")).toHaveTextContent("ollama:llama3");
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("excludes the programmatic import file input from tab order and opens it via the Import button", async () => {
    renderPanel();
    await screen.findByLabelText("Active");

    const fileInput = screen.getByLabelText("Import model pack") as HTMLInputElement;
    expect(fileInput).toHaveAttribute("hidden");
    expect(fileInput).toHaveAttribute("tabindex", "-1");
    expect(fileInput).toHaveAttribute("aria-hidden", "true");

    const clickSpy = vi.spyOn(fileInput, "click");
    fireEvent.click(screen.getByRole("button", { name: /^import$/i }));
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it("duplicates a pack via an in-app dialog with inline validation and never calls globalThis.prompt", async () => {
    const promptSpy = vi.spyOn(globalThis, "prompt");
    const duplicated: ModelPack = {
      ...PACK,
      id: "review-copy-v2",
      name: "Review custom copy",
      version: 1,
    };
    api.duplicateModelPack.mockResolvedValue(duplicated);
    api.listModelPacks
      .mockResolvedValueOnce(RESPONSE)
      .mockResolvedValue({ ...RESPONSE, packs: [PACK, duplicated] });

    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.click(screen.getByRole("button", { name: "Duplicate" }));
    const dialog = screen.getByRole("dialog", { name: "Duplicate model pack" });
    const idInput = within(dialog).getByLabelText("New pack ID");
    const nameInput = within(dialog).getByLabelText("Pack name (optional)");

    expect(idInput).toHaveValue("review-stable-copy");
    expect(nameInput).toHaveValue("Review stable copy");

    // Empty / whitespace-only ID is rejected inline.
    fireEvent.change(idInput, { target: { value: "   " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Duplicate pack" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Pack ID is required.",
    );
    expect(api.duplicateModelPack).not.toHaveBeenCalled();

    // Valid ID submits trimmed values and selects the duplicated pack.
    fireEvent.change(idInput, { target: { value: "  review-copy-v2  " } });
    fireEvent.change(nameInput, { target: { value: "  Review custom copy  " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Duplicate pack" }));

    await waitFor(() =>
      expect(api.duplicateModelPack).toHaveBeenCalledWith(
        { id: "review-stable", version: 2 },
        { new_id: "review-copy-v2", name: "Review custom copy" },
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Duplicate model pack" })).not.toBeInTheDocument(),
    );
    expect(screen.getByLabelText("Pack name")).toHaveValue("Review custom copy");
    expect(promptSpy).not.toHaveBeenCalled();
    promptSpy.mockRestore();
  });

  it("populates workflow bindings from useWorkflows() and binds the chosen workflow", async () => {
    api.bindModelPack.mockResolvedValue({
      ...RESPONSE,
      workflow_bindings: {
        ...RESPONSE.workflow_bindings,
        "code-review": { id: PACK.id, version: PACK.version },
      },
    });

    renderPanel();
    await screen.findByText("Review stable");

    const trigger = await screen.findByRole("combobox", { name: "Workflow name" });
    await waitFor(() => expect(trigger).toBeEnabled());

    // Open Radix Select via keyboard and choose "code-review".
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const option = await screen.findByRole("option", { name: "code-review" });
    fireEvent.click(option);

    const bindButton = screen.getByRole("button", { name: "Bind" });
    expect(bindButton).toBeEnabled();
    fireEvent.click(bindButton);

    await waitFor(() =>
      expect(api.bindModelPack).toHaveBeenCalledWith(
        { id: "review-stable", version: 2 },
        "code-review",
      ),
    );
  });

  it("shows fallback states in PackBindings when workflows are empty or fail to load", async () => {
    api.listWorkflows.mockResolvedValueOnce({ workflows: [] });
    const { unmount } = renderPanel();
    await screen.findByText("Review stable");

    expect(
      await screen.findByText("No workflows available in the catalog yet."),
    ).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Workflow name" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Bind" })).toBeDisabled();
    unmount();

    api.listWorkflows.mockRejectedValueOnce(new Error("API 500: catalog down"));
    renderPanel();
    await screen.findByText("Review stable");

    expect(
      await screen.findByText("Couldn't load workflows from the catalog."),
    ).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Workflow name" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("disables Save on an unmodified pack and guards Validate with a save-first note while clearing stale validation on edit", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    // Unmodified pack: Save is disabled with "No unsaved changes" helper text.
    const saveButton = screen.getByRole("button", { name: "Save as version 3" });
    expect(saveButton).toBeDisabled();
    const saveHintId = saveButton.getAttribute("aria-describedby");
    expect(saveHintId).toBeTruthy();
    expect(document.getElementById(saveHintId ?? "")).toHaveTextContent(
      /No unsaved changes/,
    );

    // Validate runs while clean and displays the validation banner.
    const validateButton = screen.getByTestId("validate-pack");
    expect(validateButton).toBeEnabled();
    fireEvent.click(validateButton);
    expect(await screen.findByText("Validation passed")).toBeInTheDocument();

    // Editing the pack enables Save, disables Validate with an accessible hint, and clears validation.
    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Edited description" },
    });

    expect(saveButton).toBeEnabled();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(screen.queryByText(/No unsaved changes/)).not.toBeInTheDocument();
    expect(screen.queryByText("Validation passed")).not.toBeInTheDocument();

    expect(validateButton).toBeDisabled();
    const validateHintId = validateButton.getAttribute("aria-describedby");
    expect(validateHintId).toBeTruthy();
    expect(document.getElementById(validateHintId ?? "")).toHaveTextContent(
      "Save as version 3 to validate, activate, duplicate, or export unsaved edits.",
    );
  });

  it("disables Activate, Duplicate, Export, and Bind with save-first hints while dirty, keeping Deactivate, Archive, and Remove enabled", async () => {
    api.listModelPacks.mockResolvedValue({
      ...RESPONSE,
      packs: [PACK, OTHER_PACK],
    });
    renderPanel();
    await screen.findByText("Review stable");

    // Select a workflow before editing so Bind is enabled while clean.
    const trigger = await screen.findByRole("combobox", { name: "Workflow name" });
    await waitFor(() => expect(trigger).toBeEnabled());
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    fireEvent.click(await screen.findByRole("option", { name: "code-review" }));

    const bindButton = screen.getByRole("button", { name: "Bind" });
    expect(bindButton).toBeEnabled();
    expect(screen.getByRole("button", { name: "Duplicate" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();

    // Edit the active pack: Validate, Active, Duplicate, Export, and Bind are disabled with hints.
    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Unsaved active pack edit" },
    });

    const validateButton = screen.getByTestId("validate-pack");
    const activeButton = screen.getByRole("button", { name: "Active" });
    const duplicateButton = screen.getByRole("button", { name: "Duplicate" });
    const exportButton = screen.getByRole("button", { name: "Export" });

    expect(validateButton).toBeDisabled();
    expect(activeButton).toBeDisabled();
    expect(duplicateButton).toBeDisabled();
    expect(exportButton).toBeDisabled();
    expect(bindButton).toBeDisabled();

    const toolbarHintId = validateButton.getAttribute("aria-describedby");
    expect(toolbarHintId).toBeTruthy();
    expect(activeButton).toHaveAttribute("aria-describedby", toolbarHintId);
    expect(duplicateButton).toHaveAttribute("aria-describedby", toolbarHintId);
    expect(exportButton).toHaveAttribute("aria-describedby", toolbarHintId);
    expect(document.getElementById(toolbarHintId ?? "")).toHaveTextContent(
      "Save as version 3 to validate, activate, duplicate, or export unsaved edits.",
    );

    const bindHintId = bindButton.getAttribute("aria-describedby");
    expect(bindHintId).toBeTruthy();
    expect(document.getElementById(bindHintId ?? "")).toHaveTextContent(
      "Save as version 3 before binding unsaved edits to a workflow.",
    );

    // Deactivate, Archive, and Remove binding stay enabled.
    expect(screen.getByRole("button", { name: "Deactivate" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Archive" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Remove review binding" })).toBeEnabled();

    // Switch to an inactive pack and verify Activate also disables with the save-first hint when dirty.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard and switch" }));
    const activateButton = await screen.findByRole("button", { name: "Activate" });
    expect(activateButton).toBeEnabled();

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Unsaved inactive pack edit" },
    });
    expect(activateButton).toBeDisabled();
    const inactiveHintId = activateButton.getAttribute("aria-describedby");
    expect(inactiveHintId).toBeTruthy();
    expect(document.getElementById(inactiveHintId ?? "")).toHaveTextContent(
      "Save as version 2 to validate, activate, duplicate, or export unsaved edits.",
    );
  });

  it("warns in the archive confirmation banner only when the pack has unsaved edits", async () => {
    renderPanel();
    await screen.findByText("Review stable");

    // Clean state: archive banner omits the unsaved-edits warning.
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    const cleanAlert = screen
      .getByText(/Existing run provenance remains available/)
      .closest('[role="alert"]');
    expect(cleanAlert).toBeTruthy();
    expect(cleanAlert).toHaveTextContent(/Archive Review stable v2\?/);
    expect(cleanAlert).not.toHaveTextContent(/Unsaved edits in the editor will be discarded\./);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    // Dirty state: archive banner includes the unsaved-edits warning.
    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Edited before archiving" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    const dirtyAlert = screen
      .getByText(/Existing run provenance remains available/)
      .closest('[role="alert"]');
    expect(dirtyAlert).toBeTruthy();
    expect(dirtyAlert).toHaveTextContent(/Unsaved edits in the editor will be discarded\./);
  });

  it("guards creating a new pack with UnsavedChangesDialog when the open pack is dirty", async () => {
    const created: ModelPack = {
      ...OTHER_PACK,
      id: "fresh-pack",
      name: "Fresh pack",
      version: 1,
    };
    api.createModelPack.mockResolvedValue(created);
    api.listModelPacks
      .mockResolvedValueOnce(RESPONSE)
      .mockResolvedValue({ ...RESPONSE, packs: [PACK, created] });

    renderPanel();
    await screen.findByText("Review stable");

    // Edge case: open CreatePackForm while clean, then edit the open pack before submitting.
    fireEvent.click(screen.getByRole("button", { name: "New pack" }));
    const stableIdInput = screen.getByLabelText("Stable ID");
    const createForm = stableIdInput.closest("form");
    expect(createForm).toBeTruthy();
    fireEvent.change(stableIdInput, {
      target: { value: "fresh-pack" },
    });
    fireEvent.change(within(createForm!).getByLabelText("Name"), {
      target: { value: "Fresh pack" },
    });

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Unsaved edit before create" },
    });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Submitting prompts to discard; canceling preserves edits and skips creation.
    fireEvent.click(screen.getByRole("button", { name: "Create version 1" }));
    const cancelDialog = await screen.findByRole("alertdialog");
    expect(cancelDialog).toHaveTextContent(
      "You have unsaved changes to this model pack. Creating a new pack will discard them.",
    );
    fireEvent.click(within(cancelDialog).getByRole("button", { name: "Keep editing" }));
    expect(api.createModelPack).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Pack description")).toHaveValue("Unsaved edit before create");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    // Confirming creates the new pack and switches cleanly into it.
    fireEvent.click(screen.getByRole("button", { name: "Create version 1" }));
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(
      within(confirmDialog).getByRole("button", { name: "Discard and create" }),
    );

    await waitFor(() => expect(api.createModelPack).toHaveBeenCalledTimes(1));
    expect(api.createModelPack.mock.calls[0]?.[0]).toEqual({
      id: "fresh-pack",
      name: "Fresh pack",
      description: "",
      source: "effective",
    });
    await waitFor(() =>
      expect(screen.getByLabelText("Pack name")).toHaveValue("Fresh pack"),
    );
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  });

  it("guards importing a pack with UnsavedChangesDialog and resets the file input on cancel", async () => {
    const imported: ModelPack = {
      ...OTHER_PACK,
      id: "imported-guarded",
      name: "Imported guarded",
      source: "imported",
    };
    api.importModelPack.mockResolvedValue(imported);
    api.listModelPacks
      .mockResolvedValueOnce(RESPONSE)
      .mockResolvedValue({ ...RESPONSE, packs: [PACK, imported] });

    renderPanel();
    await screen.findByText("Review stable");

    fireEvent.change(screen.getByLabelText("Pack description"), {
      target: { value: "Unsaved edit before import" },
    });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();

    const fileInput = screen.getByLabelText("Import model pack") as HTMLInputElement;

    // Canceling the file picker (empty file list) neither prompts nor discards edits.
    fireEvent.change(fileInput, { target: { files: [] } });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(api.importModelPack).not.toHaveBeenCalled();

    const file = new File(
      [
        JSON.stringify({
          schema_version: 1,
          pack: { id: "imported-guarded", name: "Imported guarded" },
        }),
      ],
      "imported-guarded.model-pack.json",
      { type: "application/json" },
    );

    // Selecting a file while dirty opens UnsavedChangesDialog; canceling keeps edits and resets input value.
    const valueSetter = vi.spyOn(fileInput, "value", "set");
    fireEvent.change(fileInput, { target: { files: [file] } });
    const cancelDialog = await screen.findByRole("alertdialog");
    expect(cancelDialog).toHaveTextContent(
      "You have unsaved changes to this model pack. Importing a pack will discard them.",
    );
    fireEvent.click(within(cancelDialog).getByRole("button", { name: "Keep editing" }));

    expect(api.importModelPack).not.toHaveBeenCalled();
    expect(valueSetter).toHaveBeenCalledWith("");
    expect(screen.getByLabelText("Pack description")).toHaveValue("Unsaved edit before import");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    valueSetter.mockRestore();

    // Selecting the file again and confirming runs import and loads the imported pack.
    fireEvent.change(fileInput, { target: { files: [file] } });
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(
      within(confirmDialog).getByRole("button", { name: "Discard and import" }),
    );

    await waitFor(() => expect(api.importModelPack).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByLabelText("Pack name")).toHaveValue("Imported guarded"),
    );
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  });

  it("disables Activate and displays Active for an already-active pack while keeping Deactivate enabled", async () => {
    api.listModelPacks.mockResolvedValue({
      ...RESPONSE,
      packs: [PACK, OTHER_PACK],
    });
    renderPanel();
    await screen.findByText("Review stable");

    const activeButton = screen.getByRole("button", { name: "Active" });
    expect(activeButton).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Activate" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Deactivate" })).toBeEnabled();

    // Switching to an inactive pack re-enables Activate and disables Deactivate.
    fireEvent.click(screen.getByRole("button", { name: /Fast local/ }));
    const activateButton = await screen.findByRole("button", { name: "Activate" });
    expect(activateButton).toBeEnabled();
    expect(screen.getByRole("button", { name: "Deactivate" })).toBeDisabled();
  });
});
