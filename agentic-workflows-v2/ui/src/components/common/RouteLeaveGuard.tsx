import { useContext, useEffect, useRef } from "react";
import { UNSAFE_DataRouterContext, type Location } from "react-router-dom";
import {
  useRouteLeaveGuard,
  useUnsavedChangesGuard,
} from "../../hooks/useUnsavedChangesGuard";
import { UnsavedChangesDialog } from "./UnsavedChangesDialog";

export interface RouteLeaveGuardProps {
  /** Whether the current view has unsaved edits. */
  readonly isDirty: boolean;
  /** Dialog title (defaults to UnsavedChangesDialog default). */
  readonly title?: string;
  /** Description shown inside UnsavedChangesDialog when navigation is blocked. */
  readonly description: string;
  /** Confirm button label (defaults to "Discard and leave"). */
  readonly confirmLabel?: string;
  /** Cancel button label (defaults to "Keep editing"). */
  readonly cancelLabel?: string;
  /**
   * Optional predicate evaluated when `isDirty` is true and the destination
   * pathname or search changes. Return `false` to bypass blocking for an
   * already-confirmed transition.
   */
  readonly shouldBlock?: (
    currentLocation: Location,
    nextLocation: Location,
  ) => boolean;
}

function DataRouterLeaveBlocker({
  isDirty,
  title,
  description,
  confirmLabel = "Discard and leave",
  cancelLabel,
  shouldBlock,
}: RouteLeaveGuardProps) {
  const blocker = useRouteLeaveGuard({
    isDirty,
    shouldBlock,
    guardBeforeUnload: false,
  });
  // Radix AlertDialogAction fires onClick (onConfirm) AND closes the dialog
  // via onOpenChange(false) in the same interaction; avoid calling
  // blocker.reset() when the close is caused by a confirmed proceed.
  const proceedingRef = useRef(false);

  useEffect(() => {
    if (blocker.state === "blocked") {
      proceedingRef.current = false;
    }
  }, [blocker.state]);

  return (
    <UnsavedChangesDialog
      open={blocker.state === "blocked"}
      onOpenChange={(open) => {
        if (!open) {
          if (proceedingRef.current) {
            proceedingRef.current = false;
            return;
          }
          if (blocker.state === "blocked") {
            blocker.reset();
          }
        }
      }}
      title={title}
      description={description}
      confirmLabel={confirmLabel}
      cancelLabel={cancelLabel}
      onConfirm={() => {
        if (blocker.state === "blocked") {
          proceedingRef.current = true;
          blocker.proceed();
        }
      }}
    />
  );
}

/**
 * Guards both native `beforeunload` reloads and React Router SPA transitions
 * (when mounted inside a data router). In isolated component tests rendered
 * without a data router, falls back cleanly to `beforeunload` only.
 */
export function RouteLeaveGuard(props: RouteLeaveGuardProps) {
  const dataRouterContext = useContext(UNSAFE_DataRouterContext);
  useUnsavedChangesGuard(props.isDirty);

  if (!dataRouterContext) {
    return null;
  }

  return <DataRouterLeaveBlocker {...props} />;
}
