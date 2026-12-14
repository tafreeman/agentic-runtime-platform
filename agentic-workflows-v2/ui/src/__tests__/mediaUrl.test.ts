import { describe, expect, it } from "vitest";
import { isSafeMediaUrl } from "../lib/mediaUrl";

describe("isSafeMediaUrl", () => {
  it.each([
    ["https URL", "https://images.example.com/chart.png"],
    ["http URL", "http://localhost:8010/chart.png"],
    ["data:image/png URL", "data:image/png;base64,aGVsbG8="],
    ["data:image URL with an upper-case scheme", "DATA:image/webp;base64,aGVsbG8="],
  ])("allows a %s", (_label, url) => {
    expect(isSafeMediaUrl(url)).toBe(true);
  });

  it.each([
    ["javascript: URL", "javascript:alert(document.domain)"],
    ["javascript: URL with mixed case and padding", "  JavaScript:alert(1)"],
    ["data:text/html URL", "data:text/html,<script>alert(1)</script>"],
    ["data: URL with no media type", "data:,hello"],
    ["relative URL", "/api/files/secret.png"],
    ["protocol-relative URL", "//evil.example.com/x.png"],
    ["blob: URL", "blob:https://example.com/0f1e"],
    ["empty string", ""],
  ])("rejects a %s", (_label, url) => {
    expect(isSafeMediaUrl(url)).toBe(false);
  });
});
