import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Button } from "../components/el/Button";
import {
  EL_STATUS,
  type ElStatus,
  statusLabel,
  statusView,
  toElStatus,
} from "../components/el/status";

/** Every status string the API, the live stream and the probes emit. */
const API_STATUSES: ReadonlyArray<readonly [string, ElStatus]> = [
  ["success", "passed"],
  ["completed", "passed"],
  ["passed", "passed"],
  ["ok", "passed"],
  ["available", "passed"],
  ["failed", "failed"],
  ["error", "failed"],
  ["unavailable", "failed"],
  ["max_retries_exceeded", "failed"],
  ["running", "running"],
  ["in_progress", "running"],
  ["retrying", "running"],
  ["evaluating", "running"],
  ["pending", "never"],
  ["skipped", "never"],
  ["cancelled", "never"],
  ["connecting", "never"],
  ["review", "warn"],
];

describe("status vocabulary", () => {
  it.each(API_STATUSES)("maps API status %s to %s", (api, expected) => {
    expect(toElStatus(api)).toBe(expected);
  });

  it("ignores case and surrounding whitespace", () => {
    expect(toElStatus("  SUCCESS ")).toBe("passed");
    expect(toElStatus("In_Progress")).toBe("running");
  });

  it.each([null, undefined, "", "  ", "needs_review", "totally-new"])(
    "falls back to grey Never ran for %j instead of asserting an outcome",
    (value) => {
      expect(toElStatus(value)).toBe("never");
    },
  );

  it("never derives Root cause or a false pass from an API string", () => {
    expect(API_STATUSES.some(([, status]) => status === "root")).toBe(false);
    expect(toElStatus("unknown")).not.toBe("passed");
  });

  it("keeps the six fixed words and glyphs", () => {
    expect(Object.values(EL_STATUS).map((spec) => spec.word)).toEqual([
      "Passed",
      "Failed",
      "Root cause",
      "Never ran",
      "Running",
      "Chain exhausted",
    ]);
    expect(Object.values(EL_STATUS).map((spec) => spec.glyph)).toEqual([
      "✓",
      "✕",
      "◆",
      "○",
      "●",
      "!",
    ]);
    expect(statusLabel("root")).toBe("Root cause");
  });

  it("prints the vocabulary word, except for the three states it has no word for", () => {
    expect(statusView("success").label).toBe("Passed");
    expect(statusView("skipped").label).toBe("Never ran");
    expect(statusView("failed").label).toBe("Failed");
    expect(statusView("cancelled")).toEqual({ status: "never", label: "Cancelled" });
    expect(statusView("review")).toEqual({ status: "warn", label: "Review" });
    expect(statusView("connecting")).toEqual({ status: "never", label: "Connecting" });
    // Unknown strings get the grey fill and its word, not a made-up one.
    expect(statusView("mystery")).toEqual({ status: "never", label: "Never ran" });
  });
});

describe("Button", () => {
  it("builds each variant on the Evidence Ledger tokens", () => {
    render(
      <>
        <Button variant="primary">Fix and re-run</Button>
        <Button variant="secondary">Export</Button>
        <Button variant="quiet">Copy as Markdown</Button>
      </>,
    );
    const primary = screen.getByRole("button", { name: "Fix and re-run" });
    expect(primary.className).toContain("bg-el-action");
    expect(primary.className).toContain("text-el-action-ink");
    expect(primary).toHaveAttribute("data-el-variant", "primary");

    const secondary = screen.getByRole("button", { name: "Export" });
    expect(secondary.className).toContain("border-el-control-border");
    expect(secondary.className).not.toContain("bg-el-action");

    const quiet = screen.getByRole("button", { name: "Copy as Markdown" });
    expect(quiet.className).toContain("border-transparent");
    expect(quiet.className).not.toContain("border-el-control-border");
  });

  it("defaults to secondary so a primary is always a deliberate choice", () => {
    render(<Button>Open output</Button>);
    expect(screen.getByRole("button")).toHaveAttribute("data-el-variant", "secondary");
  });

  it("is 36px high with 16px side padding, 32px when small, and a 36px square as an icon", () => {
    render(
      <>
        <Button>Default</Button>
        <Button size="sm">Small</Button>
        <Button size="icon" aria-label="Switch theme">
          x
        </Button>
      </>,
    );
    const sized = screen.getByRole("button", { name: "Default" }).className;
    expect(sized).toContain("h-9");
    expect(sized).toContain("px-4");
    expect(sized).not.toContain("h-10");
    expect(screen.getByRole("button", { name: "Small" }).className).toContain("h-8");
    const icon = screen.getByRole("button", { name: "Switch theme" }).className;
    expect(icon).toContain("size-9");
    expect(icon).not.toContain("w-10");
  });

  it("keeps the compliant focus ring and 4px radius of the shared button", () => {
    render(<Button variant="primary">Run</Button>);
    const button = screen.getByRole("button", { name: "Run" });
    expect(button.className).toContain("focus-ring");
    expect(button.className).toContain("rounded-md");
    expect(button.className).not.toMatch(/transition-all|outline-none/);
  });

  it("forwards native props, className and clicks", () => {
    const onClick = vi.fn();
    render(
      <Button variant="primary" aria-haspopup="dialog" type="submit" className="ml-4" onClick={onClick}>
        Fix and re-run
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Fix and re-run" });
    expect(button).toHaveAttribute("aria-haspopup", "dialog");
    expect(button).toHaveAttribute("type", "submit");
    expect(button.className).toContain("ml-4");
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("forwards disabled to the native button and never fires onClick", () => {
    const onClick = vi.fn();
    render(
      <Button disabled onClick={onClick}>
        Re-run
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Re-run" });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("keeps its label while loading, swaps the icon for a spinner and ignores clicks", () => {
    const onClick = vi.fn();
    const { container } = render(
      <Button loading icon={<span data-testid="icon">i</span>} onClick={onClick}>
        Export
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Export" });
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).not.toBeDisabled();
    expect(screen.queryByTestId("icon")).toBeNull();
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("lets a caller's own aria-disabled through when not loading", () => {
    render(<Button aria-disabled="true">Export</Button>);
    expect(screen.getByRole("button", { name: "Export" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "Export" })).not.toHaveAttribute("aria-busy");
  });

  it("requires a name on an icon-only button", () => {
    // @ts-expect-error an icon button without aria-label must not type-check
    render(<Button size="icon">x</Button>);
  });
});
