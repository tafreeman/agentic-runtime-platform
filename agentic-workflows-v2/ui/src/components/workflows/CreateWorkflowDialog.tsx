import {
  Fragment,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, ArrowRight, Loader2, X } from "lucide-react";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "../ui/dialog";
import { Button } from "../ui/button";
import { FieldError, useFieldError } from "../el/FieldError";
import { ScrollableRegion } from "../ui/scrollable-region";
import InlineError from "../states/InlineError";
import { useCreateWorkflow, useWorkflowTemplates } from "../../hooks/useWorkflows";
import { isWorkflowBuilderEnabled } from "../../config/featureFlags";
import { formatApiError } from "../../lib/apiErrors";
import type { WorkflowTemplate, WorkflowTemplateCategory } from "../../api/types";

type CategoryFilter = "All" | WorkflowTemplateCategory;

const CATEGORY_FILTERS: readonly CategoryFilter[] = [
  "All",
  "No-LLM",
  "Code",
  "Review",
  "Blank",
];

const DEFAULT_WORKFLOW_NAME = "my_first_workflow";
const WORKFLOW_NAME_PATTERN = /^[A-Za-z0-9_.-]+$/;
const EMPTY_EXISTING_NAMES: readonly string[] = [];

export type CreateWorkflowDialogCloseReason = "dismiss" | "created";

export function computeAvailableWorkflowName(
  existingNames: readonly string[],
  baseName: string = DEFAULT_WORKFLOW_NAME,
): string {
  const normalized = new Set(existingNames.map((name) => name.trim().toLowerCase()));
  if (!normalized.has(baseName.toLowerCase())) {
    return baseName;
  }
  let suffix = 2;
  while (normalized.has(`${baseName}_${suffix}`.toLowerCase())) {
    suffix += 1;
  }
  return `${baseName}_${suffix}`;
}

export function validateWorkflowName(
  value: string,
  existingNames: readonly string[],
): string | null {
  if (value.length === 0) {
    return "Workflow name is required.";
  }
  if (!WORKFLOW_NAME_PATTERN.test(value)) {
    return "Use only letters, numbers, underscores, hyphens, and dots.";
  }
  const normalizedValue = value.toLowerCase();
  const exists = existingNames.some(
    (name) => name.trim().toLowerCase() === normalizedValue,
  );
  if (exists) {
    return `A workflow named "${value}" already exists.`;
  }
  return null;
}

interface TemplateStepSummary {
  name: string;
  agent: string;
}

function extractSteps(template: WorkflowTemplate | undefined): TemplateStepSummary[] {
  if (!template) return [];
  const rawSteps = template.document?.steps;
  if (!Array.isArray(rawSteps)) return [];
  return rawSteps
    .filter(
      (step): step is Record<string, unknown> =>
        typeof step === "object" && step !== null,
    )
    .map((step, index) => ({
      name:
        typeof step.name === "string" && step.name.trim()
          ? step.name.trim()
          : `step${index + 1}`,
      agent:
        typeof step.agent === "string" && step.agent.trim()
          ? step.agent.trim()
          : "agent",
    }));
}

function templateMetaLine(template: WorkflowTemplate): string {
  const stepLabel = template.step_count === 1 ? "1 step" : `${template.step_count} steps`;
  if (!template.requires_llm && template.category === "No-LLM") {
    return `${stepLabel} · No API key needed`;
  }
  if (template.requires_llm) {
    return `${stepLabel} · LLM`;
  }
  return stepLabel;
}

function yamlScalar(value: string): string {
  if (/^[A-Za-z0-9_.\- ]+$/.test(value) && value.trim() === value) {
    return value;
  }
  return JSON.stringify(value);
}

function buildPreviewYaml(
  template: WorkflowTemplate | undefined,
  workflowName: string,
  description: string,
): string {
  if (!template) return "";
  const trimmedName = workflowName.trim() || String(template.document?.name ?? DEFAULT_WORKFLOW_NAME);
  const trimmedDesc = description.trim();
  const baseLines = (template.yaml_text || "").trimEnd().split("\n");

  let replacedName = false;
  let replacedDesc = false;
  const updated = baseLines.map((line) => {
    if (!replacedName && /^name:\s*/.test(line)) {
      replacedName = true;
      return `name: ${yamlScalar(trimmedName)}`;
    }
    if (trimmedDesc && !replacedDesc && /^description:\s*/.test(line)) {
      replacedDesc = true;
      return `description: ${yamlScalar(trimmedDesc)}`;
    }
    return line;
  });

  if (!replacedName) {
    updated.unshift(`name: ${yamlScalar(trimmedName)}`);
  }
  if (trimmedDesc && !replacedDesc) {
    updated.splice(1, 0, `description: ${yamlScalar(trimmedDesc)}`);
  }

  return updated.join("\n");
}

export interface CreateWorkflowDialogProps {
  open: boolean;
  onClose: (reason?: CreateWorkflowDialogCloseReason) => void;
  existingNames?: readonly string[];
  returnFocusRef?: RefObject<HTMLElement | null>;
  fallbackFocusRef?: RefObject<HTMLElement | null>;
}

export default function CreateWorkflowDialog({
  open,
  onClose,
  existingNames = EMPTY_EXISTING_NAMES,
  returnFocusRef,
  fallbackFocusRef,
}: Readonly<CreateWorkflowDialogProps>) {
  const location = useLocation();
  const navigate = useNavigate();
  const {
    data: templates,
    isLoading,
    isError,
    error,
    refetch,
  } = useWorkflowTemplates(open);
  const createMutation = useCreateWorkflow();

  const suggestedName = useMemo(
    () => computeAvailableWorkflowName(existingNames),
    [existingNames],
  );

  const [activeCategory, setActiveCategory] = useState<CategoryFilter>("All");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [workflowName, setWorkflowName] = useState(suggestedName);
  const [hasEditedName, setHasEditedName] = useState(false);
  const [description, setDescription] = useState("");
  const [submitError, setSubmitError] = useState<unknown>(null);
  const closeReasonRef = useRef<CreateWorkflowDialogCloseReason | null>(null);
  const submitErrorMessage =
    submitError != null ? formatApiError(submitError) : null;

  useEffect(() => {
    if (!open) {
      setActiveCategory("All");
      setSelectedId(null);
      setHasEditedName(false);
      setWorkflowName(suggestedName);
      setDescription("");
      setSubmitError(null);
      return;
    }
    closeReasonRef.current = null;
    if (!hasEditedName) {
      setWorkflowName(suggestedName);
    }
  }, [open, hasEditedName, suggestedName]);

  const filteredTemplates = useMemo(() => {
    if (!templates) return [];
    if (activeCategory === "All") return templates;
    return templates.filter((tpl) => tpl.category === activeCategory);
  }, [templates, activeCategory]);

  // Keep a valid template selected whenever templates load or category changes.
  useEffect(() => {
    const first = filteredTemplates[0];
    if (!first) return;
    const stillVisible = filteredTemplates.some((tpl) => tpl.id === selectedId);
    if (!stillVisible) {
      setSelectedId(first.id);
    }
  }, [filteredTemplates, selectedId]);

  const selectedTemplate = useMemo(
    () =>
      filteredTemplates.find((tpl) => tpl.id === selectedId) ??
      filteredTemplates[0],
    [filteredTemplates, selectedId],
  );

  const steps = useMemo(() => extractSteps(selectedTemplate), [selectedTemplate]);
  const previewYaml = useMemo(
    () => buildPreviewYaml(selectedTemplate, workflowName, description),
    [selectedTemplate, workflowName, description],
  );

  const nameError = useMemo(
    () => validateWorkflowName(workflowName, existingNames),
    [workflowName, existingNames],
  );
  const nameDescribedBy =
    nameError != null
      ? "workflow-name-error workflow-name-help"
      : "workflow-name-help";
  const nameFieldError = useFieldError(submitErrorMessage, {
    describedBy: nameDescribedBy,
  });

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = workflowName.trim();
    if (!selectedTemplate || !trimmedName || nameError != null) {
      return;
    }

    setSubmitError(null);
    try {
      const created = await createMutation.mutateAsync({
        name: trimmedName,
        description: description.trim() || undefined,
        document: selectedTemplate.document,
      });
      const encodedName = encodeURIComponent(created.name);
      const destination = isWorkflowBuilderEnabled()
        ? `/workflows/${encodedName}/edit`
        : `/workflows/${encodedName}`;
      closeReasonRef.current = "created";
      onClose("created");
      navigate(destination, { replace: location.pathname === "/workflows/new" });
    } catch (err) {
      setSubmitError(err);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) {
          onClose("dismiss");
        }
      }}
    >
      <DialogContent
        showCloseButton={false}
        aria-label="Create a workflow"
        data-testid="create-workflow-dialog"
        onCloseAutoFocus={(event) => {
          if (closeReasonRef.current === "created") {
            event.preventDefault();
            return;
          }
          const target = returnFocusRef?.current?.isConnected
            ? returnFocusRef.current
            : fallbackFocusRef?.current?.isConnected
              ? fallbackFocusRef.current
              : null;
          if (target) {
            event.preventDefault();
            target.focus();
          }
        }}
        className="flex max-h-[90vh] w-full flex-col gap-0 overflow-hidden p-0 sm:max-w-[880px]"
      >
        {/* Modal Header */}
        <div className="border-b border-el-divider bg-el-raised px-6 pt-5 pb-4">
          <div className="flex items-center justify-between gap-3">
            <DialogTitle className="font-display text-2xl font-medium tracking-[-0.01em] text-el-ink">
              Create a workflow
            </DialogTitle>
            <DialogDescription className="sr-only">
              Choose a starter template, configure a unique workflow name, and create a new YAML workflow definition.
            </DialogDescription>
            <DialogClose asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Close modal"
                className="text-el-muted hover:text-el-ink"
              >
                <X aria-hidden="true" className="size-4" />
              </Button>
            </DialogClose>
          </div>

          {/* Category Filter Pills */}
          <div
            role="group"
            aria-label="Filter templates by category"
            className="mt-4 flex flex-wrap items-center gap-2"
          >
            {CATEGORY_FILTERS.map((category) => {
              const isActive = activeCategory === category;
              return (
                <button
                  key={category}
                  type="button"
                  aria-pressed={isActive}
                  onClick={() => setActiveCategory(category)}
                  className={
                    isActive
                      ? "focus-ring rounded-md border border-el-action bg-el-action px-3 py-1 text-[13px] font-medium text-el-action-ink transition-colors"
                      : "focus-ring rounded-md border border-el-control-border bg-el-surface px-3 py-1 text-[13px] font-medium text-el-secondary transition-colors hover:bg-el-hover hover:text-el-ink"
                  }
                >
                  {category}
                </button>
              );
            })}
          </div>
        </div>

        {/* Modal Body: Two-Column Split (58% / 42%) */}
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-el-divider overflow-y-auto md:grid-cols-[58%_42%] md:divide-x md:divide-y-0">
          {/* Left Column: Template Grid */}
          <div className="bg-el-canvas/60 p-6">
            {isLoading && (
              <div
                aria-label="Loading templates"
                className="grid grid-cols-1 gap-3.5 sm:grid-cols-2"
              >
                {(["tpl-0", "tpl-1", "tpl-2", "tpl-3"] as const).map((sk) => (
                  <div
                    key={sk}
                    className="h-32 animate-pulse rounded-lg border border-el-divider bg-el-surface motion-reduce:animate-none"
                  />
                ))}
              </div>
            )}

            {isError && !isLoading && (
              <InlineError
                message="Couldn't load workflow templates."
                error={error}
                onRetry={() => void refetch()}
              />
            )}

            {!isLoading && !isError && (
              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                {filteredTemplates.map((tpl) => {
                  const isSelected = selectedTemplate?.id === tpl.id;
                  const isNoLlm = !tpl.requires_llm && tpl.category === "No-LLM";
                  return (
                    <button
                      key={tpl.id}
                      type="button"
                      aria-pressed={isSelected}
                      data-testid={`template-card-${tpl.id}`}
                      onClick={() => {
                        setSelectedId(tpl.id);
                        setSubmitError(null);
                      }}
                      className={
                        isSelected
                          ? "focus-ring flex flex-col justify-between rounded-lg border border-el-select bg-el-select-soft p-4 text-left transition-colors"
                          : "focus-ring flex flex-col justify-between rounded-lg border border-el-control-border bg-el-surface p-4 text-left transition-colors hover:bg-el-hover"
                      }
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <span className="text-[13px] font-semibold text-el-ink">
                            {tpl.name}
                          </span>
                          <span
                            className={
                              isNoLlm && isSelected
                                ? "shrink-0 rounded-md border border-el-select/40 bg-el-surface px-2 py-0.5 text-[11px] font-semibold text-el-select"
                                : "shrink-0 rounded-md border border-el-divider bg-el-canvas px-2 py-0.5 text-[11px] font-semibold text-el-muted"
                            }
                          >
                            {tpl.category}
                          </span>
                        </div>
                        <div
                          className={
                            isNoLlm
                              ? "mt-1.5 font-mono text-xs text-el-select"
                              : "mt-1.5 font-mono text-xs text-el-muted"
                          }
                        >
                          {templateMetaLine(tpl)}
                        </div>
                        <p className="mt-2 text-xs leading-[18px] text-el-secondary">
                          {tpl.description}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right Column: Step Flow, Configuration Inputs, and YAML Preview */}
          <div className="flex flex-col gap-4 bg-el-raised p-6">
            <div>
              <div className="mb-2 text-[11px] font-semibold uppercase tracking-[0.04em] text-el-muted">
                Step flow
              </div>
              <div
                data-testid="template-step-flow"
                className="flex flex-wrap items-center gap-2"
              >
                {steps.map((step, index) => (
                  <Fragment key={step.name}>
                    {index > 0 && (
                      <ArrowRight
                        aria-hidden="true"
                        className="size-3.5 shrink-0 text-el-muted"
                      />
                    )}
                    <span className="rounded-md border border-el-select/35 bg-el-select-soft px-2.5 py-1 font-mono text-xs text-el-ink">
                      {index + 1}. {step.name} · {step.agent}
                    </span>
                  </Fragment>
                ))}
              </div>
            </div>

            <form
              id="create-workflow-form"
              noValidate
              onSubmit={(e) => void handleSubmit(e)}
              className="flex flex-1 flex-col gap-4"
            >
              <div>
                <label
                  htmlFor="workflow-name"
                  className="mb-1.5 block text-[11px] font-semibold tracking-[0.02em] text-el-ink"
                >
                  Workflow name
                </label>
                <input
                  id="workflow-name"
                  name="workflowName"
                  type="text"
                  required
                  autoComplete="off"
                  spellCheck={false}
                  value={workflowName}
                  onChange={(e) => {
                    setHasEditedName(true);
                    setWorkflowName(e.target.value);
                    if (submitError) setSubmitError(null);
                  }}
                  placeholder={suggestedName}
                  {...nameFieldError.controlProps}
                  aria-invalid={
                    nameError != null || nameFieldError.hasError || undefined
                  }
                  className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 font-mono text-[13px] text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger"
                />
                <p id="workflow-name-help" className="mt-1.5 text-xs text-el-muted">
                  Letters, numbers, underscores, hyphens, and dots only.
                </p>
                <FieldError
                  id="workflow-name-error"
                  message={nameError}
                  className="mt-1 text-xs text-el-danger"
                />
              </div>

              <div>
                <label
                  htmlFor="workflow-desc"
                  className="mb-1.5 block text-[11px] font-semibold tracking-[0.02em] text-el-ink"
                >
                  Description
                </label>
                <input
                  id="workflow-desc"
                  name="description"
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Optional summary of what this workflow verifies"
                  className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 text-xs text-el-ink placeholder:text-el-muted"
                />
              </div>

              <FieldError
                id={nameFieldError.errorId}
                as="div"
                className="flex items-start gap-2 rounded-md border border-el-danger-control-border bg-el-danger-soft px-3 py-2 text-xs text-el-danger"
              >
                {submitErrorMessage ? (
                  <>
                    <AlertCircle aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                    <span>{submitErrorMessage}</span>
                  </>
                ) : null}
              </FieldError>

              <div className="flex flex-1 flex-col">
                <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.04em] text-el-muted">
                  YAML preview
                </div>
                <ScrollableRegion
                  as="pre"
                  aria-label="Template YAML preview"
                  data-testid="template-yaml-preview"
                  className="max-h-48 flex-1 overflow-auto rounded-md border border-el-divider bg-el-surface-sunken p-3 font-mono text-xs leading-relaxed text-el-ink"
                >
                  {previewYaml}
                </ScrollableRegion>
              </div>
            </form>
          </div>
        </div>

        {/* Modal Footer */}
        <div className="flex items-center justify-end gap-3 border-t border-el-divider bg-el-raised px-6 py-4">
          <Button
            type="button"
            variant="outline"
            onClick={() => onClose("dismiss")}
            disabled={createMutation.isPending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            form="create-workflow-form"
            disabled={
              !selectedTemplate ||
              !workflowName.trim() ||
              nameError != null ||
              createMutation.isPending
            }
          >
            {createMutation.isPending && (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            )}
            Create workflow
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
