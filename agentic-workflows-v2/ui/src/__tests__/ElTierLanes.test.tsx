import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TierLanes, type LaneStep } from "../components/el/TierLanes";

const STEPS: readonly LaneStep[] = [
  {
    id: "plan",
    status: "passed",
    tier: 1,
    startMs: 0,
    durationMs: 1200,
    model: "gpt-4o-mini",
  },
  {
    id: "implement",
    status: "failed",
    tier: 2,
    startMs: 1200,
    durationMs: 2400,
    model: "claude-sonnet",
  },
];

describe("TierLanes ARIA structure", () => {
  it("keeps only role=listitem children directly inside role=list and exposes cascade text outside the list", () => {
    render(
      <TierLanes
        steps={STEPS}
        tiers={[1, 2, 3]}
        cascadeMs={1800}
        coldReason="No steps routed to T3"
      />,
    );

    const list = screen.getByRole("list");
    const directChildren = Array.from(list.children);
    expect(directChildren.length).toBeGreaterThan(0);
    for (const child of directChildren) {
      expect(child).toHaveAttribute("role", "listitem");
    }

    // Cascade timestamp is exposed in accessible text outside the list,
    // while the visual overlay line is aria-hidden.
    const accessibleCascade = screen.getByText(/Cascade at 1\.8 s/i, {
      selector: "p",
    });
    expect(accessibleCascade).toHaveClass("sr-only");
    expect(list.contains(accessibleCascade)).toBe(false);
  });
});
