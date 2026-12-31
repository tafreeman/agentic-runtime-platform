import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApprovalGate } from "../components/el/ApprovalGate";

describe("ApprovalGate ArgumentsList accessibility", () => {
  it("renders each argument value as a focusable labelled region nested inside a native <dd>", () => {
    render(
      <ApprovalGate
        toolName="file_write"
        stepName="apply_patch"
        state="waiting"
        maskedArguments={{
          path: "src/app.py",
          content: Array.from({ length: 40 }, (_, i) => `line ${i + 1}`).join("\n"),
        }}
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const list = screen.getByTestId("approval-arguments");
    expect(list.tagName).toBe("DL");

    // Preserves native <dt> and <dd> semantics without overriding <dd> role.
    const terms = list.querySelectorAll("dt");
    expect(Array.from(terms).map((el) => el.textContent)).toEqual(["path", "content"]);

    const definitions = Array.from(list.querySelectorAll("dd"));
    expect(definitions).toHaveLength(2);
    for (const dd of definitions) {
      expect(dd).not.toHaveAttribute("role");
    }

    const expectedNames = ["path argument value", "content argument value"];
    definitions.forEach((dd, index) => {
      const region = within(dd).getByRole("region", {
        name: expectedNames[index],
      });
      expect(region.tagName).toBe("DIV");
      expect(region).toHaveAttribute("tabindex", "0");
      expect(region.className).toContain("focus-ring-inset");
      expect(region.className).toContain("overflow-auto");
    });
  });
});

describe("ApprovalGate submission states and inline errors", () => {
  it("renders denying state with Denying… on deny button, approveLabel intact, both disabled, and polite announcement", () => {
    render(
      <ApprovalGate
        toolName="shell_exec"
        state="denying"
        approveLabel="Review and approve"
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "denying");
    expect(within(gate).getByRole("status")).toHaveTextContent("Denying shell_exec");

    const denyBtn = within(gate).getByTestId("approval-deny-btn");
    const approveBtn = within(gate).getByTestId("approval-approve-btn");
    expect(denyBtn).toBeDisabled();
    expect(denyBtn).toHaveTextContent("Denying…");
    expect(approveBtn).toBeDisabled();
    expect(approveBtn).toHaveTextContent("Review and approve");
  });

  it("renders approving state with Approving… on approve button, Deny intact, both disabled, and polite announcement", () => {
    render(
      <ApprovalGate
        toolName="file_write"
        state="approving"
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "approving");
    expect(within(gate).getByRole("status")).toHaveTextContent("Approving file_write");

    const denyBtn = within(gate).getByTestId("approval-deny-btn");
    const approveBtn = within(gate).getByTestId("approval-approve-btn");
    expect(denyBtn).toBeDisabled();
    expect(denyBtn).toHaveTextContent("Deny");
    expect(approveBtn).toBeDisabled();
    expect(approveBtn).toHaveTextContent("Approving…");
  });

  it("renders InlineError inside the card with a working Retry button when error is present", () => {
    const onRetry = vi.fn();
    render(
      <ApprovalGate
        toolName="file_write"
        state="waiting"
        error={new Error("API 500: internal error")}
        errorMessage="Couldn't deny tool call."
        onRetry={onRetry}
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const gate = screen.getByTestId("approval-gate");
    const errBanner = within(gate).getByTestId("approval-error");
    expect(errBanner).toHaveAttribute("role", "alert");
    expect(errBanner).toHaveTextContent("Couldn't deny tool call.");
    expect(errBanner).toHaveTextContent(/internal error/i);

    fireEvent.click(within(errBanner).getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("ApprovalGate resolved states", () => {
  it("renders denied state with ✕ glyph, Denied label, and polite announcement", () => {
    render(
      <ApprovalGate
        toolName="shell_exec"
        state="denied"
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "denied");
    expect(within(gate).getByRole("status")).toHaveTextContent("Denied. shell_exec did not run.");
    expect(gate).toHaveTextContent("✕ Denied");
    expect(gate).toHaveTextContent("shell_exec did not run.");
    const glyph = gate.querySelector('[aria-hidden="true"]');
    expect(glyph).toHaveTextContent("✕");
  });

  it("renders timed_out state with ! glyph, Timed out label, and polite announcement", () => {
    render(
      <ApprovalGate
        toolName="file_write"
        state="timed_out"
        onApprove={vi.fn()}
        onDeny={vi.fn()}
      />,
    );

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "timed_out");
    expect(within(gate).getByRole("status")).toHaveTextContent(
      "Timed out. file_write did not run.",
    );
    expect(gate).toHaveTextContent("! Timed out");
    expect(gate).toHaveTextContent("file_write did not run.");
    const glyph = gate.querySelector('[aria-hidden="true"]');
    expect(glyph).toHaveTextContent("!");
  });
});
