import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApprovalGate } from "../components/el/ApprovalGate";

describe("ApprovalGate ArgumentsList accessibility", () => {
  it("renders each argument value as a focusable labelled <dd> region inside <dl>", () => {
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

    const pathRegion = within(list).getByRole("region", {
      name: "path argument value",
    });
    const contentRegion = within(list).getByRole("region", {
      name: "content argument value",
    });

    for (const region of [pathRegion, contentRegion]) {
      expect(region.tagName).toBe("DD");
      expect(region).toHaveAttribute("tabindex", "0");
      expect(region.className).toContain("focus-ring-inset");
      expect(region.className).toContain("overflow-auto");
    }

    // Preserves <dt> pairing alongside each <dd>.
    const terms = list.querySelectorAll("dt");
    expect(Array.from(terms).map((el) => el.textContent)).toEqual(["path", "content"]);
  });
});
