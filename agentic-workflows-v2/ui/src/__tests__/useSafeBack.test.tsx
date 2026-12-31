import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { useSafeBack } from "../hooks/useSafeBack";

function DetailHarness({ fallback }: { fallback: string }) {
  const goBack = useSafeBack(fallback);
  return (
    <div>
      <span>detail view</span>
      <button type="button" onClick={goBack}>
        Back
      </button>
    </div>
  );
}

function OriginHarness() {
  const navigate = useNavigate();
  return (
    <div>
      <span>origin view</span>
      <button type="button" onClick={() => navigate("/detail")}>
        Go detail
      </button>
    </div>
  );
}

describe("useSafeBack", () => {
  afterEach(() => {
    window.history.replaceState(null, "");
  });

  it("navigates to fallbackPath when window.history.state has no idx", () => {
    window.history.replaceState(null, "");

    render(
      <MemoryRouter initialEntries={["/detail"]}>
        <Routes>
          <Route path="/detail" element={<DetailHarness fallback="/runs" />} />
          <Route path="/runs" element={<div>runs fallback</div>} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByText("runs fallback")).toBeInTheDocument();
  });

  it("navigates to fallbackPath when window.history.state.idx is 0", () => {
    window.history.replaceState({ idx: 0 }, "");

    render(
      <MemoryRouter initialEntries={["/detail"]}>
        <Routes>
          <Route path="/detail" element={<DetailHarness fallback="/runs" />} />
          <Route path="/runs" element={<div>runs fallback</div>} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByText("runs fallback")).toBeInTheDocument();
  });

  it("calls navigate(-1) when window.history.state.idx > 0", () => {
    window.history.replaceState({ idx: 2 }, "");

    render(
      <MemoryRouter initialEntries={["/origin", "/detail"]} initialIndex={1}>
        <Routes>
          <Route path="/origin" element={<OriginHarness />} />
          <Route path="/detail" element={<DetailHarness fallback="/runs" />} />
          <Route path="/runs" element={<div>runs fallback</div>} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByText("origin view")).toBeInTheDocument();
  });
});
