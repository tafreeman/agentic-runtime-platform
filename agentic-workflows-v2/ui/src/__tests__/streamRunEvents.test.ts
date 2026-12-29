import { beforeEach, describe, expect, it, vi } from "vitest";
import { streamRunEvents } from "../api/client";
import type { StepReplayStreamEvent } from "../api/types";

/**
 * Minimal streaming Response stub supporting both string chunks and raw byte
 * chunks (to test UTF-8 decoder flushing across chunk boundaries) plus an
 * optional `releaseLock` spy.
 */
function makeStreamResponse(
  chunks: readonly (string | Uint8Array)[],
  options: { releaseLock?: () => void } = {},
): Response {
  const encoder = new TextEncoder();
  const pending = chunks.map((chunk) =>
    typeof chunk === "string" ? encoder.encode(chunk) : chunk,
  );
  let index = 0;
  const reader: {
    read: () => Promise<{ done: boolean; value: Uint8Array | undefined }>;
    releaseLock?: () => void;
  } = {
    read: () => {
      const value = pending[index];
      index += 1;
      return value === undefined
        ? Promise.resolve({ done: true, value: undefined })
        : Promise.resolve({ done: false, value });
    },
  };
  if (options.releaseLock) {
    reader.releaseLock = options.releaseLock;
  }
  return {
    ok: true,
    status: 200,
    body: { getReader: () => reader },
  } as unknown as Response;
}

async function collectRunEvents(
  runId = "run-123",
  signal?: AbortSignal,
): Promise<StepReplayStreamEvent[]> {
  const events: StepReplayStreamEvent[] = [];
  await streamRunEvents(runId, (event) => events.push(event), signal);
  return events;
}

describe("streamRunEvents", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("GETs /api/runs/{run_id}/stream and emits frames across chunk boundaries", async () => {
    const releaseLock = vi.fn();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      makeStreamResponse(
        [
          'data: {"type":"step_start","step":"build"}\n\ndata: {"type":"step_',
          'end","step":"build","status":"success"}\n\ndata: {"type":"workflow_end"}\n\n',
        ],
        { releaseLock },
      ),
    );

    const controller = new AbortController();
    const events = await collectRunEvents("run/with space", controller.signal);

    expect(events).toEqual([
      { type: "step_start", step: "build" },
      { type: "step_end", step: "build", status: "success" },
      { type: "workflow_end" },
    ]);
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://localhost:3000/api/runs/run%2Fwith%20space/stream",
      expect.objectContaining({
        headers: { Accept: "text/event-stream" },
        signal: controller.signal,
      }),
    );
    expect(releaseLock).toHaveBeenCalledTimes(1);
  });

  it("parses CRLF and CR framing including split CRLF across chunks and optional data: space", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      makeStreamResponse([
        'data: {"type":"step_start","step":"a"}\r\n\r\ndata:{"type":"step_end","step":"a"}\r',
        '\n\r\ndata:{"type":"workflow_end"}\r\r',
      ]),
    );

    const events = await collectRunEvents();

    expect(events).toEqual([
      { type: "step_start", step: "a" },
      { type: "step_end", step: "a" },
      { type: "workflow_end" },
    ]);
  });

  it("joins multi-line data: payloads within a single SSE frame", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      makeStreamResponse([
        'data: {"type":"step_end",\ndata: "step":"lint",\ndata:"status":"success"}\n\n',
      ]),
    );

    const events = await collectRunEvents();

    expect(events).toEqual([
      { type: "step_end", step: "lint", status: "success" },
    ]);
  });

  it("flushes trailing unterminated frames and incomplete UTF-8 decoder state at EOF", async () => {
    const encoder = new TextEncoder();
    // Split a 4-byte UTF-8 emoji ("🚀") across the last two chunks without a trailing \n\n.
    const fullBytes = encoder.encode(
      'data: {"type":"step_end","step":"deploy","raw_response":"🚀"}',
    );
    const emojiStart = fullBytes.indexOf(0xf0);
    const chunk1 = fullBytes.slice(0, emojiStart + 2);
    const chunk2 = fullBytes.slice(emojiStart + 2);

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      makeStreamResponse([chunk1, chunk2]),
    );

    const events = await collectRunEvents();

    expect(events).toEqual([
      { type: "step_end", step: "deploy", raw_response: "🚀" },
    ]);
  });

  it("silently drops malformed JSON frames without warning and ignores SSE comments", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      makeStreamResponse([
        ": keepalive\n\n",
        "data: {not valid json}\n\n",
        'data: {"type":"workflow_end"}\n\n',
      ]),
    );

    const events = await collectRunEvents();

    expect(events).toEqual([{ type: "workflow_end" }]);
    expect(warnSpy).not.toHaveBeenCalled();
  });

  it("falls back to res.text() when res.body is null using shared SSE framing", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      body: null,
      text: () =>
        Promise.resolve(
          [
            ": comment",
            "",
            'data: {"type":"step_start","step":"a"}',
            "",
            "data: {malformed}",
            "",
            'data:{"type":"step_end",',
            'data: "step":"a"}',
            "",
            'data: {"type":"workflow_end"}',
          ].join("\r\n"),
        ),
    } as unknown as Response);

    const events = await collectRunEvents();

    expect(events).toEqual([
      { type: "step_start", step: "a" },
      { type: "step_end", step: "a" },
      { type: "workflow_end" },
    ]);
    expect(warnSpy).not.toHaveBeenCalled();
  });

  it("releases reader lock in finally when reading rejects", async () => {
    const releaseLock = vi.fn();
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: () => Promise.reject(new Error("connection reset")),
          releaseLock,
        }),
      },
    } as unknown as Response);

    await expect(collectRunEvents()).rejects.toThrow("connection reset");
    expect(releaseLock).toHaveBeenCalledTimes(1);
  });

  it("rejects with the canonical API error shape on a non-OK response", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: false,
      status: 404,
      text: () => Promise.resolve("Run not found"),
    } as Response);

    await expect(collectRunEvents("missing-run")).rejects.toThrow(
      "API 404: Run not found",
    );
  });
});
