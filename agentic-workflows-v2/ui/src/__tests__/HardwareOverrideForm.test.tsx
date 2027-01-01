import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import HardwareOverrideForm from "../components/models/HardwareOverrideForm";
import { expectLabelInName } from "./a11yLabelInName";

const mockGetHardwareOverride = vi.fn();
const mockPutHardwareOverride = vi.fn();
const mockDeleteHardwareOverride = vi.fn();

const toastSpy = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: toastSpy }));

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    getHardwareOverride: () => mockGetHardwareOverride(),
    putHardwareOverride: (...args: unknown[]) => mockPutHardwareOverride(...args),
    deleteHardwareOverride: () => mockDeleteHardwareOverride(),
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
    mockPutHardwareOverride.mockResolvedValue({ override: {} });
    mockDeleteHardwareOverride.mockResolvedValue({ override: null });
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

  it("renders InlineError with Retry on load failure and recovers on retry", async () => {
    mockGetHardwareOverride
      .mockRejectedValueOnce(new Error("API 500: override store error"))
      .mockResolvedValueOnce({ override: null });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Couldn't load hardware override\./);
    expect(alert).toHaveTextContent(/override store error/);

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => {
      expect(mockGetHardwareOverride).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByTestId("hardware-override-form")).toBeInTheDocument();
  });

  it("collapses an unreachable API load failure to a quiet status note with Retry", async () => {
    mockGetHardwareOverride.mockRejectedValue(new TypeError("Failed to fetch"));

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Couldn't load hardware override. The API server is unreachable.",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("shows Saving... with aria-busy and emits a success toast on save", async () => {
    let resolvePut!: (value: { override: Record<string, unknown> }) => void;
    mockPutHardwareOverride.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvePut = resolve;
        }),
    );
    const onClose = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={onClose} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    fireEvent.change(screen.getByTestId("spec-ram-gb"), { target: { value: "64" } });
    const saveBtn = screen.getByTestId("save-specs");
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(saveBtn).toHaveTextContent("Saving...");
      expect(saveBtn).toHaveAttribute("aria-busy", "true");
      expect(saveBtn).toBeDisabled();
    });

    resolvePut({ override: { ram_gb: 64 } });
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Hardware override saved.");
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("shows Clearing... with aria-busy and emits a success toast on clear", async () => {
    mockGetHardwareOverride.mockResolvedValue({ override: { ram_gb: 64 } });
    let resolveDelete!: (value: { override: null }) => void;
    mockDeleteHardwareOverride.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveDelete = resolve;
        }),
    );
    const onClose = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={onClose} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    const clearBtn = screen.getByTestId("clear-specs");
    fireEvent.click(clearBtn);

    const confirmBtn = screen.getByTestId("confirm-clear-specs");
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(clearBtn).toHaveTextContent("Clearing...");
      expect(clearBtn).toHaveAttribute("aria-busy", "true");
      expect(clearBtn).toBeDisabled();
      expect(confirmBtn).toHaveTextContent("Clearing...");
      expect(confirmBtn).toHaveAttribute("aria-busy", "true");
      expect(confirmBtn).toBeDisabled();
    });

    resolveDelete({ override: null });
    await waitFor(() => {
      expect(toastSpy.success).toHaveBeenCalledWith("Hardware override cleared.");
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("emits an error toast and keeps the form open when save or clear fails", async () => {
    mockPutHardwareOverride.mockRejectedValueOnce(
      new Error('API 500: {"detail":"write failed"}'),
    );
    const onClose = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={onClose} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    fireEvent.change(screen.getByTestId("spec-ram-gb"), { target: { value: "64" } });
    fireEvent.click(screen.getByTestId("save-specs"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/write failed/);
    expect(toastSpy.error).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("invalidates all dependent model-context caches on save and clear", async () => {
    mockGetHardwareOverride
      .mockResolvedValueOnce({ override: null })
      .mockResolvedValue({ override: { ram_gb: 64 } });
    mockPutHardwareOverride.mockResolvedValue({ override: { ram_gb: 64 } });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    fireEvent.change(screen.getByTestId("spec-ram-gb"), { target: { value: "64" } });
    fireEvent.click(screen.getByTestId("save-specs"));

    await waitFor(() => expect(mockPutHardwareOverride).toHaveBeenCalledTimes(1));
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

    invalidateSpy.mockClear();
    fireEvent.click(screen.getByTestId("clear-specs"));
    fireEvent.click(screen.getByTestId("confirm-clear-specs"));

    await waitFor(() => expect(mockDeleteHardwareOverride).toHaveBeenCalledTimes(1));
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

  it("works in place without onClose, resets fields on Cancel, and attaches onViewTiers toast action", async () => {
    mockGetHardwareOverride.mockResolvedValue({
      override: { ram_gb: 32, cpu_name: "Pinned CPU" },
    });
    mockPutHardwareOverride.mockResolvedValue({
      override: { ram_gb: 64, cpu_name: "Pinned CPU" },
    });
    const onViewTiers = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onViewTiers={onViewTiers} />
      </QueryClientProvider>,
    );

    const ramInput = await screen.findByTestId("spec-ram-gb");
    const cpuInput = screen.getByTestId("spec-cpu-name");
    expect(ramInput).toHaveValue(32);
    expect(cpuInput).toHaveValue("Pinned CPU");

    // Local edits revert on Cancel.
    fireEvent.change(ramInput, { target: { value: "96" } });
    fireEvent.change(cpuInput, { target: { value: "Draft CPU" } });
    fireEvent.click(
      screen.getByRole("button", { name: "Cancel editing hardware specs" }),
    );
    expect(ramInput).toHaveValue(32);
    expect(cpuInput).toHaveValue("Pinned CPU");

    // Save keeps the form mounted, syncs fields, and wires the toast action.
    fireEvent.change(ramInput, { target: { value: "64" } });
    fireEvent.click(screen.getByTestId("save-specs"));

    await waitFor(() => expect(mockPutHardwareOverride).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId("hardware-override-form")).toBeInTheDocument();
    expect(ramInput).toHaveValue(64);
    expect(toastSpy.success).toHaveBeenCalledWith(
      "Hardware override saved.",
      expect.objectContaining({
        action: expect.objectContaining({
          label: "View tiers in Model Router",
          onClick: onViewTiers,
        }),
      }),
    );

    // Clear opens inline confirmation and resets all fields after Confirm clear.
    fireEvent.click(screen.getByTestId("clear-specs"));
    expect(screen.getByTestId("clear-specs-confirm")).toBeInTheDocument();
    expect(mockDeleteHardwareOverride).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("confirm-clear-specs"));
    await waitFor(() => expect(mockDeleteHardwareOverride).toHaveBeenCalledTimes(1));
    expect(ramInput).toHaveValue(null);
    expect(cpuInput).toHaveValue("");
    expect(toastSpy.success).toHaveBeenCalledWith(
      "Hardware override cleared.",
      expect.objectContaining({
        action: expect.objectContaining({
          label: "View tiers in Model Router",
          onClick: onViewTiers,
        }),
      }),
    );
  });

  it("disables Save, Cancel, and Clear appropriately, shows Unsaved changes when dirty, and guards Clear with inline confirmation", async () => {
    const onDirtyChange = vi.fn();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm onDirtyChange={onDirtyChange} />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    const saveBtn = screen.getByTestId("save-specs");
    const clearBtn = screen.getByTestId("clear-specs");
    const cancelBtn = screen.getByRole("button", {
      name: "Cancel editing hardware specs",
    });

    // Clean with no active override: Save, Cancel, and Clear are all disabled.
    expect(saveBtn).toBeDisabled();
    expect(cancelBtn).toBeDisabled();
    expect(clearBtn).toBeDisabled();
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    // Editing a field marks the form dirty and enables Save and Cancel.
    fireEvent.change(screen.getByTestId("spec-ram-gb"), {
      target: { value: "128" },
    });
    expect(saveBtn).not.toBeDisabled();
    expect(cancelBtn).not.toBeDisabled();
    expect(clearBtn).toBeDisabled();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    // Reverting to the initial value clears dirty state.
    fireEvent.change(screen.getByTestId("spec-ram-gb"), {
      target: { value: "" },
    });
    expect(saveBtn).toBeDisabled();
    expect(cancelBtn).toBeDisabled();
    expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    unmount();

    // With an active override, Clear is enabled and opens an inline confirmation bar.
    mockGetHardwareOverride.mockResolvedValue({ override: { ram_gb: 64 } });
    const queryClient2 = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const { container } = render(
      <QueryClientProvider client={queryClient2}>
        <HardwareOverrideForm />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    const activeClearBtn = screen.getByTestId("clear-specs");
    expect(activeClearBtn).not.toBeDisabled();
    fireEvent.click(activeClearBtn);

    const confirmStrip = screen.getByTestId("clear-specs-confirm");
    expect(confirmStrip).toHaveTextContent(
      "Clear active hardware override and return to detected specs?",
    );
    expect(mockDeleteHardwareOverride).not.toHaveBeenCalled();
    expectLabelInName(container);

    // Canceling dismisses the confirmation bar without calling DELETE.
    fireEvent.click(
      screen.getByRole("button", { name: "Cancel clearing hardware override" }),
    );
    expect(screen.queryByTestId("clear-specs-confirm")).not.toBeInTheDocument();
    expect(mockDeleteHardwareOverride).not.toHaveBeenCalled();
  });

  it("blocks saving and shows an inline alert when accelerator details are entered without a name", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm />
      </QueryClientProvider>,
    );

    await screen.findByTestId("hardware-override-form");
    const kindSelect = screen.getByTestId("spec-accel-kind");
    const nameInput = screen.getByTestId("spec-accel-name");
    const memoryInput = screen.getByTestId("spec-accel-memory");
    const topsInput = screen.getByTestId("spec-accel-tops");
    const saveBtn = screen.getByTestId("save-specs");
    const cancelBtn = screen.getByRole("button", {
      name: "Cancel editing hardware specs",
    });

    // Initially valid with no alert.
    expect(nameInput).not.toHaveAttribute("aria-invalid");
    expect(nameInput).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByTestId("accel-name-error")).not.toBeInTheDocument();

    // Entering memory and TOPS without a name triggers inline validation and disables Save.
    fireEvent.change(memoryInput, { target: { value: "24" } });
    fireEvent.change(topsInput, { target: { value: "650" } });

    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-testid", "accel-name-error");
    expect(alert).toHaveTextContent(
      "Enter an accelerator name to save accelerator kind, memory, or TOPS.",
    );
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(nameInput).toHaveAttribute("aria-describedby", alert.id);
    expect(saveBtn).toBeDisabled();
    expect(cancelBtn).not.toBeDisabled();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expectLabelInName(container);

    // Clicking disabled Save does not call putHardwareOverride.
    fireEvent.click(saveBtn);
    expect(mockPutHardwareOverride).not.toHaveBeenCalled();

    // Whitespace-only name remains invalid.
    fireEvent.change(nameInput, { target: { value: "   " } });
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(saveBtn).toBeDisabled();

    // Entering a valid accelerator name clears the alert and enables Save.
    fireEvent.change(nameInput, { target: { value: "RTX 4090" } });
    expect(screen.queryByTestId("accel-name-error")).not.toBeInTheDocument();
    expect(nameInput).not.toHaveAttribute("aria-invalid");
    expect(nameInput).not.toHaveAttribute("aria-describedby");
    expect(saveBtn).not.toBeDisabled();

    const savedOverride = {
      accelerators: [{ kind: "gpu", name: "RTX 4090", memory_gb: 24, tops: 650 }],
    };
    mockGetHardwareOverride.mockResolvedValue({ override: savedOverride });
    mockPutHardwareOverride.mockResolvedValueOnce({ override: savedOverride });
    fireEvent.click(saveBtn);
    await waitFor(() =>
      expect(mockPutHardwareOverride).toHaveBeenCalledWith(savedOverride),
    );
    await waitFor(() => expect(saveBtn).toBeDisabled());

    // Clearing partial fields or reverting kind back to "gpu" clears the alert automatically.
    fireEvent.change(nameInput, { target: { value: "" } });
    expect(screen.getByTestId("accel-name-error")).toBeInTheDocument();
    expect(saveBtn).toBeDisabled();

    fireEvent.change(memoryInput, { target: { value: "" } });
    fireEvent.change(topsInput, { target: { value: "" } });
    expect(screen.queryByTestId("accel-name-error")).not.toBeInTheDocument();
    expect(saveBtn).not.toBeDisabled();

    // Changing kind to "npu" with blank name triggers the error; switching back to "gpu" clears it.
    fireEvent.change(kindSelect, { target: { value: "npu" } });
    expect(screen.getByTestId("accel-name-error")).toBeInTheDocument();
    expect(saveBtn).toBeDisabled();

    fireEvent.change(kindSelect, { target: { value: "gpu" } });
    expect(screen.queryByTestId("accel-name-error")).not.toBeInTheDocument();
    expect(saveBtn).not.toBeDisabled();
  });

  it("blocks saving when clearing Accelerator name on an existing override while memory or TOPS remain filled", async () => {
    mockGetHardwareOverride.mockResolvedValue({
      override: {
        accelerators: [{ kind: "gpu", name: "RTX 4090", memory_gb: 24, tops: 650 }],
      },
    });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <HardwareOverrideForm />
      </QueryClientProvider>,
    );

    const nameInput = await screen.findByTestId("spec-accel-name");
    const memoryInput = screen.getByTestId("spec-accel-memory");
    const topsInput = screen.getByTestId("spec-accel-tops");
    const saveBtn = screen.getByTestId("save-specs");

    // Clear the name while memory & TOPS stay filled -> inline error & disabled Save.
    fireEvent.change(nameInput, { target: { value: "" } });
    expect(screen.getByTestId("accel-name-error")).toBeInTheDocument();
    expect(nameInput).toHaveAttribute("aria-invalid", "true");
    expect(saveBtn).toBeDisabled();
    expect(mockPutHardwareOverride).not.toHaveBeenCalled();

    // Clearing memory and TOPS resolves the error and re-enables Save to remove the accelerator.
    fireEvent.change(memoryInput, { target: { value: "" } });
    fireEvent.change(topsInput, { target: { value: "" } });
    expect(screen.queryByTestId("accel-name-error")).not.toBeInTheDocument();
    expect(nameInput).not.toHaveAttribute("aria-invalid");
    expect(saveBtn).not.toBeDisabled();
  });
});
