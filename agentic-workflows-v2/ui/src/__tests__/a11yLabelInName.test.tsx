import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  expectLabelInName,
  findLabelInNameViolations,
} from "./a11yLabelInName";

describe("expectLabelInName (WCAG 2.2 SC 2.5.3)", () => {
  it("passes when buttons, links, and labeled inputs match or extend their visible text", () => {
    const { container } = render(
      <div>
        <a href="/">
          Evidence Ledger <span aria-hidden="true">▊</span>
        </a>
        <button type="button">Clear session</button>
        <button type="button" aria-label="Chat with llama3 in playground">
          chat
        </button>
        <button type="button" aria-label="Previous page">
          <svg aria-hidden="true" />
        </button>
        <label>
          <span>RAM (GB)</span>
          <input type="number" />
        </label>
        <label htmlFor="temp">Temperature</label>
        <input id="temp" type="number" />
      </div>,
    );

    expectLabelInName(container);
  });

  it("fails when a button aria-label omits visible text", () => {
    const { container } = render(
      <button type="button" aria-label="clear">
        Clear session
      </button>,
    );

    expect(findLabelInNameViolations(container)).toEqual([
      {
        selector: "button",
        visibleLabel: "Clear session",
        accessibleName: "clear",
      },
    ]);
    expect(() => expectLabelInName(container)).toThrow(/Clear session/);
  });

  it("fails when a link aria-label diverges from its visible text", () => {
    const { container } = render(
      <a href="/" aria-label="console home">
        Evidence Ledger
      </a>,
    );

    expect(() => expectLabelInName(container)).toThrow(/Evidence Ledger/);
  });

  it("fails when a labeled input aria-label drops its visible label text", () => {
    const { container } = render(
      <label>
        <span>CPU threads</span>
        <input
          type="number"
          data-testid="spec-cpu-cores"
          aria-label="Override logical CPU cores"
        />
      </label>,
    );

    expect(findLabelInNameViolations(container)).toEqual([
      {
        selector: 'input[data-testid="spec-cpu-cores"]',
        visibleLabel: "CPU threads",
        accessibleName: "Override logical CPU cores",
      },
    ]);
    expect(() => expectLabelInName(container)).toThrow(/CPU threads/);
  });
});
