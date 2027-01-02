import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, RefreshCw } from "lucide-react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";
import {
  computeStepDeletionImpact,
  deriveGraph,
  documentsEqual,
  edgeInfo,
  getStep,
  type RawStep,
} from "../components/editor/documentModel";
import { serializeWorkflowDocument } from "../components/editor/yamlSync";
import {
  exportWorkflow,
  listObservers,
  listPersonas,
  listTools,
  probeModels,
  triggerBlobDownload,
} from "../api/client";
import type { StepTestResult } from "../api/types";
import { RouteLeaveGuard } from "../components/common/RouteLeaveGuard";
import { UnsavedChangesDialog } from "../components/common/UnsavedChangesDialog";
import { LiveStatus } from "../components/el/LiveStatus";
import { Button } from "../components/ui/button";
import InlineError from "../components/states/InlineError";
import DuplicateWorkflowDialog from "../components/workflows/DuplicateWorkflowDialog";
import { useApiAvailability } from "../hooks/useApiAvailability";
import { useWorkflowEditor, useWorkflows } from "../hooks/useWorkflows";
import { describeApiError, formatApiError } from "../lib/apiErrors";
import { DeleteStepDialog } from "./workflow-editor/DeleteStepDialog";
import WorkflowEditorCanvas from "./workflow-editor/WorkflowEditorCanvas";
import WorkflowEditorHeader from "./workflow-editor/WorkflowEditorHeader";
import WorkflowEditorInspector, {
  type EditorCatalogs,
} from "./workflow-editor/WorkflowEditorInspector";
import WorkflowEditorValidation from "./workflow-editor/WorkflowEditorValidation";
import StepTestDrawer from "./workflow-editor/StepTestDrawer";
import {
  formatBlockingBannerMessage,
  getValidationBadge,
  summarizeValidationIssues,
} from "./workflow-editor/styles";
import { useEditorStepActions } from "./workflow-editor/useEditorStepActions";
import type {
  StepLiveState,
  StepSeedConfig,
} from "./workflowEditor/editorState";
import { useStepTestRunner } from "./workflowEditor/useStepTestRunner";
import { useWorkflowEditorMutations } from "./workflowEditor/useWorkflowEditorMutations";
import { useWorkflowEditorState } from "./workflowEditor/useWorkflowEditorState";

type PendingNavigation = {
  to: string;
  hasUnsavedChanges: boolean;
  hasRunningReplay: boolean;
};

function useEditorCatalogs(): EditorCatalogs {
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
      personas: {
        items: personasQuery.data?.personas ?? [],
        isLoading: personasQuery.isLoading,
        isFetching: personasQuery.isFetching,
        isError: personasQuery.isError,
        error: personasQuery.error,
        refetch: personasQuery.refetch,
      },
      tools: {
        items: toolsQuery.data?.tools ?? [],
        isLoading: toolsQuery.isLoading,
        isFetching: toolsQuery.isFetching,
        isError: toolsQuery.isError,
        error: toolsQuery.error,
        refetch: toolsQuery.refetch,
      },
      observers: {
        items: observersQuery.data?.observers ?? [],
        isLoading: observersQuery.isLoading,
        isFetching: observersQuery.isFetching,
        isError: observersQuery.isError,
        error: observersQuery.error,
        refetch: observersQuery.refetch,
      },
      models: {
        items: modelsQuery.data?.models ?? [],
        isLoading: modelsQuery.isLoading,
        isFetching: modelsQuery.isFetching,
        isError: modelsQuery.isError,
        error: modelsQuery.error,
        refetch: modelsQuery.refetch,
      },
    }),
    [
      personasQuery.data,
      personasQuery.isLoading,
      personasQuery.isFetching,
      personasQuery.isError,
      personasQuery.error,
      personasQuery.refetch,
      toolsQuery.data,
      toolsQuery.isLoading,
      toolsQuery.isFetching,
      toolsQuery.isError,
      toolsQuery.error,
      toolsQuery.refetch,
      observersQuery.data,
      observersQuery.isLoading,
      observersQuery.isFetching,
      observersQuery.isError,
      observersQuery.error,
      observersQuery.refetch,
      modelsQuery.data,
      modelsQuery.isLoading,
      modelsQuery.isFetching,
      modelsQuery.isError,
      modelsQuery.error,
      modelsQuery.refetch,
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
  const { data: workflowNames } = useWorkflows();
  const { apiDown, reason: apiReason } = useApiAvailability();

  const [state, dispatch] = useWorkflowEditorState(data);
  const [isTestDrawerOpen, setIsTestDrawerOpen] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [duplicateOpen, setDuplicateOpen] = useState(false);
  const [pendingDeleteStep, setPendingDeleteStep] = useState<string | null>(
    null
  );
  const testStepButtonRef = useRef<HTMLButtonElement | null>(null);
  const moreActionsButtonRef = useRef<HTMLButtonElement | null>(null);
  const validationRef = useRef<HTMLDivElement | null>(null);
  const allowLeaveRef = useRef(false);
  const [pendingNavigation, setPendingNavigation] =
    useState<PendingNavigation | null>(null);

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
    validationStatus,
    lastValidatedAt,
    modeSwitchError,
    lastSavedAt,
    hasRemoteUpdate,
    pinnedOutputs,
    lastStepTestResults,
    stepSeedConfigs,
    liveStateByStep,
  } = state;

  const updateStepLiveState = useCallback(
    (stepName: string, updater: (prev: StepLiveState) => StepLiveState) => {
      dispatch({ type: "updateStepLiveState", stepName, updater });
    },
    [dispatch]
  );

  const handleRecordStepTestResult = useCallback(
    (stepName: string, result: StepTestResult) => {
      dispatch({ type: "recordStepTestResult", stepName, result });
    },
    [dispatch]
  );

  const handlePatchStepSeedConfig = useCallback(
    (stepName: string, patch: Partial<StepSeedConfig>) => {
      dispatch({ type: "patchStepSeedConfig", stepName, patch });
    },
    [dispatch]
  );

  const stepTestRunner = useStepTestRunner({
    updateStepLiveState,
    onRecordResult: handleRecordStepTestResult,
    abortOnUnmount: true,
  });

  const hasRunningStepTests = useMemo(
    () => Object.values(liveStateByStep).some((stepState) => stepState.isRunning),
    [liveStateByStep]
  );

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

  const scrollToValidation = useCallback(() => {
    const el = validationRef.current;
    if (!el) return;
    el.scrollIntoView?.({ behavior: "smooth", block: "start" });
    el.focus({ preventScroll: true });
  }, []);

  const { saveMutation, validateMutation } = useWorkflowEditorMutations(
    name,
    state,
    dispatch,
    { onViewIssues: scrollToValidation }
  );

  const isDirty =
    mode === "visual"
      ? draftDocument != null && !documentsEqual(draftDocument, savedDocument)
      : data != null && draftSource !== savedSource;
  const isReadOnly = Boolean(data?.read_only);
  const badge = getValidationBadge(issues, validationStatus);

  const actions = useEditorStepActions({
    draftDocument,
    mode,
    selection,
    isReadOnly,
    selectedEdge,
    dispatch,
  });

  const deleteImpact = useMemo(() => {
    if (!pendingDeleteStep || !draftDocument) return null;
    if (!getStep(draftDocument, pendingDeleteStep)) return null;
    return computeStepDeletionImpact(draftDocument, pendingDeleteStep);
  }, [draftDocument, pendingDeleteStep]);

  const handleRequestDeleteSelectedStep = () => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    setPendingDeleteStep(selection.id);
  };

  const handleConfirmDeleteStep = (stepName: string) => {
    actions.handleDeleteStep(stepName);
    setPendingDeleteStep(null);
  };

  const topErrorBannerMessage = useMemo(() => {
    if (saveMutation.isError) {
      const described = describeApiError(saveMutation.error);
      if (described.detail) {
        return `Save failed: ${described.detail}`;
      }
      return described.status !== undefined
        ? `Save failed (HTTP ${described.status}). Open the validation panel for recovery details.`
        : "Save failed. Open the validation panel for recovery details.";
    }
    if (validateMutation.isError) {
      const described = describeApiError(validateMutation.error);
      if (described.detail) {
        return `Validation failed: ${described.detail}`;
      }
      return described.status !== undefined
        ? `Validation failed (HTTP ${described.status}). Open the validation panel for details.`
        : "Validation failed. Open the validation panel for details.";
    }
    if (validationStatus === "invalid") {
      return formatBlockingBannerMessage(summarizeValidationIssues(issues));
    }
    return null;
  }, [
    saveMutation.isError,
    saveMutation.error,
    validateMutation.isError,
    validateMutation.error,
    validationStatus,
    issues,
  ]);

  const handleConfirmLeave = () => {
    if (!pendingNavigation) return;
    stepTestRunner.abortAll();
    allowLeaveRef.current = true;
    navigate(pendingNavigation.to);
    setPendingNavigation(null);
  };

  const routeLeaveCopy = useMemo(() => {
    if (hasRunningStepTests && isDirty) {
      return {
        title: "Discard changes and cancel replay?",
        description:
          "You have unsaved changes and a running step replay. Leaving this page will discard your changes and cancel the active stream.",
        confirmLabel: "Discard and leave",
        cancelLabel: "Stay on page",
      };
    }
    if (hasRunningStepTests) {
      return {
        title: "Cancel running step test?",
        description:
          "A step replay is currently running. Leaving this page will cancel the active stream.",
        confirmLabel: "Cancel replay and leave",
        cancelLabel: "Stay on page",
      };
    }
    return {
      title: "Discard unsaved changes?",
      description:
        "You have unsaved changes to this workflow. Leaving this page will discard them.",
      confirmLabel: "Discard and leave",
      cancelLabel: "Keep editing",
    };
  }, [hasRunningStepTests, isDirty]);

  const confirmationCopy = useMemo(() => {
    if (!pendingNavigation) {
      return {
        title: "Discard unsaved changes?",
        description:
          "You have unsaved changes to this workflow. Leaving this page will discard them.",
        confirmLabel: "Discard changes",
        cancelLabel: "Keep editing",
      };
    }
    if (
      pendingNavigation.hasRunningReplay &&
      pendingNavigation.hasUnsavedChanges
    ) {
      return {
        title: "Discard changes and cancel replay?",
        description:
          "You have unsaved changes and a running step replay. Leaving this page will discard your changes and cancel the active stream.",
        confirmLabel: "Discard and leave",
        cancelLabel: "Stay on page",
      };
    }
    if (pendingNavigation.hasRunningReplay) {
      return {
        title: "Cancel running step test?",
        description:
          "A step replay is currently running. Leaving this page will cancel the active stream.",
        confirmLabel: "Cancel replay and leave",
        cancelLabel: "Stay on page",
      };
    }
    return {
      title: "Discard unsaved changes?",
      description:
        "You have unsaved changes to this workflow. Leaving this page will discard them.",
      confirmLabel: "Discard changes",
      cancelLabel: "Keep editing",
    };
  }, [pendingNavigation]);

  const handleExportYaml = useCallback(async () => {
    if (!name) return;
    setIsExporting(true);
    try {
      if (isDirty) {
        const yamlText =
          mode === "visual" && draftDocument != null
            ? serializeWorkflowDocument(draftDocument)
            : draftSource;
        const filename = `${name}.yaml`;
        const blob = new Blob([yamlText], {
          type: "application/x-yaml;charset=utf-8",
        });
        triggerBlobDownload(blob, filename);
        toast.success(`Exported ${filename} (includes unsaved edits)`);
        return;
      }
      const { blob, filename } = await exportWorkflow(name);
      triggerBlobDownload(blob, filename);
      toast.success(`Exported ${filename}`);
    } catch (err) {
      toast.error(`Failed to export ${name}: ${formatApiError(err)}`);
    } finally {
      setIsExporting(false);
    }
  }, [name, isDirty, mode, draftDocument, draftSource]);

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
        isExporting={isExporting}
        isTestDrawerOpen={isTestDrawerOpen}
        isStepTestRunning={hasRunningStepTests}
        onToggleTestDrawer={() => setIsTestDrawerOpen((open) => !open)}
        testStepButtonRef={testStepButtonRef}
        moreActionsButtonRef={moreActionsButtonRef}
        onModeSwitch={actions.handleModeSwitch}
        onValidate={() => validateMutation.mutate()}
        onSave={() => saveMutation.mutate()}
        onExportYaml={() => void handleExportYaml()}
        onDuplicate={() => setDuplicateOpen(true)}
        onJumpToValidation={scrollToValidation}
        onRequestLeave={(to) =>
          setPendingNavigation({
            to,
            hasUnsavedChanges: isDirty,
            hasRunningReplay: hasRunningStepTests,
          })
        }
      />

      {topErrorBannerMessage && !showNotice && (
        <div className="px-4 pt-3">
          <div
            role="alert"
            data-testid="editor-top-error-banner"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-el-danger/40 bg-el-danger-soft px-4 py-2.5 text-sm text-el-danger"
          >
            <span className="flex items-center gap-2 font-medium">
              <AlertCircle aria-hidden="true" className="size-4 flex-none" />
              <span>{topErrorBannerMessage}</span>
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={scrollToValidation}
              className="border-el-danger-control-border bg-el-raised text-el-danger hover:bg-el-danger-soft"
            >
              View issues
            </Button>
          </div>
        </div>
      )}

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
            modeSwitchError={modeSwitchError}
            isReadOnly={isReadOnly}
            selectedEdge={selectedEdge}
            selectedStep={selectedStep}
            stepNames={stepNames}
            catalogs={catalogs}
            onEditSource={actions.handleEditSource}
            onPatchMapping={actions.handlePatchMapping}
            onRemoveMapping={actions.handleRemoveMapping}
            onPatchWhen={actions.handlePatchWhen}
            onRemoveEdge={actions.handleRemoveEdge}
            onPatchStep={actions.handlePatchStep}
            onRenameStep={actions.handleRenameStep}
            onPatchStepInput={actions.handlePatchStepInput}
            onRemoveStepInput={actions.handleRemoveStepInput}
            onRenameStepInputKey={actions.handleRenameStepInputKey}
            onPatchStepOutput={actions.handlePatchStepOutput}
            onRemoveStepOutput={actions.handleRemoveStepOutput}
            onRenameStepOutputKey={actions.handleRenameStepOutputKey}
            onDeleteStep={handleRequestDeleteSelectedStep}
            onAddDependency={actions.handleAddDependency}
            onRemoveDependency={actions.handleRemoveDependency}
          />

          {name && (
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
              isCollapsed={!isTestDrawerOpen}
              onToggleCollapse={() => setIsTestDrawerOpen((open) => !open)}
              apiDown={apiDown}
              pinnedOutputs={pinnedOutputs}
              lastStepTestResults={lastStepTestResults}
              stepSeedConfigs={stepSeedConfigs}
              onPatchStepSeedConfig={handlePatchStepSeedConfig}
              liveStateByStep={liveStateByStep}
              onRunStep={stepTestRunner.runStep}
              onStopStep={stepTestRunner.stopStep}
              onPinOutput={(stepName, outputs) =>
                dispatch({ type: "pinStepOutput", stepName, outputs })
              }
              onUnpinOutput={(stepName) =>
                dispatch({ type: "unpinStepOutput", stepName })
              }
              onClearAllPins={() => dispatch({ type: "clearPinnedOutputs" })}
              onRecordResult={handleRecordStepTestResult}
            />
          )}

          <WorkflowEditorValidation
            badge={badge}
            validationStatus={validationStatus}
            lastValidatedAt={lastValidatedAt}
            issues={issues}
            isValidating={validateMutation.isPending}
            isValidateDisabled={
              apiDown ||
              validateMutation.isPending ||
              saveMutation.isPending ||
              isReadOnly
            }
            onValidate={() => validateMutation.mutate()}
            validateError={validateMutation.isError ? validateMutation.error : null}
            saveError={saveMutation.isError ? saveMutation.error : null}
            containerRef={validationRef}
          />
        </div>
      )}

      <DeleteStepDialog
        impact={deleteImpact}
        onCancel={() => setPendingDeleteStep(null)}
        onConfirm={handleConfirmDeleteStep}
      />

      {duplicateOpen && name && (
        <DuplicateWorkflowDialog
          sourceName={name}
          onClose={() => setDuplicateOpen(false)}
          existingNames={workflowNames}
          isDirty={isDirty}
          draft={{ mode, draftDocument, draftSource }}
          returnFocusRef={moreActionsButtonRef}
          onDuplicated={(newName, source) => {
            const targetPath = `/workflows/${encodeURIComponent(newName)}/edit`;
            if (source === "draft") {
              stepTestRunner.abortAll();
              allowLeaveRef.current = true;
              navigate(targetPath);
              toast.success(`Created "${newName}" from current draft`, {
                description: `Original "${name}" was left unchanged.`,
              });
              return;
            }
            if (isDirty) {
              toast.success(`Created "${newName}" from last saved version`, {
                description: "Your unsaved edits remain open here.",
                action: {
                  label: "Open copy",
                  onClick: () => navigate(targetPath),
                },
              });
              return;
            }
            navigate(targetPath);
            toast.success(`Duplicated as "${newName}"`);
          }}
        />
      )}

      <RouteLeaveGuard
        isDirty={isDirty || hasRunningStepTests}
        title={routeLeaveCopy.title}
        description={routeLeaveCopy.description}
        confirmLabel={routeLeaveCopy.confirmLabel}
        cancelLabel={routeLeaveCopy.cancelLabel}
        shouldBlock={() => !allowLeaveRef.current}
      />

      <UnsavedChangesDialog
        open={pendingNavigation !== null}
        onOpenChange={(open) => {
          if (!open) setPendingNavigation(null);
        }}
        title={confirmationCopy.title}
        description={confirmationCopy.description}
        confirmLabel={confirmationCopy.confirmLabel}
        cancelLabel={confirmationCopy.cancelLabel}
        onConfirm={handleConfirmLeave}
      />
    </div>
  );
}
