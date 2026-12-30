import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import Scoreline from "../components/common/Scoreline";

describe("Scoreline", () => {
  it("reflows three-item bands to a 2-over-1 grid on mobile with fluid, truncated numerals", () => {
    render(
      <MemoryRouter>
        <Scoreline
          label="run summary"
          items={[
            { label: "Total runs", value: "42", to: "/runs" },
            { label: "Success rate", value: "85.7", unit: "%", to: "/runs" },
            { label: "Tokens (30d)", value: "123,456,789", to: "/models" },
          ]}
        />
      </MemoryRouter>,
    );

    const section = screen.getByRole("region", { name: "run summary" });
    expect(section.className).toContain("grid-cols-2");
    expect(section.className).toContain("sm:grid-cols-3");

    const cells = Array.from(section.children);
    expect(cells).toHaveLength(3);
    expect(cells[0]?.className).toContain("border-r");
    expect(cells[0]?.className).toContain("sm:border-r-0");
    expect(cells[2]?.className).toContain("col-span-2");
    expect(cells[2]?.className).toContain("sm:col-span-1");
    expect(cells[2]?.className).toContain("border-t");
    expect(cells[2]?.className).toContain("sm:border-t-0");

    const tokenValue = screen.getByText("123,456,789");
    expect(tokenValue.className).toContain("text-2xl");
    expect(tokenValue.className).toContain("sm:text-[32px]");
    expect(tokenValue.className).toContain("tabular-nums");
    expect(tokenValue.className).toContain("truncate");
  });

  it("keeps two-item bands side by side and four-item bands in a 2-to-4 column grid", () => {
    const { rerender } = render(
      <Scoreline
        label="two metrics"
        items={[
          { label: "Tokens", value: "1,024" },
          { label: "Steps done", value: "3/5" },
        ]}
      />,
    );

    const twoSection = screen.getByRole("region", { name: "two metrics" });
    expect(twoSection.className).toContain("grid-cols-2");
    expect(twoSection.className).toContain("divide-x");
    expect(twoSection.children[1]?.className).not.toContain("col-span-2");

    rerender(
      <Scoreline
        label="four metrics"
        items={[
          { label: "Total runs", value: "10" },
          { label: "Passing", value: "8" },
          { label: "Failed", value: "2" },
          { label: "Avg duration", value: "1.4s" },
        ]}
      />,
    );

    const fourSection = screen.getByRole("region", { name: "four metrics" });
    expect(fourSection.className).toContain("grid-cols-2");
    expect(fourSection.className).toContain("sm:grid-cols-4");
  });
});
