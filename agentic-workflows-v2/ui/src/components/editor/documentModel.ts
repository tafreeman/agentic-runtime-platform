/**
 * Pure helpers for structured (visual-mode) workflow document editing.
 *
 * The raw YAML document (as JSON) is the single source of truth for edits:
 * every helper returns a NEW document object, leaving the input untouched, so
 * React state updates stay referentially honest and undo-by-refetch stays
 * trivial. Field names mirror the server-side workflow schema.
 */

export type RawDocument = Record<string, unknown>;
export type RawStep = Record<string, unknown>;

export interface EdgeInfo {
  source: string;
  target: string;
  /** Target-step input entries whose expressions reference the source step. */
  mappings: { key: string; expression: string }[];
  /** Target step's `when` conditional, if any. */
  when: string | null;
}

/** The steps array of a document (always a fresh array of step objects). */
export function getSteps(document: RawDocument): RawStep[] {
  const steps = document.steps;
  if (!Array.isArray(steps)) return [];
  return steps.filter(
    (step): step is RawStep => typeof step === "object" && step !== null
  );
}

export function getStep(document: RawDocument, name: string): RawStep | null {
  return getSteps(document).find((step) => step.name === name) ?? null;
}

function withSteps(document: RawDocument, steps: RawStep[]): RawDocument {
  return { ...document, steps };
}

/**
 * Merge `patch` into the named step. A patch value of `undefined` deletes the
 * key from the step (used to clear optional fields back to defaults).
 */
export function patchStep(
  document: RawDocument,
  name: string,
  patch: RawStep
): RawDocument {
  const steps = getSteps(document).map((step) => {
    if (step.name !== name) return step;
    const next: RawStep = { ...step };
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined) {
        delete next[key];
      } else {
        next[key] = value;
      }
    }
    return next;
  });
  return withSteps(document, steps);
}

/** A unique name for a newly added step (`step_1`, `step_2`, ...). */
export function nextStepName(document: RawDocument): string {
  const existing = new Set(getSteps(document).map((step) => String(step.name)));
  let index = existing.size + 1;
  while (existing.has(`step_${index}`)) index += 1;
  return `step_${index}`;
}

/** Append a new step; when `afterStep` is given, the new step depends on it. */
export function addStep(
  document: RawDocument,
  afterStep?: string | null
): { document: RawDocument; name: string } {
  const name = nextStepName(document);
  const step: RawStep = {
    name,
    agent: "tier2_assistant",
    description: "",
    depends_on: afterStep ? [afterStep] : [],
    inputs: {},
    outputs: {},
  };
  return { document: withSteps(document, [...getSteps(document), step]), name };
}

/** Validate a proposed step name against non-empty and uniqueness rules. */
export function validateStepName(
  document: RawDocument,
  oldName: string,
  newName: string
): string | null {
  const trimmed = newName.trim();
  if (!trimmed) return "Step name cannot be blank.";
  if (trimmed === oldName) return null;
  const exists = getSteps(document).some((step) => step.name === trimmed);
  if (exists) return `A step named "${trimmed}" already exists.`;
  return null;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function rewriteStepRefsInValue(
  value: unknown,
  pattern: RegExp,
  newName: string
): unknown {
  if (typeof value === "string") {
    return value.replace(pattern, (_match, prefix: string) => `${prefix}steps.${newName}.`);
  }
  if (Array.isArray(value)) {
    let changed = false;
    const next = value.map((item) => {
      const updated = rewriteStepRefsInValue(item, pattern, newName);
      if (updated !== item) changed = true;
      return updated;
    });
    return changed ? next : value;
  }
  if (typeof value === "object" && value !== null) {
    let changed = false;
    const entries = Object.entries(value as Record<string, unknown>).map(
      ([k, v]) => {
        const updated = rewriteStepRefsInValue(v, pattern, newName);
        if (updated !== v) changed = true;
        return [k, updated] as const;
      }
    );
    return changed ? Object.fromEntries(entries) : value;
  }
  return value;
}

/**
 * Rename a step and cascade references across `depends_on`, step `inputs`,
 * step `when` expressions, and workflow-level `outputs` using token-boundary
 * matching so partial prefix matches remain intact.
 *
 * Returns the original document unchanged if `oldName` does not exist or
 * `newName` is blank, unchanged, or duplicates an existing step name.
 */
export function renameStep(
  document: RawDocument,
  oldName: string,
  newName: string
): RawDocument {
  const trimmed = newName.trim();
  if (!trimmed || trimmed === oldName) return document;
  if (!getStep(document, oldName)) return document;
  if (validateStepName(document, oldName, trimmed) !== null) return document;

  const refPattern = new RegExp(
    `(^|[^A-Za-z0-9_])steps\\.${escapeRegExp(oldName)}\\.`,
    "g"
  );

  const steps = getSteps(document).map((step) => {
    let next: RawStep = step;
    if (step.name === oldName) {
      next = { ...next, name: trimmed };
    }
    if (Array.isArray(next.depends_on)) {
      const deps = next.depends_on;
      if (deps.includes(oldName)) {
        next = {
          ...next,
          depends_on: deps.map((dep) => (dep === oldName ? trimmed : dep)),
        };
      }
    }
    if (next.inputs !== undefined) {
      const updatedInputs = rewriteStepRefsInValue(next.inputs, refPattern, trimmed);
      if (updatedInputs !== next.inputs) {
        next = { ...next, inputs: updatedInputs };
      }
    }
    if (typeof next.when === "string") {
      const updatedWhen = rewriteStepRefsInValue(next.when, refPattern, trimmed);
      if (updatedWhen !== next.when) {
        next = { ...next, when: updatedWhen };
      }
    }
    return next;
  });

  const nextDoc = withSteps(document, steps);
  if (nextDoc.outputs !== undefined) {
    const updatedOutputs = rewriteStepRefsInValue(
      nextDoc.outputs,
      refPattern,
      trimmed
    );
    if (updatedOutputs !== nextDoc.outputs) {
      return { ...nextDoc, outputs: updatedOutputs };
    }
  }
  return nextDoc;
}

export interface StepDeletionImpactItem {
  stepName: string;
  removesDependency: boolean;
  scrubbedInputs: { key: string; expression: string }[];
}

export interface StepDeletionImpact {
  stepName: string;
  affectedSteps: StepDeletionImpactItem[];
  totalScrubbedInputs: number;
}

/**
 * Compute every downstream step that references `name` in `depends_on` or in
 * string `inputs` expressions (`steps.<name>.`), mirroring what `removeStep`
 * will scrub.
 */
export function computeStepDeletionImpact(
  document: RawDocument,
  name: string
): StepDeletionImpact {
  const marker = `steps.${name}.`;
  const affectedSteps: StepDeletionImpactItem[] = [];
  let totalScrubbedInputs = 0;

  for (const step of getSteps(document)) {
    if (step.name === name) continue;
    const deps = Array.isArray(step.depends_on)
      ? step.depends_on.map(String)
      : [];
    const removesDependency = deps.includes(name);

    const scrubbedInputs: { key: string; expression: string }[] = [];
    const inputs = step.inputs;
    if (typeof inputs === "object" && inputs !== null) {
      for (const [key, value] of Object.entries(
        inputs as Record<string, unknown>
      )) {
        if (typeof value === "string" && value.includes(marker)) {
          scrubbedInputs.push({ key, expression: value });
        }
      }
    }

    if (removesDependency || scrubbedInputs.length > 0) {
      affectedSteps.push({
        stepName: String(step.name ?? ""),
        removesDependency,
        scrubbedInputs,
      });
      totalScrubbedInputs += scrubbedInputs.length;
    }
  }

  return {
    stepName: name,
    affectedSteps,
    totalScrubbedInputs,
  };
}

/**
 * Drop input entries on `step` whose expressions reference `sourceName`.
 * Returns the original object when nothing referenced it.
 */
function scrubInputRefs(step: RawStep, sourceName: string): RawStep {
  const inputs = step.inputs;
  if (typeof inputs !== "object" || inputs === null) return step;
  const marker = `steps.${sourceName}.`;
  const entries = Object.entries(inputs as Record<string, unknown>);
  const kept = entries.filter(
    ([, value]) => !(typeof value === "string" && value.includes(marker))
  );
  if (kept.length === entries.length) return step;
  return { ...step, inputs: Object.fromEntries(kept) };
}

/**
 * Remove a step, scrub it from every other step's depends_on, and drop
 * input mappings that referenced its outputs (they would dangle otherwise).
 */
export function removeStep(document: RawDocument, name: string): RawDocument {
  const steps = getSteps(document)
    .filter((step) => step.name !== name)
    .map((step) => {
      const scrubbed = scrubInputRefs(step, name);
      const deps = Array.isArray(scrubbed.depends_on) ? scrubbed.depends_on : [];
      if (!deps.includes(name)) return scrubbed;
      return { ...scrubbed, depends_on: deps.filter((dep) => dep !== name) };
    });
  return withSteps(document, steps);
}

/** Add `source` to `target`'s depends_on (no-op for self/duplicate/cycle-free checks beyond identity). */
export function addDependency(
  document: RawDocument,
  source: string,
  target: string
): RawDocument {
  if (source === target) return document;
  const steps = getSteps(document).map((step) => {
    if (step.name !== target) return step;
    const deps = Array.isArray(step.depends_on)
      ? step.depends_on.map(String)
      : [];
    if (deps.includes(source)) return step;
    return { ...step, depends_on: [...deps, source] };
  });
  return withSteps(document, steps);
}

/**
 * Remove `source` from `target`'s depends_on, and drop the target's input
 * mappings that read from `source` — a severed edge must not leave stale
 * data references behind.
 */
export function removeDependency(
  document: RawDocument,
  source: string,
  target: string
): RawDocument {
  const steps = getSteps(document).map((step) => {
    if (step.name !== target) return step;
    const scrubbed = scrubInputRefs(step, source);
    const deps = Array.isArray(scrubbed.depends_on)
      ? scrubbed.depends_on.map(String)
      : [];
    return { ...scrubbed, depends_on: deps.filter((dep) => dep !== source) };
  });
  return withSteps(document, steps);
}

/** Details for the edge `source -> target`: data mappings + condition. */
export function edgeInfo(
  document: RawDocument,
  source: string,
  target: string
): EdgeInfo {
  const targetStep = getStep(document, target);
  const marker = `steps.${source}.`;
  const mappings: EdgeInfo["mappings"] = [];
  const inputs = targetStep?.inputs;
  if (typeof inputs === "object" && inputs !== null) {
    for (const [key, value] of Object.entries(inputs)) {
      if (typeof value === "string" && value.includes(marker)) {
        mappings.push({ key, expression: value });
      }
    }
  }
  return {
    source,
    target,
    mappings,
    when: typeof targetStep?.when === "string" ? targetStep.when : null,
  };
}

/** Update one input-mapping expression on a step. */
export function patchStepInput(
  document: RawDocument,
  stepName: string,
  inputKey: string,
  expression: string
): RawDocument {
  const step = getStep(document, stepName);
  const inputs =
    typeof step?.inputs === "object" && step.inputs !== null
      ? { ...(step.inputs as Record<string, unknown>) }
      : {};
  inputs[inputKey] = expression;
  return patchStep(document, stepName, { inputs });
}

/** Remove one input entry from a step. */
export function removeStepInput(
  document: RawDocument,
  stepName: string,
  inputKey: string
): RawDocument {
  const step = getStep(document, stepName);
  if (typeof step?.inputs !== "object" || step.inputs === null) return document;
  const current = step.inputs as Record<string, unknown>;
  if (!(inputKey in current)) return document;
  const next = { ...current };
  delete next[inputKey];
  return patchStep(document, stepName, { inputs: next });
}

/** Rename an input key on a step while preserving key order. */
export function renameStepInputKey(
  document: RawDocument,
  stepName: string,
  oldKey: string,
  newKey: string,
  expression: string
): RawDocument {
  const trimmed = newKey.trim();
  if (!trimmed) return document;
  if (trimmed === oldKey) {
    return patchStepInput(document, stepName, oldKey, expression);
  }
  const step = getStep(document, stepName);
  const current =
    typeof step?.inputs === "object" && step.inputs !== null
      ? (step.inputs as Record<string, unknown>)
      : {};
  const entries: [string, unknown][] = [];
  let replaced = false;
  for (const [key, val] of Object.entries(current)) {
    if (key === oldKey) {
      entries.push([trimmed, expression]);
      replaced = true;
    } else if (key !== trimmed) {
      entries.push([key, val]);
    }
  }
  if (!replaced) {
    entries.push([trimmed, expression]);
  }
  return patchStep(document, stepName, { inputs: Object.fromEntries(entries) });
}

/** Update or add one output mapping on a step. */
export function patchStepOutput(
  document: RawDocument,
  stepName: string,
  outputKey: string,
  value: string
): RawDocument {
  const step = getStep(document, stepName);
  const outputs =
    typeof step?.outputs === "object" && step.outputs !== null
      ? { ...(step.outputs as Record<string, unknown>) }
      : {};
  outputs[outputKey] = value;
  return patchStep(document, stepName, { outputs });
}

/** Remove one output entry from a step. */
export function removeStepOutput(
  document: RawDocument,
  stepName: string,
  outputKey: string
): RawDocument {
  const step = getStep(document, stepName);
  if (typeof step?.outputs !== "object" || step.outputs === null) return document;
  const current = step.outputs as Record<string, unknown>;
  if (!(outputKey in current)) return document;
  const next = { ...current };
  delete next[outputKey];
  return patchStep(document, stepName, { outputs: next });
}

/** Rename an output key on a step while preserving key order. */
export function renameStepOutputKey(
  document: RawDocument,
  stepName: string,
  oldKey: string,
  newKey: string,
  value: string
): RawDocument {
  const trimmed = newKey.trim();
  if (!trimmed) return document;
  if (trimmed === oldKey) {
    return patchStepOutput(document, stepName, oldKey, value);
  }
  const step = getStep(document, stepName);
  const current =
    typeof step?.outputs === "object" && step.outputs !== null
      ? (step.outputs as Record<string, unknown>)
      : {};
  const entries: [string, unknown][] = [];
  let replaced = false;
  for (const [key, val] of Object.entries(current)) {
    if (key === oldKey) {
      entries.push([trimmed, value]);
      replaced = true;
    } else if (key !== trimmed) {
      entries.push([key, val]);
    }
  }
  if (!replaced) {
    entries.push([trimmed, value]);
  }
  return patchStep(document, stepName, { outputs: Object.fromEntries(entries) });
}

/**
 * Derive the DAG view (nodes + labeled edges) from a draft document so the
 * canvas live-updates with unsaved edits. Mirrors the server's DAG endpoint
 * enrichment: edge labels list the target inputs fed by the source step.
 */
export function deriveGraph(document: RawDocument): {
  nodes: {
    id: string;
    agent: string | null;
    description: string;
    depends_on: string[];
    tier: string | null;
    persona: string | null;
    model: string | null;
  }[];
  edges: {
    id: string;
    source: string;
    target: string;
    label: string | null;
    mappings: string[];
    when: string | null;
  }[];
} {
  const steps = getSteps(document);
  const nodes = steps.map((step) => ({
    id: String(step.name ?? ""),
    agent: typeof step.agent === "string" ? step.agent : null,
    description: typeof step.description === "string" ? step.description : "",
    depends_on: Array.isArray(step.depends_on)
      ? step.depends_on.map(String)
      : [],
    tier: typeof step.tier === "string" ? step.tier : null,
    persona: typeof step.persona === "string" ? step.persona : null,
    model:
      typeof step.model === "string"
        ? step.model
        : typeof step.model_override === "string"
          ? step.model_override
          : null,
  }));

  const edges = nodes.flatMap((node) =>
    node.depends_on.map((source) => {
      const info = edgeInfo(document, source, node.id);
      return {
        id: `${source}->${node.id}`,
        source,
        target: node.id,
        label:
          info.mappings.length > 0
            ? info.mappings.map((m) => m.key).join(", ")
            : null,
        mappings: info.mappings.map((m) => `${m.key} = ${m.expression}`),
        when: info.when,
      };
    })
  );

  return { nodes, edges };
}

/** Structural equality for dirty-state tracking. */
export function documentsEqual(a: RawDocument | null, b: RawDocument | null): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** Deep-clone a document (edits never share references with the query cache). */
export function cloneDocument(document: RawDocument): RawDocument {
  return JSON.parse(JSON.stringify(document)) as RawDocument;
}
