import { afterEach, describe, expect, it, vi } from "vitest";
import { bulkDeleteRuns } from "../api/client";

describe("bulk run actions", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("splits a selection larger than the server limit and adds up the results", async () => {
    const batches: string[][] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        const { filenames } = JSON.parse(String(init.body)) as {
          filenames: string[];
        };
        batches.push(filenames);
        return new Response(
          JSON.stringify({
            succeeded: filenames.map((id) => ({ id, status: "succeeded" })),
            skipped: [],
            failed: [],
            total: filenames.length,
            succeeded_count: filenames.length,
            skipped_count: 0,
            failed_count: 0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      })
    );
    const filenames = Array.from({ length: 450 }, (_, i) => `run-${i}.json`);

    const result = await bulkDeleteRuns(filenames);

    expect(batches.every((batch) => batch.length <= 200)).toBe(true);
    expect(batches.flat()).toEqual(filenames);
    expect(result.succeeded_count).toBe(filenames.length);
    expect(result.succeeded).toHaveLength(filenames.length);
  });
});
