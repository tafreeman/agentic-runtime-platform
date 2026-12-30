import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { isWorkflowBuilderEnabled } from "../config/featureFlags";

export const APP_TITLE_SUFFIX = "agentic Runtime Console";

const MODEL_TAB_LABELS: Record<string, string> = {
  tiers: "Tiers",
  packs: "Model packs",
};

const SETTINGS_TAB_LABELS: Record<string, string> = {
  providers: "Providers",
  hardware: "Hardware",
};

function safeDecode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

function withSuffix(pageTitle: string): string {
  return `${pageTitle} · ${APP_TITLE_SUFFIX}`;
}

export interface RouteTitleOptions {
  /** Whether the `/workflows/:name/edit` route is mounted. Defaults to `true`. */
  workflowBuilderEnabled?: boolean;
}

/**
 * Derive a descriptive `document.title` for any SPA route in `App.tsx`
 * (WCAG 2.2 SC 2.4.2 Page Titled).
 */
export function titleForRoute(
  pathname: string,
  search = "",
  options: RouteTitleOptions = {},
): string {
  const { workflowBuilderEnabled = true } = options;
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;

  if (normalized === "/") {
    return withSuffix("Dashboard");
  }
  if (normalized === "/workflows") {
    return withSuffix("Workflows");
  }
  if (normalized === "/workflows/new") {
    return withSuffix("New workflow");
  }

  const workflowEdit = /^\/workflows\/([^/]+)\/edit$/.exec(normalized);
  if (workflowEdit?.[1]) {
    if (!workflowBuilderEnabled) {
      return withSuffix("Page not found");
    }
    return withSuffix(`Edit workflow ${safeDecode(workflowEdit[1])}`);
  }

  const workflowDetail = /^\/workflows\/([^/]+)$/.exec(normalized);
  if (workflowDetail?.[1]) {
    return withSuffix(`Workflow ${safeDecode(workflowDetail[1])}`);
  }

  if (normalized === "/datasets") {
    return withSuffix("Datasets");
  }
  if (normalized === "/evaluations") {
    return withSuffix("Evaluations");
  }

  if (normalized === "/models") {
    const tab = new URLSearchParams(search).get("tab");
    const tabLabel = tab ? MODEL_TAB_LABELS[tab] : undefined;
    return withSuffix(tabLabel ? `Models · ${tabLabel}` : "Models");
  }
  if (normalized === "/playground") {
    return withSuffix("Playground");
  }
  if (normalized === "/settings") {
    const tab = new URLSearchParams(search).get("tab");
    const tabLabel = tab ? SETTINGS_TAB_LABELS[tab] : undefined;
    return withSuffix(tabLabel ? `Settings · ${tabLabel}` : "Settings");
  }

  if (normalized === "/runs") {
    return withSuffix("Runs");
  }
  const runDetail = /^\/runs\/([^/]+)$/.exec(normalized);
  if (runDetail?.[1]) {
    return withSuffix(`Run ${safeDecode(runDetail[1])}`);
  }

  if (normalized === "/live") {
    return withSuffix("Live run");
  }
  const liveDetail = /^\/live\/([^/]+)$/.exec(normalized);
  if (liveDetail?.[1]) {
    const runId = safeDecode(liveDetail[1]);
    return withSuffix(runId === "latest" ? "Live run" : `Live run ${runId}`);
  }

  return withSuffix("Page not found");
}

/**
 * Keeps `document.title` synchronized with the current route and query string.
 * Mount once inside the router (beside {@link useCliRouteSync} in `App.tsx`).
 */
export function useDocumentTitleSync(): void {
  const { pathname, search } = useLocation();
  const workflowBuilderEnabled = isWorkflowBuilderEnabled();

  useEffect(() => {
    document.title = titleForRoute(pathname, search, { workflowBuilderEnabled });
  }, [pathname, search, workflowBuilderEnabled]);
}
