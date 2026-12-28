import { expect } from "vitest";

export interface LabelInNameViolation {
  readonly selector: string;
  readonly visibleLabel: string;
  readonly accessibleName: string;
}

const INTERACTIVE_SELECTOR = [
  "button",
  '[role="button"]',
  "a[href]",
  '[role="link"]',
  'input:not([type="hidden"])',
  "select",
  "textarea",
].join(", ");

const BUTTON_INPUT_TYPES = new Set(["button", "submit", "reset"]);

/**
 * Normalize text for WCAG 2.2 SC 2.5.3 Label in Name comparison:
 * case-insensitive, punctuation/symbolic characters stripped, whitespace collapsed.
 */
export function normalizeLabelText(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]+/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function isVisuallyHidden(el: Element): boolean {
  if (el.hasAttribute("hidden")) return true;
  if (el.classList.contains("sr-only")) return true;
  const htmlEl = el as HTMLElement;
  if (htmlEl.style?.display === "none" || htmlEl.style?.visibility === "hidden") {
    return true;
  }
  return false;
}

function isHiddenFromA11y(el: Element): boolean {
  return el.closest('[aria-hidden="true"], [hidden]') !== null;
}

function collectText(
  node: Node,
  options: { skipSrOnly: boolean; skipElement?: Element | null },
): string {
  if (node.nodeType === Node.TEXT_NODE) {
    return node.textContent ?? "";
  }
  if (node.nodeType !== Node.ELEMENT_NODE) {
    return "";
  }
  const el = node as Element;
  if (el === options.skipElement) return "";
  const tag = el.tagName.toUpperCase();
  if (tag === "SVG" || tag === "STYLE" || tag === "SCRIPT") return "";
  if (el.getAttribute("aria-hidden") === "true") return "";
  if (options.skipSrOnly && isVisuallyHidden(el)) return "";
  if (!options.skipSrOnly && tag === "IMG") {
    return el.getAttribute("alt") ?? "";
  }
  const parts: string[] = [];
  for (const child of Array.from(el.childNodes)) {
    const part = collectText(child, options).trim();
    if (part) parts.push(part);
  }
  return parts.join(" ");
}

function getAssociatedLabels(
  control: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
): HTMLLabelElement[] {
  const seen = new Set<HTMLLabelElement>();
  const labels: HTMLLabelElement[] = [];

  if (control.labels) {
    for (const label of Array.from(control.labels)) {
      if (!seen.has(label)) {
        seen.add(label);
        labels.push(label);
      }
    }
  }

  const wrapping = control.closest("label");
  if (wrapping instanceof HTMLLabelElement && !seen.has(wrapping)) {
    seen.add(wrapping);
    labels.push(wrapping);
  }

  return labels;
}

function isFormControl(
  el: Element,
): el is HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement {
  const tag = el.tagName.toUpperCase();
  return tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA";
}

function getVisibleLabel(el: Element): string {
  if (isFormControl(el)) {
    if (
      el.tagName.toUpperCase() === "INPUT" &&
      BUTTON_INPUT_TYPES.has((el as HTMLInputElement).type.toLowerCase())
    ) {
      return (el as HTMLInputElement).value ?? "";
    }
    return getAssociatedLabels(el)
      .filter((label) => !isHiddenFromA11y(label) && !isVisuallyHidden(label))
      .map((label) => collectText(label, { skipSrOnly: true, skipElement: el }))
      .filter(Boolean)
      .join(" ");
  }
  return collectText(el, { skipSrOnly: true });
}

function getAccessibleName(el: Element): string {
  const labelledBy = el.getAttribute("aria-labelledby");
  if (labelledBy) {
    const doc = el.ownerDocument;
    const resolved = labelledBy
      .trim()
      .split(/\s+/)
      .map((id) => doc.getElementById(id))
      .filter((ref): ref is HTMLElement => ref !== null)
      .map((ref) => collectText(ref, { skipSrOnly: false }))
      .filter(Boolean)
      .join(" ");
    if (resolved) return resolved;
  }

  const ariaLabel = el.getAttribute("aria-label")?.trim();
  if (ariaLabel) return ariaLabel;

  if (isFormControl(el)) {
    if (
      el.tagName.toUpperCase() === "INPUT" &&
      BUTTON_INPUT_TYPES.has((el as HTMLInputElement).type.toLowerCase())
    ) {
      return (el as HTMLInputElement).value ?? "";
    }
    const labelText = getAssociatedLabels(el)
      .map((label) => collectText(label, { skipSrOnly: false, skipElement: el }))
      .filter(Boolean)
      .join(" ");
    if (labelText) return labelText;
    return el.getAttribute("title")?.trim() ?? "";
  }

  const content = collectText(el, { skipSrOnly: false });
  if (content) return content;
  return el.getAttribute("title")?.trim() ?? "";
}

function describeElement(el: Element): string {
  const tag = el.tagName.toLowerCase();
  const testId = el.getAttribute("data-testid");
  if (testId) return `${tag}[data-testid="${testId}"]`;
  const id = el.getAttribute("id");
  if (id) return `${tag}#${id}`;
  const role = el.getAttribute("role");
  if (role) return `${tag}[role="${role}"]`;
  return tag;
}

/**
 * Find all WCAG 2.2 SC 2.5.3 Label in Name violations within `container`.
 * Checks rendered buttons, links, and labeled form controls whose visible
 * text label is not contained in their programmatic accessible name.
 */
export function findLabelInNameViolations(
  container: HTMLElement,
): LabelInNameViolation[] {
  const violations: LabelInNameViolation[] = [];
  const elements = Array.from(container.querySelectorAll(INTERACTIVE_SELECTOR));

  for (const el of elements) {
    if (isHiddenFromA11y(el) || isVisuallyHidden(el)) continue;

    const visibleLabel = getVisibleLabel(el).trim();
    const normalizedVisible = normalizeLabelText(visibleLabel);
    if (!normalizedVisible) continue;

    const accessibleName = getAccessibleName(el).trim();
    const normalizedName = normalizeLabelText(accessibleName);

    if (!normalizedName.includes(normalizedVisible)) {
      violations.push({
        selector: describeElement(el),
        visibleLabel,
        accessibleName,
      });
    }
  }

  return violations;
}

/**
 * Assert that every rendered button, link, and labeled input in `container`
 * satisfies WCAG 2.2 SC 2.5.3 Label in Name.
 */
export function expectLabelInName(container: HTMLElement): void {
  const violations = findLabelInNameViolations(container);
  const message = violations
    .map(
      (v) =>
        `${v.selector}: visible label "${v.visibleLabel}" is not contained in accessible name "${v.accessibleName}"`,
    )
    .join("\n");
  expect(violations, `WCAG 2.2 SC 2.5.3 Label in Name violations:\n${message}`).toEqual(
    [],
  );
}
