import type {
  ObserverInfo,
  PersonaInfo,
  ProbedModel,
  ToolInfo,
} from "../../api/types";
import EdgeInspector from "../../components/editor/EdgeInspector";
import NodeInspector from "../../components/editor/NodeInspector";
import type { EdgeInfo, RawStep } from "../../components/editor/documentModel";
import { FieldError, useFieldError } from "../../components/el/FieldError";
import type { EditorMode, Selection } from "../workflowEditor/editorState";

export interface EditorCatalogs {
  personas: PersonaInfo[];
  tools: ToolInfo[];
  observers: ObserverInfo[];
  models: ProbedModel[];
}

export interface WorkflowEditorInspectorProps {
  mode: EditorMode;
  selection: Selection;
  draftSource: string;
  modeSwitchError: string | null;
  isReadOnly: boolean;
  selectedEdge: EdgeInfo | null;
  selectedStep: RawStep | null;
  stepNames: string[];
  catalogs: EditorCatalogs;
  onEditSource: (source: string) => void;
  onPatchMapping: (inputKey: string, expression: string) => void;
  onRemoveMapping: (inputKey: string) => void;
  onPatchWhen: (when: string) => void;
  onRemoveEdge: () => void;
  onPatchStep: (patch: RawStep) => void;
  onRenameStep: (newName: string) => void;
  onPatchStepInput: (inputKey: string, expression: string) => void;
  onRemoveStepInput: (inputKey: string) => void;
  onRenameStepInputKey: (
    oldKey: string,
    newKey: string,
    expression: string
  ) => void;
  onPatchStepOutput: (outputKey: string, value: string) => void;
  onRemoveStepOutput: (outputKey: string) => void;
  onRenameStepOutputKey: (
    oldKey: string,
    newKey: string,
    value: string
  ) => void;
  onDeleteStep: () => void;
  onAddDependency: (source: string) => void;
  onRemoveDependency: (source: string) => void;
}

export default function WorkflowEditorInspector({
  mode,
  selection,
  draftSource,
  modeSwitchError,
  isReadOnly,
  selectedEdge,
  selectedStep,
  stepNames,
  catalogs,
  onEditSource,
  onPatchMapping,
  onRemoveMapping,
  onPatchWhen,
  onRemoveEdge,
  onPatchStep,
  onRenameStep,
  onPatchStepInput,
  onRemoveStepInput,
  onRenameStepInputKey,
  onPatchStepOutput,
  onRemoveStepOutput,
  onRenameStepOutputKey,
  onDeleteStep,
  onAddDependency,
  onRemoveDependency,
}: Readonly<WorkflowEditorInspectorProps>) {
  const sourceFieldError = useFieldError(modeSwitchError);

  return (
    <div className="relative flex min-w-0 flex-col gap-4 overflow-y-auto rounded-lg border border-el-divider bg-el-surface p-[18px] xl:max-h-[680px]">
      <span
        aria-hidden="true"
        className="absolute inset-x-0 top-0 h-0.5 bg-el-accent"
      />
      <div className="flex items-center gap-2.5">
        <h2 className="text-xs font-medium text-el-ink">
          {mode === "yaml"
            ? "Workflow YAML"
            : selection?.kind === "edge"
              ? "Configure edge"
              : "Configure step"}
        </h2>
        {mode === "visual" && selection && (
          <span className="text-xs text-el-muted">{selection.id}</span>
        )}
      </div>

      {mode === "yaml" && (
        <div className="rounded-md border border-el-divider bg-el-canvas">
          <div className="border-b border-el-divider px-3 py-2">
            <span className="flex items-center justify-between text-xs font-medium text-el-muted">
              Workflow source (YAML)
              <span className="text-el-faint">{draftSource.length} chars</span>
            </span>
          </div>
          <FieldError
            id={sourceFieldError.errorId}
            as="div"
            message={modeSwitchError}
            className="border-b border-el-danger/30 bg-el-danger-soft px-3 py-2 text-xs text-el-danger"
          />
          <div className="p-3">
            {/* Dense technical editor: 14px minimum (design system
                §10.2); focus-ring replaces the 50%-tint ring. */}
            <textarea
              value={draftSource}
              onChange={(event) => onEditSource(event.target.value)}
              spellCheck={false}
              readOnly={isReadOnly}
              {...sourceFieldError.controlProps}
              className="h-[430px] w-full resize-none rounded-md border border-el-control-border bg-el-raised p-3 font-mono text-sm leading-[1.55] text-el-ink focus-ring"
              aria-label="Workflow source"
            />
          </div>
        </div>
      )}

      {mode === "visual" && selection?.kind === "edge" && selectedEdge && (
        <EdgeInspector
          edge={selectedEdge}
          readOnly={isReadOnly}
          onPatchMapping={onPatchMapping}
          onRemoveMapping={onRemoveMapping}
          onPatchWhen={onPatchWhen}
          onRemoveEdge={onRemoveEdge}
        />
      )}

      {mode === "visual" && selection?.kind === "node" && selectedStep && (
        <NodeInspector
          step={selectedStep}
          stepNames={stepNames}
          personas={catalogs.personas}
          tools={catalogs.tools}
          observers={catalogs.observers}
          models={catalogs.models}
          readOnly={isReadOnly}
          onPatch={onPatchStep}
          onRenameStep={onRenameStep}
          onPatchInput={onPatchStepInput}
          onRemoveInput={onRemoveStepInput}
          onRenameInputKey={onRenameStepInputKey}
          onPatchOutput={onPatchStepOutput}
          onRemoveOutput={onRemoveStepOutput}
          onRenameOutputKey={onRenameStepOutputKey}
          onDelete={onDeleteStep}
          onAddDependency={onAddDependency}
          onRemoveDependency={onRemoveDependency}
        />
      )}

      {mode === "visual" && !selectedStep && selection?.kind !== "edge" && (
        <div className="rounded-md border border-dashed border-el-divider px-4 py-6 text-center text-sm text-el-muted">
          Select a step or edge in the graph to configure it.
        </div>
      )}
    </div>
  );
}
