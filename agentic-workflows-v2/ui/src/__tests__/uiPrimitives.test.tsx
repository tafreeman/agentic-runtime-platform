import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import BAsciiBar from "../components/common/BAsciiBar";
import BPill from "../components/common/BPill";
import { Button } from "../components/ui/button";
import { Checkbox } from "../components/ui/checkbox";
import { Input } from "../components/ui/input";
import { RadioGroup, RadioGroupItem } from "../components/ui/radio-group";
import { ScrollableRegion } from "../components/ui/scrollable-region";
import { Switch } from "../components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Textarea } from "../components/ui/textarea";

/** shadcn's 50%-tint ring (~2.4:1) and blanket outline suppression fail AA. */
const NON_COMPLIANT_FOCUS = /ring-ring\/|ring-3|outline-hidden|outline-none|transition-all/;

describe("UI primitives — focus, motion and geometry", () => {
  it("gives the button a full-strength focus ring and a 4px radius", () => {
    render(<Button>Run</Button>);
    const button = screen.getByRole("button", { name: "Run" });
    expect(button.className).toContain("focus-ring");
    expect(button.className).toContain("rounded-md");
    expect(button.className).not.toMatch(NON_COMPLIANT_FOCUS);
  });

  it.each(["xs", "sm", "icon-xs", "icon-sm"] as const)(
    "keeps the %s button compact but gives it a >=36px hit area",
    (size) => {
      render(
        <Button size={size} aria-label="compact">
          x
        </Button>,
      );
      const button = screen.getByRole("button", { name: "compact" });
      expect(button.className).toContain("relative");
      expect(button.className).toContain("after:min-h-9");
      expect(button.className).toContain("after:min-w-9");
    },
  );

  it("lets a caller position the button absolutely without losing the hit area", () => {
    render(
      <Button size="icon-sm" aria-label="close" className="absolute top-2 right-2">
        x
      </Button>,
    );
    const button = screen.getByRole("button", { name: "close" });
    expect(button.className).toContain("absolute");
    expect(button.className).not.toMatch(/\brelative\b/);
    expect(button.className).toContain("after:min-h-9");
  });

  it("uses the theme-flipping destructive foreground, not hardcoded white", () => {
    render(<Button variant="destructive">Delete</Button>);
    const button = screen.getByRole("button", { name: "Delete" });
    expect(button.className).toContain("text-destructive-foreground");
    expect(button.className).not.toContain("text-white");
  });

  it("gives text inputs, checkbox, switch and tabs a compliant focus ring", () => {
    render(
      <>
        <Input aria-label="name" />
        <Textarea aria-label="notes" />
        <Checkbox aria-label="agree" />
        <Switch aria-label="enabled" />
        <Tabs defaultValue="a">
          <TabsList>
            <TabsTrigger value="a">Alpha</TabsTrigger>
          </TabsList>
        </Tabs>
      </>,
    );
    for (const el of [
      screen.getByRole("textbox", { name: "name" }),
      screen.getByRole("textbox", { name: "notes" }),
      screen.getByRole("checkbox", { name: "agree" }),
      screen.getByRole("switch", { name: "enabled" }),
      screen.getByRole("tab", { name: "Alpha" }),
    ]) {
      expect(el.className).toMatch(/focus-ring/);
      expect(el.className).not.toMatch(NON_COMPLIANT_FOCUS);
    }
    // The active tab rail is state-bearing: accent-strong, not raw accent.
    expect(screen.getByRole("tab", { name: "Alpha" }).className).toContain(
      "data-[state=active]:border-el-accent-strong",
    );
  });

  it("supports the page variant on TabsList, TabsTrigger, and TabsContent", () => {
    render(
      <Tabs defaultValue="a">
        <TabsList variant="page" aria-label="Page sections">
          <TabsTrigger value="a" variant="page">
            Alpha
          </TabsTrigger>
        </TabsList>
        <TabsContent value="a" variant="page">
          Panel A
        </TabsContent>
      </Tabs>,
    );

    const tablist = screen.getByRole("tablist", { name: "Page sections" });
    expect(tablist).toHaveAttribute("data-variant", "page");
    expect(tablist.className).toContain("gap-6");
    expect(tablist.className).toContain("w-full");

    const tab = screen.getByRole("tab", { name: "Alpha" });
    expect(tab.className).toContain("pb-3");
    expect(tab.className).toContain("pt-4");
    expect(tab.className).toContain("data-[state=active]:border-el-accent-strong");

    const panel = screen.getByRole("tabpanel");
    expect(panel.className).toContain("overflow-y-auto");
    expect(panel.className).toContain("focus-ring-inset");
    expect(panel.className).toContain("data-[state=inactive]:hidden");
  });

  it("expands the checkbox and switch hit areas to at least 36px", () => {
    render(
      <>
        <Checkbox aria-label="agree" />
        <Switch aria-label="enabled" />
      </>,
    );
    expect(screen.getByRole("checkbox", { name: "agree" }).className).toContain(
      "after:-inset-2.5",
    );
    expect(screen.getByRole("switch", { name: "enabled" }).className).toContain(
      "after:-inset-3",
    );
  });

  it("gives RadioGroupItem and ScrollableRegion compliant focus rings and ARIA semantics", () => {
    render(
      <>
        <RadioGroup aria-label="Mode" defaultValue="a" loop>
          <RadioGroupItem value="a">Alpha</RadioGroupItem>
          <RadioGroupItem value="b">Beta</RadioGroupItem>
        </RadioGroup>
        <ScrollableRegion aria-label="Output log" className="max-h-32 overflow-auto">
          log line
        </ScrollableRegion>
        <dl>
          <dt>arg</dt>
          <dd className="m-0 min-w-0">
            <ScrollableRegion aria-label="arg value">
              arg body
            </ScrollableRegion>
          </dd>
        </dl>
      </>,
    );

    const group = screen.getByRole("radiogroup", { name: "Mode" });
    expect(group).toHaveAttribute("data-slot", "radio-group");

    const alpha = screen.getByRole("radio", { name: "Alpha" });
    const beta = screen.getByRole("radio", { name: "Beta" });
    expect(alpha).toHaveAttribute("aria-checked", "true");
    expect(alpha).toHaveAttribute("tabindex", "0");
    expect(beta).toHaveAttribute("aria-checked", "false");
    expect(beta).toHaveAttribute("tabindex", "-1");
    expect(alpha.className).toMatch(/focus-ring/);
    expect(alpha.className).not.toMatch(NON_COMPLIANT_FOCUS);

    const outputRegion = screen.getByRole("region", { name: "Output log" });
    expect(outputRegion.tagName).toBe("DIV");
    expect(outputRegion).toHaveAttribute("tabindex", "0");
    expect(outputRegion.className).toContain("focus-ring-inset");
    expect(outputRegion.className).not.toMatch(NON_COMPLIANT_FOCUS);

    const argRegion = screen.getByRole("region", { name: "arg value" });
    expect(argRegion.tagName).toBe("DIV");
    expect(argRegion.parentElement?.tagName).toBe("DD");
    expect(argRegion.parentElement).not.toHaveAttribute("role");
    expect(argRegion).toHaveAttribute("tabindex", "0");
    expect(argRegion.className).toContain("focus-ring-inset");
  });

  it("requires an accessible name on ScrollableRegion at compile time", () => {
    // @ts-expect-error ScrollableRegion must declare aria-label or aria-labelledby
    render(<ScrollableRegion>unnamed</ScrollableRegion>);
  });

  it('disallows as="dd" on ScrollableRegion at compile time', () => {
    // @ts-expect-error ScrollableRegion must not override native <dd> semantics with role="region"
    render(<ScrollableRegion as="dd" aria-label="arg value">arg body</ScrollableRegion>);
  });
});

describe("BPill / BAsciiBar", () => {
  it("renders status pills as 2px tags with el tokens and a text label", () => {
    render(<BPill tone="err">failed</BPill>);
    const pill = screen.getByText("failed");
    expect(pill.className).toContain("rounded-sm");
    expect(pill.className).toContain("text-el-danger");
    expect(pill.className).toContain("bg-el-danger-soft");
    expect(pill.className).toContain("text-micro");
    expect(pill.className).not.toMatch(/b-(red|line|text)/);
  });

  it("keeps the vermilion tone restrained to an outlined mark", () => {
    render(<BPill tone="clay">winner</BPill>);
    const pill = screen.getByText("winner");
    expect(pill.className).toContain("text-el-accent-strong");
    expect(pill.className).toContain("bg-transparent");
  });

  it("maps semantic bar colors to static el classes", () => {
    const { rerender } = render(<BAsciiBar value={0.5} color="danger" />);
    expect(screen.getByRole("progressbar").className).toContain("text-el-danger");
    rerender(<BAsciiBar value={0.5} color="info" />);
    expect(screen.getByRole("progressbar").className).toContain("text-el-info");
    rerender(<BAsciiBar value={0.5} />);
    const bar = screen.getByRole("progressbar");
    expect(bar.className).toContain("text-el-success");
    expect(bar.className).toContain("text-micro");
  });
});
