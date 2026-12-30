import { useEffect } from "react";
import { useBlocker, type Blocker, type Location } from "react-router-dom";

/**
 * Registers a browser `beforeunload` prompt whenever `isDirty` is true so
 * accidental reloads or tab closes warn before discarding unsaved edits.
 */
export function useUnsavedChangesGuard(isDirty: boolean): void {
  useEffect(() => {
    if (!isDirty) return;

    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Setting returnValue is required by Chromium-based browsers to show the native prompt.
      event.returnValue = "";
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [isDirty]);
}

export interface UseRouteLeaveGuardOptions {
  /** Whether the current view has unsaved edits. */
  readonly isDirty: boolean;
  /**
   * Optional predicate evaluated only when `isDirty` is true and the target
   * pathname or search string differs from the current location. Return
   * `false` to allow a specific transition without blocking (e.g. after an
   * in-page confirmation dialog already approved it).
   */
  readonly shouldBlock?: (
    currentLocation: Location,
    nextLocation: Location,
  ) => boolean;
  /**
   * Whether to also register the native `beforeunload` listener (default: true).
   * Pass `false` when a parent wrapper already calls `useUnsavedChangesGuard`.
   */
  readonly guardBeforeUnload?: boolean;
}

/**
 * Blocks React Router SPA transitions (links, programmatic `navigate`, command
 * palette, `g+key` shortcuts, and browser back/forward) whenever `isDirty` is
 * true and the destination pathname or search changes. Must be used inside a
 * React Router data router (`createBrowserRouter` / `createMemoryRouter`).
 */
export function useRouteLeaveGuard({
  isDirty,
  shouldBlock,
  guardBeforeUnload = true,
}: UseRouteLeaveGuardOptions): Blocker {
  useUnsavedChangesGuard(guardBeforeUnload && isDirty);

  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (!isDirty) return false;
    if (
      currentLocation.pathname === nextLocation.pathname &&
      currentLocation.search === nextLocation.search
    ) {
      return false;
    }
    return shouldBlock ? shouldBlock(currentLocation, nextLocation) : true;
  });

  useEffect(() => {
    if (!isDirty && blocker.state === "blocked") {
      blocker.reset();
    }
  }, [isDirty, blocker]);

  return blocker;
}
