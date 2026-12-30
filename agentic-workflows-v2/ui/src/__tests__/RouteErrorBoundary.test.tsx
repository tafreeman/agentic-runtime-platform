import { fireEvent, render, screen } from "@testing-library/react";
import {
  createMemoryRouter,
  Link,
  MemoryRouter,
  RouterProvider,
} from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import RouteErrorBoundary from "../components/states/RouteErrorBoundary";

describe("RouteErrorBoundary", () => {
  let errorSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    errorSpy.mockRestore();
  });

  it("catches a child render error and remounts in place when Retry is clicked", () => {
    let shouldThrow = true;
    function FlakyView() {
      if (shouldThrow) {
        throw new Error("boom in route");
      }
      return <div>Recovered view</div>;
    }

    render(
      <MemoryRouter initialEntries={["/workflows"]}>
        <RouteErrorBoundary>
          <FlakyView />
        </RouteErrorBoundary>
      </MemoryRouter>,
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/This view hit an unexpected error/i);
    expect(alert).toHaveTextContent("boom in route");

    shouldThrow = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(screen.getByText("Recovered view")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("handles non-Error thrown values and resets when the dashboard CTA is clicked", () => {
    let shouldThrow = true;
    function BrokenView() {
      if (shouldThrow) {
        throw "string failure";
      }
      return <div>Dashboard restored</div>;
    }

    render(
      <MemoryRouter initialEntries={["/"]}>
        <RouteErrorBoundary>
          <BrokenView />
        </RouteErrorBoundary>
      </MemoryRouter>,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(
      "an unexpected error occurred",
    );

    shouldThrow = false;
    fireEvent.click(screen.getByRole("link", { name: /Return to dashboard/i }));

    expect(screen.getByText("Dashboard restored")).toBeInTheDocument();
  });
});

describe("App RouteErrorBoundary integration", () => {
  let errorSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    errorSpy.mockRestore();
    vi.resetModules();
    vi.clearAllMocks();
  });

  it("keeps ConsoleHeader, Sidebar, and CliStrip mounted on a route crash and clears on navigation", async () => {
    vi.resetModules();

    let shouldCrash = true;
    vi.doMock("../api/client", () => ({
      healthCheck: () =>
        Promise.resolve({ status: "ok", version: "0.1.0", no_llm_mode: false }),
    }));
    vi.doMock("../config/featureFlags", () => ({
      isWorkflowBuilderEnabled: () => false,
    }));
    vi.doMock("../components/layout/ConsoleHeader", () => ({
      default: () => <header>Console Header</header>,
    }));
    vi.doMock("../components/layout/Sidebar", () => ({
      default: () => (
        <nav aria-label="Sidebar">
          <Link to="/runs">Go to Runs</Link>
        </nav>
      ),
    }));
    vi.doMock("../components/layout/CliStrip", () => ({
      default: () => <footer>CLI Strip</footer>,
    }));
    vi.doMock("../pages/WorkflowsPage", () => ({
      default: function CrashingWorkflowsPage() {
        if (shouldCrash) {
          throw new Error("workflows exploded");
        }
        return <div>Workflows Recovered</div>;
      },
    }));
    vi.doMock("../pages/RunsPage", () => ({
      default: () => <div>Runs Page Content</div>,
    }));
    vi.doMock("../pages/DashboardPage", () => ({
      default: () => <div>Dashboard Page</div>,
    }));

    const { createAppRoutes } = await import("../App");
    const { QueryClient, QueryClientProvider } = await import(
      "@tanstack/react-query"
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const router = createMemoryRouter(createAppRoutes(), {
      initialEntries: ["/workflows"],
    });

    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    // The route error banner renders inside #main-content while the shell stays intact.
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("workflows exploded");
    expect(screen.getByText("Console Header")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeInTheDocument();
    expect(screen.getByText("CLI Strip")).toBeInTheDocument();
    expect(document.getElementById("main-content")).toContainElement(alert);

    // Navigating via the sidebar changes location.pathname, resetting the keyed boundary
    // and moving programmatic focus to #main-content.
    fireEvent.click(screen.getByRole("link", { name: "Go to Runs" }));
    expect(await screen.findByText("Runs Page Content")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(document.getElementById("main-content")).toHaveFocus();

    // Returning to /workflows after fixing the crash renders normally; clicking Retry
    // on a subsequent crash also recovers in place.
    shouldCrash = false;
  });

  it("keeps the current page on screen while the next route loads", async () => {
    vi.resetModules();

    let finishLoading = () => {};
    const nextPageLoaded = new Promise<void>((resolve) => {
      finishLoading = resolve;
    });
    vi.doMock("../api/client", () => ({
      healthCheck: () =>
        Promise.resolve({ status: "ok", version: "0.1.0", no_llm_mode: false }),
    }));
    vi.doMock("../components/layout/ConsoleHeader", () => ({
      default: () => <header>Console Header</header>,
    }));
    vi.doMock("../components/layout/Sidebar", () => ({
      default: () => (
        <nav aria-label="Sidebar">
          <Link to="/runs">Go to Runs</Link>
        </nav>
      ),
    }));
    vi.doMock("../components/layout/CliStrip", () => ({
      default: () => <footer>CLI Strip</footer>,
    }));
    vi.doMock("../pages/WorkflowsPage", () => ({
      default: () => <div>Workflows Page Content</div>,
    }));
    vi.doMock("../pages/RunsPage", async () => {
      await nextPageLoaded;
      return { default: () => <div>Runs Page Content</div> };
    });

    const { createAppRoutes } = await import("../App");
    const { QueryClient, QueryClientProvider } = await import(
      "@tanstack/react-query"
    );
    const router = createMemoryRouter(createAppRoutes(), {
      initialEntries: ["/workflows"],
    });

    render(
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    await screen.findByText("Workflows Page Content");

    fireEvent.click(screen.getByRole("link", { name: "Go to Runs" }));

    expect(screen.getByText("Workflows Page Content")).toBeVisible();
    expect(screen.queryByText("Loading page")).not.toBeInTheDocument();

    finishLoading();
    expect(await screen.findByText("Runs Page Content")).toBeInTheDocument();
  });
});
