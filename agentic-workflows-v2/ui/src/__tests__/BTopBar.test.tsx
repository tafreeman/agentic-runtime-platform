import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import BTopBar from "../components/layout/BTopBar";
import { CliProvider } from "../hooks/useCli";

function renderBar(path: string, initialEntry = "/") {
  return render(
    <CliProvider>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/runs" element={<div>runs index</div>} />
          <Route path="/workflows" element={<div>workflows index</div>} />
          <Route path="/live" element={<div>live index</div>} />
          <Route path="/evaluations" element={<div>evaluations index</div>} />
          <Route path="/models" element={<div>models index</div>} />
          <Route path="/datasets" element={<div>datasets index</div>} />
          <Route path="*" element={<BTopBar path={path} />} />
        </Routes>
      </MemoryRouter>
    </CliProvider>,
  );
}

describe("BTopBar breadcrumbs", () => {
  it.each([
    ["runs", "/runs", "runs/run-1.json", "runs index"],
    ["workflows", "/workflows", "workflows/code_review", "workflows index"],
    ["live", "/live", "live/run-abc", "live index"],
    ["evaluations", "/evaluations", "evaluations/run-1", "evaluations index"],
    ["models", "/models", "models/tier-1", "models index"],
    ["datasets", "/datasets", "datasets/sample", "datasets index"],
  ])(
    "links known ancestor segment %s to %s and marks the final segment with aria-current='page'",
    (ancestor, href, path, targetText) => {
      renderBar(path, `/nested/${path}`);

      const link = screen.getByRole("link", { name: ancestor });
      expect(link).toHaveAttribute("href", href);

      const finalSegment = path.split("/").pop()!;
      const current = screen.getByText(finalSegment);
      expect(current.tagName).toBe("SPAN");
      expect(current).toHaveAttribute("aria-current", "page");

      fireEvent.click(link);
      expect(screen.getByText(targetText)).toBeInTheDocument();
    },
  );

  it.each(["dashboard", "runs", "evaluations", "workflows", "model router"])(
    "keeps single-segment path '%s' as static text without redundant self-links",
    (singlePath) => {
      renderBar(singlePath, "/single");

      expect(screen.queryByRole("link")).not.toBeInTheDocument();
      const text = screen.getByText(singlePath);
      expect(text.tagName).toBe("SPAN");
      expect(text).toHaveAttribute("aria-current", "page");
    },
  );

  it("keeps unknown ancestor segments non-interactive", () => {
    renderBar("custom/item-1", "/custom/item-1");

    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("custom")).not.toHaveAttribute("aria-current");
    expect(screen.getByText("item-1")).toHaveAttribute("aria-current", "page");
  });
});
