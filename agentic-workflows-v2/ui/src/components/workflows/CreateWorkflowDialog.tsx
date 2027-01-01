import {
  Fragment,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  type RefObject,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  FileText,
  Loader2,
  Upload,
  X,
} from "lucide-react";
import { parse as parseYaml } from "yaml";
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

type CreateMode = "template" | "import";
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

interface ParsedImportYaml {
  valid: boolean;
  error: string | null;
  name: string | null;
  description: string | null;
  steps: TemplateStepSummary[];
}

function extractStepsFromDocument(
  document: Record<string, unknown> | undefined,
): TemplateStepSummary[] {
  if (!document) return [];
  const rawSteps = document.steps;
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
          : typeof step.id === "string" && step.id.trim()
            ? step.id.trim()
            : `step${index + 1}`,
      agent:
        typeof step.agent === "string" && step.agent.trim()
          ? step.agent.trim()
          : "agent",
    }));
}

function extractSteps(template: WorkflowTemplate | undefined): TemplateStepSummary[] {
  return extractStepsFromDocument(template?.document);
}

function parseImportYaml(source: string): ParsedImportYaml {
  if (!source.trim()) {
    return {
      valid: false,
      error: null,
      name: null,
      description: null,
      steps: [],
    };
  }

  let parsed: unknown;
  try {
    parsed = parseYaml(source);
  } catch (err) {
    const message =
      err instanceof Error ? err.message.split("\n")[0] : "Invalid YAML syntax.";
    return {
      valid: false,
      error: `Invalid YAML syntax: ${message}`,
      name: null,
      description: null,
      steps: [],
    };
  }

  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return {
      valid: false,
      error: "Workflow YAML must define a top-level mapping.",
      name: null,
      description: null,
      steps: [],
    };
  }

  const doc = parsed as Record<string, unknown>;
  const name =
    typeof doc.name === "string" && doc.name.trim() ? doc.name.trim() : null;
  const description =
    typeof doc.description === "string" && doc.description.trim()
      ? doc.description.trim()
      : null;

  const rawSteps = doc.steps;
  if (!Array.isArray(rawSteps) || rawSteps.length === 0) {
    return {
      valid: false,
      error: "Workflow YAML must define a non-empty 'steps' list.",
      name,
      description,
      steps: [],
    };
  }

  for (let i = 0; i < rawSteps.length; i += 1) {
    const rawStep = rawSteps[i];
    if (typeof rawStep !== "object" || rawStep === null || Array.isArray(rawStep)) {
      return {
        valid: false,
        error: `Workflow step #${i} must be a mapping.`,
        name,
        description,
        steps: extractStepsFromDocument(doc),
      };
    }
    const stepName = (rawStep as Record<string, unknown>).name;
    if (typeof stepName !== "string" || !stepName.trim()) {
      return {
        valid: false,
        error: `Workflow step #${i} is missing required 'name'.`,
        name,
        description,
        steps: extractStepsFromDocument(doc),
      };
    }
  }

  return {
    valid: true,
    error: null,
    name,
    description,
    steps: extractStepsFromDocument(doc),
  };
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  return kb < 100 ? `${kb.toFixed(1)} KB` : `${Math.round(kb)} KB`;
}

function deriveNameFromFilename(filename: string): string {
  return filename
    .replace(/\.(yaml|yml)$/i, "")
    .replace(/[^A-Za-z0-9_.-]+/g, "_")
    .replace(/^_+|_+$/g, "");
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

function parseYamlMapping(source: string): Record<string, unknown> | null {
  if (!source.trim()) return null;
  try {
    const parsed: unknown = parseYaml(source);
    return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function isYamlMapping(source: string): boolean {
  return parseYamlMapping(source) !== null;
}

/**
 * True when a textarea change put whole text in, such as a paste. Keystrokes
 * and undo are left as typed, because rewriting the YAML under the caret moves
 * it to the end of the text.
 */
function isBulkInsert(event: Event): boolean {
  const inputType = (event as InputEvent).inputType;
  return (
    !inputType ||
    inputType === "insertFromPaste" ||
    inputType === "insertFromDrop"
  );
}

function findTopLevelKeyBlock(
  lines: readonly string[],
  key: "name" | "description",
): { start: number; end: number } | null {
  const pattern = key === "name" ? /^name\s*:/ : /^description\s*:/;
  const start = lines.findIndex((line) => pattern.test(line));
  if (start === -1) return null;

  let end = start + 1;
  for (let i = start + 1; i < lines.length; i += 1) {
    const line = lines[i];
    if (line === undefined) break;
    if (line.trim() === "") {
      continue;
    }
    if (/^[ \t]+/.test(line)) {
      end = i + 1;
      continue;
    }
    break;
  }
  return { start, end };
}

function findMetadataInsertIndex(lines: readonly string[]): number {
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (line === undefined) break;
    const trimmed = line.trim();
    if (trimmed === "" || trimmed === "---" || trimmed.startsWith("#")) {
      index += 1;
      continue;
    }
    break;
  }
  return index;
}

/**
 * Write the form's name and description into the YAML line by line, so comments
 * and formatting survive. Returns `source` unchanged when the YAML is laid out
 * in a way this can't edit safely, such as a quoted key or `{name: x}`.
 */
export function syncImportYamlMetadata(
  source: string,
  updates: { name?: string; description?: string },
): string {
  if (!isYamlMapping(source)) {
    return source;
  }

  const newline = source.includes("\r\n") ? "\r\n" : "\n";
  const lines = source.split(/\r?\n/);

  if (updates.name !== undefined) {
    const trimmedName = updates.name.trim();
    if (trimmedName) {
      const nextLine = `name: ${yamlScalar(trimmedName)}`;
      const block = findTopLevelKeyBlock(lines, "name");
      if (block) {
        lines.splice(block.start, block.end - block.start, nextLine);
      } else {
        lines.splice(findMetadataInsertIndex(lines), 0, nextLine);
      }
    }
  }

  if (updates.description !== undefined) {
    const trimmedDesc = updates.description.trim();
    const block = findTopLevelKeyBlock(lines, "description");
    if (trimmedDesc) {
      const nextLine = `description: ${yamlScalar(trimmedDesc)}`;
      if (block) {
        lines.splice(block.start, block.end - block.start, nextLine);
      } else {
        const nameBlock = findTopLevelKeyBlock(lines, "name");
        const insertIndex = nameBlock
          ? nameBlock.end
          : findMetadataInsertIndex(lines);
        lines.splice(insertIndex, 0, nextLine);
      }
    } else if (block) {
      lines.splice(block.start, block.end - block.start);
    }
  }

  const synced = lines.join(newline);
  const parsed = parseYamlMapping(synced);
  const nameSynced =
    !updates.name?.trim() || String(parsed?.name) === updates.name.trim();
  const descriptionSynced =
    updates.description === undefined ||
    (updates.description.trim()
      ? String(parsed?.description) === updates.description.trim()
      : parsed?.description === undefined);
  return parsed && nameSynced && descriptionSynced ? synced : source;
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
  const fileInputRef = useRef<HTMLInputElement>(null);

  const suggestedName = useMemo(
    () => computeAvailableWorkflowName(existingNames),
    [existingNames],
  );

  const [mode, setMode] = useState<CreateMode>("template");
  const [activeCategory, setActiveCategory] = useState<CategoryFilter>("All");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [workflowName, setWorkflowName] = useState(suggestedName);
  const [hasEditedName, setHasEditedName] = useState(false);
  const [description, setDescription] = useState("");
  const [hasEditedDescription, setHasEditedDescription] = useState(false);
  const [yamlSource, setYamlSource] = useState("");
  const [uploadedFile, setUploadedFile] = useState<{
    name: string;
    size: number;
  } | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [isDragActive, setIsDragActive] = useState(false);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const closeReasonRef = useRef<CreateWorkflowDialogCloseReason | null>(null);
  const submitErrorMessage =
    submitError != null ? formatApiError(submitError) : null;

  useEffect(() => {
    if (!open) {
      setMode("template");
      setActiveCategory("All");
      setSelectedId(null);
      setHasEditedName(false);
      setHasEditedDescription(false);
      setWorkflowName(suggestedName);
      setDescription("");
      setYamlSource("");
      setUploadedFile(null);
      setFileError(null);
      setIsDragActive(false);
      setSubmitError(null);
      return;
    }
    closeReasonRef.current = null;
    if (!hasEditedName && mode === "template") {
      setWorkflowName(suggestedName);
    }
  }, [open, hasEditedName, suggestedName, mode]);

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

  const parsedImport = useMemo(() => parseImportYaml(yamlSource), [yamlSource]);

  const steps = useMemo(
    () =>
      mode === "import" ? parsedImport.steps : extractSteps(selectedTemplate),
    [mode, parsedImport.steps, selectedTemplate],
  );

  const previewYaml = useMemo(
    () => buildPreviewYaml(selectedTemplate, workflowName, description),
    [selectedTemplate, workflowName, description],
  );

  const nameError = useMemo(
    () => validateWorkflowName(workflowName.trim(), existingNames),
    [workflowName, existingNames],
  );
  const nameDescribedBy =
    nameError != null
      ? "workflow-name-error workflow-name-help"
      : "workflow-name-help";
  const nameFieldError = useFieldError(submitErrorMessage, {
    describedBy: nameDescribedBy,
  });
  const yamlFieldError = useFieldError(parsedImport.error);

  const applyImportedYaml = (
    text: string,
    fileMeta?: { name: string; size: number },
    keepText = false,
  ) => {
    setSubmitError(null);
    setFileError(null);

    const parsed = parseImportYaml(text);
    let nextYaml = text;

    if (fileMeta) {
      setUploadedFile(fileMeta);
      setHasEditedName(false);
      setHasEditedDescription(false);
      const candidateName = parsed.name || deriveNameFromFilename(fileMeta.name);
      if (candidateName) {
        const availableName = computeAvailableWorkflowName(
          existingNames,
          candidateName,
        );
        setWorkflowName(availableName);
        if (availableName !== parsed.name) {
          nextYaml = syncImportYamlMetadata(nextYaml, { name: availableName });
        }
      }
      setDescription(parsed.description ?? "");
    } else {
      setUploadedFile(null);
      if (!hasEditedName && parsed.name) {
        const availableName = computeAvailableWorkflowName(
          existingNames,
          parsed.name,
        );
        setWorkflowName(availableName);
        if (!keepText && availableName !== parsed.name) {
          nextYaml = syncImportYamlMetadata(nextYaml, { name: availableName });
        }
      }
      if (!hasEditedDescription) {
        if (parsed.description != null) {
          setDescription(parsed.description);
        } else if (isYamlMapping(text)) {
          setDescription("");
        }
      }
    }

    setYamlSource(nextYaml);
  };

  const handleFileLoad = async (file: File | undefined) => {
    if (!file) return;
    if (!/\.(yaml|yml)$/i.test(file.name)) {
      setFileError("Please select a .yaml or .yml workflow file.");
      return;
    }
    try {
      const text = await file.text();
      applyImportedYaml(text, { name: file.name, size: file.size });
    } catch {
      setFileError(`Could not read "${file.name}".`);
    }
  };

  const handleFileInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    void handleFileLoad(file);
    event.target.value = "";
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragActive(false);
    const file = event.dataTransfer.files?.[0];
    void handleFileLoad(file);
  };

  const handleRemoveFile = () => {
    setUploadedFile(null);
    setYamlSource("");
    setFileError(null);
    setSubmitError(null);
    setHasEditedName(false);
    setHasEditedDescription(false);
    setWorkflowName(suggestedName);
    setDescription("");
  };

  const canSubmit =
    mode === "import"
      ? Boolean(yamlSource.trim()) &&
        parsedImport.valid &&
        Boolean(workflowName.trim()) &&
        nameError == null &&
        !createMutation.isPending
      : Boolean(selectedTemplate) &&
        Boolean(workflowName.trim()) &&
        nameError == null &&
        !createMutation.isPending;

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = workflowName.trim();
    if (!trimmedName || nameError != null) {
      return;
    }
    if (mode === "template" && !selectedTemplate) {
      return;
    }
    if (mode === "import" && (!yamlSource.trim() || !parsedImport.valid)) {
      return;
    }

    setSubmitError(null);
    try {
      const created = await createMutation.mutateAsync(
        mode === "import"
          ? {
              name: trimmedName,
              description: description.trim(),
              yaml_text: yamlSource,
            }
          : {
              name: trimmedName,
              description: description.trim() || undefined,
              document: selectedTemplate!.document,
            },
      );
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
        className="flex max-h-[90vh] w-full flex-col gap-0 overflow-hidden p-0 sm:max-w-[920px]"
      >
        {/* Modal Header */}
        <div className="border-b border-el-divider bg-el-raised px-6 pt-5 pb-0">
          <div className="flex items-center justify-between gap-3">
            <DialogTitle className="font-display text-2xl font-medium tracking-[-0.01em] text-el-ink">
              Create a workflow
            </DialogTitle>
            <DialogDescription className="sr-only">
              Choose a starter template or import a YAML file, configure a unique workflow name, and create a new YAML workflow definition.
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

          {/* Creation mode, as toggle buttons like the category filter below */}
          <div
            role="group"
            aria-label="Workflow creation mode"
            className="mt-4 flex items-center gap-6"
          >
            <button
              type="button"
              aria-pressed={mode === "template"}
              data-testid="create-mode-template"
              onClick={() => {
                setMode("template");
                setSubmitError(null);
                if (!hasEditedName) {
                  setWorkflowName(suggestedName);
                }
              }}
              className={
                mode === "template"
                  ? "focus-ring border-b-2 border-el-select pb-2.5 text-[13px] font-medium text-el-select transition-colors"
                  : "focus-ring border-b-2 border-transparent pb-2.5 text-[13px] font-medium text-el-muted transition-colors hover:text-el-ink"
              }
            >
              From template
            </button>
            <button
              type="button"
              aria-pressed={mode === "import"}
              data-testid="create-mode-import"
              onClick={() => {
                setMode("import");
                setSubmitError(null);
              }}
              className={
                mode === "import"
                  ? "focus-ring border-b-2 border-el-select pb-2.5 text-[13px] font-medium text-el-select transition-colors"
                  : "focus-ring border-b-2 border-transparent pb-2.5 text-[13px] font-medium text-el-muted transition-colors hover:text-el-ink"
              }
            >
              Import YAML
            </button>
          </div>

          {/* Category Filter Pills (Template Mode Only) */}
          {mode === "template" && (
            <div
              role="group"
              aria-label="Filter templates by category"
              className="mt-3 mb-4 flex flex-wrap items-center gap-2"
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
          )}
        </div>

        {/* Modal Body: Two-Column Split (58% / 42%) */}
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-el-divider overflow-y-auto md:grid-cols-[58%_42%] md:divide-x md:divide-y-0">
          {/* Left Column */}
          <div className="bg-el-canvas/60 p-6">
            {mode === "template" ? (
              <>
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
              </>
            ) : (
              <div className="flex flex-col gap-5">
                {/* Dashed File Drop Zone */}
                <div
                  data-testid="yaml-drop-zone"
                  onDragOver={(e) => {
                    e.preventDefault();
                    setIsDragActive(true);
                  }}
                  onDragLeave={() => setIsDragActive(false)}
                  onDrop={handleDrop}
                  className={
                    isDragActive
                      ? "flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-el-select bg-el-select-soft/60 p-5 text-center transition-colors"
                      : "flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-el-control-border bg-el-surface p-5 text-center transition-colors"
                  }
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".yaml,.yml,application/x-yaml,text/yaml"
                    aria-label="Upload workflow YAML file"
                    data-testid="yaml-file-input"
                    onChange={handleFileInputChange}
                    className="sr-only"
                  />
                  <div className="flex size-9 items-center justify-center rounded-md border border-el-divider bg-el-canvas text-el-muted">
                    <Upload aria-hidden="true" className="size-4" />
                  </div>
                  <p className="text-[13px] text-el-secondary">
                    Drop a{" "}
                    <span className="font-mono text-xs font-medium text-el-ink">
                      .yaml
                    </span>{" "}
                    or{" "}
                    <span className="font-mono text-xs font-medium text-el-ink">
                      .yml
                    </span>{" "}
                    workflow file here, or{" "}
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="focus-ring rounded-sm font-medium text-el-select hover:underline"
                    >
                      browse
                    </button>
                  </p>

                  {uploadedFile && (
                    <div
                      data-testid="uploaded-yaml-pill"
                      className="inline-flex items-center gap-2 rounded-md border border-el-divider bg-el-canvas px-3 py-1.5 text-xs"
                    >
                      <FileText
                        aria-hidden="true"
                        className="size-3.5 text-el-select"
                      />
                      <span className="font-mono text-el-ink">
                        {uploadedFile.name} · {formatFileSize(uploadedFile.size)}
                      </span>
                      <button
                        type="button"
                        aria-label="Remove uploaded file"
                        onClick={handleRemoveFile}
                        className="focus-ring ml-1 rounded-sm text-el-muted hover:text-el-ink"
                      >
                        <X aria-hidden="true" className="size-3.5" />
                      </button>
                    </div>
                  )}

                  {fileError && (
                    <p role="alert" className="text-xs text-el-danger">
                      {fileError}
                    </p>
                  )}
                </div>

                {/* YAML Source Textarea */}
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <label
                      htmlFor="import-yaml-source"
                      className="text-[13px] font-medium text-el-ink"
                    >
                      YAML source
                    </label>
                    <span className="font-mono text-xs text-el-muted">
                      UTF-8
                    </span>
                  </div>
                  <textarea
                    id="import-yaml-source"
                    data-testid="import-yaml-textarea"
                    rows={11}
                    spellCheck={false}
                    value={yamlSource}
                    onChange={(e) =>
                      applyImportedYaml(
                        e.target.value,
                        undefined,
                        !isBulkInsert(e.nativeEvent),
                      )
                    }
                    placeholder={
                      "name: team_review_v2\ndescription: Automated PR review pipeline\nsteps:\n  - name: plan\n    agent: tier2_planner"
                    }
                    {...yamlFieldError.controlProps}
                    className="focus-ring w-full resize-y rounded-md border border-el-control-border bg-el-surface p-3 font-mono text-xs leading-relaxed text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger"
                  />
                </div>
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
                {steps.length > 0 ? (
                  steps.map((step, index) => (
                    <Fragment key={`${step.name}-${index}`}>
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
                  ))
                ) : (
                  <span className="text-xs text-el-muted">
                    {mode === "import"
                      ? "Upload or paste a workflow YAML to preview its step flow."
                      : "No steps defined."}
                  </span>
                )}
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
                    const nextName = e.target.value;
                    setHasEditedName(true);
                    setWorkflowName(nextName);
                    if (submitError) setSubmitError(null);
                    if (mode === "import") {
                      const nextYaml = syncImportYamlMetadata(yamlSource, {
                        name: nextName,
                      });
                      if (nextYaml !== yamlSource) {
                        setYamlSource(nextYaml);
                        setUploadedFile(null);
                      }
                    }
                  }}
                  placeholder={suggestedName}
                  {...nameFieldError.controlProps}
                  aria-invalid={
                    nameError != null || nameFieldError.hasError || undefined
                  }
                  className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 font-mono text-[13px] text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger"
                />
                {mode === "import" && parsedImport.valid && nameError == null ? (
                  <p
                    id="workflow-name-help"
                    data-testid="import-yaml-valid-status"
                    className="mt-1.5 flex items-center gap-1.5 text-xs text-el-secondary"
                  >
                    <CheckCircle2
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-el-select"
                    />
                    <span>
                      Valid YAML · {steps.length}{" "}
                      {steps.length === 1 ? "step" : "steps"} · name available
                    </span>
                  </p>
                ) : (
                  <p id="workflow-name-help" className="mt-1.5 text-xs text-el-muted">
                    Letters, numbers, underscores, hyphens, and dots only.
                  </p>
                )}
                <FieldError
                  id="workflow-name-error"
                  message={nameError}
                  className="mt-1 text-xs text-el-danger"
                />
              </div>

              {mode === "import" && parsedImport.error && (
                <FieldError
                  id={yamlFieldError.errorId}
                  as="div"
                  data-testid="import-yaml-parse-error"
                  className="flex items-start gap-2 rounded-md border border-el-danger-control-border bg-el-danger-soft px-3 py-2 text-xs text-el-danger"
                >
                  <AlertCircle
                    aria-hidden="true"
                    className="mt-0.5 size-4 shrink-0"
                  />
                  <span>{parsedImport.error}</span>
                </FieldError>
              )}

              <div>
                <label
                  htmlFor="workflow-desc"
                  className="mb-1.5 block text-[11px] font-semibold tracking-[0.02em] text-el-ink"
                >
                  Description
                </label>
                {mode === "import" ? (
                  <textarea
                    id="workflow-desc"
                    name="description"
                    rows={3}
                    value={description}
                    onChange={(e) => {
                      const nextDescription = e.target.value;
                      setHasEditedDescription(true);
                      setDescription(nextDescription);
                      if (submitError) setSubmitError(null);
                      const nextYaml = syncImportYamlMetadata(yamlSource, {
                        description: nextDescription,
                      });
                      if (nextYaml !== yamlSource) {
                        setYamlSource(nextYaml);
                        setUploadedFile(null);
                      }
                    }}
                    placeholder="Optional summary of what this workflow verifies"
                    className="focus-ring w-full resize-none rounded-md border border-el-control-border bg-el-surface px-3 py-2 text-xs text-el-ink placeholder:text-el-muted"
                  />
                ) : (
                  <input
                    id="workflow-desc"
                    name="description"
                    type="text"
                    value={description}
                    onChange={(e) => {
                      setHasEditedDescription(true);
                      setDescription(e.target.value);
                    }}
                    placeholder="Optional summary of what this workflow verifies"
                    className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 text-xs text-el-ink placeholder:text-el-muted"
                  />
                )}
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

              {mode === "template" && (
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
              )}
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
            disabled={!canSubmit}
          >
            {createMutation.isPending && (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            )}
            {mode === "import" ? "Import workflow" : "Create workflow"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
