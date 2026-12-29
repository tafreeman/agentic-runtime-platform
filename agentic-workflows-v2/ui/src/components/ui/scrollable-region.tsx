import * as React from "react"

import { cn } from "@/lib/utils"

type ScrollableRegionElement = "div" | "dd" | "pre" | "section"

type AccessibleNameProps =
  | { "aria-label": string; "aria-labelledby"?: string }
  | { "aria-label"?: string; "aria-labelledby": string }

type ScrollableRegionProps<T extends ScrollableRegionElement = "div"> = {
  as?: T
} & AccessibleNameProps &
  Omit<React.ComponentProps<T>, "as" | "aria-label" | "aria-labelledby">

/**
 * Keyboard-focusable scrollable region (WCAG 2.2 SC 2.1.1, SC 2.4.7, SC 4.1.2).
 * Sets `role="region"`, `tabIndex={0}`, an accessible name (`aria-label` or
 * `aria-labelledby`), and `focus-ring-inset` so Chromium and WebKit users can
 * tab to overflow containers and scroll them with arrow keys or Page Up/Down.
 */
function ScrollableRegion<T extends ScrollableRegionElement = "div">({
  as,
  className,
  role = "region",
  tabIndex = 0,
  ...props
}: ScrollableRegionProps<T>) {
  const Component = (as ?? "div") as React.ElementType

  return (
    <Component
      data-slot="scrollable-region"
      role={role}
      tabIndex={tabIndex}
      className={cn("focus-ring-inset", className)}
      {...props}
    />
  )
}

export { ScrollableRegion }
export type { ScrollableRegionElement, ScrollableRegionProps }
