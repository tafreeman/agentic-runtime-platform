import { act, fireEvent, render, screen } from "@testing-library/react";
import { createRef, useReducer, useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ProbeFilterToolbar from "../components/models/probe-list/ProbeFilterToolbar";
import { PackBuilder } from "../components/models/pack-builder/PackBuilder";
import {
  draftFromPack,
  draftReducer,
} from "../components/models/pack-builder/packDraft";
import { LiveAnnouncerProvider } from "../hooks/useLiveAnnouncer";
import RunsFilterBar from "../pages/runs/RunsFilterBar";
import type { TierModelInfo } from "../api/types";

function ProbeToolbarHarness() {
  const [search, setSearch] = useState("");
  const models = ["openai:gpt-4o", "openai:gpt-4o-mini", "anthropic:haiku"];
  const filteredCount = models.filter((m) =>
    m.toLowerCase().includes(search.toLowerCase())
  ).length;

  return (
    <LiveAnnouncerProvider>
      <ProbeFilterToolbar
        search={search}
        onSearchChange={setSearch}
        hasPriceLabels
        priceFilterActive={false}
        onToggleFreeOnly={() => {}}
        filteredCount={filteredCount}
        totalCount={models.length}
      />
    </LiveAnnouncerProvider>
  );
}

function RunsFilterHarness() {
  const [query, setQuery] = useState("");
  const inputRef = createRef<HTMLInputElement>();
  const runs = ["review-1", "review-2", "deploy-1"];
  const filteredCount = runs.filter((r) => r.includes(query)).length;

  return (
    <MemoryRouter>
      <LiveAnnouncerProvider>
        <RunsFilterBar
          runs={[]}
          counts={{ success: 0, failed: 0, running: 0 }}
          filter="all"
          onFilterChange={() => {}}
          workflowFilter="all"
          onWorkflowFilterChange={() => {}}
          workflowNames={[]}
          liveTail={false}
          onLiveTailChange={() => {}}
          apiDown={false}
          query={query}
          onQueryChange={setQuery}
          filteredCount={filteredCount}
          inputRef={inputRef}
        />
      </LiveAnnouncerProvider>
    </MemoryRouter>
  );
}

function PackBuilderHarness() {
  const models: TierModelInfo[] = [
    {
      id: "openai:gpt-4o",
      provider: "openai",
      capabilities: ["tools"],
      capability_overridden: false,
    },
    {
      id: "anthropic:haiku",
      provider: "anthropic",
      capabilities: ["tools"],
      capability_overridden: false,
    },
  ];
  const [draft, dispatch] = useReducer(
    draftReducer,
    draftFromPack({
      tier_chains: { "1": ["anthropic:haiku"], "2": ["openai:gpt-4o"] },
      capability_requirements: {},
      allowed_providers: [],
      judge_model: null,
    })
  );

  return (
    <LiveAnnouncerProvider>
      <PackBuilder
        draft={draft}
        dispatch={dispatch}
        models={models}
        tiers={["1", "2"]}
        knownCapabilities={["tools"]}
      />
    </LiveAnnouncerProvider>
  );
}

describe("Live announcer integration across dynamic status components", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("debounces rapid typing in ProbeFilterToolbar into a single polite announcement", () => {
    render(<ProbeToolbarHarness />);
    const input = screen.getByTestId("catalog-search");
    const polite = screen.getByTestId("live-announcer-polite");

    // No announcement on initial mount
    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "o" } });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "open" } });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "openai:gpt-4o-mini" } });
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(polite).toHaveTextContent("Showing 1 of 3 models");
  });

  it("debounces rapid typing in RunsFilterBar into a single polite announcement", () => {
    render(<RunsFilterHarness />);
    const input = screen.getByLabelText("Search runs by workflow name or run ID");
    const polite = screen.getByTestId("live-announcer-polite");

    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "r" } });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "review" } });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(polite).toHaveTextContent("");

    fireEvent.change(input, { target: { value: "review-1" } });
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(polite).toHaveTextContent("1 match");
  });

  it("announces PackBuilder provider validation warnings assertively", () => {
    render(<PackBuilderHarness />);
    const assertive = screen.getByTestId("live-announcer-assertive");
    expect(assertive).toHaveTextContent("");

    // Restrict allowed providers to anthropic only -> openai:gpt-4o becomes blocked
    fireEvent.click(screen.getByRole("button", { name: "anthropic" }));
    expect(assertive).toHaveTextContent(
      "Validation will fail: openai:gpt-4o uses a provider outside the allowed set."
    );
  });
});
