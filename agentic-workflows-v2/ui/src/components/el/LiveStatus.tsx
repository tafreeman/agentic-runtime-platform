import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "@/lib/utils";

export type LiveStatusTone = "status" | "alert";

export interface LiveStatusProps
  extends Omit<HTMLAttributes<HTMLElement>, "role" | "aria-live" | "aria-atomic"> {
  /**
   * Announcement urgency:
   * - `"status"` (default): `role="status"` + `aria-live="polite"` for non-blocking updates.
   * - `"alert"`: `role="alert"` + `aria-live="assertive"` for errors and urgent warnings.
   */
  tone?: LiveStatusTone;
  /** Visually hide the region while keeping announcements available to screen readers. */
  srOnly?: boolean;
  /** Render as a block (`div`), inline (`span`), or paragraph (`p`). Defaults to `"div"`. */
  as?: "div" | "span" | "p";
  /** Announce the entire region on updates rather than partial text diffs. */
  atomic?: boolean;
  children?: ReactNode;
}

/**
 * Shared accessible live-region container (WCAG 2.2 SC 4.1.3).
 *
 * Mount this container unconditionally and toggle its inner content so NVDA,
 * JAWS, and Safari VoiceOver reliably announce dynamically injected messages.
 */
export function LiveStatus({
  tone = "status",
  srOnly = false,
  as: Tag = "div",
  atomic,
  className,
  children,
  ...rest
}: Readonly<LiveStatusProps>) {
  const isAlert = tone === "alert";
  return (
    <Tag
      role={isAlert ? "alert" : "status"}
      aria-live={isAlert ? "assertive" : "polite"}
      aria-atomic={atomic ? "true" : undefined}
      className={cn(srOnly && "sr-only", className)}
      {...rest}
    >
      {children}
    </Tag>
  );
}

export default LiveStatus;
