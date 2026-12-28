import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import HardwareOverrideForm from "../components/models/HardwareOverrideForm";
import { expectLabelInName } from "./a11yLabelInName";

const mockGetHardwareOverride = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    getHardwareOverride: () => mockGetHardwareOverride(),
  };
});

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => ({
    apiDown: false,
    checking: false,
    reason: undefined,
  }),
}));

describe("HardwareOverrideForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetHardwareOverride.mockResolvedValue({ override: null });
  });

  it("exposes visible labels as accessible names for all hardware inputs", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");

    expect(screen.getByLabelText("RAM (GB)")).toHaveAttribute(
      "data-testid",
      "spec-ram-gb",
    );
    expect(screen.getByLabelText("CPU threads")).toHaveAttribute(
      "data-testid",
      "spec-cpu-cores",
    );
    expect(screen.getByLabelText("CPU name")).toHaveAttribute(
      "data-testid",
      "spec-cpu-name",
    );
    expect(screen.getByLabelText("System TOPS")).toHaveAttribute(
      "data-testid",
      "spec-system-tops",
    );
    expect(screen.getByLabelText("Accelerator kind")).toHaveAttribute(
      "data-testid",
      "spec-accel-kind",
    );
    expect(screen.getByLabelText("Accelerator name")).toHaveAttribute(
      "data-testid",
      "spec-accel-name",
    );
    expect(screen.getByLabelText("Accelerator memory (GB)")).toHaveAttribute(
      "data-testid",
      "spec-accel-memory",
    );
    expect(screen.getByLabelText("Accelerator TOPS")).toHaveAttribute(
      "data-testid",
      "spec-accel-tops",
    );

    expectLabelInName(container);
  });
});
