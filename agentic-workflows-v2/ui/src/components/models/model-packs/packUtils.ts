import { toast } from "sonner";
import type { ModelPack, ModelPackRef } from "../../../api/types";
import { describeApiError } from "../../../lib/apiErrors";
import { apiErrorMessage } from "../../common/apiErrorText";
import { draftFromPack } from "../pack-builder/packDraft";

export interface EditorState {
  name: string;
  description: string;
}

export const EMPTY_EDITOR: EditorState = { name: "", description: "" };

/** Tier keys the backend accepts (ui_settings.ModelPack validates 0..5). */
export const DEFAULT_TIERS = ["0", "1", "2", "3", "4", "5"];

export const EMPTY_DRAFT = draftFromPack({
  tier_chains: {},
  capability_requirements: {},
  allowed_providers: [],
  judge_model: null,
});

export function refKey(ref: ModelPackRef): string {
  return `${ref.id}@${ref.version}`;
}

export function editorFor(pack: ModelPack): EditorState {
  return { name: pack.name, description: pack.description };
}

export function sortedTiers(...groups: readonly (readonly string[])[]): string[] {
  return [...new Set(groups.flat())].sort((a, b) => Number(a) - Number(b));
}

/**
 * Failure toast. API errors get the shared human-readable summary (with the
 * server's detail) and a recovery remedy; errors raised locally before any
 * request (e.g. "Pack is still used by …") keep their own message.
 */
export function toastFailure(error: unknown): void {
  const described = describeApiError(error);
  if (described.status === undefined && !described.unreachable) {
    toast.error(described.summary);
    return;
  }
  toast.error(apiErrorMessage(error), { description: described.remedy });
}

export function downloadJson(filename: string, value: unknown): void {
  const blob = new Blob([JSON.stringify(value, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
