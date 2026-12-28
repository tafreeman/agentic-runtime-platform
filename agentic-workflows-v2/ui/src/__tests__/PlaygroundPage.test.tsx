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
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/playground" element={<PlaygroundPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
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

  it("rescans providers from the top bar", async () => {
    renderPlayground();

    const rescanButton = await screen.findByRole("button", {
      name: "Rescan providers",
    });
    await waitFor(() => {
      expect(mockProbeModels).toHaveBeenCalledTimes(1);
      expect(rescanButton).not.toBeDisabled();
    });

    mockProbeModels.mockClear();
    fireEvent.click(rescanButton);

    await waitFor(() => expect(mockProbeModels).toHaveBeenCalledTimes(1));
  });
});
