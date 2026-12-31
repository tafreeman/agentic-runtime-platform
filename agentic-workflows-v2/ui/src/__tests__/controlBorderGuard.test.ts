import { describe, expect, it } from "vitest";

/*
 * Interactive control border guard (WCAG 2.2 SC 1.4.11 Non-text Contrast).
 *
 * Scans non-test TSX files under src/ and fails if native interactive controls
 * (<button>, <select>, <textarea>), the shared <Button>, or shared action class
 * constants apply:
 *   - `border-el-divider` (decorative hairline, 1.25:1–1.50:1)
 *   - opacity-modified status borders (`border-el-danger/40`, `border-el-warning/50`,
 *     `border-el-success/...`, `border-el-info/...`)
 *
 * A constant or function from the same file that a control's opening tag names
 * (`className={ROW_ACTION}`, `className={chipClass(active)}`) counts as part of
 * that tag.
 *
 * Use `border-el-control-border` on neutral surfaces, or
 * `border-el-danger-control-border` / `border-el-warning-control-border` on
 * soft status surfaces. Non-interactive containers (cards, table rules,
 * full-width banner bottom hairlines) are intentionally out of scope.
 */

const SOURCES = import.meta.glob<string>("../**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
});

const EXEMPT = [/\/__tests__\//, /\.test\.tsx?$/, /\/test\//];

// Matches `border-el-divider` (with optional opacity modifier, but NOT
// `border-el-divider-soft` which is used for full-width list row hairlines)
// and any opacity-modified status border utility (including state prefixes).
const BANNED_CONTROL_BORDER =
  /(?<![\w-])border-el-(?:divider(?:\/\d+)?|(?:danger|warning|success|info)\/\d+)(?![\w-])/g;

const INTERACTIVE_TAG_START = /<(button|select|textarea|Button)(?=[\s>])/g;
const ACTION_CLASS_CONST =
  /\bconst\s+([A-Z0-9_]*(?:ACTION|GHOST|RETRY|BUTTON|CONTROL)[A-Z0-9_]*_CLASS)\s*=[^;]+;/gs;

/** Drop comments so prose mentioning a banned utility does not trip the guard. */
function stripComments(code: string): string {
  return code
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
}

/**
 * Extract the full opening JSX tag starting at `startIndex`, respecting nested
 * `{...}` expressions and quoted strings so `=>` or comparisons inside props do
 * not prematurely end the tag.
 */
function extractOpeningTag(code: string, startIndex: number): string {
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
      return code.slice(startIndex, i + 1);
    }
    i += 1;
  }

  return code.slice(startIndex);
}

/**
 * Return the source of a top-level string constant or function called `name`,
 * or "" when this file does not define one.
 */
function definitionOf(code: string, name: string): string {
  const pattern = new RegExp(
    `^(?:export )?(?:const ${name}\\b[^=]*=[^;]*;|function ${name}\\([\\s\\S]*?^\\})`,
    "m",
  );
  return pattern.exec(code)?.[0] ?? "";
}

/** The opening tag plus the same-file definitions its `className` names. */
function withClassDefinitions(code: string, openingTag: string): string {
  const start = openingTag.indexOf("className={");
  if (start === -1) return openingTag;
  const names = new Set(
    openingTag.slice(start).match(/\b(?:[A-Z][A-Z0-9_]+|[a-z]\w*Class)\b/g),
  );
  return [openingTag, ...[...names].map((n) => definitionOf(code, n))].join("\n");
}

function findViolationsInFile(path: string, raw: string): string[] {
  const code = stripComments(raw);
  const found: string[] = [];

  for (const match of code.matchAll(INTERACTIVE_TAG_START)) {
    const tagName = match[1] ?? "control";
    const startIndex = match.index ?? 0;
    const openingTag = extractOpeningTag(code, startIndex);
    const source = withClassDefinitions(code, openingTag);
    const hits = [...source.matchAll(BANNED_CONTROL_BORDER)].map((m) => m[0]);
    for (const hit of hits) {
      found.push(`${path}: <${tagName}> uses ${hit}`);
    }
  }

  for (const match of code.matchAll(ACTION_CLASS_CONST)) {
    const constName = match[1] ?? "CLASS";
    const hits = [...match[0].matchAll(BANNED_CONTROL_BORDER)].map((m) => m[0]);
    for (const hit of hits) {
      found.push(`${path}: ${constName} uses ${hit}`);
    }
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

describe("interactive control border guard", () => {
  it("scans the TSX source tree", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(30);
  });

  it("finds no divider or alpha-faded status borders on interactive controls", () => {
    expect(violations(SOURCES)).toEqual([]);
  });

  it.each([
    [
      "button with border-el-divider",
      '<button type="button" className="border border-el-divider">Go</button>',
      '<button type="button" className="border border-el-control-border">Go</button>',
    ],
    [
      "select with border-el-divider",
      '<select className="rounded-md border border-el-divider bg-el-surface" />',
      '<select className="rounded-md border border-el-control-border bg-el-surface" />',
    ],
    [
      "textarea with border-el-divider",
      '<textarea rows={4} className="border border-el-divider bg-el-surface" />',
      '<textarea rows={4} className="border border-el-control-border bg-el-surface" />',
    ],
    [
      "button with alpha-faded danger border",
      '<button type="button" onClick={() => retry()} className="border border-el-danger/40">Retry</button>',
      '<button type="button" onClick={() => retry()} className="border border-el-danger-control-border">Retry</button>',
    ],
    [
      "button with alpha-faded warning border",
      '<button type="button" className="border border-el-warning/50">Reconnect</button>',
      '<button type="button" className="border border-el-warning-control-border">Reconnect</button>',
    ],
    [
      "shared ghost action class constant with border-el-divider",
      'const BAR_GHOST_CLASS = "border border-el-divider text-el-secondary";',
      'const BAR_GHOST_CLASS = "border border-el-control-border text-el-secondary";',
    ],
    [
      "shared action tab class constant with border-el-divider",
      'const ACTION_TAB_CLASS = "data-[state=active]:border-el-divider";',
      'const ACTION_TAB_CLASS = "data-[state=active]:border-el-control-border";',
    ],
    [
      "shared Button with an alpha-faded status border",
      '<Button variant="outline" className="border-el-success/40">on</Button>',
      '<Button variant="outline" className="border-el-success">on</Button>',
    ],
    [
      "button whose class constant uses border-el-divider",
      'const ROW = "border border-el-divider";\nconst a = <button className={ROW}>load</button>;',
      'const ROW = "border border-el-control-border";\nconst a = <button className={ROW}>load</button>;',
    ],
    [
      "button whose class function uses border-el-divider",
      'function chipClass(on: boolean) {\n  return on ? "border-el-ink" : "border-el-divider";\n}\nconst a = <button className={chipClass(on)}>grep</button>;',
      'function chipClass(on: boolean) {\n  return on ? "border-el-ink" : "border-el-control-border";\n}\nconst a = <button className={chipClass(on)}>grep</button>;',
    ],
  ])("catches %s and allows compliant replacement", (_label, bad, good) => {
    expect(violations({ "../components/Sample.tsx": bad })).toHaveLength(1);
    expect(violations({ "../components/Sample.tsx": good })).toEqual([]);
  });

  it("ignores non-interactive containers, card constants, and comments", () => {
    const allowed = `
      // Never use border-el-divider on <button className="border-el-divider">
      const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface";
      export function Banner() {
        return (
          <div role="alert" className="border-b border-el-danger/40 bg-el-danger-soft">
            <div className={CARD_CLASS}>Static content</div>
          </div>
        );
      }
    `;
    expect(violations({ "../components/Banner.tsx": allowed })).toEqual([]);
  });
});
