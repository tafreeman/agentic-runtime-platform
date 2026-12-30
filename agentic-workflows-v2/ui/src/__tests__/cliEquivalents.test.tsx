import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import BTopBar from "../components/layout/BTopBar";
import CliStrip from "../components/layout/CliStrip";
import { CliProvider, cliForPath, useCli, useCliRouteSync } from "../hooks/useCli";

// The real CLI (agentic_v2/cli/main.py) has: run, compare, orchestrate,
// resume, list <workflows|agents|tools|adapters>, validate, serve, version.
const REAL_SUBCOMMANDS = /^agentic (run|compare|orchestrate|resume|list|validate|serve|version)\b/;

describe("cliForPath", () => {
  it("maps only routes with a real CLI counterpart", () => {
    expect(cliForPath("/workflows")).toBe("agentic list workflows");
    expect(cliForPath("/workflows/code_review")).toBe("agentic run code_review --dry-run");
    expect(cliForPath("/workflows/code_review/edit")).toBe("agentic validate code_review");
    for (const path of ["/", "/runs", "/runs/x.json", "/evaluations", "/datasets", "/models"]) {
      expect(cliForPath(path)).toBeNull();
    }
  });

  it("keeps the run command that started a live run, and nothing else", () => {
    expect(cliForPath("/live/abc", "agentic run code_review --input <inputs.json>")).toBe(
      "agentic run code_review --input <inputs.json>",
    );
    expect(cliForPath("/live/abc", "agentic run code_review --dry-run")).toBeNull();
    expect(cliForPath("/live/abc", "agentic list workflows")).toBeNull();
    expect(cliForPath("/live/latest")).toBeNull();
  });

  it("never produces an invented subcommand", () => {
    for (const path of ["/workflows", "/workflows/a", "/workflows/a/edit"]) {
      expect(cliForPath(path)).toMatch(REAL_SUBCOMMANDS);
    }
  });
});

function Harness({ initial }: { initial: string }) {
  return (
    <CliProvider>
      <MemoryRouter initialEntries={[initial]}>
        <Sync />
        <Nav />
        <CliStrip />
      </MemoryRouter>
    </CliProvider>
  );
}

function Sync() {
  useCliRouteSync();
  return null;
}

function Nav() {
  const navigate = useNavigate();
  const { setCli } = useCli();
  return (
    <>
      <button type="button" onClick={() => navigate("/workflows")}>
        to workflows
      </button>
      <button type="button" onClick={() => navigate("/runs")}>
        to runs
      </button>
      <button
        type="button"
        onClick={() => {
          setCli("agentic run code_review");
          navigate("/live/r1");
        }}
      >
        start run
      </button>
    </>
  );
}

describe("CliStrip", () => {
  it.each(["/", "/runs", "/models", "/evaluations", "/datasets"])(
    "collapses completely on %s with zero 'None for this view' text",
    (route) => {
      render(<Harness initial={route} />);
      expect(screen.queryByTestId("cli-strip")).toBeNull();
      expect(screen.queryByText(/None for this view/i)).toBeNull();
      expect(screen.queryByRole("button", { name: "Copy CLI command" })).toBeNull();
    },
  );

  it("follows the route, shows the 36px bar on CLI routes, and copies a real command", () => {
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    render(<Harness initial="/runs" />);
    expect(screen.queryByTestId("cli-strip")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "to workflows" }));
    const strip = screen.getByTestId("cli-strip");
    expect(strip.className).toContain("h-9");
    expect(strip).toHaveTextContent("agentic list workflows");

    fireEvent.click(screen.getByRole("button", { name: "Copy CLI command" }));
    expect(writeText).toHaveBeenCalledWith("agentic list workflows");
    expect(screen.getByRole("status")).toHaveTextContent("CLI command copied");

    fireEvent.click(screen.getByRole("button", { name: "to runs" }));
    expect(screen.queryByTestId("cli-strip")).toBeNull();
    expect(screen.queryByText(/None for this view/i)).toBeNull();
  });

  it("keeps the run command while watching the run it started", () => {
    render(<Harness initial="/workflows/code_review" />);
    const strip = screen.getByTestId("cli-strip");
    expect(strip.className).toContain("hidden");
    expect(strip.className).toContain("md:flex");
    expect(strip).toHaveTextContent(
      "agentic run code_review --dry-run",
    );
    fireEvent.click(screen.getByRole("button", { name: "start run" }));
    expect(screen.getByTestId("cli-strip")).toHaveTextContent("agentic run code_review");
    expect(screen.getByTestId("cli-strip")).not.toHaveTextContent("--dry-run");
  });
});

describe("BTopBar mobile CLI copy action", () => {
  it("renders a mobile-only copy button when a route sets a CLI command and copies it", () => {
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    render(
      <CliProvider>
        <MemoryRouter initialEntries={["/workflows/code_review"]}>
          <Sync />
          <BTopBar path="workflows/code_review" />
        </MemoryRouter>
      </CliProvider>,
    );

    const copyBtn = screen.getByTestId("topbar-cli-copy");
    expect(copyBtn.className).toContain("md:hidden");
    expect(copyBtn.className).toContain("after:-inset-2");
    expect(copyBtn).toHaveAttribute("aria-label", "Copy CLI command");
    expect(copyBtn).toHaveAttribute("title", "agentic run code_review --dry-run");

    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith("agentic run code_review --dry-run");
    expect(screen.getByRole("status")).toHaveTextContent("CLI command copied");
  });

  it("omits the mobile CLI copy button on routes without a CLI equivalent or when disabled", () => {
    const { unmount } = render(
      <CliProvider>
        <MemoryRouter initialEntries={["/"]}>
          <Sync />
          <BTopBar path="dashboard" />
        </MemoryRouter>
      </CliProvider>,
    );
    expect(screen.queryByTestId("topbar-cli-copy")).toBeNull();
    unmount();

    render(
      <CliProvider>
        <MemoryRouter initialEntries={["/workflows"]}>
          <Sync />
          <BTopBar path="workflows" showCliCopy={false} />
        </MemoryRouter>
      </CliProvider>,
    );
    expect(screen.queryByTestId("topbar-cli-copy")).toBeNull();
  });
});
