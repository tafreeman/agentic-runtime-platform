// Scheme allow-list for image URLs that reach an <img src>.
//
// Chat media URLs come from model output (ChatMediaEvent.url). The server
// already filters them, but the browser must not trust the wire: a
// javascript:, data:text/html or relative URL is never rendered.

const ALLOWED_PROTOCOLS = new Set(["https:", "http:"]);

/**
 * True when `url` is an absolute http(s) URL or a `data:image/*` URL.
 *
 * Relative and protocol-relative URLs are rejected: `new URL` without a base
 * throws on them, so they cannot resolve against the dashboard's own origin.
 */
export function isSafeMediaUrl(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (ALLOWED_PROTOCOLS.has(parsed.protocol)) return true;
  return (
    parsed.protocol === "data:" &&
    parsed.pathname.toLowerCase().startsWith("image/")
  );
}
