import { parse, stringify } from "yaml";
import type { RawDocument } from "./documentModel";

export type ParseWorkflowResult =
  | { ok: true; document: RawDocument }
  | { ok: false; error: string };

/**
 * Serialize a workflow document to YAML while preserving object key order,
 * matching server-side `render_workflow_document` (`sort_keys=False`).
 */
export function serializeWorkflowDocument(document: RawDocument): string {
  return stringify(document, { sortMapEntries: false });
}

/**
 * Parse raw YAML source into a workflow document mapping object.
 * Returns a descriptive error if the YAML has syntax errors or does not
 * evaluate to a plain mapping object.
 */
export function parseWorkflowSource(source: string): ParseWorkflowResult {
  try {
    const parsed: unknown = parse(source);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return {
        ok: false,
        error: "Workflow YAML must be a mapping object.",
      };
    }
    return { ok: true, document: parsed as RawDocument };
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    return {
      ok: false,
      error: `Invalid YAML syntax: ${detail}`,
    };
  }
}
