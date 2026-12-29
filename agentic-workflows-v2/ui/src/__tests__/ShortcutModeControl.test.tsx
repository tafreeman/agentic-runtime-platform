import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import ShortcutModeControl from "../components/layout/ShortcutModeControl";
import { getShortcutMode, setShortcutMode } from "../hooks/useShortcutMode";

afterEach(() => {
  act(() => setShortcutMode("single"));
  localStorage.clear();
});

describe("ShortcutModeControl keyboard accessibility", () => {
  it.each(["sidebar", "mobile"] as const)(
    "uses roving tabIndex and arrow-key navigation with wrap-around in the %s variant",
    async (variant) => {
      render(<ShortcutModeControl variant={variant} />);

      const group = screen.getByRole("radiogroup", {
        name: "Character shortcut mode",
      });
      const single = within(group).getByRole("radio", { name: "Single" });
      const modifier = within(group).getByRole("radio", { name: "Alt+Shift" });
      const off = within(group).getByRole("radio", { name: "Off" });

      // Only the checked radio is in the Tab order.
      expect(single).toHaveAttribute("aria-checked", "true");
      expect(single).toHaveAttribute("tabindex", "0");
      expect(modifier).toHaveAttribute("aria-checked", "false");
      expect(modifier).toHaveAttribute("tabindex", "-1");
      expect(off).toHaveAttribute("aria-checked", "false");
      expect(off).toHaveAttribute("tabindex", "-1");

      // ArrowRight moves forward and wraps from Off -> Single.
      act(() => single.focus());
      expect(single).toHaveFocus();

      fireEvent.keyDown(single, { key: "ArrowRight" });
      await waitFor(() => expect(modifier).toHaveFocus());
      expect(modifier).toHaveAttribute("aria-checked", "true");
      expect(modifier).toHaveAttribute("tabindex", "0");
      expect(single).toHaveAttribute("tabindex", "-1");
      expect(getShortcutMode()).toBe("modifier");
      expect(localStorage.getItem("ui_shortcut_mode")).toBe("modifier");

      fireEvent.keyDown(modifier, { key: "ArrowDown" });
      await waitFor(() => expect(off).toHaveFocus());
      expect(off).toHaveAttribute("aria-checked", "true");
      expect(off).toHaveAttribute("tabindex", "0");
      expect(modifier).toHaveAttribute("tabindex", "-1");
      expect(getShortcutMode()).toBe("off");

      fireEvent.keyDown(off, { key: "ArrowRight" });
      await waitFor(() => expect(single).toHaveFocus());
      expect(single).toHaveAttribute("aria-checked", "true");
      expect(single).toHaveAttribute("tabindex", "0");
      expect(off).toHaveAttribute("tabindex", "-1");
      expect(getShortcutMode()).toBe("single");

      // ArrowLeft and ArrowUp move in reverse order and wrap Single -> Off.
      fireEvent.keyDown(single, { key: "ArrowLeft" });
      await waitFor(() => expect(off).toHaveFocus());
      expect(off).toHaveAttribute("aria-checked", "true");
      expect(getShortcutMode()).toBe("off");

      fireEvent.keyDown(off, { key: "ArrowUp" });
      await waitFor(() => expect(modifier).toHaveFocus());
      expect(modifier).toHaveAttribute("aria-checked", "true");
      expect(getShortcutMode()).toBe("modifier");
    },
  );
});
