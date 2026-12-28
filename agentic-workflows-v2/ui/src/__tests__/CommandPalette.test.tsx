import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import CommandPalette from "../components/common/CommandPalette";
import { CliProvider } from "../hooks/useCli";
import { getShortcutMode, setShortcutMode } from "../hooks/useShortcutMode";

function LocationEcho({ label }: { label: string }) {
  const { pathname, search } = useLocation();
  return (
    <div data-testid="route-echo">
      {label}:{pathname + search}
    </div>
  );
}

function renderPalette() {
  return render(
    <CliProvider>
      <MemoryRouter initialEntries={["/"]}>
        <button
          type="button"
          onClick={() =>
            globalThis.dispatchEvent(new CustomEvent("open-command-palette"))
          }
        >
          Open search
        </button>
        <main id="main-content" tabIndex={-1}>
          <Routes>
            <Route path="/" element={<div>home page</div>} />
            <Route path="/workflows" element={<div>workflows page</div>} />
            <Route path="/models" element={<LocationEcho label="models" />} />
            <Route path="/playground" element={<LocationEcho label="playground" />} />
            <Route path="/settings" element={<LocationEcho label="settings" />} />
          </Routes>
        </main>
        <CommandPalette />
      </MemoryRouter>
    </CliProvider>
  );
}

afterEach(() => {
  act(() => setShortcutMode("single"));
  localStorage.clear();
  vi.restoreAllMocks();
});

function openPalette() {
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
}

describe("CommandPalette", () => {
  it("stays closed until ctrl+k and opens as an accessible labelled dialog", () => {
    renderPalette();

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    openPalette();

    const dialog = screen.getByRole("dialog", { name: "Command palette" });
    expect(dialog).toHaveAccessibleDescription("Jump to a page or search commands.");
    expect(dialog).toHaveAttribute("aria-labelledby");
    expect(dialog).toHaveAttribute("aria-describedby");

    // All commands are pure navigation — the placeholder must not promise a
    // run/workflow search that does not exist.
    const input = screen.getByRole("combobox", { name: "Search commands" });
    expect(input).toHaveAttribute("placeholder", "jump to page… (g+key)");
    expect(input).toHaveFocus();
  });

  it("shows the platform's own shortcut in the search row", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
    renderPalette();
    openPalette();

    const hint = screen.getByTestId("palette-shortcut");
    expect(hint).toHaveAttribute("data-platform", "other");
    expect(hint).toHaveTextContent("CtrlK");
  });

  it("filters commands and navigates to the chosen page, moving focus to main", async () => {
    renderPalette();
    const trigger = screen.getByRole("button", { name: "Open search" });
    trigger.focus();
    fireEvent.click(trigger);

    fireEvent.change(screen.getByRole("combobox", { name: "Search commands" }), {
      target: { value: "workfl" },
    });
    fireEvent.click(screen.getByRole("option", { name: /Workflows/ }));

    expect(screen.getByText("workflows page")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(document.getElementById("main-content")).toHaveFocus();
    });
  });

  it("announces zero matches in a role=status region outside role=listbox", () => {
    renderPalette();
    openPalette();

    fireEvent.change(screen.getByRole("combobox", { name: "Search commands" }), {
      target: { value: "no-such-page" },
    });

    const listbox = screen.getByRole("listbox");
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent(/No commands match/);
    expect(listbox.contains(status)).toBe(false);
    expect(within(listbox).queryAllByRole("option")).toHaveLength(0);
  });

  it("exposes combobox ARIA attributes and updates aria-activedescendant on arrow navigation", async () => {
    renderPalette();
    openPalette();

    const input = screen.getByRole("combobox", { name: "Search commands" });
    const listbox = screen.getByRole("listbox");
    const options = screen.getAllByRole("option");

    expect(input).toHaveAttribute("aria-expanded", "true");
    expect(input).toHaveAttribute("aria-controls", listbox.id);

    // Every option has a unique id.
    const ids = options.map((option) => option.id);
    expect(ids.every(Boolean)).toBe(true);
    expect(new Set(ids).size).toBe(ids.length);

    const active = options.find((o) => o.getAttribute("aria-selected") === "true");
    expect(active).toBeDefined();
    await waitFor(() => {
      expect(input).toHaveAttribute("aria-activedescendant", active!.id);
    });
    // Selected-row rule: tint + 2px accent-strong rail, ink text (no vermilion text).
    expect(active?.className).toContain("rgb(var(--el-accent-strong))");
    expect(active?.className).toContain("text-el-ink");
    for (const option of options) {
      expect(option.className).not.toMatch(/\bb-(clay|bg2|text)/);
    }

    // ArrowDown moves aria-selected and updates aria-activedescendant.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    const second = screen.getAllByRole("option")[1];
    expect(second).toHaveAttribute("aria-selected", "true");
    await waitFor(() => {
      expect(input).toHaveAttribute("aria-activedescendant", second!.id);
    });
  });

  it("gives the visible close control a 36px target, uses a non-focusable overlay, and restores focus on close", async () => {
    renderPalette();
    const trigger = screen.getByRole("button", { name: "Open search" });
    trigger.focus();
    fireEvent.click(trigger);

    const closeButtons = screen.getAllByRole("button", { name: "Close command palette" });
    expect(closeButtons).toHaveLength(1);
    const visibleClose = closeButtons[0]!;
    expect(visibleClose.className).toContain("size-9");
    expect(visibleClose.className).toContain("focus-ring");

    // Backdrop overlay is not a focusable button.
    const overlay = document.querySelector('[data-slot="dialog-overlay"]');
    expect(overlay).toBeInTheDocument();
    expect(overlay?.tagName).not.toBe("BUTTON");

    fireEvent.click(visibleClose);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(trigger).toHaveFocus();
    });
  });

  it("restores focus to the triggering button when closed with Escape", async () => {
    renderPalette();
    const trigger = screen.getByRole("button", { name: "Open search" });
    trigger.focus();
    fireEvent.click(trigger);

    expect(screen.getByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(trigger).toHaveFocus();
    });
  });

  it("exposes shortcut mode commands and keeps Ctrl+K and Escape active when character shortcuts are off", () => {
    renderPalette();
    openPalette();

    fireEvent.change(screen.getByLabelText("Search commands"), {
      target: { value: "turn off character" },
    });
    fireEvent.click(
      screen.getByRole("option", { name: /Shortcuts: Turn off character shortcuts/ })
    );
    expect(getShortcutMode()).toBe("off");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Ctrl+K still opens the palette and Escape still closes it while shortcuts are off.
    openPalette();
    expect(screen.getByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Switching to modifier mode via the palette works too.
    openPalette();
    fireEvent.change(screen.getByLabelText("Search commands"), {
      target: { value: "Alt+Shift" },
    });
    fireEvent.click(
      screen.getByRole("option", { name: /Shortcuts: Modifier mode \(Alt\+Shift\)/ })
    );
    expect(getShortcutMode()).toBe("modifier");
  });

  it.each([
    ["Providers", /Settings: Providers/, "settings:/settings?tab=providers"],
    ["Hardware", /Settings: Hardware/, "settings:/settings?tab=hardware"],
    ["Playground", /Playground/, "playground:/playground"],
    ["Packs", /Packs/, "models:/models?tab=packs"],
    ["Tiers", /Tiers/, "models:/models?tab=tiers"],
  ])(
    "navigates directly when searching %s",
    (query, optionPattern, expectedRoute) => {
      renderPalette();
      openPalette();

      fireEvent.change(screen.getByRole("combobox", { name: "Search commands" }), {
        target: { value: query },
      });
      fireEvent.click(screen.getByRole("option", { name: optionPattern }));

      expect(screen.getByTestId("route-echo")).toHaveTextContent(expectedRoute);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    },
  );
});
