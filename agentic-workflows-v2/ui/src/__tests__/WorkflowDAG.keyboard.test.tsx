import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import WorkflowDAG from "../components/dag/WorkflowDAG";
import type { DAGEdge, DAGNode } from "../api/types";

class ResizeObserverMock {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeAll(() => {
  if (!("ResizeObserver" in globalThis)) {
    (globalThis as unknown as { ResizeObserver: typeof ResizeObserver }).ResizeObserver =
      ResizeObserverMock as unknown as typeof ResizeObserver;
  }
  const svgProto = SVGElement.prototype as SVGElement & {
    getBBox?: () => { x: number; y: number; width: number; height: number };
  };
  if (typeof svgProto.getBBox !== "function") {
    svgProto.getBBox = () => ({ x: 0, y: 0, width: 40, height: 14 });
  }
});

const NODES: DAGNode[] = [
  {
    id: "ingest",
    agent: "tier1_collector",
    description: "Collect inputs",
    depends_on: [],
    tier: "1",
  },
  {
    id: "review",
    agent: "tier2_reviewer",
    description: "Review inputs",
    depends_on: ["ingest"],
    tier: "2",
  },
];

const EDGES: DAGEdge[] = [
  {
    id: "ingest->review",
    source: "ingest",
    target: "review",
    label: "report",
  },
];

describe("WorkflowDAG keyboard edge selection", () => {
  it("renders focusable edges with descriptive aria-labels and activates them with Enter and Space", () => {
    const onEdgeClick = vi.fn();

    render(
      <div style={{ width: 800, height: 420 }}>
        <WorkflowDAG
          dagNodes={NODES}
          dagEdges={EDGES}
          onEdgeClick={onEdgeClick}
          showEdgeLabels
        />
      </div>
    );

    const edge = screen.getByTestId("rf__edge-ingest->review");
    expect(edge).toHaveAttribute("tabindex", "0");
    expect(edge).toHaveAttribute(
      "aria-label",
      "Edge from ingest to review (report)"
    );

    edge.focus();
    fireEvent.keyDown(edge, { key: "Enter" });
    expect(onEdgeClick).toHaveBeenCalledTimes(1);
    expect(onEdgeClick).toHaveBeenLastCalledWith("ingest->review");

    const spaceEvent = new KeyboardEvent("keydown", {
      key: " ",
      bubbles: true,
      cancelable: true,
    });
    edge.dispatchEvent(spaceEvent);
    expect(spaceEvent.defaultPrevented).toBe(true);
    expect(onEdgeClick).toHaveBeenCalledTimes(2);
    expect(onEdgeClick).toHaveBeenLastCalledWith("ingest->review");

    // Non-activation keys do not invoke onEdgeClick
    fireEvent.keyDown(edge, { key: "Tab" });
    expect(onEdgeClick).toHaveBeenCalledTimes(2);
  });

  it("uses 'Edge from source to target' when no edge label is shown", () => {
    render(
      <div style={{ width: 800, height: 420 }}>
        <WorkflowDAG
          dagNodes={NODES}
          dagEdges={[{ source: "ingest", target: "review" }]}
          onEdgeClick={vi.fn()}
        />
      </div>
    );

    const edge = screen.getByTestId("rf__edge-ingest->review");
    expect(edge).toHaveAttribute("aria-label", "Edge from ingest to review");
  });
});
