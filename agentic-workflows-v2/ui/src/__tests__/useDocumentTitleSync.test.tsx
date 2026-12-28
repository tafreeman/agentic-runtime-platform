import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import {
  APP_TITLE_SUFFIX,
  titleForRoute,
  useDocumentTitleSync,
} from "../hooks/useDocumentTitleSync";

describe("titleForRoute", () => {
  it("maps every primary route to a distinct, descriptive title", () => {
    expect(titleForRoute("/")).toBe(`Dashboard · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/workflows")).toBe(`Workflows · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/workflows/my-flow")).toBe(
      `Workflow my-flow · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/workflows/my-flow/edit")).toBe(
      `Edit workflow my-flow · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/datasets")).toBe(`Datasets · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/evaluations")).toBe(
      `Evaluations · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/models")).toBe(`Models · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/playground")).toBe(
      `Playground · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/playground", "?model=openai:gpt-4o")).toBe(
      `Playground · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/settings")).toBe(`Settings · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/settings", "?tab=providers")).toBe(
      `Settings · Providers · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/settings", "?tab=hardware")).toBe(
      `Settings · Hardware · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/settings", "?tab=unknown")).toBe(
      `Settings · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/runs")).toBe(`Runs · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/runs/run-42.json")).toBe(
      `Run run-42.json · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/live")).toBe(`Live run · ${APP_TITLE_SUFFIX}`);
    expect(titleForRoute("/live/latest")).toBe(
      `Live run · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/live/abc-123")).toBe(
      `Live run abc-123 · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/unknown/path")).toBe(
      `Page not found · ${APP_TITLE_SUFFIX}`,
    );
  });

  it("includes the active Model Router tab from the query string", () => {
    expect(titleForRoute("/models", "?tab=tiers")).toBe(
      `Models · Tiers · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/models", "?tab=packs")).toBe(
      `Models · Model packs · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/models", "?tab=finder")).toBe(
      `Models · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/models", "?tab=nonexistent")).toBe(
      `Models · ${APP_TITLE_SUFFIX}`,
    );
  });

  it("decodes URL-encoded segments, normalizes trailing slashes, and handles malformed encoding", () => {
    expect(titleForRoute("/workflows/code%20review/")).toBe(
      `Workflow code review · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/workflows/%E0%A4%A")).toBe(
      `Workflow %E0%A4%A · ${APP_TITLE_SUFFIX}`,
    );
    expect(titleForRoute("/evaluations/")).toBe(
      `Evaluations · ${APP_TITLE_SUFFIX}`,
    );
  });

  it("treats the workflow editor route as not found when the feature flag is off", () => {
    expect(
      titleForRoute("/workflows/my-flow/edit", "", {
        workflowBuilderEnabled: false,
      }),
    ).toBe(`Page not found · ${APP_TITLE_SUFFIX}`);
  });
});

function TitleSyncHarness({ initial }: { initial: string }) {
  return (
    <MemoryRouter initialEntries={[initial]}>
      <Sync />
      <Nav />
    </MemoryRouter>
  );
}

function Sync() {
  useDocumentTitleSync();
  return null;
}

function Nav() {
  const navigate = useNavigate();
  return (
    <>
      <button type="button" onClick={() => navigate("/evaluations")}>
        Go evaluations
      </button>
      <button type="button" onClick={() => navigate("/models?tab=packs")}>
        Go packs
      </button>
      <button type="button" onClick={() => navigate("/workflows/my-flow")}>
        Go workflow
      </button>
      <button type="button" onClick={() => navigate("/does-not-exist")}>
        Go 404
      </button>
    </>
  );
}

describe("useDocumentTitleSync", () => {
  const originalTitle = document.title;

  afterEach(() => {
    document.title = originalTitle;
  });

  it("updates document.title on mount and across client-side navigations", () => {
    render(<TitleSyncHarness initial="/" />);
    expect(document.title).toBe(`Dashboard · ${APP_TITLE_SUFFIX}`);

    fireEvent.click(screen.getByRole("button", { name: "Go evaluations" }));
    expect(document.title).toBe(`Evaluations · ${APP_TITLE_SUFFIX}`);

    fireEvent.click(screen.getByRole("button", { name: "Go packs" }));
    expect(document.title).toBe(`Models · Model packs · ${APP_TITLE_SUFFIX}`);

    fireEvent.click(screen.getByRole("button", { name: "Go workflow" }));
    expect(document.title).toBe(`Workflow my-flow · ${APP_TITLE_SUFFIX}`);

    fireEvent.click(screen.getByRole("button", { name: "Go 404" }));
    expect(document.title).toBe(`Page not found · ${APP_TITLE_SUFFIX}`);
  });
});
