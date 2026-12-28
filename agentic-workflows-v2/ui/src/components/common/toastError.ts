import { toast } from "sonner";
import { describeApiError } from "../../lib/apiErrors";
import { apiErrorMessage } from "./apiErrorText";

/**
 * Failure toast. API errors get the shared human-readable summary (with the
 * server's detail) and a recovery remedy; errors raised locally before any
 * request keep their own message.
 */
export function toastFailure(error: unknown): void {
  const described = describeApiError(error);
  if (described.status === undefined && !described.unreachable) {
    toast.error(described.summary);
    return;
  }
  toast.error(apiErrorMessage(error), { description: described.remedy });
}
