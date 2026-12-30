import { useId, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { LiveStatus, type LiveStatusProps } from "./LiveStatus";

export interface FieldErrorControlProps {
  "aria-invalid"?: true;
  "aria-describedby"?: string;
}

export interface UseFieldErrorOptions {
  /** Existing `aria-describedby` token(s) to preserve alongside the error id. */
  describedBy?: string | null;
  /** Optional explicit id for the error element; defaults to a stable `useId()`. */
  id?: string;
}

export interface UseFieldErrorResult {
  /** Stable id to pass to `<FieldError id={errorId} ... />`. */
  errorId: string;
  /** True when a non-empty error message is active. */
  hasError: boolean;
  /** ARIA attributes to spread onto the associated form control. */
  controlProps: FieldErrorControlProps;
}

function mergeDescribedBy(
  existing: string | null | undefined,
  errorId: string,
  includeErrorId: boolean,
): string | undefined {
  const tokens: string[] = [];
  if (existing) {
    for (const token of existing.split(/\s+/)) {
      if (token && !tokens.includes(token)) {
        tokens.push(token);
      }
    }
  }
  if (includeErrorId && !tokens.includes(errorId)) {
    tokens.push(errorId);
  }
  return tokens.length > 0 ? tokens.join(" ") : undefined;
}

/**
 * Generates a stable error element id and ARIA control props (`aria-invalid`
 * and `aria-describedby`) for a form control paired with `<FieldError>`.
 *
 * Satisfies WCAG 2.2 SC 1.3.1, 3.3.1, and 4.1.2 (techniques ARIA21, ARIA1, G83).
 */
export function useFieldError(
  error: string | null | undefined,
  options?: UseFieldErrorOptions | string | null,
): UseFieldErrorResult {
  const generatedId = useId();
  const normalizedOptions: UseFieldErrorOptions =
    typeof options === "string" || options == null
      ? { describedBy: options ?? undefined }
      : options;
  const errorId = normalizedOptions.id ?? generatedId;
  const hasError = typeof error === "string" && error.trim().length > 0;

  const describedBy = mergeDescribedBy(
    normalizedOptions.describedBy,
    errorId,
    hasError,
  );

  const controlProps: FieldErrorControlProps = hasError
    ? {
        "aria-invalid": true,
        "aria-describedby": describedBy,
      }
    : describedBy
      ? { "aria-describedby": describedBy }
      : {};

  return { errorId, hasError, controlProps };
}

export interface FieldErrorProps
  extends Omit<LiveStatusProps, "tone" | "children"> {
  /** Plain error text to display. Ignored when `children` is provided. */
  message?: ReactNode;
  /** Optional rich error content (e.g., icon + text). */
  children?: ReactNode;
}

function hasRenderableContent(value: ReactNode): boolean {
  if (value == null || typeof value === "boolean") return false;
  if (typeof value === "string") return value.trim().length > 0;
  return true;
}

/**
 * Accessible inline validation error rendered through `LiveStatus`
 * (`tone="alert"`). Pair with `useFieldError` so the invalid control references
 * this element's `id` via `aria-describedby` and sets `aria-invalid="true"`.
 */
export function FieldError({
  message,
  children,
  as = "p",
  className,
  ...rest
}: Readonly<FieldErrorProps>) {
  const content = children !== undefined ? children : message;
  if (!hasRenderableContent(content)) {
    return null;
  }

  return (
    <LiveStatus
      tone="alert"
      as={as}
      className={cn("m-0 text-micro text-el-danger", className)}
      {...rest}
    >
      {content}
    </LiveStatus>
  );
}

export default FieldError;
