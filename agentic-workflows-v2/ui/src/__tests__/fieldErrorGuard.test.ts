import { describe, expect, it } from "vitest";

/*
 * Form validation FieldError guard (WCAG 2.2 SC 1.3.1 Info and Relationships,
 * SC 3.3.1 Error Identification, SC 4.1.2 Name, Role, Value).
 *
 * Scans non-test TSX files under src/ and fails if:
 *   1. A raw element inside `<form>...</form>` renders `role="alert"` without
 *      an `id` attribute (use `<FieldError id={...} />` paired with
 *      `useFieldError` instead of unlinked inline alert elements).
 *   2. A form control (`<input>`, `<select>`, `<textarea>`, `<Input>`,
 *      `<Select>`, `<Textarea>`) sets `aria-invalid=` without also linking an
 *      error description via `aria-describedby=` or spreading `controlProps`
 *      from `useFieldError`.
 *
 * Non-form alert banners (such as probe errors or delete confirmations outside
 * `<form>`) are out of scope, and documented edge cases may opt out with a
 * preceding comment containing `field-error-guard-ignore: <reason>`.
 */

const SOURCES = import.meta.glob<string>("../**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
});

const EXEMPT = [/\/__tests__\//, /\.test\.tsx?$/, /\/test\//];

const FORM_START = /<form(?=[\s>])/g;
const RAW_ALERT_TAG_START = /<([a-z][a-z0-9-]*)(?=[\s>])/g;
const FORM_CONTROL_START =
  /<(input|select|textarea|Input|Select|Textarea)(?=[\s>])/g;

const HAS_ALERT_ROLE =
  /\brole\s*=\s*(?:"alert"|'alert'|\{\s*["']alert["']\s*\})/;
const HAS_ID_ATTR = /(?<![\w-])id\s*=/;
const HAS_ARIA_INVALID_ATTR = /(?<![\w:-])aria-invalid\s*=/;
const HAS_ARIA_DESCRIBEDBY_OR_CONTROL_PROPS =
  /(?<![\w:-])aria-describedby\s*=|\{\s*\.\.\.[\w.?]*controlProps\s*\}/;
const OPT_OUT_MARKER = /field-error-guard-ignore\b/;

/**
 * Replace comments with spaces of equal length so character indices stay
 * aligned with the raw source while prose mentioning attributes does not trip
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
): { body: string; bodyEnd: number } {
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
        return {
          body: code.slice(bodyStart, match.index),
          bodyEnd: match.index,
        };
      }
    } else if (match[2]) {
      const nested = extractOpeningTag(code, match.index);
      if (!nested.selfClosing) {
        depth += 1;
      }
      tokenPattern.lastIndex = nested.endIndex;
    }
  }

  return { body: code.slice(bodyStart), bodyEnd: code.length };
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

  // Rule 1: Raw role="alert" elements inside <form> must carry an id (prefer <FieldError>).
  for (const formMatch of code.matchAll(FORM_START)) {
    const formStart = formMatch.index ?? 0;
    const { endIndex, selfClosing } = extractOpeningTag(code, formStart);
    if (selfClosing) continue;
    const { body } = extractElementBody(code, "form", endIndex);

    for (const tagMatch of body.matchAll(RAW_ALERT_TAG_START)) {
      const tagName = tagMatch[1] ?? "div";
      const localStart = tagMatch.index ?? 0;
      const globalStart = endIndex + localStart;
      const { tag } = extractOpeningTag(code, globalStart);

      if (!HAS_ALERT_ROLE.test(tag)) continue;
      if (HAS_ID_ATTR.test(tag)) continue;
      if (hasPrecedingOptOut(raw, globalStart)) continue;

      const line = lineNumberAt(raw, globalStart);
      found.push(
        `${path}:${line}: raw <${tagName} role="alert"> inside <form> has no id (use <FieldError> with useFieldError)`,
      );
    }
  }

  // Rule 2: Form controls setting aria-invalid must also link aria-describedby (or spread controlProps).
  for (const controlMatch of code.matchAll(FORM_CONTROL_START)) {
    const tagName = controlMatch[1] ?? "input";
    const startIndex = controlMatch.index ?? 0;
    const { tag } = extractOpeningTag(code, startIndex);

    if (!HAS_ARIA_INVALID_ATTR.test(tag)) continue;
    if (HAS_ARIA_DESCRIBEDBY_OR_CONTROL_PROPS.test(tag)) continue;
    if (hasPrecedingOptOut(raw, startIndex)) continue;

    const line = lineNumberAt(raw, startIndex);
    found.push(
      `${path}:${line}: <${tagName}> sets aria-invalid without aria-describedby or useFieldError controlProps`,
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

describe("form validation FieldError guard", () => {
  it("scans the TSX source tree", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(30);
  });

  it("finds no unlinked role=alert validation elements or unlinked aria-invalid controls", () => {
    expect(violations(SOURCES)).toEqual([]);
  });

  it.each([
    [
      "unlinked <div role=\"alert\"> inside <form>",
      `<form onSubmit={save}>
        <input id="slug" value={slug} />
        {error && <div role="alert" className="text-sm text-el-danger">{error}</div>}
      </form>`,
      `<form onSubmit={save}>
        <input id="slug" value={slug} {...slugError.controlProps} />
        <FieldError id={slugError.errorId} as="div" message={error} className="text-sm text-el-danger" />
      </form>`,
    ],
    [
      "unlinked <p role=\"alert\"> warning inside <form>",
      `<form>
        <input id="key-env" value={env} />
        {warn && <p role="alert" className="mt-1 text-xs text-el-warning">{warn}</p>}
      </form>`,
      `<form>
        <input id="key-env" value={env} {...keyEnvError.controlProps} />
        <FieldError id={keyEnvError.errorId} message={warn} className="mt-1 text-xs text-el-warning" />
      </form>`,
    ],
    [
      "<input> with aria-invalid but no aria-describedby",
      `<div className="row">
        <input type="text" value={row.key} aria-invalid={row.error !== null} />
        {row.error && <p role="alert">{row.error}</p>}
      </div>`,
      `<div className="row">
        <input type="text" value={row.key} {...keyFieldError.controlProps} />
        <FieldError id={keyFieldError.errorId} message={row.error} />
      </div>`,
    ],
    [
      "<textarea> with aria-invalid but no aria-describedby",
      `<div>
        <textarea value={source} aria-invalid={error !== null} />
      </div>`,
      `<div>
        <textarea value={source} aria-invalid={error !== null} aria-describedby={error ? errId : undefined} />
      </div>`,
    ],
  ])("catches %s and allows compliant replacement", (_label, bad, good) => {
    expect(violations({ "../components/SampleForm.tsx": bad })).toHaveLength(1);
    expect(violations({ "../components/SampleForm.tsx": good })).toEqual([]);
  });

  it("ignores non-form alert banners, Tailwind aria-invalid utilities, comments, and documented opt-outs", () => {
    const allowed = `
      // Never render <div role="alert"> inside <form> without FieldError
      export function ProviderCard() {
        return (
          <div>
            {probeError && (
              <div role="alert" className="text-xs text-el-danger">
                Probe failed: {probeError}
              </div>
            )}
            {pendingDelete && (
              <div role="alert" className="text-xs text-el-danger">
                Remove this saved endpoint?
              </div>
            )}
            <input className="border aria-invalid:border-el-danger" />
            <form>
              <input id="dup-id" aria-invalid={err ? "true" : undefined} aria-describedby={err ? errId : undefined} />
              {err && <p id={errId} role="alert">{err}</p>}
              {/* field-error-guard-ignore: banner announces async form submit network failure */}
              {networkErr && <div role="alert">{networkErr}</div>}
            </form>
          </div>
        );
      }
    `;
    expect(violations({ "../components/Allowed.tsx": allowed })).toEqual([]);
  });
});
