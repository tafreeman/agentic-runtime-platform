import { describe, expect, it } from "vitest";
import type { LocalAccelerator } from "../api/types";
import { formatAccelerators } from "../lib/hardwareFormatters";

describe("formatAccelerators", () => {
  it("returns null for an empty array", () => {
    expect(formatAccelerators([])).toBeNull();
  });

  it("formats a single accelerator with memory_gb", () => {
    const accelerators: LocalAccelerator[] = [
      { kind: "gpu", name: "RTX 4090", memory_gb: 24, vendor: "nvidia" },
    ];
    expect(formatAccelerators(accelerators)).toBe("GPU RTX 4090 · 24GB");
  });

  it("omits memory when memory_gb is missing, null, or zero", () => {
    expect(
      formatAccelerators([{ kind: "npu", name: "Apple Neural Engine" }]),
    ).toBe("NPU Apple Neural Engine");
    expect(
      formatAccelerators([
        { kind: "gpu", name: "Integrated GPU", memory_gb: null },
      ]),
    ).toBe("GPU Integrated GPU");
    expect(
      formatAccelerators([{ kind: "gpu", name: "Virtual GPU", memory_gb: 0 }]),
    ).toBe("GPU Virtual GPU");
  });

  it('joins multiple accelerators with " / "', () => {
    const accelerators: LocalAccelerator[] = [
      { kind: "gpu", name: "RTX 4090", memory_gb: 24 },
      { kind: "npu", name: "Intel AI Boost" },
      { kind: "gpu", name: "RTX 4070", memory_gb: 12 },
    ];
    expect(formatAccelerators(accelerators)).toBe(
      "GPU RTX 4090 · 24GB / NPU Intel AI Boost / GPU RTX 4070 · 12GB",
    );
  });
});
