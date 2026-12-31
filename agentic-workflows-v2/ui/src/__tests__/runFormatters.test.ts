import { describe, it, expect, vi, afterEach } from "vitest";
import {
  formatRelativeWhen,
  shortId,
  formatSeconds,
} from "../lib/runFormatters";
import { relativeWhen, shortRunId } from "../components/evaluations/SearchableRunPicker";

const BASE_NOW = new Date("2026-06-15T12:00:00.000Z").getTime();

function isoOffset(offsetMs: number): string {
  return new Date(BASE_NOW + offsetMs).toISOString();
}

describe("formatRelativeWhen", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("returns the fallback for missing or invalid timestamps", () => {
    expect(formatRelativeWhen(null, { now: BASE_NOW })).toBe("—");
    expect(formatRelativeWhen(undefined, { now: BASE_NOW })).toBe("—");
    expect(formatRelativeWhen("", { now: BASE_NOW })).toBe("—");
    expect(formatRelativeWhen("   ", { now: BASE_NOW })).toBe("—");
    expect(formatRelativeWhen("not-a-date", { now: BASE_NOW })).toBe("—");
  });

  it("supports a custom fallback for callers that omit missing/invalid ages", () => {
    expect(formatRelativeWhen(null, { fallback: "", now: BASE_NOW })).toBe("");
    expect(formatRelativeWhen(undefined, { fallback: "", now: BASE_NOW })).toBe("");
    expect(formatRelativeWhen("invalid", { fallback: "", now: BASE_NOW })).toBe("");
  });

  it("clamps negative clock skew (future timestamps) to 'just now'", () => {
    expect(formatRelativeWhen(isoOffset(1_000), { now: BASE_NOW })).toBe("just now");
    expect(formatRelativeWhen(isoOffset(12_000), { now: BASE_NOW })).toBe("just now");
    expect(formatRelativeWhen(isoOffset(3_600_000), { now: BASE_NOW })).toBe("just now");
  });

  it("returns 'just now' for elapsed times under 5 seconds", () => {
    expect(formatRelativeWhen(isoOffset(0), { now: BASE_NOW })).toBe("just now");
    expect(formatRelativeWhen(isoOffset(-4_999), { now: BASE_NOW })).toBe("just now");
  });

  it("formats seconds, minutes, hours, and days across bucket boundaries", () => {
    expect(formatRelativeWhen(isoOffset(-5_000), { now: BASE_NOW })).toBe("5s ago");
    expect(formatRelativeWhen(isoOffset(-59_999), { now: BASE_NOW })).toBe("59s ago");
    expect(formatRelativeWhen(isoOffset(-60_000), { now: BASE_NOW })).toBe("1m ago");
    expect(formatRelativeWhen(isoOffset(-3_599_999), { now: BASE_NOW })).toBe("59m ago");
    expect(formatRelativeWhen(isoOffset(-3_600_000), { now: BASE_NOW })).toBe("1h ago");
    expect(formatRelativeWhen(isoOffset(-86_399_999), { now: BASE_NOW })).toBe("23h ago");
    expect(formatRelativeWhen(isoOffset(-86_400_000), { now: BASE_NOW })).toBe("1d ago");
    expect(formatRelativeWhen(isoOffset(-172_800_000), { now: BASE_NOW })).toBe("2d ago");
  });

  it("defaults to Date.now() when options.now is omitted", () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE_NOW);
    expect(formatRelativeWhen(isoOffset(-30_000))).toBe("30s ago");
    expect(relativeWhen(isoOffset(-2_000))).toBe("just now");
  });

  it("keeps SearchableRunPicker's re-exported relativeWhen aligned with formatRelativeWhen", () => {
    expect(relativeWhen).toBe(formatRelativeWhen);
  });
});

describe("shortId", () => {
  it("splits run_id on '-', '_', and '/' and takes up to 10 chars from the final segment", () => {
    expect(shortId({ run_id: "run-1", filename: "run-1.json" })).toBe("1");
    expect(shortId({ run_id: "code_review-9a4f12", filename: "x.json" })).toBe("9a4f12");
    expect(shortId({ run_id: "2026_04_11_abcdefghijkl", filename: "x.json" })).toBe("abcdefghij");
    expect(shortId({ run_id: "tenant/workflow/1234567890abcdef", filename: "x.json" })).toBe("1234567890");
  });

  it("falls back to filename when run_id is null or undefined", () => {
    expect(shortId({ run_id: null, filename: "20261228_flow_abc123.json" })).toBe("abc123.jso");
    expect(shortId({ run_id: undefined, filename: "simple.json" })).toBe("simple.jso");
  });

  it("handles IDs without delimiters and preserves SearchableRunPicker's 6-char shortRunId", () => {
    expect(shortId({ run_id: "abcdefghijklmnop", filename: "x.json" })).toBe("abcdefghij");
    expect(shortRunId({ run_id: "abcdefghijklmnop", filename: "x.json" })).toBe("abcdef");
  });
});

describe("formatSeconds", () => {
  it("returns '0.00s' for missing or NaN inputs", () => {
    expect(formatSeconds(undefined)).toBe("0.00s");
    expect(formatSeconds(null)).toBe("0.00s");
    expect(formatSeconds(Number.NaN)).toBe("0.00s");
  });

  it("formats millisecond boundary values to two decimal places with an 's' suffix", () => {
    expect(formatSeconds(0)).toBe("0.00s");
    expect(formatSeconds(4)).toBe("0.00s");
    expect(formatSeconds(5)).toBe("0.01s");
    expect(formatSeconds(42)).toBe("0.04s");
    expect(formatSeconds(999)).toBe("1.00s");
    expect(formatSeconds(1000)).toBe("1.00s");
    expect(formatSeconds(1380)).toBe("1.38s");
    expect(formatSeconds(123_456)).toBe("123.46s");
  });
});
