import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import Sidebar from "../components/layout/Sidebar";
import { CliProvider, useCliRouteSync } from "../hooks/useCli";

// The footer engine-status dot polls /health via react-query; keep it
// deterministic so the dot/label state is fixed in tests.
const mockHealthCheck = vi.fn().mockResolvedValue({ status: "ok", version: "0.1.0" });
vi.mock("../api/client", () => ({
  healthCheck: () => mockHealthCheck(),
}));

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  vi.restoreAllMocks();
});

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

function renderSidebar(initialEntry: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Sidebar />
        <LocationProbe />
        <Routes>
          <Route path="*" element={<main id="main-content" tabIndex={-1} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

// Sentence-case navigation labels (design system §6.3), no ordinal prefixes.
const ALL_DESTINATIONS = [
  ["Dashboard", "/"],
  ["Live execution", "/live/latest"],
  ["Runs", "/runs"],
  ["Workflows", "/workflows"],
  ["Evaluations", "/evaluations"],
  ["Datasets", "/datasets"],
  ["Model router", "/models"],
  ["Playground", "/playground"],
  ["Settings", "/settings"],
] as const;

describe("Sidebar", () => {
  it("renders the main navigation links by stable test id", () => {
    renderSidebar("/workflows");

    // Routes are addressed by their preserved data-testid; visible labels are
    // sentence-case names with an icon (no decorative 01–07 ordinals). Hrefs
    // must remain unchanged.
    expect(screen.getByTestId("nav-dashboard")).toHaveAttribute("href", "/");
    expect(screen.getByTestId("nav-workflows")).toHaveAttribute(
      "href",
      "/workflows"
    );
    expect(screen.getByTestId("nav-datasets")).toHaveAttribute(
      "href",
      "/datasets"
    );
    expect(screen.getByTestId("nav-evals")).toHaveAttribute(
      "href",
      "/evaluations"
    );
    expect(screen.getByTestId("nav-live")).toHaveAttribute(
      "href",
      "/live/latest"
    );
    expect(screen.getByTestId("nav-runs")).toHaveAttribute("href", "/runs");
    expect(screen.getByTestId("nav-models")).toHaveAttribute("href", "/models");
    expect(screen.getByTestId("nav-playground")).toHaveAttribute(
      "href",
      "/playground"
    );
    expect(screen.getByTestId("nav-settings")).toHaveAttribute(
      "href",
      "/settings"
    );
  });

  it("lists nine destinations including Model router, Playground, and Settings", () => {
    renderSidebar("/");

    const primary = screen.getByRole("navigation", { name: "Primary" });
    const links = within(primary).getAllByRole("link");
    expect(links).toHaveLength(9);
    expect(screen.getByTestId("nav-playground")).toBeInTheDocument();
    expect(screen.getByTestId("nav-settings")).toBeInTheDocument();
    expect(within(primary).queryByText(/providers & tiers/i)).not.toBeInTheDocument();
  });

  it("does not repeat the brand (it lives once, in the header)", () => {
    renderSidebar("/");
    expect(screen.queryByText("Evidence")).not.toBeInTheDocument();
    expect(screen.queryByText(/LEDGER/)).not.toBeInTheDocument();
  });

  it("marks the current destination with aria-current and a rule, not a capsule", () => {
    renderSidebar("/runs");

    const runs = screen.getByTestId("nav-runs");
    expect(runs).toHaveAttribute("aria-current", "page");
    expect(runs.className).not.toMatch(/accent-soft|b-clay/);
    expect(runs.querySelector(".bg-el-accent-strong")).not.toBeNull();
    expect(screen.getByTestId("nav-dashboard")).not.toHaveAttribute("aria-current");
  });

  it("keeps model router active for any /models URL, including tabbed views", () => {
    renderSidebar("/models?tab=tiers");
    expect(screen.getByTestId("nav-models")).toHaveAttribute("aria-current", "page");
  });

  it("marks Playground and Settings active for their respective routes", () => {
    const { unmount } = renderSidebar("/playground?model=openai:gpt-4o");
    expect(screen.getByTestId("nav-playground")).toHaveAttribute("aria-current", "page");
    unmount();

    renderSidebar("/settings?tab=hardware");
    expect(screen.getByTestId("nav-settings")).toHaveAttribute("aria-current", "page");
  });

  it("keeps live execution active for a concrete run id, not only the alias", () => {
    renderSidebar("/live/run-123");
    expect(screen.getByTestId("nav-live")).toHaveAttribute("aria-current", "page");
  });

  it("uses the shared focus ring instead of suppressing outlines", () => {
    renderSidebar("/");
    const link = screen.getByTestId("nav-runs");
    expect(link.className).toContain("focus-ring-inset");
    expect(link.className).not.toMatch(/outline-hidden|outline-none/);
    for (const button of [
      screen.getByRole("button", { name: /theme/i }),
      screen.getByRole("button", { name: /collapse sidebar/i }),
    ]) {
      expect(button.className).toContain("focus-ring");
      expect(button.className).not.toMatch(/outline-hidden|outline-none/);
    }
  });

  it("reflects and toggles between the dark and paper themes only", () => {
    renderSidebar("/");

    // Warm paper is the product default; dark is a secondary preference.
    const toggle = screen.getByRole("button", { name: /theme/i });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(toggle).toHaveAccessibleName(/paper theme/i);

    // Toggling switches to warm charcoal and marks paper inactive.
    fireEvent.click(toggle);
    const darkToggle = screen.getByRole("button", { name: /theme/i });
    expect(darkToggle).toHaveAttribute("aria-pressed", "false");
    expect(darkToggle).toHaveAccessibleName(/dark theme/i);
  });

  it("collapses and expands via the collapse control", () => {
    renderSidebar("/");

    const collapse = screen.getByRole("button", { name: /collapse sidebar/i });
    expect(collapse).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(collapse);
    const expand = screen.getByRole("button", { name: /expand sidebar/i });
    expect(expand).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps accessible names for nav links and the theme toggle when collapsed", () => {
    renderSidebar("/");
    fireEvent.click(screen.getByRole("button", { name: /collapse sidebar/i }));

    expect(screen.getByTestId("nav-models")).toHaveAccessibleName(/model router/i);
    expect(screen.getByRole("button", { name: /theme/i })).toHaveAccessibleName(
      /paper theme/i
    );
  });

  it("does not duplicate backend engine or no-LLM status rows in the sidebar footer", async () => {
    mockHealthCheck.mockResolvedValueOnce({
      status: "ok",
      version: "0.1.0",
      no_llm_mode: true,
    });
    renderSidebar("/");

    await waitFor(() => {
      expect(mockHealthCheck).toHaveBeenCalled();
    });
    expect(screen.queryByText(/engine:/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/No-LLM mode/i)).not.toBeInTheDocument();
  });

  it("shows the palette shortcut as Ctrl K off Apple platforms", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
    renderSidebar("/");

    const hint = screen.getByTestId("palette-shortcut");
    expect(hint.tagName).toBe("KBD");
    expect(hint).toHaveAttribute("data-platform", "other");
    expect(hint).toHaveTextContent("CtrlK");
    expect(hint).not.toHaveTextContent("⌘");
  });

  it("shows the palette shortcut as ⌘K on Apple platforms", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    renderSidebar("/");

    const hint = screen.getByTestId("palette-shortcut");
    expect(hint).toHaveAttribute("data-platform", "apple");
    expect(hint).toHaveTextContent("⌘");
    expect(hint).not.toHaveTextContent("Ctrl");
  });

  it("updates the shortcuts legend and persists mode from the sidebar control", () => {
    renderSidebar("/");

    const legend = screen.getByTestId("sidebar-shortcuts-legend");
    expect(legend).toHaveTextContent("j k");
    expect(legend).toHaveTextContent("g+key");

    const control = screen.getByTestId("sidebar-shortcut-control");
    fireEvent.click(within(control).getByRole("radio", { name: "Alt+Shift" }));
    expect(legend).toHaveTextContent("Alt+Shift+J/K");
    expect(legend).toHaveTextContent("Alt+Shift+G");
    expect(localStorage.getItem("ui_shortcut_mode")).toBe("modifier");

    // Turning the switch off disables character shortcuts and updates the legend.
    fireEvent.click(within(control).getByRole("switch", { name: "Key shortcuts" }));
    expect(legend).toHaveTextContent("Character shortcuts off");
    expect(localStorage.getItem("ui_shortcut_mode")).toBe("off");

    // Turning the switch back on restores the previously active modifier mode.
    fireEvent.click(within(control).getByRole("switch", { name: "Key shortcuts" }));
    expect(localStorage.getItem("ui_shortcut_mode")).toBe("modifier");
  });

  it("keeps the shortcut control reachable with an accessible name when collapsed", () => {
    renderSidebar("/");
    fireEvent.click(screen.getByRole("button", { name: /collapse sidebar/i }));

    const collapsedBtn = screen.getByRole("button", { name: /key shortcuts: single keys/i });
    fireEvent.click(collapsedBtn);
    expect(
      screen.getByRole("button", { name: /key shortcuts: alt\+shift \+ key/i })
    ).toBeInTheDocument();
  });
});

describe("Sidebar mobile navigation", () => {
  function mobileNav() {
    return screen.getByRole("navigation", { name: "Mobile navigation" });
  }

  it("shows four primary destinations plus a labelled More control", () => {
    renderSidebar("/");

    const nav = mobileNav();
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/",
      "/live/latest",
      "/runs",
      "/workflows",
    ]);
    const more = within(nav).getByRole("button", { name: /more destinations/i });
    expect(more).toHaveTextContent(/more/i);
    expect(more).toHaveAttribute("aria-haspopup", "dialog");
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(more.className).toContain("min-h-11");
  });

  it("marks More as current when the route is only reachable through it", () => {
    renderSidebar("/datasets");

    const more = within(mobileNav()).getByTestId("mobile-nav-more");
    expect(more).toHaveAccessibleName("More destinations (current: Datasets)");
    expect(more.className).toContain("text-el-ink");
    expect(more.querySelector(".bg-el-accent-strong")).not.toBeNull();
    for (const link of within(mobileNav()).getAllByRole("link")) {
      expect(link).not.toHaveAttribute("aria-current");
    }
  });

  it("opens a sheet listing every destination with a 44px target", async () => {
    renderSidebar("/settings?tab=hardware");

    fireEvent.click(within(mobileNav()).getByRole("button", { name: /more destinations/i }));

    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    const sheetNav = within(dialog).getByRole("navigation", { name: "All destinations" });
    const links = within(sheetNav).getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual(
      ALL_DESTINATIONS.map(([label, href]) => [label, href])
    );
    // No decorative section numbers anywhere in the sheet.
    expect(sheetNav.textContent).not.toMatch(/0[1-9]/);
    for (const link of links) {
      expect(link.className).toContain("min-h-11");
    }
    expect(within(sheetNav).getByRole("link", { name: /settings/i })).toHaveAttribute(
      "aria-current",
      "page"
    );
    expect(within(dialog).getByRole("button", { name: "Close navigation" }).className).toContain(
      "size-11"
    );
  });

  it("restores focus to More when the sheet is dismissed", async () => {
    renderSidebar("/");

    const more = within(mobileNav()).getByRole("button", { name: /more destinations/i });
    more.focus();
    fireEvent.click(more);
    const dialog = await screen.findByRole("dialog", { name: "Go to" });

    fireEvent.keyDown(dialog, { key: "Escape" });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(more).toHaveFocus();
    });
  });

  it("navigates, closes the sheet, and moves focus to the main region", async () => {
    renderSidebar("/");

    fireEvent.click(within(mobileNav()).getByRole("button", { name: /more destinations/i }));
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    fireEvent.click(within(dialog).getByRole("link", { name: /evaluations/i }));

    expect(screen.getByTestId("location")).toHaveTextContent("/evaluations");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(document.getElementById("main-content")).toHaveFocus();
    });
  });

  it("syncs shortcut mode changes between MobileNav sheet and Sidebar", async () => {
    renderSidebar("/");

    fireEvent.click(within(mobileNav()).getByRole("button", { name: /more destinations/i }));
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    const mobileControl = within(dialog).getByTestId("mobile-shortcut-control");

    fireEvent.click(within(mobileControl).getByRole("radio", { name: "Off" }));
    expect(screen.getByTestId("sidebar-shortcuts-legend")).toHaveTextContent(
      "Character shortcuts off"
    );
    expect(localStorage.getItem("ui_shortcut_mode")).toBe("off");
  });

  it("stays anchored at bottom-0 on CLI routes and exposes a 44px CLI copy action in the More sheet", async () => {
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    function SyncCli() {
      useCliRouteSync();
      return null;
    }

    render(
      <QueryClientProvider client={queryClient}>
        <CliProvider>
          <MemoryRouter initialEntries={["/workflows/code_review/edit"]}>
            <SyncCli />
            <Sidebar />
          </MemoryRouter>
        </CliProvider>
      </QueryClientProvider>
    );

    const nav = mobileNav();
    expect(nav.className).toContain("bottom-0");
    expect(nav.className).not.toContain("bottom-9");

    fireEvent.click(within(nav).getByRole("button", { name: /more destinations/i }));
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    const cliSection = within(dialog).getByTestId("mobile-nav-cli");
    expect(cliSection).toHaveTextContent("agentic validate code_review");

    const copyBtn = within(cliSection).getByTestId("mobile-nav-cli-copy");
    expect(copyBtn.className).toContain("min-h-11");
    expect(copyBtn).toHaveAttribute("aria-label", "Copy CLI command");

    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith("agentic validate code_review");
    expect(within(cliSection).getByRole("status")).toHaveTextContent("CLI command copied");
  });
});
