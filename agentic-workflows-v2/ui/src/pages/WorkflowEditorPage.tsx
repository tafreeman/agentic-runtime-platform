import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  deriveGraph,
  documentsEqual,
  edgeInfo,
  getStep,
  type RawStep,
} from "../components/editor/documentModel";
import {
  listObservers,
  listPersonas,
  listTools,
  probeModels,
} from "../api/client";
import { RouteLeaveGuard } from "../components/common/RouteLeaveGuard";
import { UnsavedChangesDialog } from "../components/common/UnsavedChangesDialog";
import { LiveStatus } from "../components/el/LiveStatus";
import { Button } from "../components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "../components/ui/sheet";
import InlineError from "../components/states/InlineError";
import { useApiAvailability } from "../hooks/useApiAvailability";
import { useWorkflowEditor } from "../hooks/useWorkflows";
import { describeApiError } from "../lib/apiErrors";
import WorkflowEditorCanvas from "./workflow-editor/WorkflowEditorCanvas";
import WorkflowEditorHeader from "./workflow-editor/WorkflowEditorHeader";
import WorkflowEditorInspector from "./workflow-editor/WorkflowEditorInspector";
import WorkflowEditorValidation from "./workflow-editor/WorkflowEditorValidation";
import StepTestDrawer from "./workflow-editor/StepTestDrawer";
import { getValidationBadge } from "./workflow-editor/styles";
import { useEditorStepActions } from "./workflow-editor/useEditorStepActions";
import type { EditorMode } from "./workflowEditor/editorState";
import { useWorkflowEditorMutations } from "./workflowEditor/useWorkflowEditorMutations";
import { useWorkflowEditorState } from "./workflowEditor/useWorkflowEditorState";

type PendingConfirmation =
  | { kind: "navigate"; to: string }
  | { kind: "switchMode"; nextMode: EditorMode };

function useEditorCatalogs() {
  const personasQuery = useQuery({
    queryKey: ["personas"],
    queryFn: listPersonas,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const toolsQuery = useQuery({
    queryKey: ["tools"],
    queryFn: listTools,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const observersQuery = useQuery({
    queryKey: ["observers"],
    queryFn: listObservers,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const modelsQuery = useQuery({
    queryKey: ["model-probe"],
    queryFn: probeModels,
    staleTime: Number.POSITIVE_INFINITY,
  });

  return useMemo(
    () => ({
      personas: personasQuery.data?.personas ?? [],
      tools: toolsQuery.data?.tools ?? [],
      observers: observersQuery.data?.observers ?? [],
      models: modelsQuery.data?.models ?? [],
    }),
    [
      personasQuery.data,
      toolsQuery.data,
      observersQuery.data,
      modelsQuery.data,
    ]
  );
}

function EditorStatusNotice({
  isLoading,
  isError,
  error,
  onRetry,
}: Readonly<{
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  onRetry: () => void;
}>) {
  const showEmpty = !isLoading && !isError;
  const isUnreachable = isError && describeApiError(error).unreachable;
  return (
    <div className="flex flex-1 flex-col items-center justify-center px-6">
      {!isUnreachable && (
        <LiveStatus
          tone="status"
          className={isLoading || showEmpty ? "text-sm text-el-muted" : undefined}
        >
          {isLoading
            ? "Loading workflow editor..."
            : showEmpty
              ? "No workflow editor data available."
              : null}
        </LiveStatus>
      )}
      {isError ? (
        <InlineError
          message="Unable to load workflow editor."
          error={error}
          onRetry={onRetry}
          className="w-full max-w-lg"
        />
      ) : (
        <LiveStatus tone="alert" />
      )}
    </div>
  );
}

export default function WorkflowEditorPage() {
  const { name } = useParams<{ name: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const { data, isLoading, isError, error, refetch } = useWorkflowEditor(name, true);
  const { apiDown, reason: apiReason } = useApiAvailability();

  const [state, dispatch] = useWorkflowEditorState(data);
  const [isTestDrawerOpen, setIsTestDrawerOpen] = useState(false);
  const testStepButtonRef = useRef<HTMLButtonElement | null>(null);
  const allowLeaveRef = useRef(false);
  const [pendingConfirmation, setPendingConfirmation] =
    useState<PendingConfirmation | null>(null);

  useEffect(() => {
    allowLeaveRef.current = false;
  }, [location.key]);
  const {
    mode,
    selection,
    draftDocument,
    savedDocument,
    draftSource,
    savedSource,
    issues,
    lastSavedAt,
    hasRemoteUpdate,
    pinnedOutputs,
    lastStepTestResults,
  } = state;

  const pinnedStepIds = useMemo(
    () => new Set(Object.keys(pinnedOutputs)),
    [pinnedOutputs]
  );

  const catalogs = useEditorCatalogs();

  const graph = useMemo(
    () => (draftDocument ? deriveGraph(draftDocument) : { nodes: [], edges: [] }),
    [draftDocument]
  );

  const stepNames = useMemo(
    () => graph.nodes.map((node) => node.id),
    [graph.nodes]
  );

  const selectedStep: RawStep | null = useMemo(() => {
    if (!draftDocument || selection?.kind !== "node") return null;
    return getStep(draftDocument, selection.id);
  }, [draftDocument, selection]);

  const selectedEdge = useMemo(() => {
    if (!draftDocument || selection?.kind !== "edge") return null;
    const [source, target] = selection.id.split("->");
    if (!source || !target) return null;
    return edgeInfo(draftDocument, source, target);
  }, [draftDocument, selection]);

  const { saveMutation, validateMutation } = useWorkflowEditorMutations(
    name,
    state,
    dispatch
  );

  const isDirty =
    mode === "visual"
      ? draftDocument != null && !documentsEqual(draftDocument, savedDocument)
      : data != null && draftSource !== savedSource;
  const isReadOnly = Boolean(data?.read_only);
  const badge = getValidationBadge(issues);

  const actions = useEditorStepActions({
    draftDocument,
    mode,
    selection,
    isDirty,
    isReadOnly,
    selectedEdge,
    dispatch,
    onRequestDirtyModeSwitch: (nextMode) =>
      setPendingConfirmation({ kind: "switchMode", nextMode }),
  });

  const handleConfirmPending = () => {
    if (!pendingConfirmation) return;
    if (pendingConfirmation.kind === "navigate") {
      allowLeaveRef.current = true;
      navigate(pendingConfirmation.to);
    } else {
      actions.confirmModeSwitch(pendingConfirmation.nextMode);
    }
    setPendingConfirmation(null);
  };

  const showNotice = isLoading || isError || !data;

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-el-canvas">
      <WorkflowEditorHeader
        name={name}
        isReadOnly={isReadOnly}
        mode={mode}
        stepCount={graph.nodes.length}
        edgeCount={graph.edges.length}
        badge={badge}
        lastSavedAt={lastSavedAt}
        isDirty={isDirty}
        apiDown={apiDown}
        apiReason={apiReason}
        isValidating={validateMutation.isPending}
        isSaving={saveMutation.isPending}
        isTestDrawerOpen={isTestDrawerOpen}
        onToggleTestDrawer={() => setIsTestDrawerOpen((open) => !open)}
        testStepButtonRef={testStepButtonRef}
        onModeSwitch={actions.handleModeSwitch}
        onValidate={() => validateMutation.mutate()}
        onSave={() => saveMutation.mutate()}
        onRequestLeave={(to) =>
          setPendingConfirmation({ kind: "navigate", to })
        }
      />

      {hasRemoteUpdate && !showNotice && (
        <div className="px-4 pt-3">
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-el-info/40 bg-el-info-soft px-4 py-2.5 text-sm text-el-ink"
          >
            <span>
              A newer version of this workflow is available on the server. Your
              unsaved edits have been kept.
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => dispatch({ type: "adoptRemote" })}
            >
              <RefreshCw aria-hidden="true" />
              Load latest version
            </Button>
          </div>
        </div>
      )}

      {showNotice ? (
        <EditorStatusNotice
          isLoading={isLoading}
          isError={isError}
          error={error}
          onRetry={() => void refetch()}
        />
      ) : (
        <div className="grid flex-1 grid-cols-1 items-start gap-4 p-4 xl:grid-cols-[1.12fr_0.98fr]">
          <WorkflowEditorCanvas
            graph={graph}
            mode={mode}
            isReadOnly={isReadOnly}
            selection={selection}
            pinnedStepIds={pinnedStepIds}
            onAddStep={actions.handleAddStep}
            onSelect={actions.setSelection}
            onConnect={actions.handleConnect}
          />

          <WorkflowEditorInspector
            mode={mode}
            selection={selection}
            draftSource={draftSource}
            isReadOnly={isReadOnly}
            selectedEdge={selectedEdge}
            selectedStep={selectedStep}
            stepNames={stepNames}
            catalogs={catalogs}
            onEditSource={actions.handleEditSource}
            onPatchMapping={actions.handlePatchMapping}
            onPatchWhen={actions.handlePatchWhen}
            onRemoveEdge={actions.handleRemoveEdge}
            onPatchStep={actions.handlePatchStep}
            onDeleteStep={actions.handleDeleteSelectedStep}
            onAddDependency={actions.handleAddDependency}
            onRemoveDependency={actions.handleRemoveDependency}
          />

          <WorkflowEditorValidation
            badge={badge}
            issues={issues}
            isValidating={validateMutation.isPending}
            validateError={validateMutation.isError ? validateMutation.error : null}
            saveError={saveMutation.isError ? saveMutation.error : null}
          />
        </div>
      )}

      {!showNotice && name && (
        <Sheet open={isTestDrawerOpen} onOpenChange={setIsTestDrawerOpen}>
          <SheetContent
            side="right"
            showCloseButton={false}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              testStepButtonRef.current?.focus();
            }}
            className="flex h-full flex-col gap-0 overflow-hidden bg-el-surface p-0 data-[side=right]:w-full sm:data-[side=right]:w-[92vw] sm:data-[side=right]:max-w-[1200px] xl:data-[side=right]:w-[78vw]"
          >
            <SheetTitle className="sr-only">Step Test Drawer</SheetTitle>
            <SheetDescription className="sr-only">
              Configure seed inputs, stream live step execution, and compare
              outputs against a baseline run.
            </SheetDescription>
            <StepTestDrawer
              workflowName={name}
              draftDocument={draftDocument}
              draftSource={draftSource}
              mode={mode}
              selectedStep={selectedStep}
              stepNames={stepNames}
              onSelectStep={(nextStepName) =>
                actions.setSelection({ kind: "node", id: nextStepName })
              }
              onClose={() => setIsTestDrawerOpen(false)}
              apiDown={apiDown}
              pinnedOutputs={pinnedOutputs}
              lastStepTestResults={lastStepTestResults}
              onPinOutput={(stepName, outputs) =>
                dispatch({ type: "pinStepOutput", stepName, outputs })
              }
              onUnpinOutput={(stepName) =>
                dispatch({ type: "unpinStepOutput", stepName })
              }
              onClearAllPins={() => dispatch({ type: "clearPinnedOutputs" })}
              onRecordResult={(stepName, result) =>
                dispatch({ type: "recordStepTestResult", stepName, result })
              }
            />
          </SheetContent>
        </Sheet>
      )}

      <RouteLeaveGuard
        isDirty={isDirty}
        description="You have unsaved changes to this workflow. Leaving this page will discard them."
        confirmLabel="Discard and leave"
        shouldBlock={() => !allowLeaveRef.current}
      />

      <UnsavedChangesDialog
        open={pendingConfirmation !== null}
        onOpenChange={(open) => {
          if (!open) setPendingConfirmation(null);
        }}
        description={
          pendingConfirmation?.kind === "switchMode"
            ? "You have unsaved changes in this mode. Switching modes will discard them."
            : "You have unsaved changes to this workflow. Leaving this page will discard them."
        }
        confirmLabel={
          pendingConfirmation?.kind === "switchMode"
            ? "Discard and switch"
            : "Discard changes"
        }
        onConfirm={handleConfirmPending}
      />
    </div>
  );
}
