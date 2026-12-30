import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PlaygroundPage from "../pages/PlaygroundPage";
import type { ModelProbeResponse } from "../api/types";

const mockProbeModels = vi.fn();
const mockHealthCheck = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    probeModels: (...args: unknown[]) => mockProbeModels(...args),
    healthCheck: () => mockHealthCheck(),
  };
});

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

function renderPlayground(initialEntry = "/playground") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/playground" element={<PlaygroundPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

describe("PlaygroundPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "test" });
    mockProbeModels.mockResolvedValue(makeProbe());
  });

  it("mounts ChatPlaygroundPanel and preselects the model query parameter", async () => {
    renderPlayground("/playground?model=openai:gpt-4o");

    const picker = (await screen.findByTestId(
      "chat-model-picker",
    )) as HTMLSelectElement;
    await waitFor(() => expect(picker.value).toBe("openai:gpt-4o"));
  });

  it("rescans providers from the top bar by invalidating all model-context query keys and tracking busy state", async () => {
    const { queryClient } = renderPlayground();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan providers",
    });
    await waitFor(() => {
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });

    mockProbeModels.mockClear();
    invalidateSpy.mockClear();

    let resolveProbe!: (value: ModelProbeResponse) => void;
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
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
    });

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

    resolveProbe(makeProbe());

    await waitFor(() => {
      expect(rescanButton).not.toBeDisabled();
      expect(rescanButton).toHaveAttribute("aria-busy", "false");
    });
  });

  it("retries failed model probe from ChatPlaygroundPanel via invalidateModelContext", async () => {
    mockProbeModels
      .mockRejectedValueOnce(new Error('API 503: {"detail":"probe unavailable"}'))
      .mockResolvedValueOnce(makeProbe());
    const { queryClient } = renderPlayground();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const retryButton = await screen.findByRole("button", { name: "Retry" });
    invalidateSpy.mockClear();

    fireEvent.click(retryButton);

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
    expect(await screen.findByTestId("chat-model-picker")).toBeInTheDocument();
  });
});
