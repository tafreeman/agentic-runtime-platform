import { useEffect } from "react";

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
