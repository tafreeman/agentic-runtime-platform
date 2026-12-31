import { useCallback } from "react";
import { useNavigate } from "react-router-dom";

function hasInAppHistory(): boolean {
  if (typeof window === "undefined") return false;
  const state = window.history.state as { idx?: unknown } | null;
  return typeof state?.idx === "number" && state.idx > 0;
}

/**
 * Navigates back in browser history when React Router has a prior in-app entry
 * (`window.history.state?.idx > 0`), and falls back to `fallbackPath` when the
 * user landed directly on a deep link in a fresh tab.
 */
export function useSafeBack(fallbackPath: string): () => void {
  const navigate = useNavigate();

  return useCallback(() => {
    if (hasInAppHistory()) {
      navigate(-1);
    } else {
      navigate(fallbackPath);
    }
  }, [fallbackPath, navigate]);
}
