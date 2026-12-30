import { describe, expect, it } from "vitest";

/*
 * Scrollable region keyboard-focus guard (WCAG 2.2 SC 2.1.1 Keyboard).
 *
 * Scans non-test TSX files under src/ and fails if:
 *   1. A raw `<pre>` element applies `overflow-auto`, `overflow-y-auto`, or
 *      `overflow-x-auto` without `tabIndex` (use `<ScrollableRegion as="pre">`).
 *   2. A native `role="log"` container applies an `overflow-*-auto` utility
 *      without `tabIndex` (use `<ScrollableRegion role="log">`).
 *   3. A read-only native overflow container (`<div>`, `<section>`, `<dd>`,
 *      `<article>`, `<aside>`, `<code>`) applies an `overflow-*-auto` utility
 *      without `tabIndex` and without interactive/focusable descendants.
 *
 * Layout scrollers that already contain focusable interactive children (page
 * wrappers, forms, tables, panels with buttons/links/inputs) are allowed, and
 * edge cases may opt out with a preceding comment containing
 * `scrollable-region-guard-ignore: <reason>`.
 */

const SOURCES = import.meta.glob<string>("../**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
});

const EXEMPT = [/\/__tests__\//, /\.test\.tsx?$/, /\/test\//];

const NATIVE_CONTAINER_START =
  /<(pre|div|section|dd|article|aside|code)(?=[\s>])/g;
const OVERFLOW_AUTO = /(?<![\w-])overflow-(?:[xy]-)?auto(?![\w-])/;
const HAS_TAB_INDEX = /\btabIndex\s*=/;
const HAS_LOG_ROLE = /\brole\s*=\s*(?:"log"|'log'|\{\s*["']log["']\s*\})/;
const HAS_TABLE_ROLE = /\brole\s*=\s*(?:"table"|'table'|\{\s*["']table["']\s*\})/;
const OPT_OUT_MARKER = /scrollable-region-guard-ignore\b/;

// Descendants or handlers that indicate an interactive/layout scroller rather
// than a read-only text/log/code/error container.
const INTERACTIVE_OR_LAYOUT_DESCENDANT =
  /<(?:button|a|input|select|textarea|summary|details|form|table|nav)(?=[\s/>])|\b(?:tabIndex|onClick|onKeyDown|onSubmit|href)\s*=|<(?:Button|Link|NavLink|Select|Input|Textarea|Checkbox|Switch|Tabs|TabsContent|Dialog|Sheet|JsonViewer|ScrollableRegion|InlineError|ErrorBanner|WorkflowDAG|Outlet|Routes|Route|[A-Z]\w*(?:Button|Link|Input|Select|Form|Table|List|Grid|Panel|Card|Pane|Browser|Picker|Palette|Drawer|Dialog|Sheet|Modal|Section|Tabs|Nav|Menu|Sidebar|Header|Footer|Toolbar|Viewer|Editor|Builder|Accordion|Page|Banner))\b/;

/**
 * Replace comments with spaces of equal length so character indices stay
 * aligned with the raw source while prose mentioning utilities does not trip
 * the guard.
 */
function maskComments(code: string): string {
  return code
    .replace(/\/\*[\s\S]*?\*\//g, (match) => match.replace(/[^\n]/g, " "))
    .replace(
      /(^|[^:"'`\\])(\/\/.*$)/gm,
      (_full, prefix: string, comment: string) =>
        prefix + " ".repeat(comment.length),
    );
}

/**
 * Extract the full opening JSX tag starting at `startIndex`, respecting nested
 * `{...}` expressions and quoted strings so `=>` or comparisons inside props do
 * not prematurely end the tag.
 */
function extractOpeningTag(
  code: string,
  startIndex: number,
): { tag: string; endIndex: number; selfClosing: boolean } {
  let i = startIndex + 1;
  let braceDepth = 0;
  let quote: string | null = null;

  while (i < code.length) {
    const ch = code[i];
    if (quote !== null) {
      if (ch === "\\") {
        i += 2;
        continue;
      }
      if (ch === quote) quote = null;
    } else if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
    } else if (ch === "{") {
      braceDepth += 1;
    } else if (ch === "}") {
      braceDepth = Math.max(0, braceDepth - 1);
    } else if (ch === ">" && braceDepth === 0) {
      const tag = code.slice(startIndex, i + 1);
      return {
        tag,
        endIndex: i + 1,
        selfClosing: tag.endsWith("/>"),
      };
    }
    i += 1;
  }

  return {
    tag: code.slice(startIndex),
    endIndex: code.length,
    selfClosing: false,
  };
}

/**
 * Extract the JSX subtree body between the end of `<tagName ...>` and its
 * matching `</tagName>`.
 */
function extractElementBody(
  code: string,
  tagName: string,
  bodyStart: number,
): string {
  const tokenPattern = new RegExp(
    `<(?:(/${tagName})\\s*>|(${tagName})(?=[\\s/>]))`,
    "g",
  );
  tokenPattern.lastIndex = bodyStart;

  let depth = 1;
  let match: RegExpExecArray | null;
  while ((match = tokenPattern.exec(code)) !== null) {
    if (match[1]) {
      depth -= 1;
      if (depth === 0) {
        return code.slice(bodyStart, match.index);
      }
    } else if (match[2]) {
      const nested = extractOpeningTag(code, match.index);
      if (!nested.selfClosing) {
        depth += 1;
      }
      tokenPattern.lastIndex = nested.endIndex;
    }
  }

  return code.slice(bodyStart);
}

function hasPrecedingOptOut(raw: string, tagStartIndex: number): boolean {
  const lookbackStart = Math.max(0, tagStartIndex - 240);
  const snippet = raw.slice(lookbackStart, tagStartIndex);
  const recentLines = snippet.split("\n").slice(-3).join("\n");
  return OPT_OUT_MARKER.test(recentLines);
}

function lineNumberAt(raw: string, index: number): number {
  return raw.slice(0, index).split("\n").length;
}

function findViolationsInFile(path: string, raw: string): string[] {
  const code = maskComments(raw);
  const found: string[] = [];

  for (const match of code.matchAll(NATIVE_CONTAINER_START)) {
    const tagName = match[1] ?? "div";
    const startIndex = match.index ?? 0;
    const { tag, endIndex, selfClosing } = extractOpeningTag(code, startIndex);

    const overflowMatch = tag.match(OVERFLOW_AUTO);
    if (!overflowMatch) continue;
    if (HAS_TAB_INDEX.test(tag)) continue;
    if (hasPrecedingOptOut(raw, startIndex)) continue;

    const line = lineNumberAt(raw, startIndex);

    if (tagName === "pre") {
      found.push(
        `${path}:${line}: raw <pre> uses ${overflowMatch[0]} without tabIndex (use <ScrollableRegion as="pre">)`,
      );
      continue;
    }

    if (HAS_LOG_ROLE.test(tag)) {
      found.push(
        `${path}:${line}: <${tagName} role="log"> uses ${overflowMatch[0]} without tabIndex (use <ScrollableRegion role="log">)`,
      );
      continue;
    }

    if (HAS_TABLE_ROLE.test(tag)) continue;

    const body = selfClosing
      ? ""
      : extractElementBody(code, tagName, endIndex);
    if (INTERACTIVE_OR_LAYOUT_DESCENDANT.test(body)) continue;

    found.push(
      `${path}:${line}: read-only <${tagName}> uses ${overflowMatch[0]} without tabIndex (use <ScrollableRegion>)`,
    );
  }

  return found;
}

function violations(files: Record<string, string>): string[] {
  const found: string[] = [];
  for (const [path, raw] of Object.entries(files)) {
    if (EXEMPT.some((pattern) => pattern.test(path))) continue;
    found.push(...findViolationsInFile(path, raw));
  }
  return found;
}

describe("scrollable region keyboard-focus guard", () => {
  it("scans the TSX source tree", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(30);
  });

  it("finds no raw unfocusable <pre> or read-only overflow containers", () => {
    expect(violations(SOURCES)).toEqual([]);
  });

  it.each([
    [
      "raw <pre> with overflow-auto",
      '<pre className="max-h-48 overflow-auto font-mono">{yaml}</pre>',
      '<ScrollableRegion as="pre" aria-label="YAML preview" className="max-h-48 overflow-auto font-mono">{yaml}</ScrollableRegion>',
    ],
    [
      "raw <pre> with overflow-x-auto",
      '<pre className="overflow-x-auto whitespace-pre p-4">{source}</pre>',
      '<ScrollableRegion as="pre" aria-label="Workflow YAML" className="overflow-x-auto whitespace-pre p-4">{source}</ScrollableRegion>',
    ],
    [
      "read-only log container with overflow-y-auto and icons",
      `<div className="flex-1 space-y-2 overflow-y-auto font-mono">
        <div className="flex items-start gap-2">
          <AlertCircle aria-hidden="true" className="size-3.5" />
          <span>{item.label}</span>
        </div>
      </div>`,
      `<ScrollableRegion aria-label="Live stream log" className="flex-1 space-y-2 overflow-y-auto font-mono">
        <div className="flex items-start gap-2">
          <AlertCircle aria-hidden="true" className="size-3.5" />
          <span>{item.label}</span>
        </div>
      </ScrollableRegion>`,
    ],
    [
      "read-only diff viewer wrapping a <pre>",
      `<div className="min-h-[140px] flex-1 overflow-auto p-2.5">
        <pre className="whitespace-pre-wrap">{outputJson}</pre>
      </div>`,
      `<ScrollableRegion aria-label="Output diff" className="min-h-[140px] flex-1 overflow-auto p-2.5">
        <pre className="whitespace-pre-wrap">{outputJson}</pre>
      </ScrollableRegion>`,
    ],
    [
      "role=log container with overflow-y-auto (even with empty-state button)",
      `<div role="log" aria-live="polite" className="flex-1 overflow-y-auto">
        {empty ? <button type="button" onClick={clear}>Clear</button> : <div>{msg}</div>}
      </div>`,
      `<ScrollableRegion role="log" aria-live="polite" aria-label="Event log" className="flex-1 overflow-y-auto">
        {empty ? <button type="button" onClick={clear}>Clear</button> : <div>{msg}</div>}
      </ScrollableRegion>`,
    ],
    [
      "failed step error container with overflow-y-auto",
      '<div className="mt-1 max-h-[60px] overflow-y-auto break-words">{error}</div>',
      '<ScrollableRegion aria-label="Step error details" className="mt-1 max-h-[60px] overflow-y-auto break-words">{error}</ScrollableRegion>',
    ],
  ])("catches %s and allows compliant replacement", (_label, bad, good) => {
    expect(violations({ "../components/Sample.tsx": bad })).toHaveLength(1);
    expect(violations({ "../components/Sample.tsx": good })).toEqual([]);
  });

  it("allows interactive/layout scrollers, explicit tabIndex, comments, and documented opt-outs", () => {
    const allowed = `
      // Never render <pre className="overflow-auto"> directly
      export function LayoutSample() {
        return (
          <div className="h-full overflow-y-auto">
            <button type="button">Action</button>
          </div>
        );
      }

      export function TableWrapper() {
        return (
          <div className="relative overflow-x-auto">
            <table><tbody><tr><td>Cell</td></tr></tbody></table>
          </div>
        );
      }

      export function ManualFocusable() {
        return (
          <div role="region" aria-label="JSON" tabIndex={0} className="max-h-64 overflow-auto">
            <pre>{data}</pre>
          </div>
        );
      }

      export function DocumentedOptOut() {
        return (
          <>
            {/* scrollable-region-guard-ignore: container is managed by virtualizer */}
            <div className="max-h-64 overflow-y-auto">
              <span>{item}</span>
            </div>
          </>
        );
      }
    `;
    expect(violations({ "../components/Allowed.tsx": allowed })).toEqual([]);
  });
});
