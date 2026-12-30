import { lazy, Suspense, useEffect, useMemo, useRef } from "react";
import {
  createBrowserRouter,
  Navigate,
  Outlet,
  RouterProvider,
  useLocation,
  type RouteObject,
} from "react-router-dom";
import Sidebar from "./components/layout/Sidebar";
import ConsoleHeader from "./components/layout/ConsoleHeader";
import { isWorkflowBuilderEnabled } from "./config/featureFlags";
import NotFoundPage from "./components/states/NotFoundPage";
import RouteErrorBoundary from "./components/states/RouteErrorBoundary";
import ApiOfflineBanner from "./components/states/ApiOfflineBanner";
import CliStrip from "./components/layout/CliStrip";
import CommandPalette from "./components/common/CommandPalette";
import { CliProvider, useCliRouteSync } from "./hooks/useCli";
import { useDocumentTitleSync } from "./hooks/useDocumentTitleSync";
import { useGoNav } from "./hooks/useGoNav";
import { Toaster } from "./components/ui/sonner";

const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const WorkflowsPage = lazy(() => import("./pages/WorkflowsPage"));
const WorkflowDetailPage = lazy(() => import("./pages/WorkflowDetailPage"));
const WorkflowEditorPage = lazy(() => import("./pages/WorkflowEditorPage"));
const RunDetailPage = lazy(() => import("./pages/RunDetailPage"));
const RunsPage = lazy(() => import("./pages/RunsPage"));
const LivePage = lazy(() => import("./pages/LivePage"));
const DatasetsPage = lazy(() => import("./pages/DatasetsPage"));
const EvaluationsPage = lazy(() => import("./pages/EvaluationsPage"));
const ModelFinderPage = lazy(() => import("./pages/ModelFinderPage"));
const PlaygroundPage = lazy(() => import("./pages/PlaygroundPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));

function RouteFallback() {
  return (
    <div className="mx-auto max-w-7xl p-5 sm:p-8 lg:p-10" aria-live="polite">
      <div className="h-3 w-28 animate-pulse bg-el-subtle" />
      <div className="mt-5 h-10 w-72 max-w-full animate-pulse bg-el-subtle" />
      <div className="mt-10 h-64 animate-pulse border border-el-divider-soft bg-el-surface" />
      <span className="sr-only">Loading page</span>
    </div>
  );
}

/**
 * Mounts the global `g`+key navigation sequence and keeps the CLI strip in
 * step with the route. Rendered as a child of {@link CliProvider} (inside the
 * router) because the strip's command is derived from the current path.
 */
function GoNav() {
  useGoNav();
  useCliRouteSync();
  useDocumentTitleSync();
  return null;
}

export function AppShell() {
  const location = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const lastPathname = useRef(location.pathname);

  // Move focus to the main region on client-side navigation so keyboard and
  // screen-reader users are told the content changed. Skip the initial load —
  // focus belongs wherever the browser placed it then. Comparing against the
  // last pathname (not a "first render" flag) keeps StrictMode's double
  // effect run from stealing focus on load, which made the skip link
  // unreachable as the first Tab stop in dev.
  useEffect(() => {
    if (lastPathname.current === location.pathname) return;
    lastPathname.current = location.pathname;
    mainRef.current?.focus();
  }, [location.pathname]);

  return (
    <CliProvider>
      <GoNav />
      <div className="el-app flex h-svh flex-col overflow-hidden">
        {/* Skip-to-main-content: visually hidden until focused via keyboard Tab */}
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-50 focus:rounded-md focus:border focus:border-el-divider focus:bg-el-raised focus:px-3 focus:py-2.5 focus:text-xs focus:text-el-ink focus-ring"
        >
          skip to main content
        </a>
        <ConsoleHeader />
        {/* The one shell-level "API unreachable" notice; pages don't add their own. */}
        <ApiOfflineBanner />
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <Sidebar />
          {/* tabIndex=-1: a programmatic focus target only (skip link and
              route-change focus above), never reachable by Tab — so no focus ring
              around the whole content region. */}
          <main
            ref={mainRef}
            id="main-content"
            className="min-w-0 flex-1 overflow-hidden pb-14 focus:outline-hidden md:pb-0"
            tabIndex={-1}
          >
            {/* The keyed boundary stays inside Suspense: a key around Suspense
                remounts it, and every navigation then shows the fallback instead
                of holding the current page until the next one is ready. */}
            <Suspense fallback={<RouteFallback />}>
              <RouteErrorBoundary key={location.pathname}>
                <Outlet />
              </RouteErrorBoundary>
            </Suspense>
          </main>
        </div>
        <CommandPalette />
        <CliStrip />
        <Toaster position="bottom-right" richColors closeButton />
      </div>
    </CliProvider>
  );
}

/**
 * Route tree for the data router (`createBrowserRouter` in production,
 * `createMemoryRouter` in tests) so router-level blockers (`useBlocker`) work
 * consistently across every navigation surface.
 */
export function createAppRoutes(
  workflowBuilderEnabled = isWorkflowBuilderEnabled(),
): RouteObject[] {
  return [
    {
      element: <AppShell />,
      children: [
        { path: "/", element: <DashboardPage /> },
        { path: "/workflows", element: <WorkflowsPage /> },
        { path: "/workflows/new", element: <WorkflowsPage defaultCreateOpen /> },
        ...(workflowBuilderEnabled
          ? [{ path: "/workflows/:name/edit", element: <WorkflowEditorPage /> }]
          : []),
        { path: "/workflows/:name", element: <WorkflowDetailPage /> },
        { path: "/datasets", element: <DatasetsPage /> },
        { path: "/evaluations", element: <EvaluationsPage /> },
        { path: "/models", element: <ModelFinderPage /> },
        { path: "/playground", element: <PlaygroundPage /> },
        { path: "/settings", element: <SettingsPage /> },
        { path: "/runs", element: <RunsPage /> },
        { path: "/runs/:filename", element: <RunDetailPage /> },
        // Bare /live resolves to the "latest" alias that LivePage handles.
        { path: "/live", element: <Navigate to="/live/latest" replace /> },
        { path: "/live/:runId", element: <LivePage /> },
        { path: "*", element: <NotFoundPage /> },
      ],
    },
  ];
}

export function createAppRouter() {
  return createBrowserRouter(createAppRoutes());
}

export default function App() {
  const router = useMemo(() => createAppRouter(), []);
  return <RouterProvider router={router} />;
}
